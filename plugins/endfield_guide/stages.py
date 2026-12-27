"""影拓丰碑和战争回响的关卡：游戏内顺序，机制和敌人资料页（含领袖敌人）。

AKEData 数据表里影拓丰碑各关的顺序与游戏内不同，取自 echoes.py 从森空岛保存的 layout。
"""

from __future__ import annotations

from datetime import timedelta, timezone
from html import escape

CN = timezone(timedelta(hours=8))


# ── 顺序 ───────────────────────────────────────────────────────────────


def ordered(endgame: dict, layout: dict) -> dict:
    """影拓丰碑按游戏内顺序排列的关卡索引：丰碑按游戏里的排列，关卡从 1 开始编号。

    layout 里还没有的（比上次采集更新的丰碑）排在最前，
    因为游戏也把最新的丰碑放在最上面。
    """
    known = {entry.get("name"): (rank, entry) for rank, entry in enumerate(layout.get("monument") or [])}
    newest_first = list(reversed(endgame.get("monument") or []))
    monument = []
    for series in sorted(newest_first, key=lambda s: known.get(s["name"], (-1, {}))[0]):
        entry = known.get(series["name"], (0, {}))[1]
        position = {name: i for i, name in enumerate(entry.get("stages") or [])}
        groups = sorted(series["groups"], key=lambda g: position.get(g["name"], len(position)))
        monument.append(
            {
                **series,
                "groups": [{**group, "no": number} for number, group in enumerate(groups, 1)],
                "open": entry.get("open", 0),
                "close": entry.get("close", 0),
            }
        )
    return {**endgame, "monument": monument}


def live(series: dict, now: float) -> bool:
    """该丰碑的开放活动正在进行（活动结束后丰碑仍可游玩）。"""
    return bool(series.get("close")) and series.get("open", 0) <= now < series["close"]


# ── 页面 ───────────────────────────────────────────────────────────────

ELEMENTS = ("物理", "灼热", "电磁", "寒冷", "自然")
# 敌人行下方的加成说明行。
NOTES_CSS = """
tr.bn td { border-top: 0; padding: 0 8px 9px; font-size: 13px; line-height: 1.7; color: var(--ef-sub); white-space: normal; }
.bs { display: inline-block; margin-right: 18px; }
.bt { display: inline-block; margin-right: 7px; padding: 0 6px; font-size: 12px; line-height: 18px; background: var(--ef-ink); color: #f4f4f0; }
.bt.own { background: var(--ef-yellow); color: var(--ef-ink); box-shadow: 0 0 0 1px var(--ef-ink); }
"""

