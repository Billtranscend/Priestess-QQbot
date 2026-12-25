"""/mrfz开盒 养成统计 的图：几个总数，一张雷达图，各职业和各星级练了几位，和最接近练满的几位还差什么。"""

from __future__ import annotations

import time
from collections import Counter
from html import escape

from plugins import ark_theme
from plugins.open_box import TRAINING
from plugins.radar import NOTHING, Axis, average, lacking, percent, radar
from plugins.skland.schemas.ark_card import ArkCard

from .tiles import PROFESSION_ICON, _avatar, _img, _res, foot
from .training import Training, main_team, table, tally

WIDTH = 1000
AXES = (("等级", "level"), ("技能", "skill"), ("专精", "mastery"), ("模组", "module"), ("信赖", "trust"))
RULE = "练度＝等级、技能、专精、模组的平均；专精看最好的两个技能，模组看最好的一个"
ALL_DONE = "六星全部练满了"

CSS = """
body { width: %dpx; padding: 18px; }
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

.tot { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 9px; margin-top: 10px; }
.tot div { position: relative; padding: 8px 13px 9px; background: var(--ak-panel); border: 1px solid var(--ak-line); white-space: nowrap; }
.tot div:before { content: ""; position: absolute; left: -1px; top: -1px; width: 30px; height: 3px; background: var(--ak-blue); }
.tot small { display: block; font-size: 21px; line-height: 28px; color: var(--ak-sub); }
.tot b { font: 700 40px/42px var(--ak-num); color: #fff; }
.tot b i, .n i, td i { font-style: normal; font-weight: 600; font-size: .67em; color: var(--ak-faint); }

h3 { display: flex; align-items: center; gap: 11px; margin: 13px 0 9px; font-size: 28px; line-height: 32px; color: #fff; }
h3:before { content: ""; width: 6px; height: 24px; background: var(--ak-blue); }
h3 small { margin-left: auto; font-size: 21px; font-weight: 400; color: var(--ak-sub); }
.mid { display: grid; grid-template-columns: 548px minmax(0, 1fr); gap: 9px; }
.box { background: var(--ak-panel); border: 1px solid var(--ak-line); }
.radar { display: block; }
.radar .ring { fill: none; stroke: var(--ak-line-2); stroke-width: 1.5; }
.radar .a { fill: rgba(28,167,230,.30); stroke: var(--ak-blue); stroke-width: 3.5; stroke-linejoin: round; }
.radar .b { fill: none; stroke: var(--ak-yellow); stroke-width: 3; stroke-dasharray: 7 5; stroke-linejoin: round; }
.radar .dot { fill: #fff; stroke: var(--ak-blue); stroke-width: 3; }
.radar text { font: 700 24px var(--ak-num); fill: #fff; }
.radar .nm { font: 700 25px var(--ak-cjk); }
.radar .vb { fill: var(--ak-yellow); font-size: 21px; }
.key { display: flex; justify-content: center; gap: 26px; padding-bottom: 12px; font-size: 21px; color: var(--ak-sub); }
.key b { margin-left: 7px; font: 700 25px var(--ak-num); color: #fff; }
.key i { display: inline-block; width: 26px; height: 13px; margin-right: 7px; background: rgba(28,167,230,.4); border: 2px solid var(--ak-blue); }
.key i.b { height: 0; border: 0; border-top: 4px dashed var(--ak-yellow); vertical-align: 6px; background: none; }

.kinds { display: grid; }
.kinds p { display: flex; align-items: center; gap: 9px; padding: 0 14px; border-top: 1px solid var(--ak-line); font-size: 23px; color: #fff; }
.kinds p:first-child { border-top: 0; }
.kinds img { width: 30px; height: 30px; }
.n { margin-left: auto; font: 700 28px var(--ak-num); }
.kinds u { width: 150px; height: 9px; background: var(--ak-line); }
.kinds u:before { content: ""; display: block; width: var(--w); height: 100%%; background: var(--ak-blue); }

table { width: 100%%; border-collapse: collapse; margin-top: 9px; background: var(--ak-panel); border: 1px solid var(--ak-line); }
th { padding: 8px 6px 6px; font-size: 20px; font-weight: 400; color: var(--ak-sub); border-bottom: 1px solid var(--ak-line-2); }
td { padding: 5px 6px; text-align: center; font: 700 29px/36px var(--ak-num); color: #fff; border-top: 1px solid var(--ak-line); }
td:first-child { border-left: 6px solid var(--c); color: var(--c); }

.near { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 9px; }
.near .op { display: grid; grid-template-columns: 96px minmax(0, 1fr); gap: 12px; align-items: center; background: var(--ak-panel);
  border: 1px solid var(--ak-line); }
.near .pic { height: 96px; border-bottom: 4px solid var(--c); background: #121214; }
.near .pic img, .near .pic .ph { width: 96px; height: 92px; object-fit: cover; }
.near .nm { display: flex; align-items: center; gap: 8px; padding-right: 10px; font-size: 27px; line-height: 34px; font-weight: 900; color: #fff; }
.near .nm img { width: 25px; height: 25px; }
.near .nm b { margin-left: auto; font: 700 29px var(--ak-num); }
.near u { display: block; height: 6px; margin: 3px 10px 5px 0; background: var(--ak-line-2); }
.near u:before { content: ""; display: block; width: var(--w); height: 100%%; background: var(--ak-blue); }
.lack { padding-right: 10px; font-size: 20px; line-height: 25px; color: var(--ak-sub); } .lack span { white-space: nowrap; }
.rule { margin-top: 10px; font-size: 20px; color: var(--ak-faint); }
.ak-foot { font-size: 19px; }
""" % WIDTH


