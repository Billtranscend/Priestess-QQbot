"""绑定后以及每天北京时间 00:05 起，签到完了，在后台更新终末地抽卡记录。

队列以成员（plugins/members 的编号，即 `SkUser.owner_id`）为键。取出每日任务后先看活跃档和完整核对的轮次，
需要读时才同步该成员各账号下的终末地角色。绑定后的任务直接同步。登录已过期的成员每周只排一次，重新扫码即恢复。
/zmd抽卡记录更新 用 sync_role 同步一个角色，读法和存法与每晚相同。
"""
from __future__ import annotations

import asyncio
import functools
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable, Container, Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from apscheduler.triggers.cron import CronTrigger
from loguru import logger
from sqlalchemy import select, update

import plugins.skland_activity as activity
from plugins import skland_exits as exits
from plugins.shared import begin_write, insert_new, retry_deadlock
from plugins.skland.api import SklandAPI, SklandLoginAPI
from plugins.skland.errors import RequestException, RoleGone
from plugins.skland.model import Character, GachaRecord, SkUser
from plugins.skland.nightly import sign_under_way
from plugins.skland.schemas.ef_gacha import RECORD_KINDS, WEAPON_POOLS
from plugins.skland_away import paused_owners
from plugins.skland_pools import record_page
from priestess.app import on_start, on_stop, scheduler
from priestess.database import get_session

from .core import DAY_STARTS, FULL_CHECK_DAYS, TZ, Queue, full_check_turn, login_expired, record_values

# 抽卡记录 API 每页 5 行，最新的在前。每晚把每个成员的全部记录读一遍，成员多时
# 要十万次以上请求、8 小时以上，而新增的抽卡只有几百次。所以每个卡池从最新一页
# 往回读，读到第一条已存的记录为止。一个角色的记录在所有卡池都读完后一次性保存，所以存下的
# 始终是从最新往旧、连续完整的一段。
# 兜底核对覆盖上次核对以来的记录，多看五天以免两晚同步时刻不同留下空隙。最新一段以外的漏行记为 missed。
WORKERS = 10  # 每个出口的并发人数。skland_exits 只给 zonai.skland.com/api/ 排队，官网和换授权不在其中
REQUEST_GAP = 2  # 同一个 worker 两个成员之间的秒数
PAUSE_SECONDS = 300  # 队列写不进去（磁盘满等）时歇这么久：每 10 秒重来一次，只会反复同步排在最前面的那几个人
POOL_GAP = 0.5  # 每晚同步时同一个角色两个卡池之间的秒数

Stored = dict[tuple[int, int], int | None]  # 一个角色已存的官方行：（时间，位置）→ 卡池期次


def newest_stretch(records, known: Container) -> list:
    """第一条已存记录之前的行，最新的在前（增量读取返回的内容）。"""
    stretch = []
    for record in sorted(records, key=lambda r: r.seq_id_int, reverse=True):
        if (record.gacha_ts_sec, record.seq_id_int) in known:
            break
        stretch.append(record)
    return stretch


async def new_ef_gacha_records(
    pool: str, server_id: str, role_token: str, known: Container, *, before: int | None = None,
) -> list:
    """从最新一页翻到有已存行的那页，核对时只在遇到早于 before 的已存行时停。没有已存行就读到底。

    下一页从这一页过滤前的最后一条往下读（page.next_seq）：一整页都是被过滤掉的非抽卡条目时
    （寻访情报书、保底赠送的武器），照样翻到下一页，而不是当成到头了。没有下一页的位置、或者位置不往下走时报错。
    """
    found, seq_id = [], None
    while True:
        page = await SklandAPI.get_ef_gacha_history(pool, server_id, role_token, seq_id)
        rows = [r for r in page.gacha_list if seq_id is None or r.seq_id_int < int(seq_id)]
        if before is None:
            fresh = [r for r in rows if (r.gacha_ts_sec, r.seq_id_int) not in known]
            found.extend(fresh)
            stop = len(fresh) < len(rows)
        else:
            # 停下的这一页也要保留已存行，才能区分新增和中间漏掉的行，并补齐卡池期次。
            found.extend(rows)
            stop = any(r.gacha_ts_sec < before and (r.gacha_ts_sec, r.seq_id_int) in known for r in rows)
        following = page.next_seq
        if stop or not page.hasMore:
            return found
        if not following or (seq_id is not None and int(following) >= int(seq_id)):
            raise RequestException("获取终末地抽卡记录失败：分页游标未前进")
        seq_id = following


ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "data/skland_auto_gacha/queue.sqlite3"
DAILY_ID = "skland_auto_efgacha_daily_v1"
WORKER_ID = "skland_auto_efgacha_worker_v1"
TRIGGER = CronTrigger(hour=DAY_STARTS[0], minute=DAY_STARTS[1], second=0, timezone=TZ)
_queue: Queue | None = None
_busy = asyncio.Lock()
_active: asyncio.Task | None = None
_stopping = False
_resume_at = 0.0  # 暂停到这个时刻（time.monotonic）


