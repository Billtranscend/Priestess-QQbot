"""从小黑盒（Heybox）“抽卡分析”导入更早的终末地、明日方舟抽卡记录。

/导入小黑盒 <小黑盒ID>       一次补两款游戏：重建官方 API 已不再返回的卡池 / 时段。成员没有某款游戏的角色、
                            或小黑盒账号里没有那款游戏的「抽卡分析」数据时，那款游戏跳过（明日方舟见下面一节和 ark_plan.py）
/小黑盒登录                  超级用户私聊：扫码登录机器人读取明日方舟数据用的小黑盒账号；之后机器人每天自动续期

官方抽卡记录 API 只能往回查几个月；小黑盒保存着用户更早上传的数据。终末地的公开概览（凭小黑盒 id
即可读取，无需登录）是在无头浏览器里打开工具页面拿到的，请求由页面自己签名。明日方舟的只回答
已登录的小黑盒账号，所以机器人用一个登录了的账号去读。汇总数据怎么变成记录行、有哪些检查保护数据，
见 plan.py（终末地）和 ark_plan.py（明日方舟）：

  - 小黑盒账号绑定的游戏 UID 必须和调用者森空岛绑定的相同，而且每个 6 星的 id 都必须带这个 UID：
    谁也不能导入别的玩家的记录；
  - 官方行从不修改；卡池只会向前（更早的方向）延伸，而且只在两边数据重叠部分一致时才延伸；
  - 导入的行 `pos` 为负，所以能辨认出来，也能删除。

导入结果由（小黑盒的回答，官方行）决定。官方行也可能在导入之后才到：新绑定的第一次同步，
或者每晚同步还没拉到的抽卡。这些行覆盖的抽卡必须从导入里去掉，否则会重复计数，所以小黑盒的
回答会保存下来，每当新增官方行时就据此重建导入（`reconcile`）。

角色解绑以后，它的抽卡记录没有了，保存的回答也跟着删掉（`drop_unbound`）。

小黑盒账号绑定的游戏 UID 和成员绑定的那款游戏的角色都对不上时，那款游戏不导入，记下这次尝试（只在内存里，
RETRY_WINDOW 秒内有效）。成员在这期间用 /skl添加账号 绑上了那个角色，这款游戏的抽卡同步一结束就自动再导入一次，
导入到的角色不是默认角色时顺便切换成默认，在他发指令的地方告诉他结果（`_retry`）。他没等同步结束、自己又发了
/导入小黑盒，导入到这期间新绑的角色时也一样切换。

其余手动导入补回的记录不在默认角色上时不切换：回复里提醒一句，下面再跟一个切换到那个角色的按钮（`_role_note`）。
按钮是菜单，由 priestess/buttons.py 撤回。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import re
import socket
import time
import unicodedata
from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from weakref import WeakValueDictionary

import httpx
from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from plugins import skland_ark_gacha as ark_gacha
from plugins import skland_auto_gacha as auto_gacha
from plugins.ark_tables import gacha_table_data
from plugins.browser import new_page
from plugins.members import MemberId
from plugins.shared import tell_superusers, write_json
from plugins.skland.model import Character, CharacterDefault, GachaRecord, SkUser
from plugins.skland.replies import not_bound
from plugins.skland.schemas.account import ark_server
from plugins.skland_pools import ef_gacha_pool_data
from plugins.skland_roles import default_role, other_roles, switch_default
from priestess import Asked, Message, answer, command, finish, logger, send_buttons, whisper
from priestess.answers import answering
from priestess.app import in_background, scheduler
from priestess.buttons import Rows
from priestess.database import get_session
from priestess.paths import data_dir
from priestess.qq.outbox import NotSent

from .ark_plan import UNRECORDED, GamePool, PoolIndex, build_ark_plan
from .plan import PLACEHOLDER_NAME, Official, Plan, build_plan

TOOL_URL = "https://www.xiaoheihe.cn/game/endfield/card_statistic?user_id={heybox_id}"
OVERVIEW_PATH = "/game/endfield/player/overview"
USER_AGENT = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
DATA_DIR = data_dir("heybox_import")
COOLDOWN = 300
FETCH_TIMEOUT = 15000  # 页面本身的毫秒数
ANSWER_TIMEOUT = 25000  # 等数据到达的毫秒数（通常约 7 秒：脚本一个接一个加载）
# 打开页面到读完回答的总时限，在上面几个之外再给的秒数。Playwright 的时限只管到回答开始：正文传到一半没了下文时，
# 没有总时限就会永远等下去，导入的锁也一直占着，谁都导入不了。
PAGE_SPARE = 30
FETCH_ATTEMPTS = 3
RECONCILE_DELAY = 10  # 重建失败后，隔几秒再试
RECONCILE_ATTEMPTS = 3
SYNC_WAIT = 20  # 导入前先拉官方最新的记录，最多等多少秒
QUEUE_WAIT = 300  # 前面有人在导入时最多排队等多少秒（一次导入两款游戏，通常半分钟左右）
RETRY_WINDOW = 3300  # UID 对不上的那次导入记多久：官方机器人只能在 3500 秒内回复一条消息，回复里说“一小时内”
CN = timezone(timedelta(hours=8))
ID_RUN = re.compile(r"(?<![0-9])[0-9]{4,12}(?![0-9])")
LINK_ID = re.compile(r"user_?id=([0-9]{4,12})(?![0-9])", re.I)

_lock = asyncio.Lock()  # 方舟网页与扫码、续期共用登录文件。
_overview_lock = asyncio.Lock()  # 公开概览独立排队，限制同时打开的网页数。
_write_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()
_last_run: dict[tuple[int, str], float] = {}
_running: set[int] = set()  # 正在导入（含排队）的成员：重复发送时不再排第二次


class ImportBusy(Exception):
    """排队等了 QUEUE_WAIT 秒，前面的导入还没结束。"""


def _write_lock(owner_id: int) -> asyncio.Lock:
    """导入和重建共用成员锁，最后一个使用者退出后自动回收。"""
    return _write_locks.setdefault(owner_id, asyncio.Lock())


def _page_lock(app_code: str) -> asyncio.Lock:
    return _overview_lock if app_code == "endfield" else _lock


@contextlib.asynccontextmanager
async def _queued(app_code: str, remaining: float) -> AsyncIterator[float]:
    """仅等待网页时消耗排队额度，页面加载和重试沿用各自的超时。"""
    lock = _page_lock(app_code)
    start = time.monotonic()
    try:
        async with asyncio.timeout(remaining):
            await lock.acquire()
    except TimeoutError:
        raise ImportBusy from None
    try:
        yield remaining - (time.monotonic() - start)
    finally:
        lock.release()


WHERE_ID = "小黑盒 ID 是小黑盒 App 个人主页里的 ID 数字，不是游戏 UID"
COMMAND = "/导入小黑盒"
NOT_BOUND = f"你还没有在我这里绑定森空岛。请先发送 /skl绑定 扫码绑定，绑定成功后再发送 {COMMAND} 小黑盒ID"
NO_ROLE = "你绑定的森空岛账号下没有终末地和明日方舟角色，无法导入。如果刚创建角色，请先发送 /skl角色更新"
GAMES = {"endfield": "终末地", "arknights": "明日方舟"}
NO_ROLE_SKIP = "你绑定的森空岛账号下没有{game}角色，已跳过"
RECEIVED = "正在为你拉取{games}小黑盒抽卡记录"
QUEUED = "。前面还有人在导入，轮到你会自动开始"
STILL_RUNNING = "导入进行中，完成后会回复结果，请稍等"
NO_DATA_SKIP = "小黑盒里没有{game}的抽卡分析数据（没绑定{game}，或还没点过更新），已跳过"
MISMATCH = "没有导入：这个小黑盒账号绑定的{game} UID 和你在我这里绑定的{game}角色都对不上"
IMPORT_FAILED = "导入失败"
WRITE_FAILED = "导入时程序出错，没有写入任何数据。问题已记录，请稍后再试"
COOLDOWN_HINT = "刚导入过，请 {minutes} 分钟后再试"
RETRY_HINT = (  # 指令单独成句，发送时（plugins/skland/next_steps.py）才会在下面挂 /skl添加账号 按钮
    "如果小黑盒绑定的{games}号在你的另一个森空岛账号上，可以把那个账号也绑上来。"
    "发送 /skl添加账号 绑定，一小时内绑好的话，我会自动用这个小黑盒 ID 再导入一次{games}。"
)
USAGE = (
    f"用法：{COMMAND} 小黑盒ID，例如 {COMMAND} 12345678\n"
    f"{WHERE_ID}。一次导入终末地和明日方舟两款游戏，小黑盒里没有哪款游戏的数据就跳过哪款。"
    "导入前请先在小黑盒的「抽卡分析」里点一次更新。\n"
    "只能导入与你已绑定的游戏 UID 相同的小黑盒账号。"
)
GAME_UID_GIVEN = f"你填的是自己的游戏 UID。{WHERE_ID}，请换成小黑盒 ID 再试"
TOO_MANY = "现在导入的人多，排队超过 {} 分钟了，请过一会儿再试"
NOTHING_READ = ("这个小黑盒 ID 下没有读到任何游戏的抽卡数据。请确认填的是小黑盒 App 个人主页里的 ID 数字（不是游戏 UID），"
                "并且已经在小黑盒的「抽卡分析」里登录游戏账号、点过更新")


def _uid(character: Character) -> str:
    """角色的游戏 UID：终末地的在 role_id，明日方舟的在 uid。"""
    return str((character.role_id if character.app_code == "endfield" else character.uid) or "")


async def _games(owner_id: int, session: AsyncSession) -> dict[str, dict[int, str]] | None:
    """一次读出两款游戏的角色编号和 UID，未绑定与绑定了但没角色分开。"""
    rows = await session.execute(
        select(Character.app_code, Character.id, Character.role_id, Character.uid)
        .select_from(SkUser).outerjoin(Character, Character.account_id == SkUser.id)
        .where(SkUser.owner_id == owner_id)
    )
    games: dict[str, dict[int, str]] = {app: {} for app in GAMES}
    bound = False
    for app, role_id, ef_uid, ark_uid in rows:
        bound = True
        uid = ef_uid if app == "endfield" else ark_uid
        if app in games and uid:
            games[app][role_id] = str(uid)
    return games if bound else None


async def _roles(owner_id: int, session: AsyncSession, app_code: str) -> list[Character]:
    """重新核对当前归属，同 UID 优先选默认角色，其余按角色编号排序。"""
    column = Character.role_id if app_code == "endfield" else Character.uid
    query = (
        select(Character).join(Character.account)
        .outerjoin(CharacterDefault, (
            (CharacterDefault.character_id == Character.id) & (CharacterDefault.owner_id == owner_id)
            & (CharacterDefault.app_code == app_code)
        ))
        .where(SkUser.owner_id == owner_id, Character.app_code == app_code, column != "")
        .order_by(CharacterDefault.character_id.is_(None), Character.id)
    )
    return list(await session.scalars(query))


def _has_data(app_code: str, result: dict) -> bool:
    """小黑盒账号里有没有这款游戏的「抽卡分析」数据（没绑这款游戏、或从没点过更新时没有）。plan.py / ark_plan.py 的同一检查。"""
    if app_code == "endfield":
        return bool(result.get("is_bind") and result.get("user_info"))
    return bool(result.get("user_info") and (result.get("gacha_record") or {}).get("total_pools"))


class HeyboxRefused(Exception):
    """小黑盒有回答，但给的不是数据（它自己的消息如果有，就作为异常参数）。"""


# 小黑盒的脚本放在腾讯云只做国内加速的 CDN 上：不管从哪里查，DNS 都只给两个国内节点，其中一个可能
# 连不上（所有脚本都会卡住，Chromium 不会去试另一个地址；httpx 会试，但要先等满连接超时）。
# 所以页面从该主机加载的脚本由这里拉取：先同时试连各个地址，用连得最快的那个（记住 CDN_PICK_TTL 秒），
# 按主机名校验证书，再交给页面。都连不上时照旧按主机名去取。
CDN_HOST = "static.max-c.com"
CDN_BACKUPS = ("121.12.126.87", "61.170.82.68", "117.135.148.28")  # 同一 CDN 的其他节点，DNS 给的都连不上时备用
CDN_PICK_TTL = 600
CDN_RETRY_AFTER = 5  # 探测全败或选中的节点取不到脚本时，同一页排队的脚本先按主机名取
CDN_PROBE_TIMEOUT = 3
DROPPED_HEADERS = {"content-encoding", "content-length", "transfer-encoding", "connection"}
_cdn_pick: tuple[str | None, float] = (None, float("-inf"))
_cdn_lock = asyncio.Lock()  # 同一页面的几个脚本同时来问时，只试连一次


async def _connect_time(address: str) -> float | None:
    """连上这个地址的 443 端口用了几秒；连不上为 None。"""
    started = time.monotonic()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(address, 443), CDN_PROBE_TIMEOUT)
    except (OSError, TimeoutError):
        return None
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()
    return time.monotonic() - started


async def _cdn_candidates() -> list[str]:
    with contextlib.suppress(OSError):
        found = await asyncio.get_running_loop().getaddrinfo(CDN_HOST, 443, family=socket.AF_INET, type=socket.SOCK_STREAM)
        return list(dict.fromkeys([info[4][0] for info in found] + list(CDN_BACKUPS)))
    return list(CDN_BACKUPS)


async def _cdn_address() -> str | None:
    """连得最快的 CDN 地址（缓存一段时间）；一个都连不上时为 None。"""
    async with _cdn_lock:
        address, picked = _cdn_pick
        if time.monotonic() - picked < (CDN_PICK_TTL if address else CDN_RETRY_AFTER):
            return address
        return await _pick_cdn()


async def _pick_cdn() -> str | None:
    global _cdn_pick
    candidates = await _cdn_candidates()
    times = await asyncio.gather(*(_connect_time(candidate) for candidate in candidates))
    live = sorted((spent, candidate) for spent, candidate in zip(times, candidates) if spent is not None)
    address = live[0][1] if live else None
    _cdn_pick = (address, time.monotonic())
    if len(live) < len(candidates):
        logger.info(f"Heybox CDN: {len(candidates) - len(live)} of {len(candidates)} addresses unreachable, using the fastest of the rest")
    return address


def _via(client: httpx.AsyncClient):
    """路由处理函数：每次加载用一个保持连接的客户端（脚本一个接一个加载；每次新建连接约 1.5 秒，
    总共约 15 秒，而复用一个连接约 7 秒）。"""

    async def handle(route) -> None:
        global _cdn_pick
        address = await _cdn_address()
        selection = _cdn_pick
        url = httpx.URL(route.request.url)
        headers = {"User-Agent": USER_AGENT, "Referer": "https://www.xiaoheihe.cn/"}
        try:
            if address:  # 连这个地址，但 SNI 和证书校验仍按主机名
                response = await client.get(url.copy_with(host=address), headers={**headers, "Host": CDN_HOST}, extensions={"sni_hostname": CDN_HOST})
            else:
                response = await client.get(url, headers=headers)
        except httpx.HTTPError:
            if address and selection == _cdn_pick:  # 旧请求可能在同一地址被重新选中后才失败
                _cdn_pick = (None, time.monotonic())
            await route.continue_()  # 让浏览器自己去试
            return
        headers = {k: v for k, v in response.headers.items() if k.lower() not in DROPPED_HEADERS}
        await route.fulfill(status=response.status_code, headers=headers, body=response.content)

    return handle


async def _fetch_once(heybox_id: str) -> dict:
    async with (
        asyncio.timeout(ANSWER_TIMEOUT / 1000 + PAGE_SPARE),
        httpx.AsyncClient(timeout=FETCH_TIMEOUT / 1000, follow_redirects=True) as client,
        new_page(device_scale_factor=1, viewport={"width": 430, "height": 900}, user_agent=USER_AGENT) as page,
    ):
        await page.route(f"https://{CDN_HOST}/**", _via(client))
        async with page.expect_response(lambda r: OVERVIEW_PATH in r.url, timeout=ANSWER_TIMEOUT) as waiter:
            await page.goto(TOOL_URL.format(heybox_id=heybox_id), wait_until="domcontentloaded", timeout=FETCH_TIMEOUT)
        response = await waiter.value
        return await response.json()


async def fetch_overview(heybox_id: str) -> dict:
    """某个小黑盒 id 的概览；工具页面自己签名并发送请求。

    正常加载约 3 秒就有回答。页面的脚本放在小黑盒的 CDN 上，访问时不时会超时；
    这时应用根本不会去请求数据，所以换一个新页面重试。
    """
    last: Exception | None = None
    for attempt in range(FETCH_ATTEMPTS):
        try:
            payload = await _fetch_once(heybox_id)
        except Exception as e:
            last = e
            logger.info(f"Heybox fetch attempt {attempt + 1} failed: {type(e).__name__}")
            continue
        if payload.get("status") != "ok":
            raise HeyboxRefused(str(payload.get("msg") or "").strip()[:60])
        return payload.get("result") or {}
    raise last or RuntimeError("heybox fetch failed")


def _imported(character_id: int):
    """某个角色下由导入生成的行：官方 seqId 为正，导入的为负。"""
    return (GachaRecord.character_id == character_id, GachaRecord.pos < 0)


def _endfield_official(*columns):
    """对所有成员的官方终末地记录行做 SELECT。"""
    return select(*columns).join(Character, Character.id == GachaRecord.character_id).where(Character.app_code == "endfield", GachaRecord.pos >= 0)


async def _known_names(session: AsyncSession, rows: list[dict]) -> tuple[dict[tuple[str, str], str], dict[str, str]]:
    """rows 用到的 (item_type, name) -> 物品 id，和 pool_id -> 卡池名称（只有卡池表里没有的）。

    先看 wiki 索引，它不认识的名字才查所有成员的官方行：抽卡表上没有按名字的索引，查一次要整张扫一遍。"""
    names, ids = {row["name"] for row in rows} - {PLACEHOLDER_NAME}, {}
    with contextlib.suppress(Exception):
        from plugins import endfield_wiki  # 用到时再取：不依赖插件的加载顺序

        loaded = endfield_wiki._resolver()
        index = loaded[0] if loaded else {}
        for item_type, table in (("char", index.get("operators", {})), ("weapon", index.get("weapons", {}))):
            for item_id, item in table.items():
                if item.get("name") in names and not item_id.startswith("chr_9000"):
                    ids.setdefault((item_type, item["name"]), item_id)
    if unknown := names - {name for _, name in ids}:
        found = await session.execute(
            _endfield_official(GachaRecord.item_type, GachaRecord.char_name, GachaRecord.char_id)
            .where(GachaRecord.char_name.in_(unknown))
            .group_by(GachaRecord.item_type, GachaRecord.char_name, GachaRecord.char_id)
        )
        ids |= {(item_type, name): item_id for item_type, name, item_id in found if item_id}
    pools = {}
    for pool_id in {row["pool_id"] for row in rows}:
        if ef_gacha_pool_data.get_pool(pool_id) is not None:
            continue
        # 按池索引找到一条官方记录就够了，聚合会读完所有成员在这个池里的记录。
        name = await session.scalar(
            _endfield_official(GachaRecord.pool_name).where(GachaRecord.pool_id == pool_id).limit(1)
        )
        if name:
            pools[pool_id] = name
    return ids, pools


def _pool_name(pool_id: str, fallback: str, known: dict[str, str]) -> str:
    local = ef_gacha_pool_data.get_pool(pool_id)
    return (local.pool_name if local else known.get(pool_id)) or fallback or pool_id


_calendar_cache: tuple[object, dict[str, tuple[int, int]]] | None = None
_ark_cache: tuple[object, str | None, PoolIndex] | None = None


def _pool_windows() -> dict[str, tuple[int, int]]:
    """wiki 索引更新时会替换整个日历，只保留当前日历的解析结果。"""
    global _calendar_cache
    windows: dict[str, tuple[int, int]] = {}
    with contextlib.suppress(Exception):
        # 用到时再取：不依赖插件的加载顺序
        from plugins import endfield_wiki

        loaded = endfield_wiki._resolver()
        pools = ((loaded[0] if loaded else {}).get("calendar") or {}).get("pools")
        if not pools:
            return windows
        if _calendar_cache is not None and _calendar_cache[0] is pools:
            return _calendar_cache[1]
        for pool in pools:
            with contextlib.suppress(KeyError, ValueError):
                opened, closed = (datetime.strptime(pool[key], "%Y/%m/%d %H:%M:%S").replace(tzinfo=CN) for key in ("open", "close"))
                windows[pool["id"]] = (int(opened.timestamp()), int(closed.timestamp()))
        _calendar_cache = pools, windows
    return windows


def _game_pools() -> PoolIndex:
    """卡池表更新时整张换掉，同一个版本重新加载也一样：换了就重新整理。"""
    global _ark_cache
    rules = gacha_table_data.rules
    if _ark_cache is None or _ark_cache[0] is not rules or _ark_cache[1] != gacha_table_data.version:
        index = PoolIndex(GamePool(p.gachaPoolId, "" if p.gachaPoolName == rules.generic else p.gachaPoolName,
                                   p.openTime, p.endTime, rules.get(p.gachaPoolId, p.gachaRuleType).kind)
                          for p in rules.pools if not p.gachaTimes)
        _ark_cache = rules, gacha_table_data.version, index
    return _ark_cache[2]


async def _ark_rows(session, character, plan: Plan) -> list[dict]:
    wanted = {row["pool_id"] for row in plan.rows}
    names = dict(  # 官方行里的卡池名称（如“联合行动”），游戏表里很多卡池只有一个通用名
        (await session.execute(
            select(GachaRecord.pool_id, func.max(GachaRecord.pool_name)).where(GachaRecord.pool_id.in_(wanted), GachaRecord.pos >= 0).group_by(GachaRecord.pool_id)
        )).all()
    )
    rows = [
        {
            "character_id": character.id, "item_type": "char", "pool_id": row["pool_id"], "pool_name": names.get(row["pool_id"]) or row["pool_name"],
            "char_id": row["char_id"], "char_name": row["name"], "rarity": row["rarity"], "is_new": row["is_new"], "is_free": False,
            "gacha_ts": row["ts"], "pos": row["pos"],
        }
        for row in plan.rows
    ]
    return rows


async def _plan(session, character, result: dict) -> Plan:
    """该角色的导入计划（按它现有的官方行）。"""
    official = [
        Official(pool_id, name, rarity, int(ts), pos, bool(is_free))
        for pool_id, name, rarity, ts, pos, is_free in await session.execute(
            select(GachaRecord.pool_id, GachaRecord.char_name, GachaRecord.rarity, GachaRecord.gacha_ts, GachaRecord.pos, GachaRecord.is_free)
            .where(GachaRecord.character_id == character.id, GachaRecord.pos >= 0)
        )
    ]
    if character.app_code == "arknights":
        return build_ark_plan(result, _uid(character), official, _game_pools())
    return build_plan(result, str(character.role_id), official, _pool_windows())


async def _rows(session, character, plan: Plan) -> list[dict]:
    """计划对应的数据库行：补上物品 id 和卡池名称（终末地可能要查全部成员的官方行，所以只在真要写入时做）。"""
    if plan.error or not plan.rows:
        return []
    if character.app_code == "arknights":
        return await _ark_rows(session, character, plan)
    ids, pool_names = await _known_names(session, plan.rows)
    return [
        {
            "character_id": character.id,
            "item_type": row["item_type"], "pool_id": row["pool_id"],
            "pool_name": _pool_name(row["pool_id"], row["pool_name"], pool_names),
            "char_id": ids.get((row["item_type"], row["name"]), ""), "char_name": row["name"],
            "rarity": row["rarity"], "is_new": False, "is_free": row["is_free"], "gacha_ts": row["ts"], "pos": row["pos"],
        }
        for row in plan.rows
    ]


def _compared(row: dict) -> tuple:
    """重建前后比较的内容，和 reconcile 从数据库读出的 key 一一对应（明日方舟的计划没有免费抽，按 False）。"""
    return row["pool_id"], row["ts"], row["pos"], row["name"], row.get("is_free", False)


async def _replace(session: AsyncSession, character_id: int, rows: list[dict]) -> None:
    # 和解绑一样先锁角色，避免删完抽卡行后，插入时的外键检查反过来等角色锁。
    locked = await session.execute(select(Character.id).where(Character.id == character_id).with_for_update())
    locked.one()  # 等锁期间可能已经解绑，角色不在就中止这次写入。
    await session.execute(delete(GachaRecord).where(*_imported(character_id)))
    for start in range(0, len(rows), 500):
        await session.execute(insert(GachaRecord), rows[start : start + 500])


async def run_import(session, character, result: dict) -> Plan:
    """用 `result` 重新生成的导入替换该角色之前的导入；成功后提交。"""
    plan = await _plan(session, character, result)
    rows = await _rows(session, character, plan)
    if rows:
        await _replace(session, character.id, rows)
        await session.commit()
    return plan


def _snapshot_key(character: Character) -> str:
    """保存小黑盒回答的文件名里代表角色的部分：终末地是 UID，明日方舟是 ark-UID。"""
    return _uid(character) if character.app_code == "endfield" else f"ark-{_uid(character)}"


def _snapshot_path(owner_id: int, key: str) -> Path:
    return DATA_DIR / f"{owner_id}-{key}.json"


def _keep_raw(owner_id: int, key: str, heybox_id: str, result: dict) -> None:
    """来源记录：导入所依据的小黑盒回答（权限 0600，每个角色一个文件）。"""
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(_snapshot_path(owner_id, key), {"heybox_id": heybox_id, "fetched": time.time(), "result": result},
               ensure_ascii=False)


def _snapshot(owner_id: int, key: str, uid: str) -> dict | None:
    with contextlib.suppress(OSError, ValueError):
        snapshot = json.loads(_snapshot_path(owner_id, key).read_text("utf-8"))
        if str((snapshot.get("result") or {}).get("user_info", {}).get("uid")) == str(uid):
            return snapshot
    return None


@scheduler.scheduled_job(
    "cron", hour=4, minute=45, timezone="Asia/Shanghai", id="heybox_drop_unbound", misfire_grace_time=3600)
async def drop_unbound() -> int:
    """删除已解绑角色的小黑盒回答，返回删了几份。封禁时 bans.erasing 也会调用，不等定时清理。"""
    files = await asyncio.to_thread(lambda: set(DATA_DIR.glob("*.json")))  # 先列文件再查绑定：这中间新导入的不会被误删
    async with get_session() as session:
        rows = await session.execute(
            select(SkUser.owner_id, Character).join(Character, Character.account_id == SkUser.id)
            .where(Character.app_code.in_(GAMES)))
        bound = {_snapshot_path(owner_id, _snapshot_key(character)) for owner_id, character in rows}
    gone = files - bound if bound else set()  # 一个绑定都没有多半是数据库不对，不是大家都解绑了
    for path in gone:
        path.unlink(missing_ok=True)
    if gone:
        logger.info(f"Heybox import: {len(gone)} kept answers of unbound roles removed")
    return len(gone)


async def reconcile(character_id: int, owner_id: int) -> str:
    """用导入时保存的小黑盒回答，重建某个角色的导入。

    从没导入过的角色（没有保存的回答，或者没有导入的行）什么都不会发生。计划不再接受的卡池，
    会失去导入的行：两边重叠的地方以官方行为准。
    """
    async with _write_lock(owner_id), get_session() as session:
        character = await session.scalar(
            select(Character).join(Character.account).where(Character.id == character_id, SkUser.owner_id == owner_id)
        )
        if character is None or character.app_code not in GAMES or not _uid(character):
            return "no role"
        snapshot = await asyncio.to_thread(_snapshot, owner_id, _snapshot_key(character), _uid(character))
        if not snapshot or not isinstance(snapshot.get("result"), dict):
            return "no snapshot"
        key = (GachaRecord.pool_id, GachaRecord.gacha_ts, GachaRecord.pos, GachaRecord.char_name, GachaRecord.is_free)
        before = sorted(tuple(row) for row in await session.execute(select(*key).where(*_imported(character_id))))
        if not before:
            return "nothing imported"
        plan = await _plan(session, character, snapshot["result"])
        if plan.error:
            return "snapshot rejected"
        after = sorted(_compared(row) for row in plan.rows)
        if after == before:
            return "unchanged"
        await _replace(session, character_id, await _rows(session, character, plan))
        await session.commit()
    return f"{len(before)} -> {len(after)} rows"


_due: dict[int, dict[int, str]] = {}  # 成员 → 等待核对的角色编号和快照名


def _with_snapshots(owner_id: int, keys: dict[int, str]) -> list[int]:
    return [role for role, key in keys.items() if os.path.isfile(_snapshot_path(owner_id, key))]


async def _reconcile_later(owner_id: int) -> None:
    await asyncio.sleep(1)  # 写入官方行的事务得先提交
    keys = _due.pop(owner_id)  # 核对期间再来新记录要另排一次
    async with _write_lock(owner_id):
        # 导入先提交再保存快照。必须等它放锁才能排除没有快照的角色。
        pending = await asyncio.to_thread(_with_snapshots, owner_id, keys)
    for attempt in range(RECONCILE_ATTEMPTS):
        if not pending:
            return
        if attempt:
            await asyncio.sleep(RECONCILE_DELAY)  # 先核对完其他角色，重试时不占写锁
        failed = []
        for character_id in pending:
            try:
                outcome = await reconcile(character_id, owner_id)
            except Exception as e:
                failed.append(character_id)
                logger.warning(f"Heybox reconcile attempt {attempt + 1} failed: {type(e).__name__}")
                continue
            if outcome not in ("no role", "no snapshot", "nothing imported", "unchanged"):
                logger.info(f"Heybox import reconciled after new official rows: {outcome}")
        pending = failed


def _schedule_reconcile(owner_id: int, keys: dict[int, str]) -> None:
    if not keys:
        return
    if owner_id in _due:
        _due[owner_id].update(keys)
        return
    _due[owner_id] = keys
    in_background(_reconcile_later(owner_id), "Heybox import: rebuilding after new official rows")


async def _after_official_sync(owner_id: int, status: str, records: int, final: bool, app_code: str = "endfield") -> None:
    rebuild = status in ("success", "partial") and bool(records)
    entry = _waiting(owner_id, app_code) if final else None
    if not rebuild and entry is None:
        return
    async with get_session() as session:
        characters = await _roles(owner_id, session, app_code)
        if rebuild:
            _schedule_reconcile(owner_id, {role.id: _snapshot_key(role) for role in characters})
        if entry is not None:
            roles = {role.id: _uid(role) for role in characters}
    # 查角色期间同时结束的另一次同步可能已经处理了这条记录。
    if entry is not None and _waiting(owner_id, app_code) is entry:
        await _retry_if_bound(owner_id, app_code, entry, roles)


async def _after_ark_sync(owner_id: int, status: str, records: int, final: bool) -> None:
    await _after_official_sync(owner_id, status, records, final, "arknights")


if _after_official_sync not in auto_gacha.sync_listeners:
    auto_gacha.sync_listeners.append(_after_official_sync)
if _after_ark_sync not in ark_gacha.sync_listeners:
    ark_gacha.sync_listeners.append(_after_ark_sync)


def fetch_failure_text(error: Exception) -> str:
    """读不到小黑盒时告诉成员的原因。"""
    if isinstance(error, HeyboxRefused):
        said = f"：{error.args[0]}" if error.args and error.args[0] else ""
        return f"导入失败：小黑盒拒绝了这次查询{said}，没有写入任何数据。请过几分钟再试"
    if isinstance(error, (TimeoutError, httpx.TimeoutException)) or "Timeout" in type(error).__name__:
        return "导入失败：小黑盒的网页连续 3 次没加载出来（小黑盒那边响应慢），没有写入任何数据，请过几分钟再试"
    return f"导入失败：读取小黑盒数据时出错（{type(error).__name__}），没有写入任何数据。请过几分钟再试，一直失败请联系管理员"


def _names(pools: list[str]) -> str:
    """回复里提到的卡池，最多写三个名字。"""
    return "、".join(f"「{name}」" for name in pools[:3]) + (f"等 {len(pools)} 个卡池" if len(pools) > 3 else "")


def summary(plan: Plan, app_code: str) -> str:
    game = GAMES[app_code]
    record = "/zmd抽卡记录" if app_code == "endfield" else "/mrfz抽卡记录"
    if plan.error:
        return f"导入失败：{plan.error}"
    lines = []
    if plan.imported:
        first = min(row["ts"] for row in plan.rows)
        lines.append(
            f"小黑盒导入完成：补回 {len(plan.imported)} 个卡池、{sum(p.pulls for p in plan.imported)} 抽、"
            f"{sum(p.six_stars for p in plan.imported)} 个六星，最早到 {datetime.fromtimestamp(first, CN):%Y-%m-%d}"
        )
        # 明日方舟：每个卡池最后一个 6 星之后的 5 星小黑盒也没有记
        vague = "四星" if app_code == "endfield" else "三星、四星和部分五星"
        lines.append(f"{vague}没记是哪个干员，发 {record} 查看")
        if partial := [p.pool_name for p in plan.imported if p.partial]:
            lines.append(f"{_names(partial)}只补了官方查不到的前半段")
    else:
        lines.append(
            f"小黑盒里没有更早的记录，无需导入（小黑盒 {plan.heybox_pulls} 抽，我这里已有 {plan.official_pulls} 抽）。"
            f"如果小黑盒很久没更新，先在小黑盒的{game}「抽卡分析」里点一次更新再试"
        )
    if plan.estimated:
        # 几个卡池同时开放轮流抽过，或有些抽没记卡池：按小黑盒显示的保底计数估算
        lines.append(f"{_names(plan.estimated)}的六星抽数是估算的，小黑盒没记全先后")
    unrecorded = Counter(name for pool in plan.skipped if pool.skipped == UNRECORDED for name in pool.pool_name.removesuffix("所在的卡池").split("、"))
    if unrecorded:
        sixes = [name + (f"×{count}" if count > 1 else "") for name, count in unrecorded.items()]  # 同一个干员出了几次就写几次
        more = f"等 {sum(unrecorded.values())} 个" if len(sixes) > 5 else ""
        lines.append(f"没法补的六星：{'、'.join(sixes[:5])}{more}（小黑盒没记是哪个卡池抽的）")
    if plan.saved and plan.imported:  # 一个都没补的，上面已经说了无需导入
        lines.append(f"已保存的 {plan.saved} 个卡池跳过")
    left: dict[str, list[str]] = {}  # 没导入的卡池按原因合并，一个原因最多一行
    for pool in plan.skipped:
        left.setdefault(pool.skipped, []).append(pool.pool_name)
    lines += [f"未导入{_names(pools)}：{why}" for why, pools in left.items() if why != UNRECORDED]
    return "\n".join(lines)


@dataclass(frozen=True)
class GameImport:
    """一款游戏的导入结果。"""

    outcome: str  # imported、nothing、no_role、no_data、mismatch、cooldown、failed
    text: str  # 给成员的话
    heybox_uid: str = ""  # 小黑盒账号绑定的这款游戏的 UID，读到数据时才有
    role_id: int = 0  # 导入到的角色，读到数据且 UID 对上时才有
    role_name: str = ""  # 这个角色在回复里的叫法


def _role_name(character: Character) -> str:
    """回复里怎么叫这个角色：昵称；明日方舟加上区服（同一账号可能官服、bilibili服各有一个同名角色）。"""
    if character.app_code == "endfield":
        return character.nickname
    return f"{character.nickname}（{ark_server(character.channel_master_id, character.server_name)}）"


def _expire_run(key: tuple[int, str], at: float) -> None:
    """定时回调可能比下一次成功导入更晚执行，只清理该次冷却。"""
    if _last_run.get(key) == at:
        del _last_run[key]


async def _fetch_game(app_code: str, user_id: int, heybox_id: str) -> GameImport | dict:
    """返回可供导入的网页数据，或无须写入的最终结果。"""
    game = GAMES[app_code]
    now = time.time()
    wait = COOLDOWN - (now - _last_run.get((user_id, app_code), 0))
    if wait > 0:
        logger.info(f"Heybox import ({app_code}) skipped: imported {int(COOLDOWN - wait)} s ago")
        return GameImport("cooldown", COOLDOWN_HINT.format(minutes=int(wait // 60) + 1))
    try:
        result = await (fetch_overview if app_code == "endfield" else _ark_analysis)(heybox_id)
    except HeyboxLoginExpired:
        return GameImport("failed", LOGIN_LOST)
    except Exception as e:
        # 小黑盒 id 会出现在 Playwright 的调用日志里（所以只记第一行），网络出错时第一行的网址里也有
        said = re.sub(r"\d{5,}", "<id>", next(iter(str(e).splitlines()), ""))
        logger.warning(f"Heybox fetch ({app_code}) failed: {type(e).__name__}: {said[:120]}")
        return GameImport("failed", fetch_failure_text(e))
    if not _has_data(app_code, result):
        logger.info(f"Heybox import ({app_code}) skipped: no data for this game on the Heybox account")
        return GameImport("no_data", NO_DATA_SKIP.format(game=game))
    return result


async def _sync_first(session: AsyncSession, owner_id: int, character: Character) -> None:
    """先拉这个角色官方最新的记录：他今天抽的小黑盒有、这里还没有的话，会被当成对不上，或者当成更早的补进来。"""
    app_code, token = character.app_code, await session.scalar(select(SkUser.access_token).where(SkUser.id == character.account_id))
    if not token:
        return
    key = _snapshot_key(character)
    role = SimpleNamespace(
        id=character.id, uid=character.uid, role_id=character.role_id, channel_master_id=character.channel_master_id, access_token=token)
    await session.rollback()  # 请求期间不持有事务
    try:
        async with asyncio.timeout(SYNC_WAIT):
            added = await (auto_gacha if app_code == "endfield" else ark_gacha).sync_role(owner_id, role, token)
        if added and not isinstance(added, str):
            _schedule_reconcile(owner_id, {role.id: key})  # 导入写不成时也要按新的官方记录重建
    except Exception as e:  # 拉不了就按已有的导，每晚的同步会补上
        logger.info(f"Heybox import ({app_code}): official rows not fetched first ({type(e).__name__})")
    await session.refresh(character)


async def _import_game(app_code: str, user_id: int, heybox_id: str, result: dict) -> GameImport:
    """同一成员的写入和快照须一起完成，重建才能读到一致的数据。"""
    game = GAMES[app_code]
    async with _write_lock(user_id):
        try:
            heybox_uid = str((result.get("user_info") or {}).get("uid"))
            async with get_session() as session:
                roles = await _roles(user_id, session, app_code)
                if not roles:
                    return GameImport("no_role", NO_ROLE_SKIP.format(game=game))
                character = next((role for role in roles if _uid(role) == heybox_uid), None)
                if character is None:
                    logger.info(f"Heybox import ({app_code}) skipped: no matching UID")
                    return GameImport("mismatch", MISMATCH.format(game=game), heybox_uid)
                # 提交后 ORM 对象过期，快照和回复只用普通值。
                key, role_id, role_name = _snapshot_key(character), character.id, _role_name(character)
                await _sync_first(session, user_id, character)
                plan = await run_import(session, character, result)
        except Exception as e:
            logger.opt(exception=True).error(f"Heybox import ({app_code}) failed while building or writing rows: {type(e).__name__}: {e}")
            return GameImport("failed", WRITE_FAILED)
        if plan.rows and not plan.error:
            run_key = user_id, app_code
            _last_run[run_key] = at = time.time()
            asyncio.get_running_loop().call_later(COOLDOWN, _expire_run, run_key, at)
            try:
                await asyncio.to_thread(_keep_raw, user_id, key, heybox_id, result)
            except Exception as e:
                logger.warning(f"Heybox import ({app_code}): the raw answer was not kept ({type(e).__name__})")
    logger.info(
        f"Heybox import ({app_code}): error={plan.error[:16] or None} pools={len(plan.imported)} rows={len(plan.rows)} "
        f"skipped={len(plan.skipped)} heybox_pulls={plan.heybox_pulls} official_pulls={plan.official_pulls}"
    )
    if plan.error:
        return GameImport("failed", summary(plan, app_code), heybox_uid)
    return GameImport("imported" if plan.imported else "nothing", summary(plan, app_code), heybox_uid, role_id, role_name)


async def _import_games(user_id: int, heybox_id: str, apps: list[str]) -> dict[str, GameImport]:
    """两款游戏共用一次排队额度，全部取完再写，避免第二款排队超时却已导入第一款。"""
    remaining: float = QUEUE_WAIT
    read: dict[str, GameImport | dict] = {}
    for app in apps:
        async with _queued(app, remaining) as remaining:
            read[app] = await _fetch_game(app, user_id, heybox_id)

    return {
        app: result if isinstance(result, GameImport) else await _import_game(app, user_id, heybox_id, result)
        for app, result in read.items()
    }


def heybox_id_in(text: str) -> str:
    """成员发来的文字里的小黑盒 ID：全角数字也认，前后带别的字也行（"ID：12345678"）；
    链接里的 user_id 优先，否则要正好一串 4–12 位数字，几串时不猜。"""
    text = unicodedata.normalize("NFKC", text)
    if found := LINK_ID.search(text):
        return found.group(1)
    runs = ID_RUN.findall(text)
    return runs[0] if len(runs) == 1 else ""


@command("导入小黑盒", rule=lambda asked: True)  # 名字够长，不会误触发："/导入小黑盒ID12345678"、"/导入小黑盒：12345678" 也要回答
async def import_pulls(asked: Asked, user_id: MemberId, session: AsyncSession) -> None:
    """同一个小黑盒 ID 依次导入终末地和明日方舟，一条回复写两款游戏的结果。"""
    heybox_id = heybox_id_in(asked.text)
    if not heybox_id:
        logger.info(f"Heybox import refused: usage ({'no text' if not asked.text else 'no single id in the text'})")  # 只记类别，不记成员填的内容
        await finish(USAGE)
    games = await _games(user_id, session)
    await session.rollback()  # 排队前归还数据库连接
    if games is None:
        logger.info("Heybox import refused: not bound")
        await finish(await not_bound(user_id, NOT_BOUND), at_sender=True)
    if not any(games.values()):
        logger.info("Heybox import refused: no role in either game")
        await finish(NO_ROLE, at_sender=True)
    if any(heybox_id in uids.values() for uids in games.values()):
        logger.info("Heybox import refused: the game UID was given")
        await finish(GAME_UID_GIVEN, at_sender=True)
    if user_id in _running:
        logger.info("Heybox import refused: this member's import is still running")
        await finish(STILL_RUNNING, at_sender=True)
    _running.add(user_id)
    try:
        apps = [app for app, roles in games.items() if roles]
        names = "和".join(GAMES[app] for app in apps)
        waiting = any(_page_lock(app).locked() for app in apps)
        await answer(RECEIVED.format(games=names) + (QUEUED if waiting else ""), at_sender=True)
        try:
            imported = await _import_games(user_id, heybox_id, apps)
        except ImportBusy:
            logger.info(f"Heybox import refused: waited {QUEUE_WAIT} s for other imports")
            await finish(TOO_MANY.format(QUEUE_WAIT // 60), at_sender=True)
        results = {
            app: imported[app] if app in imported else GameImport("no_role", NO_ROLE_SKIP.format(game=game))
            for app, game in GAMES.items()
        }
        # 在 _remember 之前：要看上次 UID 对不上时他有哪些角色；仍在 _running 里，自动再导入不会同时开始
        async with get_session() as notes_session:
            notes = {app: await _role_note(notes_session, user_id, app, result) for app, result in results.items()}
    finally:
        _running.discard(user_id)
    _remember(user_id, heybox_id, results, games, asked.message)
    await answer(_told(results, {app: note for app, (note, _) in notes.items()}), at_sender=True)
    if offers := {app: offer for app, (_, offer) in notes.items() if offer is not None}:
        # 无文字兜底：回复里已经写了想切换发什么
        await send_buttons(SWITCH_CARD, _switch_rows(offers))


def _told(results: dict[str, GameImport], notes: dict[str, str]) -> str:
    """两款游戏的结果写成一条回复；notes 接在各游戏那段后面。"""
    outcomes = {app: result.outcome for app, result in results.items()}
    lines = [f"【{GAMES[app]}】{result.text}{notes[app]}" for app, result in results.items()]
    if all(outcome in ("no_data", "no_role") for outcome in outcomes.values()):  # 有角色的游戏一个都没读到：多半填错了 ID
        lines.append(NOTHING_READ)
    if mismatched := [app for app, outcome in outcomes.items() if outcome == "mismatch"]:
        lines.append(RETRY_HINT.format(games="和".join(GAMES[app] for app in mismatched)))
    text = "\n\n".join(lines)
    if mismatched and all(outcome in ("mismatch", "no_data", "no_role", "failed") for outcome in outcomes.values()):  # 一款也没导入
        text = f"{IMPORT_FAILED}\n{text}"
    return text


# ── 导入到的不是默认角色 ───────────────────────────────────────────────

SWITCHED = "\n我已把你的{game}默认角色切换为 {name}，{record} 和 {board} 现在看的就是它；想换回原来的角色发 {switch}"
OTHER_ROLE = "\n记录导入到了你的另一个{game}角色 {name}，默认角色没变，{record} 看的还是默认角色；想切换可以发 {switch}"
NO_DEFAULT = "\n记录导入到了你的{game}角色 {name}；你还没有设置{game}默认角色，{record} 要设置后才能看，想设成它可以发 {switch}"
SWITCH_CARD = "要切换默认角色可以点这里"
COMMANDS = {  # 抽卡记录、欧非榜、切换默认角色
    "endfield": ("/zmd抽卡记录", "/zmd欧非榜", "/skl切换终末地角色"),
    "arknights": ("/mrfz抽卡记录", "/mrfz欧非榜", "/skl切换方舟角色"),
}
Offer = tuple[int, str]  # 可以切换过去的角色：/skl切换…角色 的序号，昵称


async def _switched(session, owner_id: int, app_code: str, result: GameImport) -> str:
    """把这款游戏的默认角色换成导入到的角色。换了返回告诉成员的那句，没换为空。"""
    try:
        switched = await switch_default(session, owner_id, result.role_id, app_code)
    except Exception as e:  # 导入已经写好了：换不了默认角色，也照样告诉成员导入的结果
        logger.warning(f"Heybox import ({app_code}): default role not switched ({type(e).__name__})")
        return ""
    if not switched:
        return ""
    record, board, switch = COMMANDS[app_code]
    return SWITCHED.format(game=GAMES[app_code], name=result.role_name, record=record, board=board, switch=switch)


async def _other_role(session, owner_id: int, app_code: str, role_id: int) -> tuple[Offer, bool] | None:
    """这个角色不是成员这款游戏的默认角色时：它的序号和昵称，成员有没有默认角色。"""
    try:
        others = await other_roles(session, owner_id, app_code)
        offer = next(((number, role.nickname) for number, role in others if role.id == role_id), None)
        return None if offer is None else (offer, await default_role(session, owner_id, app_code) is not None)
    except Exception as e:  # 只是提醒：查不了就不提
        logger.warning(f"Heybox import ({app_code}): roles not looked up for the default-role note ({type(e).__name__})")
        return None


async def _role_note(session, owner_id: int, app_code: str, result: GameImport) -> tuple[str, Offer | None]:
    """手动导入后接在这款游戏那段后面的话，和要给的切换按钮。UID 对不上之后新绑的角色这次对上了：
    同自动再导入，换成默认角色。其余补回了记录、却不在默认角色上的：只提醒，给切换按钮（还没有默认角色时也不替他设）。"""
    if result.outcome not in ("imported", "nothing"):
        return "", None
    entry = _waiting(owner_id, app_code)
    if entry is not None and result.role_id not in entry.games[app_code][1] and (text := await _switched(session, owner_id, app_code, result)):
        return text, None
    if result.outcome != "imported" or (other := await _other_role(session, owner_id, app_code, result.role_id)) is None:
        return "", None
    offer, has_default = other
    record, _, switch = COMMANDS[app_code]
    note = OTHER_ROLE if has_default else NO_DEFAULT
    return note.format(game=GAMES[app_code], name=result.role_name, record=record, switch=switch), offer


def _switch_rows(offers: dict[str, Offer]) -> Rows:
    """切换按钮，一款游戏一行。"""
    named = len(offers) > 1  # 两款都有时标签带上游戏名：两边的昵称常常一样
    return [
        [(f"切换到 {GAMES[app_code]} {nickname}" if named else f"切换到 {nickname}", f"{COMMANDS[app_code][2]} {number}")]
        for app_code, (number, nickname) in offers.items()
    ]


# ── UID 对不上：成员绑上另一个账号后自动再导入 ─────────────────────────────

STILL_MISMATCH = "你刚绑定的账号里也没有小黑盒绑定的那个{game}角色，{game}还是没有导入"
RETRIED = "你刚绑定的账号对上了小黑盒，我已自动重新导入：\n【{game}】{text}"
RETRY_FAILED = "我自动重新导入{game}时没成功：{text}"
RETRY_BUSY = f"自动重新导入{{game}}时排队超时，请稍后再发一次 {COMMAND}"
RETRYING = "Heybox import: the second try after a new binding"


@dataclass
class Mismatch:
    """一次 UID 对不上的 /导入小黑盒。"""

    heybox_id: str
    games: dict[str, tuple[str, frozenset[int]]]  # 游戏 -> (小黑盒账号绑定的游戏 UID, 当时成员这款游戏的角色 id)
    asked: Message  # 成员发的那条指令：自动再导入的结果作为对它的回复
    at: float


_mismatches: dict[int, Mismatch] = {}  # 成员 id -> 最近一次；只在内存里
_retry_turns: dict[int, asyncio.Lock] = {}  # 成员 id -> 他的自动再导入轮流用的锁
_retry_users: Counter[int] = Counter()  # 在用或在等这把锁的自动再导入个数，为 0 时删掉锁


@contextlib.asynccontextmanager
async def _retry_turn(owner_id: int):
    """同一成员的自动再导入一个接一个：两款游戏先后同步完时，后一款等前一款做完，不会被当成手动导入跳过。
    不同成员之间由 _queued 排队。"""
    _retry_users[owner_id] += 1
    try:
        async with _retry_turns.setdefault(owner_id, asyncio.Lock()):
            yield
    finally:
        _retry_users[owner_id] -= 1
        if not _retry_users[owner_id]:
            del _retry_users[owner_id], _retry_turns[owner_id]


def _remember(owner_id: int, heybox_id: str, results: dict[str, GameImport], roles: dict[str, dict[int, str]],
              asked: Message) -> None:
    """记下这次哪些游戏 UID 对不上（替换之前的记录）；导入成功的游戏不用再等。能回复这条指令的时间从收到它时算起。"""
    for app_code, result in results.items():
        if result.outcome in ("imported", "nothing"):
            _forget_game(owner_id, app_code)
    games = {app_code: (result.heybox_uid, frozenset(roles[app_code])) for app_code, result in results.items() if result.outcome == "mismatch"}
    if games:
        _mismatches[owner_id] = Mismatch(heybox_id, games, asked, asked.ticket.arrived)


def _waiting(owner_id: int, app_code: str) -> Mismatch | None:
    """成员这款游戏还在等自动再导入的那次记录；过期的记录顺手删掉。"""
    now = time.time()
    for owner, entry in list(_mismatches.items()):
        if now - entry.at > RETRY_WINDOW:
            del _mismatches[owner]
    entry = _mismatches.get(owner_id)
    return entry if entry is not None and app_code in entry.games else None


def _forget_game(owner_id: int, app_code: str, entry: Mismatch | None = None) -> None:
    """这款游戏不用再等了：从 entry（默认成员现在的记录）里删掉，删空了就删记录。"""
    entry = _mismatches.get(owner_id) if entry is None else entry
    if entry is not None:
        entry.games.pop(app_code, None)
        if not entry.games and _mismatches.get(owner_id) is entry:
            del _mismatches[owner_id]


async def _retry_if_bound(owner_id: int, app_code: str, entry: Mismatch, roles: dict[int, str]) -> None:
    """成员绑上了小黑盒的角色就再导入，绑了别的角色就告诉他一次。"""
    heybox_uid, known = entry.games[app_code]
    if heybox_uid in roles.values():
        in_background(_retry(owner_id, app_code, entry), RETRYING)
    elif roles.keys() - known:
        _forget_game(owner_id, app_code, entry)
        await _report(entry.asked, STILL_MISMATCH.format(game=GAMES[app_code]))


async def _retry(owner_id: int, app_code: str, entry: Mismatch) -> None:
    """用 entry 记下的小黑盒 ID 再导入这款游戏，结果回复在成员发指令的地方。记录已换成新的一次、
    或手动导入正在进行时不做：手动导入成功了会清掉记录。"""
    async with _retry_turn(owner_id):
        if _waiting(owner_id, app_code) is not entry or owner_id in _running:
            return
        _running.add(owner_id)
        try:
            logger.info(f"Heybox import ({app_code}): retrying after a new binding")
            text = await _retried(owner_id, app_code, entry.heybox_id)
        except Exception as e:
            logger.opt(exception=True).error(f"Heybox import ({app_code}) retry failed: {type(e).__name__}")
            text = RETRY_FAILED.format(game=GAMES[app_code], text=f"程序出错，问题已记录，请稍后再发一次 {COMMAND}")  # 不知道出错前写没写入
        finally:
            _running.discard(owner_id)
            _forget_game(owner_id, app_code, entry)
    await _report(entry.asked, text)


async def _retried(owner_id: int, app_code: str, heybox_id: str) -> str:
    """再导入一款游戏；导入到的角色不是默认角色就换成默认。返回告诉成员的话。"""
    game = GAMES[app_code]
    try:
        result = (await _import_games(owner_id, heybox_id, [app_code]))[app_code]
    except ImportBusy:
        return RETRY_BUSY.format(game=game)
    if result.outcome not in ("imported", "nothing"):
        return RETRY_FAILED.format(game=game, text=result.text)
    async with get_session() as session:
        return RETRIED.format(game=game, text=result.text) + await _switched(session, owner_id, app_code, result)


async def _report(asked: Message, text: str) -> None:
    """在成员发指令的地方告诉他，算作对那条指令的回答：不让我主动发言的群里也说得出。群里发不出去时改为私聊。"""
    try:
        with answering(asked):
            try:
                await answer(text, at_sender=True)
            except NotSent as e:
                if not asked.in_group:
                    raise
                logger.info(f"Heybox import: retry reply not delivered in the group ({e}); trying privately")
                await whisper(asked.sender.id, text)
    except NotSent as e:
        logger.warning(f"Heybox import: retry reply not delivered ({e})")


# ── 明日方舟：机器人用一个登录了的小黑盒账号去读 ─────────────────────────
#
# 明日方舟的“抽卡分析”只回答已登录的小黑盒账号（终末地的公开概览不用登录）。机器人保存一个专门账号的
# 登录状态（LOGIN_FILE，0600，绝不打印）；成员发 /导入小黑盒 小黑盒ID 时，带着它打开工具页面，
# 取页面自己发出的请求的回答。小黑盒的网页每次打开都会调用 account/restore_login，它把登录凭证换发成
# 从那时起再有效 7 天；机器人每天早晚各打开一次（renew_login），登录就一直有效。续不上或已失效时私聊告诉超级用户，
# 由他们私聊发 /小黑盒登录 重新扫码。

ARK_TOOL_HOME = "https://web.xiaoheihe.cn/game/arknights/card_statistic"
ARK_TOOL_URL = ARK_TOOL_HOME + "?user_id={heybox_id}"
RESTORE_PATH = "/account/restore_login"
RENEW_WARN = 2 * 86400  # 自动续期失败、离到期不到这么久时提醒超级用户
ARK_TIMEOUT = 45000  # 明日方舟的页面脚本多，小黑盒的脚本服务器慢的时候要二十秒以上才加载完
RENEW_TIMEOUT = 90000  # 续期没人在等，可以等更久
RENEW_ATTEMPTS = 3
RENEW_RETRY = 600  # 续期失败后隔多少秒再试
ARK_ANALYSIS_PATH = "/game/ark/lottery_analysis"
OPEN_IN_APP = "https://web.xiaoheihe.cn/open_inapp**"
LOGIN_URL = "https://login.xiaoheihe.cn/"
LOGIN_FILE = DATA_DIR / "login" / "state.json"
LOGIN_LIMITS_FILE = LOGIN_FILE.with_name("cooldowns.json")
LOGIN_RETRY = 10 * 60  # 登录页没准备好或提醒没送达时，只等十分钟
LOGIN_COOKIE = "user_pkey"  # 扫码登录成功后才有的 cookie
OWN_ID_COOKIE = "user_heybox_id"  # 登录的那个小黑盒账号自己的 id
DEVICE_COOKIE = "x_xhh_tokenid"  # 登录页的设备标识脚本跑完才有，没有它登录接口直接拒绝
# 所有者自己放的机器人专用小黑盒账号（权限 600，三行：区号、手机号、密码），绝不打印、不写日志。
CREDENTIALS = Path.home() / ".config" / "heybox" / "login"
PASSWORD_LOGIN_EVERY = 6 * 3600  # 密码登录隔多久才再试一次：登不上时不反复提交密码
PASSWORD_LOGIN_WAIT = 30  # 提交后等登录完成的秒数
# 账号接口还认这份登录时，抽卡分析也可能单独回 relogin「请重新登录」，续期续不回来，只能重新扫码。
LOGIN_ASKED = ("login", "relogin")
LOGIN_WAIT = 150  # 等扫码的秒数（二维码约 2 分钟内有效）
QR_CANVAS = ".login-qr-panel canvas"  # 页面背景也是一张 canvas
LOGIN_LOST_REPEAT = 6 * 3600  # 登录失效的私聊提醒，隔多久才再发一次
DESKTOP_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
LOGIN_LOST = "暂时导入不了：我读取小黑盒用的登录已失效，已通知管理员重新登录，请过段时间再试"
LOGIN_LOST_NOTICE = "小黑盒登录已失效，成员现在用 /导入小黑盒 导入不了明日方舟。请私聊机器人发送 /小黑盒登录，用机器人专用的小黑盒账号扫码"
RENEW_FAILING = "小黑盒登录这几天没能自动续期，{until} 到期；到期后成员用 /导入小黑盒 导入不了明日方舟。可以私聊机器人发送 /小黑盒登录 重新扫码"
# 小黑盒把登录和登录时的浏览器绑在一起：换一种浏览器标识去读，抽卡分析就回 relogin。登录、读取、续期用同一套。
LOGIN_BROWSER = {"device_scale_factor": 1, "viewport": {"width": 1280, "height": 900}, "user_agent": DESKTOP_AGENT}
QR_DRAWN = (  # 二维码画好之前是空白的：数一数深色像素
    "c => { try { const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0;"
    " for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 0 && d[i] < 100) n++; return n; } catch (e) { return 9999; } }"
)

LOGIN_PRIVATELY = "请私聊机器人发送 /小黑盒登录：登录二维码不能发在群里"
LOGIN_BUSY = "有人正在导入，请稍后再发"
LOGIN_NO_PAGE = "小黑盒的登录页面没有加载出来，请稍后再发 /小黑盒登录"
LOGIN_SCAN = "请用机器人专用的小黑盒账号，在小黑盒 App 里扫码并确认登录（约 2 分钟内有效）"
LOGIN_NOT_SCANNED = "没有等到扫码，二维码已失效。需要时再发 /小黑盒登录"
LOGIN_DONE = "小黑盒登录成功（凭证 {:%m-%d %H:%M} 到期）。机器人每天早晚自动续期，一般不用再扫码；续不上时会私聊提醒你"
_notice_lock = asyncio.Lock()  # 续期释放导入锁后也会发提醒，等发送结果时不能再发一次


def _load_login_limits() -> tuple[float, float]:
    """只存下次允许提交密码和发送提醒的时间，短暂失败也能跨重启限频。"""
    try:
        times = json.loads(LOGIN_LIMITS_FILE.read_text("utf-8"))
        if not isinstance(times, list) or len(times) != 2 or not all(
            type(t) in (int, float) and math.isfinite(t) and t >= 0 for t in times
        ):
            raise ValueError
        return times[0], times[1]
    except FileNotFoundError:
        return 0.0, 0.0
    except (OSError, ValueError, OverflowError) as e:
        logger.warning(f"Heybox login cooldowns unreadable: {type(e).__name__}")
        return 0.0, 0.0


_password_after, _notice_after = _load_login_limits()


def _save_login_limits() -> bool:
    """用同一次原子替换保存两个时间，避免提交密码后重启丢失冷却期。"""
    try:
        LOGIN_LIMITS_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_json(LOGIN_LIMITS_FILE, [_password_after, _notice_after])
        return True
    except OSError as e:
        logger.warning(f"Heybox login cooldowns not saved: {type(e).__name__}")
        return False


class HeyboxLoginExpired(Exception):
    """机器人保存的小黑盒登录已失效，或者还没有登录过。"""


def _login_expires(state: dict) -> float:
    """登录 cookie 的过期时间（unix 秒）；没有登录时为 0。"""
    return max((float(c.get("expires") or 0) for c in state.get("cookies") or [] if c.get("name") == LOGIN_COOKIE), default=0.0)


def _saved_login() -> dict:
    """存着的登录状态。没登录过、文件读不了或坏了，都和登录失效一样处理：重新登录，不行就提醒超级用户。"""
    try:
        state = json.loads(LOGIN_FILE.read_text("utf-8"))
        if isinstance(state, dict):
            return state
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        logger.warning(f"Heybox login file unreadable: {type(e).__name__}")
    raise HeyboxLoginExpired  # 不在 except 里抛：解析错误里带着文件的内容


def _save_login(state: dict) -> None:
    LOGIN_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(LOGIN_FILE, state)


def _credentials() -> tuple[str, str, str] | None:
    """（区号，手机号，密码）；没放文件或不是三行时为 None。区号写成 +01 也认。"""
    try:
        lines = [line.strip() for line in CREDENTIALS.read_text("utf-8").splitlines() if line.strip()]
    except (OSError, UnicodeError):
        return None
    if len(lines) != 3:
        return None
    return "+" + lines[0].lstrip("+").lstrip("0"), lines[1], lines[2]


def _area_option(options: list[str], area: str) -> int | None:
    """登录页区号下拉里该选第几项。+1 有两个国家共用，账号是美国号码。"""
    matches = [i for i, text in enumerate(options) if text.strip().endswith(f" {area}")]
    return next((i for i in matches if "美国" in options[i]), matches[0] if matches else None)


async def password_login() -> bool:
    """用本机存的账号密码走一次网页的密码登录，成功就存下新登录。

    没放账号、刚试过、或者登不上（密码不对、小黑盒要验证码）都返回 False，由调用方提醒超级用户扫码。"""
    global _password_after
    if time.time() < _password_after:
        return False
    wanted = _credentials()
    if wanted is None:
        return False
    area, phone, password = wanted
    state: dict = {}
    try:
        async with (
            asyncio.timeout(RENEW_TIMEOUT / 1000 + PASSWORD_LOGIN_WAIT),
            httpx.AsyncClient(timeout=FETCH_TIMEOUT / 1000, follow_redirects=True) as client,
            new_page(**LOGIN_BROWSER) as page,
        ):
            await page.route(f"https://{CDN_HOST}/**", _via(client))
            await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
            await page.locator(".login-page__tab", has_text="密码登录").click(timeout=15000)
            for second in range(21):
                if second:
                    await asyncio.sleep(1)
                cookies = await page.context.cookies(LOGIN_URL)
                if any(c.get("name") == DEVICE_COOKIE and c.get("value") for c in cookies):
                    break
            else:
                _password_after = time.time() + LOGIN_RETRY
                _save_login_limits()
                return False
            index = _area_option(await page.locator("#login-phone-field-prefix option").all_inner_texts(), area)
            if index is None:
                raise ValueError("area code not offered")
            await page.select_option("#login-phone-field-prefix", index=index)
            await page.get_by_placeholder("请输入手机号码").fill(phone)
            await page.get_by_placeholder("请输入密码").fill(password)
            _password_after = time.time() + PASSWORD_LOGIN_EVERY
            if not _save_login_limits():
                _password_after = time.time() + LOGIN_RETRY
                return False
            await page.locator(".login-password-form__submit").click()
            deadline = time.monotonic() + PASSWORD_LOGIN_WAIT
            while time.monotonic() < deadline and not _login_expires(state):
                await asyncio.sleep(1)
                state = {"cookies": await page.context.cookies(LOGIN_URL)}
            if _login_expires(state):
                await asyncio.sleep(2)  # 让登录后的跳转把 cookie 写完
                state = await page.context.storage_state()
        if not _login_expires(state):
            logger.warning("Heybox password login failed: not accepted")
            return False
        await asyncio.to_thread(_save_login, state)
    except Exception as e:  # 只记类型：Playwright 的报错里会带上填进去的内容
        logger.warning(f"Heybox password login failed: {type(e).__name__}")
        if time.time() >= _password_after:  # 还没提交就出错（登录页没加载出来）：不让每次导入都再开一遍登录页
            _password_after = time.time() + LOGIN_RETRY
            _save_login_limits()
        return False
    logger.info("Heybox login made again with the stored account")
    return True


async def _tell_login_lost() -> None:
    global _notice_after
    async with _notice_lock:
        if time.time() < _notice_after:
            return
        told = await tell_superusers(LOGIN_LOST_NOTICE, "Heybox import")
        _notice_after = time.time() + (LOGIN_LOST_REPEAT if told else LOGIN_RETRY)
        _save_login_limits()


async def _fetch_ark_once(heybox_id: str) -> dict:
    async with (
        asyncio.timeout(ARK_TIMEOUT / 1000 + PAGE_SPARE),
        httpx.AsyncClient(timeout=FETCH_TIMEOUT / 1000, follow_redirects=True) as client,
        new_page(**LOGIN_BROWSER, storage_state=_saved_login()) as page,
    ):
        await page.route(f"https://{CDN_HOST}/**", _via(client))
        # 网页版会跳到“请在 App 中打开”，跳走会中断还没回来的请求；回 204，浏览器就留在原页面
        await page.route(OPEN_IN_APP, lambda route: route.fulfill(status=204))
        async with page.expect_response(lambda r: ARK_ANALYSIS_PATH in r.url, timeout=ARK_TIMEOUT) as waiter:
            await page.goto(ARK_TOOL_URL.format(heybox_id=heybox_id), wait_until="domcontentloaded", timeout=ARK_TIMEOUT)
        payload = await (await waiter.value).json()
        state = await page.context.storage_state()
    if payload.get("status") == "ok" and _login_expires(state):
        await asyncio.to_thread(_save_login, state)  # 小黑盒可能换发了 cookie
    return payload


async def fetch_ark_analysis(heybox_id: str) -> dict:
    """某个小黑盒 id 的明日方舟抽卡分析，用机器人保存的小黑盒登录读取；页面加载不出来时换新页面重试。"""
    last: Exception | None = None
    for attempt in range(FETCH_ATTEMPTS):
        try:
            payload = await _fetch_ark_once(heybox_id)
        except HeyboxLoginExpired:
            raise
        except Exception as e:
            last = e
            logger.info(f"Heybox fetch attempt {attempt + 1} failed: {type(e).__name__}")
            continue
        if payload.get("status") in LOGIN_ASKED:
            raise HeyboxLoginExpired
        if payload.get("status") != "ok":
            raise HeyboxRefused(str(payload.get("msg") or "").strip()[:60])
        return payload.get("result") or {}
    raise last or RuntimeError("heybox fetch failed")


async def _ark_analysis(heybox_id: str) -> dict:
    """登录失效时先用本机存的账号密码重新登录再读一次，还不行才提醒超级用户。"""
    try:
        return await fetch_ark_analysis(heybox_id)
    except HeyboxLoginExpired:
        logger.warning("Heybox import: the saved Heybox login is missing or expired")
        if await password_login():
            with contextlib.suppress(HeyboxLoginExpired):
                return await fetch_ark_analysis(heybox_id)
        await _tell_login_lost()
        raise


async def _tool_asks_login() -> bool:
    """用登录账号自己的 id 读一次抽卡分析，看它是不是要求重新登录；存着的登录读不了也算。"""
    try:
        cookies = _saved_login().get("cookies") or []
        own = next((str(c.get("value")) for c in cookies if c.get("name") == OWN_ID_COOKIE), "")
        return own.isdigit() and (await _fetch_ark_once(own)).get("status") in LOGIN_ASKED
    except HeyboxLoginExpired:
        return True


async def renew_login() -> float:
    """打开一次小黑盒网页，让它换发登录凭证，再存下来；返回新的到期时间。登录已失效时抛 HeyboxLoginExpired。"""
    async with (
        asyncio.timeout(RENEW_TIMEOUT / 1000 + PAGE_SPARE),
        httpx.AsyncClient(timeout=FETCH_TIMEOUT / 1000, follow_redirects=True) as client,
        new_page(**LOGIN_BROWSER, storage_state=_saved_login()) as page,
    ):
        await page.route(f"https://{CDN_HOST}/**", _via(client))
        await page.route(OPEN_IN_APP, lambda route: route.fulfill(status=204))
        async with page.expect_response(lambda r: RESTORE_PATH in r.url, timeout=RENEW_TIMEOUT) as waiter:
            await page.goto(ARK_TOOL_HOME, wait_until="domcontentloaded", timeout=RENEW_TIMEOUT)
        answer = await (await waiter.value).json()
        state = await page.context.storage_state()
    if answer.get("status") != "ok" or not (answer.get("result") or {}).get("pkey") or not _login_expires(state):
        raise HeyboxLoginExpired
    await asyncio.to_thread(_save_login, state)
    return _login_expires(state)


async def _check_tool_login() -> None:
    """续期成功不等于成员能导入：没人导入的日子也要发现抽卡分析要求重新登录。页面没加载出来就等下一轮。"""
    try:
        async with _lock:
            asked = await _tool_asks_login()
            if asked and await password_login():
                asked = await _tool_asks_login()
    except Exception as e:
        logger.info(f"Heybox login check skipped: {type(e).__name__}")
        return
    if asked:
        logger.warning("Heybox login check: the gacha tool asks for a new login")
        await _tell_login_lost()


@scheduler.scheduled_job("cron", hour="6,18", minute=10, id="heybox_login_renew", misfire_grace_time=3600, coalesce=True)
async def _renew_daily() -> None:
    if not LOGIN_FILE.exists():
        return
    for attempt in range(RENEW_ATTEMPTS):
        if attempt:
            await asyncio.sleep(RENEW_RETRY)  # 两次之间不占着锁，成员照样可以导入
        try:
            async with _lock:
                until = await renew_login()
        except HeyboxLoginExpired:
            logger.warning("Heybox login renewal: the saved login is no longer accepted")
            async with _lock:
                made = await password_login()
            if made:
                await _check_tool_login()  # 刚用密码登录过：冷却期内不会再提交一次
            else:
                await _tell_login_lost()
            return
        except Exception as e:  # 小黑盒的网页没加载出来之类：过一会儿再试
            logger.warning(f"Heybox login renewal attempt {attempt + 1} failed: {type(e).__name__}")
            continue
        logger.info(f"Heybox login renewed until {datetime.fromtimestamp(until, CN):%m-%d %H:%M}")
        await _check_tool_login()
        return
    with contextlib.suppress(Exception):  # 这一轮都没续上：十二小时后的下一轮再试，快到期了就提醒
        until = _login_expires(json.loads(LOGIN_FILE.read_text("utf-8")))
        if until - time.time() < RENEW_WARN:
            await tell_superusers(RENEW_FAILING.format(until=f"{datetime.fromtimestamp(until, CN):%m-%d %H:%M}"), "Heybox import")


async def _login_qr(page) -> bytes:
    """打开小黑盒的网页登录，等右侧的二维码画好后截图。"""
    await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30000)
    qr = page.locator(QR_CANVAS).first
    await qr.wait_for(state="visible", timeout=15000)
    for _ in range(60):  # 页面拿到登录票据后才画二维码
        if await qr.evaluate(QR_DRAWN) > 200:
            break
        await asyncio.sleep(0.5)
    else:
        raise TimeoutError("the login QR code was never drawn")
    box = await qr.bounding_box()
    return await page.screenshot(clip={"x": box["x"] - 24, "y": box["y"] - 24, "width": box["width"] + 48, "height": box["height"] + 48})


@command("小黑盒登录", owners_only=True)
async def log_in(asked: Asked) -> None:
    if asked.in_group:
        await finish(LOGIN_PRIVATELY)
    if _lock.locked():
        await finish(LOGIN_BUSY)
    state: dict = {}
    async with (
        _lock,
        asyncio.timeout(LOGIN_WAIT + RENEW_TIMEOUT / 1000),
        httpx.AsyncClient(timeout=FETCH_TIMEOUT / 1000, follow_redirects=True) as client,
        new_page(**LOGIN_BROWSER) as page,
    ):
        await page.route(f"https://{CDN_HOST}/**", _via(client))
        try:
            picture = await _login_qr(page)
        except Exception as e:
            logger.warning(f"Heybox login: no QR code ({type(e).__name__})")
            await finish(LOGIN_NO_PAGE)
        await answer(picture)
        await answer(LOGIN_SCAN)
        deadline = time.monotonic() + LOGIN_WAIT
        while time.monotonic() < deadline and not _login_expires(state):
            await asyncio.sleep(2)
            state = {"cookies": await page.context.cookies(LOGIN_URL)}
        if _login_expires(state):
            await asyncio.sleep(2)  # 让登录后的跳转把 cookie 写完
            state = await page.context.storage_state()
            await asyncio.to_thread(_save_login, state)
    if not _login_expires(state):
        await finish(LOGIN_NOT_SCANNED)
    global _notice_after
    _notice_after = 0.0
    _save_login_limits()
    logger.info("Heybox login saved")
    await finish(LOGIN_DONE.format(datetime.fromtimestamp(_login_expires(state), CN)))
