"""/zmd开盒 养成统计 的图：一位干员一枚六角徽章，六条边是六样，练到多少亮多少，满了的更粗更亮；六样全满的换成一圈白刃。

最上面的大徽章是整个账号，旁边是几个总数，底下的理智条是材料折合多少理智；再下面是全部干员按属性拼成的蜂巢，和最接近练满的几位还差什么。
"""

from __future__ import annotations

import math
from html import escape

from plugins import endfield_wiki as wiki
from plugins.endfield_wiki.facts import Limits, limits, words
from plugins.open_box import NOTHING, SANITY, TRAINING, amount, average, lacking, lacking_title, percent, price
from plugins.skland.schemas.ef_card import EndfieldCard

from .page import PLAIN_COLOR, _img, element_icon, hero, page_html, taken_at, title
from .query import ELEMENTS
from .sanity import KINDS
from .training import ATTRIBUTES, Parts, Training, digits, mean_parts, tally

EDGES = ("等级", "技能", "专精", "天赋", "武器", "基质")  # 从右上那条边起顺时针
KIND_COLOR = dict(zip(KINDS, ("#e4dc5c", "#f0a92e", "#d9702c", "#f4f4f4", "#b5b5b5", "#7d7d7d"), strict=True))
CLOSEST = 12
WORTH = 0.6  # 练到这么多才列出还差什么：刚开始练的样样都差，说不出重点
ALL_DONE = "全部练满了"
LEGEND = "练满的边又粗又亮，没满的又细又暗；六条全满就扣成一圈白边"
# 空着的几处写游戏现在的上限和叫法
RULES = (
    "天赋不算基建的；基质最高 {etching}，潜能加的不算",
    "精锻不算进练度，单独统计六星的；装备上的{abilities}只看干员的主、副能力",
)
SANITY_LEFT = "全部练满还差"
SANITY_RULE = SANITY + "：材料都按刷本算，白送的也算；基质按平均要喂几个算；装备和刷不到的{crown}不算"

WALL = 940  # 蜂巢的宽，两边各留 6
PER_ROW, ROWS = 8, 6  # 一行几格；这么排超过几行就换成一行 DENSE 格
DENSE = 10  # 不再往小缩：手机上要认得出是谁，再多就让图长一点
HEX = 0.94  # 徽章占格子多宽：小一圈，边才分得清是谁的
RING = 0.081  # 边的粗细占徽章多宽
THIN = 0.55  # 没满的边只有这么粗

# 练满的：六条边变成六片白刃，每片的头压住下一片的尾，扣成一圈，像游戏里潜能满了的那颗星；外面白，里面嵌一条属性色。
# 照游戏里平涂，不发光也不反光。数都画在宽 100、高 115.47 的格子里，正中是 (50, 57.74)
EDGE, BLADE, INLAY = 99.2, 7.8, 2.6  # 右边那片的外沿在哪；刀刃多粗，其中靠里的多粗是属性色
TAIL, HEAD, SLANT = -30, 34.6, 8.4  # 尾和头离这条边正中多远（边的一半是 28.9），头上斜切多长
TILT = 0.02  # 头比尾往外撇一点，才压在下一片外面
WHITES = ("#eceff3", "#dde1e7", "#e4e8ed", "#f3f5f8", "#fff", "#fafbfc")  # 每片一个颜色，从右边那片起顺时针；光从左上来
PALE = "#b9c8dc"  # 灰的属性（物理）嵌在白刃里像没亮，换成这个


def _blade(start: float, lead: float, thick: float = BLADE) -> str:
    """右边那片从 start 到头的四个角，从内沿往外画 thick 这么粗；lead 是尾上外沿比内沿晚起多少。"""
    inner, share = EDGE - BLADE, thick / BLADE
    ends = ((start, 0), (start + lead * share, thick), (HEAD - SLANT * (1 - share), thick), (HEAD - SLANT, 0))
    return " ".join(f"{inner + out + along * TILT:.2f},{57.74 + along:.2f}" for along, out in ends)