CSS = """
body { width: %dpx; padding: 24px; }
.ef-head h1 { font-size: 46px; }
.ef-head p { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 12px; color: #b9b9b2; }
.ef-head p span { font-size: 15px; padding: 3px 12px; border: 1px solid #55554f; color: #b9b9b2; }
.ef-head p span i { font-style: normal; font-family: var(--ef-num); font-weight: 600; font-size: 17px; letter-spacing: .3px; }
.ef-head p span.live { border-color: var(--ef-yellow); color: var(--ef-yellow); }
.dim { color: var(--ef-faint); }
.no { flex: none; display: inline-block; min-width: 24px; height: 24px; line-height: 24px; text-align: center; font-family: var(--ef-num);
  font-weight: 700; font-size: 16px; background: var(--ef-ink); color: #f4f4f0; }
.ef-sec h3 .no { margin-right: 2px; }
table { width: 100%%; border-collapse: collapse; font-size: 16px; table-layout: fixed; }
col.c-df { width: 94px; } col.c-ei { width: 64px; } col.c-fe { width: 220px; } col.c-lv { width: 84px; } col.c-num { width: 124px; } col.c-po { width: 96px; }
th { text-align: left; padding: 6px 8px; font-size: 13px; font-weight: 400; color: var(--ef-sub); border-bottom: 1px solid var(--ef-ink); white-space: nowrap; }
td { text-align: left; padding: 6px 8px; border-top: 1px solid var(--ef-line-2); white-space: nowrap; vertical-align: middle; }
tr.first td { border-top: 2px solid var(--ef-ink); } tr.top td { border-top: 0; }
th.num, td.num { text-align: right; }
td.num, td.lv { font-family: var(--ef-num); font-weight: 600; font-size: 18px; letter-spacing: .3px; }
td.df { font-weight: 900; font-size: 17px; background: var(--ef-panel-2); border-right: 1px solid var(--ef-line); text-align: center; }
td.df small { display: block; font-family: var(--ef-num); font-weight: 600; font-size: 13px; color: var(--ef-sub); }
td.ei { width: 56px; padding: 4px 4px 4px 12px; }
td.ei img, td.ei .ph { display: block; width: 44px; height: 44px; object-fit: contain; background: var(--ef-panel-2); border: 1px solid var(--ef-line); }
td.fe { font-weight: 700; }
td.rs { white-space: normal; color: var(--ef-sub); font-size: 14px; padding-left: 20px; }
th:last-child { padding-left: 20px; }
td.rs b { font-family: var(--ef-num); font-weight: 700; font-size: 17px; color: var(--ef-ink); }
.note { font-size: 13px; color: var(--ef-sub); margin-top: 12px; line-height: 1.7; }
.mech { display: flex; gap: 14px; padding: 12px 16px; border-bottom: 1px solid var(--ef-line); }
.mech .dt { flex: none; width: 62px; align-self: flex-start; padding: 2px 0; text-align: center; font-size: 14px; font-weight: 900; background: var(--ef-ink); color: #f4f4f0; }
.mech .desc { flex: 1; min-width: 0; font-size: 15px; line-height: 1.75; }
.mech .sb { margin-top: 6px; padding-top: 6px; border-top: 1px dashed var(--ef-line); }
.mech .sb b { margin-right: 8px; }
.up { font-family: var(--ef-num); font-weight: 700; font-size: 16px; padding: 0 3px; margin: 0 1px; background: var(--ef-yellow); color: var(--ef-ink); }
.down { font-weight: 700; color: var(--ef-red); }
.key { font-weight: 700; color: var(--ef-ink); box-shadow: inset 0 -.45em 0 var(--ef-yellow); }
.info { color: var(--ef-sub); }
.boss { display: flex; gap: 16px; margin-top: 16px; align-items: stretch; }
.boss .face { flex: none; width: 230px; background: var(--ef-dark); border: 1px solid var(--ef-line); border-bottom: 3px solid var(--ef-yellow); }
.boss .face img, .boss .face .ph { display: block; width: 100%%; aspect-ratio: 1; object-fit: contain; }
.boss .about { flex: 1; min-width: 0; margin-top: 0; }
.boss .lore { padding: 12px 16px; font-size: 15px; line-height: 1.75; color: var(--ef-sub); border-bottom: 1px solid var(--ef-line); }
.trait { display: flex; gap: 12px; padding: 10px 16px; border-bottom: 1px solid var(--ef-line-2); font-size: 16px; line-height: 1.7; }
.trait:last-child { border-bottom: 0; }
.trait .no { margin-top: 2px; }
td.tr { font-weight: 900; font-size: 17px; }
td.sg { color: var(--ef-sub); }
""" + NOTES_CSS

WIDTH = 1100
PLACEHOLDER = '<i class="ph"></i>'


def _img(src: str, missing: str = "") -> str:
    return f'<img src="{escape(src)}">' if src else missing


def res_html(foe: dict) -> str:
    """一个敌人的抗性；关卡把五种属性抗性拉平时合并为一个数字。"""
    res = dict(foe.get("res", []))
    if len(res) >= len(ELEMENTS) and len({res.get(e) for e in ELEMENTS}) == 1:
        rest = "".join(f"　{label} <b>{value}</b>" for label, value in res.items() if label not in ELEMENTS)
        return f"五种属性均为 <b>{res[ELEMENTS[0]]}</b>{rest}"
    return "　".join(f"{label} <b>{value}</b>" for label, value in res.items()) or '<span class="dim">无</span>'


def notes_html(foe: dict) -> str:
    """敌人数值里已经包含的加成：它自带的和关卡给的。"""
    parts = [
        f'<span class="bt {style}">{label}</span>{"　".join(escape(note) for note in foe[key])}'
        for key, label, style in (("born", "出生加成", "own"), ("buff", "关卡加成", ""))
        if foe.get(key)
    ]
    return "".join(f'<span class="bs">{part}</span>' for part in parts)


def _lines(feature: str) -> list[str]:
    return [line.strip() for line in feature.split("<br>") if line.strip()]


def _added(stages: list[dict]) -> list[str] | None:
    """每一级比上一级多出来的机制（第一级是全部）；不是这样逐级累加的（或有特殊增益）时为 None。"""
    if any(stage.get("special_buff") for stage in stages):
        return None
    added, before = [], set()
    for stage in stages:
        lines = _lines(stage.get("feature") or "")
        if not before <= set(lines):
            return None
        added.append("<br>".join(line for line in lines if line not in before))
        before = set(lines)
    return added


