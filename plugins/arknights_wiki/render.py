"""明日方舟干员资料卡，图片只使用已经缓存的本地地址。"""

from __future__ import annotations

import re
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

from loguru import logger

from plugins import ark_theme
from plugins.ark_tables import numeral

from .data import MASTERY, STATS, TRIGGER, phase_name, version_label

WIDTH = 860
KICKER = "Rhodes Island · Operator File"
ATTRIBUTES = "属性"
TRUST = "{phase} Lv.{level} · 含满信赖加成"
SECONDS = "秒"
RANGE = "攻击范围"
TALENTS = "天赋"
SKILLS = "技能"
MODULES = "模组"
GRADE = "{} 级"
POTENTIAL = "潜能"
LOGISTICS = "后勤技能"
TRAIT = "特性"
SP = "初始 <b>{initial}</b> · 消耗 <b>{cost}</b>"
SP_SEPARATOR = " · "
DURATION = "持续 <b>{seconds:g}</b> 秒"
MEMBERS = "练度统计"
ACCOUNTS = "统计 {n} 个账号"
TOO_FEW = "持有这名干员的账号不足 3 个，暂无统计。"
OWNED = "持有率"
HOLDERS = "{n} 个账号"
AMONG_HOLDERS = "持有者中"
MAXED = "满级"
ELITE_MAXED = "精{}满级"
FULL = "满潜"
DEFAULT = "常带"
UNLOCKED = "已解锁"
MODULE_LEVEL = "{}级"
NOTE = "统计自已绑定用户的明日方舟账号，每天更新；只有汇总比例。"
SOURCE = "数据来源 PRTS（prts.wiki）"
MEMBER_SOURCE = "练度统计来自森空岛"
VERSION = "数据版本 {version}"
STAMP = "生成时间 {time}"
TAG = re.compile(r"<([@$][^<>]+|/)>")
CSS = """
body.ak { width: %dpx; padding: 20px; }
.ak-head.op { display: flex; gap: 18px; padding: 20px 22px 30px 32px; }
.op .code { position: static; flex: none; font-size: 15px; }
.op .ava { flex: none; width: 168px; height: 168px; background: #0b0b0d; border: 1px solid var(--ak-line-2); border-bottom: 4px solid var(--rar); }
.op .ava img { width: 100%%; height: 100%%; display: block; }
.op .inf { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.op h1 { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 12px; font-size: 40px; margin-top: 2px; }
.op h1 span { font-family: var(--ak-num); font-size: 22px; font-weight: 600; letter-spacing: 1px; color: var(--ak-sub); }
.op .stars { font-size: 19px; letter-spacing: 4px; color: var(--rar); }
.op .meta { margin-top: 8px; display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.op .prof { display: inline-flex; align-items: center; gap: 7px; margin-right: 6px; font-size: 17px; font-weight: 900; color: #fff; }
.op .prof img { width: 24px; height: 24px; }
.ak-tag { font-size: 15px; line-height: 22px; font-weight: 400; white-space: nowrap; }
.ak-sec > h3 small { font-size: 16px; }
.op .facts { margin-top: 8px; font-size: 15px; color: var(--ak-sub); }
.op .trait { margin-top: 6px; font-size: 17px; line-height: 1.6; }
.op .trait b { margin-right: 12px; font-weight: 400; color: var(--ak-sub); }
.attr { display: flex; }
.stats { flex: 1; display: grid; grid-template-columns: repeat(4, 1fr); }
.stat { display: grid; align-content: center; text-align: center; padding: 10px;
  border-right: 1px solid var(--ak-line); border-top: 1px solid var(--ak-line); }
.stat:nth-child(-n+4) { border-top: 0; }
.stat span, .range span { font-size: 16px; color: var(--ak-sub); }
.stat b { font-family: var(--ak-num); font-size: 30px; font-weight: 600; color: #fff; }
.stat b small { margin-left: 4px; font-family: var(--ak-cjk); font-size: 15px; font-weight: 400; color: var(--ak-sub); }
.range { flex: none; min-width: 170px; padding: 8px 12px; display: grid;
  place-content: center; justify-items: center; gap: 6px; }
.grid { display: grid; gap: 3px; }
.grid i { display: block; width: 22px; height: 22px; }
.grid i.on { border: 2px solid var(--ak-faint); }
.grid i.me { background: var(--ak-blue); }
.row { display: flex; gap: 12px; padding: 12px 14px; border-top: 1px solid var(--ak-line); }
h3 + .row { border-top: 0; }
.row .ic { position: relative; flex: none; width: 64px; height: 64px; background: #0b0b0d;
  border: 1px solid var(--ak-line-2); }
.row .ic img { width: 100%%; height: 100%%; display: block; }
.row .ic u { position: absolute; left: -1px; top: -1px; width: 20px; line-height: 20px; text-align: center; text-decoration: none;
  font-family: var(--ak-num); font-size: 15px; font-weight: 600; color: #fff; background: var(--ak-blue-2); }
.row .ic.mod { padding: 8px; }
.row .bd { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.row .nm { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 19px; font-weight: 900; color: #fff; }
.row .sp, .row .chips { margin-left: auto; font-size: 16px; font-weight: 400; color: var(--ak-sub); }
.row .sp b { margin: 0 2px; font-family: var(--ak-num); font-size: 19px; font-weight: 600; color: #fff; }
.chip { margin-left: 12px; white-space: nowrap; }
.chip b { margin-left: 5px; font-family: var(--ak-num); font-size: 18px; font-weight: 600; color: var(--ak-blue); }
.ds { margin-top: 6px; font-size: 17px; line-height: 1.6; text-wrap: pretty; }
.ds.sub { color: var(--ak-sub); }
.ds .ak-tag { margin-right: 4px; vertical-align: 1px; }
.term { color: #00b0ff; border-bottom: 1px dotted #00b0ff; }
.pots { display: grid; grid-template-columns: repeat(5, 1fr); }
.pot { padding: 10px 12px; font-size: 17px; line-height: 1.5; border-left: 1px solid var(--ak-line); }
.pot:first-child { border-left: 0; }
.pot span { display: block; margin-bottom: 2px; font-size: 15px; color: var(--ak-blue); }
.kpis { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; border-bottom: 1px solid var(--ak-line); }
.kpi { padding: 10px 12px; border-left: 1px solid var(--ak-line); }
.kpi:first-child { border-left: 0; }
.kpi span { display: block; font-size: 16px; color: var(--ak-sub); }
.kpi b { font-family: var(--ak-num); font-size: 34px; font-weight: 600; color: var(--ak-blue); }
.kpi small { margin-left: 8px; font-size: 15px; color: var(--ak-sub); white-space: nowrap; }
.ak-sec.hot { border-color: var(--ak-blue-2); border-top: 3px solid var(--ak-blue); }
.ak-sec.hot > h3 { background: linear-gradient(90deg, rgba(28,167,230,.28), var(--ak-panel) 72%%); }
.ak-sec.hot > h3 small.cjk { color: #fff; }
.pc.top b { color: var(--ak-yellow); }
.pc.top s { background: var(--ak-yellow); }
.pct { width: 100%%; table-layout: fixed; border-collapse: collapse; }
.pct + .pct { border-top: 1px solid var(--ak-line-2); }
.pct th { padding: 7px 16px; text-align: left; font-size: 16px; font-weight: 400; color: var(--ak-sub); }
.pct th:nth-child(n+2) { width: 30%%; }
.pct td { padding: 7px 16px; font-size: 17px; border-top: 1px solid var(--ak-line); overflow-wrap: anywhere; }
.pct td .ak-tag { margin-left: 8px; vertical-align: 1px; }
.pc b { display: inline-block; width: 58px; vertical-align: middle; font: 600 20px var(--ak-num); color: #fff; }
.pc i { display: inline-block; width: calc(100%% - 58px); height: 4px; vertical-align: middle; background: var(--ak-line); }
.pc s { display: block; height: 4px; background: var(--ak-blue); }
.hint { padding: 9px 16px; font-size: 15px; color: var(--ak-sub); border-top: 1px solid var(--ak-line); }
.ak-foot { font-size: 15px; }
""" % WIDTH


