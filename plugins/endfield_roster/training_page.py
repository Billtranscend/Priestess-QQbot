"""/zmd开盒 养成统计 的图：一位干员一枚六角徽章，六条边是六样，练到多少亮多少，满了的更粗更亮。

最上面的大徽章是整个账号，旁边是几个总数，底下的理智条是材料折合多少理智；查自己的时候写着背包能抵多少；
再下面是全部干员按属性拼成的蜂巢，和最接近练满的几位还差什么：先是他们一共还缺的材料，再是每一位的，都扣掉了背包里的。只剩一名干员时出他自己的一页（operator_page.py）。
"""

from __future__ import annotations

import math
from dataclasses import astuple
from html import escape

from plugins import endfield_wiki as wiki
from plugins.endfield_wiki.facts import Limits, limits, words
from plugins.open_box import (
    AFTER_BAG, ENOUGH, LACKING, NOTHING, ONLY, SANITY, TRAINING, amount, average, lacking_title, percent, price, rounded_price,
)
from plugins.skland.schemas.ef_card import EndfieldCard
from plugins.skland.schemas.ef_training import Backpack

from . import operator_page
from .page import PLAIN_COLOR, _img, element_icon, hero, page_html, skills, taken_at, title
from .query import ELEMENTS
from .sanity import KINDS, Supplies, supplies
from .training import ATTRIBUTES, Parts, Training, closest, digits, mean_parts, tally

EDGES = ("等级", "技能", "专精", "天赋", "武器", "基质")  # 从右上那条边起顺时针
KIND_COLOR = dict(zip(KINDS, ("#e4dc5c", "#f0a92e", "#d9702c", "#f4f4f4", "#b5b5b5", "#7d7d7d"), strict=True))
ALL_DONE = "全部练满了"
LEGEND = "练度影响边框，镀层需求全满"
# 空着的几处写游戏现在的上限和叫法
RULES = (
    "天赋不算基建的；基质最高 {etching}，潜能加的不算",
    "精锻不算进练度，单独统计六星的；装备上的{abilities}只看干员的主、副能力",
)
UNOWNED_RULE = "没有的干员按 0 算；"  # 接在第一句前面
SANITY_LEFT = "全部练满还差"
TO_FARM = "还要刷"
NEAR_RULE = "已扣掉背包里的"
SANITY_RULE = SANITY + "：材料都按刷本算，白送的也算；基质按平均要喂几个算；装备和刷不到的{crown}不算"

WALL = 940  # 蜂巢的宽，两边各留 6
PER_ROW, ROWS = 8, 6  # 一行几格；这么排超过几行就换成一行 DENSE 格
DENSE = 10  # 不再往小缩：手机上要认得出是谁，再多就让图长一点
HEX = 0.94  # 徽章占格子多宽：小一圈，边才分得清是谁的
RING = 0.081  # 边的粗细占徽章多宽
THIN = 0.55  # 没满的边只有这么粗

# 练满的镀层照游戏里镀过的银色蚀刻章，颜色和位置是从章上量的，画在宽 100 的六角形里；上面还要再叠一层，所以比章上暗一点
PLATE_EDGE = "#ffffff"  # 板边的亮线
PLATE_BASE = (  # 底色，从上到下
    (0, "#e5e8c5"), (14, "#dbd6b6"), (30, "#e9e4c5"), (41, "#e4ebed"), (53, "#b6cee4"), (68, "#e7e2e1"), (84, "#f8f9f5"), (100, "#66e3ef"))
PLATE_CLOUDS = (  # 一团团化开的颜色：横、竖的半径，在哪，什么颜色；后面的盖住前面的
    (28, 12, 84, 99, "#00bfdf"), (34, 14, 4, 87, "#f39ea9"), (36, 15, 4, 58, "#ffffff"), (46, 17, 94, 73, "#6269e2"),
    (36, 21, 102, 43, "#00c9ea"), (26, 21, 70, 16, "#8bda7a"), (24, 15, 34, 20, "#e5bc79"), (32, 17, 2, 30, "#ce8fa9"))

