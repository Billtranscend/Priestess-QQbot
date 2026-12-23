"""成员：一个人在机器人这里的编号。森空岛账号和抽卡记录都记在编号下面，号码只用来认人。

    model.py      两张表：成员，和他们的号码
    migrations/   建表

处理函数写上 `owner_id: MemberId` 就是发指令的人的编号，被 @ 的人用 member_id(号码)：都是第一次见到就建一个。
只想知道是不是认识的，用 owner_id_of。
"""

from __future__ import annotations

import asyncio
from typing import Annotated

from nonebot import require
from nonebot.adapters import Event
from nonebot.params import Depends
from nonebot.plugin import PluginMetadata
from sqlalchemy import select

require("nonebot_plugin_orm")
from nonebot_plugin_orm import get_session

from .model import PLATFORM, Bind, User

__plugin_meta__ = PluginMetadata(
    name="Members",
    description="给每个成员一个编号，记下他的号码。",
    usage="无指令，自动生效。",
    type="application",
)

_joining = asyncio.Lock()  # 一次只建一个：新成员连着发两条消息时，后一条等前一条建好，用同一个编号


async def owner_id_of(session, qq: str | int) -> int | None:
    """这个号码的成员编号；没和机器人说过话、也没被 @ 过的人是 None。"""
    query = select(Bind.bind_id).where(Bind.platform == PLATFORM, Bind.platform_id == str(qq))
    return (await session.scalars(query)).first()


async def member_numbers(session) -> dict[int, set[str]]:
    """成员编号 -> 他的号码（官方机器人上一个成员可能有占位编号和后来认出的 QQ 号）。"""
    numbers: dict[int, set[str]] = {}
    query = select(Bind.bind_id, Bind.platform_id).where(Bind.platform == PLATFORM)
    for owner_id, number in await session.execute(query):
        numbers.setdefault(owner_id, set()).add(str(number))
    return numbers


async def member_id(qq: str | int) -> int:
    """这个号码的成员编号；第一次见到的人现在就建一个。"""
    async with get_session() as session:
        if (known := await owner_id_of(session, qq)) is not None:
            return known
    async with _joining, get_session() as session:
        if (known := await owner_id_of(session, qq)) is not None:  # 等的时候，他的另一条消息已经建好了
            return known
        member = User(name=f"{PLATFORM}-{qq}")
        session.add(member)
        await session.flush()
        owner_id = member.id
        session.add(Bind(platform=PLATFORM, platform_id=str(qq), bind_id=owner_id, original_id=owner_id))
        await session.commit()
        return owner_id


async def _asker(event: Event) -> int:
    return await member_id(event.get_user_id())


MemberId = Annotated[int, Depends(_asker)]
