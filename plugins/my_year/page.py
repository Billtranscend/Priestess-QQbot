"""画「我的2026」：上面是立绘和年份，下面几个数、每个月来了谁、抽卡和打过什么、新时装、三件值得记的事。

两款游戏一个版式，颜色各用各的主题。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from html import escape
from types import ModuleType

from plugins import ark_theme, ef_theme
from plugins.endfield_roster.page import RARITY_COLOR as EF_RARITY

from .story import YEAR, Cloth, Figure, Moment, Newcomer, Panel, Story

WIDTH = 1000
QUALITY = 80  # 立绘的渐变再低就起块
SHOWN = 78  # 按月排的最多画几位，再多就从星级低的开始不画
PER_LINE = 13  # 一行几格
LONG_NAME = 22
SHORT_NAME = 7  # 进度条的名字都不超过这么长时，一行排三条
FEW_CLOTHES = 4  # 时装不超过这么多套时一格太宽，图铺满就只剩半张脸：图照原来的宽，旁边写字；多一套的高一点，不让字压到脸
WHEN = "谁在哪个月来的"
WARDROBE = "新时装"
MORE = "还有 {} 套"


@dataclass(frozen=True, slots=True)
class Look:
    """一款游戏的颜色。"""

    body: str
    theme: ModuleType
    stars: dict[int, str]
    variables: str


LOOKS = {
    "endfield": Look("ef", ef_theme, EF_RARITY, """--ink: var(--ef-ink); --sub: var(--ef-sub); --panel: var(--ef-panel); --line: var(--ef-line);
  --accent: var(--ef-yellow); --digits: var(--ef-yellow); --top: #121212; --glow: #3c3c36; --num: var(--ef-num); --cjk: var(--ef-cjk);
  --seat: linear-gradient(#3d3e45, #232327); --rail: var(--ef-chip); --strip: linear-gradient(90deg, #fffa00 90px, #29e6a5 90px 180px, #f31cf3 180px 270px, #4d4d4d 270px);"""),
    "arknights": Look("ak", ark_theme, ark_theme.RARITY_COLOR, """--ink: #fff; --sub: var(--ak-sub); --panel: var(--ak-panel); --line: var(--ak-line);
  --accent: var(--ak-blue); --digits: #fff; --top: #0e0f11; --glow: #1d4052; --num: var(--ak-num); --cjk: var(--ak-cjk);
  --seat: linear-gradient(#3d3e45, #232327); --rail: #3a3a3f; --strip: linear-gradient(90deg, var(--ak-blue) 0 34%, #3a3a3f 34%);"""),
}

