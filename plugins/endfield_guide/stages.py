"""影拓丰碑和战争回响的关卡：游戏内顺序，机制和敌人资料页（含领袖敌人）。

AKEData 数据表里影拓丰碑各关的顺序与游戏内不同，取自 echoes.py 从森空岛保存的 layout。
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta, timezone
from html import escape

from plugins.endfield_wiki.data import BALANCED_RESISTANCES, ENEMY_RESISTANCES, LEADER, TERMS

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

ELEMENTS = tuple(name for attr, name in ENEMY_RESISTANCES if attr in BALANCED_RESISTANCES)  # 关卡会一起拉平的那几种
WIDTH = 860  # 手机上铺满屏宽时正文约 8pt；再宽，小字就看不清了
WIDE = 3  # 难度比这么多还多时，数值表放到敌人下面，占满一行
TALL = 5  # 难度比这么多还多时，横着排放不下，一行写一个难度

# 立绘后面的刻度盘，照官网「世界观资料」那一屏
RING = """<svg class="ring" viewBox="-170 -170 340 340"><g fill="none" stroke="#fff"><circle r="128" stroke-opacity=".28"/>
<circle r="152" stroke-opacity=".5" stroke-width="7" stroke-dasharray="1.6 14.32"/>
<g stroke="#c9c9c9" stroke-width="6"><path d="M-46-145A152 152 0 0 0-145-46"/><path d="M118 96A152 152 0 0 0 150 22"/><path d="M-98 116A152 152 0 0 0-30 149"/></g></g></svg>"""

CSS = """
body { width: %dpx; padding: 20px; }
.ef-head h1 { font-size: 42px; }
.ef-head p { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 12px; }
.ef-head p span { font-size: 17px; padding: 3px 12px; background: var(--ef-chip); color: var(--ef-ink); }
.ef-head p span.live { background: var(--ef-yellow); color: var(--ef-on); }
i { font-style: normal; }
.dim { color: var(--ef-faint); }
.up, .key { font-weight: 700; color: var(--ef-yellow); }
.down { font-weight: 700; color: var(--ef-red); }
.info { color: var(--ef-sub); }