def rich(text: str, colors: dict) -> str:
    """按嵌套顺序闭合游戏标记，尖括号包住的中文是正文。"""
    parts = []
    start = 0
    closing = []
    for match in TAG.finditer(text):
        parts.append(escape(text[start:match.start()]))
        start = match.end()
        tag = match[1]
        if tag == "/":
            if closing:
                parts.append(closing.pop())
            continue
        color = colors.get(tag[1:], "")
        if tag.startswith("$"):
            opening = '<span class="term">'
        elif re.fullmatch("#[a-fA-F0-9]{6,8}", color):
            tone = "var(--ak-blue)" if color.lower() == "#0098dc" else color
            opening = f'<span style="color:{tone}">'
        else:
            opening = ""
        parts.append(opening)
        closing.append("</span>" if opening else "")
    parts.append(escape(text[start:]))
    # 有些技能说明缺少末尾的闭合标记，不能让样式延伸到下一条技能。
    parts.extend(reversed(closing))
    return "".join(parts).replace("\\n", "<br>").replace("\n", "<br>")


def _image(images: dict, key: str) -> str:
    src = images.get(key)
    return f'<img src="{escape(src)}">' if src else ""


def _tag(text: str, blue: bool = False) -> str:
    return f'<span class="ak-tag{" b" if blue else ""}">{escape(text)}</span>'


