"""用森空岛的干员查询结果画一页练度列表。"""

from __future__ import annotations

import re
import time
from html import escape

from nonebot import logger
from nonebot.adapters import Bot
from nonebot.exception import MatcherException
from nonebot.matcher import current_matcher
from nonebot_plugin_alconna import At, Match, UniMessage
from nonebot_plugin_orm import async_scoped_session
from nonebot_plugin_skland.commands import box
from nonebot_plugin_skland.commands.selection import check_user_character
from nonebot_plugin_skland.data_source import gacha_table_data
from nonebot_plugin_skland.exception import RequestException, SklandException
from nonebot_plugin_skland.player_data import get_ark_card
from nonebot_plugin_skland.schemas import (
    OperatorCard, OperatorOwnership, OperatorRoster, OperatorRosterQuery, OperatorSort,
)
from nonebot_plugin_skland.schemas.arknights import operator_query
from nonebot_plugin_skland.utils.message import send_request_error
from nonebot_plugin_user import UserSession, get_user

from plugins import ark_theme, ef_theme
from plugins.strict_command import CODE_EXPIRED, member_of

from .tiles import PAGE_CSS, TILE_CSS, WIDTH, _avatar, _img, fill_avatars, foot, module_label, portrait, skills

OPERATORS_PER_PAGE = 50
SCALE = 1.25
QUALITY = 55
BOX_PAGE = "ark_operator_page"
BOX_CODE = "arknights_operators"
PAGE_WORD = re.compile(r"第\s*(\d+)\s*页")
OPERATORS_FAILED = "干员列表生成失败，请稍后再试"
NO_OPERATORS = "没有匹配的干员（持有 {}） · {}"
KICKER = "Rhodes Island · Operator Records"
PAGE = "PAGE {}/{}"
COUNT = "共 {} 位干员"
UNOWNED = "未拥有"

CSS = PAGE_CSS + TILE_CSS + """
.ak-head { padding-right: 250px; }
.ak-head p { font-size: 18px; overflow-wrap: anywhere; }
.ak-head .code { top: 25px; font-size: 18px; color: var(--ak-blue); }
.ak-head .code b { font: 700 23px/1.8 var(--ak-cjk); }
.wall { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin-top: 16px; }
.op { display: grid; grid-template-columns: 122px 1fr; background: var(--ak-panel); }
.op .pic, .op .pic > img.av, .op .pic > .av.ph { height: 122px; }
.op .pic { background: #121214; }
.op .pic > .pf, .op .pic > .pt { width: 27px; height: 27px; }
.op .pic > .el { width: 31px; height: 31px; filter: drop-shadow(0 1px 2px #000); }
.op .pic > .ph { background: var(--ak-line); }
.op .lv { font-size: 30px; }
.op .lv small { font-size: 13px; }
.info { display: flex; flex-direction: column; justify-content: center; gap: 6px; padding: 6px 8px; min-width: 0; }
.op .nm { padding: 0; font-size: 19px; line-height: 23px; white-space: normal; overflow-wrap: anywhere; }
.op .ln { padding: 0; gap: 4px; flex-wrap: wrap; }
.op .m, .md { min-width: 31px; padding: 0 3px; font: 700 18px/23px var(--ak-num); text-align: center; }
.op .sl { font-size: 17px; }
.md { border: 1px solid var(--ak-line-2); background: var(--ak-panel-2); color: var(--ak-sub); }
.md.selected { color: #111; background: var(--ak-yellow); border-color: var(--ak-yellow); }
.missing .pic, .missing .pic > img.av, .missing .pic > .av.ph { height: 126px; }
.missing .pic { filter: grayscale(1); opacity: .55; }
.missing .ak-tag { align-self: flex-start; font-size: 16px; line-height: 24px; }
"""


def split_page(filters: tuple[str, ...]) -> tuple[tuple[str, ...], int | None]:
    """取最后一个页码，保留其余筛选词的原始分词和顺序。"""
    words = []
    page = None
    i = 0
    while i < len(filters):
        for size in (1, 2, 3):
            if match := PAGE_WORD.fullmatch(" ".join(filters[i : i + size])):
                # 超长页码也要夹到末页，避免超过 Python 的整数转换位数限制。
                page = int(match[1].lstrip("0")[:20] or "0")
                i += size
                break
        else:
            words.append(filters[i])
            i += 1
    return tuple(words), page


def _split_code(filters: tuple[str, ...]) -> tuple[tuple[str, ...], str | None]:
    """只取整词编号，多个编号以最后一个为准。"""
    words = []
    code = None
    for word in filters:
        if match := re.fullmatch(r"#(\d+)", word):
            code = match[1]
        else:
            words.append(word)
    return tuple(words), code


async def _resolve_query(
    filters: tuple[str, ...],
    *options: Match[str],
    sort: Match[str],
) -> OperatorRosterQuery | None:
    """沿用上游的筛选冲突提示。"""
    try:
        query = box._build_query(Match(filters, bool(filters)), *options, sort)
    except ValueError as e:
        await UniMessage.text(str(e)).finish(at_sender=True)
        return None
    # 上游会把省略排序和显式实装顺序都解析成 RELEASE，需用同一套分词规则区分。
    if not sort.available and query.ownership is not OperatorOwnership.UNOWNED:
        if operator_query._parse_query_tokens(gacha_table_data.operator_catalog, filters).sort is None:
            query.sort = OperatorSort.TRAINING
    return query


