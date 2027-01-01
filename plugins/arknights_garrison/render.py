"""卫戍协议的图：战绩（/卫，内容由 view.py 算好）和卫戍榜。

明日方舟终端风格（plugins/ark_theme），部件与 /mrfz开盒 相同，每个图标旁都写上名字和数字。
对局是从上往下由新到旧的时间线：概览底下是最近几局（recent），全部记录按高度分页（paginate）。
每局只画排得下的，击倒、金币、干员的名字、装备和其余盟约在单局详情里。
干员头像用 /mrfz开盒 缓存在本地的方头像，等级图标在 icons 里；其他图标是网上的地址，渲染时由 plugins/browser 走磁盘缓存。
"""

from __future__ import annotations

import math
import re
import time
from bisect import bisect_right
from collections.abc import Iterator
from html import escape
from itertools import accumulate, batched, groupby, pairwise
from pathlib import Path
from typing import NamedTuple

from plugins import ark_theme
from plugins.skland.schemas.garrison import GarrisonRecord

from .stats import Standing
from .view import ELITE, NO_DURATION, NO_RECORDS, PLAIN, PLATED, Badge, Boss, Covenant, Operator, Record, Title, View

ICONS = Path(__file__).with_name("icons")
TIER_ICONS = {int(path.stem.rsplit("_", 1)[1]): path.as_uri() for path in ICONS.glob("chess_level_icon_*.png")
              if path.stem.rsplit("_", 1)[1].isdigit()}
UNKNOWN = "未知"
WIDTH = 860  # 手机上铺满屏宽时正文约 8pt；再宽，小字就看不清了
BOARD_WIDTH = 860
SCALE, QUALITY = 1.5, 80  # 全部图：1.25x q65 的小字发虚；2x 只有放大才看得出差别，图却大一倍
NAMELESS = "未命名"
SOURCES = "数据来源 森空岛 · 奖杯和场次算到最新一局，其余官方数据每天刷新一次"
SOURCE = "数据来源 森空岛"
BADGE_RULE = " · 同一个策略完成 {} 次模拟得普通标，完成 {} 次变彩标"
AT_MOST = " · 有些对局我没读到，实际要打的可能更少"

