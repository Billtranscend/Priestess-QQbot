"""几个插件共用的小工具（普通模块，不是插件）。

- write_json：原子地写 JSON 文件；
- first_bot：定时任务里取一个可用的 OneBot V11 机器人；
- tell_superusers：私聊告诉每个超级用户一件事；
- bot_left_group：通知是“机器人自己不在这个群了”（被移出，或群已解散），各插件据此清掉该群的数据；
- unprompted_refused：主动发到群里的消息被拒，因为这个群没开「机器人主动在群聊内发言」；
- heybox_hint / heybox_hints_left：抽卡记录页面上提醒成员可以从小黑盒补全更早的记录；
- begin_write / dialect_insert：主库是 SQLite 还是 PostgreSQL 时各用各的写法；
- SSL_CONTEXT / share_default_ssl：所有 httpx 客户端共用一份证书配置；
- find_browsers：画图用的 Chromium 装在哪里；
- insert_new：把一个角色还没有的抽卡记录一次批量插入（两款游戏的同步共用）。
- blocked_skland：封禁的森空岛账号（不能再绑定，启动时清掉还绑着的）；封禁的用户编号在 plugins/official_bridge。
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
from nonebot.adapters import Event
from nonebot.adapters.onebot.v11 import Message
from nonebot.exception import AdapterException
from sqlalchemy import select, text
from sqlalchemy.dialects import postgresql, sqlite

from priestess.qq.api import PlatformError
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
    """让不传 verify 的 httpx 客户端（下载游戏数据的、NoneBot 的 httpx 驱动等）也用 SSL_CONTEXT，证书包和校验方式不变。

    换的是 httpx 的私有函数，只认核对过的版本和签名；装了 h2 时也不换：http2 客户端会把共用配置的 ALPN 改成含 h2。
    """
    from loguru import logger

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


def bot_left_group(event: Event) -> bool:
    """群成员减少的通知里，离开的是机器人自己。"""
    return getattr(event, "notice_type", None) == "group_decrease" and str(getattr(event, "user_id", "")) == str(getattr(event, "self_id", None))


async def begin_write(session) -> None:
    """开始一次短写入，让它和同一成员的解绑、重新绑定排队。

    SQLite 只能锁整个库（BEGIN IMMEDIATE）。PostgreSQL 这里什么都不做：调用方读要核对的行时加
    with_for_update()，只锁这几行，别的成员照常写。SQLite 不认 FOR UPDATE，生成的语句里不会有它。
    """
    if session.bind.dialect.name == "sqlite":
        await session.execute(text("BEGIN IMMEDIATE"))


DEADLOCK = "40P01"  # PostgreSQL 判了死锁：两边各锁了对方要的行，它让其中一边整个事务作废


async def retry_deadlock(write, tries: int = 3):
    """跑一次写事务（write 是不带参数、每次新开会话的协程函数）；被 PostgreSQL 判了死锁就整个重来，最多 tries 次。
    成员重新扫码、体检和同步保存恰好同时碰到同一个账号时会这样，几毫秒的事；SQLite 锁整个库，不会有。"""
    from sqlalchemy.exc import DBAPIError

    for attempt in range(tries):
        try:
            return await write()
        except DBAPIError as e:
            if attempt == tries - 1 or getattr(e.orig, "sqlstate", None) != DEADLOCK:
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


UNPROMPTED_REFUSED = 40_034_105  # 官方平台：群里没开「机器人主动在群聊内发言」，重试也一样
TOO_FAST = 40_034_100  # 官方平台：主动消息发送超过频控限制
PLATFORM_BROKE = range(50_000_000, 60_000_000)  # 官方平台：服务端内部错误，可以重试
NOT_CONNECTED = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


def unprompted_refused(e: Exception) -> bool:
    """主动发到群里的消息被拒，因为这个群没开「机器人主动在群聊内发言」：那个群什么也没收到。

    桥接回的是 OneBot 的 ActionFailed，错误码在 info 里（它没有 retcode 属性）。
    """
    return _retcode(e) == UNPROMPTED_REFUSED


def _retcode(e: Exception) -> int | None:
    return (getattr(e, "info", None) or {}).get("retcode")


def reason(e: Exception) -> str:
    """写进日志的原因：平台的错误码；没有时（桥接这时给 1）是最里面那个异常的名字，比如哪一种超时。"""
    if answered(e):
        return f"{_retcode(e)}"
    while isinstance(e, (AdapterException, NotSent, PlatformError)) and e.__cause__ is not None:
        e = e.__cause__
    return type(e).__name__


def too_fast(e: Exception) -> bool:
    """平台说主动消息发得太快了。"""
    return _retcode(e) == TOO_FAST or getattr(e.__cause__, "status_code", None) == 429


def no_room(e: Exception) -> bool:
    """这一分钟的名额被别处用完了，没有去问平台：不算试过一次。"""
    return getattr(e if isinstance(e, NotSent) else e.__cause__, "no_room", False)


def _never_connected(e: BaseException | None) -> bool:
    """连接都没建起来，什么也没发出去。外面包了几层不一定（换令牌时没连上的少一层），所以一层层找。"""
    while e is not None and not isinstance(e, NOT_CONNECTED):
        e = e.__cause__
    return e is not None


def not_taken(e: Exception) -> bool:
    """平台明确没有收下这条消息，可以再发：说太快了、它自己出错、根本没连上。

    等回答时超时、断线的不算：可能已经发出去了，再发会重复。
    """
    if isinstance(cause := e if isinstance(e, NotSent) else e.__cause__, NotSent):
        return cause.again
    # 没有错误码的当作 0：None 不是整数，range 会拿一千万个数挨个去比，整个机器人停住三分之一秒
    return too_fast(e) or (_retcode(e) or 0) in PLATFORM_BROKE or _never_connected(e)


def nothing_sent(e: Exception) -> bool:
    """图没交上去：桥接说得出这时消息还一个字都没发。"""
    return getattr(e, "nothing_sent", False) or getattr(e.__cause__, "nothing_sent", False)


def answered(e: Exception) -> bool:
    """平台回答了，说不行。没等到回答时桥接给的错误码是 1：消息可能已经到了，再发会重复。"""
    return (_retcode(e) or 1) > 1


def write_json(path: Path, value: Any, **options: Any) -> None:
    """把 value 写成 JSON：先写同目录下的临时文件（权限 600），再整个替换，读的一方不会读到写了一半的文件。

    options 原样交给 json.dumps；不写 ensure_ascii 时中文按原样写入。
    """
    options.setdefault("ensure_ascii", False)
    prepare_text(path, (json.dumps(value, **options),)).replace(path)


def prepare_text(path: Path, chunks: Iterable[str]) -> Path:
    """分段写好同目录的临时文件，调用方复核后再原子替换。"""
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as stream:
            tmp.chmod(0o600)
            stream.writelines(chunks)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def first_bot():
    """当前连着的第一个 OneBot V11 机器人（就是桥接的官方机器人），没有时为 None。"""
    from nonebot import get_bots
    from nonebot.adapters.onebot.v11 import Bot

    return next((bot for bot in get_bots().values() if isinstance(bot, Bot)), None)


async def tell_superusers(text: str | Message, who: str) -> bool:
    """私聊发给每个超级用户，绝不发到群里；who 是写日志时的插件名。至少发到了一个人时返回 True。"""
    from loguru import logger
    from nonebot import get_driver

    bot = first_bot()
    if bot is None:
        logger.warning(f"{who}: no bot online, superusers not told")
        return False
    told = False
    for user_id in get_driver().config.superusers:
        try:
            await bot.send_private_msg(user_id=int(user_id), message=text)
            told = True
        except Exception as e:
            logger.warning(f"{who}: a superuser could not be told ({type(e).__name__})")
    return told


HEYBOX_IMPORT = "/导入小黑盒 小黑盒ID"  # 一次补两款游戏
HEYBOX_HINT = f"官方接口只提供近期记录，如果你在小黑盒有更早的抽卡记录，可发送 {HEYBOX_IMPORT} 补全"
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


def heybox_hint(earliest: int | None, imported: bool, app_code: str, created: float | None, character_id: int) -> str:
    """抽卡记录页面上的提醒：返回一句话，或空字符串。

    earliest：最早一条抽卡记录的时间；imported：有没有导入过小黑盒的行（pos 为负）。
    要提醒：没导入过小黑盒，而建号之后过了 HEYBOX_GAP_DAYS 天才有第一条官方记录
    （官方接口只给近几个月，更早的抽卡查不到了）。建号时间不知道时不提醒。有没有小黑盒数据这边看不出来，
    所以每个角色最多提醒 HEYBOX_HINT_TIMES 次，一次浏览（HEYBOX_HINT_VIEW 秒内接着看）只说、只计一次。
    绑定后的通知可能没送到，看记录时再说。
    """
    if earliest is None or imported or not created or earliest - created < HEYBOX_GAP_DAYS * 86400 or _just_hinted(character_id):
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