def _mechanics(stages: list[dict], stepwise: bool = False) -> str:
    """各难度的关卡机制；文字相同的难度合用一块。

    `stepwise`（分级的关卡，每升一级多几条机制）时第一级写全，之后每级只写多出来的，图短得多。
    """
    added = _added(stages) if stepwise and len(stages) > 1 else None
    blocks: list[tuple[list[str], str]] = []
    for no, stage in enumerate(stages):
        text = stage.get("feature") or '<span class="dim">无特殊机制说明</span>'
        if added is not None and no:
            text = f'<span class="dim">比上一级多：</span><br>{added[no]}' if added[no] else '<span class="dim">机制和上一级相同</span>'
        if stage.get("special_buff"):
            text += f'<div class="sb"><b>特殊增益</b>{stage["special_buff"]}</div>'
        if blocks and blocks[-1][1] == text:
            blocks[-1][0].append(stage["difficulty"])
        else:
            blocks.append(([stage["difficulty"]], text))
    rows = "".join(f'<div class="mech"><span class="dt">{"<br>".join(escape(d) for d in names)}</span><div class="desc">{text}</div></div>' for names, text in blocks)
    goals = "".join(f'<div class="mech"><span class="dt">增辉</span><div class="desc">{escape(s["difficulty"])}难度：{escape(s["extra_goal"])}</div></div>' for s in stages if s.get("extra_goal"))
    return rows + goals  # 增辉条件单独成行，所以机制相同的难度仍可合用一块


def enemies_html(theme, kicker: str, title: str, chips: str, groups: list[dict], difficulty: str | None, icons: dict[str, str], version: str) -> str:
    """机制和敌人属性：每关一个分区，包含所有难度（或只有 `difficulty`）。

    多关且未指定难度时，为了让图短一些只写最高难度的机制；
    敌人表仍列出所有难度。
    """
    sections, same_def, plain = [], set(), False
    brief = len(groups) > 1 and difficulty is None
    for group in groups:
        stages = [s for s in group["stages"] if difficulty in (None, s["difficulty"])] or group["stages"]
        mechanics = _mechanics(stages[-1:] if brief else stages, stepwise=bool(group.get("tiered")))
        show_def = len({foe.get("def") for s in stages for foe in s["enemies"]}) > 1
        same_def.update(foe.get("def") for s in stages for foe in s["enemies"])
        rows = []
        for stage_no, stage in enumerate(stages):
            span = sum(2 if notes_html(foe) else 1 for foe in stage["enemies"])
            for foe_no, foe in enumerate(stage["enemies"]):
                plain = plain or bool(foe.get("plain"))
                icon, notes = icons.get(foe.get("icon", ""), ""), notes_html(foe)
                level = f'<td class="df" rowspan="{span}">{escape(stage["difficulty"])}<small>Lv{stage["recommend_lv"]}</small></td>' if not foe_no else ""
                rows.append(
                    f'<tr class="{"top" if not stage_no and not foe_no else "first" if not foe_no else ""}">{level}'
                    f'<td class="ei"{" rowspan=2" if notes else ""}>{_img(icon, PLACEHOLDER)}</td>'
                    f'<td class="fe">{escape(foe["name"])}{" *" if foe.get("plain") else ""}</td><td class="lv">Lv{foe["level"]}</td>'
                    f'<td class="num">{foe.get("hp", 0):,}</td><td class="num">{foe.get("atk", 0):,}</td>'
                    + (f'<td class="num">{foe.get("def", 0):,}</td>' if show_def else "")
                    + f'<td class="num">{foe.get("poise", 0):,}</td><td class="rs">{res_html(foe)}</td></tr>'
                    + (f'<tr class="bn"><td colspan="{7 if show_def else 6}">{notes}</td></tr>' if notes else "")
                )
        numbers = 3 if show_def else 2
        head = (
            '<colgroup><col class="c-df"><col class="c-ei"><col class="c-fe"><col class="c-lv">' + '<col class="c-num">' * numbers + '<col class="c-po"><col></colgroup>'
            '<tr><th>难度</th><th></th><th>敌人</th><th>等级</th><th class="num">生命值</th><th class="num">攻击力</th>'
            + ('<th class="num">防御力</th>' if show_def else "")
            + '<th class="num">失衡值上限</th><th>抗性</th></tr>'
        )
        number = f'<span class="no">{group["no"]}</span>' if group.get("no") else ""
        where = escape(group.get("series") or group["mode"]) + (f" · 第{group['no']}关" if group.get("no") else "")
        small = f'<small class="cjk">{where}</small>'
        sections.append(f'<div class="ef-sec"><h3>{number}{escape(group["name"])}{small}</h3>{mechanics}<table>{head}{"".join(rows)}</table></div>')
    notes = []
    if len(same_def) == 1:
        notes.append(f"防御力均为 {next(iter(same_def))}")
    notes.append("数值为敌人在本关卡内的最终属性，已包含每行下方列出的出生加成（该敌人自带）和关卡加成；抗性越高，受到该类伤害越少")
    if plain:
        notes.append("带 * 的敌人不在关卡的固定刷怪配置中（多为战斗中召唤），按其自身属性显示")
    return _page(
        theme,
        theme.head(kicker, title, chips),
        "".join(sections) + f'<div class="note">{"；".join(notes)}</div>',
        ("多关一起看时只列出最高难度的机制，其他难度发 /敌人 关卡名 · " if brief else "")
        + f"关卡数据 AKEData · 数据版本 {_version(version)}",
    )


