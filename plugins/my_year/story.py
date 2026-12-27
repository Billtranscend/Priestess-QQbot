"""一个账号这一年的几件事：两款游戏写成同一个样子，由 page.py 画。

一年按北京时间算。过了年再看，日子停在 12 月 31 日。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from plugins.open_box import amount

YEAR = 2026  # 每年十二月换一次，指令的名字跟着变
CN = timezone(timedelta(hours=8))
LAST_DAY = date(YEAR, 12, 31)
START, END = (int(datetime(year, 1, 1, tzinfo=CN).timestamp()) for year in (YEAR, YEAR + 1))
FAR = 1 << 40  # 比什么时候都晚
FIGURES = 4  # 一行放得下几个数
STAR_WORDS = "一二三四五六"

Figure = tuple[str, str, str]  # 名字、数、单位


# ── 日子 ───────────────────────────────────────────────────────

def day_of(moment: int) -> date:
    return datetime.fromtimestamp(moment, CN).date()


def this_year(moment: int) -> bool:
    return START <= moment < END


def days_since(day: date) -> int:
    """到今天一共几天，头一天也算。"""
    return (min(datetime.now(CN).date(), LAST_DAY) - day).days + 1


def written(day: date) -> str:
    return f"{day.month} 月 {day.day} 日"


# ── 图上的东西 ──────────────────────────────────────────────────

@dataclass(frozen=True, slots=True)
class Newcomer:
    """这一年来的一位干员。"""

    name: str
    stars: int
    avatar: str
    joined: int

    @property
    def day(self) -> date:
        return day_of(self.joined)


@dataclass(frozen=True, slots=True)
class Moment:
    """值得记一笔的事，和它的主角。"""

    label: str
    who: Newcomer
    said: str
    title: str = ""  # 大字写什么，空的写他的名字


@dataclass(frozen=True, slots=True)
class Cloth:
    picture: str
    name: str
    who: str  # 是谁的
    when: str  # 哪天到手的


@dataclass(frozen=True, slots=True)
class Panel:
    """半幅宽的一块：上面几个数，下面是几件事、几个人，或者几条进度，有哪样画哪样。"""

    title: str
    figures: tuple[Figure, ...]
    note: str = ""
    moments: tuple[Moment, ...] = ()
    crew: tuple[tuple[Newcomer, str], ...] = ()  # （谁，头像下面写什么）
    crew_label: str = ""
    bars: tuple[tuple[str, float], ...] = ()  # （名字，做完了多少）


@dataclass(frozen=True, slots=True)
class Story:
    name: str
    uid: str
    said: tuple[str, ...]  # 名字下面的话
    art: str  # 立绘
    starring: str  # 立绘上的是谁
    figures: tuple[Figure, ...]
    newcomers: tuple[Newcomer, ...]
    moments: tuple[Moment, ...]
    panels: tuple[Panel, ...] = ()
    clothes: tuple[Cloth, ...] = ()
    more_clothes: int = 0  # 还有几套没画


# ── 两款游戏一样的算法 ──────────────────────────────────────────────

def figures(*rows: Figure) -> tuple[Figure, ...]:
    """是 0 的不写，从前往后留放得下的几个。"""
    return tuple(row for row in rows if row[1] != "0")[:FIGURES]


def sanity(label: str, spent: float) -> Figure:
    value, _, unit = amount(spent).partition(" ")
    return label, value, unit


def by_arrival(newcomers: Iterable[Newcomer]) -> tuple[Newcomer, ...]:
    """先来的在前。同一次十连里来的，星级高的算后来，说起最近来的是谁时就说他；星级也一样的照名字排，每次看都是同一位。"""
    return tuple(sorted(newcomers, key=lambda one: (one.joined, one.stars, one.name)))


def first_of(newcomers: Iterable[Newcomer]) -> Newcomer:
    """第一位六星；没有六星时是星级最高的里面第一个来的。"""
    return min(newcomers, key=lambda one: (-one.stars, one.joined))


def star_word(one: Newcomer) -> str:
    return f"{STAR_WORDS[one.stars - 1]}星"


def busiest(newcomers: tuple[Newcomer, ...], *named: Newcomer) -> tuple[Moment, ...]:
    """来人最多的那一天，用那天星级最高的一位作主角。一天最多一位，或者那天的人别处（named）都写过了，就没有。"""
    day, count = max(Counter(one.day for one in newcomers).items(), key=lambda item: (item[1], item[0]))
    others = [one for one in newcomers if one.day == day and one not in named]
    if count == 1 or not others:
        return ()
    who = first_of(others)
    return (Moment("最热闹的一天", who, f"{who.name}等 {count} 位", title=written(day)),)