# 别的插件可以在同步一个角色之前先给它补记录（体检清掉又绑回来的，见 plugins/skland_health/returning.py）：
#   await filler(character_id, (游戏, 服务器, 游戏内的角色 id)) -> 补了几条
fillers: list = []


async def fill(roles: Iterable, app_code: str) -> int:
    """同步之前先问一遍 fillers，返回一共补了几条。两款游戏都用。"""
    return sum([await filler(role.id, (app_code, role.channel_master_id, role.role_id)) for role in roles for filler in fillers])


async def stored_rows(role_ids: list[int]) -> dict[int, Stored]:
    """这些角色已存的官方行，按角色分开。"""
    async with get_session() as session:
        rows = (await session.execute(
            select(GachaRecord.character_id, GachaRecord.gacha_ts, GachaRecord.pos, GachaRecord.pool_version)
            .where(GachaRecord.character_id.in_(role_ids), GachaRecord.pos > 0))).all()
    stored: dict[int, Stored] = {}
    for character_id, gacha_ts, pos, pool_version in rows:
        stored.setdefault(character_id, {})[(gacha_ts, pos)] = pool_version
    return stored


def pool_types() -> tuple[str, ...]:
    """官方 API 保存记录的每一种卡池，照官方抽卡记录页列着的读。"""
    return (*record_page().kinds.values(), WEAPON_POOLS)


async def _read_one(read: Callable[[str], Awaitable[list]], pool: str) -> list:
    """官方网页上新列出的种类，接口那边可能还没开放：读不到只记一条，下次再读，不连累别的卡池。"""
    try:
        return await read(pool)
    except RequestException as exc:
        if pool not in {*record_page().kinds.values()} - {*RECORD_KINDS.values()}:
            raise
        logger.warning("auto-efgacha new_kind_unreadable kind={} error_type={}", pool, type(exc).__name__)
        return []


async def read_pools(read: Callable[[str], Awaitable[list]], gap: float) -> list[list]:
    """每个卡池读一遍：gap 为 0 时同时读（成员在等，一个失败就停下其余的），否则一个接一个、每个之后等 gap 秒。"""
    if gap:
        pools = []
        for pool in pool_types():
            pools.append(await _read_one(read, pool))
            await asyncio.sleep(gap)
        return pools
    tasks = [asyncio.create_task(_read_one(read, pool)) for pool in pool_types()]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.wait(tasks)  # 停下的都收尾了再关连接
        raise


async def read_role(
    role: Any, grant: str, known: Stored, full: bool = False, gap: float = POOL_GAP,
    *, check_days: int = FULL_CHECK_DAYS,
) -> tuple[dict, dict]:
    """读一个角色的记录，返回（没存过的行，要补卡池期次的已存行）。

    核对时回看上次成功以来的记录，首次同步没有官方行时各池都读到底。
    """
    role_token = await SklandLoginAPI.get_role_token_by_uid(role.uid, grant)
    before = int(time.time()) - (check_days + 5) * 86400 if full else None
    pools = await read_pools(
        lambda pool: new_ef_gacha_records(pool, role.channel_master_id, role_token, known, before=before), gap)
    records, versions, missed = {}, {}, 0
    for fetched in pools:
        if full and known:
            stretch = {(r.gacha_ts_sec, r.seq_id_int) for r in newest_stretch(fetched, known)}
            missed += sum(1 for r in fetched if (r.gacha_ts_sec, r.seq_id_int) not in known and (r.gacha_ts_sec, r.seq_id_int) not in stretch)
        for record in fetched:
            values = record_values(role.id, record)
            key = (values["gacha_ts"], values["pos"])
            if key not in known:
                records[key] = values
            elif known[key] is None and values["pool_version"] is not None:  # 升级前存下的行补上卡池期次
                versions[key] = values["pool_version"]
    if full and known:
        (logger.warning if missed else logger.info)("auto-efgacha full_check missed={}", missed)
    return records, versions