def _head(op: dict, colors: dict, images: dict) -> str:
    marks = "".join(_tag(t) for t in [op["position"], *op["tags"]])
    rarity = op["rarity"]
    job = f'{_image(images, "job")}{escape(op["profession"])} · {escape(op["branch"])}'
    facts = " · ".join(filter(None, (op["team"], op["obtain"])))
    eng = f'<span>{escape(op["eng"])}</span>' if op["eng"] and op["eng"] != op["name"] else ""
    return f"""<div class="ak-head op" style="--rar:{ark_theme.rarity_color(rarity)}">
<i class="ak-corner tl"></i><i class="ak-corner br"></i>
<div class="ava">{_image(images, "avatar")}</div>
<div class="inf"><div class="k">{KICKER}</div>
<h1>{escape(op["name"])}{eng}</h1>
<div class="stars">{"★" * rarity}</div>
<div class="meta"><span class="prof">{job}</span>{marks}</div>
<div class="facts">{escape(facts)}</div>
<div class="trait"><b>{TRAIT}</b>{rich(op["trait"], colors)}</div></div>
<div class="code"><b>{escape(op["displayNumber"])}</b>{escape(op["icon"].upper())}</div></div>"""


def _section(title: str, body: str, note: str = "", hot: bool = False) -> str:
    if not body:
        return ""
    right = f'<small class="cjk">{note}</small>' if note else ""
    return f'<section class="ak-sec{" hot" if hot else ""}"><h3>{title}{right}</h3>{body}</section>'


def _board(grids: list[list[int]]) -> str:
    coords = {(r, c) for r, c in grids} | {(0, 0)}
    rows, cols = zip(*coords)
    cells = []
    for r in range(max(rows), min(rows) - 1, -1):
        for c in range(min(cols), max(cols) + 1):
            css = "me" if (r, c) == (0, 0) else "on" if (r, c) in coords else ""
            cells.append(f'<i class="{css}"></i>')
    style = f"grid-template-columns:repeat({max(cols) - min(cols) + 1},22px)"
    return f'<div class="range"><div class="grid" style="{style}">{"".join(cells)}</div><span>{RANGE}</span></div>'