CSS = """
body { width: %dpx; padding: 20px; }
img { display: block; object-fit: contain; }
.ph { background: var(--ak-panel-2); }

.ak-head.gs { padding-right: 230px; }
.ak-head .k, .ak-head .code { font-size: 15px; }
.who { display: flex; gap: 18px; align-items: center; margin-top: 12px; }
.who .avatar { width: 78px; height: 78px; flex: none; border: 1px solid var(--ak-line-2); background: var(--ak-panel-2); position: relative; }
.who .avatar:after { content: ""; position: absolute; right: -1px; bottom: -1px; width: 12px; height: 12px; background: var(--ak-blue); clip-path: polygon(100%% 0, 100%% 100%%, 0 100%%); }
.who .avatar img, .who .avatar .ph { width: 76px; height: 76px; }
.who h1 { margin-top: 0; font-size: 34px; }
.who p { margin-top: 4px; font-size: 18px; }
.ak-head .code b { font-size: 46px; color: var(--ak-yellow); }
.ak-head .code b small { font-family: var(--ak-cjk); font-size: 18px; font-weight: 700; letter-spacing: 0; color: var(--ak-sub); margin-left: 4px; }
.ak-sec > h3 { font-size: 21px; }
.ak-sec > h3 small { font-size: 16px; }
.ak-empty { font-size: 17px; }
.ak-foot { font-size: 15px; }

.tiles { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-top: 14px; }
.tiles > div { position: relative; background: var(--ak-panel); border: 1px solid var(--ak-line); padding: 9px 12px 10px; }
.tiles > div:before { content: ""; position: absolute; left: -1px; top: -1px; width: 26px; height: 3px; background: var(--ak-blue); }
.tiles small { font-size: 17px; font-weight: 700; color: var(--ak-sub); }
.tiles b { display: block; height: 38px; margin-top: 2px; font-family: var(--ak-num); font-weight: 700; font-size: 31px; line-height: 38px; color: #fff; white-space: nowrap; }
.tiles b span { font-size: 19px; color: var(--ak-faint); }
.tiles b em { font-style: normal; font-family: var(--ak-cjk); font-size: 18px; font-weight: 700; color: var(--ak-yellow); margin-left: 8px; }
.tiles b.text { font-family: var(--ak-cjk); font-size: 25px; }
.tiles i { font-style: normal; font-size: 16px; color: var(--ak-faint); }
.tiles .bar { height: 4px; margin-top: 6px; background: var(--ak-line); } .tiles .bar u { display: block; height: 4px; background: var(--ak-blue); }

.picks { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; padding: 12px; }
.pick { background: var(--ak-panel-2); border: 1px solid var(--ak-line); padding: 10px 4px 9px; text-align: center; }
.pick .ic { width: 64px; height: 64px; margin: 0 auto; background: #111; border: 1px solid var(--ak-line-2); }
.pick .ic img, .pick .ic .ph { width: 62px; height: 62px; }
.pick.bond .ic { border-radius: 50%%; background: radial-gradient(#1d3b33, #101012 70%%); border-color: #2f6b5c; }
.pick.bond .ic img, .pick.bond .ic .ph { border-radius: 50%%; }
.pick .nm { margin-top: 5px; font-size: 19px; line-height: 26px; font-weight: 900; color: #fff; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pick .tag { height: 24px; margin-top: 2px; }
.pick .tag .ak-tag { font-size: 15px; line-height: 22px; }
.pick .ct { font-size: 17px; line-height: 26px; color: var(--ak-sub); }
.pick .ct b { font-family: var(--ak-num); font-size: 21px; color: #fff; margin-right: 2px; }
.pick .best { font-size: 16px; line-height: 24px; color: var(--ak-faint); }
.pick .best b { font-family: var(--ak-num); font-size: 18px; color: var(--ak-yellow); }
.pick .best b.rate { color: var(--ak-blue); }

.titles { display: grid; grid-template-columns: 290px 1fr; gap: 10px; padding: 12px; }
.radar svg { display: block; }
.radar text { font-family: var(--ak-cjk); font-size: 18px; fill: var(--ak-sub); }
.radar text.v { font-family: var(--ak-num); font-size: 21px; font-weight: 700; fill: #fff; }
.tlist { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; align-content: center; }
.tlist h4 { grid-column: 1 / -1; font-size: 17px; color: var(--ak-sub); }
.tlist span { display: flex; align-items: center; justify-content: space-between; padding: 5px 8px; font-size: 17px; line-height: 24px; color: #fff; background: var(--ak-panel-2); border: 1px solid var(--ak-line); }
.tlist span b { font-family: var(--ak-num); color: var(--ak-yellow); }
.tlist span.zero { color: var(--ak-faint); } .tlist span.zero b { color: var(--ak-faint); }

.rec { background: var(--ak-panel); border: 1px solid var(--ak-line); }
.rh { display: flex; align-items: center; gap: 10px; padding: 7px 12px; border-bottom: 1px solid var(--ak-line); background: linear-gradient(90deg, #2c2c30, var(--ak-panel) 70%%); }
.res { flex: none; font-size: 17px; font-weight: 700; line-height: 28px; padding: 0 9px; border: 1px solid var(--ak-line-2); color: var(--ak-sub); background: var(--ak-panel-2); }
.res.ok { border-color: var(--ak-blue); color: #fff; background: var(--ak-blue-2); }
.res.fail { border-color: var(--ak-red); color: #fff; background: #6b2a22; }
.rh .no { font-family: var(--ak-num); font-weight: 700; font-size: 21px; color: var(--ak-faint); }
.rh .md { font-size: 20px; font-weight: 900; color: #fff; }
.rh .md small { font-size: 17px; font-weight: 400; color: var(--ak-sub); margin-left: 8px; }
.rh .star { flex: none; color: var(--ak-yellow); font-size: 16px; }
.rh .tr { margin-left: auto; text-align: right; font-size: 16px; line-height: 23px; color: var(--ak-faint); white-space: nowrap; }
.rh .tr b { font-family: var(--ak-num); font-size: 23px; margin-right: 4px; color: #fff; }
.rh .tr b.up { color: var(--ak-green); } .rh .tr b.down { color: var(--ak-red); }
.side { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 26px; padding: 10px 12px; }
.side .st, .side .boss { display: flex; gap: 9px; align-items: center; }
.side img, .side .ph { width: 46px; height: 46px; flex: none; border: 1px solid var(--ak-line-2); background: #111; }
.side .st b { font-size: 19px; line-height: 24px; color: #fff; } .side .st small { display: block; font-size: 16px; line-height: 20px; color: var(--ak-faint); }
.side .facts { font-size: 17px; color: var(--ak-sub); }
.side .facts b { font-family: var(--ak-num); font-size: 20px; color: #fff; margin: 0 4px; }
.boss b { display: block; font-size: 17px; line-height: 24px; color: #fff; }
.boss small { font-size: 16px; line-height: 20px; color: var(--ak-faint); } .boss small.killed { color: var(--ak-green); } .boss small.hidden { color: var(--ak-yellow); }
.chips { display: flex; flex-wrap: wrap; gap: 6px; padding: 0 12px 10px; }
.chip { display: flex; align-items: center; gap: 5px; padding: 2px 10px 2px 3px; font-size: 17px; line-height: 26px; color: #fff; background: #17322b; border: 1px solid #2f6b5c; border-radius: 16px; }
.chip img, .chip .ph { width: 26px; height: 26px; border-radius: 50%%; }
.chip b { font-family: var(--ak-num); color: var(--ak-yellow); }
.chip.off { background: var(--ak-panel-2); border-color: var(--ak-line); color: var(--ak-faint); }

.det { padding: 0 12px 10px; display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
.dop { display: flex; gap: 10px; padding: 8px; background: var(--ak-panel-2); border: 1px solid var(--ak-line); }
.dop .pic { position: relative; width: 70px; height: 70px; flex: none; }
.dop .pic img.av, .dop .pic .ph { width: 70px; height: 70px; object-fit: cover; }
.dop .pic .tier { position: absolute; left: 1px; top: 1px; width: 24px; height: 24px; }
.dop .nm { font-size: 19px; line-height: 24px; font-weight: 900; color: #fff; }
.dop .nm small { font-size: 16px; font-weight: 400; color: var(--ak-sub); margin-left: 6px; white-space: nowrap; }
.dop .ln { margin-top: 3px; font-size: 17px; color: var(--ak-sub); line-height: 1.45; }
.dop .ln b { color: var(--ak-yellow); font-weight: 700; margin-right: 4px; }
.ev { padding: 0 12px 10px; font-size: 17px; line-height: 1.5; color: var(--ak-sub); }

.meter { display: flex; height: 8px; margin-top: 16px; background: var(--ak-line); }
.meter .foil { background: linear-gradient(90deg, #ff9ecb, #ffd97a, #b8f7a3, #7fe9ff, #a9a4ff); } .meter .plain { background: #c3cad4; }
.ak-sec > h3 .n { font-family: var(--ak-num); color: var(--ak-yellow); }
.badges { display: grid; grid-template-columns: repeat(7, 1fr); gap: 6px; padding: 10px; }
.badge { padding: 8px 0 5px; text-align: center; background: var(--ak-panel-2); border: 1px solid var(--ak-line); }
.badge .ic { width: 62px; height: 62px; margin: 0 auto; padding: 3px; background: var(--ak-line-2);
  clip-path: polygon(25%% 0, 75%% 0, 100%% 25%%, 100%% 75%%, 75%% 100%%, 25%% 100%%, 0 75%%, 0 25%%); }
.badge .ic div { width: 56px; height: 56px; background: #111; clip-path: inherit; }
.badge .ic img, .badge .ic .ph { width: 56px; height: 56px; }
.badge.foil .ic { background: conic-gradient(from 210deg, #ff9ecb, #ffd97a, #b8f7a3, #7fe9ff, #a9a4ff, #ff9ecb); }
.badge.plain .ic { background: linear-gradient(145deg, #e8ecf2, #8d95a3 45%%, #dfe4eb); }
.badge.none .ic img { filter: grayscale(1) brightness(.6); }
.badge .nm { margin-top: 4px; font-size: 17px; line-height: 23px; letter-spacing: -.4px; font-weight: 900; color: #fff; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }  /* 收一点字距，七个字的名字才放得下 */
.badge.none .nm { color: var(--ak-sub); }
.badge .ct { font-size: 16px; line-height: 22px; color: var(--ak-sub); white-space: nowrap; }
.badge .ct b { font-family: var(--ak-num); font-size: 19px; color: var(--ak-yellow); margin: 0 3px; }
.badge.none .ct.far, .badge.none .ct.far b { color: var(--ak-faint); }
""" % WIDTH