def _of(done: int, possible: int) -> str:
    return f"{done}<i> / {possible}</i>" if possible else NOTHING


def _head(card: ArkCard, summary: str) -> str:
    status = card.status
    chosen = f"<em>{escape(summary)}</em>" if summary else ""
    return (
        f'<div class="ak-head"><div class="me">{_img(_avatar(status.avatar.id) or status.avatar.url)}</div>'
        f"<div><h1>{escape(status.name)}</h1>"
        f"<p><em>{TRAINING}</em>{chosen}<span>等级 <b>{status.level}</b></span></p></div>"
        f'<div class="side"><small>UID</small><b>{escape(status.uid)}</b></div></div>'
    )


def _totals(trained: list[Training]) -> str:
    cells = "".join(f"<div><small>{name}</small><b>{_of(*counts)}</b></div>" for name, *counts in tally(trained))
    return f'<div class="tot">{cells}</div>'


def _radar(trained: list[Training]) -> str:
    six = [one for one in trained if one.stars == 6]
    main = main_team(trained)
    axes = [Axis(name, *(average(getattr(one, part) for one in group) for group in (main, six))) for name, part in AXES]
    keys = [
        f'<span><i class="{css}"></i>{name} {len(group)} 位<b>{percent(average(one.total for one in group))}</b></span>'
        for css, name, group in (("a", "主力", main), ("b", "六星", six)) if group
    ]
    return f'<div class="box">{radar(axes, radius=158, width=546)}<div class="key">{"".join(keys)}</div></div>'


def _professions(trained: list[Training]) -> str:
    held = Counter(one.card.entry.profession for one in trained if one.promotable)
    elite = Counter(one.card.entry.profession for one in trained if one.elite)
    rows = []
    for name, icon in PROFESSION_ICON.items():
        width = f"{elite[name] / held[name] * 100:.0f}%" if held[name] else "0"
        picture = _img(_res(f"profession/icon_profession_{icon}.png"))
        counts = f'<span class="n">{_of(elite[name], held[name])}</span>'
        rows.append(f'<p>{picture}{name}{counts}<u style="--w:{width}"></u></p>')
    return f'<div class="box kinds">{"".join(rows)}</div>'


def _rarities(trained: list[Training]) -> str:
    rows = []
    for stars, counted in table(trained).items():
        cells = "".join(f"<td>{_of(*counts)}</td>" for _, *counts in counted)
        rows.append(f'<tr style="--c:{ark_theme.RARITY_COLOR[stars]}"><td>{stars}★</td>{cells}</tr>')
    names = "".join(f"<th>{name}</th>" for name, _, _ in counted)
    return f'<table><tr><th></th>{names}</tr>{"".join(rows)}</table>'


def _tile(one: Training) -> str:
    entry, character = one.card.entry, one.card.character
    icon = _res(f"profession/icon_profession_{PROFESSION_ICON.get(entry.profession, '')}.png")
    return (
        f'<div class="op" style="--c:{ark_theme.RARITY_COLOR[one.stars]}">'
        f'<div class="pic">{_img(_avatar(character.charId, character.skinId))}</div><div>'
        f'<div class="nm">{_img(icon) if icon else ""}<span>{escape(entry.name)}</span><b>{percent(one.total)}</b></div>'
        f'<u style="--w:{one.total * 100:.0f}%"></u><div class="lack">{lacking(one.missing)}</div></div></div>'
    )


def _closest(trained: list[Training], near: list[Training]) -> str:
    if near:
        return f'<h3>最接近练满的六星<small>还差什么</small></h3><div class="near">{"".join(map(_tile, near))}</div>'
    six = [one for one in trained if one.stars == 6]
    return f"<h3>六星<small>{ALL_DONE}</small></h3>" if six and not any(one.missing for one in six) else ""


def training_html(card: ArkCard, trained: list[Training], near: list[Training], summary: str) -> str:
    """trained 练得好的在前，near 是最接近练满的几位；summary 是筛选词，没筛时是空的。"""
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{CSS}</style></head><body class="ak">'
        f'{_head(card, summary)}{_totals(trained)}<h3>养成进度<small>各职业精英二的干员</small></h3>'
        f'<div class="mid">{_radar(trained)}{_professions(trained)}</div>'
        f"{_rarities(trained)}{_closest(trained, near)}"
        f'<p class="rule">{RULE}</p>{foot(time.time())}</body></html>'
    )