CSS = """
.top { position: relative; display: grid; grid-template-columns: 470px minmax(0, 1fr); gap: 9px; margin-top: 10px; }
.big { background: var(--ef-panel); }
.big svg { display: block; }
.big text { fill: #f4f4f0; font: 700 25px var(--ef-num); }
.big .nm { font: 400 22px var(--ef-cjk); fill: #c9c9c2; }
.big .all { font: 700 84px var(--ef-num); fill: var(--ef-yellow); }
.big .cap { font: 400 23px var(--ef-cjk); fill: #c9c9c2; }
.off { stroke: var(--ef-off); } .part { stroke: #a39d40; } .on { stroke: var(--ef-yellow); }
.sum { display: grid; grid-template-columns: 1fr 1fr; gap: 1px; background: var(--ef-line); border: 1px solid var(--ef-line);
  border-top: 3px solid var(--ef-chip); }
.sum div { display: grid; align-content: center; padding: 4px 16px; background: var(--ef-panel); white-space: nowrap; }
.sum small { font-size: 21px; line-height: 28px; color: var(--ef-sub); }
.sum b { font: 700 42px/44px var(--ef-num); }
.sum b i { font-style: normal; font-weight: 600; font-size: 27px; color: var(--ef-sub); }

.sanity { margin-top: 9px; padding: 13px 20px 14px; background: var(--ef-panel); color: #c9c9c2; }
.sanity p { display: flex; align-items: baseline; gap: 12px; font-size: 22px; line-height: 40px; }
.sanity p b { font: 700 44px/40px var(--ef-num); color: var(--ef-yellow); }
.sanity p span { margin-left: auto; }
.sanity p span b { margin-left: 8px; font-size: 32px; color: #f4f4f0; }
.sanity .bar { display: flex; gap: 4px; height: 26px; margin: 9px 0 8px; }
.sanity .bar i { flex: 0 1 var(--w); background: var(--c); }
.sanity .bar u { flex: 1 1 0; background: repeating-linear-gradient(-45deg, var(--ef-chip) 0 6px, var(--ef-lit) 6px 12px); }
.sanity .kinds { display: flex; gap: 14px; font-size: 20px; line-height: 26px; white-space: nowrap; }
.sanity .kinds i { display: inline-block; width: 14px; height: 14px; margin-right: 8px; background: var(--c); }
.sanity .kinds b { margin-left: 6px; font: 600 20px/26px var(--ef-num); color: #f4f4f0; }

.sanity .bar u.bag { flex: 0 1 var(--w);
  background: repeating-linear-gradient(-45deg, #7f7a33 0 6px, #5c5926 6px 12px); }
.sanity .bar u.farm { flex: 0 1 var(--w); }
.sanity .more { display: flex; gap: 26px; margin-top: 10px; padding-top: 9px; border-top: 1px solid var(--ef-line);
  font-size: 22px; line-height: 34px; }
.sanity .more b { margin-left: 8px; font: 700 30px/34px var(--ef-num); color: #f4f4f0; }
.sanity .more span:not(:last-child)::before { content: ""; display: inline-block; width: 14px; height: 14px;
  margin-right: 8px; background: repeating-linear-gradient(-45deg, #7f7a33 0 4px, #5c5926 4px 8px); }
.sanity .more span:last-child { margin-left: auto; }
.sanity .more span:last-child b { color: var(--ef-yellow); }

.hive { position: relative; margin-top: 9px; background: var(--ef-panel); }
.hx { position: absolute; width: var(--hex); height: calc(var(--hex) * 1.1547); }
.hx > img { position: absolute; inset: 12% 6% auto; width: 88%;  /* 裁成的六角形比徽章小一圈，不伸到边外 */
  clip-path: polygon(50% -12%, 103.5% 19%, 103.5% 81%, 50% 112%, -3.5% 81%, -3.5% 19%); }
.hx > .ph, .hx > i { position: absolute; inset: 4px;
  clip-path: polygon(50% 0, 100% 25%, 100% 75%, 50% 100%, 0 75%, 0 25%); }
.hx > .ph { background: var(--ef-chip); }
.hx svg { position: absolute; inset: 0; }
/* 练满的镀层：人印在底板上，同一张彩膜再盖住整枚，只绕开脸：盖住了肤色会变；最上面两道反光 */
.hx.full { isolation: isolate; }
.hx.full > svg, .hx.full > s { position: absolute; inset: -2px; width: calc(100% + 4px); height: calc(100% + 4px); }
.hx.full > img { mask: radial-gradient(61% 54% at 50% 47%, #000 84%, transparent);
  background: radial-gradient(46% 44% at 50% 52%, #2b3446a0 40%, #2b344600); }  /* 垫一点暗的，浅色头发才不糊在银底上 */
.hx.full > .ph { background: none; }
.hx.full > .film { mix-blend-mode: overlay; opacity: .62; mask: radial-gradient(circle at 50% 50%, #0000 36%, #000 62%); }
.hx.full > s { background: linear-gradient(208deg, #fff0 16%, #fff8 21%, #fff3 25%, #fff0 26% 28%, #fff4 29%, #fff0 30.5% 66%, #fff5 71%, #fff0 76%);
  clip-path: polygon(50% 0, 100% 25%, 100% 75%, 50% 100%, 0 75%, 0 25%); }
.hx.kind > i { background: var(--k); }
.hx.kind img { inset: 19% 29% auto; width: 42%; clip-path: none; }
.hx.kind b { position: absolute; left: 0; right: 0; bottom: 21%; text-align: center; font-size: 23px; line-height: 27px; color: #151515; white-space: nowrap; }
.hx.kind b i { margin-left: 5px; font: 700 25px var(--ef-num); }
.dense .hx.kind b { font-size: 20px; line-height: 23px; }
.dense .hx.kind b i { font-size: 22px; }

.todo { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1px; background: var(--ef-line); border: 1px solid var(--ef-line);
  border-top: 3px solid var(--ef-chip); }
.todo > div { display: flex; align-items: flex-start; gap: 14px; padding: 11px 14px 12px; background: var(--ef-panel); }
.todo > div:last-child:nth-child(odd) { grid-column: 1 / -1; }
.todo .hx { position: relative; flex: none; width: 78px; height: 90px; margin-top: 2px; }
.todo section { flex: 1; min-width: 0; }
.todo p { display: flex; flex-wrap: wrap; align-items: baseline; font-size: 28px; line-height: 34px; font-weight: 900; }
.todo p span { min-width: 0; overflow-wrap: anywhere; }
.todo p b { margin-left: 9px; font: 700 25px var(--ef-num); color: var(--ef-sub); }
.todo p em { margin-left: auto; padding-left: 10px; font: 700 23px/28px var(--ef-num); color: var(--ef-yellow); text-align: right; word-break: keep-all; }
.todo .sks { justify-content: flex-start; height: 42px; }
.todo .sk { width: 25%; }
.todo .sk img, .todo .sk .ph { width: 42px; height: 42px; padding: 4px; }
.todo .sk svg { width: 34px; height: 37px; margin-left: 6px; }
.todo .sk .on { stroke: none; }
.todo .sk b { margin-left: 6px; font: 700 24px/42px var(--ef-num); color: #f4f4f0; white-space: nowrap; }
.todo .sk b i { font-size: 18px; color: var(--ef-sub); }
.todo .sk.done { opacity: .38; }
.rule { margin-top: 9px; font-size: 20px; color: var(--ef-sub); }
.rule + .rule { margin-top: 2px; }
"""


