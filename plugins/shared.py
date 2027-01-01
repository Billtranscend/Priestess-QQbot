"""几个插件共用的小工具（普通模块，不是插件）。

- write_json：原子地写 JSON 文件；
- tell_superusers：私聊告诉每个超级用户一件事；
- heybox_hint / heybox_hints_left：抽卡记录页面上提醒成员可以从小黑盒补全更早的记录；
- begin_write / dialect_insert：主库是 SQLite 还是 PostgreSQL 时各用各的写法；
- SSL_CONTEXT / share_default_ssl：所有 httpx 客户端共用一份证书配置；
- find_browsers：画图用的 Chromium 装在哪里；
- insert_new：把一个角色还没有的抽卡记录一次批量插入（两款游戏的同步共用）。
- blocked_skland：封禁的森空岛账号（不能再绑定，启动时清掉还绑着的）；封禁的人在 priestess/blocked.py。
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import inspect
import json
import os
import ssl
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import httpx
from loguru import logger
from sqlalchemy import select, text
from sqlalchemy.dialects import postgresql, sqlite

from priestess import bot, whisper
from priestess.qq.content import Content
from priestess.qq.outbox import NotSent

SSL_CONTEXT = httpx.create_ssl_context()  # 所有 httpx 客户端共用（verify=SSL_CONTEXT）：每个客户端现建一份证书配置要在主线程卡约 25 毫秒
HTTPX_CHECKED = "0.28.1"  # share_default_ssl 换的私有函数按这个版本核对过
_SSL_DEFAULTS = [("verify", True), ("cert", None), ("trust_env", True)]


def _default_or_new_ssl(verify: Any = True, cert: Any = None, trust_env: bool = True) -> ssl.SSLContext:
    """httpx 传输层取证书配置：参数全是默认、也没设 SSL_CERT_FILE / SSL_CERT_DIR 时给 SSL_CONTEXT，否则照原样新建。"""
    if verify is True and cert is None and trust_env is True and not (os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR")):
        return SSL_CONTEXT
    return httpx.create_ssl_context(verify=verify, cert=cert, trust_env=trust_env)


def _ssl_skip_reason() -> str:
    """不能换的原因；能换（或已经换上）时为空。"""
    if httpx.__version__ != HTTPX_CHECKED:
        return f"httpx {httpx.__version__} is not {HTTPX_CHECKED}"
    if importlib.util.find_spec("h2") is not None:
        return "h2 is installed"
    from httpx._transports import default as transport

    current = transport.create_ssl_context
    known = current is httpx.create_ssl_context or current is _default_or_new_ssl
    if not known or [(p.name, p.default) for p in inspect.signature(current).parameters.values()] != _SSL_DEFAULTS:
        return "httpx create_ssl_context changed"
    return ""


def share_default_ssl() -> bool:
    """让不传 verify 的 httpx 客户端（下载游戏数据的那些）也用 SSL_CONTEXT，证书包和校验方式不变。

    换的是 httpx 的私有函数，只认核对过的版本和签名；装了 h2 时也不换：http2 客户端会把共用配置的 ALPN 改成含 h2。
    """

    if reason := _ssl_skip_reason():
        logger.warning(f"{reason}; httpx shared SSL context patch skipped")
        return False
    from httpx._transports import default as transport

    transport.create_ssl_context = _default_or_new_ssl
    return True


_DATA = Path(__file__).resolve().parents[1] / "data"
BROWSER_FOLDERS = (_DATA / "browsers", _DATA / "nonebot_plugin_htmlrender")  # 后一个是以前的名字，装在那里的不用搬


def find_browsers() -> None:
    """让 Playwright 用装在 data/ 下的 Chromium。

    设了 PLAYWRIGHT_BROWSERS_PATH 就听它的；data/ 下没有装，就用 Playwright 默认的位置。
    """
    folder = next((folder for folder in BROWSER_FOLDERS if any(folder.glob("chromium*"))), None)
    if folder is not None:
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(folder))


async def begin_write(session) -> None:
    """开始一次短写入，让它和同一成员的解绑、重新绑定排队。

    SQLite 只能锁整个库（BEGIN IMMEDIATE）。PostgreSQL 这里什么都不做：调用方读要核对的行时加
    with_for_update()，只锁这几行，别的成员照常写。SQLite 不认 FOR UPDATE，生成的语句里不会有它。
    """
    if session.bind.dialect.name == "sqlite":
        await session.execute(text("BEGIN IMMEDIATE"))


DEADLOCK = "40P01"  # PostgreSQL 判了死锁：两边各锁了对方要的行，它让其中一边整个事务作废
DEADLOCK_TRIES = 3


async def retry_deadlock(write):
    """跑一次写事务（write 是不带参数、每次新开会话的协程函数）；被 PostgreSQL 判了死锁就整个重来，最多 DEADLOCK_TRIES 次。
    成员重新扫码、体检和同步保存恰好同时碰到同一个账号时会这样，几毫秒的事；SQLite 锁整个库，不会有。"""
    from sqlalchemy.exc import DBAPIError

    for attempt in range(DEADLOCK_TRIES):
        try:
            return await write()
        except DBAPIError as e:
            if attempt == DEADLOCK_TRIES - 1 or getattr(e.orig, "sqlstate", None) != DEADLOCK:
                raise
            await asyncio.sleep(0.2 * (attempt + 1))


def dialect_insert(session, table):
    """按主库选 INSERT 的写法，调用方接着写 .on_conflict_do_nothing(...)。"""
    return (postgresql if session.bind.dialect.name == "postgresql" else sqlite).insert(table)


async def insert_new(session, character_id: int, rows: Iterable[dict]) -> int:
    """把这个角色还没有的抽卡记录一次批量插入，返回插入的条数。

    同步拉到的几乎全是已经存过的记录：先查出已有的（时间，位置），只插新的。插入时仍然遇到重复就跳过，以防万一。
    """
    from plugins.skland.model import GachaRecord  # 用到时才导入：这里是普通模块，不能先于森空岛插件导入它

    have = set((await session.execute(select(GachaRecord.gacha_ts, GachaRecord.pos).where(GachaRecord.character_id == character_id))).tuples())
    new = [row for row in rows if (row["gacha_ts"], row["pos"]) not in have]
    if not new:
        return 0
    # 用表而不是 ORM 实体一次批量插入；新增条数按 RETURNING 回来的行数算（PostgreSQL 上这种语句的 rowcount 是 -1）
    table = GachaRecord.__table__
    result = await session.execute(dialect_insert(session, table).on_conflict_do_nothing(index_elements=["character_id", "gacha_ts", "pos"]).returning(table.c.id), new)
    return len(result.all())


def write_json(path: Path, value: Any, **options: Any) -> None:
    """把 value 写成 JSON：先写同目录下的临时文件（权限 600），再整个替换，读的一方不会读到写了一半的文件。

    options 原样交给 json.dumps；不写 ensure_ascii 时中文按原样写入。
    """
    options.setdefault("ensure_ascii", False)
    prepare_text(path, (json.dumps(value, **options),)).replace(path)


SYNC_BYTES = 4 * 1024 * 1024


def prepare_text(path: Path, chunks: Iterable[str]) -> Path:
    """分段写好同目录的临时文件，调用方复核后再原子替换。"""
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        with tmp.open("wb") as stream:
            tmp.chmod(0o600)
            # 大文件若等到改名才落盘，会拖住同时提交的小事务。单段 JSON 也可能超过一整块。
            written = 0
            for chunk in chunks:
                data = memoryview(chunk.encode("utf-8"))
                while data:
                    size = min(len(data), SYNC_BYTES - written % SYNC_BYTES)
                    stream.write(data[:size])
                    data = data[size:]
                    written += size
                    if written % SYNC_BYTES == 0:
                        stream.flush()
                        os.fdatasync(stream.fileno())
            if written > SYNC_BYTES and written % SYNC_BYTES:
                stream.flush()
                os.fdatasync(stream.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


async def tell_superusers(content: Content, who: str) -> bool:
    """私聊发给每个超级用户，绝不发到群里；who 是写日志时的插件名。至少发到了一个人时返回 True。"""
    if not bot.online:
        logger.warning(f"{who}: not connected, superusers not told")
        return False
    told = False
    for person in bot.owners:
        try:
            await whisper(person, content)
            told = True
        except Exception as e:  # 一个人那里出错，不耽误告诉别人
            logger.warning(f"{who}: a superuser could not be told ({e if isinstance(e, NotSent) else type(e).__name__})")
    return told


HEYBOX_IMPORT = "/导入小黑盒 小黑盒ID"  # 一次补两款游戏
HEYBOX_HINT = f"官方接口只提供近期记录，如果你在小黑盒有更早的抽卡记录，可发送 {HEYBOX_IMPORT} 补全"
OLDER_PULLS = f"。更早的记录可发送 {HEYBOX_IMPORT} 补全"  # 接在“记录里没有……”后面，已经导入过的不说
HEYBOX_GAP_DAYS = 30  # 建号之后这么久还没有一条官方记录，才算可能缺了早期的抽卡（新玩家建号当天就会抽新手池）
HEYBOX_HINT_TIMES = 3  # 每个角色最多提醒几次：没用过小黑盒的老玩家不会一直被提醒
HEYBOX_HINT_VIEW = 600  # 秒：提醒过以后这么久之内接着看同一个角色（菜单、选卡池、翻页）算同一次，不再说、不再计
_hinted_at: dict[int, float] = {}  # 角色 -> 上次提醒的 time.monotonic()
HEYBOX_HINTS_FILE = Path(__file__).resolve().parents[1] / "data" / "shared" / "heybox_hints.json"


def _hints_shown() -> dict:
    try:
        return json.loads(HEYBOX_HINTS_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _just_hinted(character_id: int) -> bool:
    at = _hinted_at.get(character_id)
    return at is not None and time.monotonic() - at < HEYBOX_HINT_VIEW


def heybox_hints_left(character_id: int) -> bool:
    """这次看记录还会提醒：没说满 HEYBOX_HINT_TIMES 次，也不是刚提醒过的同一次浏览（只读，不计数）。"""
    return not _just_hinted(character_id) and _hints_shown().get(str(character_id), 0) < HEYBOX_HINT_TIMES


def heybox_hint(earliest: int | None, created: float | None, character_id: int) -> str:
    """抽卡记录页面上的提醒：返回一句话，或空字符串。

    earliest：最早一条抽卡记录的时间；导入过小黑盒的角色不用来问。
    要提醒：建号之后过了 HEYBOX_GAP_DAYS 天才有第一条官方记录
    （官方接口只给近几个月，更早的抽卡查不到了）。建号时间不知道时不提醒。有没有小黑盒数据这边看不出来，
    所以每个角色最多提醒 HEYBOX_HINT_TIMES 次，一次浏览（HEYBOX_HINT_VIEW 秒内接着看）只说、只计一次。
    绑定后的通知可能没送到，看记录时再说。
    """
    if earliest is None or not created or earliest - created < HEYBOX_GAP_DAYS * 86400 or _just_hinted(character_id):
        return ""
    shown = _hints_shown()
    key = str(character_id)
    if shown.get(key, 0) >= HEYBOX_HINT_TIMES:
        return ""
    shown[key] = shown.get(key, 0) + 1
    now = time.monotonic()
    for old in [c for c, at in _hinted_at.items() if now - at >= HEYBOX_HINT_VIEW]:
        del _hinted_at[old]
    _hinted_at[character_id] = now
    with contextlib.suppress(OSError):
        HEYBOX_HINTS_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_json(HEYBOX_HINTS_FILE, shown)
    return HEYBOX_HINT


BLOCKED_SKLAND_FILE = Path(__file__).resolve().parents[1] / "data" / "shared" / "blocked_skland.json"  # 森空岛账号编号的 JSON 列表


def blocked_skland() -> frozenset[str]:
    """封禁的森空岛账号编号。没有文件是空名单；读坏了抛出：调用方当作出错，绝不悄悄当成没人被封。"""
    if not BLOCKED_SKLAND_FILE.exists():
        return frozenset()
    return frozenset(map(str, json.loads(BLOCKED_SKLAND_FILE.read_text("utf-8"))))


def block_skland(ids: Iterable[str]) -> None:
    """把森空岛账号编号加进封禁名单（已在名单上的不重复）。名单读坏了抛出，不覆盖。"""
    have = sorted(blocked_skland())
    new = sorted({str(i) for i in ids if i} - set(have))
    if new:
        BLOCKED_SKLAND_FILE.parent.mkdir(parents=True, exist_ok=True)
        write_json(BLOCKED_SKLAND_FILE, have + new)