async def sync_role(owner_id: int, role, token: str) -> int | str:
    """同步一个角色（/zmd抽卡记录更新），读法和存法与每晚相同，各卡池同时读。

    返回新增条数；拉取期间解绑或换了绑定时什么都不写，返回原因。读取失败时抛出错误。
    """
    filled = await fill([role], "endfield")
    known = (await stored_rows([role.id])).get(role.id, {})
    records, versions = await read_role(role, await SklandLoginAPI.get_grant_code(token, 1), known, gap=0)
    added = await retry_deadlock(functools.partial(_save_role, owner_id, role, token, records, versions))
    return added if isinstance(added, str) else filled + added


async def sync_user(owner_id: int) -> tuple[str, int]:
    """同步成员的每个终末地角色：返回（"success" | "partial" | 原因，新增行数）。

    "partial"：部分角色已同步，至少一个失败。所有角色都失败时抛出错误，交给队列处理：
    有不是登录过期的就抛那一个（会重试），全是登录过期才抛登录过期。
    """
    today = datetime.now(TZ).date()
    full = full_check_turn(owner_id, today)
    check_days = _queue.full_check_span(owner_id, today) if full and _queue else FULL_CHECK_DAYS
    # 在短会话里读取凭据；HTTP 请求期间不持有事务。
    async with get_session() as session:
        accounts = (await session.execute(select(SkUser.id, SkUser.access_token).where(SkUser.owner_id == owner_id))).all()
        if not accounts:
            return "unbound", 0
        roles = (await session.execute(
            select(Character.id, Character.account_id, Character.uid, Character.channel_master_id, Character.role_id)
            .join(Character.account).where(SkUser.owner_id == owner_id, Character.app_code == "endfield")
            .order_by(Character.account_id, Character.id))).all()
    tokens = dict(accounts)
    # 一个森空岛账号可能带有第二个终末地绑定，里面没有角色。抽卡记录 API 会拒绝它
    # （"Token is invalid"），不先去掉它，成员真正的角色也会一起判为失败。
    roles = [role for role in roles if role.role_id]
    if not roles:
        return "no_endfield_character", 0
    roles = [role for role in roles if tokens.get(role.account_id)]
    if not roles:
        return "no_access_token", 0
    total, synced, errors, grants = await fill(roles, "endfield"), 0, [], {}
    stored = await stored_rows([role.id for role in roles])
    for role in roles:
        try:
            token = tokens[role.account_id]
            if role.account_id not in grants:
                grants[role.account_id] = await SklandLoginAPI.get_grant_code(token, 1)
            records, versions = await read_role(
                role, grants[role.account_id], stored.get(role.id, {}), full, check_days=check_days)
        except asyncio.CancelledError:
            raise
        except RoleGone:  # 不算失败：重试也没有用，绑定后的报告也不等它
            logger.info("auto-efgacha role_gone")
            continue
        except Exception as exc:
            errors.append(exc)
            logger.warning("auto-efgacha role_failed error_type={} said={}", type(exc).__name__, re.sub(r"\d{5,}", "<id>", str(exc))[:80])  # 号码不进日志
            continue
        added = await retry_deadlock(functools.partial(_save_role, owner_id, role, token, records, versions))
        if isinstance(added, str):
            return added, total
        total += added
        synced += 1
    if not synced and not errors:
        return "no_endfield_character", 0
    if not synced and not total:
        raise next((e for e in errors if not login_expired(e)), errors[0])
    if full and _queue and not errors:
        _queue.finish_full_check(owner_id, today)
    return ("partial" if errors else "success"), total