CSS = """
body { width: %(width)dpx; padding-bottom: 22px; }
img { display: block; }
.top { position: relative; height: 432px; overflow: hidden; color: #f4f4f0; background: radial-gradient(circle at 74%% 42%%, var(--glow), #232427 46%%, var(--top) 74%%); }
.top .art { position: absolute; right: -46px; top: -76px; height: 710px; filter: drop-shadow(-12px 8px 0 color-mix(in srgb, var(--accent) 17%%, transparent));
  -webkit-mask-image: linear-gradient(90deg, transparent 3%%, #000 30%%); }
.top .fade { position: absolute; inset: 0; background: linear-gradient(90deg, var(--top) 26%%, transparent 60%%), linear-gradient(0deg, var(--top) 4%%, transparent 34%%); }
.top .year { position: absolute; left: 34px; top: 18px; font: 700 236px/.92 var(--num); letter-spacing: -6px; color: var(--digits); }
.top .who { position: absolute; left: 42px; top: 248px; width: 500px; text-shadow: 0 0 8px #000, 0 0 3px #000; }
.top h1 { font-size: 40px; line-height: 50px; font-weight: 900; overflow-wrap: anywhere; }
.top h1.long { font-size: 28px; line-height: 34px; }
.top p { margin-top: 8px; font-size: 22px; line-height: 34px; color: #c9c9c1; }
.top .side { position: absolute; right: 26px; bottom: 21px; text-align: right; font-size: 19px; line-height: 27px; color: #c9c9c1; text-shadow: 0 0 6px #000, 0 0 3px #000; }
.top .side b { display: block; font: 600 22px/27px var(--num); letter-spacing: 1px; color: #f4f4f0; }
.top .strip { position: absolute; left: 0; right: 0; bottom: 0; height: 8px; background: var(--strip); }
.in { padding: 0 24px; }
.sum { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; gap: 12px; margin-top: 18px; }
.sum div { padding: 12px 14px 9px; background: var(--panel); border: 1px solid var(--line); border-top: 4px solid var(--ink); white-space: nowrap; }
small { font-size: 18px; color: var(--sub); }
.sum small { display: block; }
.sum b, .figures b { font: 700 54px/60px var(--num); color: var(--ink); }
.sum i, .figures i { margin-left: 6px; font: 400 19px var(--cjk); color: var(--sub); }
h3 { display: flex; align-items: center; gap: 10px; margin: 20px 0 10px; font-size: 25px; line-height: 30px; font-weight: 900; color: var(--ink); }
h3:before { content: ""; width: 7px; height: 23px; background: var(--accent); }
h3 small { margin-left: auto; font-weight: 400; }
.road { display: grid; grid-template-columns: repeat(%(line)d, 64px); gap: 9px 7px; padding: 17px; background: var(--panel); border: 1px solid var(--line); }
.road > b { height: 64px; padding-right: 3px; text-align: right; font: 700 33px/62px var(--num); white-space: nowrap; color: var(--ink); border-bottom: 5px solid var(--ink); }
.road > b i { margin-left: 1px; font: 400 17px var(--cjk); color: var(--sub); }
.road > b.none { opacity: .3; border-color: transparent; }
.road > em { font: 600 25px/64px var(--num); text-align: center; color: var(--sub); }
.h { display: inline-block; flex: none; width: 64px; height: 64px; overflow: hidden; background: var(--seat); border-bottom: 5px solid var(--c); }
.h img { width: 100%%; }
.panels { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 12px; margin-top: 16px; }
.panel { padding: 13px 16px 15px; background: var(--panel); border: 1px solid var(--line); }
.panel h3 { margin: 0 0 9px; }
.figures { display: flex; justify-content: space-between; white-space: nowrap; }
.figures small { display: block; }
.figures b { font-size: 42px; line-height: 46px; }
.panel .crew { display: flex; justify-content: space-between; margin-top: 6px; }
.crew div { width: 64px; text-align: center; font-size: 17px; line-height: 25px; white-space: nowrap; color: var(--sub); }
.crew .h { display: block; }
.panel > small { display: block; margin-top: 11px; }
.bars { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 7px 16px; margin-top: 12px; }
.bars.short { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.bars div { padding-bottom: 5px; font-size: 17px; line-height: 22px; white-space: nowrap; overflow: hidden; color: var(--ink);
  background: linear-gradient(90deg, var(--accent) var(--w), var(--rail) var(--w)) 0 100%% / 100%% 3px no-repeat; }
.bars .idle { color: var(--sub); }
.clothes { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; gap: 8px; }
.clothes div { position: relative; height: 212px; overflow: hidden; background: var(--seat); border: 1px solid var(--line); }
.clothes img { width: 100%%; height: 100%%; object-fit: cover; object-position: top; }
.clothes b { position: absolute; left: 0; right: 0; bottom: 0; padding: 20px 2px 5px; text-align: center; font-size: 15px; line-height: 18px; font-weight: 400; color: #fff;
  background: linear-gradient(transparent, rgba(8,8,10,.88) 55%%); }
.clothes.tall div { height: 246px; }
.clothes.few div { display: flex; align-items: center; gap: 12px; }
.clothes.few img { flex: none; width: 112px; }
.clothes.few p { font-size: 17px; line-height: 25px; color: var(--sub); }
.clothes.few strong { display: block; margin-bottom: 5px; font-size: 20px; line-height: 26px; color: var(--ink); }
.moments { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; gap: 12px; margin-top: 16px; }
.moments > div { display: flex; align-items: center; gap: 12px; padding: 13px; background: var(--panel); border: 1px solid var(--line); }
.moments .h { width: 88px; height: 88px; }
.panel .moments { grid-auto-flow: row; grid-template-columns: minmax(calc(50%% - 4px), max-content) minmax(0, 1fr); gap: 13px 8px; }
.panel .moments > div { gap: 8px; padding: 0; border: 0; }
.panel .moments .h { width: 60px; height: 60px; }
.panel .moments small { font-size: 16px; }
.moments b { display: block; margin: 1px 0 3px; font-size: 26px; line-height: 32px; font-weight: 900; color: var(--ink); }
.moments p { font-size: 17px; line-height: 23px; color: var(--sub); white-space: nowrap; }
.panel .moments b { margin: 0; font-size: 21px; line-height: 27px; }
.panel .moments p { font-size: 15px; line-height: 21px; }
""" % {"width": WIDTH, "line": PER_LINE}


def _name(name: str) -> str:
    """名字太长就小一号，折成两行也不压到下面的字。一个汉字算两格。"""
    long = sum(2 if ord(letter) > 0xFF else 1 for letter in name) > LONG_NAME
    return f'<h1{' class="long"' if long else ""}>{escape(name)}</h1>'


