"""/mrfz开盒 养成统计 的图：每个职业一层舱室，每位干员一扇门，练得越好门开得越大，练满的有镀层。

上面是各星级练成了几个，下面是最接近练满的几位还差什么。写了筛选词时画选出来的干员，没写时画六星。
"""

from __future__ import annotations

import math
import time
from html import escape

from plugins import ark_theme
from plugins.ark_tables import gacha_table_data, numeral
from plugins.open_box import BESIDES, NOTHING, SANITY, TRAINING, amount, lacking, lacking_title, percent, price
from plugins.skland.schemas.ark_card import ArkCard

from .sanity import KINDS, SUPPLEMENTS
from .tiles import PROFESSION_ICON, _avatar, _half_body, _img, foot, profession_icon
from .training import Training, closest, limits, shown, table

STAR_TITLE = "{}星"
OPERATORS = "干员"
LEGEND = "练得越好门开得越大，练满的有镀层"
FINISHED = "练满 {} 位，练得越好门开得越大"
RULE = "练满＝满级、技能 {} 级、两个技能专{}、一个{}级模组（特限的不算）；职业下面是精英{}几位、一共几位"
WHOLE = "全部干员"
SANITY_LEFT = "全部练满还差"
SANITY_RULE = f"{SANITY}是材料的价钱，不是要花的理智：都按刷常驻关卡算，基建产的、活动送的也算"
EXCLUDED = "不算的：{}没有关卡给"
FREE = "{}靠集成战略练，不用材料"
FREE_FALLBACK = ("电弧", "机械师")
SOURCE = "森空岛、企鹅物流"
KIND_COLOR = dict(zip(KINDS, ("#1fa3e6", "#7fd0f7", "#e8e8ea", "#8d9099", "#5d6069"), strict=True))
ALL_DONE = "全部练满了"

WIDTH = 1000
SIGN = 104  # 职业牌的宽
GAP = 4  # 两扇门之间
ROOM = 844  # 一层舱室给门留的宽
HALF_ROOM = 358  # 干员少的时候两个职业并排，各自给门留的宽
DOORS = (104, 98, 92, 86, 80, 74, 68)  # 全开的门有多宽，挑放得下的最大的
HALF_DOORS = (98, 92, 86, 80)
LINES = 13  # 全部舱室一共最多排几行，超过就换小一号的门
SMALLEST_OPEN, OPENING = 0.34, 0.6  # 精英二的门至少开这么大，练得越好再多开一点；全开的只有练满的
CLOSED = (10, 34)  # 没精英二的门只开一条缝，最窄和最宽
LETTER = 0.56  # 一个字母大约占半个汉字

GOLD = ("conic-gradient(from 215deg, #8f5f06, #ffd84a 9%, #fffbe2 14%, #ffcf24 22%, #b27a08 33%, #ffe27a 42%, #fffdf0 50%, "
        "#ffd12e 58%, #a56d05 69%, #ffdc5c 80%, #fff6c4 87%, #d79a10 94%, #8f5f06)")

