"""对齐三份日程，日历展示和解包开放通知分别保留自己的时间。"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from nonebot import logger

from ..schemas.endfield import Event, Snapshot, Version
from .official import LEVEL, UPDATE

AKE_SOURCE = "AKEData 游戏解包（版本 {version}）"
OFFICIAL = "官网公告"
COMMUNITY = "ef-cal.mogujun.icu"
SOURCE_SEPARATOR = " · "
CONFLICT = "{name} 的{field}时间：解包 {a:%m/%d %H:%M}，ef-cal {b:%m/%d %H:%M}"
FIELDS = {"start": "开始", "end": "结束"}
KINDS = (
    ("赛季", "赛季"), ("新区域", "区域"), ("新系列", "丰碑"), ("签到", "签到"),
    ("作战演练", "试用"), ("网页", "网页"), ("理智补给", "理智"),
)
POOL_KINDS = {"operator": "角色", "arsenal": "武器"}  # 和解包卡池行的类别一样
UPDATE_KIND = "更新"
NEW_LEVEL = "·新关卡"
EXTRA = "extra:"
POOL_ID = re.compile(r"[a-z]+_\d+_\d+_\d+")
MINUTE = timedelta(minutes=1)
MAINTENANCE = timedelta(days=1)  # 版本之间停服维护的时段不会更长
SAME = timedelta(days=3)  # 同名活动开始时间相差这么多以内算同一项
POOL_SAME = timedelta(days=30)  # 卡池名字一个月内不会重复，延期几天也还是同一个池
SHOP = re.compile(r"(?:物资)?兑换处$")  # ef-cal 把活动的兑换阶段单列一条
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


def versions(snapshot: Snapshot) -> list[Version]:
    known = snapshot.community.versions if snapshot.community else []
    return [*known, *([snapshot.version] if snapshot.version else [])]


def horizon(data: dict, now: datetime, days: int) -> datetime:
    # activeVersionKey 可能提前指向已经建档但尚未开服的下一版。
    end = next((v.endsAt for v in data.get("versions", []) if v.endsAt and v.startsAt <= now < v.endsAt), now)
    return min(now + timedelta(days=45), max(now + timedelta(days=days), end))


@dataclass
class Entry:
    start: datetime
    raw: dict | None = None
    order: int = 0
    official: Event | None = None
    community: Event | None = None
    shop: Event | None = None  # ef-cal 单列的兑换阶段


def maintenance(versions: list[Version]) -> list[tuple[datetime, datetime]]:
    """停服维护的时段：官网写明的为准，其余按上一版结束到下一版开服推算。"""
    stated = [(v.closedAt, v.startsAt) for v in versions if v.closedAt and v.closedAt < v.startsAt]
    gaps = list(stated)
    for version in versions:
        if not version.endsAt:
            continue
        opened = min((v.startsAt for v in versions if v.startsAt >= version.endsAt), default=None)
        if (opened and opened - version.endsAt <= MAINTENANCE
                and not any(closed < opened and version.endsAt < reopened for closed, reopened in stated)):
            gaps.append((version.endsAt, opened))
    return gaps


def _fit(moment: datetime | None, field: str, gaps: list[tuple[datetime, datetime]]) -> datetime | None:
    """维护中什么都不开放：解包里维护中开始的从开服算，维护中结束的算到停服。"""
    for closed, opened in gaps:
        if moment and field == "start" and closed <= moment < opened:
            return opened
        if moment and field == "end" and closed < moment <= opened:
            return closed
    return moment


def _attach(groups: dict[tuple[bool, str], list[Entry]], events: list[Event], field: str) -> None:
    """按规范化后的名字和开始时间对。"""
    for event in events:
        group = groups[event.pool, normalize(event.title)]
        near = [e for e in group if abs(e.start - event.start) <= (POOL_SAME if event.pool else SAME)]
        free = [e for e in near if getattr(e, field) is None]
        if near and not free:
            continue  # 同一来源把一项写成两条，比如活动和它的兑换处
        closest = min(free, key=lambda e: abs(e.start - event.start), default=None)
        if closest is None:
            closest = Entry(event.start)
            group.append(closest)
        setattr(closest, field, event)


def _differ(*moments: datetime | None) -> bool:
    known = [t for t in moments if t is not None]
    return len(known) > 1 and max(known) - min(known) > MINUTE


def _time(entry: Entry, field: str, row: dict, gaps: list, alerts: dict[str, str] | None,
          now: datetime | None) -> datetime | None:
    """官网写明的时间最准；官网只给相对写法、日期靠版本推算的，排在解包后面。
    维护时段只校正不可靠的时间：解包的开始常落在停服中（07:00），ef-cal 常写到开服；
    官网写明的时间和解包的结束时间不动。已经过去的差异不再报告：私聊只为还没到的时间。"""
    official = getattr(entry.official, field, None)
    raw = (entry.raw or {}).get(field)
    raw = _fit(raw, field, gaps) if field == "start" else raw
    community = _fit(getattr(entry.community, field, None), field, gaps)
    derived = entry.official is not None and (
        entry.official.until_maintenance if field == "end" else entry.official.estimated_start
    )
    order = (raw, official, community) if derived else (official, raw, community)
    chosen = next((t for t in order if t is not None), None)
    if alerts is None or not now:
        return chosen
    if official and not derived:
        if _differ(official, raw, community) and max(t for t in order if t) > now:
            name = re.sub(r"\d{5,}", "<id>", row["name"])
            logger.info(f"Endfield calendar {name} {field} mismatch: using official time {official:%Y-%m-%d %H:%M}")
    elif raw and community and _differ(raw, community) and max(raw, community) > now:
        key = f"{row.get('id') or row['key']}|{field}|{raw}|{community}"
        alerts[key] = CONFLICT.format(name=row["name"], field=FIELDS[field], a=raw, b=community), max(raw, community)
    return chosen


def _extra(entry: Entry) -> dict:
    event = entry.official or entry.community
    name = event.title
    if event.pool:
        name = name.split("」")[0].lstrip("「")
    elif event.category == "update":
        name = re.sub(rf"\s*({UPDATE}|{LEVEL})$", r" \1", name.replace("「", "").replace("」", ""))
    kind = next((kind for part, kind in KINDS if part in event.title), "")
    if event.category == "update":
        kind = UPDATE_KIND
    # 游戏自己的卡池 id 能查到官方卡池页的横幅
    pool_id = entry.community.poolId if entry.community else None
    key = pool_id if event.pool and pool_id and POOL_ID.fullmatch(pool_id) else f"{EXTRA}{event.category}:{name}|{event.start.isoformat()}"
    return {"key": key, "name": name, "kind": POOL_KINDS.get(event.category, kind),
            "up": list(entry.official.up) if entry.official else [], "extra": True, "instant": event.category == "update"}


def _split(entry: Entry) -> bool:
    """解包把兑换截止当成活动结束，ef-cal 另有更早的生产截止和对得上的兑换截止：拆成截止和兑换至。"""
    raw = entry.raw or {}
    production = entry.community.end if entry.community else None
    shop = entry.shop.end if entry.shop else None
    return bool(raw.get("end") and production and shop and not raw.get("shop_end")
                and getattr(entry.official, "end", None) is None
                and production < raw["end"] and abs(shop - raw["end"]) <= MINUTE)


def _row(entry: Entry, gaps: list, alerts: dict | None, now: datetime | None) -> dict:
    event = entry.official or entry.community
    row = entry.raw.copy() if entry.raw else _extra(entry)
    if entry.raw and "keys" in entry.raw:
        row["notice"] = entry.raw
        row["order"] = entry.order
    if entry.raw and event and row["name"].endswith(NEW_LEVEL):
        row["name"] = event.title
    split = _split(entry)
    for field in FIELDS:
        row[field] = _time(entry, field, row, gaps, None if split and field == "end" else alerts, now)
    if split:
        row["end"], row["shop_end"] = entry.community.end, row["end"]
    if event and event.category == "update":
        row["instant"] = True
    if not row["end"] and entry.official is not None and entry.official.until_maintenance:
        row["limited"] = True  # 限时活动，只是版本结束时间还不知道：不当成常驻内容
    elif event and not event.pool and not row["end"] and not row.get("instant"):
        row["recent"] = True
    return row


def _borrow(row: dict, parents: dict[str, dict]) -> None:
    """解包没有的子项（战争回响的各个赛季）用所属玩法的活动图和颜色，出图时截图的底部。"""
    if row.get("extra") and (series := SERIES.match(row["name"])) and (parent := parents.get(series[1])):
        row["art"], row["color"], row["borrowed"] = parent["art"], parent.get("color", ""), True


def _shops(groups: dict[tuple[bool, str], list[Entry]], events: list[Event]) -> None:
    """兑换阶段只挂到同名、同期的解包活动上；解包没有的就不列。"""
    for event in events:
        name = SHOP.sub("", normalize(event.title))
        entry = next((e for e in groups.get((False, name), []) if e.raw and abs(e.start - event.start) <= SAME), None)
        if entry and entry.shop is None:
            entry.shop = event


def merge(data: dict, snapshot: Snapshot, alerts: dict[str, tuple[str, datetime]] | None = None,
          now: datetime | None = None) -> dict:
    """刷新时收集冲突（私聊的话和记到什么时候），出图只读。复刻池还没配对，两种池可以分别校时。"""
    community = snapshot.community
    if not snapshot.official and not community:
        return data
    groups = defaultdict(list)
    for pool, rows in ((False, data["activities"]), (True, data["pools"])):
        for order, row in enumerate(rows):
            groups[pool, normalize(row["name"])].append(Entry(row["start"], raw=row, order=order))
    _attach(groups, snapshot.official, "official")
    if community:
        # 占位的日期不算公布；启程寻访、基础寻访这类常驻卡池日历不列；兑换阶段另外对
        events = [e for e in community.events if not e.startUnknown and not (e.pool and e.permanent)]
        _attach(groups, [e for e in events if not SHOP.search(e.title)], "community")
        _shops(groups, [e for e in events if SHOP.search(e.title)])
    gaps = maintenance(versions(snapshot))
    parents = {row["name"]: row for row in data["activities"] if row.get("art")}
    activities, pools = [], []
    for (pool, _), entries in groups.items():
        for entry in entries:
            row = _row(entry, gaps, alerts, now)
            _borrow(row, parents)
            (pools if pool else activities).append(row)
    sources = [data["source"]] if data["activities"] or data["pools"] else []
    if snapshot.official:
        sources.append(OFFICIAL)
    if community:
        sources.append(COMMUNITY)
    return {"activities": sorted(activities, key=lambda a: a["start"]), "pools": pools,
            "versions": versions(snapshot), "source": SOURCE_SEPARATOR.join(sources)}


def notices(items: list[dict]) -> list[dict]:
    """通知只用原始解包的名字、时间和去重键，包括首次运行的历史记录。"""
    original = sorted((a for a in items if not a.get("extra")), key=lambda a: a.get("order", 0))
    return [a.get("notice", a) for a in original]
