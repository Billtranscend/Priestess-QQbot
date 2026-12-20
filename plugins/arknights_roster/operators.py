"""用森空岛的干员查询结果画一页练度列表。"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from html import escape

from nonebot.adapters import Message
from nonebot_plugin_skland.schemas import (
    OperatorCard, OperatorCatalog, OperatorOwnership, OperatorRoster, OperatorRosterQuery, OperatorSort,
)
from nonebot_plugin_skland.schemas.arknights import operator_query

from plugins import ark_theme, quick_buttons
from plugins.strict_command import code_for, member_of

from .tiles import PAGE_CSS, TILE_CSS, _avatar, _img, foot, module_label, portrait, skills

OPERATORS_PER_PAGE = 50
SCALE = 1.25
QUALITY = 55
UNOWNED = "未拥有"
BOX_FILTERS = ("先锋", "近卫", "重装", "狙击", "术师", "医疗", "辅助", "特种", "6星", UNOWNED)
BOX_TITLE = "**干员** 筛选"
BOX_COMMAND = "/mrfz开盒"
ROLE_SUFFIX = " 角色{}"
ROLE = re.compile(r"(?<!\S)(?:-r|--role)\s*(\d+)(?!\S)", re.I)
BOX_CODE = "arknights_operators"
PAGE_WORD = re.compile(r"第\s*(\d+)\s*页")
OPERATORS_FAILED = "干员列表生成失败，请稍后再试"
NO_OPERATORS = "没有匹配的干员（持有 {}） · {}"
KICKER = "Rhodes Island · Operator Records"
PAGE = "PAGE {}/{}"
COUNT = "共 {} 位干员"

HEADER_CSS = """
.ak-head { padding-right: 250px; }
.ak-head p { font-size: 18px; overflow-wrap: anywhere; }
.ak-head .code { top: 25px; font-size: 18px; color: var(--ak-blue); }
.ak-head .code b { font: 700 23px/1.8 var(--ak-cjk); }
"""
GRID_CSS = TILE_CSS + """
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
CSS = PAGE_CSS + HEADER_CSS + GRID_CSS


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


@dataclass(frozen=True)
class CardRequest:
    platform_id: str | None
    role: int | None
    words: tuple[str, ...]
    page: int | None

    @property
    def home(self) -> bool:
        return not self.words and self.page is None


def parse_request(message: Message, arg: Message) -> CardRequest | None:
    """按原消息取第一个成员，只有没有 @ 时才解析按钮编号；编号无效返回 None。"""
    at = next(
        (str(seg.data["qq"]) for seg in message if seg.type == "at" and seg.data.get("qq") not in (None, "all")),
        None,
    )
    text = " ".join(seg.data["text"] for seg in arg if seg.type == "text")
    role = int(match[1].lstrip("0")[:20] or "0") if (match := ROLE.search(text)) else None
    words, page = split_page(tuple(ROLE.sub(" ", text).split()))
    if at is None:
        words, code = _split_code(words)
        if code is not None:
            member = member_of(BOX_CODE, code)
            if member is None:
                return None
            at, saved_role = member
            if role is None:
                role = saved_role
    return CardRequest(at, role, words, page)


def resolve_query(catalog: OperatorCatalog, filters: tuple[str, ...]) -> OperatorRosterQuery:
    query = OperatorRosterQuery.from_input(catalog, filters=filters)
    # 上游会把省略排序和显式实装顺序都解析成 RELEASE，需用同一套分词规则区分。
    if query.ownership is not OperatorOwnership.UNOWNED:
        if operator_query._parse_query_tokens(catalog, filters).sort is None:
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


def operator_grid(cards: list[OperatorCard]) -> str:
    return f'<div class="wall">{"".join(operator_tile(card) for card in cards)}</div>'


def page_html(roster: OperatorRoster, cards: list[OperatorCard], number: int, total: int) -> str:
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{CSS}</style></head>'
        '<body class="ak"><div class="ak-head"><span class="ak-corner tl"></span><span class="ak-corner br"></span>'
        f'<div class="code">{PAGE.format(number, total)}<b>{COUNT.format(len(roster.cards))}</b></div>'
        f'<div class="k">{KICKER}</div><h1>{escape(roster.status.name)}</h1>'
        f'<p>{escape(roster.summary)}</p></div>'
        f'{operator_grid(cards)}'
        f'{foot(time.time())}</body></html>'
    )


def box_buttons(request: CardRequest, number: int, total: int, own: bool) -> tuple[str, quick_buttons.Rows]:
    if own or request.platform_id is None:
        suffix = ROLE_SUFFIX.format(request.role) if request.role is not None else ""
    else:
        # 按钮只能发送纯文字，编号代替 @ 并保留被查人的角色序号。
        suffix = f" #{code_for(BOX_CODE, request.platform_id, request.role)}"
    title = BOX_TITLE
    rows: quick_buttons.Rows = []
    if total > 1:
        command = " ".join((BOX_COMMAND, *request.words))
        rows = quick_buttons.page_row(
            number, total, lambda i: f"{command} {quick_buttons.PAGE_LABEL.format(i)}{suffix}"
        )
        title += quick_buttons.PAGE_POSITION.format(number, total)
    rows += quick_buttons.rows_of([
        (word, f"{BOX_COMMAND} {word}{suffix}") for word in BOX_FILTERS if word not in request.words
    ])
    return title, rows