def _corners(width: float, inset: float) -> list[tuple[float, float]]:
    """尖角朝上的六角形，从正上方起顺时针；inset 是边线往里收多少。"""
    middle, radius = width / 2, width / math.sqrt(3) - inset
    tall = width / math.sqrt(3)
    angles = [math.tau * n / 6 for n in range(6)]
    return [(middle + radius * math.sin(angle), tall - radius * math.cos(angle)) for angle in angles]


def _ring(parts: Parts, width: float, thick: float, *, even: bool = False) -> str:
    """六条边：练到多少从头亮到多少，后面是灰的。两条边之间留一点空，看得出是六段。

    没满的边又细又暗：常常只差一两级，光看那一点缺口分不出来。even 的六条一样粗一样亮，旁边写着百分比时用。
    """
    corners, lines = _corners(width, thick * 0.72), []
    for n, part in enumerate(parts.__slots__):
        (x1, y1), (x2, y2) = corners[n], corners[(n + 1) % 6]
        dx, dy, gap, value = x2 - x1, y2 - y1, 0.06, getattr(parts, part) or 0.0
        css, size = ("on", thick) if even or value >= 1 else ("part", thick * THIN)
        for color, share in (("off", 1.0), (css, value)):
            if share > 0:
                (ax, ay), (bx, by) = ((x1 + dx * at, y1 + dy * at) for at in (gap, gap + (1 - 2 * gap) * share))
                lines.append(f'<line class="{color}" x1="{ax:.1f}" y1="{ay:.1f}" x2="{bx:.1f}" y2="{by:.1f}" stroke-width="{size:.1f}"/>')
    return "".join(lines)


