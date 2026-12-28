"""卫戍协议的图：战绩（/卫，内容由 view.py 算好）和卫戍榜。

明日方舟终端风格（plugins/ark_theme），部件与 /mrfz开盒 相同，每个图标旁都写上名字和数字。
干员头像用 /mrfz开盒 缓存在本地的方头像，等级图标在 icons 里；其他图标是网上的地址，渲染时由 plugins/browser 走磁盘缓存。
"""

from __future__ import annotations

import math
import re
import time
from html import escape
from pathlib import Path

from plugins import ark_theme

from .stats import Standing
from .view import NO_RECORDS, PLAIN, PLATED, Badge, Operator, Record, Title, View

ICONS = Path(__file__).with_name("icons")
TIER_ICONS = {int(path.stem.rsplit("_", 1)[1]): path.as_uri() for path in ICONS.glob("chess_level_icon_*.png")
              if path.stem.rsplit("_", 1)[1].isdigit()}
UNKNOWN = "未知"
WIDTH = 860  # 手机上铺满屏宽时正文约 8pt；再宽，小字就看不清了
BOARD_WIDTH = 860
SCALE, QUALITY = 1.5, 80  # 全部图：1.25x q65 的小字发虚；2x 只有放大才看得出差别，图却大一倍
NAMELESS = "未命名"
SOURCES = "数据来源 森空岛 · 奖杯和场次算到最新一局，其余官方数据每天刷新一次"
BADGE_SOURCE = "数据来源 森空岛"
BADGE_RULE = " · 同一个策略完成 {} 次模拟得普通标，完成 {} 次变彩标"
AT_MOST = " · 有些对局我没读到，实际要打的可能更少"
SUMMARY_RECORDS = 4  # 第一张图上的最近对局数
PAGE_RECORDS = 6  # 全部记录每张图的对局数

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