CSS = """
body { width: %(width)dpx; padding: 18px; }
img { display: block; object-fit: contain; }
.ph { background: var(--ak-panel-2); }
.ak-head { display: flex; align-items: center; gap: 17px; padding: 14px 22px 24px 30px; }
.ak-head .me { flex: none; width: 88px; height: 88px; border: 1px solid var(--ak-line-2); }
.ak-head .me img, .ak-head .me .ph { width: 86px; height: 86px; }
.ak-head h1 { margin: 0; font-size: 37px; line-height: 44px; overflow-wrap: anywhere; }
.ak-head p { display: flex; flex-wrap: wrap; column-gap: 18px; margin-top: 5px; font-size: 21px; line-height: 30px; }
.ak-head p b { font: 600 27px var(--ak-num); color: #fff; }
.ak-head p em { padding: 0 9px; font-style: normal; background: var(--ak-blue); color: #fff; }
.ak-head .side { margin-left: auto; text-align: right; }
.ak-head .side small { display: block; font: 600 21px/26px var(--ak-num); letter-spacing: 3px; color: var(--ak-blue); }
.ak-head .side b { font: 700 40px/44px var(--ak-num); letter-spacing: 1px; color: #fff; }

h3 { display: flex; align-items: center; gap: 11px; margin: 15px 0 9px; font-size: 28px; line-height: 32px; color: #fff; }
h3:before { content: ""; width: 6px; height: 24px; background: var(--ak-blue); }
h3 b { font: 700 32px/32px var(--ak-num); }
h3 small { margin-left: auto; font-size: 21px; font-weight: 400; color: var(--ak-sub); }

.ship { display: grid; gap: 5px; }
.ship.pairs { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
.deck { display: flex; border: 1px solid var(--ak-line); background: #111113; }
.sign { flex: none; width: %(sign)dpx; display: grid; align-content: center; justify-items: center; color: #fff;
  background: linear-gradient(90deg, #1f5f82, #17455e); }
.sign img { width: 44px; height: 44px; }
.sign span { font-size: 22px; line-height: 29px; }
.sign b { font: 700 27px/28px var(--ak-num); }
.sign i { font-style: normal; font-size: 19px; color: #a7cfe4; }
.doors { display: grid; align-content: center; gap: 6px; padding: 6px 7px; }
.line { display: flex; gap: %(gap)dpx; }

/* 门：对角切掉两个角。立绘按同一个大小放在正中，门开得越大看到的越多 */
.door { position: relative; flex: none; height: 126px; overflow: hidden; background: linear-gradient(#3a3a41, #18181b);
  clip-path: polygon(0 0, calc(100%% - 8px) 0, 100%% 8px, 100%% 100%%, 8px 100%%, 0 calc(100%% - 8px)); }
.door img, .door .ph { position: absolute; left: 50%%; top: -33px; width: 122px; height: 244px; transform: translateX(-50%%); object-fit: cover; }
.door.shut img { filter: grayscale(1) brightness(.4); }
.door b { position: absolute; left: 0; right: 0; bottom: 9px; padding: 16px 0 2px; text-align: center; font-size: 17px; line-height: 19px;
  color: #fff; white-space: nowrap; text-shadow: 0 0 3px #000, 0 0 3px #000; background: linear-gradient(transparent, rgba(8,8,10,.86) 60%%); }
.door b.small { font-size: 15px; line-height: 17px; }
.door u { position: absolute; left: 0; right: 0; bottom: 0; height: 9px; background: linear-gradient(90deg, var(--ak-blue) var(--w), #46474c var(--w)); }
.door.full { background: %(gold)s; }
.door.full > i { position: absolute; inset: 4px; overflow: hidden; background: linear-gradient(#4b3a14, #1a1408);
  clip-path: polygon(0 0, calc(100%% - 6px) 0, 100%% 6px, 100%% 100%%, 6px 100%%, 0 calc(100%% - 6px)); }
.door.full > i img, .door.full > i .ph { top: -37px; }
.door.full > i:after { content: ""; position: absolute; inset: 0;
  background: linear-gradient(118deg, rgba(255,226,110,.16), transparent 33%%, rgba(255,255,255,.42) 41%%, transparent 49%%); }
.door.full b { bottom: 0; padding-bottom: 5px; color: #ffe27a; background: linear-gradient(transparent, rgba(40,26,0,.9) 62%%); }
.mixed .door:after { content: ""; position: absolute; left: 0; right: 0; top: 0; height: 4px; background: var(--c); }

.sanity { margin-top: 10px; padding: 12px 18px 13px; background: var(--ak-panel); border: 1px solid var(--ak-line); color: var(--ak-sub); }
.sanity p { display: flex; align-items: baseline; gap: 11px; font-size: 21px; line-height: 38px; }
.sanity p b { font: 700 42px/38px var(--ak-num); color: #fff; }
.sanity p span { margin-left: auto; }
.sanity p span b { margin-left: 8px; font-size: 30px; }
.sanity .bar { display: flex; gap: 3px; height: 24px; margin: 8px 0; }
.sanity .bar i { flex: var(--v) 1 0; background: var(--c); }
.sanity .kinds { display: flex; gap: 26px; font-size: 20px; line-height: 26px; white-space: nowrap; }
.sanity .kinds i { display: inline-block; width: 13px; height: 13px; margin-right: 8px; background: var(--c); }
.sanity .kinds b { margin-left: 6px; font: 600 22px/26px var(--ak-num); color: #fff; }

.near { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px; }
.op { position: relative; min-height: 72px; padding: 6px 13px 10px 138px; overflow: hidden; background: #1f1f22;
  clip-path: polygon(0 0, calc(100%% - 10px) 0, 100%% 10px, 100%% 100%%, 10px 100%%, 0 calc(100%% - 10px)); }
.op > img, .op > .ph { position: absolute; left: 0; top: -62px; width: 130px; height: 260px; object-fit: cover;
  -webkit-mask-image: linear-gradient(90deg, #000 62%%, transparent 99%%); }
.op p { display: flex; align-items: baseline; gap: 9px; font-size: 26px; line-height: 32px; font-weight: 900; color: #fff; white-space: nowrap; }
.op p b { font: 700 24px/32px var(--ak-num); color: var(--ak-sub); }
.op p em { margin-left: auto; font: 600 21px/28px var(--ak-num); color: #9fd6f3; }
.op small { display: block; font-size: 20px; line-height: 25px; color: #cfb256; }
.op small span { white-space: nowrap; }
.op small.more { color: var(--ak-faint); }
.op u { position: absolute; left: 0; bottom: 0; width: var(--w); height: 4px; background: var(--ak-blue); }

table { width: 100%%; margin-top: 10px; border-collapse: collapse; background: var(--ak-panel); border: 1px solid var(--ak-line); }
th { padding: 7px 6px 5px; font-size: 20px; font-weight: 400; color: var(--ak-sub); border-bottom: 1px solid var(--ak-line-2); }
td { padding: 4px 6px; text-align: center; font: 700 28px/34px var(--ak-num); color: #fff; border-top: 1px solid var(--ak-line); }
td i { font-style: normal; font-weight: 600; font-size: 19px; color: var(--ak-faint); }
td:first-child { border-left: 6px solid var(--c); color: var(--c); }
.rule { margin-top: 10px; font-size: 20px; color: var(--ak-faint); }
.rule + .rule { margin-top: 1px; }
.ak-foot { font-size: 19px; }
""" % {"width": WIDTH, "sign": SIGN, "gap": GAP, "gold": GOLD}


