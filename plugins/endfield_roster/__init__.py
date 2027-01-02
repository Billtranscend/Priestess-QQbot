"""终末地账号卡和干员练度（/zmd开盒 [@用户] [筛选词…] [第N页] [角色序号]，或者 /zmd开盒 养成统计）。

首页显示账号概况、据点和练度最高的一页干员。指定筛选词或页码时只显示干员。

    page.py           画账号卡和干员
    money.py          首页的三种货币
    training.py       养成统计的数字
    training_page.py  画养成统计
    query.py          筛选词和先后
    missing.py        未拥有的干员和武器
指令后面写了什么、翻页和按钮用 plugins/open_box.py，和 /mrfz开盒 相同。
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import replace
from functools import partial

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from plugins import ef_theme, endfield_wiki
from plugins.command_words import CODE_EXPIRED, MENTION_NOT_SEEN, glues, typed_mention
from plugins.endfield_wiki import ZMD_NOT_READY
from plugins.members import MemberId, member_id
from plugins.open_box import (
    CARD_FAILED, COUNT, NO_OPERATORS, TRAINING, UNOWNED, Box, CardRequest, card_session, inventory_login, page_of,
    read_bag,
)
from plugins.skland.api import SklandAPI
from plugins.skland.model import Character, SkUser
from plugins.skland.replies import check_user_character, refused
from plugins.skland.schemas.account import CRED
from plugins.skland.schemas.ef_card import EndfieldCard
from plugins.skland.schemas.ef_training import Backpack, TrainingCard
from plugins.skland.services.auth import CredentialState, refresh_credentials
from priestess import Asked, AsyncSession, answer, command, finish, logger
from priestess.qq.outbox import NotSent

from . import missing, money, page, training_page
from .query import OperatorQuery, filter_words, list_operators, read_query, skill_levels
from .training import rank

ReadWeapons = Callable[[], Awaitable[set[str] | None]]  # 要列未拥有的武器时才去读
ReadBag = Callable[[], Awaitable[Backpack | None]]

BOX = Box(
    code="endfield_operators", command="/zmd开盒", filters=(),  # 有哪些照资料库，发的时候填（_with_filters）
    log_name="Endfield operator",
    per_row=4,  # 连翻页的一行一共四排，一条消息放得下
    pages_in_words=True,
)
EVERYONE = {"all", "全部"}  # 不筛选，和没写一样
GAME_UID = re.compile(r"\d{6,12}")
UID_NOT_FOUND = "没找到这个游戏 UID：只能查绑定了我的终末地角色"
NOTHING_MISSING = "没有匹配的干员和武器（持有 {} 位干员） · {}"
ALL_OWNED = "干员都齐了，{}的武器也都齐了"
WEAPONS_FAILED = "\n武器这次没读到，请稍后再试"


@refresh_credentials
async def _fetch_card(user: SkUser, char: Character, model: type[EndfieldCard]) -> EndfieldCard:
    return await SklandAPI.endfield_card(
        CRED(cred=user.cred, token=user.cred_token),
        user_id=user.skland_user_id, role_id=char.role_id, server_id=char.channel_master_id, model=model,
    )


@refresh_credentials
async def _fetch_weapons(user: CredentialState, role_id: str, server_id: str) -> set[str]:
    return await SklandAPI.endfield_weapons(CRED(cred=user.cred, token=user.cred_token), role_id=role_id, server_id=server_id)


async def _by_game_uid(session: AsyncSession, uid: str) -> tuple[SkUser, Character] | None:
    """游戏内可查的号码是 role_id，uid 是森空岛的绑定编号。"""
    statement = (
        select(SkUser, Character)
        .join(Character, Character.account_id == SkUser.id)
        .where(Character.app_code == "endfield", Character.role_id == uid)
        .order_by(Character.id)
        .limit(1)
    )
    row = (await session.execute(statement)).first()
    return (row[0], row[1]) if row is not None else None


def _uid_asked(asked: Asked, request: CardRequest) -> str:
    """超级用户私聊时，指令后面第一个词可以是要查的游戏 UID。"""
    first = request.words[0] if request.words and request.person is None else ""
    return first if asked.by_owner and not asked.in_group and GAME_UID.fullmatch(first) else ""


async def _role_with_uid(session: AsyncSession, uid: str) -> tuple[SkUser, Character]:
    logger.info("Endfield roster: lookup by game UID")
    try:
        selected = await _by_game_uid(session, uid)
    except SQLAlchemyError as e:
        logger.warning(f"Endfield roster: game UID lookup failed ({type(e).__name__})")
        await finish(CARD_FAILED)
    if selected is None:
        await finish(UID_NOT_FOUND)
    return selected


async def load_card(
    session: AsyncSession, user: SkUser, character: Character, own: bool, model: type[EndfieldCard], *, with_money: bool = False,
) -> tuple[EndfieldCard, money.Held | None]:
    """角色卡，和同时读的三种货币（with_money 时）。"""
    async with card_session(session, user, "Endfield roster"):
        held = asyncio.create_task(money.read(user.access_token, character.uid, character.channel_master_id)) if with_money else None
        try:
            return await _fetch_card(user, character, model), await held if held else None
        except Exception as e:
            if text := await refused(e, user, character, own=own):
                logger.info(f"Endfield roster: login expired or role gone ({type(e).__name__})")
                await finish(text)
            logger.warning(f"Endfield roster: card failed ({type(e).__name__})")  # 异常详情里可能有游戏 UID
            await finish(CARD_FAILED)


async def _owned_weapons(session: AsyncSession, user: SkUser, role_id: str, server_id: str) -> set[str] | None:
    """账号里全部武器的编号；没读到是 None，干员照样列。"""
    try:
        return await _fetch_weapons(await inventory_login(session, user), role_id, server_id)
    except Exception as e:
        logger.warning(f"Endfield roster: weapons not read ({type(e).__name__})")
        return None


async def _missing_operators(card: EndfieldCard, query: OperatorQuery) -> list[missing.MissingOperator]:
    """群友持有的名单要读一个大文件，不占着事件循环。"""
    return await asyncio.to_thread(missing.list_missing, {char.charData.name for char in card.chars}, query)


async def _find_missing(card: EndfieldCard, query: OperatorQuery, weapons: ReadWeapons) -> missing.Missing:
    if not card.chars:  # 隐藏了名片的人一位都读不到，不能说成全都没有
        return missing.Missing([])
    operators = await _missing_operators(card, query)
    if query.about_operators:
        return missing.Missing(operators)
    owned = await weapons()
    lacking = await asyncio.to_thread(missing.list_weapons, owned, query) if owned else None
    usual = "" if query.stars else missing.star_names(missing.usual_stars())
    return missing.Missing(operators, lacking or [], with_weapons=True, usual=usual, unread=lacking is None)


def _nothing_missing(card: EndfieldCard, query: OperatorQuery, lacking: missing.Missing) -> str:
    """一样也列不出来时该回的话。"""
    if lacking.unread or not lacking.with_weapons:
        return NO_OPERATORS.format(len(card.chars), query.summary) + (WEAPONS_FAILED if lacking.unread else "")
    if query == OperatorQuery(unowned=True):
        return ALL_OWNED.format(lacking.usual)
    return NOTHING_MISSING.format(len(card.chars), query.summary)


async def _send_missing(
    box: Box, card: EndfieldCard, query: OperatorQuery, request: CardRequest, own: bool, weapons: ReadWeapons,
) -> None:
    lacking = await _find_missing(card, query, weapons)
    if not lacking.operators and not lacking.weapons:
        await finish(_nothing_missing(card, query, lacking), at_sender=own, reply_to=not own)
    pages = lacking.pages(page.PER_PAGE, page.WEAPONS_PER_PAGE)
    (shown,), number, total = page_of(pages, request.page, 1)
    faces, icons = await missing.pictures(*shown)
    logger.info(f"Endfield roster: {len(lacking.operators)} operators and {len(lacking.weapons)} weapons missing")
    await _send(partial(page.missing_html, card, query, lacking, faces, icons, number=number, total=total), own)
    await _with_filters(box).offer(request, number, total, own)


def _with_filters(box: Box) -> Box:
    """资料库还没有的时候列不出未拥有的。"""
    return replace(box, filters=(*filter_words(), *([UNOWNED] if missing.ready() else []), TRAINING))


async def _send(draw: Callable[[], str], own: bool) -> None:
    try:
        image = await ef_theme.render_page(draw(), page.WIDTH, height=1, quality=page.QUALITY)
        # 标明是谁的卡：查自己的就 @ 本人；查别人的就引用指令，能看出是谁查了谁。
        await answer(image, at_sender=own, reply_to=not own)
    except Exception as e:
        if isinstance(e, NotSent) and not e.picture:  # 话没送到不算没画成：再说一句也送不到
            raise
        logger.warning(f"Endfield roster: page failed ({type(e).__name__})")
        await finish(CARD_FAILED)


async def _send_page(
    box: Box, card: EndfieldCard, request: CardRequest, own: bool, weapons: ReadWeapons, read_bag: ReadBag,
    held: money.Held | None,
) -> None:
    try:
        query = read_query(request.filters, card.chars)
    except ValueError as e:
        await finish(str(e), at_sender=True)
    if query.unowned and not missing.ready():
        await finish(ZMD_NOT_READY, at_sender=True)
    if query.unowned:  # 没有的干员没有养成统计，只列出来
        await _send_missing(box, card, query, replace(request, words=request.filters), own, weapons)
        return
    found = list_operators(card.chars, query)
    if not found and request.words:
        message = NO_OPERATORS.format(len(card.chars), query.summary).rstrip(" ·")  # 只写了养成统计时没有筛选词
        await finish(message, at_sender=own, reply_to=not own)
    shown, number, total = (found, 1, 1) if request.training else page_of(found, request.page, page.PER_PAGE)
    levels = [level for char in card.chars for _, level in skill_levels(char)]
    logger.info(f"Endfield roster: {len(card.chars)} operators, "
                f"skill levels matched {sum(level is not None for level in levels)}/{len(levels)}")

    unowned = len(await _missing_operators(card, query)) if request.training else 0
    trained, bag = rank(found) if request.training else [], None
    if request.training and own:
        costs = (endfield_wiki._index() or {}).get("training_costs") or {}
        if costs.get("materials"):
            bag = await read_bag()

    def draw() -> str:
        if request.training:
            return training_page.training_html(card, trained, unowned, query.summary, bag)
        if request.home:
            return page.home_html(card, shown, total, held)
        count = COUNT.format(len(found))
        return page.list_html(card, query.summary, page.wall(shown), count=count, number=number, total=total)

    await _send(draw, own)
    if found:
        near = [one for one in trained if not one.full or query.summary and one.apart]  # 刚开始练的图上不列，按钮照放
        names = ([one.char.charData.name for one in some] for some in (near, trained))
        await _with_filters(box).offer(request, number, total, own, *names)


@command(
    "zmd开盒", "ef开盒", "终末地开盒", "zmd卡片", "ef卡片", "终末地卡片", "zmd查询", "ef查询", "终末地查询",
    rule=glues("-r", "--role", mention=True),
)
async def show_card(asked: Asked, owner: MemberId, session: AsyncSession) -> None:
    request = BOX.request(asked)
    if request is None:
        await finish(CODE_EXPIRED, at_sender=True)
    if request.person is None and typed_mention(asked):
        await finish(MENTION_NOT_SEEN)
    box, own = BOX, False
    if uid := _uid_asked(asked, request):
        user, character = await _role_with_uid(session, uid)
        # 翻页的按钮也要带着这个 UID
        box, request = replace(BOX, command=f"{BOX.command} {uid}"), replace(request, words=request.words[1:])
    else:
        target = await member_id(request.person) if request.person else owner
        own = target == owner
        # 群友的默认角色，或按 /skl角色 里的序号指定自己的另一个角色
        selected = await check_user_character(target, owner, session, app_code="endfield", role_index=request.role)
        if selected is None:  # 未绑定或没有默认角色：原因已经发出
            return
        user, character = selected
    request = replace(request, words=tuple(word for word in request.words if word.casefold() not in EVERYONE))
    role = character.role_id, character.channel_master_id
    card, held = await load_card(
        session, user, character, own, TrainingCard if request.training else EndfieldCard, with_money=own and request.home)
    fetch = partial(SklandAPI.endfield_bag, role_id=role[0], server_id=role[1])
    await _send_page(
        box, card, request, own, partial(_owned_weapons, session, user, *role),
        partial(read_bag, session, user, "Endfield", fetch), held,
    )
