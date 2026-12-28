"""把官方公告并进明日方舟的日程。

游戏数据表要等更新那天才有；公告提前几天就写着时间，开放时间也最准（数据表里写的是维护前的整点）。
数据表有的，照公告改开放时间、补上兑换截止和横幅；还没有的先用公告里的顶上，等它有了再合成一行。
"""

from __future__ import annotations

from datetime import timedelta

from ..arknights import SAME_DAY, SAME_MOMENT, activity_word, plain
from ..schemas.arknights import Event, Snapshot
from .merge import OFFICIAL, SOURCE_SEPARATOR, key

OFFICIAL_KEY = "official:"


def _same_day(row: dict, event: Event) -> bool:
    """同一天开放：数据表里写的常是维护前的整点，差几个小时。"""
    return abs(row["start"] - event.start) <= timedelta(seconds=SAME_DAY)


def _same_name(row: dict, event: Event) -> bool:
    return _same_day(row, event) and plain(event.name) == plain(row["name"]) != ""


def _like_name(row: dict, event: Event) -> bool:
    mine, theirs = plain(event.name), plain(row["name"])
    return _same_day(row, event) and bool(mine and theirs) and (mine in theirs or theirs in mine)


def _same_time(row: dict, event: Event) -> bool:
    return bool(_same_day(row, event) and row["end"] and event.end
                and abs(row["end"] - event.end) <= timedelta(seconds=SAME_MOMENT))


def _who(up: list[str], note: str) -> set[str]:
    """卡池里的 6★：固定的 UP，或者说明里列出来的。"""
    return {*up} or {*note.partition("：")[2].split("、")} - {""}


def _pair(rows: list[dict], events: list[Event]) -> dict[int, dict]:
    """第几项是哪一行，认出来的从 rows 里拿走。

    先认名字一样的，再认一个名字里带着另一个的；剩下的里面，起止都一样的也算（数据表里叫登录领取奖励，公告里叫特别登录活动）。
    """
    found: dict[int, dict] = {}
    for same in (_same_name, _like_name, _same_time):
        for number, event in enumerate(events):
            if number in found or event.instant or event.web:
                continue
            if row := next((row for row in rows if same(row, event)), None):
                rows.remove(row)
                found[number] = row
    return found


def _new(event: Event) -> dict:
    """数据表还没有的。没写截止的新玩法，开放后显示一阵子（recent）；后半段的关卡、网页上的不另外通知。"""
    name = key(event.name, event.start)
    return {"key": OFFICIAL_KEY + name, "keys": {name}, "name": event.name, "kind": event.kind, "start": event.start,
            "end": event.end, "shop_end": event.shop_end, "art": event.banner, "instant": event.instant,
            "limited": event.web, "recent": not (event.end or event.web), "extra": event.web or event.instant}


def _merged(row: dict, event: Event) -> dict:
    """写在公告里的都照公告的。公告这边的 key 也是它的：两边先后出现，提醒过一次就不再提醒。"""
    kind = activity_word(f'{row["name"]} {event.kind}') or event.kind or row["kind"]
    return {**row, "name": event.name, "kind": kind, "start": event.start,
            "end": event.end or row["end"], "shop_end": event.shop_end, "art": event.banner,
            "keys": row["keys"] | {key(event.name, event.start)}}


def _activities(raw: list[dict], events: list[Event]) -> list[dict]:
    left = [*raw]
    found = _pair(left, events)
    rows = [_merged(found[number], event) if number in found else _new(event) for number, event in enumerate(events)]
    return sorted([*left, *rows], key=lambda row: row["start"])


def _pool_row(rows: list[dict], event: Event) -> dict | None:
    """同时开的卡池常有好几个，名字又常是空的：名字对不上时要里面的 6★ 也对得上。"""
    together = [row for row in rows if _same_time(row, event)]
    same = _who(event.up, event.note)
    found = next((row for row in together if row["name"] == event.name), None) or next(
        (row for row in together if row["name"] == row["kind"] and same & _who(row["up"], row.get("note", ""))), None)
    if found is not None:
        rows.remove(found)
    return found


def _pools(raw: list[dict], snapshot: Snapshot) -> list[dict]:
    left = [{**row, "art": row["art"] or snapshot.banners.get(row["key"], "")} for row in raw]
    rows = []
    for event in (event for event in snapshot.events if event.pool):
        row = _pool_row(left, event)
        if row is None:
            row = {"key": OFFICIAL_KEY + key(event.name, event.start), "kind": event.kind, "end": event.end, "art": ""}
        rows.append({**row, "name": event.name, "start": event.start, "up": row.get("up") or event.up,
                     "note": row.get("note") or event.note, "art": row["art"] or event.banner})
    return left + rows


def merge(data: dict, snapshot: Snapshot) -> dict:
    if not snapshot.events:
        return data
    return {"activities": _activities(data["activities"], [event for event in snapshot.events if not event.pool]),
            "pools": _pools(data["pools"], snapshot), "source": data["source"] + SOURCE_SEPARATOR + OFFICIAL}