def _img(src: str, cls: str = "") -> str:
    return f'<img class="{cls}" src="{escape(src)}">' if src else '<div class="ph"></div>'


def _words(text: str) -> str:
    """说明文字里游戏自己的标记（如 $ba.weaknessatk）去掉。"""
    return re.sub(r"\$[A-Za-z_]+(?:\.[A-Za-z_]+)+", "", text or "")


def _percent(value: float | None) -> str:
    return f"{value:.0f}" if value is not None else "-"


def _number(value: int | None) -> str:
    return UNKNOWN if value is None else str(value)


def _when(moment: int, form: str) -> str:
    """一局结束的时间；没给时间、或者给的不成日期时不写。"""
    try:
        return time.strftime(form, time.localtime(moment)) if moment else ""
    except (OSError, OverflowError):
        return ""


def _listed(view: View) -> str:
    return "收藏的对局" if view.favored else "战绩记录"


def _head(view: View, kicker: str, sheet: str = "") -> str:
    level = f" · Lv {view.level}" if view.level else ""
    return (
        f'<div class="ak-head gs"><span class="ak-corner tl"></span><span class="ak-corner br"></span>'
        f'<div class="code">TROPHY<b>{_number(view.trophies)}<small>奖杯</small></b></div>'
        f'<div class="k">Stronghold Protocol · {escape(kicker)}{sheet}</div>'
        f'<div class="who"><div class="avatar">{_img(view.avatar_url)}</div>'
        f'<div><h1>{escape(view.nickname or NAMELESS)}</h1><p>卫戍协议·{escape(view.season_name)} · {escape(view.server_name)}{level}</p></div></div></div>'
    )


def _tiles(view: View) -> str:
    total, wins = view.total, view.wins
    tiles = [
        ("总场次", f"{total}", " · ".join(f"{m.label} {m.total}" for m in view.modes)),
        ("完成率", f"{round(100 * wins / total) if total else 0}<span>%</span>", f"完成 {wins} 局"),
        ("Boss 击杀", f"{_number(view.boss_kills)}<em>隐秘 {_number(view.hidden_kills)}</em>", view.scope),
        ("游戏时长", view.play_time, view.scope),
    ]
    for m in view.modes:
        bar = f'<div class="bar"><u style="width:{m.win_percent or 0:.0f}%"></u></div>'
        tiles.append((f"{m.label}模拟", f"{m.wins}<span> 胜 {m.losses} 负</span>", f"胜率 {_percent(m.win_percent)}%{bar}"))
    tiles.append(("最佳记录", escape(view.best), "最高的模式与等级", True))
    tiles.append(("已获赞", _number(view.likes), "对局被点赞"))
    out = []
    for label, value, note, *words in tiles:
        out.append(f'<div><small>{label}</small><b{' class="text"' if words else ""}>{value}</b><i>{note}</i></div>')
    return f'<div class="tiles">{"".join(out)}</div>'


def _badge(text: str) -> str:
    return f'<span class="ak-tag b">{escape(text)}</span>' if text else ""


def _preferences(view: View) -> str:
    """常用策略、常用盟约各一行。"""
    strategies = "".join(
        f'<div class="pick"><div class="ic">{_img(s.icon_url)}</div><div class="nm">{escape(s.name)}</div>'
        f'<div class="tag">{_badge(s.badge)}</div>'
        f'<div class="ct"><b>{s.games}</b>场</div>'
        f'<div class="best">完成率 <b class="rate">{_percent(s.win_percent)}%</b></div></div>'
        for s in view.strategies
    ) or '<div class="ak-empty">暂无常用策略</div>'
    covenants = "".join(
        f'<div class="pick bond"><div class="ic">{_img(c.icon_url)}</div><div class="nm">{escape(c.name)}</div>'
        f'<div class="ct"><b>{c.games}</b>场</div><div class="best">最高 <b>{c.layer}</b> 层</div></div>'
        for c in view.covenants
    ) or '<div class="ak-empty">暂无常用盟约</div>'
    scope = f'<small class="cjk">{view.scope}</small>'
    return (
        f'<div class="ak-sec"><h3>常用策略{scope}</h3><div class="picks">{strategies}</div></div>'
        f'<div class="ak-sec"><h3>常用盟约{scope}</h3><div class="picks">{covenants}</div></div>'
    )


def _radar(ratings: dict[str, int | None]) -> str:
    cx, cy, r = 170, 150, 92
    sides = len(ratings)
    scale = max(1, *(count or 0 for count in ratings.values()))  # 最高的一项画到边上

    def point(i: int, k: float) -> tuple[float, float]:
        angle = -math.pi / 2 + 2 * math.pi * i / sides
        return cx + r * k * math.cos(angle), cy + r * k * math.sin(angle)

    def corners(parts: list[float]) -> str:
        """每个方向画到半径的几分之几，连起来的各个顶点。"""
        return " ".join(f"{x:.1f},{y:.1f}" for x, y in (point(i, part) for i, part in enumerate(parts)))

    rings = "".join(
        f'<polygon points="{corners([k / 3] * sides)}" fill="none" stroke="#3a3a3f" stroke-width="1"/>'
        for k in (1, 2, 3)
    )
    spokes = "".join(
        f'<line x1="{cx}" y1="{cy}" x2="{x:.1f}" y2="{y:.1f}" stroke="#3a3a3f"/>'
        for x, y in (point(i, 1) for i in range(sides))
    )
    labels = []
    for i, (label, count) in enumerate(ratings.items()):
        x, y = point(i, 1.5)
        labels.append(
            f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="middle" class="v">{"-" if count is None else count}</text>'
            f'<text x="{x:.1f}" y="{y + 19:.1f}" text-anchor="middle">{escape(label)}</text>'
        )
    return (
        f'<div class="radar"><svg width="290" height="290" viewBox="10 -8 320 320">{rings}{spokes}'
        f'<polygon points="{corners([(count or 0) / scale for count in ratings.values()])}" fill="rgba(28,167,230,.35)"'
        f' stroke="#1ca7e6" stroke-width="2"/>{"".join(labels)}</svg></div>'
    )


def _titles(view: View) -> str:
    def group(name: str, titles: list[Title]) -> str:
        spans = "".join(
            f'<span class="{"" if t.count else "zero"}">{escape(t.name)}<b>×{t.count}</b></span>' for t in titles
        )
        return f"<h4>{name}</h4>{spans}"

    body = "".join(group(name, titles) for name, titles in view.titles.items() if titles)
    return (
        f'<div class="ak-sec"><h3>称号与六维评价<small>Titles</small></h3><div class="titles">{_radar(view.ratings)}'
        f'<div class="tlist">{body or "<h4>暂无称号</h4>"}</div></div></div>'
    )


