"""/mrfz开盒 的干员列表：画一页练度；读指令、翻页和按钮用 plugins/open_box.py。"""

from __future__ import annotations

import time
from html import escape

from plugins import ark_theme
from plugins.open_box import COUNT, PAGE, TRAINING, UNOWNED, Box

from .roster import OperatorCard
from .tiles import PAGE_CSS, TILE_CSS, _avatar, _img, foot, module_label, portrait, skills

OPERATORS_PER_PAGE = 50
SCALE = 1.25
QUALITY = 55
BOX = Box(
    code="arknights_operators", command="/mrfz开盒", log_name="Arknights operator",
    filters=("先锋", "近卫", "重装", "狙击", "术师", "医疗", "辅助", "特种", "6星", UNOWNED, TRAINING),
)
OPERATORS_FAILED = "干员列表生成失败，请稍后再试"
KICKER = "Rhodes Island · Operator Records"
MODULES = "模组 X、Y、Δ 是普通的；α、β 是特限的，只在集成战略、生息演算里生效"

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
.note { margin-top: 12px; font-size: 18px; line-height: 26px; color: var(--ak-sub); }
.ak-sec .note { margin: 10px 14px; }
.missing .pic, .missing .pic > img.av, .missing .pic > .av.ph { height: 126px; }
.missing .pic { filter: grayscale(1); opacity: .55; }
.missing .ak-tag { align-self: flex-start; font-size: 16px; line-height: 24px; }
"""
CSS = PAGE_CSS + HEADER_CSS + GRID_CSS


def operator_tile(card: OperatorCard) -> str:
    name = f'<div class="nm">{escape(card.entry.name)}</div>'
    if card.character is None:
        return (
            f'<div class="op missing"><div class="pic">{_img(_avatar(card.entry.char_id), "av")}</div>'
            f'<div class="info">{name}<span class="ak-tag">{UNOWNED}</span></div></div>'
        )
    mastery = skills(card.masteries[:3], card.character.mainSkillLvl) if card.masteries else ""  # 一行放得下三个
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
    special = any(m.type_icon.casefold().endswith(("-a", "-b")) for card in cards for m in card.modules)
    note = f'<p class="note">{MODULES}</p>' if special else ""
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