def leader_html(theme, leader: dict, icon: str, version: str) -> str:
    """领袖敌人：背景、特性，以及它在危境挑战各级的默认属性。"""
    rows = []
    for no, lv in enumerate(leader["levels"]):
        rows.append(
            f'<tr class="{"top" if not no else ""}"><td class="tr">{escape(lv["tier"] or "—")}</td><td class="sg">{escape(lv["stage"] or "没有专属挑战")}</td>'
            f'<td class="lv">Lv{lv["level"]}</td><td class="num">{lv.get("hp", 0):,}</td><td class="num">{lv.get("atk", 0):,}</td>'
            f'<td class="num">{lv.get("poise", 0):,}</td><td class="rs">{res_html(lv)}</td></tr>'
        )
    head = (
        '<colgroup><col style="width:84px"><col style="width:230px"><col class="c-lv"><col class="c-num"><col class="c-num"><col style="width:110px"><col></colgroup>'
        '<tr><th>难度</th><th>挑战</th><th>等级</th><th class="num">生命值</th><th class="num">攻击力</th><th class="num">失衡值上限</th><th>抗性</th></tr>'
    )
    traits = "".join(f'<div class="trait"><span class="no">{n}</span><div>{escape(t)}</div></div>' for n, t in enumerate(leader["traits"], 1))
    lore = f'<div class="lore">{escape(leader["desc"])}</div>' if leader["desc"] else ""
    defense = {lv.get("def") for lv in leader["levels"]}
    notes = ["默认属性：敌人自身在该等级的数值，不含任何关卡加成"]
    if len(defense) == 1:
        notes.append(f"防御力均为 {defense.pop()}")
    if not leader["challenge"]:
        notes.append(f"这个敌人没有自己的危境挑战（多为其他战斗的一部分），按 Lv{leader['levels'][0]['level']} 显示")
    notes.append("在战争回响、影拓丰碑里的数值会被关卡加成改变，请发 /敌人 关卡名")
    chips = '<span class="live">领袖敌人</span>' + (f'<span>危境挑战 · 共 {len(leader["levels"])} 级</span>' if leader["challenge"] else "")
    body = (
        f'<div class="boss"><div class="face">{_img(icon, PLACEHOLDER)}</div>'
        f'<div class="ef-sec about"><h3>敌人特性</h3>{lore}{traits or '<div class="trait dim">暂无特性说明</div>'}</div></div>'
        f'<div class="ef-sec"><h3>各级属性</h3><table>{head}{"".join(rows)}</table></div>'
        f'<div class="note">{"；".join(notes)}</div>'
    )
    return _page(theme, theme.head("Arknights: Endfield · Leader Enemy", escape(leader["name"]), chips), body,
                 f"敌人数据 AKEData · 数据版本 {_version(version)}")


def _version(version: str) -> str:
    return f'<span class="ef-num">{escape(version)}</span>'


# 长图底部的说明板（见 ef_theme.foot）：敌人数值是怎么算出来的。
ENEMY_NOTES = (
    "<b>关卡内数值 = 基础数值 ×（1 + 出生加成）×（1 + 关卡加成）</b>，固定数值的加成（如 失衡值上限 +40）直接相加",
    "<b>出生加成</b>是这只敌人自带的；<b>关卡加成</b>是本关卡额外给的，同一只敌人换一关数值就不同",
    "<b>失衡值上限</b>越高越难打进失衡；<b>抗性</b>越高，受到该属性的伤害越少",
    "「五种属性」指 物理、灼热、电磁、寒冷、自然；表里的数值已是最终值，不需要再自己乘加成",
)

RICH_CSS = ""  # 游戏的文字颜色和术语图标（endfield_wiki.rich_css），生成页面前设置


def _page(theme, head: str, body: str, foot: str) -> str:
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{theme.css()}{CSS % WIDTH}{RICH_CSS}</style></head><body class="ef">'
        + head
        + body
        + theme.foot(foot, notes=ENEMY_NOTES, title="数值怎么读")
        + "</body></html>"
    )