def page_cards(roster: OperatorRoster, requested: int | None) -> tuple[list[OperatorCard], int, int]:
    total = (len(roster.cards) + OPERATORS_PER_PAGE - 1) // OPERATORS_PER_PAGE
    number = min(requested or 1, total)
    start = (number - 1) * OPERATORS_PER_PAGE
    return roster.cards[start : start + OPERATORS_PER_PAGE], number, total


def operator_tile(card: OperatorCard) -> str:
    name = f'<div class="nm">{escape(card.name)}</div>'
    if card.character is None:
        return (
            f'<div class="op missing"><div class="pic">{_img(_avatar(card.char_id), "av")}</div>'
            f'<div class="info">{name}<span class="ak-tag">{UNOWNED}</span></div></div>'
        )
    levels = [skill.specializeLevel for skill in card.skills[:3]]
    mastery = skills(levels, card.main_skill_level) if levels else ""
    modules = "".join(
        f'<span class="md{" selected" if m.selected else ""}">{escape(module_label(m.type_icon, m.level))}</span>'
        for m in card.modules if not m.locked and m.type_icon.casefold() != "original"
    )
    module_row = f'<div class="ln">{modules}</div>' if modules else ""
    return (
        f'<div class="op"><div>{portrait(card.character, card.entry, compact=False)}</div>'
        f'<div class="info">{name}<div class="ln">{mastery}</div>{module_row}</div></div>'
    )


def page_html(roster: OperatorRoster, cards: list[OperatorCard], number: int, total: int) -> str:
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{CSS}</style></head>'
        '<body class="ak"><div class="ak-head"><span class="ak-corner tl"></span><span class="ak-corner br"></span>'
        f'<div class="code">{PAGE.format(number, total)}<b>{COUNT.format(len(roster.cards))}</b></div>'
        f'<div class="k">{KICKER}</div><h1>{escape(roster.status.name)}</h1>'
        f'<p>{escape(roster.summary)}</p></div>'
        f'<div class="wall">{"".join(operator_tile(card) for card in cards)}</div>'
        f'{foot(time.time())}</body></html>'
    )


async def _send_page(
    roster: OperatorRoster,
    requested: int | None,
    words: tuple[str, ...],
    platform_id: str | None,
    role_index: int | None,
) -> None:
    own = platform_id is None
    cards, number, total = page_cards(roster, requested)
    try:
        await fill_avatars({card.char_id for card in cards})
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Arknights operator avatars unavailable: {type(e).__name__}")

    try:
        html = page_html(roster, cards, number, total)
        image = await ef_theme.render_page(html, WIDTH, height=1, scale=SCALE, quality=QUALITY)
        await UniMessage.image(raw=image).send(at_sender=own, reply_to=not own)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Arknights operator page failed: {type(e).__name__}")
        await UniMessage.text(OPERATORS_FAILED).send(at_sender=own, reply_to=not own)
        return

    if (matcher := current_matcher.get(None)) is not None:
        matcher.state[BOX_PAGE] = (number, total, words, platform_id, role_index)


async def box_handler(
    session: async_scoped_session,
    user_session: UserSession,
    target: Match[At | int],
    filters: Match[tuple[str, ...]],
    ownership: Match[str],
    rarities: Match[str],
    professions: Match[str],
    branches: Match[str],
    positions: Match[str],
    genders: Match[str],
    factions: Match[str],
    races: Match[str],
    potentials: Match[str],
    name: Match[str],
    sort: Match[str],
    bot: Bot,
    *,
    role_index: int | None = None,
) -> None:
    words, requested = split_page(filters.result if filters.available else ())
    words, code = (words, None) if target.available else _split_code(words)
    platform_id = None
    if code is not None:
        member = member_of(BOX_CODE, code)
        if member is None:
            await UniMessage.text(CODE_EXPIRED).finish(at_sender=True)
            return
        platform_id, saved_role = member
        if role_index is None:
            role_index = saved_role

    if not gacha_table_data.operator_catalog.entries:
        try:
            gacha_table_data.load_operator_catalog()
        except RequestException as e:
            await UniMessage.text(str(e)).finish(at_sender=True)
            return

    query = await _resolve_query(
        words, ownership, rarities, professions, branches, positions, genders, factions, races,
        potentials, name, sort=sort,
    )
    if query is None:
        return
    if platform_id is not None:
        target_id = (await get_user(user_session.platform, platform_id)).id
    else:
        target_id = await box._resolve_target_id(user_session, target)
        if target.available:
            platform_id = str(target.result.target if isinstance(target.result, At) else target.result)
    own = target_id == user_session.user_id
    selected = await check_user_character(target_id, user_session, session, app_code="arknights", role_index=role_index)
    if selected is None:
        return
    user, ark_character = selected

    try:
        info = await get_ark_card(user, ark_character)
    except SklandException as error:
        await session.commit()
        await send_request_error(error)
        return
    await session.commit()
    if not info:
        return

    roster = OperatorRoster.build(
        status=info.status,
        catalog=gacha_table_data.operator_catalog,
        characters=info.chars,
        query=query,
        equipment_map=info.equipmentInfoMap,
    )
    if not roster.cards:
        message = NO_OPERATORS.format(len(info.chars), roster.summary)
        await UniMessage.text(message).finish(at_sender=own, reply_to=not own)
        return

    await _send_page(roster, requested, words, None if own else platform_id, role_index)


box.box_handler = box_handler  # 上游的 skland box 在运行时才导入处理函数
