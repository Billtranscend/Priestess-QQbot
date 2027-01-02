"""一位干员的养成明细，以及全队统计也要用的材料、背包和装备标签。"""

from __future__ import annotations

import math
from collections import Counter
from html import escape

from plugins.endfield_wiki.data import item_icon_url
from plugins.endfield_wiki.facts import Limits
from plugins.open_box import MORE, TOGETHER, amount, percent, price, quantity

from .page import _img, skill_mark, title
from .sanity import Chest, Material, SkillCost, Supplies, Worth
from .training import ESSENCE, NO_ESSENCE, NUMERALS, Training

BAG_COVER = "背包能抵"
CHEST_COVER = "自选箱能抵"
CHEST_CHOICE = "每箱任选 {} 个"
CHEST_TOTAL = "共<b>{}</b>个"
CHESTS = "自选箱"
NEAR_KINDS = 6  # 整页上每一位最多列几种
TEAM, TEAM_COLUMNS = 12, (6, 5, 4)  # 几位一共还缺的最多列几种；一行几格，最多排两行
SANITY_LEFT = "练满还差<b>{}</b> 理智"
MATERIALS_HEADING = "Materials"
MATERIALS = "所需素材"
MATERIAL_RULE = "黄条是背包里已有的"
CHEST_RULE = "；自选箱没算"
HAVE = "背包有"
SKILLS_HEADING = "Skills"
SKILLS = "技能"
ENOUGH = "黄字的材料背包里够练这一位"
MASTERY = "专{}"
DONE = "已{}"
TOTAL = "共"
OTHERS_HEADING = "Operator & Weapon"
OTHERS = "其他没满的"
ETCHING = "蚀刻看运气，按平均要喂几个算"

SHARED_CSS = """
.bagged { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 1px; background: var(--ef-line);
  border: 1px solid var(--ef-line); border-top: 3px solid var(--ef-chip); }
.bagged > div { display: grid; grid-template-columns: 62px minmax(0, 1fr); column-gap: 10px; align-items: center;
  padding: 9px 12px 10px; background: var(--ef-panel); }
.bagged img { width: 62px; height: 62px; }
.bagged p { font-size: 20px; line-height: 26px; color: #c9c9c2; overflow-wrap: anywhere; }
.bagged b { display: block; font: 700 31px/34px var(--ef-num); color: #f4f4f0; white-space: nowrap; }
.boxes { display: grid; gap: 1px; margin-top: -1px; border: 1px solid var(--ef-line); background: var(--ef-line); }
.boxes > div { display: flex; align-items: center; gap: 12px; padding: 8px 14px; background: var(--ef-panel);
  font-size: 22px; line-height: 30px; color: #c9c9c2; }
.boxes span { min-width: 0; overflow-wrap: anywhere; }
.boxes img { flex: none; width: 54px; height: 54px; }
.boxes b { font: 700 28px/32px var(--ef-num); white-space: nowrap; color: #f4f4f0; }
.boxes em { display: flex; align-items: center; margin-left: auto; white-space: nowrap; }
.boxes em img { width: 42px; height: 42px; margin-left: 6px; }
.boxes em img:last-of-type { margin-right: 14px; }
.boxes em b { color: var(--ef-yellow); margin: 0 4px 0 8px; }
.bagged > div > i { grid-column: 1 / -1; height: 6px; margin-top: 8px;
  background: linear-gradient(90deg, var(--ef-yellow) var(--h), var(--ef-chip) 0); }

.tags { display: flex; flex-wrap: wrap; gap: 6px 8px; margin-top: 8px; }
.tags span { padding: 0 9px; background: #333; font-size: 20px; line-height: 29px;
  color: #c9c9c2; white-space: nowrap; }
.tags b { margin-left: 6px; font: 700 21px/29px var(--ef-num); color: #f4f4f0; }
.mats { display: flex; flex-wrap: wrap; gap: 2px 14px; margin-top: 4px; }
.mats span { display: flex; align-items: center; gap: 4px; font: 700 21px/36px var(--ef-num); color: #f4f4f0; }
.mats img { width: 36px; height: 36px; }
.mats .ok { color: var(--ef-yellow); }
.mats small { font-size: 20px; line-height: 36px; color: var(--ef-sub); }

.team { margin-bottom: 9px; padding: 9px 0 6px; background: var(--ef-panel); border-top: 3px solid var(--ef-yellow); }
.team header { display: flex; align-items: center; gap: 10px; padding: 0 16px; font-size: 22px; line-height: 40px; color: #c9c9c2; }
.team header span { margin-right: auto; color: #f4f4f0; }
.team header small { margin-left: 14px; font-size: 20px; color: var(--ef-sub); }
.team header b { font: 700 26px/40px var(--ef-num); color: #f4f4f0; }
.team header img { width: 40px; height: 40px; margin-left: 8px; }
.team header em { margin-left: 8px; }
.team header em b { margin: 0 4px; color: var(--ef-yellow); }
.team > div { display: grid; grid-template-columns: repeat(var(--n), minmax(0, 1fr)); row-gap: 4px; padding: 2px 6px 0; }
.team section { display: grid; grid-template-columns: 37px minmax(0, 1fr); align-items: center; column-gap: 5px; padding: 3px 0 5px 10px; }
.team p { grid-column: 1 / -1; font-size: 20px; line-height: 26px; color: #c9c9c2; overflow-wrap: anywhere; }
.team section img { width: 37px; height: 37px; }
.team section b { font: 700 25px/40px var(--ef-num); color: #f4f4f0; white-space: nowrap; }
"""


