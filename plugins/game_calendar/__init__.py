"""终末地和明日方舟的活动日历及开放通知。

/zmd活动   /终末地活动 /zmd日历 ...        终末地：正在开放和即将开放的活动，以及卡池
/mrfz活动  /明日方舟活动 /粥活动 /舟日历 ... 明日方舟，内容同上
/活动      /日历                            两款游戏；先用按钮问看哪一款：其中一款，或两款都看；
                                            按钮发不出时直接发两款
/全部活动  /所有活动 /两款活动               两款游戏，不再询问
/活动通知预览 [明日方舟]  （超级用户）        下一个将开放活动的通知，只发到当前会话

每分钟看一次两边的日历：开放时间已过的活动，会在每个群发一张带截止时间的通知图。
所有时间均为 Asia/Shanghai。夜间开放的活动等免打扰时段结束后再通知。

两款游戏都读游戏内的官方公告，再加上解包的游戏数据：终末地用图鉴索引里的日历，明日方舟用 arknights.py 读的数据表。
明日方舟最下面列出「制作组通讯」里写着、还没有日子的活动（services/ark_ahead.py），正式的公告出来就移走。
终末地还会在最下面列出下个版本开什么：来自官方的新版本导览页（services/guide.py），那一版的解包到了就撤下。
每个游戏的图片都仿照该游戏自己的风格（themes.py），每一行活动都显示该活动自己的横幅
（终末地：来自 AKEData 的游戏页签图；明日方舟：官方公告里的），
下载后存着；图鉴站的网址里没有版本，游戏更新后重新下载。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Callable

import httpx

from plugins import ef_theme
from plugins import endfield_wiki as wiki
from plugins import group_notice
from plugins.endfield_wiki import data as wiki_data
from plugins.shared import write_json
from plugins.skland_ef_theme.gacha import weapon_banner
from plugins.skland_pools import POOL_CONTENT_URL, ef_gacha_pool_data
from plugins.skland_resource_resilience import renew_data
from priestess import Asked, Message, Work, answer, bot, command, finish, logger, on_message, send_buttons
from priestess.app import in_background, on_start, scheduler
from priestess.commands import COMMAND_ORDER
from priestess.paths import data_dir

from . import arknights, themes
from .schemas.arknights import Ahead
from .schemas.arknights import Snapshot as ArkSnapshot
from .schemas.endfield import Coming
from .services import ark_ahead, ark_merge, ark_sources, guide, merge, sources

CN = timezone(timedelta(hours=8))  # 北京时间
WIDTH = 860
STATE_FILE = data_dir("game_calendar") / "announced.json"
ARKNIGHTS_FILE = data_dir("game_calendar") / "arknights.json"
ARKNIGHTS_NOTICES_FILE = data_dir("game_calendar") / "arknights_notices.json"
ARKNIGHTS_SOURCE = "ArknightsGameResource 游戏解包"
ENDFIELD_FILE = data_dir("game_calendar") / "endfield_sources.json"
ENDFIELD_REFRESH_MINUTES = 30
NOT_READY = "活动数据还没有同步好，请稍后再试"
NOT_DRAWN = "活动日历生成失败，请稍后再试"
IN_PROGRESS = "进行中"
COMING = "下个版本"
AHEAD, AHEAD_NOTE = "接下来", "来自官方的制作组通讯 · 具体哪天以公告为准"
COMING_NOTE = "{version}{title} · {day:%m/%d} 更新后开启"
AT_UPDATE, THROUGH_VERSION, PERMANENT = "更新后开启", "至版本结束", "常驻开放"
THROUGH = "至 {end:%m/%d %H:%M}"
NO_UPCOMING_THROUGH = "{end:%m/%d %H:%M} 前暂无已公布的新活动"
UPCOMING_WINDOW = "未来 {days} 天"
NO_UPCOMING = "未来 {days} 天暂无已公布的新活动"
OPEN_COUNT = "{count} 个活动 · 按截止时间排序"
LIMITED_COUNT = "{count} 个限时活动 · 按截止时间排序"
RENDER = "#render"  # 武器自身图片的 art 键
POOL_ART_FILE = data_dir("game_calendar") / "endfield_pools.json"  # 卡池 id -> 官方卡池页返回的横幅 URL
POOL_ART_AGE, NO_ART_AGE = 6 * 3600, 3600  # 卡池页的一次结果保留多久；没有图的短一些：卡池可能刚开放，页面才认识它
ART_DIR = data_dir("game_calendar") / "img"  # 已下载的活动和卡池横幅
AHEAD_ART = ART_DIR / "ahead"  # 制作组通讯的横幅，用不到了的每半小时清一次
COMING_ART = ART_DIR / "coming"  # 下个版本的横幅，那一版的解包到了就整个删掉
ART_ATTEMPTS = 3
ART_SECONDS = 60  # 一次横幅请求从头到尾的上限：对方一点一点地发时 httpx 不算超时，出图和开放通知会一直等下去
ART_LIMIT = 4 * 1024 * 1024  # 字节；比这更大的不会是横幅
COLOR = re.compile(r"#[0-9a-fA-F]{6}")
SPRITE_NAME = re.compile(r"[A-Za-z0-9_]+")
REST = timedelta(minutes=5)  # 有群没发成时，隔这么久再补
GIVE_UP = timedelta(minutes=15)  # 别的群都收到了，补了这么久还不成的群就算了：后面的活动还等着通知
ARKNIGHTS_REFRESH_MINUTES = 30
NOTICES_SECONDS = 60  # 多久看一次方舟的公告列表；一次只有几 KB，新的、改过的才取正文
LATE_LIMIT = timedelta(hours=24)  # 晚于这个时间才发现的开放（停机、数据来迟）不再通知
MAINTENANCE = timedelta(days=1)  # 限时活动停服前结束，转成常驻的那一份开服才开始：隔着的不到这么久
QUIET_HOURS = (0, 8)  # 北京时间 [起, 止) 小时：这段时间内的开放等时段结束再通知；None 表示立即通知
UPCOMING_DAYS = 14  # 日历往后看多少天
NOTICE_DAYS = 7  # 开放通知里只写这么近的
LONG_WINDOW = timedelta(days=7)  # 持续一年的明日方舟模式（集成战略、生息演算、卫戍协议·规程）只在开放前后这么长时间内显示
SOON = timedelta(days=3)  # 截止时间比这更近的会高亮
WEEKDAYS = "一二三四五六日"
# 终末地活动 id 前缀 -> 简短的类型标签；没有的用游戏表里的标签。
ENDFIELD_KINDS = (
    ("activity_high_difficulty", "高难"), ("activity_stamina", "理智"), ("activity_checkin", "签到"), ("activity_char_trial", "试用"),
    ("characterguide", "干员"), ("web_", "网页"), ("activity_map", "探索"), ("activity_limited_formula", "制造"),
    ("activity_submit", "物资"), ("activity_contingency", "合约"), ("activity_seasontower", "回响"), ("activity_puzzle", "解谜"),
)
# 群友可以写在 活动 / 日历 前面的词。
ENDFIELD_WORDS = ("zmd", "终末地", "终末", "endfield", "ef")
ARKNIGHTS_WORDS = ("mrfz", "明日方舟", "方舟", "arknights", "ark", "粥", "舟")
BOTH_WORDS = ("全部", "所有", "两款")  # 明说两款游戏都要：选择按钮的最后一个发的就是这个
COMMAND = re.compile(
    rf"^/\s*(?:(?P<endfield>{'|'.join(ENDFIELD_WORDS)})|(?P<arknights>{'|'.join(ARKNIGHTS_WORDS)})|(?P<both>{'|'.join(BOTH_WORDS)}))?\s*的?(?:活动日历|活动列表|活动|日历)\s*$",
    re.IGNORECASE,
)

# ── 数据 ────────────────────────────────────────────────────────────────


def _parse(value: str) -> datetime | None:
    try:
        return datetime.strptime(value, "%Y/%m/%d %H:%M:%S").replace(tzinfo=CN)
    except (TypeError, ValueError):
        return None


def _unique(rows: list[dict]) -> list[dict]:
    """每个 (名字, 开放时间) 一行：数据表里有些活动列了好几次。

    `key` 是通知用来识别活动的；`keys` 还有游戏数据里的编号，并进来的公告再加上它写的名字和时间。
    """
    result, seen = [], set()
    for row in sorted(rows, key=lambda a: a["start"]):
        key = merge.key(row["name"], row["start"])
        if key not in seen:
            seen.add(key)
            keys = {key}
            if row.get("id"):  # 游戏数据里的活动 id：开放时间推迟、改了名字，也认得是同一个活动，不再通知第二次
                keys.add(f'id:{row["id"]}')
            result.append({**row, "key": key, "keys": keys})
    return result


def _kind(activity_id: str, tag: str) -> str:
    lowered = activity_id.lower()
    return next((label for prefix, label in ENDFIELD_KINDS if lowered.startswith(prefix)), tag)


def _raw_endfield() -> dict:
    """从图鉴索引得到 {"activities", "pools", "source"}。"""
    loaded = wiki._resolver()
    index = loaded[0] if loaded else {}
    calendar = index.get("calendar") or {}
    rows = []
    for row in calendar.get("activities") or []:
        start = wiki_data.opens_at(row)
        if start and row.get("name"):
            tab, color = row.get("tab") or "", row.get("color") or ""
            rows.append(
                {
                    "name": row["name"], "id": row.get("id", ""), "kind": _kind(row.get("id", ""), row.get("tag") or ""), "start": start, "end": _parse(row.get("close", "")), "shop_end": _parse(row.get("shop_close", "")),
                    "art": wiki_data.activity_banner_url(tab) if SPRITE_NAME.fullmatch(tab) else "",
                    "color": color if COLOR.fullmatch(color) else "",
                }
            )
    pool_rows, known = [], index.get("gacha_pools") or {}
    for row in calendar.get("pools") or []:
        start, end = wiki_data.opens_at(row), _parse(row.get("close", ""))
        if start:  # 限定武器池"于 3 次特许寻访后结束"：结束时间排定之前为 None
            pool_rows.append(
                {"key": row.get("id", ""), "name": row["name"], "kind": "武器" if row.get("kind") == "weapon" else "角色", "up": row.get("up") or [], "start": start, "end": end, "link": row.get("link") or "",
                 "rerun": (known.get(row.get("id")) or {}).get("pool_type") == "rerun"}
            )
    _mark_originals(pool_rows)
    versions = [(_parse(row.get("open", "")), _parse(row.get("close", ""))) for row in calendar.get("versions") or []]
    return {"activities": _unique(rows), "pools": pool_rows, "versions": versions, "version": index.get("version", ""),
            "source": merge.AKE_SOURCE.format(version=index.get("version", ""))}


def _endfield() -> dict:
    raw, snapshot = _raw_endfield(), sources.load(ENDFIELD_FILE)
    data = merge.merge(raw, snapshot)
    data["pools"] = _pair_reruns(data["pools"])
    if guide.is_next(snapshot.guide, raw["version"], datetime.now(CN)):
        data["coming"] = snapshot.guide
    return data


def _mark_originals(pool_rows: list[dict]) -> None:
    """复刻池记下它复刻的那个卡池（同类、同 UP、最近一次）：复刻沿用原池的图，官方图出来之前先用原池的。"""
    for p in pool_rows:
        if p.get("rerun"):
            before = [q for q in pool_rows if not q.get("rerun") and (q["kind"], q["up"]) == (p["kind"], p["up"]) and q["end"] and q["end"] <= p["start"]]
            p["original"] = max(before, key=lambda q: q["start"])["key"] if before else ""


def _pair_reruns(pool_rows: list[dict]) -> list[dict]:
    """复刻的武器池和它的角色池同时结束：两者合为一行（武器池可以晚几天开，那一行里写明）。"""
    by_key = {p["key"]: p for p in pool_rows}
    paired = []
    for p in pool_rows:
        char = by_key.get(p.get("link", ""))
        if char and char["end"] == p["end"] and char["start"] <= p["start"] and "weapon" not in char:
            char["weapon"] = {"key": p["key"], "name": p["name"], "up": p["up"], "start": p["start"], "original": p.get("original", "")}
            paired.append(p)
    return [p for p in pool_rows if p not in paired]


def ark_pool_periods() -> list[tuple[str, int, int]]:
    """新寻访的表还没发布时，抽卡页用公告判断是否已经结束。"""
    snapshot = sources.load(ARKNIGHTS_NOTICES_FILE, ArkSnapshot, ark_sources.WHO)
    return [(event.name, int(event.start.timestamp()), int(event.end.timestamp()))
            for event in snapshot.events if event.pool and event.end]


def _arknights() -> dict:
    index, featured = arknights.load(ARKNIGHTS_FILE), arknights.featured()
    moment = lambda seconds: datetime.fromtimestamp(seconds, CN)
    rows = [
        {
            "name": a["name"], "id": a["id"], "kind": a["kind"], "start": moment(a["start"]), "end": moment(a["end"]), "art": "",
            "long": a["end"] - a["start"] > arknights.PERMANENT,
        }
        for a in index.get("game_activities") or []
    ]
    pool_rows = []
    for p in index.get("pools") or []:
        up, note = featured.get(p["id"], []), arknights.note_of(p.get("six") or [])
        kind, name = p["kind"], p["name"]
        yearly = "跨年欢庆" in kind
        if "rule" in p:  # 详情可能在游戏表之后才发布，不必等下个版本再改标签。
            rule = arknights.gacha_table_data.rules.get(p["id"], p["rule"])
            kind = rule.calendar_kind
            yearly = "跨年欢庆" in rule.group
            if name == p["kind"] and not yearly:
                name = kind
        if up or note or yearly:
            pool_rows.append({"key": p["id"], "name": name, "kind": kind, "up": up, "note": note,
                              "start": moment(p["start"]), "end": moment(p["end"]), "art": ""})
    data = {"activities": _unique(rows), "pools": pool_rows, "source": ARKNIGHTS_SOURCE}
    snapshot = sources.load(ARKNIGHTS_NOTICES_FILE, ArkSnapshot, ark_sources.WHO)
    merged = ark_merge.merge(data, snapshot)
    merged["ahead"] = ark_ahead.undated(snapshot.ahead, ((a["name"], a["kind"], a["start"].date()) for a in merged["activities"]), datetime.now(CN).date())
    return merged


@dataclass(frozen=True)
class Game:
    key: str
    name: str
    kicker: str
    command: str
    load: Callable[[], dict]
    theme: themes.EndfieldTheme | themes.ArknightsTheme


ENDFIELD = Game("endfield", "终末地", "Endfield", "/zmd活动", _endfield, themes.ENDFIELD)
ARKNIGHTS = Game("arknights", "明日方舟", "Arknights", "/mrfz活动", _arknights, themes.ARKNIGHTS)
GAMES = (ENDFIELD, ARKNIGHTS)


def _in_window(activity: dict, now: datetime) -> bool:
    """长期模式只在开放前后显示：一年后的截止时间对谁都没用。"""
    return not activity.get("long") or activity["start"] - LONG_WINDOW <= now < activity["start"] + LONG_WINDOW


def open_now(items: list[dict], now: datetime) -> list[dict]:
    """即将结束的排在前面，近期新增的常驻内容排在最后。"""
    return sorted(
        (a for a in items if a["start"] <= now and not a.get("instant") and _in_window(a, now)
         and (now < a["end"] if a["end"] else a.get("limited") or a.get("recent") and now - a["start"] < LONG_WINDOW)),
        key=lambda a: (a["end"] is None, a["end"]),
    )


def upcoming(items: list[dict], now: datetime, days: int = UPCOMING_DAYS, *, until: datetime | None = None) -> list[dict]:
    limit = until or now + timedelta(days=days)
    return [a for a in items if now < a["start"] < limit and _in_window(a, now) and not _turned_permanent(a, items)]


def soon_after(data: dict, now: datetime) -> list[dict]:
    """开放通知下面的「即将开启」：和日历一样，下一版的不提前写。"""
    return upcoming(data["activities"], now, until=min(now + timedelta(days=NOTICE_DAYS), merge.horizon(data, now, NOTICE_DAYS)))


def current_pools(rows: list[dict], now: datetime, until: datetime | None = None) -> list[dict]:
    limit = until or now + timedelta(days=UPCOMING_DAYS)
    shown = [p for p in rows if (not p["end"] or now < p["end"]) and p["start"] < limit]
    return sorted(shown, key=lambda p: (p["start"] > now, p["end"] is None, p["end"]))


# ── 文字 ────────────────────────────────────────────────────────────────


NEAR = timedelta(days=180)  # 这么近的日子不用写年份，跨年的时候也看得明白


def _moment(value: datetime) -> str:
    day = f"{value:%m/%d}" if abs(value - datetime.now(CN)) < NEAR else f"{value:%Y/%m/%d}"  # 卫戍协议·规程 要一年后才结束
    return f"{day} 周{WEEKDAYS[value.weekday()]} {value:%H:%M}"


def _span(delta: timedelta) -> str:
    minutes = max(int(delta.total_seconds() // 60), 0)
    days, hours = minutes // 1440, minutes % 1440 // 60
    if days:
        return f"{days} 天 {hours} 小时" if hours else f"{days} 天"
    return f"{hours} 小时 {minutes % 60} 分" if hours else f"{minutes % 60} 分钟"


FAR_END = timedelta(days=5 * 365)  # 比这更远的截止时间等于没有截止时间


def _deadline(end: datetime | None, now: datetime, shop_end: datetime | None = None) -> str:
    """一行右侧的单元格：截止时间、剩余时间（以及商店兑换到什么时候）。"""
    if end is None or end - now > FAR_END:  # 卫戍协议:规程 现在的结束时间是 2099 年：等于永久开放
        return '<div class="dl"><b class="perm">常驻开放</b></div>'
    left = end - now
    shop = f'<span>兑换至 {_moment(shop_end)}</span>' if shop_end else ""
    return f'<div class="dl"><b>{_moment(end)} 截止</b><span class="{"hot" if left < SOON else ""}">还剩 {_span(left)}</span>{shop}</div>'


def _art_box(src: str, kind: str = "") -> str:
    return f"<div class=\"art{' ' + kind if kind else ''}\" style=\"background-image:url('{escape(src)}')\"></div>" if src else ""


def _row(theme, activity: dict, right: str, art: dict[str, str]) -> str:
    """一个活动：类型和名字，有横幅就放横幅，然后是截止时间单元格。"""
    src, color = art.get(activity["key"], ""), activity.get("color") or ""
    classes = "row" + (" pic" if src else "") + (" tint" if color else "")
    tint = f' style="--c:{color}"' if color else ""
    return f'<div class="{classes}"{tint}><div class="nm">{theme.tag(activity["kind"])}<b>{escape(activity["name"])}</b></div>{_art_box(src, "borrowed" if activity.get("borrowed") else "")}{right}</div>'


def _open_rows(theme, items: list[dict], now: datetime, art: dict[str, str]) -> str:
    ongoing = f'<div class="dl"><b class="perm">{IN_PROGRESS}</b></div>'  # 限时，但截止时间还不知道
    return "".join(
        _row(theme, a, ongoing if a.get("limited") and not a["end"] else _deadline(a["end"], now, a.get("shop_end")), art)
        for a in items
    )


def _upcoming_rows(theme, items: list[dict], art: dict[str, str]) -> str:
    rows = ""
    for a in items:
        if a.get("instant"):
            rows += _row(theme, a, f'<div class="dl"><b>{_moment(a["start"])}</b></div>', art)
            continue
        until = f'{_moment(a["end"])} 截止</span><span>持续 {_span(a["end"] - a["start"])}' if a["end"] else (
            "" if a.get("limited") else "常驻开放")
        rows += _row(theme, a, f'<div class="dl"><b>{_moment(a["start"])} 开启</b><span>{until}</span></div>', art)
    return rows


def _pool_rows(theme, items: list[dict], now: datetime, art: dict[str, str]) -> str:
    rows = ""
    for p in items:
        note = "UP：" + "、".join(p["up"]) if p["up"] else p.get("note", "")  # 没有固定 UP：显示卡池列出的干员
        weapon = p.get("weapon")
        if weapon:
            note += f" · {weapon['name']}" + (f" UP：{'、'.join(weapon['up'])}" if weapon["up"] else "")
        up = f"<small>{escape(note)}</small>" if note else ""
        if p["start"] > now:
            deadline = f'<span>{_moment(p["end"])} 截止</span>' if p["end"] else ""
            right = f'<div class="dl"><b>{_moment(p["start"])} 开启</b>{deadline}</div>'
        elif not p["end"]:
            right = f'<div class="dl"><b class="perm">{IN_PROGRESS}</b></div>'
        else:
            right = _deadline(p["end"], now)
        if weapon and weapon["start"] > max(now, p["start"]):  # 武器池晚几天开
            right = right.removesuffix("</div>") + f'<span>武器池 {_moment(weapon["start"])} 开启</span></div>'
        name = f'<b>{escape(p["name"])}</b>' if p["name"] != p["kind"] else ""
        tags = theme.tag(p["kind"], True)
        src, box = art.get(p["key"], ""), ""
        if weapon:
            tags += theme.tag("武器", True)
            render = art.get(weapon["key"] + RENDER, "")
            box = f'<div class="duo">{_art_box(src, "pool")}<i class="wpn" style="background-image:url(\'{escape(render)}\')"></i></div>' if src and render else ""
        box = box or _art_box(src, "pool")
        rows += f'<div class="row{" pic" if src else ""}"><div class="nm">{tags}{name}{up}</div>{box}{right}</div>'
    return rows


def _coming_key(row: Coming) -> str:
    return f"coming:{row.id}"


def _coming_rows(theme, rows: list[Coming], art: dict[str, str]) -> str:
    """下个版本的：卡池在前，活动按开放先后，一更新就开的最前。"""
    lines = ""
    for row in sorted(rows, key=lambda one: (not one.pool, not one.at_update, one.start or guide.EARLY)):
        begin = AT_UPDATE if row.at_update else f"{_moment(row.start)} 开启"
        until = f"{_moment(row.end)} 截止" if row.end else THROUGH_VERSION if row.through else "" if row.pool else PERMANENT
        note = f'<small>UP：{escape("、".join(row.up))}</small>' if row.up else ""
        kind = theme.tag(merge.POOL_KINDS[row.category], True) if row.pool else theme.tag(_kind(row.id, row.kind))
        src = art.get(_coming_key(row), "")
        lines += (f'<div class="row{" pic" if src else ""}"><div class="nm">{kind}<b>{escape(row.title)}</b>{note}</div>{_art_box(src, "pool" if row.pool else "cut")}'
                  f'<div class="dl"><b>{begin}</b><span>{until}</span></div></div>')
    return lines


def _ahead_rows(theme, rows: list[Ahead], art: dict[str, str]) -> str:
    """制作组通讯里写着、只说到哪一旬的。"""
    lines = ""
    for row in rows:
        src, note = art.get(row.banner, ""), f"<small>{escape(row.note)}</small>" if row.note else ""
        lines += (f'<div class="row{" pic" if src else ""}"><div class="nm">{theme.tag(row.kind)}<b>{escape(row.name)}</b>{note}</div>{_art_box(src)}'
                  f'<div class="dl"><b>{row.when}</b></div></div>')
    return lines


# ── 页面 ────────────────────────────────────────────────────────────────

def _page(game: Game, source: str, head: str, body: str) -> str:
    theme = game.theme
    foot = theme.foot(f"时间均为北京时间 · 数据来自 {escape(source)}，以游戏内公告为准<br>活动日历发 {game.command}")
    return f'<!doctype html><html><head><meta charset="utf-8"><style>{theme.css(WIDTH)}</style></head><body class="{theme.body_class}">{head}{body}{foot}</body></html>'


def calendar_html(game: Game, now: datetime, art: dict[str, str] | None = None) -> str:
    data, theme, art = game.load(), game.theme, art or {}
    until = merge.horizon(data, now, UPCOMING_DAYS)
    current = open_now(data["activities"], now)
    soon = upcoming(data["activities"], now, until=until)
    pool_rows = current_pools(data["pools"], now, until)
    window, empty = UPCOMING_WINDOW.format(days=UPCOMING_DAYS), NO_UPCOMING.format(days=UPCOMING_DAYS)
    if until == data.get("version_end"):
        window, empty = THROUGH.format(end=until), NO_UPCOMING_THROUGH.format(end=until)
    head = theme.head(
        f"{game.kicker} · Event Calendar",
        f"{game.name} <em>活动日历</em>",
        f"{now:%Y/%m/%d} 周{WEEKDAYS[now.weekday()]} {now:%H:%M} · 北京时间",
        f"OPEN<b>{len(current)}</b>",
    )
    count = OPEN_COUNT if any(a.get("recent") for a in current) else LIMITED_COUNT
    opened = _open_rows(theme, current, now, art) or theme.empty("当前没有限时活动")
    body = theme.card("正在开放", opened, count.format(count=len(current)))
    coming = _upcoming_rows(theme, soon, art) or theme.empty(empty)
    body += theme.card("即将开启", coming, window)
    if pool_rows:
        body += theme.card("卡池", _pool_rows(theme, pool_rows, now, art), "寻访")
    if ahead := data.get("ahead"):
        body += theme.card(AHEAD, _ahead_rows(theme, ahead, art), AHEAD_NOTE)
    if coming_up := data.get("coming"):
        title = f"「{coming_up.title}」" if coming_up.title else ""
        note = COMING_NOTE.format(version=".".join(map(str, coming_up.version)), title=escape(title), day=coming_up.opens)
        body += theme.card(COMING, _coming_rows(theme, coming_up.rows, art), note)
    return _page(game, data["source"], head, body)


def notice_html(game: Game, opened: list[dict], now: datetime, art: dict[str, str] | None = None) -> str:
    """开放通知：每个新活动一块大板，带截止时间，下面是其他正在进行的活动。"""
    data, theme, art = game.load(), game.theme, art or {}
    keys = {a["key"] for a in opened}
    head = theme.head(
        f"{game.kicker} · Event Notice",
        f"{game.name} <em>活动开启</em>",
        f"{now:%Y/%m/%d} 周{WEEKDAYS[now.weekday()]} · 北京时间",
        f"NEW<b>{len(opened)}</b>",
    )
    body = ""
    for a in opened:
        if a["end"]:
            end = f'<div class="end"><span>截止</span><b>{_moment(a["end"])}</b><em>还剩 {_span(a["end"] - now)}</em></div>'
        else:  # 限时、但还不知道哪天结束的，不写截止
            end = "" if a.get("limited") else '<div class="end"><span>截止</span><b>常驻开放</b></div>'
        src = art.get(a["key"], "")
        body += (
            f'<div class="hero{" pic" if src else ""}">{_art_box(src)}<div class="hk"><i>已开启</i>{theme.tag(a["kind"])}</div><h2>{escape(a["name"])}</h2>{end}'
            f'<div class="from">{_moment(a["start"])} 开启</div></div>'
        )
    others = [a for a in open_now(data["activities"], now) if a["key"] not in keys]
    if others:
        body += theme.card("同时进行中", _open_rows(theme, others, now, art), "按截止时间排序")
    soon = [a for a in soon_after(data, now) if a["key"] not in keys]
    if soon:
        body += theme.card("即将开启", _upcoming_rows(theme, soon, art), f"未来 {NOTICE_DAYS} 天")
    return _page(game, data["source"], head, body)


async def _picture(html: str) -> bytes:
    return await ef_theme.render_page(html, WIDTH, height=600, template_path=wiki.DATA_DIR.as_uri())


async def _sprite(url: str) -> str:
    """图鉴站的活动图：网址里没有版本，和资料卡的图一起存，游戏更新后重新下载。

    有的图那边只存了全小写的文件名，表里却写着大写（幸运萝卜的 cardGame）：两种都试，存着的那种先来。
    """
    folder, _, name = url.rpartition("/")
    spellings = sorted(dict.fromkeys((name, name.lower())), key=lambda one: not (wiki.IMAGE_DIR / one).exists())
    for spelling in spellings * ART_ATTEMPTS:
        if src := await wiki._cached_image(f"{folder}/{spelling}", spelling):
            return src
    return ""


def _stored(url: str, folder: Path) -> Path:
    suffix = ".png" if url.lower().split("?")[0].endswith(".png") else ".jpg"
    return folder / (hashlib.sha1(url.encode()).hexdigest()[:20] + suffix)


def _keep_only(folder: Path, urls: list[str]) -> None:
    """只留这几张横幅，别的删掉。"""
    kept = {_stored(url, folder) for url in urls}
    for path in folder.glob("*"):
        if path not in kept:
            path.unlink(missing_ok=True)


async def _banner(url: str, folder: Path = ART_DIR) -> str:
    """横幅的 file:// URI，第一次用时下载；拿不到时为 ""（那一行就不显示横幅）。"""
    if url.startswith(wiki_data.IMAGE_BASE):
        return await _sprite(url)
    path = _stored(url, folder)
    if not path.exists() or not path.stat().st_size:
        for _ in range(ART_ATTEMPTS):  # 每次都新建连接：图鉴站有一个 CDN 节点有时不响应
            try:
                async with asyncio.timeout(ART_SECONDS), httpx.AsyncClient(
                        timeout=httpx.Timeout(30, connect=8), follow_redirects=True,
                        headers={"User-Agent": arknights.USER_AGENT}) as client:
                    response = await client.get(url)
                response.raise_for_status()
                kind = response.headers.get("content-type", "")
                if not kind.startswith("image/") or not 0 < len(response.content) <= ART_LIMIT:
                    return ""
                folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                tmp = path.with_suffix(".part")
                tmp.write_bytes(response.content)
                tmp.replace(path)
                break
            except (httpx.HTTPError, TimeoutError):
                continue
            except Exception as e:  # 网址写坏、磁盘写不进：只少这一张横幅，日历和开放通知照常发
                logger.warning(f"Activity banner not stored: {type(e).__name__}")
                return ""
        else:
            logger.info("Activity banner unavailable; the row is drawn without it")
            return ""
    return path.as_uri()


