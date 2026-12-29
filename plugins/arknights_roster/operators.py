"""/mrfz开盒 的干员列表：画一页练度；读指令、翻页和按钮用 plugins/open_box.py。"""

from __future__ import annotations

import time
from dataclasses import replace
from html import escape

from plugins import ark_theme
from plugins.ark_tables import PROFESSION_NAMES, OperatorCatalog
from plugins.open_box import COUNT, PAGE, TRAINING, UNOWNED, Box

from .roster import OperatorCard, module_types
from .tiles import PAGE_CSS, TILE_CSS, _avatar, _img, foot, module_label, portrait, skills

OPERATORS_PER_PAGE = 48  # 一行四位，正好排满
SCALE = 1.25
QUALITY = 55
BOX = Box(
    code="arknights_operators", command="/mrfz开盒", log_name="Arknights operator",
    filters=(*PROFESSION_NAMES.values(), "6星", UNOWNED, TRAINING),  # 图鉴读进来以后用 box 的
    hint="想看某个分支，把它写在指令后面，比如 /mrfz开盒 陷阱师",
)
OPERATORS_FAILED = "干员列表生成失败，请稍后再试"
KICKER = "Rhodes Island · Operator Records"
MODULES = "模组 {} 是普通的；{} 是特限的，只在集成战略、生息演算里生效"

HEADER_CSS = """
.ak-head { padding-right: 210px; }
.ak-head p { font-size: 18px; overflow-wrap: anywhere; }
.ak-head .code { top: 25px; font-size: 18px; color: var(--ak-blue); }
.ak-head .code b { font: 700 23px/1.8 var(--ak-cjk); }
"""
GRID_CSS = TILE_CSS + """
.wall { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin-top: 12px; }
.op { display: grid; grid-template-columns: 92px minmax(0, 1fr); background: var(--ak-panel); }
.op .pic { background: #121214; }
.op .pic > .el { filter: drop-shadow(0 1px 2px #000); }
.op .pic > .ph { background: var(--ak-line); }
.info { display: flex; flex-direction: column; justify-content: center; gap: 3px; padding: 2px 6px; }
.op .ln { display: flex; align-items: center; gap: 3px; flex-wrap: wrap; }
.op .m, .md { min-width: 29px; padding: 0 2px; border: 1px solid var(--ak-line-2); color: var(--ak-faint);
  font: 700 17px/20px var(--ak-num); text-align: center; }
.op .m.on { border-color: var(--ak-blue); color: #fff; background: var(--ak-blue-2); }
.op .sl { font-family: var(--ak-num); font-size: 17px; color: var(--ak-sub); }
.md { background: var(--ak-panel-2); color: var(--ak-sub); }
.md.selected { color: #111; background: var(--ak-yellow); border-color: var(--ak-yellow); }
.note { margin-top: 12px; font-size: 18px; line-height: 26px; color: var(--ak-sub); }
.ak-sec .note { margin: 10px 14px; }
.missing .pic { filter: grayscale(1); opacity: .55; }
.missing .ak-tag { align-self: flex-start; font-size: 17px; line-height: 24px; }
"""
CSS = PAGE_CSS + HEADER_CSS + GRID_CSS


def box(catalog: OperatorCatalog) -> Box:
    """职业按钮沿用游戏里的顺序，遇到新职业排在后面。"""
    jobs = {entry.profession_id: entry.profession for entry in catalog.entries if entry.profession_id}
    if not jobs:
        return BOX
    names = dict.fromkeys(jobs[key] for key in PROFESSION_NAMES | jobs if key in jobs)
    return replace(BOX, filters=(*names, f"{catalog.top_stars}星", *BOX.filters[len(PROFESSION_NAMES) + 1:]))


def operator_tile(card: OperatorCard) -> str:
    name = f'<div class="nm">{escape(card.entry.name)}</div>'
    if card.character is None:
        return (
            f'<div class="op missing"><div class="pic">{_img(_avatar(card.entry.char_id), "av")}</div>'
            f'<div class="info">{name}<span class="ak-tag">{UNOWNED}</span></div></div>'
        )
    mastery = skills(card.masteries, card.character.mainSkillLvl) if card.masteries else ""
    modules = "".join(
        f'<span class="md{" selected" if m.selected else ""}">{escape(module_label(m.type_icon, m.level))}</span>'
        for m in card.modules
    )
    module_row = f'<div class="ln">{modules}</div>' if modules else ""
    return (
        f'<div class="op"><div>{portrait(card.character, card.entry, compact=False)}</div>'
        f'<div class="info">{name}<div class="ln">{mastery}</div>{module_row}</div></div>'
    )


def operator_grid(cards: list[OperatorCard]) -> str:
    """一页的格子；这一页有特限模组的，下面说一句几个字母是什么。"""
    note = ""
    if any(m.special for card in cards for m in card.modules):
        types = module_types()
        ordinary = "、".join(name for name, special in types if not special)
        limited = "、".join(name for name, special in types if special)
        if ordinary and limited:
            note = f'<p class="note">{escape(MODULES.format(ordinary, limited))}</p>'
    return f'<div class="wall">{"".join(operator_tile(card) for card in cards)}</div>{note}'


def page_html(doctor: str, summary: str, cards: list[OperatorCard], *, count: int, number: int, total: int) -> str:
    """一页列表：count 是一共几位干员，这是 total 页里的第 number 页。"""
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{CSS}</style></head>'
        '<body class="ak"><div class="ak-head"><span class="ak-corner tl"></span><span class="ak-corner br"></span>'
        f'<div class="code">{PAGE.format(number, total)}<b>{COUNT.format(count)}</b></div>'
        f'<div class="k">{KICKER}</div><h1>{escape(doctor)}</h1>'
        f'<p>{escape(summary)}</p></div>'
        f'{operator_grid(cards)}'
        f'{foot(time.time())}</body></html>'
    )
