"""/zmd开盒 养成统计 的图：一位干员一枚六角徽章，六条边是六样，练到多少亮多少，满了的更粗更亮。

最上面的大徽章是整个账号，旁边是几个总数，底下的理智条是材料折合多少理智；再下面是全部干员按属性拼成的蜂巢，和最接近练满的几位还差什么。
"""

from __future__ import annotations

import math
from html import escape

from plugins.open_box import LACKING, NEARLY, NOTHING, TRAINING, average, lacking, percent
from plugins.skland.schemas.ef_card import EndfieldCard

from .page import ELEMENT_ICON, ICONS, _img, _page, _taken_at
from .query import ELEMENTS
from .sanity import KINDS
from .training import Parts, Training, mean_parts, tally

EDGES = ("等级", "技能", "天赋", "武器", "基质", "六星精锻")  # 从右上那条边起顺时针：右边三条是本体，左边三条是配装
ELEMENT_COLOR = {"灼热": "#ff623d", "寒冷": "#21c6d0", "电磁": "#ffc000", "自然": "#9edc23", "物理": "#888888"}  # 和图标自带的底色一样
KIND_COLOR = dict(zip(KINDS, ("#ffe100", "#ffb71c", "#f4f4f0", "#b9bab4", "#7f8178"), strict=True))
CLOSEST = 12
WORTH = 0.6  # 练到这么多才列出还差什么：刚开始练的样样都差，说不出重点
ALL_DONE = "全部练满了"
LEGEND = "练满的边又粗又亮，没满的又细又暗，六条全满就有镀层"
RULE = "基质最高 663，潜能加的不算；精锻只算六星的，主、副能力以外的能力词条不算"
SANITY = "折合理智"
SANITY_LEFT = "全部练满还差"
PRICE = "约 {:,.0f} 理智"
PRICED = "材料按刷本算"
BESIDES = "另差 "
SANITY_RULE = f"{SANITY}：等级、技能、天赋和武器的材料都按刷本算，白送的也算；基质、装备和刷不到的存续的痕迹不算"

WALL = 952  # 蜂巢的宽，两边各留 6
PER_ROW, ROWS = 8, 6  # 一行几格；这么排超过几行就换成一行 DENSE 格
DENSE = 10  # 不再往小缩：手机上名字要看得清，再多就让图长一点
HEX = 0.94  # 徽章占格子多宽：小一圈，边才分得清是谁的
RING = 0.081  # 边的粗细占徽章多宽
THIN = 0.55  # 没满的边只有这么粗

