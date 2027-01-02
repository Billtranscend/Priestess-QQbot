"""活动日历的时间线：把活动和卡池排成一个个时刻。这里只排数据，画成图在 render.py。

开着的排在截止那一刻，没有截止日子的另外放；还没开的排在开启那一刻，到什么时候写在它那一块里。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import NamedTuple

from .schemas.arknights import Ahead
from .schemas.endfield import CN, Coming, Guide
from .services import merge

CLOSE, OPEN = "截止", "开启"
UPDATED = "更新后"  # 停服更新以后开的不写钟点：维护可能延长
IN_PROGRESS, PERMANENT = "进行中", "常驻开放"
UNTIL, SHOP_UNTIL = "至 {}", "兑换至 {}"
THROUGH = "至 {} 结束"  # 离「下个版本」那一条可能很远，写明是哪个版本
RENDER = "#render"  # 武器自身图片的 art 键
WEEKDAYS = "一二三四五六日"
UPCOMING_DAYS = 14  # 日历往后看多少天
NOTICE_DAYS = 7  # 开放通知里只写这么近的
LONG_WINDOW = timedelta(days=7)  # 持续一年的明日方舟模式（集成战略、生息演算、卫戍协议·规程）只在开放前后这么长时间内显示
MAINTENANCE = timedelta(days=1)  # 限时活动停服前结束，转成常驻的那一份开服才开始：隔着的不到这么久
NEAR = timedelta(days=180)  # 这么近的日子不用写年份，跨年的时候也看得明白
FAR_END = timedelta(days=5 * 365)  # 比这更远的截止时间等于没有：卫戍协议·规程 写的是 2099 年


# ── 列哪些 ──────────────────────────────────────────────────────────────


def _in_window(activity: dict, now: datetime) -> bool:
    """长期模式只在开放前后显示：一年后的截止时间对谁都没用。"""
    return not activity.get("long") or activity["start"] - LONG_WINDOW <= now < activity["start"] + LONG_WINDOW


def turned_permanent(activity: dict, items: list[dict]) -> bool:
    """限时活动转成常驻，解包里另有一行：它早就开着，不是新开放。"""
    return activity["end"] is None and any(
        a["name"] == activity["name"] and a["start"] < activity["start"] and a["end"] and activity["start"] - a["end"] < MAINTENANCE for a in items
    )


def open_now(items: list[dict], now: datetime) -> list[dict]:
    """即将结束的排在前面，近期新增的常驻内容排在最后。"""
    return sorted(
        (a for a in items if a["start"] <= now and not a.get("instant") and _in_window(a, now)
         and (now < a["end"] if a["end"] else a.get("limited") or a.get("recent") and now - a["start"] < LONG_WINDOW)),
        key=lambda a: (a["end"] is None, a["end"]),
    )


def upcoming(items: list[dict], now: datetime, *, until: datetime | None = None) -> list[dict]:
    limit = until or now + timedelta(days=UPCOMING_DAYS)
    return [a for a in items if now < a["start"] < limit and _in_window(a, now) and not turned_permanent(a, items)]


def soon_after(data: dict, now: datetime) -> list[dict]:
    """开放通知下面的「即将开启」：和日历一样，下一版的不提前写。"""
    return upcoming(data["activities"], now, until=min(now + timedelta(days=NOTICE_DAYS), merge.horizon(data, now, NOTICE_DAYS)))


def current_pools(rows: list[dict], now: datetime, until: datetime | None = None) -> list[dict]:
    limit = until or now + timedelta(days=UPCOMING_DAYS)
    shown = [p for p in rows if (not p["end"] or now < p["end"]) and p["start"] < limit]
    return sorted(shown, key=lambda p: (p["start"] > now, p["end"] is None, p["end"]))


def listed(data: dict, now: datetime) -> tuple[list[dict], list[dict]]:
    """日历上列的活动和卡池。"""
    until, items = merge.horizon(data, now, UPCOMING_DAYS), data["activities"]
    return open_now(items, now) + upcoming(items, now, until=until), current_pools(data["pools"], now, until)


# ── 日子怎么写 ────────────────────────────────────────────────────────────


def weekday(value: datetime) -> str:
    return f"周{WEEKDAYS[value.weekday()]}"


def day(value: datetime, now: datetime) -> str:
    return f"{value:%m/%d}" if abs(value - now) < NEAR else f"{value:%Y/%m/%d}"


def moment(value: datetime, now: datetime) -> str:
    return f"{day(value, now)} {weekday(value)} {value:%H:%M}"


def _short(value: datetime, now: datetime) -> str:
    """一块里的小字：只是顺带一提的日子，不写周几。"""
    return f"{day(value, now)} {value:%H:%M}"


def span(delta: timedelta) -> str:
    minutes = max(int(delta.total_seconds() // 60), 0)
    days, hours = minutes // 1440, minutes % 1440 // 60
    if days:
        return f"{days} 天 {hours} 小时" if hours else f"{days} 天"
    return f"{hours} 小时 {minutes % 60} 分" if hours else f"{minutes % 60} 分钟"


# ── 一块 ────────────────────────────────────────────────────────────────


@dataclass
class Weapon:
    """和角色池同时结束的武器池。"""

    name: str
    up: list[str]
    art: str
    later: str  # 晚几天才开的：哪天开


@dataclass
class Item:
    """时间线上的一块：一个活动，或一个卡池（复刻的角色池和武器池合成一块）。"""

    name: str  # 卡池没有自己的名字时是空的
    kind: str
    art: str = ""  # 横幅的地址
    look: str = "tab"  # 横幅是哪一种，样式见 themes.py
    until: str = ""  # 还没开的到什么时候；开着的兑换到什么时候，或者没有截止日子
    note: str = ""
    pool: bool = False
    up: list[str] = field(default_factory=list)
    weapon: Weapon | None = None

    @property
    def count(self) -> int:
        """算几个：武器池还没开的不算它。"""
        return 1 + bool(self.weapon and not self.weapon.later)


def _until(end: datetime | None, now: datetime, waiting: bool, endless: str) -> str:
    """开着的不写截止的日子：时间线上有。"""
    if not end or end - now >= FAR_END:
        return endless
    return UNTIL.format(_short(end, now)) if waiting else ""


def _activity(row: dict, now: datetime, art: dict[str, str]) -> Item:
    waiting = row["start"] > now
    if row.get("limited") and not row["end"]:  # 限时，只是还不知道哪天结束
        endless = "" if waiting else IN_PROGRESS
    else:
        endless = "" if row.get("instant") else PERMANENT
    until = _until(row["end"], now, waiting, endless)
    if row.get("shop_end") and not waiting and not until:
        until = SHOP_UNTIL.format(_short(row["shop_end"], now))
    return Item(row["name"], row["kind"], art.get(row["key"], ""), "borrowed" if row.get("borrowed") else "tab", until)


def _weapon(pool: dict, now: datetime, art: dict[str, str]) -> Weapon | None:
    if not (row := pool.get("weapon")):
        return None
    later = f"{_short(row['start'], now)} {OPEN}" if row["start"] > max(now, pool["start"]) else ""
    return Weapon(row["name"], row["up"], art.get(row["key"] + RENDER, ""), later)


def _pool(row: dict, now: datetime, art: dict[str, str]) -> Item:
    waiting, weapon = row["start"] > now, _weapon(row, now, art)
    until = _until(row["end"], now, waiting, "" if waiting else IN_PROGRESS)
    return Item(row["name"] if row["name"] != row["kind"] else "", row["kind"], art.get(row["key"], ""), "duo" if weapon else "pool",
                until, row.get("note", ""), True, row["up"], weapon)


def coming_key(row: Coming) -> str:
    """下个版本的一条在 art 里的键。"""
    return f"coming:{row.id}"


def _coming(row: Coming, version: str, now: datetime, waiting: bool, art: dict[str, str]) -> Item:
    if row.category == "outfit":  # 谁的、怎么来；什么时候下架不知道
        return Item(row.title, " · ".join([*row.up, row.kind]), art.get(coming_key(row), ""), "cut")
    kind = merge.POOL_KINDS[row.category] if row.pool else merge.kind_of(row.id, row.kind)
    endless = THROUGH.format(version) if row.through else "" if row.pool else PERMANENT
    return Item(row.title, kind, art.get(coming_key(row), ""), "poster" if row.pool else "cut",
                _until(row.end, now, waiting, endless), pool=row.pool, up=row.up)


# ── 排成时刻 ──────────────────────────────────────────────────────────────


class When(NamedTuple):
    at: datetime
    what: str
    label: str = ""  # 代替钟点的「更新后」，代替日期的「1 月上旬」
    rough: bool = False  # 只知道哪一旬：at 是那一旬的最后一刻，只用来排先后


@dataclass
class Stop:
    """时间线上的一个时刻。"""

    when: When
    items: list[Item]
    title: str = ""  # 下个版本的更新：哪个版本


def _when(start: datetime, end: datetime | None, now: datetime, label: str = "") -> When | None:
    """排在哪一刻；没有截止日子的是 None。有的写到 03:59:59，和 03:59 是同一刻。"""
    if label or start > now:
        return When(start.replace(second=0, microsecond=0), OPEN, label)
    if end and end - now < FAR_END:
        return When(end.replace(second=0, microsecond=0), CLOSE)
    return None


def _update(data: dict, now: datetime) -> datetime | None:
    """还没更新完的版本排在哪一刻。版本说明出来以前只有导览页，那上面写的是停服中的一刻，过了也还没开。"""
    guide, reopens = data.get("coming"), data.get("reopens")
    if guide and (not reopens or reopens < guide.opens):
        return guide.opens
    return reopens if reopens and reopens > now else None


def _told(row: Coming, opens: datetime, known: list[tuple[dict, Item]]) -> tuple[dict, Item] | None:
    """公告里写着的同一个。理智补给、作战演练一版里开好几次，名字都一样，哪天开也要对得上。"""
    name, start, near = merge.normalize(row.title), row.start or opens, merge.POOL_SAME if row.pool else merge.SAME
    for told, item in known:
        if item.pool == row.pool and merge.normalize(told["name"]) == name and abs(told["start"] - start) <= near:
            return told, item
    return None


def _borrow(told: dict, item: Item, guided: Item) -> None:
    """公告没有图的用导览页的；只写着开到维护前、还不知道是哪天的，到什么时候也照导览页写，那上面写常驻的除外。"""
    if not item.art:
        item.art, item.look = guided.art, guided.look
    if told.get("limited") and not told["end"] and guided.until != PERMANENT:
        item.until = guided.until or item.until


def _next_version(guide: Guide, known: list[tuple[dict, Item]], update: datetime | None, now: datetime,
                  art: dict[str, str]) -> Iterator[tuple[When | None, Item]]:
    """导览页上的。known 是更新以后才开、已经列了的：公告也写了的照公告，没有的才借导览页的。"""
    for row in guide.rows:
        label, start = UPDATED if row.at_update and update else "", row.start or update or now
        if row.category == "outfit" and not label:  # 只预告：更新完就不是活动了
            continue
        item = _coming(row, ".".join(map(str, guide.version)), now, bool(label) or start > now, art)
        if told := _told(row, guide.opens, known):
            _borrow(*told, item)
        else:
            yield _when(start, row.end, now, label), item


def _rough(row: Ahead, art: dict[str, str]) -> tuple[When, Item]:
    """最晚哪天开，就排在那天。"""
    at = datetime.combine(row.until, time(23, 59), CN)
    return When(at, OPEN, row.when, True), Item(row.name, row.kind, art.get(row.banner, ""), note=row.note)


def _placed(data: dict, update: datetime | None, now: datetime, art: dict[str, str]) -> list[tuple[When | None, Item]]:
    activities, pools = listed(data, now)
    rows = [(row, _activity(row, now, art)) for row in activities] + [(row, _pool(row, now, art)) for row in pools]
    placed = [(_when(row["start"], row["end"], now, UPDATED if row["start"] == update else ""), item) for row, item in rows]
    if guide := data.get("coming"):
        known = [(row, item) for row, item in rows if row["start"] >= guide.opens]
        placed += _next_version(guide, known, update, now, art)
    return placed + [_rough(row, art) for row in data.get("ahead") or []]


def timeline(data: dict, now: datetime, art: dict[str, str]) -> tuple[list[Item], list[Stop]]:
    """开着、没有截止日子的，和后面的一个个时刻：先到的在前，同一时刻先截止、后开启，卡池排在活动前面。"""
    guide, update = data.get("coming"), _update(data, now)
    endless: list[Item] = []
    stops: dict[When, list[Item]] = {}
    title = ""
    if guide and update:
        title = ".".join(map(str, guide.version)) + (f"「{guide.title}」" if guide.title else "")
        stops[When(update, OPEN, UPDATED)] = []  # 没有一更新就开的，更新那天也是一个时刻
    for when, item in sorted(_placed(data, update, now, art), key=lambda one: not one[1].pool):
        (stops.setdefault(when, []) if when else endless).append(item)
    order = sorted(stops, key=lambda when: (when.at, when.what == OPEN, when.label))
    return endless, [Stop(when, stops[when], title if when.label == UPDATED else "") for when in order]