async def _coming_banners(rows: list[Coming]) -> dict[str, str]:
    wanted = [row for row in rows if row.art]
    found = await asyncio.gather(*(_banner(row.art, COMING_ART) for row in wanted))
    return {_coming_key(row): src for row, src in zip(wanted, found) if src}


async def _banners(items: list[dict]) -> dict[str, str]:
    """活动 key -> 本地横幅，只含有横幅的活动。"""
    wanted = [a for a in items if a.get("art")]
    sources = await asyncio.gather(*(_banner(a["art"]) for a in wanted))
    return {a["key"]: src for a, src in zip(wanted, sources) if src}


def _pool_cache() -> dict:
    try:
        return json.loads(POOL_ART_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


async def _endfield_pool_url(pool_id: str, render: bool = False) -> str:
    """终末地卡池的横幅：先查本地的卡池表，没有再查游戏自己的卡池页（仅限当前卡池）。
    render：改取武器自身的图片（卡池页的 up6_banner，透明底），用于复刻合并的那一行。"""
    known = ef_gacha_pool_data.get_pool(pool_id)
    if not render and known and (known.up6_image or known.rotate_image):
        return known.up6_image or known.rotate_image
    cache = _pool_cache()
    answer = cache.get(pool_id)
    if answer and time.time() - answer["ts"] < (POOL_ART_AGE if answer.get("url") or answer.get("render") else NO_ART_AGE):
        return answer.get("render" if render else "url", "")
    url = render_url = ""
    try:
        async with asyncio.timeout(ART_SECONDS), httpx.AsyncClient(timeout=20) as client:
            response = await client.get(POOL_CONTENT_URL, params={"lang": "zh-cn", "pool_id": pool_id, "server_id": "1"})
        pool = (response.json().get("data") or {}).get("pool") or {}
        url = pool.get("up6_image") or pool.get("rotate_image") or ""
        render_url = pool.get("up6_banner") or ""
        cache[pool_id] = {"url": url, "render": render_url, "ts": time.time()}
        POOL_ART_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_json(POOL_ART_FILE, cache, ensure_ascii=False)
    except OSError as e:  # 已经问到了，只是记不下来：这次照用，下次再问
        logger.warning(f"Pool banner address not stored: {type(e).__name__}")
    except Exception as e:  # 不记下来：下次再问
        logger.info(f"Pool banner address unavailable: {type(e).__name__}")
        return ""
    return render_url if render else url


async def _original_url(pool: dict, render: bool = False) -> str:
    return await _endfield_pool_url(pool["original"], render) if pool.get("original") else ""


async def _pool_banners(game: Game, pool_rows: list[dict]) -> dict[str, str]:
    """卡池 key -> 本地横幅。"""
    if game.key == "endfield":
        pool_rows = [p for p in pool_rows if not p["key"].startswith(merge.EXTRA)]  # 没有游戏卡池 id，查不到横幅
        urls = [await _endfield_pool_url(p["key"]) or await _original_url(p) for p in pool_rows]  # 逐个请求：每个结果都写进同一个缓存文件
    else:
        urls = [p.get("art", "") for p in pool_rows]
    keys, drawn = [p["key"] for p in pool_rows], {}
    for p, url in zip(pool_rows, list(urls)):
        if game.key == "endfield" and (weapon := p.get("weapon")):
            keys.append(weapon["key"] + RENDER)
            urls.append(await _endfield_pool_url(weapon["key"], render=True) or await _original_url(weapon, render=True))
        elif game.key == "endfield" and not url and (cutout := await _endfield_pool_url(p["key"], render=True)):
            drawn[p["key"]] = await _weapon_banner(p["key"], cutout)
    wanted = [(key, url) for key, url in zip(keys, urls) if url and url.startswith("https://")]
    sources = await asyncio.gather(*(_banner(url) for _, url in wanted))
    return {key: src for (key, _), src in zip(wanted, sources) if src} | {key: src for key, src in drawn.items() if src}


async def _weapon_banner(pool_id: str, cutout: str) -> str:
    """卡池页没有横幅（月映申领）：和抽卡记录页一样，官方的武器横幅底图叠上武器图。拿不到时为 ""。"""
    try:
        async with asyncio.timeout(ART_SECONDS), httpx.AsyncClient(
                timeout=httpx.Timeout(30, connect=8), follow_redirects=True,
                headers={"User-Agent": arknights.USER_AGENT}) as client:
            return (await weapon_banner(client, pool_id, cutout)).as_uri()
    except Exception:
        logger.info("Weapon pool banner unavailable; the row is drawn without it")
        return ""


async def calendar_picture(game: Game, now: datetime) -> bytes:
    data = game.load()
    until = merge.horizon(data, now, UPCOMING_DAYS)
    art = await _banners(open_now(data["activities"], now) + upcoming(data["activities"], now, until=until))
    art.update(await _pool_banners(game, current_pools(data["pools"], now, until)))
    if banners := [row.banner for row in data.get("ahead", []) if row.banner]:
        art.update(zip(banners, await asyncio.gather(*(_banner(url, AHEAD_ART) for url in banners))))
    if coming_up := data.get("coming"):
        art.update(await _coming_banners(coming_up.rows))
    return await _picture(calendar_html(game, now, art))


async def notice_picture(game: Game, opened: list[dict], now: datetime) -> bytes:
    data = game.load()
    return await _picture(notice_html(game, opened, now, await _banners(opened + open_now(data["activities"], now) + soon_after(data, now))))


# ── 开放通知 ────────────────────────────────────────────────────────────


_unsaved: dict[str, dict] | None = None  # 没能写进磁盘的状态：下一轮检查接着用它，发过的群不会再收到一遍


def _load_state() -> dict[str, dict]:
    """announced：每个游戏已经通知过的 key；sending：正在群发的通知（它的 key 和已经发过的群），重启后接着发。"""
    if _unsaved is not None:
        return _unsaved
    try:
        saved = json.loads(STATE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        saved = {}
    return {part: saved.get(part) if isinstance(saved.get(part), dict) else {} for part in ("announced", "sending")}


def _save_state(state: dict[str, dict]) -> None:
    STATE_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    announced = {game: sorted(keys) for game, keys in state["announced"].items()}
    write_json(STATE_FILE, {"announced": announced, "sending": state["sending"]}, ensure_ascii=False)


def _save_progress(state: dict[str, dict]) -> None:
    """群发途中用这个：磁盘写不进去也要接着发，记在内存里，之后每轮检查再写。"""
    global _unsaved
    try:
        _save_state(state)
        _unsaved = None
    except OSError as e:
        _unsaved = state
        logger.warning(f"Activity notice progress not written: {type(e).__name__}")


def _turned_permanent(activity: dict, items: list[dict]) -> bool:
    """限时活动转成常驻，解包里另有一行：它早就开着，不是新开放。"""
    return activity["end"] is None and any(
        a["name"] == activity["name"] and a["start"] < activity["start"] and a["end"] and activity["start"] - a["end"] < MAINTENANCE for a in items
    )


def due(items: list[dict], announced: set[str], now: datetime) -> tuple[list[dict], set[str]]:
    """(现在要通知的活动, 不通知、直接记为已处理的 key)。

    后一种是开放太久才发现的、限时转成常驻的，和通知过的活动后来多出来的名字、时间：另一个来源也有了它，以后只剩那一个来源时也认得。
    """
    items = merge.notices(items)
    known = [a for a in items if a["keys"] & announced or _turned_permanent(a, items)]
    started = [a for a in items if a["start"] <= now and a not in known]
    fresh = [a for a in started if now - a["start"] < LATE_LIMIT and (a["end"] is None or now < a["end"])]
    known += [a for a in started if a not in fresh]
    return fresh, {key for a in known for key in a["keys"]} - announced


def _quiet(now: datetime) -> bool:
    return QUIET_HOURS is not None and QUIET_HOURS[0] <= now.hour < QUIET_HOURS[1]


_check_lock = asyncio.Lock()
_resting: dict[str, datetime] = {}  # 游戏 → 上一轮有群没发成，到这时再补


async def _check_game(game: Game, state: dict[str, dict], now: datetime) -> None:
    items = merge.notices(game.load()["activities"])
    if not items:  # 数据还没同步
        return
    if game.key not in state["announced"]:  # 这个游戏第一次运行：已经开放的都算旧消息
        state["announced"][game.key] = sorted({key for a in items if a["start"] <= now for key in a["keys"]})
        _save_state(state)
        logger.info(f"Activity notices armed for {game.key}: activities that are already open will not be announced")
        return
    announced = set(state["announced"][game.key])
    fresh, stale = due(items, announced, now)
    record = state["sending"].get(game.key)
    if record and not any(a["keys"] & set(record["keys"]) for a in fresh):  # 没发完的那一轮已经过时：只记为已通知
        stale |= set(record["keys"])
        del state["sending"][game.key]
        record = None
    if stale:
        announced |= stale
        state["announced"][game.key] = sorted(announced)
        _save_state(state)
    if not fresh or _quiet(now) or now < _resting.get(game.key, now) or not bot.online:
        return
    if record and record.get("sent"):  # 重启前已经送达了一些群：只发那一轮的活动，已经发过的群跳过
        fresh = [a for a in fresh if a["keys"] & set(record["keys"])]
    else:  # 还没有哪个群收到的那一轮作废：这期间新开的活动并进同一张图；拒收过的群照旧跳过
        refused = list(record["done"]) if record else []
        record = state["sending"][game.key] = {
            "keys": sorted({key for a in fresh for key in a["keys"]}), "done": refused, "sent": [], "since": now.isoformat(),
        }
        _save_state(state)
    started = time.time()
    image = await notice_picture(game, fresh, now)
    logger.info(f"Activity notice started for {len(fresh)} {game.key} activities, {len(record['done'])} groups already done")
    stats = await group_notice.to_groups(image, record["done"], lambda: _save_progress(state), record["sent"])
    late = now - datetime.fromisoformat(record.setdefault("since", now.isoformat())) >= GIVE_UP
    # 群列表是空的不算发过；有肯定没发成的（断线、平台出错），过一会只给它们补
    if any(stats.values()) and (not stats.get(group_notice.FAILED) or late and record["sent"]):
        state["announced"][game.key] = sorted(announced | set(record["keys"]))
        del state["sending"][game.key]
        _save_state(state)
    else:
        _resting[game.key] = now + REST
    logger.info(f"Activity notice for {len(fresh)} {game.key} activities sent in {time.time() - started:.0f}s: {dict(stats)}")


@scheduler.scheduled_job("cron", second=5, timezone="Asia/Shanghai", id="game_calendar_notice")
async def _check() -> None:
    if _check_lock.locked():
        return
    async with _check_lock:
        state = _load_state()
        if _unsaved is not None:
            _save_progress(state)
        for game in GAMES:
            try:
                await _check_game(game, state, datetime.now(CN))
            except Exception as e:
                logger.warning(f"Activity notice check failed for {game.key}: {type(e).__name__}")


@scheduler.scheduled_job("interval", minutes=ARKNIGHTS_REFRESH_MINUTES, id="game_calendar_arknights")
async def _refresh_arknights() -> None:
    _keep_only(AHEAD_ART, [row.banner for row in sources.load(ARKNIGHTS_NOTICES_FILE, ArkSnapshot, ark_sources.WHO).ahead])
    try:
        outcome = await arknights.refresh(ARKNIGHTS_FILE, renew_data)
    except Exception as e:
        code = f" {e.response.status_code}" if isinstance(e, httpx.HTTPStatusError) else ""  # 是限流还是服务器出错，看码才知道
        logger.warning(f"Arknights calendar data not refreshed: {type(e).__name__}{code}")
        return
    if outcome != "unchanged":
        logger.info(f"Arknights calendar data {outcome}")
    from plugins.arknights_garrison import render, view  # 用到时再取：不依赖插件的加载顺序

    try:
        issues = arknights.gacha_table_data.problems() | view.problems(view.game_index(), max(render.TIER_ICONS, default=0))
        await ark_sources.check_table(ARKNIGHTS_NOTICES_FILE, arknights.load(ARKNIGHTS_FILE), datetime.now(CN), issues)
    except Exception as e:
        logger.warning(f"Arknights calendar data checks failed: {type(e).__name__}")


@scheduler.scheduled_job("interval", seconds=NOTICES_SECONDS, id="game_calendar_arknights_notices")
async def _refresh_arknights_notices() -> None:
    try:
        await ark_sources.refresh(ARKNIGHTS_NOTICES_FILE, datetime.now(CN))
    except Exception as e:
        logger.warning(f"Arknights calendar notices: {type(e).__name__}")


@scheduler.scheduled_job("interval", minutes=ENDFIELD_REFRESH_MINUTES, id="game_calendar_endfield")
async def _refresh_endfield() -> None:
    try:
        await sources.refresh(ENDFIELD_FILE, _raw_endfield, datetime.now(CN))
        if not sources.load(ENDFIELD_FILE).guide:
            wiki_data.remove_tree(COMING_ART)
    except Exception as e:
        logger.warning(f"Endfield calendar refresh: {type(e).__name__}")


async def _startup_refresh() -> None:
    await _refresh_arknights_notices()
    await _refresh_arknights()
    await _refresh_endfield()


@on_start
async def _first_refresh() -> None:
    in_background(_startup_refresh(), "Game calendar: the first refresh")


# ── 指令 ────────────────────────────────────────────────────────────────


def calendar_choice() -> tuple[str, list[list[tuple[str, str]]]]:
    """两款游戏共用的指令先用按钮问的选项：单看某一款，或两款一起。"""
    return "**活动日历** 看哪一款？", [[("明日方舟：终末地", ENDFIELD.command), ("明日方舟", ARKNIGHTS.command)], [("一起看", f"/{BOTH_WORDS[0]}活动")]]


async def _drop(tasks: list[asyncio.Task]) -> None:
    """中途出错时还没用上的图：停掉并等它收尾，不留下没人取的异常。"""
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


@on_message(COMMAND_ORDER)
def calendar(message: Message) -> Work | None:
    """游戏的叫法有十几种，大小写、中间空不空格都行，一条条列成指令太多：和指令一起问，自己认。"""
    alone = not message.mentions and not message.files
    return show_calendar(found.groupdict()) if alone and (found := COMMAND.match(message.text)) else None


async def show_calendar(words: dict[str, str | None]) -> None:
    named = [game for game in GAMES if words.get(game.key)]
    # 没指明游戏：先用按钮问看哪个。日历本身就是最终回答，下面不再挂按钮。
    # 无文字兜底：按钮发不出时不用先问，下面直接发两款游戏的日历
    if not named and not words.get("both") and await send_buttons(*calendar_choice()):
        return
    asked = named or list(GAMES)
    ready = [game for game in asked if (data := game.load())["activities"]
             or (game.key == "endfield" and any(p.get("extra") for p in data.get("pools", [])))]
    if not ready:
        await finish(NOT_READY)
    now = datetime.now(CN)
    drawing = [asyncio.create_task(calendar_picture(game, now)) for game in ready]  # 几张图一起画，按 ready 的顺序发
    try:
        for task in drawing:
            try:
                picture = await task
            except Exception as e:
                logger.warning(f"Game calendar render failed: {type(e).__name__}")
                await finish(NOT_DRAWN)
            await answer(picture)
    finally:
        await _drop(drawing)


@command("活动通知预览", owners_only=True)
async def preview_notice(asked: Asked) -> None:
    game = ARKNIGHTS if any(word in asked.text.lower() for word in ARKNIGHTS_WORDS) else ENDFIELD
    now = datetime.now(CN)
    items = merge.notices(game.load()["activities"])
    coming = [a for a in items if a["start"] > now]
    sample = [a for a in coming if a["start"] == coming[0]["start"]] if coming else open_now(items, now)[-1:]
    if not sample:
        await finish("没有可预览的活动")
    moment = max(now, sample[0]["start"])  # 显示成开放那一刻的样子
    await answer(await notice_picture(game, sample, moment))