def _of(done: int, possible: int) -> str:
    return f"{done}<i> / {possible}</i>" if possible else NOTHING


def _picture(one: Training) -> str:
    character = one.card.character
    return _img(_half_body(character.charId, character.skinId, character.evolvePhase))


def _head(card: ArkCard, summary: str) -> str:
    status = card.status
    chosen = f"<em>{escape(summary)}</em>" if summary else ""
    return (
        f'<div class="ak-head"><div class="me">{_img(_avatar(status.avatar.id) or status.avatar.url)}</div>'
        f"<div><h1>{escape(status.name)}</h1>"
        f"<p><em>{TRAINING}</em>{chosen}<span>等级 <b>{status.level}</b></span></p></div>"
        f'<div class="side"><small>UID</small><b>{escape(status.uid)}</b></div></div>'
    )


# ── 舱室 ───────────────────────────────────────────────────────

def _shut(one: Training) -> bool:
    return bool(one.missing) and not one.elite


def _lines(members: list[Training], full: int, room: int) -> list[list[tuple[Training, float]]]:
    """一个职业的门排成几行：（干员，门的宽）。开着的先排，没精英二的平分最后一行剩下的地方。"""
    lines, used = [[]], 0.0
    for one in members:
        if _shut(one):
            continue
        width = full * (SMALLEST_OPEN + OPENING * one.total) if one.missing else full
        if used + width > room:
            lines.append([])
            used = 0.0
        lines[-1].append((one, width))
        used += width + GAP
    if shut := [one for one in members if _shut(one)]:
        narrowest, widest = CLOSED
        if (room - used + GAP) / len(shut) - GAP < narrowest:
            lines.append([])
            used = 0.0
        per_line = int((room + GAP) / (narrowest + GAP))
        width = min((room - used + GAP) / min(len(shut), per_line) - GAP, widest)
        lines[-1] += [(one, width) for one in shut[:per_line]]
        lines += [[(one, width) for one in shut[n:n + per_line]] for n in range(per_line, len(shut), per_line)]
    return lines