def _attributes(op: dict) -> str:
    cells = []
    for key, label in STATS.items():
        unit = f"<small>{SECONDS}</small>" if key in ("respawnTime", "baseAttackTime") else ""
        cells.append(f'<div class="stat"><span>{label}</span><b>{op["stats"][key]:g}{unit}</b></div>')
    body = f'<div class="attr"><div class="stats">{"".join(cells)}</div>{_board(op["range"])}</div>'
    return _section(ATTRIBUTES, body, TRUST.format(phase=phase_name(op["maxPhase"]), level=op["maxLevel"]))


def _item(title: str, labels: str, body: str, icon: str = "") -> str:
    return (f'<div class="row">{icon}<div class="bd"><div class="nm">{escape(title)}{labels}</div>'
            f'{body}</div></div>')


def _talent(row: dict, colors: dict) -> str:
    text = f'<div class="ds">{rich(row["text"], colors)}</div>'
    if "enhanced" in row:
        label = _tag(f'{POTENTIAL} {row["potential"]}')
        text += f'<div class="ds sub">{label} {rich(row["enhanced"], colors)}</div>'
    return _item(row["name"], _tag(row["phase"]), text)


def _skill(row: dict, colors: dict, images: dict, number: int) -> str:
    labels = _tag(row["level"], blue=True)
    numbers = []
    if row["trigger"] != TRIGGER["PASSIVE"]:
        if row["recovery"]:
            labels += _tag(row["recovery"])
        numbers.append(SP.format(**row))
    if row["trigger"]:
        labels += _tag(row["trigger"])
    if row["duration"] > 0:
        numbers.append(DURATION.format(seconds=row["duration"]))
    if numbers:
        labels += f'<span class="sp">{SP_SEPARATOR.join(numbers)}</span>'
    icon = f'<div class="ic">{_image(images, row["id"])}<u>{number}</u></div>'
    return _item(row["name"], labels, f'<div class="ds">{rich(row["text"], colors)}</div>', icon)


def _module(row: dict, colors: dict, images: dict) -> str:
    bonus = "".join(f'<span class="chip">{escape(k)}<b>{v:+g}</b></span>' for k, v in row["bonus"].items())
    grade = GRADE.format(row.get("maxLevel", 3))
    labels = _tag(row["type"], blue=True) + _tag(grade) + f'<span class="chips">{bonus}</span>'
    body = "".join(f'<div class="ds">{_tag(line["label"])} {rich(line["text"], colors)}</div>'
                   for line in row["changes"])
    return _item(row["name"], labels, body, f'<div class="ic mod">{_image(images, row["id"])}</div>')


def _percent(count: int, total: int) -> str:
    return "&lt;1%" if 0 < count * 100 < total else f"{count / total:.0%}"


def _kpis(op: dict, info: dict, total: int) -> str:
    n = info["owned"]
    phase = op["maxPhase"]
    values = [(OWNED, _percent(n, total), HOLDERS.format(n=n))]
    if phase:
        values.append((phase_name(phase), _percent(info["elite"], n), AMONG_HOLDERS))
    values.append((ELITE_MAXED.format(numeral(phase)) if phase else MAXED, _percent(info["maxed"], n), AMONG_HOLDERS))
    if op["maxPotentialLevel"]:
        values.append((FULL, _percent(info["full"], n), AMONG_HOLDERS))
    cells = "".join(f'<div class="kpi"><span>{label}</span><b>{rate}</b><small>{note}</small></div>'
                    for label, rate, note in values)
    return f'<div class="kpis">{cells}</div>'


def _bar(count: int, total: int, top: bool) -> str:
    width = f"{count / total:.2%}" if 0 < count * 100 < total else f"{count / total:.0%}"
    return (f'<td class="pc{" top" if top else ""}"><b>{_percent(count, total)}</b>'
            f'<i><s style="width:{width}"></s></i></td>')


