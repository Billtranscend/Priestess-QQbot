"""正在跑的这个机器人：连着的平台、收和发的入口、认识的人、归谁管。启动时装上，测试里装替身。"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from .qq.api import Platform
    from .qq.gateway import Gateway
    from .qq.inbox import Inbox
    from .qq.outbox import Outbox
    from .qq.people import People
    from .qq.switch import Switch

platform: Platform
people: People
switch: Switch
inbox: Inbox
outbox: Outbox
session: Callable[[], AsyncSession]  # 开一个数据库会话
gateway: Gateway | None = None  # 和平台连着的那条线；没写是哪个机器人时没有
online = False  # 那条线通着没有：断着的时候不主动发，等连上了再说
owners: frozenset[str] = frozenset()  # 我归谁管（openid）
names: set[str] = set()  # 我的昵称：成员会手打“@昵称 /指令”