def _portrait(operator: Operator, avatars: dict[str, str]) -> str:
    tier = _img(TIER_ICONS[operator.tier], "tier") if operator.tier in TIER_ICONS else ""
    return _img(avatars.get(operator.char_id, ""), "av") + tier


def _record(r: Record, avatars: dict[str, str]) -> str:
    """单局详情里的那一局。"""
    trophy = f'<b class="{"up" if r.trophy_change > 0 else "down" if r.trophy_change < 0 else ""}">{r.trophy_change:+d}</b>'
    head = (
        f'<div class="rh"><span class="res {"ok" if r.success else "fail"}">{"模拟完成" if r.success else "模拟中断"}</span>'
        f'<span class="no">#{r.index:02d}</span>'
        f'<span class="md">{escape(r.difficulty_label)}'
        f'<small>{escape(r.mode_label) + " · " if r.mode_label else ""}{r.rounds} 回合 · 用时 {r.duration_label}</small></span>'
        + ('<span class="star">★ 已收藏</span>' if r.is_favored else "")
        + f'<span class="tr">{trophy}奖杯（{r.trophy_after}）<br>{_when(r.ended_at, "%m-%d %H:%M")}</span></div>'
    )
    bosses = "".join(
        f'<div class="boss">{_img(b.icon_url)}<div><b>{escape(b.name)}</b>'
        f'<small class="{"hidden" if b.is_hidden else ""}">{"隐秘" if b.is_hidden else "领袖"}</small> '
        f'<small class="{"killed" if b.is_killed else ""}">{"已击败" if b.is_killed else "未击败"}</small></div></div>'
        for b in r.bosses
    )
    side = (
        f'<div class="side"><div class="st">{_img(r.strategy.icon_url)}<div><b>{escape(r.strategy.name)}</b><small>策略</small></div></div>'
        f'<div class="facts">击倒<b>{r.kill_count}</b>· 花费金币<b>{r.coin_cost}</b></div>{bosses}</div>'
    )
    ops = "".join(
        f'<div class="dop"><div class="pic">{_portrait(o, avatars)}</div>'
        f'<div><div class="nm">{escape(o.name)}'
        f'<small>{o.rank_label} · 精英 {o.elite_phase} · Lv {o.level}</small></div>'
        + "".join(f'<div class="ln"><b>{escape(e.name)}</b>{escape(_words(e.description))}</div>' for e in o.equipment)
        + "".join(f'<div class="ln"><b>能力</b>{escape(_words(ability))}</div>' for ability in o.abilities)
        + "</div></div>"
        for o in r.operators
    )
    chips = "".join(
        f'<span class="chip{"" if c.layer else " off"}">{_img(c.icon_url)}{escape(c.name)}<b>{c.layer}</b></span>'
        for c in r.covenants
    )
    events = f'<div class="ev">事件：{escape("、".join(r.events))}</div>' if r.events else ""
    return f'<div class="rec">{head}{side}<div class="det">{ops}</div><div class="chips">{chips}</div>{events}</div>'


def _page(body: str, now: float | None = None, note: str = SOURCES, css: str = "") -> str:
    now = now or time.time()
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{CSS}{css}</style></head><body class="ak">{body}'
        + ark_theme.foot(f'{note}<br>生成时间 {time.strftime("%Y-%m-%d %H:%M", time.localtime(now))}')
        + "</body></html>"
    )


def summary(view: View, days: list[Day], records: list[Record], avatars: dict[str, str]) -> str:
    """第一张图：统计、常用策略与盟约、称号与六维评价、最近几局（days 是 recent 排的，records 是其中的各局）。"""
    note = (f"{ELITE_NOTE} · " if records else "") + f"最近 {len(records)} 局 · 共 {len(view.games)} 局"
    title = f'<div class="ak-sec recent"><h3>{_listed(view)}<small class="cjk">{note}</small></h3></div>'
    parts = _head(view, view.season_name), _tiles(view), _preferences(view), _titles(view), title, _timeline(view, days, records, avatars)
    return _page("".join(parts), css=TIMELINE_CSS)


def detail(view: View, record: Record, avatars: dict[str, str]) -> str:
    """单局详情：每位干员的装备和能力写成文字。"""
    body = _record(record, avatars)
    return _page(
        _head(view, "Record Detail")
        + f'<div class="ak-sec"><h3>单局详情</h3><div style="padding:12px 14px 14px">{body}</div></div>'
    )


def badges_page(view: View) -> str:
    """每个策略的标识：彩标、普通标、还没有的各一块，里面离下一种近的在前。"""
    most = "" if view.recorded_all else "最多"

    def one(badge: Badge, look: str) -> str:
        far = " far" if badge.left == badge.threshold.victorCount else ""
        left = f'<div class="ct{far}">{most}再<b>{badge.left}</b>次</div>' if badge.left else ""
        return f'<div class="badge {look}"><div class="ic"><div>{_img(badge.icon_url)}</div></div><div class="nm">{escape(badge.name)}</div>{left}</div>'

    def group(title: str, kind: str, look: str, note: str) -> str:
        some = sorted((badge for badge in view.badges if badge.kind == kind), key=lambda badge: badge.left)
        cells = "".join(one(badge, look) for badge in some)
        return (f'<div class="ak-sec"><h3>{title}<span class="n">{len(some)}</span><small class="cjk">{note}</small></h3>'
                f'<div class="badges">{cells}</div></div>') if some else ""

    note = SOURCE
    limits = {badge.threshold for badge in view.badges}
    if len(limits) == 1:
        limit = limits.pop()
        note += BADGE_RULE.format(limit.victorCount, limit.masterVictorCount)
    total = len(view.badges)
    meter = "".join(
        f'<div class="{look}" style="width:{100 * sum(badge.kind == kind for badge in view.badges) / (total or 1):.2f}%"></div>'
        for kind, look in ((PLATED, "foil"), (PLAIN, "plain")))
    return _page(
        _head(view, "策略标识") + f'<div class="meter">{meter}</div>'
        + group(PLATED, PLATED, "foil", f"一共 {total} 个策略") + group(PLAIN, PLAIN, "plain", f"再完成几次变{PLATED}")
        + group("还没有标", "", "none", f"再完成几次得{PLAIN}"),
        note=note + ("" if view.recorded_all else AT_MOST))