# 其他本地插件可以在排队的同步结束时收到通知：
#   await listener(user_id, status, new_records, final)   （final=False：已安排重试）
sync_listeners: list = []


def queue_after_binding(owner_id: int) -> bool:
    """绑定（第一个账号、另一个账号、重新登录）之后立刻排一次同步（skland_bind_sign 调用）。排上了返回 True。"""
    if _queue is None or _stopping:
        return False
    _queue.enqueue(owner_id)
    return True


def bind_sync_pending(user_id: int, *, retries: bool) -> bool:
    """绑定时排入的同步，第一次尝试还没结束；retries：失败过、还会重试的也算。"""
    return _queue is not None and _queue.waiting(user_id, retries=retries)


def login_lost(owner_id: int) -> bool:
    """最后一次同步因登录已过期失败，还没有重新扫码：查他的记录时提醒一句记录不是最新的。
    队列读不了时当作没有：这只是图后的一句提醒，不能让已经发出去的图再报一次失败。"""
    if _queue is None:
        return False
    try:
        return _queue.login_lost(owner_id)
    except sqlite3.Error as exc:
        logger.warning("auto-efgacha login_lost unreadable error_type={}", type(exc).__name__)
        return False


async def _save_role(owner_id: int, role, token: str, records: dict, versions: dict) -> int | str:
    """保存一个角色拉到的新行、补上已存行缺的卡池期次，返回新增条数；拉取期间解绑或换了绑定时什么都不写，返回原因。"""
    async with get_session() as session:
        await begin_write(session)  # 这次短暂的保存与手动更新、解绑、重新绑定的事务排队串行
        current = (await session.execute(
            select(SkUser.owner_id, SkUser.access_token, Character.app_code, Character.role_id, Character.channel_master_id)
            .join(Character.account).where(Character.id == role.id).with_for_update())).first()
        if current is None:
            return "unbound"
        if (current.owner_id, current.access_token, current.app_code, current.role_id, current.channel_master_id) != (
            owner_id, token, "endfield", role.role_id, role.channel_master_id
        ):
            return "binding_changed"
        total = await insert_new(session, role.id, records.values()) if records else 0
        for (gacha_ts, pos), pool_version in versions.items():
            await session.execute(update(GachaRecord).where(
                GachaRecord.character_id == role.id, GachaRecord.gacha_ts == gacha_ts,
                GachaRecord.pos == pos, GachaRecord.pool_version.is_(None)).values(pool_version=pool_version))
        await session.commit()
    return total


async def tell_listeners(uid: int, status: str, records: int, final: bool) -> None:
    for listener in list(sync_listeners):
        try:
            await listener(uid, status, records, final)
        except Exception as exc:  # 监听者绝不能卡住队列
            logger.warning("auto-efgacha listener_failed error_type={}", type(exc).__name__)


async def queue_daily():
    if _queue is None or _stopping:
        return
    now = datetime.now(timezone.utc)
    if not _queue.day_due(now):
        return
    if sign_under_way():  # 十秒后再来看
        return
    async with get_session() as session:
        # 没有终末地角色的人不排：什么也读不到，却照样占着 worker。role_id 为空的不算角色（见 sync_user）
        users = list(await session.scalars(
            select(SkUser.owner_id).join(Character, Character.account_id == SkUser.id)
            .where(Character.app_code == "endfield", Character.role_id != "").distinct()))
        away = await paused_owners(session)
    count = _queue.enqueue_day(now, [user for user in users if user not in away])
    logger.info("auto-efgacha daily_queued users={} of={}", count, len(users))


async def daily_tick():
    try:
        await queue_daily()
    except Exception as exc:
        logger.error("auto-efgacha daily_queue_failed error_type={}", type(exc).__name__)


async def poll_queue():
    global _active
    if _stopping or (_active is not None and not _active.done()):
        return
    _active = asyncio.create_task(drain_queue(), name="skland-auto-efgacha")


_working: set[int] = set()  # 正在被某个 worker 同步的成员


def _read_lately(owner_id: int) -> bool:
    """上次同步在一个核对周期以内：那之后还没轮到过完整核对。"""
    last = _queue.last_read(owner_id)
    return last is not None and time.time() - last < FULL_CHECK_DAYS * 86400