/* 一关：左边是名字和机制，右边是最难打的那个敌人的立绘 */
.stage { position: relative; margin-top: 20px; padding-bottom: 6px; background: var(--ef-panel); overflow: hidden; }
.stage:before { content: ""; position: absolute; left: 0; top: 0; width: 100%%; height: 3px; background: var(--ef-chip); }
.stage:after { content: ""; position: absolute; left: 0; top: 0; width: 96px; height: 4px; background: var(--ef-strip); }
.top { position: relative; min-height: 262px; padding: 20px 20px 14px 22px; }
.top:before { content: ""; float: right; width: 250px; height: 236px; }  /* 给立绘让位；机制长的，下面几行铺满 */
.ghost { position: absolute; left: 270px; top: -20px; font: 700 180px/1 var(--ef-num); letter-spacing: -6px; color: rgba(255, 255, 255, .035); }
.art { position: absolute; right: 18px; top: 8px; width: 246px; height: 246px; }
.art .ring { position: absolute; left: 0; top: 0; width: 246px; height: 246px; opacity: .55; }
.art img { position: absolute; left: 16px; top: 16px; width: 214px; height: 214px; object-fit: contain;
  -webkit-mask-image: radial-gradient(circle closest-side, #000 82%%, transparent 104%%); }  /* 有的立绘在图边上是切断的 */
.top > * { position: relative; }
.top > .ghost, .top > .art { position: absolute; }
.top h2 { margin-top: 4px; font-size: 32px; line-height: 42px; font-weight: 900; }
.top h2 small { margin-left: 12px; font-size: 17px; font-weight: 400; color: var(--ef-sub); white-space: nowrap; }
.mech { position: relative; min-height: 30px; margin-top: 14px; }
.mech .dt { position: absolute; left: 0; top: 2px; min-width: 62px; padding: 3px 8px; text-align: center; font-size: 16px; font-weight: 900; background: var(--ef-chip); }
.mech.goal .dt { background: var(--ef-lit); color: var(--ef-yellow); box-shadow: inset 0 2px 0 var(--ef-yellow); }
.mech .desc { margin-left: 76px; font-size: 18px; line-height: 1.65; }
.mech .sb { margin-top: 6px; padding-top: 6px; border-top: 1px dashed var(--ef-line); }
.mech .sb b { margin-right: 8px; }

/* 一个敌人：是谁、抗性、加成，右边各难度并排 */
.foe { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 12px 16px; align-items: center; margin: 0 20px; padding: 14px 0; border-top: 1px solid var(--ef-line); }
.foe.wide { grid-template-columns: minmax(0, 1fr); }
.who { display: flex; gap: 14px; align-items: center; min-width: 0; }
.who .face { flex: none; width: 76px; height: 76px; background: radial-gradient(circle at 50%% 40%%, #4a4a4a, var(--ef-panel-2)); border-bottom: 3px solid var(--ef-edge); }
.who .face img, .who .face .ph { display: block; width: 76px; height: 73px; object-fit: contain; }
.who h4 { font-size: 23px; line-height: 30px; font-weight: 900; }
.foe.wide .who > div:last-child { flex: 1; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 22px; }
.res { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 12px; margin-top: 5px; font-size: 17px; color: var(--ef-sub); }
.res span { display: inline-flex; align-items: center; gap: 5px; }
.res img { width: 21px; height: 21px; }
.res .all { gap: 2px; }
.res b { margin-left: 3px; font: 700 20px/20px var(--ef-num); color: var(--ef-ink); }
.bonus { margin-top: 6px; font-size: 16px; line-height: 24px; color: var(--ef-sub); }
.bonus span { white-space: nowrap; }
.bonus i { margin-right: 6px; padding: 1px 6px; font-size: 15px; background: var(--ef-chip); color: var(--ef-ink); }
table { border-collapse: separate; border-spacing: 3px 0; }
.wide table { width: 100%%; table-layout: fixed; }
th, td { padding: 0 10px; text-align: right; white-space: nowrap; }
.wide th, .wide td { padding: 0 8px; }
th { height: 36px; font-size: 18px; font-weight: 900; background: var(--ef-chip); }
th small { margin-left: 6px; font: 600 15px var(--ef-num); color: var(--ef-sub); }
td { height: 36px; min-width: 116px; font: 600 21px/22px var(--ef-num); letter-spacing: .3px; background: var(--ef-panel-2); border-bottom: 1px solid var(--ef-panel); }
.wide td { min-width: 0; font-size: 20px; }
th:first-child, td:first-child { min-width: 0; padding: 0 8px 0 0; text-align: left; font: 400 16px var(--ef-cjk); color: var(--ef-sub); background: none; border: 0; }
.wide th:first-child { width: 92px; }
td.hp { height: 42px; }
.wide .tall td { font-size: 21px; padding: 0 14px; }
.tall tr:first-child th { font-size: 16px; font-weight: 400; color: var(--ef-sub); padding: 0 14px; }
.tall tr + tr th { width: 128px; padding: 0 12px; text-align: left; font-size: 18px; font-weight: 900; color: var(--ef-ink); background: var(--ef-chip); border-bottom: 1px solid var(--ef-panel); }
.tall tr:first-child th:first-child { width: 128px; }
.tall td.hp { height: 38px; }
.tall td.hp u { margin-top: 2px; }
td u { display: block; height: 3px; margin-top: 4px; background: linear-gradient(90deg, #d9d9d9 var(--hp), var(--ef-off) var(--hp)); }
/* 最高的难度和资料卡里专三那一列一样 */
.last { background: var(--ef-lit); color: var(--ef-yellow); }
th.last { box-shadow: inset 0 3px 0 var(--ef-yellow); }
.tall tr + tr th.last { color: var(--ef-yellow); background: var(--ef-lit); box-shadow: inset 3px 0 0 var(--ef-yellow); }
th.last small { color: var(--ef-yellow); }
td.last u { background: linear-gradient(90deg, var(--ef-yellow) var(--hp), var(--ef-off) var(--hp)); }

.note { font-size: 16px; color: var(--ef-sub); margin-top: 14px; line-height: 1.6; }
.ef-tail .ln { font-size: 17px; }
.ef-foot { font-size: 15px; }
.lore { margin-top: 12px; font-size: 18px; line-height: 1.7; color: var(--ef-sub); }
.trait { display: flex; gap: 12px; margin-top: 12px; font-size: 18px; line-height: 1.65; }
.trait b { flex: none; min-width: 26px; height: 26px; margin-top: 1px; text-align: center; font: 700 17px/26px var(--ef-num); background: var(--ef-chip); }
"""

PLACEHOLDER = '<i class="ph"></i>'


def _img(src: str, missing: str = "") -> str:
    return f'<img src="{escape(src)}">' if src else missing


def _element(name: str) -> str:
    from plugins.endfield_roster.page import ELEMENT_ICON, ICONS  # 用到时再取：不依赖插件的加载顺序

    return _img((ICONS / "property" / f"{ELEMENT_ICON[name]}.png").as_uri()) if name in ELEMENT_ICON else escape(name)


def res_html(foe: dict) -> str:
    """一个敌人的抗性；关卡把五种属性抗性拉平时合并为一个数字。"""
    res = dict(foe.get("res", []))
    if not res:
        return '<span class="dim">没有抗性</span>'
    said = []
    if ELEMENTS[0] in res and len({res.get(element) for element in ELEMENTS}) == 1:
        said.append(f'<span class="all">{"".join(map(_element, ELEMENTS))}<b>{res[ELEMENTS[0]]}</b></span>')
        res = {label: value for label, value in res.items() if label not in ELEMENTS}
    said += [f"<span>{_element(label)}<b>{value}</b></span>" for label, value in res.items()]
    return "抗性" + "".join(said)


def _per_difficulty(said: list[tuple[str, str]]) -> str:
    """各难度的一句话；都一样时只写一句，不一样的注明是哪几个难度。"""
    where: dict[str, list[str]] = {}
    for difficulty, text in said:
        where.setdefault(text, []).append(difficulty)
    if len(where) == 1:
        return next(iter(where))
    return "　".join(f"{escape('、'.join(names))}：{text or '无'}" for text, names in where.items())


def _bonuses(found: list[tuple[str, dict]]) -> str:
    """敌人数值里已经包含的加成：它自带的和关卡给的。"""
    rows = []
    for key, label in (("born", "出生加成"), ("buff", "关卡加成")):
        said = [(difficulty, "　".join(f"<span>{escape(note)}</span>" for note in foe.get(key) or [])) for difficulty, foe in found]
        if any(text for _, text in said):
            rows.append(f'<div class="bonus"><i>{label}</i>{_per_difficulty(said)}</div>')
    return "".join(rows)


def _numbers(columns: list[str], foes: list[dict | None], names: dict[str, str]) -> str:
    """数值表：一列一个难度（难度太多时一行一个），最后一个是最高的；这个难度没有这个敌人时写一横。"""
    most = max((foe.get("hp", 0) for foe in foes if foe), default=0) or 1
    last = len(columns) - 1 if len(columns) > 1 else -1

    def cell(key: str, no: int, foe: dict | None) -> str:
        css = " ".join(filter(None, (key == "hp" and "hp", no == last and "last")))
        value = f"{foe.get(key, 0):,}" if foe else "—"
        bar = f'<u style="--hp:{max(2, round(foe.get("hp", 0) / most * 100))}%"></u>' if foe and key == "hp" and last > 0 else ""
        return f'<td class="{css}">{value}{bar}</td>'

    if len(columns) > TALL:
        head = "".join(f"<th>{name}</th>" for name in names.values())
        rows = "".join(
            f'<tr><th class="{"last" if no == last else ""}">{column}</th>{"".join(cell(key, no, foe) for key in names)}</tr>'
            for no, (column, foe) in enumerate(zip(columns, foes)))
        return f'<table class="tall"><tr><th></th>{head}</tr>{rows}</table>'
    head = "".join(f'<th class="{"last" if no == last else ""}">{column}</th>' for no, column in enumerate(columns))
    rows = "".join(f'<tr><td>{name}</td>{"".join(cell(key, no, foe) for no, foe in enumerate(foes))}</tr>' for key, name in names.items())
    return f"<table><tr><th></th>{head}</tr>{rows}</table>"


def _art(src: str) -> str:
    return f'<div class="art">{RING}{_img(src)}</div>'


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
            text += f'<div class="sb"><b>{escape(GAME_TERMS["buff"])}</b>{stage["special_buff"]}</div>'
        if blocks and blocks[-1][1] == text:
            blocks[-1][0].append(stage["difficulty"])
        else:
            blocks.append(([stage["difficulty"]], text))
    rows = "".join(f'<div class="mech"><span class="dt">{"<br>".join(escape(d) for d in names)}</span><div class="desc">{text}</div></div>' for names, text in blocks)
    goals = "".join(f'<div class="mech goal"><span class="dt">{escape(GAME_TERMS["goal"])}</span><div class="desc">{escape(s["difficulty"])}难度：{escape(s["extra_goal"])}</div></div>' for s in stages if s.get("extra_goal"))
    return rows + goals  # 附加目标单独成行，所以机制相同的难度仍可合用一块


def _by_enemy(stages: list[dict]) -> list[list[dict | None]]:
    """每个敌人一行，各难度的它排成一列；同名的按第几个对上，这个难度没有的是 None。"""
    rows: dict[tuple[str, int], list[dict | None]] = {}
    for column, stage in enumerate(stages):
        seen: Counter[str] = Counter()
        for foe in stage["enemies"]:
            rows.setdefault((foe["name"], seen[foe["name"]]), [None] * len(stages))[column] = foe
            seen[foe["name"]] += 1
    return list(rows.values())


def _enemy(stages: list[dict], foes: list[dict | None], names: dict[str, str], icons: dict[str, str], alone: bool) -> str:
    """alone：这一关只有它，立绘已经在上面了。"""
    found = [(stage["difficulty"], foe) for stage, foe in zip(stages, foes) if foe]
    foe = found[-1][1]
    star = " *" if any(one.get("plain") for _, one in found) else ""
    face = "" if alone else f'<div class="face">{_img(icons.get(foe.get("icon", ""), ""), PLACEHOLDER)}</div>'
    resistance = _per_difficulty([(difficulty, res_html(one)) for difficulty, one in found])
    columns = [f'{escape(stage["difficulty"])}<small>LV {foe["level"] if foe else stage["recommend_lv"]}</small>' for stage, foe in zip(stages, foes)]
    if any(foe and foe["level"] != stage["recommend_lv"] for stage, foe in zip(stages, foes)):  # 分级的丰碑里有几级的敌人比推荐的高
        foes = [foe and foe | {"recommend": stage["recommend_lv"]} for stage, foe in zip(stages, foes)]
        names = names | {"recommend": "推荐等级"}
    return (
        f'<div class="foe{" wide" if len(stages) > WIDE else ""}"><div class="who">{face}<div>'
        f'<h4>{escape(foe["name"])}{star}</h4><div class="res">{resistance}</div>{_bonuses(found)}</div></div>'
        f"{_numbers(columns, foes, names)}</div>"
    )


def enemies_html(theme, kicker: str, title: str, chips: str, groups: list[dict], difficulty: str | None, icons: dict[str, str], version: str) -> str:
    """机制和敌人属性：每关一块，包含所有难度（或只有 `difficulty`）。

    多关且未指定难度时，为了让图短一些只写最高难度的机制；
    敌人的数值仍列出所有难度。
    """
    brief = len(groups) > 1 and difficulty is None
    chosen = [[s for s in group["stages"] if difficulty in (None, s["difficulty"])] or group["stages"] for group in groups]
    foes = [foe for stages in chosen for s in stages for foe in s["enemies"]]
    defenses = {foe.get("def") for foe in foes}
    names = {"hp": "生命值", "atk": "攻击力"} | ({"def": "防御力"} if len(defenses) > 1 else {}) | {"poise": "失衡值上限"}
    sections = []
    for group, stages in zip(groups, chosen):
        rows = _by_enemy(stages)
        number = f"{group['no']:02}" if group.get("no") else ""  # 单独查一关战争回响时不知道是第几关
        where = escape(group.get("series") or group["mode"]) + (f" · 第{group['no']}关" if group.get("no") else "")
        boss = max(stages[-1]["enemies"], key=lambda foe: foe.get("hp", 0), default={})  # 立绘用血最多的那个
        sections.append(
            f'<div class="stage"><div class="top"><div class="ghost">{number}</div>{_art(icons.get(boss.get("icon", ""), ""))}'
            f'<div class="ef-kick">Stage {number}</div><h2>{escape(group["name"])}<small>{where}</small></h2>'
            f'{_mechanics(stages[-1:] if brief else stages, stepwise=bool(group.get("tiered")))}</div>'
            f'{"".join(_enemy(stages, row, names, icons, len(rows) == 1) for row in rows)}</div>'
        )
    notes = []
    if len(defenses) == 1:
        notes.append(f"防御力均为 {next(iter(defenses))}")
    notes.append("数值为敌人在本关卡内的最终属性，已包含写出的出生加成（该敌人自带）和关卡加成；抗性越高，受到该类伤害越少")
    if any(foe.get("plain") for foe in foes):
        notes.append("带 * 的敌人不在关卡的固定刷怪配置中（多为战斗中召唤），按其自身属性显示")
    return _page(
        theme,
        theme.head(kicker, title, chips),
        "".join(sections) + f'<div class="note">{"；".join(notes)}</div>',
        ("多关一起看时只列出最高难度的机制，其他难度发 /敌人 关卡名 · " if brief else "")
        + f"关卡数据 AKEData · 数据版本 {_version(version)}",
    )


def leader_html(theme, leader: dict, icon: str, version: str) -> str:
    """领袖敌人或头目敌人：背景、特性，以及它在自己的挑战各级的默认属性。"""
    levels, kind = leader["levels"], leader.get("kind") or LEADER
    traits = "".join(f'<div class="trait"><b>{n}</b><div>{escape(t)}</div></div>' for n, t in enumerate(leader["traits"], 1))
    lore = f'<div class="lore">{escape(leader["desc"])}</div>' if leader["desc"] else ""
    defense = {lv.get("def") for lv in levels}
    notes = ["默认属性：敌人自身在该等级的数值，不含任何关卡加成"]
    if len(defense) == 1:
        notes.append(f"防御力均为 {defense.pop()}")
    if not leader["challenge"]:
        part = "（多为其他战斗的一部分）" if kind == LEADER else ""
        notes.append(f"这个敌人没有自己的专属挑战{part}，按 Lv{levels[0]['level']} 显示")
    notes.append("在战争回响、影拓丰碑里的数值会被关卡加成改变，请发 /敌人 关卡名")
    challenge = escape(leader.get("challenge_name") or "专属挑战")
    chips = f'<span class="live">{escape(kind)}</span>' + (f'<span>{challenge} · 共 {len(levels)} 级</span>' if leader["challenge"] else "")
    columns = [f'{escape(lv["tier"] or "—")}<small>LV {lv["level"]}</small>' for lv in levels]
    stages = "".join(f"<span>{escape(lv['tier'])} {escape(lv['stage'])}</span>" for lv in levels if lv["tier"] and lv["stage"])
    resistance = _per_difficulty([(lv["tier"] or f"Lv{lv['level']}", res_html(lv)) for lv in levels])
    body = (
        f'<div class="stage"><div class="top">{_art(icon)}<div class="ef-kick">Traits</div><h2>敌人特性</h2>{lore}'
        f'{traits or '<div class="trait dim">暂无特性说明</div>'}</div>'
        f'<div class="foe{" wide" if len(levels) > WIDE else ""}"><div class="who"><div><h4>各级属性</h4><div class="res">{resistance}</div>'
        f'<div class="res">{stages or "没有专属挑战"}</div></div></div>'
        f'{_numbers(columns, levels, {"hp": "生命值", "atk": "攻击力", "poise": "失衡值上限"})}</div></div>'
        f'<div class="note">{"；".join(notes)}</div>'
    )
    return _page(theme, theme.head(f"Arknights: Endfield · {'Leader Enemy' if kind == LEADER else 'Enemy'}", escape(leader["name"]), chips), body,
                 f"敌人数据 AKEData · 数据版本 {_version(version)}")


def _version(version: str) -> str:
    return f'<span class="ef-num">{escape(version)}</span>'


# 长图底部的说明板（见 ef_theme.foot）：敌人数值是怎么算出来的。
ENEMY_NOTES = (
    "<b>关卡内数值 = 基础数值 ×（1 + 出生加成）×（1 + 关卡加成）</b>，固定数值的加成（如 失衡值上限 +40）直接相加",
    "<b>出生加成</b>是这只敌人自带的；<b>关卡加成</b>是本关卡额外给的，同一只敌人换一关数值就不同",
    "<b>失衡值上限</b>越高越难打进失衡；<b>抗性</b>越高，受到该属性的伤害越少",
    f"抗性的{'零一二三四五六七八九'[len(ELEMENTS)]}个图标依次是 {'、'.join(ELEMENTS)}；表里的数值已是最终值，不需要再自己乘加成",
)

# 生成页面前照资料库设置：游戏的文字颜色和术语图标（endfield_wiki.rich_css），战争回响里几样东西的叫法
RICH_CSS = ""
GAME_TERMS = TERMS


def _page(theme, head: str, body: str, foot: str) -> str:
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{theme.css()}{CSS % WIDTH}{RICH_CSS}</style></head><body class="ef">'
        + head
        + body
        + theme.foot(foot, notes=ENEMY_NOTES, title="数值怎么读")
        + "</body></html>"
    )