CSS = """
.hero .ef-tag { overflow-wrap: anywhere; }
.mine { display: flex; align-items: center; gap: 24px; margin-top: 10px; padding: 16px 22px;
  background: var(--ef-panel); }
.mine > svg { position: absolute; }
.mine .hx { position: relative; flex: none; width: 132px; height: 152px; }
.mine section { flex: 1; min-width: 0; }
.mine h2 { font-size: 46px; font-weight: 900; line-height: 52px; overflow-wrap: anywhere; }
.mine h2 b { margin-left: 16px; font: 700 44px/52px var(--ef-num); color: var(--ef-sub); white-space: nowrap; }
.mine .nums { display: flex; flex-wrap: wrap; gap: 4px 34px; margin-top: 14px;
  font-size: 23px; line-height: 36px; color: #c9c9c2; }
.mine .nums span { white-space: nowrap; }
.mine .nums b { margin-left: 9px; font: 700 34px/36px var(--ef-num); color: #f4f4f0; }
.mine .nums span:first-child b { color: var(--ef-yellow); }

.bagged small { display: block; font-size: 18px; line-height: 22px; color: var(--ef-sub); }
.bagged small i { margin-left: 4px; font: 700 19px/22px var(--ef-num); white-space: nowrap; }

.steps { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1px; background: var(--ef-line);
  border: 1px solid var(--ef-line); border-top: 3px solid var(--ef-chip); }
.steps + .steps { border-top: none; }
.steps > div { padding: 12px 16px 13px; background: var(--ef-panel); }
.steps > div:last-child:nth-child(odd) { grid-column: 1 / -1; }
.steps header { display: flex; align-items: center; gap: 12px; min-height: 54px; }
.steps header > img, .steps header .ph { flex: none; width: 50px; height: 50px; padding: 5px; background: #333; }
.steps header svg { flex: none; width: 42px; height: 45px; }
.steps header polygon { fill: var(--ef-off); }
.steps header .on { fill: var(--ef-yellow); }
.steps header p { font-size: 27px; line-height: 30px; font-weight: 900; overflow-wrap: anywhere; }
.steps header > b { font: 700 31px/40px var(--ef-num); color: #f4f4f0; white-space: nowrap; }
.steps header > b i { font-size: 23px; color: var(--ef-sub); }
.steps header em { margin-left: auto; font: 700 24px/30px var(--ef-num); color: var(--ef-yellow); white-space: nowrap; }
.steps .done { background: #171717; padding-block: 8px; }
.steps .done header { min-height: 40px; opacity: .42; }

.stp { display: flex; align-items: flex-start; gap: 6px; margin-top: 9px; padding-top: 9px;
  border-top: 1px solid var(--ef-line); font-size: 22px; line-height: 40px; color: #c9c9c2; }
.stp > b { flex: none; width: 48px; font-weight: 400; white-space: nowrap; }
.stp > b i { font: 700 23px/40px var(--ef-num); color: #f4f4f0; }
.stp.whole { border-top: 2px solid #55554f; }
.stp.whole > b { color: var(--ef-yellow); }
.stp .mats { flex: 1; min-width: 0; gap: 2px 6px; margin: 0; }
.stp .mats span { gap: 2px; font: 700 22px/40px var(--ef-num); white-space: nowrap; }
.stp .mats img { width: 33px; height: 33px; }
"""


