"""成员：一个人在机器人这里的编号。森空岛账号和抽卡记录都记在编号下面，openid 和号码只用来认人。

    model.py      两张表：成员，和怎么认出他
    migrations/   建表
    keys.py       启动时把按号码记的竞速成绩和配装换成按编号记

处理函数写上 `owner_id: MemberId` 就是发指令的人的编号，被 @ 的人用 member_id(…)：都是第一次见到就建一个。
只想知道是不是认识的，用 owner_id_of。
退出名单这类文件里，一个人写成他的号码，没有号码的写 o<编号>（to_list）；读的时候两种都认（marked、marks_of）。

认人先看 openid（平台给的，一个人只有一个）。号码是桥接替他编的，或者早先认出的 QQ 号，只在那个成员还没记下 openid 时才算：
编号映射表要是从旧备份恢复过，同一个号码可能又发给了别人。
"""

from __future__ import annotations

import asyncio
import sys
from collections import Counter
from typing import Annotated

from loguru import logger
from nonebot.adapters import Event
from nonebot.params import Depends
from nonebot.plugin import PluginMetadata
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from priestess.app import on_start
from priestess.commands import provide
from priestess.database import get_session
from priestess.paths import data_dir

from . import keys
from .model import OPENID, PLATFORM, Bind, User

__plugin_meta__ = PluginMetadata(
    name="Members",
    description="给每个成员一个编号，记下怎么认出他。",
    usage="无指令，自动生效。",
    type="application",
)

OPENID_LONGEST = 64  # 表里放得下的；平台给的都是 32 个字符
_joining = asyncio.Lock()  # 一次只建一个：新成员连着发两条消息时，后一条等前一条建好，用同一个编号
_known: dict[str, int] = {}  # 号码 -> 成员编号：启动时读全，来了新成员就加上。号码是谁不会再变，所以不会过时


def _register():
    """桥接的编号映射表：openid 和号码互相查。没有桥接时是 None。"""
    return getattr(sys.modules.get("plugins.official_bridge"), "idmap", None)  # 用到时再取：不依赖插件的加载顺序


def _names_of(who: str | int) -> tuple[str, str]:
    """（openid，号码）：给的是哪个都行，另一个去查；不知道的是空的。openid 是 32 个字符，号码没有这么长。"""
    given, register = str(who), _register()
    if given.isdigit() and len(given) < 32:
        openid = register.user_openid(int(given)) if register is not None else None
        return (openid if openid and len(openid) <= OPENID_LONGEST else ""), given
    return given, str(register.user_id(given)) if register is not None else ""


async def _find(session: AsyncSession, who: str | int) -> tuple[int | None, tuple[Bind, ...]]:
    """（成员编号，还该补上的行）。补的行没有编号，建成员时再填。"""
    openid, number = _names_of(who)
    lacking = {platform: Bind(platform=platform, platform_id=name)
               for platform, name in ((OPENID, openid), (PLATFORM, number)) if name}
    if not lacking:
        return None, ()
    asked = or_(*(and_(Bind.platform == row.platform, Bind.platform_id == row.platform_id) for row in lacking.values()))
    rows = await session.execute(select(Bind.platform, Bind.bind_id, Bind.original_id).where(asked))
    known = {platform: (owner, owner != first) for platform, owner, first in rows.tuples()}  # 后一项：他自己把两个 QQ 合成了一个成员
    for platform in known:
        del lacking[platform]
    by_openid, (by_number, joined) = known.get(OPENID, (None, False))[0], known.get(PLATFORM, (None, False))
    if by_openid is not None:
        if by_number not in (None, by_openid):
            logger.warning("Members: an openid and its number belong to two members; the openid counts")
        return by_openid, tuple(lacking.values())
    if by_number is not None and openid and not joined:
        others = select(Bind.bind_id).where(Bind.platform == OPENID, Bind.bind_id == by_number).limit(1)
        if await session.scalar(others) is not None:
            logger.warning("Members: a number on record belongs to somebody with another openid; not used")
            return None, tuple(lacking.values())
    return by_number, tuple(lacking.values())


async def owner_id_of(session: AsyncSession, who: str | int) -> int | None:
    """这个人（openid 或号码）的成员编号；没和机器人说过话、也没被 @ 过的人是 None。"""
    return (await _find(session, who))[0]


async def member_numbers(session: AsyncSession) -> dict[int, set[str]]:
    """成员编号 -> 他的号码（一个成员可能有占位编号和后来认出的 QQ 号）。"""
    numbers: dict[int, set[str]] = {}
    query = select(Bind.bind_id, Bind.platform_id).where(Bind.platform == PLATFORM)
    for owner_id, number in await session.execute(query):
        numbers.setdefault(owner_id, set()).add(str(number))
    return numbers