def _plate() -> str:
    """镀层的彩膜，一页里只画一次，徽章都引用它：底色、几团颜色和细纹叠起来，板边一圈亮线。

    膜上的颜色和细纹都照章上的方向往右下斜：横走 1，往下 0.325。
    """
    colors = "".join(f'<stop offset="{at}%" stop-color="{color}"/>' for at, color in PLATE_BASE)
    films = [f'<linearGradient id="film0" gradientUnits="userSpaceOnUse" x1="50" y1="0" x2="16" y2="104.4">{colors}</linearGradient>']
    films += [
        f'<radialGradient id="film{n}" gradientUnits="userSpaceOnUse" cx="0" cy="0" r="1" '
        f'gradientTransform="matrix({wide} {wide * 0.325:.1f} 0 {high} {x} {y})">'
        f'<stop stop-color="{color}"/><stop offset="1" stop-color="{color}00"/></radialGradient>'
        for n, (wide, high, x, y, color) in enumerate(PLATE_CLOUDS, 1)]
    films.append(
        f'<linearGradient id="film{len(films)}" gradientUnits="userSpaceOnUse" x1="50" y1="0" x2="49.6" y2="1.3" spreadMethod="reflect">'
        '<stop stop-color="#ffffff30"/><stop offset="1" stop-color="#ffffff00"/></linearGradient>')
    painted = "".join(f'<path d="M50 0 100 28.9V86.6L50 115.5 0 86.6V28.9z" fill="url(#film{n})"/>' for n in range(len(films)))
    return (
        f'<svg width="0" height="0">{"".join(films)}<symbol id="plate" viewBox="0 0 100 115.5">{painted}'
        f'<path d="M50 .6 99.5 28.9V86.6L50 114.9.5 86.6V28.9z" fill="none" stroke="{PLATE_EDGE}" stroke-width="1.1"/></symbol></svg>'
    )


def _badge(one: Training, width: float, thick: float, place: str = "") -> str:
    """一位干员的徽章，只有头像，不写名字；六条边都亮了的有镀层，边不再分段。"""
    picture = _img(one.avatar)
    if one.full:
        plate = '<use href="#plate"/></svg>'
        return f'<div class="hx full" style="{place}"><svg>{plate}{picture}<svg class="film">{plate}<s></s></div>'
    size = f'<svg width="{width:.1f}" height="{width * 2 / math.sqrt(3):.1f}">'
    return f'<div class="hx" style="{place}">{picture}{size}{_ring(one.parts, width, thick)}</svg></div>'


def _whole(trained: list[Training], unowned: int) -> str:
    """整个账号的大徽章：六条边旁边写着各练到多少，中间是平均，下面是有几位、一共几位。"""
    parts, width = mean_parts(trained, unowned), 268.0
    count = f"{len(trained)} / {len(trained) + unowned}" if unowned else len(trained)
    tall = width * 2 / math.sqrt(3)
    labels, middle = [], (width / 2, tall / 2)
    for n, name in enumerate(EDGES):
        angle = math.tau * (n + 0.5) / 6
        away = width / 2 + (16 if n % 3 == 1 else 30)  # 斜的边旁边的字要再远一点，才不压着边
        x, y = middle[0] + away * math.sin(angle), middle[1] - away * math.cos(angle)
        anchor = "start" if x > middle[0] else "end"
        labels.append(
            f'<g transform="translate({x:.1f},{y:.1f})" text-anchor="{anchor}">'
            f'<text class="nm" y="-3">{name}</text>'
            f'<text y="22">{percent(getattr(parts, parts.__slots__[n]))}</text></g>')
    left, top = -(470 - width) / 2, -(352 - tall) / 2
    return (
        f'<div class="big"><svg width="470" height="352" viewBox="{left:.1f} {top:.1f} 470 352">'
        f'{_ring(parts, width, 17, even=True)}<g text-anchor="middle"><text class="all" x="{middle[0]}" y="{middle[1] + 22:.1f}">'
        f'{percent(average(astuple(parts)))}</text><text class="cap" x="{middle[0]}" y="{middle[1] + 60:.1f}">'
        f'{count} 位干员</text></g>{"".join(labels)}</svg></div>'
    )