def _name(name: str, width: float) -> str:
    """门上的名字：一行放不下就小一号，再放不下就拆成两行，还放不下就不写。荒芜拉普兰德这样的从拉普兰德前面拆。"""
    def fits(text: str, size: int) -> bool:
        return sum(1 if ord(letter) > 0xFF else LETTER for letter in text) * size <= width

    if fits(name, 17):
        return f"<b>{escape(name)}</b>"
    if fits(name, 15):
        return f'<b class="small">{escape(name)}</b>'
    known = gacha_table_data.operator_catalog.names
    whole = (n for n in range(1, len(name)) if name[n:] in known)
    cut = next(whole, 0) or name.find("·") + 1 or math.ceil(len(name) / 2)
    first, second = name[:cut], name[cut:]
    return f'<b class="small">{escape(first)}<br>{escape(second)}</b>' if fits(first, 15) and fits(second, 15) else ""


def _door(one: Training, width: float) -> str:
    style = f"width:{width:.1f}px;--c:{ark_theme.rarity_color(one.stars)}"
    if _shut(one):
        return f'<div class="door shut" style="{style}">{_picture(one)}</div>'
    name = _name(one.card.entry.name, width)
    if not one.missing:
        return f'<div class="door full" style="{style}"><i>{_picture(one)}</i>{name}</div>'
    return f'<div class="door" style="{style};--w:{one.total * 100:.0f}%">{_picture(one)}{name}<u></u></div>'


def _deck(profession: str, members: list[Training], full: int, room: int) -> str:
    job = members[0].card.entry.profession_id.lower() or PROFESSION_ICON.get(profession, "")
    icon = _img(profession_icon(job))
    counts = f"{sum(one.elite for one in members)}<i>/{len(members)}</i>"
    lines = "".join(
        f'<div class="line">{"".join(_door(one, width) for one, width in line)}</div>' for line in _lines(members, full, room))
    return (
        f'<div class="deck"><div class="sign">{icon}<span>{escape(profession)}</span><b>{counts}</b></div>'
        f'<div class="doors">{lines}</div></div>'
    )


def _ship(members: list[Training]) -> str:
    """每个职业一层。干员少、每个职业一行就放得下时，两个职业并排。"""
    decks: dict[str, list[Training]] = {profession: [] for profession in PROFESSION_ICON}
    for one in members:
        decks.setdefault(one.card.entry.profession, []).append(one)
    decks = {profession: held for profession, held in decks.items() if held}

    def lines(full: int, room: int) -> list[int]:
        return [len(_lines(held, full, room)) for held in decks.values()]

    room, full = HALF_ROOM, next((width for width in HALF_DOORS if max(lines(width, HALF_ROOM), default=0) == 1), 0)
    if not full or len(decks) == 1:
        room, full = ROOM, next((width for width in DOORS if sum(lines(width, ROOM)) <= LINES), DOORS[-1])
    mixed = len({one.stars for one in members}) > 1  # 几种星级都有时，门上面一条线是星级的颜色
    css = " ".join(filter(None, ("ship", "pairs" if room == HALF_ROOM else "", "mixed" if mixed else "")))
    return f'<div class="{css}">{"".join(_deck(name, held, full, room) for name, held in decks.items())}</div>'


# ── 下面的两块 ─────────────────────────────────────────────────

def _tile(one: Training) -> str:
    """一位还没练满的：名字后面是材料折合多少理智，折合不出来的另起一行。"""
    left = price(one.worth.alone) if one.worth else ""
    left = f"<em>{left}</em>" if left else ""
    names = one.limits.costs.get("supplements", SUPPLEMENTS).values()
    besides = [f"{escape(name.removeprefix('数据'))} {count}" for name, count in
               zip(names, one.worth.supplements, strict=True) if count] if one.worth else []
    more = f'<small class="more">{BESIDES}{lacking(besides)}</small>' if besides else ""
    return (
        f'<div class="op">{_picture(one)}<p>{escape(one.card.entry.name)}<b>{percent(one.total)}</b>{left}</p>'
        f'<small>{lacking(one.missing)}</small>{more}<u style="--w:{one.total * 100:.0f}%"></u></div>'
    )