def _blades() -> str:
    """一整圈刀刃，一页里只写一次，练满的徽章都引用它；嵌的那条跟着徽章的 color。"""
    turns = [f'transform="rotate({60 * n} 50 57.74)"' for n in range(6)]
    seam = "".join(f'<polygon points="{_blade(TAIL, 3)}" {turn}/>' for turn in turns)
    blades = "".join(
        f'<g {turn}><polygon points="{_blade(start, lead)}" fill="{white}"/><polygon points="{_blade(start, lead, INLAY)}" fill="currentColor"/>'
        f'<polygon points="{_blade(start, lead)}" fill="url(#under)"/></g>'
        for start, lead in ((TAIL, 3), (6, 0))  # 前半段再盖一遍，才能首尾相压
        for turn, white in zip(turns, WHITES, strict=True))
    return (
        '<svg width="0" height="0"><linearGradient id="under" gradientUnits="userSpaceOnUse" x1="0" x2="0" y1="32.7" y2="41">'  # 尾上压着的影子
        '<stop stop-color="#10131c" stop-opacity=".62"/><stop offset=".4" stop-color="#10131c" stop-opacity=".32"/>'
        '<stop offset="1" stop-color="#10131c" stop-opacity="0"/></linearGradient>'
        '<g id="blades"><g fill="none" stroke="#0b0c0e" stroke-linejoin="round" transform="translate(.3 .7)">'  # 一圈深色的缝，和旁边的隔开
        f'<g stroke-width="3.4" stroke-opacity=".55">{seam}</g><g stroke-width="1.6" stroke-opacity=".9">{seam}</g></g>{blades}</g></svg>'
    )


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

.hive { position: relative; margin-top: 9px; background: var(--ef-panel); }
.hx { position: absolute; width: var(--hex); height: calc(var(--hex) * 1.1547); }
.hx > img { position: absolute; inset: 12% 6% auto; width: 88%;  /* 裁成的六角形比徽章小一圈，不伸到边外 */
  clip-path: polygon(50% -12%, 103.5% 19%, 103.5% 81%, 50% 112%, -3.5% 81%, -3.5% 19%); }
.hx > .ph, .hx > i { position: absolute; inset: 4px;
  clip-path: polygon(50% 0, 100% 25%, 100% 75%, 50% 100%, 0 75%, 0 25%); }