def _sums(trained: list[Training], most: Limits) -> str:
    cells = "".join(
        f'<div><small>{name}</small><b>{f"{done}<i> / {most}</i>" if most else NOTHING}</b></div>'
        for name, done, most in tally(trained, most))
    return f'<div class="sum">{cells}</div>'


def _coverage(stock: Supplies, left: float, whole: float) -> tuple[str, str]:
    covered = stock.saved
    farm = max(left - covered, 0)
    bar = f'<u class="bag" style="--w:{covered / whole:.2%}"></u>' if covered else ""
    if farm >= 1:
        bar += f'<u class="farm" style="--w:{farm / whole:.2%}"></u>'
    line = (
        f'<div class="more">{operator_page.savings(stock, team=True)}'
        f'<span>{TO_FARM}<b>{amount(farm)}</b></span></div>'
    )
    return bar, line


def _sanity(trained: list[Training], stock: Supplies | None) -> str:
    """理智条：练到现在的材料折合多少理智、各样占多少，全部练满还差多少。资料库里没有价钱时不画。"""
    worths = [one.worth for one in trained if one.worth]
    if not worths:
        return ""
    spent = dict(zip(KINDS, map(sum, zip(*(worth.spent for worth in worths))), strict=True))
    left = sum(sum(worth.left) for worth in worths)
    done = sum(spent.values())
    bar = "".join(
        f'<i style="--w:{value / (done + left):.2%};--c:{KIND_COLOR[kind]}"></i>' for kind, value in spent.items() if value)
    kinds = "".join(
        f'<span style="--c:{KIND_COLOR[kind]}"><i></i>{kind}<b>{amount(value)}</b></span>' for kind, value in spent.items())
    rest = f"<span>{SANITY_LEFT}<b>{amount(left)}</b></span>" if left >= 1 else ""
    tail = "<u></u>" if rest else ""
    more = ""
    if rest and stock and stock.with_bag:
        tail, more = _coverage(stock, left, done + left)
    return (
        f'<div class="sanity"><p>{SANITY}<b>{amount(done)}</b>{rest}</p>'
        f'<div class="bar">{bar}{tail}</div><div class="kinds">{kinds}</div>{more}</div>'
    )


def _kind(element: str, count: int, place: str) -> str:
    """一枚属性的徽章，写着有几位。颜色和图标自带的底色一样。"""
    index = wiki._index() or {}
    icon, color = element_icon(element, index), ((index.get("elements") or {}).get(element) or {}).get("color") or PLAIN_COLOR
    said = f"<b>{escape(element)}<i>{count}</i></b>"
    return f'<div class="hx kind" style="{place};--k:{color}"><i></i>{icon}{said}</div>'


def _hive(trained: list[Training]) -> str:
    """蜂巢：每种属性先一枚属性的，后面跟着它的干员，练得好的在前。"""
    groups: dict[str, list[Training]] = {element: [] for element in ELEMENTS}
    for one in trained:
        groups.setdefault(one.char.charData.property.value, []).append(one)
    cells = []
    for element, members in groups.items():
        if members:
            cells.append(lambda place, element=element, count=len(members): _kind(element, count, place))
            cells += [lambda place, one=one: _badge(one, hexagon, hexagon * RING, place) for one in members]
    if not cells:
        return ""
    dense = len(cells) > PER_ROW * ROWS
    per_row = DENSE if dense else PER_ROW
    width = WALL / (per_row + 0.5)  # 一格的宽；单双行错开半格
    hexagon, pitch, drawn = width * HEX, width * math.sqrt(3) / 2, []
    for n, cell in enumerate(cells):
        row, column = divmod(n, per_row)
        left = 6 + (column + row % 2 / 2) * width + (width - hexagon) / 2
        drawn.append(cell(f"left:{left:.1f}px;top:{14 + row * pitch:.1f}px"))
    height = 28 + hexagon * 2 / math.sqrt(3) + pitch * (math.ceil(len(cells) / per_row) - 1)
    return f'<div class="hive{" dense" if dense else ""}" style="--hex:{hexagon:.1f}px;height:{height:.0f}px">{_plate()}{"".join(drawn)}</div>'


