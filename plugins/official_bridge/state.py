"""桥接各部分共用的东西：配置、编号映射表、各个桥接实例，以及当前在线的机器人。"""

from __future__ import annotations

import asyncio
import json

from nonebot import get_driver, get_plugin_config, logger, require
from pydantic import BaseModel

require("nonebot_plugin_localstore")

import nonebot_plugin_localstore as store  # noqa: E402

from .bridge import Bridge  # noqa: E402
from .idmap import IdMap  # noqa: E402
from .relay import Relay  # noqa: E402

try:
    from ..strict_command import strict  # noqa: E402
except ImportError:  # 单独加载时
    strict = None

class Config(BaseModel):
    official_bridge_onebot_clients: list[dict] = []
    official_bridge_self_id: str | None = None
    official_bridge_mention_markup: bool = False
    official_bridge_members_authoritative: bool = False
    official_bridge_forward_stitch_height: int = 0  # 合并转发卡片的各页图片拼成不超过这个高度的长图；0：逐页发送


config = get_plugin_config(Config)
driver = get_driver()
DATA_DIR = store.get_plugin_data_dir()
idmap = IdMap(DATA_DIR / "idmap.sqlite3")
bridges: dict[str, Bridge] = {}
BLOCKED_FILE = DATA_DIR / "blocked.json"  # 封禁的用户编号（JSON 列表）：他们的消息、按钮、通知都不交给插件
_blocked: tuple[float, frozenset[str]] = (-1.0, frozenset())


def _blocked_on_disk() -> frozenset[str]:
    return frozenset(map(str, json.loads(BLOCKED_FILE.read_text("utf-8"))))


def blocked_users() -> frozenset[str]:
    """封禁的用户编号。没有文件是空名单；按修改时间重读，读坏了沿用上一次读到的（同一份坏文件只记一次警告）。"""
    global _blocked
    try:
        mtime = BLOCKED_FILE.stat().st_mtime
    except OSError:
        return frozenset()
    if mtime != _blocked[0]:
        try:
            _blocked = (mtime, _blocked_on_disk())
        except (OSError, ValueError, TypeError) as e:
            logger.warning(f"official bridge: blocked list unreadable ({type(e).__name__}): the last good one stays in use")
            _blocked = (mtime, _blocked[1])
    return _blocked[1]


def block_user(user_id: int | str) -> None:
    """把一个用户编号加进封禁名单（先写临时文件再整个替换，600）。名单读坏了抛出，不覆盖：
    沿用着的上一份在重启后是空的，写回去等于把原来封的人都放出来。"""
    try:
        users = _blocked_on_disk() if BLOCKED_FILE.exists() else frozenset()
    except (OSError, ValueError, TypeError) as e:
        logger.error(f"official bridge: blocked list unreadable ({type(e).__name__}): nobody was added to it")
        raise
    if str(user_id) in users:
        return
    tmp = BLOCKED_FILE.with_name(f".{BLOCKED_FILE.name}.tmp")
    tmp.write_text(json.dumps(sorted(users | {str(user_id)})), "utf-8")
    tmp.chmod(0o600)
    tmp.replace(BLOCKED_FILE)


online: set[str] = set()  # 当前连着的官方机器人（AppID）
background: set[asyncio.Task] = set()  # 运行中的任务放在这里，免得被垃圾回收

relay = Relay(config.official_bridge_onebot_clients, lambda: next((b for q, b in bridges.items() if q in online), None))