# ---------------------------------------------------------------- 时间线：概览的最近几局、全部记录

RESUMED = "接上一张"
MORE = "下一张还有 {} 局"
ELITE_NOTE = "头像带金边的是精锐"
LEGEND = "精锐干员", "头像带金边"
HIDDEN, UNBEATEN = "隐秘", "未击败"
RECENT = 8  # 概览上最多几局
PAGE_GAMES = 16  # 一张图最多几局：选单局详情的那条消息，按钮一行四个，留一行翻页，只放得下这么多
TOP_COVENANTS = 4
BRIEF_NAME = 5  # 领袖的名字不超过几个字时尽量写全：好几个都叫「假想敌：某」，只差最后一个字
# 分页用的高度，CSS 像素：一张图最高多少；页头、统计和页脚一共占多少；一天除了各局以外占多少；末尾「下一张还有几局」那一行
TALLEST, FRAME, DAY_FRAME, MORE_LINE = 2400, 354, 75, 36
# 一局的高度：没有干员时；两行字；盟约那一行；每排干员再加多少
LEAST, WORDS, BOND_LINE, SQUAD_LINE = 80, 72, 29, 42
PER_LINE, SQUAD_WIDTH, FACE = 12, 556, 40  # 一排最多几个干员，能占多宽；头像多大，一排里等级多、放不下时会缩小一点
ASIDE = 20  # 和涨跌一样高的几行，右边让出多少：三位数也写得下
SAME_TIER, NEXT_TIER = 7, 11  # 头像之间隔多少，金边也画在里面：同一等级的，换了等级的

TIMELINE_CSS = """
.recent { border-bottom: 0; }
.recent + .day { margin-top: 0; }
.day { margin-top: 14px; padding-bottom: 6px; background: var(--ak-panel); border: 1px solid var(--ak-line); }
.dh { position: relative; display: flex; align-items: center; gap: 12px; height: 48px; margin-bottom: 5px; padding: 0 18px 0 20px; background: #101012; border-bottom: 1px solid var(--ak-line-2); }
.dh:before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 5px; background: var(--ak-blue); }
.dh h3 { font-family: var(--ak-num); font-size: 24px; font-weight: 700; color: #fff; }
.dh small { font-size: 16px; color: var(--ak-sub); }
.dh p { margin-left: auto; font-size: 17px; color: var(--ak-sub); white-space: nowrap; }
.dh p b { font-family: var(--ak-num); font-size: 22px; color: #fff; }
.dh p span { margin-left: 18px; }
.day .down { color: var(--ak-red); }

/* 一局：左边是打完的奖杯数和时刻，中间的轴上蓝的是完成的，右边是策略和领袖、盟约、干员、奖杯涨跌 */
.st { display: flex; align-items: center; padding-right: 18px; }
.st + .st { background: linear-gradient(var(--ak-line), var(--ak-line)) 128px 0 / calc(100%% - 146px) 1px no-repeat; }
.at { flex: none; position: relative; width: 84px; text-align: right; white-space: nowrap; }
.at small { position: absolute; right: 0; bottom: 100%%; font-size: 15px; line-height: 20px; color: var(--ak-sub); }
.at b { display: block; font-family: var(--ak-num); font-weight: 700; font-size: 26px; line-height: 28px; color: #fff; }
.at p { font-family: var(--ak-num); font-size: 17px; line-height: 22px; color: var(--ak-sub); }
.ax { flex: none; position: relative; align-self: stretch; width: 44px; }
.ax:before { content: ""; position: absolute; left: 21px; top: 0; bottom: 0; width: 3px; background: var(--ak-line-2); }
.dh + .st .ax:before { top: 50%%; }
.dh.on + .st .ax:before { top: -5px; }
.st:last-child .ax:before { bottom: 50%%; }
.ax i { position: absolute; left: 14px; top: 50%%; width: 17px; height: 17px; margin-top: -9px; background: var(--ak-panel); border: 3px solid #8a8a90; transform: rotate(45deg); }
.ok .ax i { background: var(--ak-blue); border-color: var(--ak-blue); box-shadow: 0 0 0 3px var(--ak-panel); }
.band { flex: none; width: 64px; height: 64px; margin-right: 12px; background: #111; border: 1px solid var(--ak-line-2); }
.band > * { width: 62px; height: 62px; object-fit: cover; filter: brightness(1.25); }
.go { flex: none; width: %(SQUAD_WIDTH)dpx; }
/* 第一行右边伸到涨跌的上面。挤的时候截短领袖的名字；策略名只有旧赛季的编号会长到要截 */
.line { display: flex; align-items: center; height: 28px; margin-right: -40px; white-space: nowrap; }
.line h4 { flex: none; display: flex; align-items: baseline; max-width: 250px; font-size: 20px; font-weight: 900; color: #fff; }
.line h4 b { flex: none; min-width: 33px; margin-right: 7px; font-family: var(--ak-num); font-weight: 600; font-size: 19px; color: var(--ak-sub); }
.line h4 span { min-width: 0; padding-right: 6px; overflow: hidden; text-overflow: ellipsis; }
.line h4 em { margin-left: 3px; font-style: normal; font-size: 17px; font-weight: 400; color: var(--ak-yellow); }
.fights { display: flex; align-items: center; min-width: 0; margin-left: auto; padding-left: 14px; font-size: 17px; overflow: clip; overflow-clip-margin: 3px; }
.fights span { display: contents; color: var(--ak-ink); }
.fights span + span > :first-child { margin-left: 14px; }
.fights img, .fights .ph { flex: none; width: 26px; height: 26px; margin-right: 6px; border: 1px solid var(--ak-line-2); background: #111; }
.fights i, .bonds i { min-width: 0; overflow: hidden; text-overflow: ellipsis; font-style: normal; }
.fights i { min-width: 2em; }  /* 再短就连一个字也看不全 */
.fights .long { flex-shrink: 1000000; }
.fights small { flex: none; margin-left: 5px; font-size: 16px; color: var(--ak-yellow); }
.fights .lost, .fights .lost small { color: var(--ak-sub); }
.facts { font-size: 17px; line-height: 24px; color: var(--ak-sub); white-space: nowrap; }
.facts b { font-weight: 700; color: var(--ak-ink); }
/* 只有两行字的一局，涨跌就在第一行旁边 */
.go:has(.facts:last-child) .line { margin-right: %(ASIDE)dpx; }
/* 盟约之间空 16，放不下时先缩这段空白，再截名字 */
.bonds { display: flex; align-items: center; height: 26px; margin: 3px %(ASIDE)dpx 0 0; font-size: 17px; color: var(--ak-ink); white-space: nowrap; }
.bonds span { display: contents; }
.bonds span:after { content: ""; flex-shrink: 1000000; width: 12px; }
.bonds img, .bonds .ph { flex: none; width: 23px; height: 23px; margin-right: 5px; }
.bonds b { flex: none; margin: 0 4px 0 6px; font-family: var(--ak-num); font-weight: 600; font-size: 19px; color: #fff; }
.squad { display: flex; height: %(FACE)dpx; margin-top: 6px; }
.squad div { position: relative; background: #121214; }
.squad .gold { box-shadow: 0 0 0 2px var(--ak-yellow); }
.squad .av, .squad .ph { width: 100%%; height: 100%%; object-fit: cover; }
.squad .tier { position: absolute; z-index: 1; left: -4px; top: -4px; width: 22px; height: 22px; background: #121214; clip-path: polygon(18%% 0, 82%% 0, 100%% 18%%, 100%% 82%%, 82%% 100%%, 18%% 100%%, 0 82%%, 0 18%%); }
/* 数字比这一栏宽时往左边伸，右边对齐分隔线 */
.cost { flex: 1; display: flex; justify-content: flex-end; min-width: 0; font-family: var(--ak-num); font-weight: 700; font-size: 30px; line-height: 1; color: #fff; }
.more { display: flex; align-items: center; height: %(MORE_LINE)dpx; font-size: 17px; color: var(--ak-sub); }
.more .ax { margin-left: 84px; }
.more .ax:before { background: repeating-linear-gradient(180deg, var(--ak-line-2) 0 5px, transparent 5px 9px); }
""" % {"SQUAD_WIDTH": SQUAD_WIDTH, "ASIDE": ASIDE, "FACE": FACE, "MORE_LINE": MORE_LINE}

