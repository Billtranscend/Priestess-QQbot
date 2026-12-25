"""成员：一个人在机器人这里的编号。森空岛账号和抽卡记录都记在编号下面，openid（平台给的，一个人只有一个）只用来认人。

    model.py      两张表：成员，和怎么认出他
    migrations/   建表
    keys.py       启动时把旧文件里的号码换成编号

处理函数写上 `owner_id: MemberId` 就是发指令的人的编号，被 @ 的人用 member_id(…)：都是第一次见到就建一个。
只想知道是不是认识的，用 owner_id_of。
退出名单这类文件里，一个人写成 o<编号>（on_list、off_list、marked）；早先写的号码启动时换掉，手写的也认。
"""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import Annotated

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from priestess import bot
from priestess.app import on_start
from priestess.commands import Asked, provide
from priestess.database import get_session
from priestess.paths import data_dir

from . import keys
from .model import OPENID, PLATFORM, Bind, User

_joining = asyncio.Lock()  # 一次只建一个：新成员连着发两条消息时，后一条等前一条建好，用同一个编号
_known: dict[str, int] = {}  # 早先的号码 -> 成员编号：启动时读全


async def owner_id_of(session: AsyncSession, openid: str) -> int | None:
    """这个人的成员编号；没和机器人说过话、也没被 @ 过的人是 None。"""
    return await session.scalar(select(Bind.bind_id).where(Bind.platform == OPENID, Bind.platform_id == openid))


async def member_numbers(session: AsyncSession) -> dict[int, set[str]]:
    """成员编号 -> 他早先的号码（可能不止一个：机器人编的，和认出的 QQ 号）。"""
    numbers: dict[int, set[str]] = {}
    query = select(Bind.bind_id, Bind.platform_id).where(Bind.platform == PLATFORM)
    for owner_id, number in await session.execute(query):
        numbers.setdefault(owner_id, set()).add(str(number))
    return numbers


async def members_by_openid(session: AsyncSession) -> dict[str, int]:
    """openid -> 成员编号，全部成员。"""
    query = select(Bind.platform_id, Bind.bind_id).where(Bind.platform == OPENID)
    return dict((await session.execute(query)).tuples().all())


def names_here(asked: Asked, members: dict[str, int]) -> dict[int, str]:
    """他问的这个群里有哪些成员：成员编号 -> 群里怎么称呼，不知道的是空的；私聊里谁都没有。

    members 是 members_by_openid 给的。两个 QQ 合成一个成员、又都在群里的，用排在前面的那个名字。
    """
    names: dict[int, str] = {}
    for one in bot.people.members_of(asked.message.chat.id) if asked.in_group else ():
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


# ── 名单上怎么写一个人 ────────────────────────────────────────────


def marked(text: str) -> int | None:
    """名单上的一项（o<成员编号>，或者早先的号码）是哪个成员；不认识的号码是 None。不查数据库，在别的线程里也能用。"""
    return int(text[1:]) if text.startswith("o") and text[1:].isdigit() else _known.get(text)


def on_list(listed: set[str], owner_id: int) -> set[str]:
    """名单上加上他。号码会变，编号不会；前面带个 o，也不会和短的 QQ 号混起来。"""
    return listed | {f"o{owner_id}"}


def off_list(listed: set[str], owner_id: int) -> set[str]:
    """名单上去掉他，手写成号码的也去掉：少去一样，他就还被藏着。"""
    return {one for one in listed if marked(one) != owner_id}


# ── 启动 ────────────────────────────────────────────────────────


@on_start
async def _get_ready() -> None:
    """记住早先的号码各是谁，再把旧文件里的号码换成编号。做不成就不让机器人启动：照样跑下去，榜单会是空的。

    bot.py 里它排在定时任务和用到这些文件的插件前面：它们第一次读的时候，已经换好了。"""
    async with get_session() as session:
        everybody = await member_numbers(session)
    _known.update((number, owner) for owner, numbers in everybody.items() for number in numbers)
    await asyncio.to_thread(keys.bring_up_to_date, data_dir(), _known)
    keys.rewrite_half_done(data_dir(), bot.people)
    left = await asyncio.to_thread(keys.rewrite_lists, data_dir(), _known)
    # 名单上还不是成员的人，平台认得的现在就建：等他自己来的话，新成员没有号码，名单就管不到他了
    if waiting := {number: openid for number in left if (openid := bot.people.person_of(number)) is not None}:
        _known.update({number: await member_id(openid) for number, openid in waiting.items()})
        await asyncio.to_thread(keys.rewrite_lists, data_dir(), _known)


@on_start
async def _complete() -> None:
    """接收消息之前，给早先只记着号码的成员补上 openid：没有的话，他下次说话就成了另一个人。所以补不成也不启动。"""
    counts = await _add_openids()
    logger.info(f"Members: openids on record {counts['before']}, added {counts['added']}, "
                f"numbers without one {counts['number only']}")
    if counts["in doubt"]:
        logger.error(f"Members: {counts['in doubt']} numbers point to a member whose openid is another one; "
                     "left as they are")


async def _add_openids() -> Counter:
    async with get_session() as session:
        query = select(Bind.platform, Bind.platform_id, Bind.bind_id, Bind.original_id)
        rows = (await session.execute(query)).tuples().all()
        numbers = sorted((owner, number, first) for platform, number, owner, first in rows if platform == PLATFORM)
        owner_of = {openid: owner for platform, openid, owner, _ in rows if platform == OPENID}
        named, counts = set(owner_of.values()), Counter(before=len(owner_of))
        for owner, number, first in numbers:
            openid = bot.people.person_of(number)
            if openid is None:
                counts["number only"] += 1
            elif openid in owner_of or owner in named and owner == first:  # 两个 QQ 合成一个成员的，各有各的 openid
                counts["in doubt"] += owner_of.get(openid) != owner
            else:
                session.add(Bind(platform=OPENID, platform_id=openid, bind_id=owner, original_id=owner))
                owner_of[openid] = owner
                named.add(owner)
                counts["added"] += 1
        await session.commit()
    return counts
