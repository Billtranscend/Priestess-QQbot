"""终末地账号卡和干员练度（/zmd开盒 [@用户] [筛选词…] [第N页] [角色序号]）。

首页显示账号概况、据点和练度最高的一页干员。指定筛选词或页码时只显示干员。

    page.py     画图
    query.py    筛选词和先后
    missing.py  未拥有的干员
指令后面写了什么、翻页和按钮用 plugins/open_box.py，和 /mrfz开盒 相同。
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace

from nonebot import get_driver, logger, on_command, require
from nonebot.adapters import Message
from nonebot.adapters.onebot.v11 import MessageEvent
from nonebot.exception import MatcherException
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata
from nonebot.rule import Rule
from nonebot.typing import T_State
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

require("plugins.skland")
require("plugins.endfield_wiki")
require("nonebot_plugin_htmlrender")
require("nonebot_plugin_user")
require("nonebot_plugin_orm")

from nonebot_plugin_alconna import UniMessage
from nonebot_plugin_orm import async_scoped_session
from nonebot_plugin_user import UserSession, get_user

from plugins import ef_theme
from plugins.endfield_wiki import ZMD_NOT_READY
from plugins.open_box import NO_OPERATORS, SEPARATORS, UNOWNED, Box, CardRequest, page_of
from plugins.skland.api import SklandAPI
from plugins.skland.db_handler import keep_tokens
from plugins.skland.model import Character, SkUser
from plugins.skland.replies import check_user_character, rescan_text
from plugins.skland.schemas.account import CRED
from plugins.skland.schemas.ef_card import EndfieldCard, Operator
from plugins.skland.services.auth import refresh_credentials
from plugins.strict_command import CODE_EXPIRED, MENTION_NOT_SEEN, command_with_mention, typed_mention

from . import missing, page
from .query import PROFESSIONS, OperatorQuery, list_operators, read_query, skill_levels

__plugin_meta__ = PluginMetadata(
    name="Endfield roster",
    description="终末地角色卡：账号概况、据点和干员练度",
    usage="/zmd开盒 [@用户] [筛选词…] [第N页] [角色序号]",
    type="application",
)

BOX = Box(
    code="endfield_operators", command="/zmd开盒", filters=(*PROFESSIONS, "6星", UNOWNED), log_name="Endfield operator",
    per_row=4,  # 连翻页的一行一共三排，一条消息放得下
    pages_in_words=True,
)
EVERYONE = {"all", "全部"}  # 不筛选，和没写一样
GAME_UID = re.compile(r"\d{6,12}")
UID_NOT_FOUND = "没找到这个游戏 UID：只能查绑定了我的终末地角色"
CARD_FAILED = "角色卡生成失败，请稍后再试"


async def _card_arguments(event: MessageEvent, state: T_State) -> bool:
    """与 strict_command 相同，但不带空格的 "/zmd开盒-r 2" 也算。（"/zmd开盒all" 不算。）"""
    return command_with_mention(event, state, ("-r", "--role"))


roster = on_command(
    "zmd开盒",
    aliases={"ef开盒", "终末地开盒", "zmd卡片", "ef卡片", "终末地卡片", "zmd查询", "ef查询", "终末地查询"},
    rule=Rule(_card_arguments),
    priority=5,
    block=True,
)


@refresh_credentials
async def _fetch_card(user: SkUser, char: Character) -> EndfieldCard:
    return await SklandAPI.endfield_card(
        CRED(cred=user.cred, token=user.cred_token),
        user_id=user.skland_user_id, role_id=char.role_id, server_id=char.channel_master_id,
    )


async def _by_game_uid(session: async_scoped_session, uid: str) -> tuple[SkUser, Character] | None:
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


def _uid_asked(event: MessageEvent, request: CardRequest) -> str:
    """超级用户私聊时，指令后面第一个词可以是要查的游戏 UID。"""
    first = request.words[0] if request.words and request.platform_id is None else ""
    allowed = event.message_type == "private" and event.get_user_id() in get_driver().config.superusers
    return first if allowed and GAME_UID.fullmatch(first) else ""


async def _role_with_uid(session: async_scoped_session, uid: str) -> tuple[SkUser, Character]:
    logger.info("Endfield roster: lookup by game UID")
    try:
        selected = await _by_game_uid(session, uid)
    except SQLAlchemyError as e:
        logger.warning(f"Endfield roster: game UID lookup failed ({type(e).__name__})")
        await roster.finish(CARD_FAILED)
    if selected is None:
        await roster.finish(UID_NOT_FOUND)
    return selected


async def _load_card(session: async_scoped_session, user: SkUser, character: Character, own: bool) -> EndfieldCard:
    try:
        return await _fetch_card(user, character)
    except MatcherException:
        raise
    except Exception as e:
        # 查别人的卡时过期的是对方的登录：叫发指令的人去扫码没有用，说要对方扫
        if rescan := rescan_text(e, own=own):
            logger.info(f"Endfield roster: login expired ({type(e).__name__})")
            await roster.finish(rescan)
        logger.warning(f"Endfield roster: card failed ({type(e).__name__})")  # 异常详情里可能有游戏 UID
        await roster.finish(CARD_FAILED)
    finally:
        await keep_tokens(session, "Endfield roster")


async def _find(card: EndfieldCard, query: OperatorQuery) -> list[Operator] | list[missing.MissingOperator]:
    if not query.unowned:
        return list_operators(card.chars, query)
    if not card.chars:  # 隐藏了名片的人一位都读不到，不能说成全都没有
        return []
    # 群友持有的名单要读一个大文件，不占着事件循环
    return await asyncio.to_thread(missing.list_missing, {char.charData.name for char in card.chars}, query)


async def _list_html(
    card: EndfieldCard, query: OperatorQuery, shown: list, *, count: int, number: int, total: int,
) -> str:
    tiles = page.missing_wall(shown, await missing.pictures(shown)) if query.unowned else page.wall(shown)
    return page.list_html(card, query.summary, tiles, count=count, number=number, total=total)


async def _send_page(box: Box, card: EndfieldCard, request: CardRequest, own: bool) -> None:
    try:
        query = read_query(request.words, card.chars)
    except ValueError as e:
        await UniMessage.text(str(e)).finish(at_sender=True)
    if not missing.ready():
        if query.unowned:
            await UniMessage.text(ZMD_NOT_READY).finish(at_sender=True)
        box = replace(box, filters=tuple(word for word in box.filters if word != UNOWNED))
    found = await _find(card, query)
    if not found and request.words:
        message = NO_OPERATORS.format(len(card.chars), query.summary)
        await UniMessage.text(message).finish(at_sender=own, reply_to=not own)
    shown, number, total = page_of(found, request.page, page.PER_PAGE)
    levels = [level for char in card.chars for _, level in skill_levels(char)]
    logger.info(f"Endfield roster: {len(card.chars)} operators, "
                f"skill levels matched {sum(level is not None for level in levels)}/{len(levels)}")
    try:
        if request.home:
            html = page.home_html(card, shown, total)
        else:
            html = await _list_html(card, query, shown, count=len(found), number=number, total=total)
        image = await ef_theme.render_page(html, page.WIDTH, height=1, quality=page.QUALITY)
        # 标明是谁的卡：查自己的就 @ 本人；查别人的就引用指令，能看出是谁查了谁。
        await UniMessage.image(raw=image).send(at_sender=own, reply_to=not own)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Endfield roster: page failed ({type(e).__name__})")
        await roster.finish(CARD_FAILED)
    if found:
        await box.offer(request, number, total, own)


@roster.handle()
async def _(
    event: MessageEvent, user_session: UserSession, session: async_scoped_session, arg: Message = CommandArg()
) -> None:
    request = BOX.request(event.message, arg)
    if request is None:
        await UniMessage.text(CODE_EXPIRED).finish(at_sender=True)
    if request.platform_id is None and typed_mention(arg):
        await roster.finish(MENTION_NOT_SEEN)
    box, own = BOX, False
    if uid := _uid_asked(event, request):
        user, character = await _role_with_uid(session, uid)
        # 翻页的按钮也要带着这个 UID
        box, request = replace(BOX, command=f"{BOX.command} {uid}"), replace(request, words=request.words[1:])
    else:
        owner = user_session.user_id
        target = (await get_user(user_session.platform, request.platform_id)).id if request.platform_id else owner
        own = target == owner
        # 群友的默认角色，或按 /skl角色 里的序号指定自己的另一个角色
        selected = await check_user_character(
            target, user_session, session, app_code="endfield", role_index=request.role)
        if selected is None:  # 未绑定或没有默认角色：原因已经发出
            return
        user, character = selected
    words = SEPARATORS.split(" ".join(request.words))
    request = replace(request, words=tuple(word for word in words if word and word.casefold() not in EVERYONE))
    await _send_page(box, await _load_card(session, user, character, own), request, own)