def _head(one: Newcomer, look: Look) -> str:
    picture = f'<img src="{escape(one.avatar)}">' if one.avatar else ""
    return f'<span class="h" style="--c:{look.stars.get(one.stars, "#9b9b9b")}">{picture}</span>'


def _figures(figures: tuple[Figure, ...]) -> str:
    return "".join(f"<div><small>{label}</small><b>{value}<i>{unit}</i></b></div>" for label, value, unit in figures)


def _moments(moments: tuple[Moment, ...], look: Look) -> str:
    return '<div class="moments">' + "".join(
        f"<div>{_head(one.who, look)}<div><small>{one.label}</small><b>{escape(one.title or one.who.name)}</b><p>{escape(one.said)}</p></div></div>" for one in moments) + "</div>"


# ── 每个月来了谁 ─────────────────────────────────────────────────

def _shown(newcomers: tuple[Newcomer, ...]) -> set[Newcomer]:
    """画得下的那些：星级高的先画，一档放不下就到此为止。最高的一档不管多少都画。"""
    kept: set[Newcomer] = set()
    for stars in sorted({one.stars for one in newcomers}, reverse=True):
        more = {one for one in newcomers if one.stars == stars}
        if kept and len(kept) + len(more) > SHOWN:
            break
        kept |= more
    return kept


def _road(newcomers: tuple[Newcomer, ...], look: Look) -> str:
    kept, came, cells = _shown(newcomers), Counter(one.day.month for one in newcomers), []
    for month in range(1, 13):
        heads = sorted((one for one in kept if one.day.month == month), key=lambda one: (-one.stars, one.joined))
        if came[month] and len(cells) % PER_LINE == PER_LINE - 1:  # 月份不落在行尾，和这个月的人排在一起
            cells.append("<i></i>")
        cells.append(f'<b{"" if came[month] else ' class="none"'}>{month}<i>月</i></b>')
        cells += [_head(one, look) for one in heads]
        if left := came[month] - len(heads):
            cells.append(f"<em>+{left}</em>")
    return f'<h3>{WHEN}</h3><div class="road">{"".join(cells)}</div>'


# ── 别的几块 ─────────────────────────────────────────────────────

def _panel(panel: Panel, look: Look) -> str:
    note = f"<small>{panel.note}</small>" if panel.note else ""
    parts = [f'<h3>{panel.title}{note}</h3><div class="figures">{_figures(panel.figures)}</div>']
    if panel.moments:
        parts.append(_moments(panel.moments, look))
    if panel.crew:
        faces = "".join(f"<div>{_head(who, look)}{said}</div>" for who, said in panel.crew)
        parts.append(f'<small>{panel.crew_label}</small><div class="crew">{faces}</div>')
    if panel.bars:
        bars = "".join(f'<div{"" if done else ' class="idle"'} style="--w:{done:.0%}">{escape(name)}</div>' for name, done in panel.bars)
        short = " short" if max(len(name) for name, _ in panel.bars) <= SHORT_NAME else ""
        parts.append(f'<div class="bars{short}">{bars}</div>')
    return f'<div class="panel">{"".join(parts)}</div>'


def _beside(one: Cloth) -> str:
    return f"<p><strong>{escape(one.name)}</strong>{escape(one.who)}<br>{one.when}</p>"


def _wardrobe(story: Story) -> str:
    if not story.clothes:
        return ""
    more = f"<small>{MORE.format(story.more_clothes)}</small>" if story.more_clothes else ""
    few, tall = (len(story.clothes) <= FEW_CLOTHES + more for more in (0, 1))
    pictures = "".join(f'<div><img src="{escape(one.picture)}">{_beside(one) if few else f"<b>{escape(one.name)}</b>"}</div>' for one in story.clothes)
    return f'<h3>{WARDROBE}{more}</h3><div class="clothes{" few" if few else " tall" if tall else ""}">{pictures}</div>'


def page_html(story: Story, game: str) -> str:
    look = LOOKS[game]
    art = f'<img class="art" src="{escape(story.art)}">' if story.art else ""
    panels = f'<div class="panels">{"".join(_panel(panel, look) for panel in story.panels)}</div>' if story.panels else ""
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{look.theme.css()}:root {{ {look.variables} }}{CSS}</style></head><body class="{look.body}">'
        f'<div class="top">{art}<div class="fade"></div><div class="year">{YEAR}</div>'
        f'<div class="who">{_name(story.name)}<p>{"<br>".join(story.said)}</p></div>'
        f'<div class="side">{escape(story.starring)}<b>UID {escape(story.uid)}</b></div><div class="strip"></div></div>'
        f'<div class="in"><div class="sum">{_figures(story.figures)}</div>{_road(story.newcomers, look)}{panels}{_wardrobe(story)}'
        f"{_moments(story.moments, look)}</div></body></html>"
    )