.rec { margin-top: 12px; background: var(--ak-panel); border: 1px solid var(--ak-line); }
.rec:first-child { margin-top: 0; }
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
.ops { display: grid; grid-template-columns: repeat(8, 1fr); gap: 5px; padding: 0 12px 10px; }
.op { background: #121214; border: 1px solid var(--ak-line); }
.op .pic { position: relative; height: 86px; overflow: hidden; }
.op .pic > img.av, .op .pic > .ph { width: 100%%; height: 86px; object-fit: cover; }
.op .pic:after { content: ""; position: absolute; left: 0; right: 0; bottom: 0; height: 34px; background: linear-gradient(transparent, rgba(0,0,0,.85)); }
.op .tier { position: absolute; left: 2px; top: 2px; width: 26px; height: 26px; z-index: 2; }
.op .lv { position: absolute; right: 4px; bottom: 1px; z-index: 2; font-family: var(--ak-num); font-weight: 700; font-size: 21px; line-height: 24px; color: #fff; }
.op .lv small { font-size: 14px; color: var(--ak-sub); margin-right: 2px; }
.op .nm { padding: 3px 2px 4px 4px; font-size: 16px; line-height: 20px; font-weight: 700; color: #fff; overflow-wrap: anywhere; text-wrap: balance; }
.op .eq { display: flex; gap: 3px; padding: 0 4px 4px; }
.op .eq:empty { display: none; }
.op .eq img, .op .eq .ph { width: 24px; height: 24px; border: 1px solid var(--ak-line-2); }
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
.pageno { margin-left: auto; font-family: var(--ak-num); font-size: 17px; letter-spacing: 2px; color: var(--ak-faint); }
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


def _head(view: View, kicker: str) -> str:
    level = f" · Lv {view.level}" if view.level else ""
    return (
        f'<div class="ak-head gs"><span class="ak-corner tl"></span><span class="ak-corner br"></span>'
        f'<div class="code">TROPHY<b>{_number(view.trophies)}<small>奖杯</small></b></div>'
        f'<div class="k">Stronghold Protocol · {escape(kicker)}</div>'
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


def _record(r: Record, avatars: dict[str, str], *, detail: bool = False) -> str:
    when = time.strftime("%m-%d %H:%M", time.localtime(r.ended_at)) if r.ended_at else ""
    trophy = f'<b class="{"up" if r.trophy_change > 0 else "down" if r.trophy_change < 0 else ""}">{r.trophy_change:+d}</b>'
    head = (
        f'<div class="rh"><span class="res {"ok" if r.success else "fail"}">{"模拟完成" if r.success else "模拟中断"}</span>'
        f'<span class="no">#{r.index:02d}</span>'
        f'<span class="md">{escape(r.difficulty_label)}'
        f'<small>{escape(r.mode_label) + " · " if r.mode_label else ""}{r.rounds} 回合 · 用时 {r.duration_label}</small></span>'
        + ('<span class="star">★ 已收藏</span>' if r.is_favored else "")
        + f'<span class="tr">{trophy}奖杯（{r.trophy_after}）<br>{when}</span></div>'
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
    if detail:
        ops = "".join(
            f'<div class="dop"><div class="pic">{_portrait(o, avatars)}</div>'
            f'<div><div class="nm">{escape(o.name)}'
            f'<small>{o.rank_label} · 精英 {o.elite_phase} · Lv {o.level}</small></div>'
            + "".join(f'<div class="ln"><b>{escape(e.name)}</b>{escape(_words(e.description))}</div>' for e in o.equipment)
            + "".join(f'<div class="ln"><b>能力</b>{escape(_words(ability))}</div>' for ability in o.abilities)
            + "</div></div>"
            for o in r.operators
        )
        body = f'{side}<div class="det">{ops}</div>'
    else:
        ops = "".join(
            f'<div class="op"><div class="pic">{_portrait(o, avatars)}'
            f'<div class="lv"><small>LV</small>{o.level}</div></div><div class="nm">{escape(o.name)}</div>'
            f'<div class="eq">{"".join(_img(e.icon_url) for e in o.equipment[:3])}</div></div>'
            for o in r.operators
        )
        body = f'{side}<div class="ops">{ops}</div>'
    chips = "".join(
        f'<span class="chip{"" if c.layer else " off"}">{_img(c.icon_url)}{escape(c.name)}<b>{c.layer}</b></span>'
        for c in r.covenants
    )
    events = f'<div class="ev">事件：{escape("、".join(r.events))}</div>' if detail and r.events else ""
    return f'<div class="rec">{head}{body}<div class="chips">{chips}</div>{events}</div>'


def _page(body: str, now: float | None = None, note: str = SOURCES) -> str:
    now = now or time.time()
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ark_theme.css()}{CSS}</style></head><body class="ak">{body}'
        + ark_theme.foot(f'{note}<br>生成时间 {time.strftime("%Y-%m-%d %H:%M", time.localtime(now))}')
        + "</body></html>"
    )


def _games(view: View, note: str, body: str) -> str:
    return (
        f'<div class="ak-sec"><h3>{"收藏的对局" if view.favored else "战绩记录"}{note}</h3>'
        f'<div style="padding:12px 14px 14px">{body}</div></div>'
    )


def summary(view: View, records: list[Record], avatars: dict[str, str]) -> str:
    """第一张图：统计、常用策略与盟约、称号与六维评价、最近几局（records）。"""
    more = f'<small class="cjk">最近 {len(records)} 局 · 共 {len(view.games)} 局</small>'
    body = "".join(_record(r, avatars) for r in records) or f'<div class="ak-empty">{NO_RECORDS}</div>'
    parts = (_head(view, view.season_name), _tiles(view), _preferences(view), _titles(view), _games(view, more, body))
    return _page("".join(parts))


def records_page(
    view: View, records: list[Record], avatars: dict[str, str], *, page: int, page_total: int, now: float,
) -> str:
    """全部记录的一张图。"""
    number = f'<span class="pageno">{page}/{page_total}</span>'
    body = "".join(_record(r, avatars) for r in records)
    return _page(_head(view, view.season_name) + _games(view, number, body), now)


def detail(view: View, record: Record, avatars: dict[str, str]) -> str:
    """单局详情：每位干员的装备和能力写成文字。"""
    body = _record(record, avatars, detail=True)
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

    note = BADGE_SOURCE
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
