"""采集已绑定群友的战争回响和影拓丰碑最佳通关记录，供竞速榜、/干员统计 的出场率和资料卡上的常用队友使用。

每关每个难度只保存最佳记录的编队（干员 id、等级、潜能）和增辉标记，
按 QQ 存放。退出统计的群友不会被拉取，已存数据里也会删除。
采集时还可以顺带读取名片，为 builds.py 保存干员配装和持有名单。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
import threading
import time
from collections import Counter, deque
from collections.abc import Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import batched
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
from nonebot import logger
from nonebot.exception import MatcherException
from nonebot_plugin_orm import AsyncSession, get_session
from sqlalchemy import select
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import make_transient_to_detached

import plugins.skland_activity as activity
from plugins import skland_exits as exits
from plugins.endfield_wiki.data import TIERS, split_stage_name
from plugins.members import owner_id_of
from plugins.members.model import Bind
from plugins.shared import prepare_text, tell_superusers, write_json
from plugins.skland.model import Character, CharacterDefault, SkUser
from plugins.skland_activity.status import RecordError, Unreadable, signed_get
from plugins.skland_away import paused_owners

from .builds import CARD_URL, BuildStore, extract, role_roster

WAR_ECHOES_URL = "https://zonai.skland.com/api/v1/game/endfield/card/war-echoes"
INDIE_HARD_URL = "https://zonai.skland.com/api/v1/game/endfield/card/indie-hard"  # 影拓丰碑
DIFFICULTY_FIELDS = (("normalDungeon", "普通"), ("hardDungeon", "困难"), ("cruelDungeon", "残酷"))
REQUEST_GAP = 2.0  # 同一个 worker 两次请求之间的间隔
WORKERS = 10  # 每个出口同时拉取的群友数：10 个时森空岛没有变慢，和两款抽卡同步三项同时开也没有限流
SAVE_SECONDS = 300  # 采集中途隔多久保存一次通关记录：整份约 20 MB
CARD_RETRY_PAUSE = 120  # 名片读不了的群友等这一轮跑完、再隔这么久重读一遍：森空岛名片接口出错多是几分钟一阵
ROLES_RETRY = 15  # 一批群友的角色没从数据库读出来，隔多少秒再读一次
ECHO_SCHEMA = 2  # 2：同一关在多个赛季重复出现时保留最快的通关（1 保留的是最新的）
OUTAGE_MIN = 20  # 一轮拉取失败的人数超过 max(OUTAGE_MIN, 人数 × OUTAGE_SHARE) 算森空岛故障：失败的群友保留上一轮的记录
OUTAGE_SHARE = 0.1


RETRYABLE = (Unreadable, httpx.TransportError)  # 名片出这两种错时这一轮结束后再读一遍；登录失效、错误码不重读


REFRESH_WAIT = 60  # /竞速更新 排在别人的个人更新后面时最多等多久（一次只要几秒）


def people(binds: list[tuple[str, int]]) -> dict[str, int]:
    """每个人一条：（号码 -> bind_id）。一个人绑着几个号（占位编号和后来认出的 QQ 号）时只留一个：
    官方机器人现在认的那个，没有说法时真正的 QQ 号，再不然最小的那个。否则统计里同一个人会算两次。"""
    return _preferred(_numbers_by_owner(binds))


def _numbers_by_owner(binds: list[tuple[str, int]]) -> dict[int, list[str]]:
    numbers: dict[int, list[str]] = {}
    for number, bind_id in binds:
        numbers.setdefault(bind_id, []).append(str(number))
    return numbers


def _preferred(numbers: dict[int, list[str]]) -> dict[str, int]:
    identity = sys.modules.get("plugins.official_bridge.identity")  # 离线测试里没有它
    recognised = getattr(identity, "recognised", None)

    def rank(number: str) -> tuple:
        known = bool(recognised(number)) if recognised else False
        return (not known, not (number.isdigit() and int(number) < PLACEHOLDER_FROM), int(number) if number.isdigit() else 0)

    return {min(found, key=rank): bind_id for bind_id, found in numbers.items()}


PLACEHOLDER_FROM = 9_000_000_000  # 官方机器人给没认出 QQ 号的成员的占位编号从这里开始


@dataclass(slots=True, frozen=True, repr=False)
class _Role:
    """只保留请求用的普通值，批量查询的会话关闭后也能用。"""

    id: int
    role_id: str
    channel_master_id: str
    account_id: int
    skland_user_id: str | None
    cred: str
    cred_token: str
    access_token: str | None


@dataclass(slots=True)
class _Roles:
    default: _Role | None = None
    others: list[_Role] = field(default_factory=list)

    def usable_ids(self) -> list[int]:
        ids = [char.id for char in self.others if char.role_id]
        if self.default and self.default.role_id:
            ids.append(self.default.id)
        return ids

    def attach(self, session: AsyncSession, owner: int) -> list[tuple[SkUser, _Role]]:
        """只在本人的会话跟踪令牌刷新，同账号的几个角色共用刷新结果。"""
        if self.default is None:
            return []
        accounts: dict[int, SkUser] = {}
        pairs = []
        for char in (self.default, *self.others):
            user = accounts.get(char.account_id)
            if user is None:
                user = SkUser(id=char.account_id, owner_id=owner, skland_user_id=char.skland_user_id,
                              cred=char.cred, cred_token=char.cred_token, access_token=char.access_token)
                # 已有行的完整快照，不能 INSERT，也不必 merge 再查一遍。
                make_transient_to_detached(user)
                session.add(user)
                accounts[char.account_id] = user
            pairs.append((user, char))
        return pairs


async def _load_roles(session: AsyncSession, owners: list[int], all_roles: bool) -> dict[int, _Roles]:
    """每批一次查询，默认标记必须同时匹配成员、游戏和角色。"""
    if not owners:
        return {}
    statement = (
        select(SkUser.owner_id, CharacterDefault.character_id, Character.id, Character.role_id,
               Character.channel_master_id, SkUser.id, SkUser.skland_user_id, SkUser.cred,
               SkUser.cred_token, SkUser.access_token)
        .join_from(SkUser, Character, Character.account_id == SkUser.id)
        .join(CharacterDefault, (CharacterDefault.character_id == Character.id)
              & (CharacterDefault.owner_id == SkUser.owner_id)
              & (CharacterDefault.app_code == Character.app_code), isouter=all_roles)
        .where(SkUser.owner_id.in_(owners), Character.app_code == "endfield")
    )
    index: dict[int, _Roles] = {}
    for owner, default, *values in await session.execute(statement):
        roles = index.get(owner)
        if roles is None:
            roles = index[owner] = _Roles()
        char = _Role(*values)
        if default is not None:
            roles.default = char
        else:
            roles.others.append(char)
    return index


class _RoleQueue:
    """工作池用完一批再读下一批，避免长时间持有全员的账号信息。"""

    def __init__(self, binds: list[tuple[str, int]], workers: int, all_roles: bool, optout: set[str]) -> None:
        self.batches = batched(binds, max(1, workers * 2))
        self.pending: deque[tuple[str, int, _Roles]] = deque()
        self.lock = asyncio.Lock()
        self.all_roles = all_roles
        self.optout = optout

    async def take(self) -> tuple[str, int, _Roles] | None:
        async with self.lock:
            if not self.pending:
                batch = next(self.batches, None)
                if batch is None:
                    return None
                owners = [b for qq, b in batch if qq not in self.optout]
                try:
                    index = await self._read(owners)
                except (SQLAlchemyError, OSError) as e:  # 数据库断开一下，不能让整轮采集就此停住
                    logger.warning(f"War Echoes: roles not read ({type(e).__name__}), again in {ROLES_RETRY} s")
                    await asyncio.sleep(ROLES_RETRY)
                    index = await self._read(owners)
                self.pending.extend((qq, b, index.get(b) or _Roles()) for qq, b in batch)
            return self.pending.popleft()

    async def _read(self, owners: list[int]) -> dict[int, _Roles]:
        async with get_session() as session:
            return await _load_roles(session, owners, self.all_roles)


def _prepare_snapshot(path: Path, data: dict) -> Path:
    """逐个成员编码，避免一次编码整份文件长时间占用 GIL 和大块内存。"""
    encoder = json.JSONEncoder(ensure_ascii=False)

    def chunks(items: dict, root: bool) -> Iterator[str]:
        yield "{"
        for i, (key, value) in enumerate(items.items()):
            if i:
                yield encoder.item_separator
            yield encoder.encode(str(key)) + encoder.key_separator
            if root and key == "members":
                yield from chunks(value, False)
            else:
                yield encoder.encode(value)
        yield "}"

    return prepare_text(path, chunks(data, True))


class EchoStore:
    def __init__(self, data_file: Path, optout_file: Path, layout_file: Path | None = None, frozen_file: Path | None = None) -> None:
        self.data_file = data_file
        self.optout_file = optout_file
        self.layout_file = layout_file or data_file.with_name("layout.json")
        self.frozen_file = frozen_file or optout_file.with_name("frozen.json")
        self._frozen_stamp: tuple[int, int, int] | None = None
        self._frozen_index: dict[str, dict[str, dict]] = {}
        self.lock = asyncio.Lock()  # 通关记录（echoes.json）：全员采集和个人更新一次只能有一个在写
        self.builds_lock = asyncio.Lock()  # 配装（只读名片的那一轮不碰通关记录，所以不占上面那把锁）
        self._saving = asyncio.Lock()  # 多个出口同时到保存时间时，按顺序发布快照
        self._writing = threading.RLock()  # 退出时的读改写不能覆盖刚保存的采集结果
        self._publish = threading.Lock()  # 序列化期间仍能退出，只和最终复核、替换互斥
        self.collecting = False  # 正在全员采集通关记录（不只是某个人在更新自己）

    def layout(self) -> dict:
        """森空岛对所有玩家都一样的内容：按游戏内顺序排列的丰碑和关卡，以及它们的图片。"""
        try:
            return json.loads(self.layout_file.read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    def save_layout(self, layout: dict) -> None:
        if not layout.get("monument") or layout == self.layout():
            return
        write_json(self.layout_file, layout, ensure_ascii=False)

    def load(self) -> dict:
        try:
            return json.loads(self.data_file.read_text("utf-8"))
        except (OSError, ValueError):
            return {"members": {}}

    def current(self) -> bool:
        """存储的通关记录是否按当前规则提取。要把整个文件解析一遍，别放在启动时。"""
        return self.data_file.exists() and self.load().get("schema") == ECHO_SCHEMA

    def _save(self, data: dict, aliases: dict[str, str] | None = None, path: Path | None = None) -> None:
        """写临时文件时有人退出就重新过滤，未通过复核的文件不能发布。"""
        target = path or self.data_file
        members = data["members"]

        def excluded() -> set[str]:
            out = self.optout()
            if aliases:
                out |= {aliases[n] for n in out if n in aliases}
            return out

        with self._writing:
            for qq in excluded():
                members.pop(qq, None)
            while True:
                tmp = _prepare_snapshot(target, data)
                try:
                    with self._publish:
                        removed = members.keys() & excluded()
                        if not removed:
                            tmp.replace(target)
                            return
                    for qq in removed:
                        del members[qq]
                except BaseException:
                    tmp.unlink(missing_ok=True)
                    raise

    async def _persist(
        self, data: dict, aliases: dict[str, str], *, clears: bool = True,
        builds: BuildStore | None = None, build_members: dict | None = None,
    ) -> None:
        """快照交给写线程独占，两份文件之间不设取消点。"""

        def save() -> None:
            if clears:
                self._save(data, aliases)
            if builds is not None and build_members is not None:
                kept = {qq: member for qq, member in build_members.items() if qq in data["members"]}
                self._save(builds.snapshot(kept), aliases, builds.data_file)

        async with self._saving:
            task = asyncio.create_task(asyncio.to_thread(save))
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                # 取消协程停不下写线程，必须等它结束才能让最终保存接手。
                await task
                raise

    def forget(self, numbers: set[str]) -> int:
        """删掉这些号的通关记录（封禁或退出）；返回删了几个。"""
        with self._writing:
            data = self.load()
            gone = [qq for qq in numbers if data["members"].pop(qq, None) is not None]
            if gone:
                self._save(data)
            return len(gone)

    def optout(self) -> set[str]:
        # 文件不存在表示没人退出；文件损坏时不能悄悄把人重新算进来。
        if not self.optout_file.exists():
            return set()
        return set(json.loads(self.optout_file.read_text("utf-8")))

    def frozen(self) -> dict[tuple[str, str], dict]:
        """按成员和关卡读取冻结记录，任一项有误就忽略整份清单。"""
        try:
            entries = json.loads(self.frozen_file.read_text("utf-8"))
            if not isinstance(entries, list):
                raise ValueError
            frozen = {}
            for entry in entries:
                if not isinstance(entry, dict):
                    raise ValueError
                member, stage, record = entry["member"], entry["stage"], entry["record"]
                if not isinstance(member, str) or not member.strip():
                    raise ValueError
                if not isinstance(stage, str) or not stage.strip() or not _valid_record(record):
                    raise ValueError
                frozen[member, stage] = record
            return frozen
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, KeyError) as e:
            _log_once("frozen", f"War Echoes: ignoring frozen.json ({type(e).__name__})", warning=True)
            return {}

    def _frozen_for(self, qq: str) -> dict[str, dict]:
        """文件变化时才重新校验并建索引，返回独立副本以免个人更新改到缓存。"""
        # 没有清单也要能马上发现新文件，避免每次 stat 都抛 FileNotFoundError。
        if self._frozen_stamp is None and not os.access(self.frozen_file, os.F_OK):
            return {}
        try:
            stat = self.frozen_file.stat()
        except FileNotFoundError:
            self._frozen_stamp = None
            self._frozen_index.clear()
            return {}
        except OSError as e:
            _log_once("frozen", f"War Echoes: ignoring frozen.json ({type(e).__name__})", warning=True)
            return {}
        stamp = stat.st_mtime_ns, stat.st_size, stat.st_ino
        if stamp != self._frozen_stamp:
            index: dict[str, dict[str, dict]] = {}
            for (member, stage), record in self.frozen().items():
                index.setdefault(member, {})[stage] = record
            self._frozen_index, self._frozen_stamp = index, stamp
        return deepcopy(self._frozen_index.get(qq, {}))

    def set_optout(self, qq: str, out: bool) -> None:
        with self._publish:
            ids = self.optout()
            ids.add(qq) if out else ids.discard(qq)
            write_json(self.optout_file, sorted(ids))
        if out:
            self.forget({qq})

    async def refresh(self, qq: str) -> tuple[str, dict, dict]:
        """立即拉取一位群友的通关记录（/竞速更新），方式与采集相同：(结果, 之前的记录, 之后的记录)。

        结果："ok"；采集占着存储时为 "busy"；"optout"；"unbound"（没有 QQ 绑定或没有默认的终末地角色）；
        "failed"（森空岛拒绝或没有响应）。只有 "ok" 才写入存储，所以失败时保留该群友之前的记录；
        这和采集不同，采集中失败的群友会被删除。
        """
        if self.collecting:
            return "busy", {}, {}
        try:  # 别人正在更新自己：等他几秒；等这么久还没轮到，就是全员采集刚好开始了
            await asyncio.wait_for(self.lock.acquire(), REFRESH_WAIT)
        except asyncio.TimeoutError:
            return "busy", {}, {}
        try:
            return await self._refresh(qq)
        finally:
            self.lock.release()

    async def _refresh(self, qq: str) -> tuple[str, dict, dict]:
        if qq in self.optout():
            return "optout", {}, {}
        data, stats = await asyncio.to_thread(self.load), Counter()
        aliases = {}
        async with get_session(expire_on_commit=False, autoflush=False) as session:
            bind_id = await owner_id_of(session, qq)
            if bind_id is not None:  # 记在这个人统一用的那个号下面（他可能绑着几个号）
                statement = select(Bind.platform_id, Bind.bind_id).where(
                    Bind.platform == "QQClient", Bind.bind_id == bind_id
                )
                same = (await session.execute(statement)).all()
                qq = next(iter(people([(str(n), b) for n, b in same])), qq)
                aliases = {str(n): qq for n, _ in same}
            before = dict((data["members"].get(qq) or {}).get("records") or {})
            if bind_id is None:
                return "unbound", before, {}
            if self.optout() & {qq, *aliases}:  # 用以前的号退出过：存的时候也会去掉
                return "optout", {}, {}
            roles = (await _load_roles(session, [bind_id], False)).get(bind_id)
            if roles is None:
                return "unbound", before, {}
            await self._member(session, qq, bind_id, data, stats, set(), None, True, roles)
        if not stats["ok"]:
            return "failed", before, {}
        data["schema"] = ECHO_SCHEMA
        await self._persist(data, aliases)
        return "ok", before, dict(data["members"][qq]["records"])

    async def collect(self, builds: BuildStore | None = None, clears: bool = True, gated: bool = False) -> dict[str, int]:
        """把每位已绑定且未退出的群友拉取一遍；返回用于日志的计数。

        传入 `builds` 时还会读取每位群友的名片，把干员配装存进去。
        `clears=False` 只读名片（群友保留上一轮的通关记录）。
        `gated`：每晚那一轮按活跃档（plugins/skland_activity）跳过没在线过、还没轮到的人，他们留着之前的记录和配装。
        """
        async with contextlib.AsyncExitStack() as held:
            if builds is not None:
                await held.enter_async_context(self.builds_lock)
            if clears:  # 只读名片的那一轮不写通关记录：不挡 /竞速更新
                await held.enter_async_context(self.lock)
                self.collecting = True
                held.callback(setattr, self, "collecting", False)
            # 拿到锁才算开始：两趟赶到一起时，后一趟在等锁的时候不记开始，前一趟的结束行就不会让它看起来已经停了。
            # deploy/restart_when_idle.py 认这三行的开头（开始了没结束就不重启），改字时两边一起改
            started, stats = time.time(), Counter()
            logger.info("War Echoes collection started")
            held.push_async_exit(_log_end(started, stats))
            optout = self.optout()
            data = await asyncio.to_thread(self.load)
            built = await asyncio.to_thread(builds.load) if builds is not None else {}
            if built.get("members") is None:
                built["members"] = {}
            aliases: dict[str, str] = {}
            try:
                await self._collect_into(data, stats, optout, builds, built, clears, gated, aliases)
            finally:  # 失败后也要保存：已拉取的群友留新记录，其余的留旧记录
                if clears:
                    data["schema"] = ECHO_SCHEMA
                await self._persist(data, aliases, clears=clears, builds=builds, build_members=built["members"])
            return dict(stats)

    async def _collect_into(
        self, data: dict, stats: Counter, optout: set[str], builds: BuildStore | None, built: dict,
        clears: bool, gated: bool = False, aliases: dict[str, str] | None = None,
    ) -> None:
        build_members = built["members"] if builds is not None else None
        async with get_session() as session:
            statement = select(Bind.platform_id, Bind.bind_id).where(Bind.platform == "QQClient")
            every = [(str(n), b) for n, b in (await session.execute(statement)).all()]
            away = await paused_owners(session)
        old_clears = clears and data.get("schema", ECHO_SCHEMA) != ECHO_SCHEMA
        if old_clears or (builds is not None and not builds.current(built)):
            away, gated = set(), False  # 提取规则变了：这一轮所有人都重拉，旧格式的记录不能挂上新的版本号
        numbers = _numbers_by_owner(every)
        binds = list(_preferred(numbers).items())
        if aliases is None:
            aliases = {}
        for qq, owner in binds:
            for number in numbers[owner]:
                if number != qq:
                    aliases[number] = qq
        optout = optout | {aliases[n] for n in optout if n in aliases}
        if clears:  # 已经没有绑定、或者换了个号记的人：旧的那条不再算（配装统计跟着 data 一起清）
            for gone in set(data["members"]) - {qq for qq, _ in binds}:
                del data["members"][gone]
                stats["unbound_dropped"] += 1
        done, saved = 0, time.monotonic()
        missed: set[str] = set()  # 这一轮没拉到通关记录的群友：上一轮的记录先留着，这一轮结束时再定
        again: list[tuple[str, int]] = []  # 名片读不了的群友：这一轮跑完再读一遍

        # 会话只用一位群友，回滚失败也不会把坏事务带给下一位。每个出口至多占 WORKERS 条连接。
        async def worker(address: str | None) -> None:
            nonlocal done, saved
            exits.send_from(address, paced=True)
            while item := await queue.take():
                qq, bind_id, roles = item
                async with get_session(expire_on_commit=False, autoflush=False) as session:
                    skip = None
                    if gated and bind_id not in away and qq not in optout:
                        skip = await _skip(session, bind_id, _last_read(qq, data, build_members, roles.default),
                                           roles.usable_ids(), numbers[bind_id])
                    if skip is not None:
                        stats[skip] += 1
                    elif await self._member(session, qq, bind_id, data, stats, optout, build_members, clears,
                                            roles, bind_id in away, again):
                        missed.add(qq)
                done += 1
                if done % 20 == 0:
                    logger.info(f"War Echoes collection progress: {done}/{len(binds)} binds, {dict(stats)}")
                if clears and time.monotonic() - saved >= SAVE_SECONDS:  # 榜单读的是这个文件：先把目前新拿到的显示出来
                    saved = time.monotonic()
                    # 其他 worker 只整条替换成员记录，复制索引即可隔离这一刻的快照。
                    snapshot = {**data, "schema": ECHO_SCHEMA, "members": data["members"].copy()}
                    await self._persist(snapshot, aliases)

        finished = False
        try:
            addresses, _ = await exits.live()
            queue = _RoleQueue(binds, WORKERS * len(addresses), builds is not None or gated, optout)
            async with asyncio.TaskGroup() as group:  # 一个 worker 失败会在最终保存前停掉其他 worker
                for address in addresses:
                    for _ in range(WORKERS):
                        group.create_task(worker(address))
            finished = True
            if again and build_members is not None:
                await self._reread_cards(again, build_members, stats)
        except ExceptionGroup as failed:  # 调用方按异常类型记录原因：抛出里面的第一个异常，不抛 ExceptionGroup
            raise failed.exceptions[0] from None
        finally:  # 中途停下的一轮也在这里定，随后由 collect 保存
            await _settle_missed(data, stats, missed, done - stats["paused"] - stats["idle"] - stats["not_due"], finished)  # 真的去拉过的人数

    async def _member(
        self, session: AsyncSession, qq: str, bind_id: int, data: dict, stats: Counter, optout: set[str],
        build_members: dict | None, clears: bool, roles: _Roles,
        paused: bool = False, again: list[tuple[str, int]] | None = None,
    ) -> bool:
        """拉取一位群友；返回这一轮是否没拉到他的通关记录。"""
        if qq in optout:
            data["members"].pop(qq, None)
            return False
        # 每位群友一条：其默认的终末地角色（上次之后解绑了，或没有这样的角色：
        # 榜单上就不留过时的通关记录）。
        if roles.default is None:
            stats["dropped"] += data["members"].pop(qq, None) is not None
            return False
        if paused:  # 疑似已离开的人不去拉取：留着上次的记录
            stats["paused"] += 1
            return False
        pairs = roles.attach(session, bind_id)
        user, char = pairs[0]
        failed = False
        snapshot = None
        # API 返回错误 code 时不再重试；其他失败（网络、登录）重试一次。仍然失败的群友由 _settle_missed
        # 在这一轮结束时决定：删掉（免得过时的通关记录留在榜单上），或者像森空岛故障时留着上一轮的记录。
        for attempt in range(2 if clears else 0):
            try:
                echoes = await _fetch(WAR_ECHOES_URL, user, char)
                records = _extract(echoes["warEchoes"])
                await asyncio.sleep(REQUEST_GAP)
                monument = await _fetch(INDIE_HARD_URL, user, char)
                records.update(_extract_monument(monument["indieHard"]))
                if not stats["ok"]:  # 对每位群友都一样：每轮取一份就够了
                    self.save_layout(extract_layout(monument["indieHard"]))
                records.update(self._frozen_for(qq))
                snapshot = {"ts": time.time(), "character_id": char.id, "records": records}
                break
            except MatcherException:
                raise
            except Exception as e:
                if isinstance(e, RecordError) or attempt:
                    _count_failure(stats, "", e)
                    failed = True
                    break
                await asyncio.sleep(REQUEST_GAP * 2)
        card = None
        if build_members is not None and (snapshot is not None or qq in data["members"]) and not failed:
            if clears:
                await asyncio.sleep(REQUEST_GAP)
            card = await self._card(qq, pairs, build_members, stats, "builds")
        # 先提交刷新的令牌，失败时保留上一轮的快照，不把写库错误算成森空岛故障。
        if await _commit(session, stats):
            if snapshot is not None:
                data["members"][qq] = snapshot
                stats["ok"] += 1
            if isinstance(card, dict) and build_members is not None:
                build_members[qq] = card
                stats["builds"] += 1
            elif isinstance(card, RETRYABLE) and again is not None:
                again.append((qq, bind_id))
        await asyncio.sleep(REQUEST_GAP)
        return failed

    async def _card(
        self, qq: str, pairs: list[tuple[SkUser, _Role]], build_members: dict,
        stats: Counter, what: str,
    ) -> dict | Exception:
        """返回待保存的名片快照，读取失败时按 what 计数并返回异常。"""
        user, char = pairs[0]
        try:
            detail = await _card_detail(user, char)
            rosters = await self._other_rosters(pairs[1:], (build_members.get(qq) or {}).get("rosters") or {}, stats)
            rosters[str(char.id)] = role_roster(detail)
            return {"ts": time.time(), "chars": extract(detail), "rosters": rosters}
        except MatcherException:
            raise
        except Exception as e:
            _count_failure(stats, what, e)
            return e

    async def _reread_cards(self, again: list[tuple[str, int]], build_members: dict, stats: Counter) -> None:
        """名片读不了的群友隔 CARD_RETRY_PAUSE 秒再读一遍，同样 WORKERS 个一起；还读不了就留着之前的快照。"""
        await asyncio.sleep(CARD_RETRY_PAUSE)
        stats["builds_reread"] = len(again)
        # 等待期间可能解绑或切换了默认角色，重读时另起一批查询。
        queue = _RoleQueue(again, WORKERS, True, set())

        async def worker() -> None:
            while item := await queue.take():
                qq, bind_id, roles = item
                if roles.default is None:
                    continue
                async with get_session(expire_on_commit=False, autoflush=False) as session:
                    pairs = roles.attach(session, bind_id)
                    card = await self._card(qq, pairs, build_members, stats, "builds_again")
                    if await _commit(session, stats) and isinstance(card, dict):
                        build_members[qq] = card
                        stats["builds"] += 1
                        stats["builds_recovered"] += 1
                    await asyncio.sleep(REQUEST_GAP)

        async with asyncio.TaskGroup() as group:
            for _ in range(min(WORKERS, len(again))):
                group.create_task(worker())

    @staticmethod
    async def _other_rosters(
        others: list[tuple[SkUser, _Role]], previous: dict, stats: Counter,
    ) -> dict:
        """群友其他角色（任意账号）的持有名单；拉取失败的角色保留之前的名单，已解绑的角色去掉。"""
        rosters = {}
        for user, char in others:
            key = str(char.id)
            await asyncio.sleep(REQUEST_GAP)
            try:
                rosters[key] = role_roster(await _card_detail(user, char))
                stats["other_roles"] += 1
            except MatcherException:
                raise
            except Exception as e:
                _count_failure(stats, "other_roles", e)
                if key in previous:
                    rosters[key] = previous[key]
        return rosters


def _last_read(qq: str, data: dict, build_members: dict | None, default: _Role | None) -> float | None:
    """上次读这个人的时间：通关记录和配装里较早的那个（/竞速更新 只更新通关记录，名片也可能单独没读到）；缺一样就是 None。"""
    kept = data["members"].get(qq)
    if not kept or default is None or kept.get("character_id", default.id) != default.id:  # 没记角色的是以前存的
        return None
    if build_members is None:
        return kept["ts"]
    built = build_members.get(qq)
    return min(kept["ts"], built["ts"]) if built else None


async def _skip(
    session: AsyncSession, bind_id: int, last_read: float | None, roles: list[int], numbers: list[str],
) -> str | None:
    """活跃档：这一晚不读这个人时返回原因（idle：上次读过之后没在线过；not_due：还没轮到），照读时为 None。定不了时照读。"""
    try:
        verdict = await activity.stored_verdict(session, "endfield", bind_id, last_read, roles=roles, numbers=numbers)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"War Echoes: activity tier unknown, read anyway ({type(e).__name__})")
        return None
    return None if verdict == activity.tiers.READ else verdict


def _count_failure(stats: Counter, what: str, error: Exception) -> None:
    """失败按异常类型计数；读不了的回答再按原因（http 429、http 502、not json……）计一项，整轮汇总在结束那一行里。"""
    prefix = f"{what}_" if what else ""
    stats[f"{prefix}{type(error).__name__}"] += 1
    if isinstance(error, Unreadable):
        stats[f"{prefix}Unreadable: {error}"] += 1


def _log_end(started: float, stats: Counter):
    """采集结束时记一行：成了记 collected 和各项计数，出错记 failed（异常照样往外抛）。"""

    async def end(kind, error, trace) -> bool:
        if error is None:
            logger.info(f"War Echoes clears collected in {time.time() - started:.0f}s: {dict(stats)}")
        else:
            logger.warning(f"War Echoes collection failed: {type(error).__name__}")
        return False

    return end


async def _commit(session: AsyncSession, stats: Counter) -> bool:
    """回滚会丢掉本次刷新，不能再提交空事务冒充成功。"""
    try:
        await session.commit()
        return True
    except MatcherException:
        raise
    except Exception as e:
        stats["commit_locked" if isinstance(e, OperationalError) else f"commit_{type(e).__name__}"] += 1
    try:
        await session.rollback()
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"War Echoes rollback failed: {type(e).__name__}")
    return False


async def _settle_missed(data: dict, stats: Counter, missed: set[str], processed: int, finished: bool) -> None:
    """这一轮没拉到的群友：正常跑完、失败人数也没超过故障门槛（按这一轮处理过的人数算）时，删掉他们上一轮的记录；
    否则留着（配装统计因此也留着他们），超过门槛时私聊告诉超级用户。"""
    outage = len(missed) > max(OUTAGE_MIN, processed * OUTAGE_SHARE)
    if finished and not outage:
        for qq in missed:
            stats["dropped"] += data["members"].pop(qq, None) is not None
        return
    if not missed:
        return
    stats["kept"] = sum(qq in data["members"] for qq in missed)
    logger.warning(f"War Echoes: {len(missed)} of {processed} members failed{'' if finished else ' before the round stopped'}, kept their previous records")
    if outage:
        await tell_superusers(f"战争回响这轮有 {len(missed)} 人拉取失败，超过故障门槛，已保留他们上一轮的数据", "War Echoes")


async def _fetch(base_url: str, user: SkUser, char: _Role) -> dict:
    """一个终末地角色的一项记录（回答里的 data）；带签名、过期时刷新令牌，见 plugins/skland_activity/status.py。"""
    return await signed_get(f"{base_url}?" + urlencode({"roleId": char.role_id, "serverId": char.channel_master_id, "userId": user.skland_user_id}), user)


def _part(answer: dict, key: str) -> Any:
    """回答里的一个列表或对象。整个回答是空的算没有内容（没打过战争回响、隐藏了名片）；
    有别的内容却少了这一项，是森空岛改了写法，按没读到算：不然每个人的记录都会当成清空了。"""
    if answer and key not in answer:
        raise Unreadable(f"no {key}")
    return answer.get(key, [])


async def _card_detail(user: SkUser, char: _Role) -> dict:
    detail = _part(await _fetch(CARD_URL, user, char), "detail") or {}
    _part(detail, "chars")
    return detail


def _faster(new: dict, old: dict | None) -> bool:
    """最快的通关胜出；没有用时的记录排在后面；并列时先创下的胜出。"""
    if old is None:
        return True
    rank = lambda r: (r["time"] is None, r["time"] or 0, r["at"] or float("inf"))
    return rank(new) < rank(old)


def _extract(echoes: dict) -> dict:
    """所有赛季中每个 "关卡|难度" 用时最短的通关编队。


    同一关会在多个赛季/轮换中出现，各有自己的 bestRecord。
    """
    records = {}
    for season in sorted(_part(echoes, "seasons"), key=lambda s: int(s.get("id") or 0)):
        for week in season.get("weeks", []):
            for group in week.get("dungeonGroups", []):
                name = group.get("name", "")
                for field, difficulty in DIFFICULTY_FIELDS:
                    dungeon = group.get(field) or {}
                    best = dungeon.get("bestRecord") or {}
                    chars = best.get("chars") or []
                    if dungeon.get("isPass") and chars:
                        record, key = _record(best, bool(dungeon.get("plusTask"))), f"{name}|{difficulty}"
                        if _faster(record, records.get(key)):
                            records[key] = record
    return records


def _record(best: dict, plus: bool = False) -> dict:
    """passTs 是以整秒计的通关用时（只有最高难度才有）。"""
    seconds = best.get("passTs")
    return {
        "plus": plus,
        "time": int(seconds) if str(seconds or "").isdigit() and int(seconds) > 0 else None,
        "at": int(best["ts"]) if str(best.get("ts") or "").isdigit() else 0,
        "team": [
            {"id": c.get("charId", ""), "lv": c.get("level", 0), "pot": c.get("potentialLevel", 0)}
            for c in best.get("chars") or []
        ],
    }


def _valid_record(record: object) -> bool:
    """冻结记录要能直接用于排名和编队展示。"""
    if not isinstance(record, dict) or "time" not in record:
        return False
    seconds = record["time"]
    if seconds is not None and (type(seconds) is not int or seconds <= 0):
        return False
    if type(record.get("at")) is not int or record["at"] < 0 or not isinstance(record.get("plus", False), bool):
        return False
    team = record.get("team")
    return isinstance(team, list) and all(
        isinstance(char, dict)
        and isinstance(char.get("id"), str)
        and type(char.get("lv")) is int
        and type(char.get("pot")) is int
        for char in team
    )


_logged: set[str] = set()  # 已经记过的日志行：每次启动每种只记一次


def _log_once(key: str, line: str, warning: bool = False) -> None:
    if key not in _logged:
        _logged.add(key)
        (logger.warning if warning else logger.info)(line)


LEVEL_FIELDS = ("difficultyLevel", "level", "difficulty")  # dungeons 里的级别要是没写在关卡名里，可能单独写在这几个字段


def _dungeons(group: dict) -> list[tuple[dict, str]]:
    """一组里的关卡和它的难度：normalDungeon 是普通、hardDungeon 是苦难；分级的丰碑（暴君武装）是 dungeons 列表，
    一级一个，难度为空，级别从关卡名（或级别字段）读。"""
    pairs = [(group.get(field), difficulty) for field, difficulty in (("normalDungeon", "普通"), ("hardDungeon", "苦难"))]
    pairs += [(dungeon, "") for dungeon in group.get("dungeons") or []]
    return [(dungeon, difficulty) for dungeon, difficulty in pairs if isinstance(dungeon, dict) and dungeon]


def _stage_key(name: str, group: dict, dungeon: dict, difficulty: str) -> tuple[str, str]:
    """(关卡, 难度或级别)。级别先看关卡名末尾（「凶行揭明·三位一体Ⅷ」），没写的看级别字段，关卡就用这一组的名字。"""
    raw = str(dungeon.get("name") or "")
    stage, tier = split_stage_name(raw)
    if tier or difficulty:
        return stage, tier or difficulty
    for field in LEVEL_FIELDS:
        value = dungeon.get(field)
        if str(value).isdigit() and 1 <= int(value) <= len(TIERS):
            _log_once(f"level:{name}", f"War Echoes: monument {name!r}: levels read from {field!r}; stage fields {sorted(dungeon)}")
            return str(group.get("name") or stage), TIERS[int(value) - 1]
    _log_once(f"nolevel:{name}", f"War Echoes: monument {name!r}: a stage in 'dungeons' has no level; stage fields {sorted(dungeon)}")
    return stage, ""


def _extract_monument(indie_hard: dict) -> dict:
    """影拓丰碑的最佳通关记录，键为 "关卡|普通" / "关卡|苦难"；分级的丰碑是 "关卡|Ⅷ" 这样的级别。"""
    records = {}
    for series in _part(indie_hard, "indieHardGroups"):
        name = str(series.get("name", ""))
        groups = [group for group in series.get("dungeonGroups") or [] if isinstance(group, dict)]
        if not any(_dungeons(group) for group in groups):  # 森空岛换了写法：记下字段名（只有游戏数据）
            _log_once(f"shape:{name}", f"War Echoes: monument {name!r} has no readable stages; fields {sorted(series)}, first group {sorted(groups[0]) if groups else []}")
        read: dict[str, str] = {}  # 记录键 -> 读出它的关卡名
        for group in groups:
            for dungeon, difficulty in _dungeons(group):
                best = dungeon.get("bestRecord") or {}
                raw = str(dungeon.get("name") or "")
                stage, level = _stage_key(name, group, dungeon, difficulty)
                if not level:
                    continue
                tier = "" if level == difficulty else level
                key = f"{stage}|{level}"
                if raw and read.setdefault(key, raw) != raw:  # 两个关卡读成了同一个键：森空岛的级别写法和资料库不同
                    _log_once(f"same:{name}|{key}", f"War Echoes: monument {name!r}: {read[key]!r} and {raw!r} are both read as {key!r}")
                if tier:  # 分级的丰碑：每关记一次名字是怎么读的，好和资料库核对
                    _log_once(f"tier:{name}|{stage}", f"War Echoes: tiered monument {name!r}: {raw!r} read as stage {stage!r}, level {tier!r}")
                if dungeon.get("isPass") and best.get("chars"):
                    record = _record(best)
                    if _faster(record, records.get(key)):
                        records[key] = record
    return records


def extract_layout(indie_hard: dict) -> dict:
    """按游戏里的顺序排列的丰碑和关卡，以及森空岛用的封面图。

    游戏数据表里既没有影拓丰碑的关卡顺序，也没有丰碑封面。
    """

    def stamp(value) -> int:
        return int(value) if str(value or "").isdigit() else 0

    monument: list[dict] = []
    for series in indie_hard.get("indieHardGroups", []):
        stages = [
            _stage_key(str(series.get("name", "")), group, *(_dungeons(group) or [({}, "普通")])[0])[0]
            for group in series.get("dungeonGroups") or []
            if isinstance(group, dict)
        ]
        same = next((entry for entry in monument if entry["name"] == series.get("name", "")), None)
        if same:  # 一个丰碑的几关登记成几个同名系列（暴君武装）
            same["stages"] += [stage for stage in dict.fromkeys(stages) if stage not in same["stages"]]
            same["pic"] = same["pic"] or series.get("pic", "")
            continue
        monument.append(
            {
                "name": series.get("name", ""),
                "pic": series.get("pic", ""),
                "stages": list(dict.fromkeys(stages)),  # 分级的丰碑每级一组，关卡名相同
                "activity": series.get("activityName", ""),
                "open": stamp(series.get("activityStartTs")),
                "close": stamp(series.get("activityEndTs")),
            }
        )
    return {"monument": monument}


def speed_ranking(data: Mapping, group_members: set[str], stage_key: str) -> list[tuple[str, dict]]:
    """有通关用时的 (qq, 记录) 对，最快的在前；并列时先创下的在前。"""
    rows = [
        (qq, m["records"][stage_key])
        for qq, m in data.get("members", {}).items()
        if qq in group_members and m.get("records", {}).get(stage_key, {}).get("time")
    ]
    return sorted(rows, key=lambda row: (row[1]["time"], row[1]["at"] or float("inf")))


def usage_rates(data: Mapping, group_members: set[str], stage_keys: set[str] | None) -> tuple[int, Counter]:
    """每个干员出现在多少条通关记录里（每条记录中一个干员只算一次）。"""
    total, counts = 0, Counter()
    for qq, member in data.get("members", {}).items():
        if qq not in group_members:
            continue
        for key, record in member.get("records", {}).items():
            if stage_keys is not None and key not in stage_keys:
                continue
            total += 1
            counts.update({c["id"] for c in record["team"] if c["id"]})
    return total, counts


def partners(data: Mapping, same: dict[str, str] | None = None, mates_top: int = 6, teams_top: int = 3) -> dict[str, dict]:
    """根据群友已存的通关记录，统计每个干员：有多少群友带它通关、和谁组队，以及最常见的完整阵容。
    每位群友对每个队友、每种阵容只算一次，这样一个人的大量通关不会压过其他人。
    `same` 把同一干员的不同 id 映射为一个（管理员）。"""
    same = same or {}
    users, mates, lineups = Counter(), {}, {}
    for member in data.get("members", {}).values():
        with_whom: dict[str, set[str]] = {}
        teams: dict[str, set[tuple[str, ...]]] = {}
        for record in member.get("records", {}).values():
            ids = sorted({same.get(c["id"], c["id"]) for c in record["team"] if c.get("id")})
            if len(ids) < 2:
                continue
            for cid in ids:
                with_whom.setdefault(cid, set()).update(x for x in ids if x != cid)
                teams.setdefault(cid, set()).add(tuple(ids))
        for cid, others in with_whom.items():
            users[cid] += 1
            mates.setdefault(cid, Counter()).update(others)
            lineups.setdefault(cid, Counter()).update(t for t in teams[cid] if len(t) == 4)
    return {
        cid: {"n": n, "mates": mates[cid].most_common(mates_top), "teams": [[list(t), c] for t, c in lineups[cid].most_common(teams_top)]}
        for cid, n in users.items()
    }