async def members_by_openid(session: AsyncSession) -> dict[str, int]:
    """openid -> 成员编号，全部成员。"""
    query = select(Bind.platform_id, Bind.bind_id).where(Bind.platform == OPENID)
    return dict((await session.execute(query)).tuples().all())


async def member_id(who: str | int) -> int:
    """这个人（openid 或号码）的成员编号；第一次见到的人现在就建一个，只有号码的补上 openid。"""
    async with get_session() as session:
        known, missing = await _find(session, who)
    if known is not None and not missing:
        return known
    async with _joining, get_session() as session:
        owner_id, missing = await _find(session, who)  # 等的时候，他的另一条消息已经建好了
        if owner_id is None:
            first = missing[0]  # 有 openid 的用它起名：名字不能重复，而号码可能发过两次
            session.add(member := User(name=f"{first.platform}-{first.platform_id}"))
            await session.flush()
            owner_id = member.id
        for row in missing:
            row.bind_id = row.original_id = owner_id
            session.add(row)
        numbers = [row.platform_id for row in missing if row.platform == PLATFORM]
        await session.commit()
        _known.update(dict.fromkeys(numbers, owner_id))
        return owner_id


async def _asker(event: Event) -> int:
    return await member_id(event.get_user_id())


MemberId = Annotated[int, Depends(_asker)]
provide(MemberId, lambda asked: member_id(asked.sender.id))


# ── 名单上怎么写一个人 ────────────────────────────────────────────


def mark(owner_id: int) -> str:
    """名单上代表一个成员的标记。号码会变，编号不会；前面带个 o，也不会和短的 QQ 号混起来。"""
    return f"o{owner_id}"


def marked(text: str) -> int | None:
    """名单上的一个标记（o<成员编号>，或者号码）是哪个成员；不认识的号码是 None。不查数据库，在别的线程里也能用。"""
    return int(text[1:]) if text.startswith("o") and text[1:].isdigit() else _known.get(text)


async def marks_of(owner_id: int) -> set[str]:
    """一个成员在名单上可能写成的样子：他的每个号码，和编号。重新加入时全都去掉，退出时写 to_list 挑的那几个。"""
    async with get_session() as session:
        query = select(Bind.platform_id).where(Bind.platform == PLATFORM, Bind.bind_id == owner_id)
        return {mark(owner_id), *(str(number) for number in await session.scalars(query))}


def to_list(marks: set[str]) -> set[str]:
    """退出时写哪几个。有号码就只写号码，旧版本的名单只认它；两样都写的话，在旧版本上重新加入只会去掉号码，再换回来又没有他了。"""
    return {one for one in marks if one.isdigit()} or marks


# ── 启动 ────────────────────────────────────────────────────────


@on_start
async def _get_ready() -> None:
    """记住每个号码是谁，再把按号码记的成绩和配装换成按编号记。做不成就不让机器人启动：照样跑下去，榜单会是空的。

    bot.py 里它排在定时任务和用到这些文件的插件前面：它们第一次读的时候，已经换好了。"""
    async with get_session() as session:
        everybody = await member_numbers(session)
    _known.update((number, owner) for owner, numbers in everybody.items() for number in numbers)
    await asyncio.to_thread(keys.bring_up_to_date, data_dir(), _known)


@on_start
async def _complete() -> None:
    """接收消息之前，给只记着号码的成员补上 openid。旧版本回来跑过一阵的话，那段时间新来的也在这里补。

    补不成也照常启动：各人下次说话时还会补上自己的。
    """
    if (register := _register()) is None:
        return
    try:
        counts = await _add_openids(register)
    except Exception as e:
        logger.error(f"Members: openids not completed ({type(e).__name__})")
        return
    logger.info(f"Members: openids on record {counts['before']}, added {counts['added']}, "
                f"numbers without one {counts['number only']}")
    if counts["in doubt"]:
        logger.error(f"Members: {counts['in doubt']} numbers point to a member whose openid is another one; "
                     "left as they are")


async def _add_openids(register) -> Counter:
    async with get_session() as session:
        query = select(Bind.platform, Bind.platform_id, Bind.bind_id, Bind.original_id)
        rows = (await session.execute(query)).tuples().all()
        numbers = sorted((owner, number, first) for platform, number, owner, first in rows if platform == PLATFORM)
        register.skip_numbers(max((int(number) for _, number, _ in numbers if number.isdigit()), default=0))
        owner_of = {openid: owner for platform, openid, owner, _ in rows if platform == OPENID}
        named, counts = set(owner_of.values()), Counter(before=len(owner_of))
        for owner, number, first in numbers:
            openid = register.user_openid(int(number)) if number.isdigit() else None
            if not openid or len(openid) > OPENID_LONGEST:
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