def _chest(chest: Chest) -> str:
    icons = "".join(_img(item_icon_url(icon)) for icon in chest.icons)
    return (
        f'<div>{_img(item_icon_url(chest.icon))}<span>{escape(chest.name)}</span><b>×{chest.count}</b>'
        f'<em>{CHEST_CHOICE.format(chest.each)}{icons}{CHEST_TOTAL.format(chest.count * chest.each)}</em></div>'
    )


def _tag(message: str) -> str:
    label, _, number = message.partition(" ")
    value = f"<b>{escape(number)}</b>" if number else ""
    return f"<span>{escape(label)}{value}</span>"


def tags(messages: tuple[str, ...]) -> str:
    return f'<div class="tags">{"".join(map(_tag, messages))}</div>' if messages else ""


def savings(stock: Supplies, *, team: bool = False) -> str:
    """单人页旁边的「练满还差」写到个位，这里也写到个位，两个数才好比。"""
    said = amount if team else "{:,.0f}".format
    bag = f"<span>{BAG_COVER}<b>{said(stock.covered)}</b></span>" if stock.covered or team else ""
    boxes = f"<span>{CHEST_COVER}<b>{said(stock.boxed)}</b></span>" if stock.boxed or team and stock.chests else ""
    return bag + boxes


def icons(stock: Supplies, counts: Counter[str]) -> str:
    """一步要的材料；够不够看整位干员一共要多少。"""
    cells = []
    for item in stock.items:
        if count := counts.get(item.key):
            ok = ' class="ok"' if stock.with_bag and item.have >= item.need else ""
            cells.append(f'<span{ok}>{_img(item_icon_url(item.icon))}{quantity(item.pieces(count))}</span>')
    return f'<div class="mats">{"".join(cells)}</div>'


def shortages(stock: Supplies) -> str:
    """整页上一位还缺的，先后和单人页一样，零碎的不列；没有背包时是一共要的。"""
    short = [item for item in stock.items if item.short]
    cells = [f"<span>{_img(item_icon_url(item.icon))}{quantity(item.pieces(item.short))}</span>" for item in short[:NEAR_KINDS]]
    if hidden := len(short) - len(cells):
        cells.append(f"<small>{MORE.format(hidden)}</small>")
    return f'<div class="mats">{"".join(cells)}</div>' if cells else ""


def together(stock: Supplies, members: int) -> str:
    """快练满的几位一共还缺的，值钱的在前；背包里的同一件只抵一次。自选箱能选到的另写，没有扣。"""
    if not stock.missing:
        return ""
    shown, boxes = stock.missing[:TEAM], ""
    cells = "".join(
        f"<section><p>{escape(item.name)}</p>{_img(item_icon_url(item.icon))}<b>{quantity(item.pieces(item.short))}</b></section>" for item in shown)
    more = f"<small>{MORE.format(hidden)}</small>" if (hidden := len(stock.missing) - len(shown)) else ""
    if stock.chests:
        held = "".join(f"{_img(item_icon_url(chest.icon))}<b>×{chest.count}</b>" for chest in stock.chests)
        boxes = f"{CHESTS}{held}<em>任选{CHEST_TOTAL.format(sum(chest.count * chest.each for chest in stock.chests))}</em>"
    size = len(shown)
    columns = size if size < min(TEAM_COLUMNS) else min(TEAM_COLUMNS, key=lambda n: (math.ceil(size / n), -size % n))
    return (
        f'<div class="team"><header><span>{TOGETHER.format(members)}{more}</span>{boxes}</header>'
        f'<div style="--n:{columns}">{cells}</div></div>'
    )


def _item(item: Material, with_bag: bool) -> str:
    have = bar = ""
    if with_bag:
        bar = f'<i style="--h:{min(item.have / item.need, 1):.1%}"></i>'
        have = f"<small>{HAVE}<i>{quantity(item.held)}</i></small>"
    return (
        f'<div>{_img(item_icon_url(item.icon))}<section><p>{escape(item.name)}</p>'
        f'<b>{quantity(item.pieces(item.need))}</b>{have}</section>{bar}</div>'
    )