def _after_bag(left: float, stock: Supplies) -> tuple[str, str]:
    """扣掉背包还差多少理智，和还缺的材料。剩下的都没有价钱时，差的是什么写在理智的位置，一种的名字和数量不拆到两行。"""
    farm, short = left - stock.covered, operator_page.shortages(stock)
    if farm >= 1:
        return AFTER_BAG.format(rounded_price(farm)), short
    if stock.missing:
        return ONLY.format("、".join(f"{escape(item.name)}\u00a0{item.pieces(item.short)}" for item in stock.missing)), ""
    return ENOUGH if left >= 1 else "", ""


def _lacks(one: Training, most: Limits, table: dict | None, bag: Backpack | None) -> str:
    left, items = price(sum(one.worth.left)) if one.worth else "", ""
    if table and one.worth and one.worth.needed is not None:
        stock = supplies([one.worth], table, bag)
        left, items = _after_bag(sum(one.worth.left), stock) if bag else (left, operator_page.shortages(stock))
    left = f"<em>{left}</em>" if left else ""
    more = operator_page.tags((*one.missing, *one.apart))
    return (
        f"<div>{_badge(one, 78, 7)}<section>"
        f"<p><span>{escape(one.char.charData.name)}</span><b>{percent(one.total)}</b>{left}</p>"
        f"{skills(one.char, most, training=True)}{more}{items}</section></div>"
    )


def _todo(trained: list[Training], filtered: bool, most: Limits, table: dict | None, bag: Backpack | None) -> str:
    if near := closest(trained, filtered):
        label, note = lacking_title(filtered, near[0].worth is not None)
        together = ""
        if table and bag:
            note = NEAR_RULE if filtered else f"{LACKING}，{NEAR_RULE}"
            if len(near) > 1:  # 只有一位时和他自己那格一样
                together = operator_page.together(supplies((one.worth for one in near if one.worth), table, bag), len(near))
        rows = "".join(_lacks(one, most, table, bag) for one in near)
        return f'{title("In Progress", label, note)}{together}<div class="todo">{rows}</div>'
    return title("Operators", "干员", ALL_DONE) if trained and all(one.full for one in trained) else ""


def _rules(most: Limits, said: dict[str, str], unowned: int, priced: bool) -> list[str]:
    """最下面的几句说明。"""
    facts = {"etching": digits(most.etching), "abilities": "、".join(said[name] for name in ATTRIBUTES.values()), "crown": said["存续的痕迹"]}
    first, *others = RULES
    return [rule.format(**facts) for rule in (f"{UNOWNED_RULE if unowned else ''}{first}", *others, *([SANITY_RULE] if priced else []))]


def _written(rules: list[str]) -> str:
    return "".join(f'<p class="rule">{escape(rule)}</p>' for rule in rules)


def training_html(
    card: EndfieldCard, trained: list[Training], unowned: int, summary: str, bag: Backpack | None = None,
) -> str:
    """trained 练得好的在前；unowned 是还有几位没有；summary 是筛选词，没筛时是空的。"""
    index = wiki._index() or {}
    table = (index.get("training_costs") or {}).get("materials")
    stock = supplies((one.worth for one in trained if one.worth), table, bag) if table else None
    most, said = limits(index), words(index)
    styles = f'<style>{CSS}{operator_page.SHARED_CSS}</style>'
    facts = f'{escape(said["权限等阶"])}<strong>{card.base.level}</strong>'
    if len(trained) == 1 and stock and (worth := trained[0].worth) and worth.needed is not None:
        one = trained[0]
        head = hero(card.base, facts, TRAINING, one.char.charData.name)
        badge = (_plate() if one.full else "") + _badge(one, 132, 11)
        body = operator_page.details(one, worth, stock, most, badge)
        rules = _written([SANITY_RULE.format(crown=said["存续的痕迹"])]) if any(worth.left) else ""
        return page_html(styles + head + body + rules, "", taken_at(card))

    head = hero(card.base, facts, TRAINING, summary)
    sanity = _sanity(trained, stock)
    rules = _written(_rules(most, said, unowned, bool(sanity)))
    body = (
        f'<div class="top">{_whole(trained, unowned)}{_sums(trained, most)}</div>'
        f'{sanity}{title("All Operators", "全部干员", LEGEND)}{_hive(trained)}'
        f'{_todo(trained, bool(summary), most, table, bag)}{rules}'
    )
    return page_html(styles + head + body, "", taken_at(card))