# 只给全部记录用：概览的页头没有页码，样子不同
RECORDS_CSS = """
.ak-head.gs { padding: 16px 230px 28px 34px; }
.ak-head .k { display: flex; align-items: center; gap: 12px; white-space: nowrap; }
.sheet { display: inline-flex; font-family: var(--ak-cjk); font-size: 17px; font-weight: 900; letter-spacing: 0; line-height: 24px; text-transform: none; }
.sheet b { padding: 0 11px; background: var(--ak-blue); color: #fff; }
.sheet i { padding: 0 8px; border: 1px solid var(--ak-blue); color: var(--ak-blue); line-height: 22px; font-family: var(--ak-num); font-style: normal; font-weight: 700; }

.sum { display: flex; margin-top: 12px; background: var(--ak-panel); border: 1px solid var(--ak-line); border-top: 2px solid var(--ak-blue); overflow: hidden; }
.sum > div { flex: 1; padding: 9px 18px 11px; box-shadow: -1px 0 var(--ak-line); font-size: 16px; color: var(--ak-sub); white-space: nowrap; }
.sum b { display: block; margin-top: 1px; font-family: var(--ak-num); font-weight: 700; font-size: 30px; line-height: 1.2; color: #fff; }
.sum b small { margin-left: 5px; font-family: var(--ak-cjk); font-size: 16px; font-weight: 400; color: var(--ak-sub); }
.sum .down { color: var(--ak-red); }
.sum .legend { flex: none; }
.sum .legend small { margin-left: 0; }
.dia { display: inline-block; width: 12px; height: 12px; margin: 0 7px 0 3px; border: 2px solid #8a8a90; transform: rotate(45deg); }
.dia.ok { background: var(--ak-blue); border-color: var(--ak-blue); }
.gem { display: inline-block; width: 13px; height: 13px; margin: 0 8px -1px 3px; background: #121214; box-shadow: 0 0 0 2px var(--ak-yellow); }
"""


class Day(NamedTuple):
    """图上的一天：对局里从 start 到 stop 的几局。没画全的一天，段头的小结仍是整天的。"""

    date: str
    start: int
    stop: int
    total: int
    wins: int
    change: int
    resumed: bool  # 前几局在上一张
    left: int  # 还有几局在下一张
    height: int


def _tall(operators: int, layered: bool) -> int:
    """一局画多高：有几个干员，有没有叠了层的盟约。"""
    return max(LEAST, WORDS + SQUAD_LINE * math.ceil(operators / PER_LINE)) + BOND_LINE * layered


def _heights(games: list[GarrisonRecord]) -> list[int]:
    return [_tall(len(game.chessSquad), any(bond.layer for bond in game.bondInfo)) for game in games]


def _tally(games: list[GarrisonRecord]) -> tuple[int, int]:
    """这些对局完成了几局，奖杯一共涨跌多少。"""
    return sum(game.completeState == 1 for game in games), sum(game.trophyAfter - game.trophyBefore for game in games)


def _days(games: list[GarrisonRecord]) -> Iterator[Day]:
    """由新到旧的对局按天分开，每一天都是整天。"""
    stop = 0
    for date, some in groupby(games, key=lambda game: _when(game.gameEndTs, "%Y-%m-%d")):
        day = [*some]
        start, stop = stop, stop + len(day)
        yield Day(date[5:] or UNKNOWN, start, stop, len(day), *_tally(day), resumed=False, left=0,
                  height=DAY_FRAME + sum(_heights(day)))


def _parts(day: Day, games: list[GarrisonRecord]) -> Iterator[Day]:
    """一张图放不下的一天切成几段：每段都放满，没放完的留出写「下一张还有几局」的一行。"""
    rows = _heights(games[day.start:day.stop])
    while len(rows) > 1 and not _fits([day]):
        room = TALLEST - FRAME - DAY_FRAME - MORE_LINE
        count = min(max(1, bisect_right([*accumulate(rows)], room)), PAGE_GAMES)
        cut = day.start + count
        yield day._replace(stop=cut, left=day.stop - cut, height=DAY_FRAME + sum(rows[:count]) + MORE_LINE)
        rows = rows[count:]
        day = day._replace(start=cut, resumed=True, height=DAY_FRAME + sum(rows))
    yield day


def _fits(days: list[Day]) -> bool:
    """这几天放得进一张图。"""
    return sum(day.height for day in days) <= TALLEST - FRAME and days[-1].stop - days[0].start <= PAGE_GAMES


