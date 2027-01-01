"""把官方公告并进解包的日程，日历展示和解包开放通知分别保留自己的时间。"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..schemas.endfield import Event, Snapshot, Version
from .official import LEVEL, UPDATE

AKE_SOURCE = "AKEData 游戏解包（版本 {version}）"
OFFICIAL = "官方公告"
SOURCE_SEPARATOR = " · "
KINDS = (  # 公告里的一条是哪一种，先看标题里有没有这些词，再看标题自己写着的类型
    ("赛季", "赛季"), ("新区域", "区域"), ("新系列", "丰碑"), ("签到", "签到"),
    ("作战演练", "试用"), ("网页", "网页"), ("理智补给", "理智"),
)
SAID = {"叙事": "干员", "引入": "探索"}  # 标题自己写的类型 -> 解包收进来以后日历上的标签，免得同一个活动前后两个样
# 终末地活动 id 的开头 -> 简短的类型标签；没有的用游戏表里的标签。
ID_KINDS = (
    ("activity_high_difficulty", "高难"), ("activity_stamina", "理智"), ("activity_checkin", "签到"), ("activity_char_trial", "试用"),
    ("characterguide", "干员"), ("web_", "网页"), ("activity_map", "探索"), ("activity_limited_formula", "制造"),
    ("activity_submit", "物资"), ("activity_contingency", "合约"), ("activity_seasontower", "回响"), ("activity_puzzle", "解谜"),
)
POOL_KINDS = {"operator": "角色", "arsenal": "武器"}  # 和解包卡池行的类别一样
UPDATE_KIND = "更新"
NEW_LEVEL = "·新关卡"
EXTRA = "extra:"
SAME = timedelta(days=3)  # 同名活动开始时间相差这么多以内算同一项
POOL_SAME = timedelta(days=30)  # 卡池名字一个月内不会重复，延期几天也还是同一个池
SERIES = re.compile(r"「([^」]+)」")  # 赛季这类子项写成「玩法名」加子项名
SUFFIX = re.compile(
    r"(?:限时签到活动|限时签到|签到活动|签到|叙事活动|建设活动|引入活动|挑战活动|趣味活动|馈赠活动|"
    r"限时活动|网页活动|限时挑战|特许寻访|常驻玩法|常驻活动|拍照活动|供给活动|免费登录活动|新手活动|联动活动|"
    r"集成生产活动|生产活动|庆典活动|重构(?:寻访|申领)(?:第?[\d一二三四五六七八九十]+期?)?|"
    r"第[\d一二三四五六七八九十]+期|开放)+$"
)


def normalize(name: str) -> str:
    """只消去来源间的写法差异，保留系列、赛季和更新节点的区别。"""
    name = re.sub(r"^「([^」]+)」[^「」]*叙事活动$", r"\1", name)
    name = re.sub(r'[「」“”\s·・！!]', "", name).replace("－", "-")
    name = SUFFIX.sub("", name).replace("新赛季", "")
    if name.endswith((UPDATE, LEVEL)):
        return name
    if name.endswith("作战演练"):
        return "作战演练"
    return re.sub(r"(?:新关卡|特别篇.+|新空间组.+)$", "", name)


def kind_of(activity_id: str, tag: str) -> str:
    lowered = activity_id.lower()
    return next((label for prefix, label in ID_KINDS if lowered.startswith(prefix)), tag)


def horizon(data: dict, now: datetime, days: int) -> datetime:
    """日历列到什么时候。知道本版哪天结束就列到那时：下一版的要等它的公告，解包里提前写着的时间不准。"""
    end = data.get("version_end")
    return end if end and now < end else now + timedelta(days=days)


def reopens(version: Version | None, guess: datetime | None) -> datetime | None:
    """最近一次换版几点开服：版本说明写着的最准；它还没出来、解包先到了的，照解包推算的。"""
    return version.startsAt if version and (not guess or version.startsAt.date() >= guess.date()) else guess


@dataclass
class Entry:
    start: datetime
    raw: dict | None = None
    order: int = 0
    official: Event | None = None


def _attach(groups: dict[tuple[bool, str], list[Entry]], events: list[Event]) -> None:
    """按规范化后的名字和开始时间对。"""
    for event in events:
        group = groups[event.pool, normalize(event.title)]
        near = [e for e in group if abs(e.start - event.start) <= (POOL_SAME if event.pool else SAME)]
        free = [e for e in near if e.official is None]
        if near and not free:
            continue  # 公告把一项写了两遍
        closest = min(free, key=lambda e: abs(e.start - event.start), default=None)
        if closest is None:
            closest = Entry(event.start)
            group.append(closest)
        closest.official = event


def _reopened(start: datetime | None, version: Version | None) -> datetime | None:
    """维护中什么都不开放：解包里停服中（07:00）开始的，从开服算。"""
    return version.startsAt if start and version and version.closedAt <= start < version.startsAt else start


def _times(entry: Entry, version: Version | None) -> dict[str, datetime | None]:
    """公告写明的时间最准；结束只写「维护前」、日期是推算的，排在解包后面。"""
    raw, event = entry.raw or {}, entry.official
    end = raw.get("end")
    if event is None:
        return {"start": _reopened(raw.get("start"), version), "end": end}
    return {"start": event.start, "end": (end or event.end) if event.until_maintenance else (event.end or end)}


def _name(event: Event) -> str:
    """公告里的一条在日历上叫什么。"""
    if event.pool:
        return event.title.split("」")[0].lstrip("「")
    if event.category == "update":
        return re.sub(rf"\s*({UPDATE}|{LEVEL})$", r" \1", event.title.replace("「", "").replace("」", ""))
    return event.title


def _extra(event: Event) -> dict:
    """解包里没有的一条。限时活动也发开放通知（told）：解包有时先放出时间，名字晚几天才到；赛季这类子项，和没写哪天结束的（多半是常驻玩法的更新）不发。"""
    name = _name(event)
    kind = next((kind for part, kind in KINDS if part in event.title), SAID.get(event.kind, event.kind))
    if event.category == "update":
        kind = UPDATE_KIND
    timed = event.category == "limited" and bool(event.end or event.until_maintenance)
    return {"key": f"{EXTRA}{event.category}:{name}|{event.start.isoformat()}", "name": name,
            "kind": POOL_KINDS.get(event.category, kind), "up": list(event.up), "extra": True,
            "keys": {key(name, event.start)}, "told": timed and not SERIES.match(name),
            "instant": event.category == "update"}


def _row(entry: Entry, version: Version | None) -> dict:
    event = entry.official
    row = entry.raw.copy() if entry.raw else _extra(event)
    if entry.raw and "keys" in entry.raw:
        # 公告写的名字和时间也记在 keys 里：先照公告通知过的，解包补上以后不再通知一次
        row["notice"] = {**entry.raw, "start": _reopened(entry.raw["start"], version),
                         "keys": entry.raw["keys"] | ({key(_name(event), event.start)} if event else set())}
        row["order"] = entry.order
    if entry.raw and event and row["name"].endswith(NEW_LEVEL):
        row["name"] = event.title
    row.update(_times(entry, version))
    if event and event.category == "update":
        row["instant"] = True
    if event and event.until_maintenance and not row["end"]:
        row["limited"] = True  # 限时活动，只是版本结束时间还不知道：不当成常驻内容
    elif event and not event.pool and not row["end"] and not row.get("instant"):
        row["recent"] = True
    return row


def _borrow(row: dict, parents: dict[str, dict]) -> None:
    """解包没有的子项（战争回响的各个赛季）用所属玩法的活动图和颜色，出图时截图的底部。"""
    if row.get("extra") and (series := SERIES.match(row["name"])) and (parent := parents.get(series[1])):
        row["art"], row["color"], row["borrowed"] = parent["art"], parent.get("color", ""), True


def merge(data: dict, snapshot: Snapshot) -> dict:
    """复刻池还没配对，两种池可以分别校时。"""
    if not snapshot.official:
        return data
    groups = defaultdict(list)
    for pool, rows in ((False, data["activities"]), (True, data["pools"])):
        for order, row in enumerate(rows):
            groups[pool, normalize(row["name"])].append(Entry(row["start"], raw=row, order=order))
    _attach(groups, snapshot.official)
    parents = {row["name"]: row for row in data["activities"] if row.get("art")}
    activities, pools = [], []
    for (pool, _), entries in groups.items():
        for entry in entries:
            row = _row(entry, snapshot.version)
            _borrow(row, parents)
            (pools if pool else activities).append(row)
    sources = [data["source"]] if data["activities"] or data["pools"] else []
    return {"activities": sorted(activities, key=lambda a: a["start"]), "pools": pools,
            "version_end": snapshot.version.endsAt if snapshot.version else None,
            "source": SOURCE_SEPARATOR.join([*sources, OFFICIAL])}


def key(name: str, start: datetime) -> str:
    """通知用来识别活动的：同一个名字、同一个开放时间。"""
    return f"{name}|{start:%Y/%m/%d %H:%M}"


def notices(items: list[dict]) -> list[dict]:
    """通知用原始解包的名字和时间，包括首次运行的历史记录；只有停服中开始的，时间改成公告里的开服时间。

    解包里还没有的限时活动照公告的排在后面。解包一条都没有是数据还没同步：不能只凭公告就算开始记录。
    """
    original = sorted((a for a in items if not a.get("extra")), key=lambda a: a.get("order", 0))
    return [a.get("notice", a) for a in original] + [a for a in items if original and a.get("told")]
