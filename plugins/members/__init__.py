"""成员：一个人在机器人这里的编号。森空岛账号和抽卡记录都记在编号下面，openid（平台给的，一个人只有一个）只用来认人。

    model.py          两张表：成员，和怎么认出他
    migrations/       建表
    lists.py          退出名单这类文件里怎么写一个成员
    last_numbers.py   更早的版本按号码记的，第一次启动时收拾掉

处理函数写上 `owner_id: MemberId` 就是发指令的人的编号，被 @ 的人用 member_id(…)：都是第一次见到就建一个。
只想知道是不是认识的，用 owner_id_of。
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection
from typing import Annotated

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from priestess import bot
from priestess.app import on_start
from priestess.commands import Asked, provide
from priestess.database import get_session
from priestess.paths import data_dir
from priestess.qq.people import Member

from . import last_numbers
from .model import OPENID, Bind, User

_joining = asyncio.Lock()  # 一次只建一个：新成员连着发两条消息时，后一条等前一条建好，用同一个编号


async def owner_id_of(session: AsyncSession, openid: str) -> int | None:
    """这个人的成员编号；没和机器人说过话、也没被 @ 过的人是 None。"""
    return await session.scalar(select(Bind.bind_id).where(Bind.platform == OPENID, Bind.platform_id == openid))


async def members_by_openid(session: AsyncSession, openids: Collection[str] | None = None) -> dict[str, int]:
    """openid -> 成员编号。不指定范围时给全员采集用。"""
    query = select(Bind.platform_id, Bind.bind_id).where(Bind.platform == OPENID)
    if openids is not None:
        if not openids:
            return {}
        query = query.where(Bind.platform_id.in_(openids))
    return dict((await session.execute(query)).tuples().all())


def roster(asked: Asked) -> list[Member]:
    """查身份和取群名片用同一份名单，私聊没有群成员。"""
    return bot.people.members_of(asked.message.chat.id) if asked.in_group else []


def names_here(people: list[Member], members: dict[str, int]) -> dict[int, str]:
    """他问的这个群里有哪些成员：成员编号 -> 群里怎么称呼，不知道的是空的；私聊里谁都没有。

    members 是 members_by_openid 给的。两个 QQ 合成一个成员、又都在群里的，用排在前面的那个名字。
    """
    names: dict[int, str] = {}
    for one in people:
        if one.id in members:
            names.setdefault(members[one.id], one.name.strip())
    return names


async def member_id(openid: str) -> int:
    """这个人的成员编号；第一次见到的人现在就建一个。"""
    async with get_session() as session:
        if (known := await owner_id_of(session, openid)) is not None:
            return known
    async with _joining, get_session() as session:
        if (known := await owner_id_of(session, openid)) is not None:  # 等的时候，他的另一条消息已经建好了
            return known
        session.add(member := User(name=f"{OPENID}-{openid}"))
        await session.flush()
        owner_id = member.id
        session.add(Bind(platform=OPENID, platform_id=openid, bind_id=owner_id, original_id=owner_id))
        await session.commit()
        return owner_id


MemberId = Annotated[int, "发指令的人的成员编号"]
provide(MemberId, lambda asked: member_id(asked.sender.id))


@on_start
async def _put_numbers_away() -> None:
    """换上这一版后的第一次启动才有事做。bot.py 里它排在用到那些文件的插件前面；做不成就不启动。"""
    if not last_numbers.over(data_dir()):
        async with get_session() as session:
            last_numbers.put_away(data_dir(), {*await session.scalars(select(User.id))})