.hx > .ph { background: var(--ef-chip); }
.hx svg { position: absolute; inset: 0; }
/* 练满的：人像大一圈，脚下亮起属性色，刀刃扣在上面 */
.hx.full { color: var(--k); }
.hx.full > i { inset: 0; clip-path: polygon(50% 6.5%, 93.5% 28.25%, 93.5% 71.75%, 50% 93.5%, 6.5% 71.75%, 6.5% 28.25%);
  background: radial-gradient(78% 50% at 50% 103%, color-mix(in srgb, var(--k), #fff 25%), var(--k) 34%, color-mix(in srgb, var(--k), #15161a 55%) 62%, #26282d 92%); }
.hx.full > i > * { position: absolute; left: 1%; top: 7%; width: 98%; mask: radial-gradient(60% 50% at 50% 42%, #000 76%, transparent); }
.hx.full > svg { left: -10%; top: -8.66%; width: 120%; height: 117.32%; }
.hx.kind > i { background: var(--k); }
.hx.kind img { inset: 19% 29% auto; width: 42%; clip-path: none; }
.hx.kind b { position: absolute; left: 0; right: 0; bottom: 21%; text-align: center; font-size: 23px; line-height: 27px; color: #151515; white-space: nowrap; }
.hx.kind b i { margin-left: 5px; font: 700 25px var(--ef-num); }
.dense .hx.kind b { font-size: 20px; line-height: 23px; }
.dense .hx.kind b i { font-size: 22px; }

.todo { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1px; background: var(--ef-line); border: 1px solid var(--ef-line);
  border-top: 3px solid var(--ef-chip); }
.todo div { display: flex; align-items: center; gap: 12px; padding: 7px 12px; background: var(--ef-panel); }
.todo .hx { position: relative; flex: none; width: 62px; height: 71.6px; }
.todo section { flex: 1; min-width: 0; }
.todo p { display: flex; align-items: baseline; font-size: 27px; line-height: 32px; font-weight: 900; }
.todo p b { margin-left: 9px; font: 700 25px var(--ef-num); color: var(--ef-sub); }
.todo p em { margin-left: auto; font: 700 23px/28px var(--ef-num); font-style: normal; color: var(--ef-yellow); white-space: nowrap; }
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


def _color(element: str) -> str:
    """属性的颜色，和图标自带的底色一样。"""
    return (((wiki._index() or {}).get("elements") or {}).get(element) or {}).get("color") or PLAIN_COLOR


def _badge(one: Training, width: float, thick: float, place: str = "") -> str:
    """一位干员的徽章，只有头像，不写名字；六条边都亮了的，边合成一圈刀刃。"""
    picture = _img(one.avatar)
    if one.full:
        color = _color(one.char.charData.property.value)
        inlay = PALE if color[1:3] == color[3:5] == color[5:7] else color
        return (f'<div class="hx full" style="{place};--k:{inlay}"><i>{picture}</i>'
                '<svg viewBox="-10 -10 120 135.47"><use href="#blades"/></svg></div>')
    size = f'<svg width="{width:.1f}" height="{width * 2 / math.sqrt(3):.1f}">'
    return f'<div class="hx" style="{place}">{picture}{size}{_ring(one.parts, width, thick)}</svg></div>'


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


def _sums(trained: list[Training], most: Limits) -> str:
    cells = "".join(
        f'<div><small>{name}</small><b>{f"{done}<i> / {most}</i>" if most else NOTHING}</b></div>'
        for name, done, most in tally(trained, most))
    return f'<div class="sum">{cells}</div>'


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
        f'<span style="--c:{KIND_COLOR[kind]}"><i></i>{kind}<b>{amount(value)}</b></span>' for kind, value in spent.items())
    rest = f"<span>{SANITY_LEFT}<b>{amount(left)}</b></span>" if left >= 1 else ""
    return (
        f'<div class="sanity"><p>{SANITY}<b>{amount(done)}</b>{rest}</p>'
        f'<div class="bar">{bar}{"<u></u>" if rest else ""}</div><div class="kinds">{kinds}</div></div>'
    )


def _kind(element: str, count: int, place: str) -> str:
    """一枚属性的徽章，写着有几位。"""
    icon, said = element_icon(element, wiki._index() or {}), f"<b>{escape(element)}<i>{count}</i></b>"
    return f'<div class="hx kind" style="{place};--k:{_color(element)}"><i></i>{icon}{said}</div>'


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
    return f'<div class="hive{" dense" if dense else ""}" style="--hex:{hexagon:.1f}px;height:{height:.0f}px">{_blades()}{"".join(drawn)}</div>'


def _lacks(one: Training) -> str:
    """一位干员还差什么：名字后面是折合多少理智；精锻不算练度，另起一行单独写。"""
    left = price(sum(one.worth.left)) if one.worth else ""
    left = f"<em>{left}</em>" if left else ""
    missing = f"<small>{lacking(one.missing)}</small>" if one.missing else ""
    apart = f'<small class="more">{lacking(one.apart)}</small>' if one.apart else ""
    return (
        f"<div>{_badge(one, 62, 6)}<section>"
        f"<p>{escape(one.char.charData.name)}<b>{percent(one.total)}</b>{left}</p>{missing}{apart}</section></div>"
    )


def _todo(trained: list[Training], filtered: bool) -> str:
    """最接近练满的几位。写了筛选词就是要看这几位，练得再少、只剩精锻的也列。"""
    unfinished = [one for one in trained if not one.full or filtered and one.apart]
    if near := [one for one in unfinished if filtered or one.total >= WORTH][:CLOSEST]:
        heading = title("In Progress", *lacking_title(filtered, near[0].worth is not None))
        return f'{heading}<div class="todo">{"".join(map(_lacks, near))}</div>'
    return title("Operators", "干员", ALL_DONE) if trained and not unfinished else ""


def _rules(most: Limits, said: dict[str, str], priced: bool) -> list[str]:
    """最下面的几句说明。"""
    facts = {"etching": digits(most.etching), "abilities": "、".join(said[name] for name in ATTRIBUTES.values()), "crown": said["存续的痕迹"]}
    return [rule.format(**facts) for rule in (*RULES, *([SANITY_RULE] if priced else []))]


def training_html(card: EndfieldCard, trained: list[Training], summary: str) -> str:
    """trained 练得好的在前；summary 是筛选词，没筛时是空的。"""
    sanity, index = _sanity(trained), wiki._index()
    most, said = limits(index), words(index)
    rules = "".join(f'<p class="rule">{escape(rule)}</p>' for rule in _rules(most, said, bool(sanity)))
    head = hero(card.base, f'{escape(said["权限等阶"])}<strong>{card.base.level}</strong>', TRAINING, summary)
    body = (
        f'<style>{CSS}</style>{head}<div class="top">{_whole(trained)}{_sums(trained, most)}</div>{sanity}'
        f'{title("All Operators", "全部干员", LEGEND)}{_hive(trained)}{_todo(trained, bool(summary))}{rules}'
    )
    return page_html(body, "", taken_at(card))