def _materials(stock: Supplies) -> str:
    note = MATERIAL_RULE + (CHEST_RULE if stock.chests else "") if stock.with_bag else ""
    cells = "".join(_item(item, stock.with_bag) for item in stock.items) + "<div></div>" * (-len(stock.items) % 4)
    grid = f'<div class="bagged">{cells}</div>'
    boxes = f'<div class="boxes">{"".join(map(_chest, stock.chests))}</div>' if stock.chests else ""
    return title(MATERIALS_HEADING, MATERIALS, note) + grid + boxes


def _summary(one: Training, worth: Worth, stock: Supplies, badge: str) -> str:
    numbers = ""
    if left := sum(worth.left):
        rest = SANITY_LEFT.format(f"{left:,.0f}")
        covered = savings(stock) if stock.with_bag else ""
        numbers = f'<div class="nums"><span>{rest}</span>{covered}</div>'
    return (
        f'<div class="mine">{badge}<section><h2>{escape(one.char.charData.name)}<b>{percent(one.total)}</b></h2>'
        f'{numbers}{tags(one.apart)}</section></div>'
    )


def _step_label(level: int | None, target: int, most: Limits) -> str:
    if target < most.mastery_from:
        return f"<i>{level or '?'}→{target}</i>"
    return MASTERY.format(NUMERALS[target - most.mastery_from + 1])


def _skill(plan: SkillCost, most: Limits, stock: Supplies, *, done: bool) -> str:
    state = skill_mark(plan.level, most)
    cost = DONE.format(_step_label(plan.level, most.skill, most)) if done else price(plan.cost)
    header = (
        f'<header>{_img(plan.skill.iconUrl)}<p>{escape(plan.skill.type.value)}</p>{state}<em>{cost}</em></header>'
    )
    if done:
        return f'<div class="done">{header}</div>'
    rows = "".join(
        f'<div class="stp"><b>{_step_label(plan.level, target, most)}</b>{icons(stock, counts)}</div>'
        for target, counts in plan.steps.items()
    )
    if len(plan.steps) > 1:
        rows += f'<div class="stp whole"><b>{TOTAL}</b>{icons(stock, plan.needed)}</div>'
    return f"<div>{header}{rows}</div>"


def _grid(cells: list[str]) -> str:
    return f'<div class="steps">{"".join(cells)}</div>' if cells else ""


def _skills(worth: Worth, most: Limits, stock: Supplies, note: str) -> str:
    if not worth.skills:
        return ""
    pending, finished = [], []
    for plan in worth.skills:
        done = plan.level is not None and plan.level >= most.skill
        group = finished if done else pending
        group.append(_skill(plan, most, stock, done=done))
    # 已练满的另排，单数个未练满的也不会把下一格的标题行撑高。
    return title(SKILLS_HEADING, SKILLS, note) + _grid(pending) + _grid(finished)


def _upgrade(name: str, progress: tuple[int, int] | tuple[str, str] | None, cost: float, body: str) -> str:
    mark = f"<b>{progress[0]}<i>/{progress[1]}</i></b>" if progress else ""
    return f'<div><header><p>{name}</p>{mark}<em>{price(cost)}</em></header><div class="stp">{body}</div></div>'


def _others(one: Training, worth: Worth, stock: Supplies, note: str) -> str:
    cells = [
        _upgrade(part.name, part.progress, part.cost, icons(stock, part.needed))
        for part in worth.other if part.needed
    ]
    if one.parts.essence < 1:
        cells.append(_upgrade(ESSENCE if one.essence else NO_ESSENCE, one.essence, worth.left[2], ETCHING))
    return title(OTHERS_HEADING, OTHERS, note) + _grid(cells) if cells else ""


def details(one: Training, worth: Worth, stock: Supplies, most: Limits, badge: str) -> str:
    body = f"<style>{CSS}</style>" + _summary(one, worth, stock, badge)
    if stock.items:
        body += _materials(stock)
    note = ENOUGH if stock.with_bag and stock.items else ""
    if any(plan.needed for plan in worth.skills):  # 说明只写一次，写在先列出材料的那一节
        return body + _skills(worth, most, stock, note) + _others(one, worth, stock, "")
    return body + _skills(worth, most, stock, "") + _others(one, worth, stock, note)