def _rates(op: dict, info: dict, key: str) -> str:
    records = op[key]
    if not records:
        return ""
    if key == "skills":
        columns = {}
        levels = {r["level"] for r in records if r.get("maxMastery", r["level"] == MASTERY.format(numeral(3)))}
        if levels:
            columns["mastery"] = next(iter(levels)) if len(levels) == 1 else MAXED
        columns["default"] = DEFAULT
        title = SKILLS
    else:
        grades = {r.get("maxLevel", 3) for r in records}
        label = MODULE_LEVEL.format(numeral(grades.pop())) if len(grades) == 1 else MAXED
        columns = {"unlocked": UNLOCKED, "third": label}
        title = MODULES
    rows = []
    for record in records:
        counts = info[key].get(record["id"])
        # 升变前后共用持有数据，未观测到的技能、模组无法确定是否开放。
        if counts is None and op.get("hasForms", op["id"] != op["owner"]):
            continue
        name = escape(record["name"])
        if key == "modules":
            name += _tag(record["type"])
        rows.append((name, [(counts or {}).get(k, 0) for k in columns]))
    if not rows:
        return ""
    tops = [max(col) for col in zip(*(values for _, values in rows))]
    headings = "".join(f"<th>{label}</th>" for label in (title, *columns.values()))
    body = []
    for name, values in rows:
        cells = "".join(_bar(v, info["owned"], len(rows) > 1 and v == top) for v, top in zip(values, tops))
        body.append(f"<tr><td>{name}</td>{cells}</tr>")
    return f'<table class="pct"><thead><tr>{headings}</tr></thead><tbody>{"".join(body)}</tbody></table>'


def member_section(op: dict, stats: dict) -> str:
    """持有率以所有账号作分母，其余项目只在持有账号中计算。"""
    if stats == {}:
        return ""
    try:
        total = stats["total"]
        if type(total) is not int or total < 0:
            raise ValueError
        if not total:
            return ""
        info = stats["operators"].get(op["owner"], {"owned": 0})
        if type(info["owned"]) is not int or not 0 <= info["owned"] <= total:
            raise ValueError
        if info["owned"] < 3:
            return _section(MEMBERS, f'<div class="hint">{TOO_FEW}</div>', hot=True)
        tables = _rates(op, info, "skills") + _rates(op, info, "modules")
        body = _kpis(op, info, total) + f'<div class="tables">{tables}</div><div class="hint">{NOTE}</div>'
        return _section(MEMBERS, body, ACCOUNTS.format(n=total), hot=True)
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError) as e:
        logger.warning(f"Arknights wiki statistics unavailable: {type(e).__name__}")
        return ""


def _foot(version: str, with_stats: bool) -> str:
    stamp = STAMP.format(time=datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M"))
    line = f"{MEMBER_SOURCE} · {stamp}" if with_stats else stamp
    return ark_theme.foot(f"{SOURCE} · {VERSION.format(version=escape(version_label(version)))}<br>{line}")


def operator_html(op: dict, index: dict, images: dict, stats: dict) -> str:
    colors = index["colors"]
    members = member_section(op, stats)
    potentials = "".join(f'<div class="pot"><span>{POTENTIAL} {n}</span>{rich(t, colors)}</div>'
                         for n, t in enumerate(op["potentials"], 2))
    logistics = "".join(_item(r["name"], _tag(r["room"]) + _tag(r["unlock"]),
                              f'<div class="ds">{rich(r["text"], colors)}</div>') for r in op["logistics"])
    skills = "".join(_skill(s, colors, images, i) for i, s in enumerate(op["skills"], 1))
    return "".join([
        f'<html><head><meta charset="utf-8"><style>{ark_theme.css()}{CSS}</style></head><body class="ak">',
        _head(op, colors, images), members, _attributes(op),
        _section(TALENTS, "".join(_talent(t, colors) for t in op["talents"])),
        _section(SKILLS, skills),
        _section(MODULES, "".join(_module(m, colors, images) for m in op["modules"])),
        _section(POTENTIAL, f'<div class="pots">{potentials}</div>' if potentials else ""),
        _section(LOGISTICS, logistics), _foot(index["version"], bool(members)), "</body></html>",
    ])
