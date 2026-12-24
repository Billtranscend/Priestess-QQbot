"""正在跑的这个机器人：连着的平台、发消息的那一份规则、认识的人、归谁管。启动时装上，测试里装替身。"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

if TYPE_CHECKING:
    from .qq.api import Platform
    from .qq.outbox import Outbox
    from .qq.people import People
    from .qq.switch import Switch

platform: Platform
people: People
switch: Switch
outbox: Outbox
session: Callable[[], AsyncSession]  # 开一个数据库会话
owners: frozenset[str] = frozenset()  # 我归谁管（openid）
names: set[str] = set()  # 我的昵称：成员会手打“@昵称 /指令”