CSS = """
.top { display: grid; grid-template-columns: 470px minmax(0, 1fr); gap: 9px; margin-top: 10px; }
.big { background: var(--ef-dark); }
.big svg { display: block; }
.big text { fill: #f4f4f0; font: 700 25px var(--ef-num); }
.big .nm { font: 400 22px var(--ef-cjk); fill: #c9c9c2; }
.big .all { font: 700 84px var(--ef-num); fill: var(--ef-yellow); }
.big .cap { font: 400 23px var(--ef-cjk); fill: #c9c9c2; }
.off { stroke: #46474c; } .part { stroke: #b39b16; } .on { stroke: var(--ef-yellow); }
.sum { display: grid; grid-template-columns: 1fr 1fr; gap: 1px; background: var(--ef-line); border: 1px solid var(--ef-line);
  border-top: 3px solid var(--ef-ink); }
.sum div { display: grid; align-content: center; padding: 4px 16px; background: var(--ef-panel); white-space: nowrap; }
.sum small { font-size: 21px; line-height: 28px; color: var(--ef-sub); }
.sum b { font: 700 42px/44px var(--ef-num); }
.sum b i { font-style: normal; font-weight: 600; font-size: 27px; color: var(--ef-sub); }

.sanity { margin-top: 9px; padding: 13px 20px 14px; background: var(--ef-dark); color: #c9c9c2; }
.sanity p { display: flex; align-items: baseline; gap: 12px; font-size: 22px; line-height: 40px; }
.sanity p b { font: 700 44px/40px var(--ef-num); color: var(--ef-yellow); }
.sanity p span { margin-left: auto; }
.sanity p span b { margin-left: 8px; font-size: 32px; color: #f4f4f0; }
.sanity .bar { display: flex; gap: 4px; height: 26px; margin: 9px 0 8px; }
.sanity .bar i { flex: 0 1 var(--w); background: var(--c); }
.sanity .bar u { flex: 1 1 0; background: repeating-linear-gradient(-45deg, #3a3b40 0 6px, #2b2c30 6px 12px); }
.sanity .kinds { display: flex; gap: 26px; font-size: 20px; line-height: 26px; white-space: nowrap; }
.sanity .kinds i { display: inline-block; width: 14px; height: 14px; margin-right: 8px; background: var(--c); }
.sanity .kinds b { margin-left: 6px; font: 600 22px/26px var(--ef-num); color: #f4f4f0; }

.hive { position: relative; margin-top: 9px; background: var(--ef-dark); }
.hx { position: absolute; width: var(--hex); height: calc(var(--hex) * 1.1547); }
.hx > img, .hx > .ph, .hx > i { position: absolute; inset: 4px; width: calc(100% - 8px); height: calc(100% - 8px); object-fit: cover;
  clip-path: polygon(50% 0, 100% 25%, 100% 75%, 50% 100%, 0 75%, 0 25%); }
.hx > .ph { background: #3a3b3f; }
.hx > i { background: linear-gradient(transparent 45%, rgba(10,10,12,.8) 68%); }
.hx svg { position: absolute; inset: 0; }
.hx b { position: absolute; left: 0; right: 0; bottom: 23%; text-align: center; font-size: 19px; line-height: 21px; color: #fff; white-space: nowrap;
  text-shadow: 0 0 4px #000, 0 0 4px #000; }
.hx b.long { font-size: 16px; }
/* 练满的镀层：鎏金的边框，头像上一道反光，角上一点星芒 */
.hx.full > u, .hx.full > s { position: absolute; clip-path: polygon(50% 0, 100% 25%, 100% 75%, 50% 100%, 0 75%, 0 25%); }
.hx.full > u { inset: -3px; background: conic-gradient(from 215deg, #8f5f06, #ffd84a 9%, #fffbe2 14%, #ffcf24 22%, #b27a08 33%, #ffe27a 42%, #fffdf0 50%,
  #ffd12e 58%, #a56d05 69%, #ffdc5c 80%, #fff6c4 87%, #d79a10 94%, #8f5f06); }
.hx.full > u:after { content: ""; position: absolute; inset: 8px; background: #2a1c02;
  clip-path: polygon(50% 0, 100% 25%, 100% 75%, 50% 100%, 0 75%, 0 25%); }
.hx.full > img, .hx.full > .ph, .hx.full > i, .hx.full > s { inset: 7px; width: calc(100% - 14px); height: calc(100% - 14px); }
.hx.full > i { background: linear-gradient(transparent 42%, rgba(58,36,0,.88) 68%); }
.hx.full > s { background: linear-gradient(118deg, rgba(255,226,110,.26), rgba(255,226,110,.08) 33%, rgba(255,255,255,.50) 39%, rgba(255,255,255,.08) 45%,
  rgba(255,255,255,.24) 48%, rgba(255,214,70,.04) 54%, rgba(255,196,30,.18)); }
.hx.full b { color: #ffe768; text-shadow: 0 0 3px #3a2400, 0 0 5px #3a2400; }
.hx.full svg { overflow: visible; filter: drop-shadow(0 0 3px #ffe98a); }
.hx.full path { fill: #fffef2; }
.hx.kind > i { background: var(--k); }
.hx.kind img { inset: 19% 29% auto; width: 42%; height: auto; clip-path: none; }
.hx.kind b { bottom: 21%; font-size: 23px; line-height: 27px; color: #151515; text-shadow: none; }
.hx.kind b i { margin-left: 5px; font: 700 25px var(--ef-num); }
.dense .hx b { font-size: 17px; line-height: 19px; }
.dense .hx b.long { font-size: 15px; }
.dense .hx.kind b { font-size: 20px; line-height: 23px; }
.dense .hx.kind b i { font-size: 22px; }

.todo { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1px; background: var(--ef-line); border: 1px solid var(--ef-line);
  border-top: 3px solid var(--ef-ink); }
.todo div { display: flex; align-items: center; gap: 12px; padding: 7px 12px; background: var(--ef-panel); }
.todo .hx { position: relative; flex: none; width: 62px; height: 71.6px; }
.todo section { flex: 1; min-width: 0; }
.todo p { display: flex; align-items: baseline; font-size: 27px; line-height: 32px; font-weight: 900; }
.todo p b { margin-left: 9px; font: 700 25px var(--ef-num); color: var(--ef-sub); }
.todo p em { margin-left: auto; font: 700 23px/28px var(--ef-num); font-style: normal; color: #8a6a00; white-space: nowrap; }
.todo small { display: block; font-size: 20px; line-height: 25px; }
.todo small span { white-space: nowrap; }
.todo small.more { color: var(--ef-sub); }
.todo div:last-child:nth-child(odd) { grid-column: 1 / -1; }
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


def _glint(x: float, y: float, size: float) -> str:
    """四角的星芒。"""
    near = size * 0.13
    points = ((0, -size), (near, -near), (size, 0), (near, near), (0, size), (-near, near), (-size, 0), (-near, -near))
    return f'<path d="M{" ".join(f"{x + dx:.1f},{y + dy:.1f}" for dx, dy in points)}z"/>'


def _badge(one: Training, width: float, thick: float, place: str = "", name: bool = True) -> str:
    """一位干员的徽章；六条边都亮了的是镀层的，边不再分段。"""
    data, tall = one.char.charData, width * 2 / math.sqrt(3)
    said = f'<i></i><b{" class=long" if len(data.name) > 4 else ""}>{escape(data.name)}</b>' if name else ""
    size = f'<svg width="{width:.1f}" height="{tall:.1f}">'
    picture = _img(data.avatarSqUrl)
    if not one.full:
        return f'<div class="hx" style="{place}">{picture}{said}{size}{_ring(one.parts, width, thick)}</svg></div>'
    glints = _glint(width * 0.9, tall * 0.24, 13) + _glint(width * 0.13, tall * 0.74, 7)
    return f'<div class="hx full" style="{place}"><u></u>{picture}<s></s>{said}{size}{glints}</svg></div>'


def _head(card: EndfieldCard, summary: str) -> str:
    base = card.base
    chosen = f"<em>{escape(summary)}</em>" if summary else ""
    return (
        f'<div class="ef-head"><div class="me">{_img(base.avatarUrl)}</div>'
        f'<div class="who"><h1>{escape(base.name)}</h1>'
        f"<p><em>{TRAINING}</em>{chosen}<span>权限等级 <b>{base.level}</b></span></p></div>"
        f'<div class="side"><small>UID</small><b>{escape(base.roleId)}</b></div></div>'
    )


def _whole(trained: list[Training]) -> str:
    """整个账号的大徽章：六条边旁边写着各练到多少，中间是平均。"""
    parts, width = mean_parts(trained), 268.0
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
        f'{percent(average(one.total for one in trained))}</text><text class="cap" x="{middle[0]}" y="{middle[1] + 60:.1f}">'
        f'{len(trained)} 位干员</text></g>{"".join(labels)}</svg></div>'
    )


def _sums(trained: list[Training]) -> str:
    cells = "".join(
        f'<div><small>{name}</small><b>{f"{done}<i> / {most}</i>" if most else NOTHING}</b></div>'
        for name, done, most in tally(trained))
    return f'<div class="sum">{cells}</div>'


def _amount(value: float) -> str:
    return f"{value / 10000:.1f} 万" if value >= 10000 else f"{value:,.0f}"


def _sanity(trained: list[Training]) -> str:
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
        f'<span style="--c:{KIND_COLOR[kind]}"><i></i>{kind}<b>{_amount(value)}</b></span>' for kind, value in spent.items())
    rest = f"<span>{SANITY_LEFT}<b>{_amount(left)}</b></span>" if left >= 1 else ""
    return (
        f'<div class="sanity"><p>{SANITY}<b>{_amount(done)}</b>{rest}</p>'
        f'<div class="bar">{bar}{"<u></u>" if rest else ""}</div><div class="kinds">{kinds}</div></div>'
    )


def _kind(element: str, count: int, place: str) -> str:
    """一枚属性的徽章，写着有几位。"""
    icon = _img((ICONS / f"{ELEMENT_ICON[element]}.png").as_uri()) if element in ELEMENT_ICON else ""
    color = ELEMENT_COLOR.get(element, "#888888")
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
    return f'<div class="hive{" dense" if dense else ""}" style="--hex:{hexagon:.1f}px;height:{height:.0f}px">{"".join(drawn)}</div>'


def _lacks(one: Training) -> str:
    """一位干员还差什么：名字后面是材料折合多少理智，折合不出来的另起一行。"""
    left = sum(one.worth.left) if one.worth else 0.0
    price = f"<em>{PRICE.format(max(round(left, -2), 100))}</em>" if left >= 1 else ""
    missing = f"<small>{lacking(one.missing)}</small>" if one.missing else ""
    besides = f'<small class="more">{BESIDES}{lacking(one.besides)}</small>' if one.besides else ""
    return (
        f"<div>{_badge(one, 62, 6, name=False)}<section>"
        f"<p>{escape(one.char.charData.name)}<b>{percent(one.total)}</b>{price}</p>{missing}{besides}</section></div>"
    )


def _todo(trained: list[Training], filtered: bool) -> str:
    """最接近练满的几位。写了筛选词就是要看这几位，练得再少也列。"""
    unfinished = [one for one in trained if not one.done]
    if near := [one for one in unfinished if filtered or one.total >= WORTH][:CLOSEST]:
        title, *said = filter(None, ("" if filtered else NEARLY, LACKING, PRICED if near[0].worth else ""))
        return f'<h3>{title}<small>{"，".join(said)}</small></h3><div class="todo">{"".join(map(_lacks, near))}</div>'
    return f"<h3>干员<small>{ALL_DONE}</small></h3>" if trained and not unfinished else ""


def training_html(card: EndfieldCard, trained: list[Training], summary: str) -> str:
    """trained 练得好的在前；summary 是筛选词，没筛时是空的。"""
    sanity = _sanity(trained)
    rules = "".join(f'<p class="rule">{rule}</p>' for rule in (RULE, SANITY_RULE if sanity else "") if rule)
    body = (
        f'<style>{CSS}</style>{_head(card, summary)}<div class="top">{_whole(trained)}{_sums(trained)}</div>{sanity}'
        f'<h3>全部干员<small>{LEGEND}</small></h3>{_hive(trained)}{_todo(trained, bool(summary))}{rules}'
    )
    return _page(body, "", _taken_at(card))