async def _skip(item) -> str | None:
    """每日那一项先按活跃档定读不读（plugins/skland_activity）：不读时返回原因，读时为 None。定不了时照读。"""
    if item[2] != "daily":
        return None
    try:
        async with asyncio.timeout(activity.GATE_TIMEOUT):  # 超时照读，同步本身仍有完整的 600 秒
            verdict = await activity.gate("endfield", item[0], _queue.last_read(item[0]))
    except Exception as exc:
        logger.warning("auto-efgacha activity_unknown error_type={}", type(exc).__name__)
        return None
    if full_check_turn(item[0], datetime.now(TZ).date()) and (verdict == activity.tiers.NOT_DUE or (verdict == activity.tiers.IDLE and _read_lately(item[0]))):
        return None  # 轮到完整核对的那天照读：漏读的行只有这天补得回来；不在线的，上次读完之后核对一次就够
    return None if verdict == activity.tiers.READ else verdict


async def _work(address: str | None) -> None:
    """一个 worker：反复取下一个没人在处理的成员来同步，直到队列里没有到期的任务项。"""
    exits.send_from(address, paced=True)  # 名片走 /web/v1，不用排队，续期等 /api/ 请求仍要排队
    while not _stopping and (item := _queue.next(_working)) is not None:
        _working.add(item[0])
        try:
            try:
                skip = await _skip(item)
                if skip is None:
                    async with asyncio.timeout(600):
                        status, records = await sync_user(item[0])
            except asyncio.CancelledError:
                raise  # 持久化的任务项留在队列里，等下次启动。
            except Exception as exc:
                status, final = _queue.fail(item, exc)
                logger.warning("auto-efgacha update_failed reason={} attempt={} status={} error_type={}",
                               item[2], item[3] + 1, status, type(exc).__name__)
                await tell_listeners(item[0], "failed", 0, final)
            else:
                if skip is not None:
                    _queue.skip(item)
                    logger.info("auto-efgacha update_skipped reason={} why={}", item[2], skip)
                else:
                    _queue.finish(item, status, records)
                    logger.info("auto-efgacha update_done reason={} status={} new_records={}",
                                item[2], status, records)
                    await tell_listeners(item[0], status, records, True)
        finally:
            _working.discard(item[0])
        await asyncio.sleep(REQUEST_GAP)


async def drain_queue() -> None:
    global _active, _resume_at
    if _queue is None or _busy.locked() or _stopping or time.monotonic() < _resume_at:
        return
    async with _busy:
        _active = asyncio.current_task()
        try:
            await queue_daily()  # 停机后补上一次错过的每日时段。
            if _queue.next(_working) is None:  # 空闲时每 10 秒轮询一次，不必探测出口。
                return
            addresses, _ = await exits.live()
            async with asyncio.TaskGroup() as group:
                for address in addresses:
                    for _ in range(WORKERS):
                        group.create_task(_work(address))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _resume_at = time.monotonic() + PAUSE_SECONDS
            logger.error("auto-efgacha worker_failed error_type={}", type(exc).__name__)
        finally:
            _active = None


@on_start
async def start_auto_gacha():
    global _queue, _stopping
    try:
        _queue = Queue(STATE)
        _queue.initialize_day(datetime.now(timezone.utc))
    except sqlite3.Error as exc:  # 同步停到下次启动，别的功能照常
        _queue = None
        logger.error("auto-efgacha off error_type={}", type(exc).__name__)
        return
    _stopping = False
    scheduler.add_job(daily_tick, TRIGGER, id=DAILY_ID, replace_existing=True,
                      max_instances=1, coalesce=True, misfire_grace_time=86400)
    scheduler.add_job(poll_queue, "interval", seconds=10, id=WORKER_ID,
                      replace_existing=True, max_instances=1, coalesce=True)
    logger.info(f"auto-efgacha ready timezone=Asia/Shanghai daily={DAY_STARTS[0]:02}:{DAY_STARTS[1]:02} workers={WORKERS}")


@on_stop
async def stop_auto_gacha():
    global _stopping
    _stopping = True
    if _active is not None and _active is not asyncio.current_task():
        _active.cancel()
        await asyncio.gather(_active, return_exceptions=True)