def _closest(members: list[Training], filtered: bool) -> str:
    if near := closest(members, filtered):
        name, note = lacking_title(filtered, any(one.worth for one in near))
        return f'<h3>{name}<small>{note}</small></h3><div class="near">{"".join(map(_tile, near))}</div>'
    return f"<h3>{ALL_DONE}</h3>" if members and not any(one.missing for one in members) else ""


def _rarities(trained: list[Training]) -> str:
    rows = []
    for stars, counted in table(trained).items():
        cells = "".join(f"<td>{_of(*counts)}</td>" for _, *counts in counted)
        rows.append(f'<tr style="--c:{ark_theme.rarity_color(stars)}"><td>{stars}★</td>{cells}</tr>')
    if not rows:
        return ""
    names = "".join(f"<th>{name}</th>" for name, _, _ in counted)
    return f'<table><tr><th></th>{names}</tr>{"".join(rows)}</table>'


def _sanity(trained: list[Training], members: list[Training], filtered: bool) -> str:
    """理智条：全部干员的材料折合多少理智、各样占多少，图上画着的这些离练满还差多少。资料库里没有价钱时不画。"""
    worths = [one.worth for one in trained if one.worth]
    if not worths:
        return ""
    spent = dict(zip(KINDS, map(sum, zip(*(worth.spent for worth in worths))), strict=True))
    left = sum(sum(one.worth.left) for one in members if one.worth)
    top = trained[0].limits.top
    whose = "" if filtered or any(one.stars != top for one in members) else STAR_TITLE.format(numeral(top))
    rest = f"<span>{whose}{SANITY_LEFT}<b>{amount(left)}</b></span>" if left >= 1 else ""
    bar = "".join(f'<i style="--v:{value:.0f};--c:{KIND_COLOR[kind]}"></i>' for kind, value in spent.items() if value)
    kinds = "".join(f'<span style="--c:{KIND_COLOR[kind]}"><i></i>{kind}<b>{amount(value)}</b></span>' for kind, value in spent.items())
    return (
        f'<div class="sanity"><p>{"" if filtered else WHOLE}{SANITY}<b>{amount(sum(spent.values()))}</b>{rest}</p>'
        f'<div class="bar">{bar}</div><div class="kinds">{kinds}</div></div>'
    )


def training_html(card: ArkCard, trained: list[Training], summary: str) -> str:
    """trained 练得好的在前；summary 是筛选词，没筛时是空的。"""
    filtered = bool(summary)
    members = shown(trained, filtered)
    caps = trained[0].limits if trained else limits()
    title = STAR_TITLE.format(numeral(caps.top)) if all(one.stars == caps.top for one in members) else OPERATORS
    finished = sum(not one.missing for one in members)
    legend = FINISHED.format(finished) if finished else LEGEND
    sanity = _sanity(trained, members, filtered)
    notes = [RULE.format(caps.skill, numeral(caps.mastery), numeral(caps.module), numeral(caps.elite))]
    if sanity:
        notes.append(SANITY_RULE)
        skipped = []
        materials = [name for key, name in caps.costs.get("supplements", SUPPLEMENTS).items() if key in SUPPLEMENTS]
        if materials:
            skipped.append(EXCLUDED.format("、".join(materials).replace("、数据", "、")))
        if names := caps.costs.get("free", FREE_FALLBACK):
            skipped.append(FREE.format("、".join(names)))
        if skipped:
            notes.append("；".join(skipped))
    rules = "".join(f'<p class="rule">{escape(rule)}</p>' for rule in notes)
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{CSS}</style></head><body class="ak">'
        f"{_head(card, summary)}{_rarities(trained)}{sanity}<h3>{title}<b>{len(members)}</b><small>{legend}</small></h3>"
        f'{_ship(members)}{_closest(members, filtered)}{rules}{foot(time.time(), SOURCE)}</body></html>'
    )