def paginate(games: list[GarrisonRecord]) -> list[list[Day]]:
    """由新到旧的对局按天排进几张图里；一局也没有时是空的一张。

    一天不断开：剩下的地方放不下整天，就放到下一张；一天自己就比一张图放得下的多时才切开。
    """
    pages = [[]]
    for day in _days(games):
        for part in _parts(day, games):
            if pages[-1] and not _fits([*pages[-1], part]):
                pages.append([])
            pages[-1].append(part)
    return pages


def recent(games: list[GarrisonRecord]) -> list[Day]:
    """概览上的最近几局：整天整天地放，合起来不超过 RECENT 局；最近一天自己就超过时，只放那天最新的 RECENT 局。"""
    shown = []
    for day in _days(games):
        if shown and day.stop > RECENT:
            break
        shown.append(day._replace(stop=min(day.stop, RECENT)))
    return shown


def signed(change: int) -> str:
    """奖杯的涨跌。"""
    return f"{change:+d}" if change else "0"


def _change(change: int) -> str:
    return f'<b{" class=\"down\"" if change < 0 else ""}>{signed(change)}</b>'


def _fights(bosses: list[Boss]) -> str:
    """这一局的领袖，没击败的变灰。挤的时候先截长的名字。"""
    return "".join(
        f'<span{"" if b.is_killed else " class=\"lost\""}>{_img(b.icon_url)}'
        f'<i{" class=\"long\"" if len(b.name) > BRIEF_NAME else ""}>{escape(b.name)}</i>'
        + (f"<small>{HIDDEN}</small>" if b.is_hidden else "") + ("" if b.is_killed else f"<small>{UNBEATEN}</small>") + "</span>"
        for b in bosses
    )


def _bonds(covenants: list[Covenant]) -> str:
    """层数最多的几个盟约；一个都没叠层时没有这一行。"""
    layered = [c for c in covenants if c.layer][:TOP_COVENANTS]
    cells = "".join(f"<span>{_img(c.icon_url)}<i>{escape(c.name)}</i><b>{c.layer}</b></span>" for c in layered)
    return f'<div class="bonds">{cells}</div>' if cells else ""


