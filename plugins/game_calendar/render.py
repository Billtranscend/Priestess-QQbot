"""活动日历和开放通知的页面：日历是一条竖着的时间线，通知是一行行的。样式在 themes.py。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape

from . import themes
from .services import merge
from .timeline import (
    CLOSE, FAR_END, IN_PROGRESS, NOTICE_DAYS, OPEN, PERMANENT, UPCOMING_DAYS, Item, Stop, day, moment, open_now, soon_after, span, timeline,
    weekday,
)

WIDTH = 860
SOON = timedelta(days=3)  # 截止时间比这更近的会变红
WEEK = timedelta(days=7)
COMING = "下个版本"
NOW = "现在"
TILES = {CLOSE: "最近截止", OPEN: "下一个开启"}
LOOKS = {CLOSE: "solid", OPEN: "hollow"}  # 正开着、要赶的是实心亮色，还没开的是空心
OPENED, OPENED_NONE = "正在开放 {}", "当前没有限时活动"
LEFT, LATER = "还剩 {}", "{}后"
MORE = "等 {} 项"
NONE = "暂无"
NO_UPCOMING_THROUGH = "{end:%m/%d %H:%M} 前暂无已公布的新活动"
NO_UPCOMING = "未来 {days} 天暂无已公布的新活动"
ROUGH_NOTE = "只写到旬的日子来自官方的制作组通讯，具体哪天以公告为准"
HEADHUNT = "寻访"  # 方舟的卡池种类自己就带着这个词
POOL_NAMES = {"角色": "角色池", "武器": "武器池"}


@dataclass(frozen=True)
class Game:
    key: str
    name: str
    kicker: str
    command: str
    load: Callable[[], dict]
    theme: themes.EndfieldTheme | themes.ArknightsTheme


def _page(game: Game, css: str, source: str, head: str, body: str, note: str = "") -> str:
    theme = game.theme
    lines = (f"时间均为北京时间 · 数据来自 {escape(source)}，以游戏内公告为准", note, f"活动日历发 {game.command}")
    foot = theme.foot("<br>".join(filter(None, lines)))
    return (f'<!doctype html><html><head><meta charset="utf-8"><style>{css}</style></head><body class="{theme.body_class}">'
            f"{head}{body}{foot}</body></html>")


def _art_box(src: str, kind: str = "") -> str:
    return f"<div class=\"art{' ' + kind if kind else ''}\" style=\"background-image:url('{escape(src)}')\"></div>" if src else ""


# ── 日历：时间线上的一块 ──────────────────────────────────────────────────────


def _ups(up: list[str]) -> str:
    return "UP " + "、".join(f"<b>{escape(name)}</b>" for name in up) if up else ""


def _small(*facts: str) -> str:
    """一行小字；放不下时在两件事之间换行。中间的点由样式画，换了行就没有。"""
    kept = "<i> </i>".join(f"<span>{fact}</span>" for fact in facts if fact)
    return f"<small>{kept}</small>" if kept else ""


def _plate(item: Item) -> str:
    """中坚寻访「跨年欢庆·中坚」：名字里已经有的不再写一遍，只写寻访。"""
    stem = item.kind.removesuffix(HEADHUNT)
    return HEADHUNT if stem and stem != item.kind and stem in item.name else POOL_NAMES.get(item.kind, item.kind)


def _pool_line(plate: str, name: str, ups: str = "") -> str:
    """名字和 UP 一行放不下时，UP 换到名字下面。"""
    named, featured = f"<b>{escape(name)}</b>" if name else "", f"<small>{ups}</small>" if ups else ""
    return f'<p class="pl"><i>{escape(plate)}</i><span>{named}{featured}</span></p>'


def _pool_text(item: Item) -> str:
    weapon = item.weapon
    if not weapon:
        return _pool_line(_plate(item), item.name) + _small(escape(item.note)) + _small(_ups(item.up), item.until)
    plate = POOL_NAMES["武器"]
    return (_pool_line(_plate(item), item.name, _ups(item.up)) + _pool_line(plate, weapon.name, _ups(weapon.up))
            + _small(item.until) + _small(weapon.later and f"{plate} {weapon.later}"))


def _activity_text(item: Item) -> str:
    kind = "" if item.kind in item.name else item.kind  # 苍白异动签到：名字里有了，不再写一遍
    quoted = ' class="q"' if item.name.startswith("「") else ""
    return f"<h4{quoted}>{escape(item.name)}</h4>" + _small(escape(kind), item.until) + _small(escape(item.note))


def _block(item: Item) -> str:
    look = "blk" + " pool" * item.pool + " bare" * (not item.art)
    art = _art_box(item.art, item.look)
    if item.art and item.weapon and item.weapon.art:
        art += f'<i class="wpn" style="background-image:url(\'{escape(item.weapon.art)}\')"></i>'
    return f'<div class="{look}">{art}<div class="tx">{_pool_text(item) if item.pool else _activity_text(item)}</div></div>'


# ── 日历：一个时刻 ────────────────────────────────────────────────────────


def _left(at: datetime, now: datetime) -> str:
    return span(at - now) if at - now < WEEK else f"{(at - now).days} 天"


def _hot(stop: Stop, now: datetime) -> bool:
    return stop.when.what == CLOSE and stop.when.at - now < SOON


def _look(stop: Stop, now: datetime) -> str:
    """菱形和标签的样子：实心、空心，三天内截止的变红，日子没定的用虚线。"""
    return LOOKS[stop.when.what] + " hot" * _hot(stop, now) + " rough" * stop.when.rough


def _left_text(stop: Stop, now: datetime) -> str:
    """开启的一周以外不写：数满二十四小时算一天，会和旁边的日期差一天。更新后的也不写：几点开服要等公告。"""
    at, what, label, _ = stop.when
    if what == CLOSE:
        return LEFT.format(_left(at, now))
    return LATER.format(_left(at, now)) if at - now < WEEK and not label else ""


def _date(at: datetime, now: datetime) -> str:
    """写年份的不写周几：一行放不下。"""
    text = day(at, now)
    if text.count("/") > 1:
        return f'<p class="day far"><b>{text}</b></p>'
    return f'<p class="day"><b>{text}</b>{weekday(at)}</p>'


def _clock(stop: Stop, now: datetime, same_day: bool) -> str:
    """左边的日子。同一天的第二个时刻不再写日期，也不写还剩多久，快到期的除外。"""
    at, what, label, rough = stop.when
    chip = f'<i class="chip">{what}</i>'
    if rough:
        return f'<p class="day"><b>{label}</b></p><p class="clock">{chip}</p>'
    left = "" if same_day and not _hot(stop, now) else _left_text(stop, now)
    return ("" if same_day else _date(at, now)) + f'<p class="clock"><b>{label or format(at, "%H:%M")}</b>{chip}</p>' + (
        f"<small>{left}</small>" if left else "")


def _node(look: str, clock: str, body: str) -> str:
    return f'<div class="st {look}"><div class="at">{clock}</div><div class="ax"><i></i></div><div class="bd">{body}</div></div>'


def _same_day(before: Stop | None, stop: Stop) -> bool:
    return bool(before and before.when.at.date() == stop.when.at.date() and not stop.when.rough and not stop.title)


def _stop(stop: Stop, before: Stop | None, now: datetime) -> str:
    same_day = _same_day(before, stop)
    title = f"<h3>{escape(stop.title)}<small>{COMING}</small></h3>" if stop.title else ""
    return _node(_look(stop, now) + " same" * same_day, _clock(stop, now, same_day), title + "".join(map(_block, stop.items)))


def _now_node(endless: list[Item], stops: list[Stop]) -> str:
    """开着几个，和没有截止日子的。"""
    opened = [*endless, *(item for stop in stops if stop.when.what == CLOSE for item in stop.items)]
    activities, pools = sum(not item.pool for item in opened), sum(item.count for item in opened if item.pool)
    parts = [f"<b>{count}</b> 个{what}" for count, what in ((activities, "活动"), (pools, "卡池")) if count]
    summary = OPENED.format("，".join(parts)) if parts else OPENED_NONE
    return _node("now", f'<p class="clock"><b>{NOW}</b></p>', f'<p class="count">{summary}</p>' + "".join(map(_block, endless)))


# ── 日历：上面两格和整页 ─────────────────────────────────────────────────────


def _nearest(stop: Stop, now: datetime) -> tuple[str, str]:
    """那一刻的大字，和小字里的日子。"""
    at, _, label, rough = stop.when
    if rough:
        return label, ""
    if label:  # 几点开服要等公告，不写还有多久
        return f"{day(at, now)} {label}", weekday(at)
    return _left(at, now), moment(at, now)


def _tile(what: str, stops: list[Stop], now: datetime, none: str = "") -> str:
    """只说最近的那一刻：还有多久、几点、头一项叫什么、一共几项。"""
    look, value, when, name, more = LOOKS[what], NONE, "", none, ""
    if stop := next((stop for stop in stops if stop.when.what == what), None):
        look, (value, when) = _look(stop, now), _nearest(stop, now)
        name = stop.title or stop.items[0].name or stop.items[0].kind
        count = sum(item.count for item in stop.items)
        more = MORE.format(count) if count > 1 and not stop.title else ""
    line = " · ".join(filter(None, (when, escape(name))))
    return f'<div class="{look}"><p><i></i>{TILES[what]}</p><b>{value}</b><small><span>{line}</span>{more}</small></div>'


def _no_upcoming(data: dict, now: datetime) -> str:
    until = merge.horizon(data, now, UPCOMING_DAYS)
    return NO_UPCOMING_THROUGH.format(end=until) if until == data.get("version_end") else NO_UPCOMING.format(days=UPCOMING_DAYS)


def calendar_html(game: Game, now: datetime, art: dict[str, str] | None = None, data: dict | None = None) -> str:
    if data is None:
        data = game.load()
    theme = game.theme
    endless, stops = timeline(data, now, art or {})
    head = theme.head(f"{game.kicker} · Event Calendar", f"{game.name} <em>活动日历</em>", f"{now:%Y/%m/%d} {weekday(now)} {now:%H:%M} · 北京时间")
    tiles = _tile(CLOSE, stops, now) + _tile(OPEN, stops, now, _no_upcoming(data, now))
    line = _now_node(endless, stops) + "".join(_stop(stop, before, now) for before, stop in zip([None, *stops], stops))
    note = ROUGH_NOTE if any(stop.when.rough for stop in stops) else ""
    return _page(game, theme.calendar_css(WIDTH), data["source"], head, f'<div class="sum">{tiles}</div><div class="line">{line}</div>', note)


# ── 开放通知 ────────────────────────────────────────────────────────────


def _deadline(end: datetime | None, now: datetime, shop_end: datetime | None) -> str:
    """一行右侧的单元格：截止时间、剩余时间（以及商店兑换到什么时候）。"""
    if end is None or end - now > FAR_END:
        return f'<div class="dl"><b class="perm">{PERMANENT}</b></div>'
    left = end - now
    shop = f"<span>兑换至 {moment(shop_end, now)}</span>" if shop_end else ""
    return f'<div class="dl"><b>{moment(end, now)} 截止</b><span class="{"hot" if left < SOON else ""}">还剩 {span(left)}</span>{shop}</div>'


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


def _upcoming_rows(theme, items: list[dict], now: datetime, art: dict[str, str]) -> str:
    rows = ""
    for a in items:
        if a.get("instant"):
            rows += _row(theme, a, f'<div class="dl"><b>{moment(a["start"], now)}</b></div>', art)
            continue
        until = f'{moment(a["end"], now)} 截止</span><span>持续 {span(a["end"] - a["start"])}' if a["end"] else (
            "" if a.get("limited") else PERMANENT)
        rows += _row(theme, a, f'<div class="dl"><b>{moment(a["start"], now)} 开启</b><span>{until}</span></div>', art)
    return rows


def notice_html(
    game: Game, opened: list[dict], now: datetime, art: dict[str, str] | None = None, data: dict | None = None,
) -> str:
    """开放通知：每个新活动一块大板，带截止时间，下面是其他正在进行的活动。"""
    if data is None:
        data = game.load()
    theme, art = game.theme, art or {}
    keys = {a["key"] for a in opened}
    head = theme.head(
        f"{game.kicker} · Event Notice",
        f"{game.name} <em>活动开启</em>",
        f"{now:%Y/%m/%d} {weekday(now)} · 北京时间",
        f"NEW<b>{len(opened)}</b>",
    )
    body = ""
    for a in opened:
        if a["end"]:
            end = f'<div class="end"><span>截止</span><b>{moment(a["end"], now)}</b><em>还剩 {span(a["end"] - now)}</em></div>'
        else:  # 限时、但还不知道哪天结束的，不写截止
            end = "" if a.get("limited") else f'<div class="end"><span>截止</span><b>{PERMANENT}</b></div>'
        src = art.get(a["key"], "")
        body += (
            f'<div class="hero{" pic" if src else ""}">{_art_box(src)}<div class="hk"><i>已开启</i>{theme.tag(a["kind"])}</div><h2>{escape(a["name"])}</h2>{end}'
            f'<div class="from">{moment(a["start"], now)} 开启</div></div>'
        )
    others = [a for a in open_now(data["activities"], now) if a["key"] not in keys]
    if others:
        body += theme.card("同时进行中", _open_rows(theme, others, now, art), "按截止时间排序")
    soon = [a for a in soon_after(data, now) if a["key"] not in keys]
    if soon:
        body += theme.card("即将开启", _upcoming_rows(theme, soon, now, art), f"未来 {NOTICE_DAYS} 天")
    return _page(game, theme.notice_css(WIDTH), data["source"], head, body)