def _squad(operators: list[Operator], avatars: dict[str, str], layered: bool) -> str:
    """干员由高等级到低等级，等级图标只放在每个等级的第一个头像上，精锐的带金边。

    只有一排、上面又有盟约时（layered），头像才整个在涨跌的下面；别的时候右边要让开。
    """
    width = SQUAD_WIDTH if layered and len(operators) <= PER_LINE else SQUAD_WIDTH - ASIDE
    lines = []
    for line in batched(operators, PER_LINE):
        gaps = [0, *(SAME_TIER if one.tier == before.tier else NEXT_TIER for before, one in pairwise(line))]
        face = min(FACE, (width - sum(gaps)) // len(line))
        cells = "".join(
            f'<div{" class=\"gold\"" if one.rank_label == ELITE else ""} style="width:{face}px;height:{face}px;margin-left:{gap}px">'
            f'{_img(avatars.get(one.char_id, ""), "av") if gap == SAME_TIER else _portrait(one, avatars)}</div>'
            for one, gap in zip(line, gaps))
        lines.append(f'<div class="squad">{cells}</div>')
    return "".join(lines)


def _facts(r: Record) -> str:
    """难度、模式、回合、用时；没给开始时间的不写用时。"""
    took = r.duration_label if r.duration_label != NO_DURATION else ""
    return " · ".join(filter(None, (f"<b>{escape(r.difficulty_label)}</b>", escape(r.mode_label), f"{r.rounds} 回合", took)))


def _row(r: Record, avatars: dict[str, str], *, first: bool, favored: bool) -> str:
    """一局。「奖杯」两个字每天只在第一局写；看的就是收藏的对局时，不用每局再标 ★。"""
    star = "<em>★</em>" if r.is_favored and not favored else ""
    bonds = _bonds(r.covenants)
    return (
        f'<div class="st{" ok" if r.success else ""}" style="height:{_tall(len(r.operators), bool(bonds))}px">'
        f'<div class="at">{"<small>奖杯</small>" if first else ""}<b>{r.trophy_after}</b><p>{_when(r.ended_at, "%H:%M")}</p></div>'
        f'<div class="ax"><i></i></div><div class="band">{_img(r.strategy.icon_url)}</div>'
        f'<div class="go"><div class="line"><h4><b>#{r.index:02d}</b><span>{escape(r.strategy.name)}</span>{star}</h4>'
        f'<div class="fights">{_fights(r.bosses)}</div></div>'
        f'<div class="facts">{_facts(r)}</div>{bonds}{_squad(r.operators, avatars, bool(bonds))}</div>'
        f'<div class="cost">{_change(r.trophy_change)}</div></div>'
    )


def _block(day: Day, records: list[Record], avatars: dict[str, str], favored: bool) -> str:
    """一天。只打了一局时，完成没有、涨跌多少下面那一行都写着，段头只写局数。"""
    tally = f"<span>完成 <b>{day.wins}</b></span><span>奖杯 {_change(day.change)}</span>" if day.total > 1 else ""
    rows = "".join(_row(r, avatars, first=not n, favored=favored) for n, r in enumerate(records))
    return (
        f'<div class="day"><div class="dh{" on" if day.resumed else ""}"><h3>{day.date}</h3>'
        f'{f"<small>{RESUMED}</small>" if day.resumed else ""}<p><b>{day.total}</b> 局{tally}</p></div>{rows}'
        + (f'<div class="more"><div class="ax"></div>{MORE.format(day.left)}</div>' if day.left else "") + "</div>"
    )


def _timeline(view: View, days: list[Day], records: list[Record], avatars: dict[str, str]) -> str:
    """这几天的对局；records 是其中的各局。"""
    return "".join(
        _block(day, [r for r in records if day.start < r.index <= day.stop], avatars, view.favored) for day in days
    ) or f'<div class="day"><div class="ak-empty">{NO_RECORDS}</div></div>'


def records_page(
    view: View, days: list[Day], records: list[Record], avatars: dict[str, str], *, page: int, page_total: int, now: float,
) -> str:
    """全部记录的一张图：days 是 paginate 排在这一张上的，records 是其中的各局。上面三个数按全部对局算，每张都一样。"""
    total, (wins, change) = len(view.games), _tally(view.games)
    sheet = f'<span class="sheet"><b>{_listed(view)}</b>{f"<i>{page}/{page_total}</i>" if page_total > 1 else ""}</span>'
    what, look = LEGEND
    tiles = (
        f'<div class="sum"><div><span class="dia ok"></span>模拟完成<b>{wins}<small>局</small></b></div>'
        f'<div><span class="dia"></span>模拟中断<b>{total - wins}<small>局</small></b></div>'
        f"<div>{total} 局奖杯{_change(change)}</div>"
        f'<div class="legend"><span class="gem"></span>{what}<b><small>{look}</small></b></div></div>'
    )
    body = _timeline(view, days, records, avatars)
    return _page(_head(view, view.season_name, sheet) + tiles + body, now, SOURCE, TIMELINE_CSS + RECORDS_CSS)


# ---------------------------------------------------------------- 卫戍榜

BOARD_CSS = """
body { width: %dpx; padding: 20px; }
.ak-head p { font-size: 17px; }
.ak-head .code, .ak-foot { font-size: 15px; }
.ak-sec > h3 small { font-size: 16px; }
table { width: 100%%; border-collapse: collapse; table-layout: fixed; }
td { padding: 8px 12px; border-top: 1px solid var(--ak-line); font-size: 18px; white-space: nowrap; }
tr:first-child td { border-top: 0; }
td.rk { width: 58px; padding-right: 0; }
td.rk span { display: inline-block; min-width: 34px; padding: 0 3px; height: 30px; line-height: 29px; text-align: center; font-family: var(--ak-num); font-weight: 700;
  font-size: 19px; color: var(--ak-sub); background: var(--ak-panel-2); border: 1px solid var(--ak-line-2); }
tr.r1 td.rk span { background: var(--ak-yellow); color: #111; border-color: var(--ak-yellow); }
tr.r2 td.rk span { background: #c9ced6; color: #111; border-color: #c9ced6; }
tr.r3 td.rk span { background: #c8794a; color: #fff; border-color: #c8794a; }
td.nm { overflow: hidden; text-overflow: ellipsis; color: #fff; font-weight: 700; }
td.nm s { text-decoration: none; margin-left: 6px; padding: 0 5px; font-size: 14px; font-weight: 400; line-height: 20px; vertical-align: 1px;
  color: #fff; background: var(--ak-blue-2); border: 1px solid var(--ak-blue); }
td.bd { width: 132px; padding-right: 0; font-size: 17px; color: var(--ak-sub); overflow: hidden; text-overflow: ellipsis; }
td.gm { width: 186px; padding-inline: 0; text-align: right; font-size: 15px; color: var(--ak-sub); }
td.gm b { font-family: var(--ak-num); font-size: 19px; color: #fff; margin: 0 2px; }
td.tp { width: 116px; text-align: right; font-family: var(--ak-num); font-weight: 700; font-size: 26px; color: var(--ak-yellow); }
td.tp small { font-family: var(--ak-cjk); font-size: 15px; font-weight: 400; color: var(--ak-sub); margin-left: 3px; }
tr.me td { background: rgba(28, 167, 230, .16); }
tr.me td:first-child { box-shadow: inset 4px 0 0 var(--ak-blue); }
.gap td { padding: 2px 12px; text-align: center; color: var(--ak-faint); font-size: 14px; letter-spacing: 6px; }
.summary { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-top: 16px; }
.summary div { position: relative; background: var(--ak-panel); border: 1px solid var(--ak-line); padding: 9px 14px 10px; font-size: 17px; font-weight: 700; color: var(--ak-sub); }
.summary div:before { content: ""; position: absolute; left: -1px; top: -1px; width: 26px; height: 3px; background: var(--ak-blue); }
.summary b { display: block; margin-top: 2px; font-family: var(--ak-num); font-size: 30px; line-height: 1.1; color: #fff; }
""" % BOARD_WIDTH

TOP = 20


def board(rows: list[Standing], names: dict[int, tuple[str, bool]], me: int | None, counted_at: float, season: str = "卫戍协议") -> str:
    """卫戍榜的 HTML。rows 已排好序；names：成员 -> (显示的名字, 是否本群)；me：查榜的人。"""
    mine = next((i for i, r in enumerate(rows) if r.owner == me), None)
    shown = list(enumerate(rows[:TOP]))
    tail = [(mine, rows[mine])] if mine is not None and mine >= TOP else []

    def row(i: int, r: Standing) -> str:
        name, here = names.get(r.owner, (r.name or NAMELESS, False))
        cls = " ".join(c for c in (f"r{i + 1}" if i < 3 else "", "me" if r.owner == me else "") if c)
        return (
            f'<tr class="{cls}"><td class="rk"><span>{i + 1}</span></td>'
            f'<td class="nm">{escape(name or NAMELESS)}{"<s>本群</s>" if here else ""}</td>'
            f'<td class="bd">{escape(r.band)}</td>'
            f'<td class="gm"><b>{r.total}</b>场 完成率<b>{r.rate}</b>%</td>'
            f'<td class="tp">{r.trophies}<small>奖杯</small></td></tr>'
        )

    body = "".join(row(i, r) for i, r in shown)
    if tail:
        body += '<tr class="gap"><td colspan="5">· · ·</td></tr>' + "".join(row(i, r) for i, r in tail)
    total_games = sum(r.total for r in rows)
    top = rows[0].trophies if rows else 0
    counted = time.strftime("%m 月 %d 日 %H:%M", time.localtime(counted_at)) if counted_at else "—"
    table = f"<table>{body}</table>" if rows else f'<div class="ak-empty">还没有人有{escape(season)}的记录</div>'
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{BOARD_CSS}</style></head><body class="ak">'
        f"""<div class="ak-head"><span class="ak-corner tl"></span><span class="ak-corner br"></span>
  <div class="code">SEASON<b>{escape(season.partition("·")[2] or "—")}</b></div>
  <div class="k">Stronghold Protocol · Ranking</div>
  <h1>卫戍<em>榜</em></h1>
  <p>按奖杯数排名 · 统计于 {counted} · 每天 10:30 刷新</p>
</div>
<div class="summary"><div>上榜博士<b>{len(rows)}</b></div><div>最高奖杯<b>{top}</b></div><div>累计对局<b>{total_games}</b></div></div>
<div class="ak-sec"><h3>排名<small class="cjk">奖杯相同时比完成局数</small></h3>{table}</div>"""
        + ark_theme.foot(
            "榜单不分群：本群成员显示群名片并标有「本群」，其他人显示游戏内的名字<br>"
            "数据来源 森空岛 · 不想上榜可发送 /卫戍榜 退出"
            + f'<br>生成时间 {time.strftime("%Y-%m-%d %H:%M")}'
        )
        + "</body></html>"
    )
