"""/zmd开盒 未拥有：已经实装、这个账号却没有的干员和武器，取自终末地资料库的索引。

游戏数据会提前写进还没开放的，所以只收开过的卡池里有的，和有群友用着的（活动送的不进卡池）。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from plugins import endfield_wiki as wiki
from plugins.endfield_wiki.data import char_icon_url, weapon_icon_url

from .query import OperatorQuery, entry_kinds
from .training import NUMERALS

BEIJING = timezone(timedelta(hours=8))
PLAYER = "管理员"  # 人人都有；索引里还分男女
USUAL_LEVELS = 2  # 没写星级时只列最高的两档武器：再低的常被拆掉，列出来一长串


@dataclass(frozen=True, slots=True)
class MissingOperator:
    id: str
    name: str
    stars: int
    element: str
    profession: str


@dataclass(frozen=True, slots=True)
class MissingWeapon:
    icon: str
    name: str
    stars: int
    type: str


@dataclass(frozen=True, slots=True)
class Missing:
    operators: list[MissingOperator]
    weapons: list[MissingWeapon] = field(default_factory=list)
    with_weapons: bool = False  # 武器也看了；筛选词只说干员时不看
    usual: str = ""  # 没写星级时，看的是哪几档武器
    unread: bool = False  # 要看武器，森空岛这次没给

    def pages(self, operators: int, weapons: int) -> list[tuple[list[MissingOperator], list[MissingWeapon]]]:
        """每页放几位干员、几把武器。武器接在最后几位干员下面，放不下的另起一页，多出不超过两排的不值得再翻一页。"""
        people, arms = _cut(self.operators, operators), _cut(self.weapons, weapons)
        if len(arms) > 1 and len(arms[-1]) <= weapons // 4:
            arms[-2:] = [arms[-2] + arms[-1]]
        return [*((each, []) for each in people[:-1]), (people[-1], arms[0]), *(([], each) for each in arms[1:])]


def _cut[T](items: list[T], size: int) -> list[list[T]]:
    return [items[start : start + size] for start in range(0, len(items), size)] or [[]]


def ready() -> bool:
    """资料库收录过没有：全新部署的头几分钟还没有索引。"""
    return bool(wiki._index())


def _first_opened(index: dict, kind: str) -> dict[str, datetime]:
    """开过的卡池里有的 → 最早那个池的开放时间；kind 是 char 或 weapon。日期空着、写法不对的池子不算，和活动日历一样。"""
    now = datetime.now(BEIJING).replace(tzinfo=None)
    lineups = index.get("gacha_pools") or {}
    first: dict[str, datetime] = {}
    for pool in (index.get("calendar") or {}).get("pools") or []:
        try:
            opened = datetime.strptime(pool.get("open"), "%Y/%m/%d %H:%M:%S")
        except (TypeError, ValueError):
            continue
        if pool["kind"] != kind or opened > now:
            continue
        lineup = (lineups.get(pool["id"]) or {}).get("all") or []
        for name in (*pool["up"], *(each["name"] for each in lineup)):
            first[name] = min(opened, first.get(name, opened))
    return first


def _seen_on_members(what: str) -> set[str]:
    """群友持有的干员（held）、拿着的武器（wielded）；读不了时是空的。"""
    with contextlib.suppress(Exception):
        from plugins import endfield_guide  # 用到时再取：不依赖插件的加载顺序

        return getattr(endfield_guide.build_store, what)(endfield_guide.echo_store.optout())
    return set()


def list_missing(owned: Collection[str], query: OperatorQuery) -> list[MissingOperator]:
    """星级高的在前，同星级新实装的在前；不进卡池的没有日期，都比开服时就有的新。"""
    index = wiki._index() or {}
    first = _first_opened(index, "char")
    released = (_seen_on_members("held") | first.keys()) - {PLAYER, *owned}
    found = [
        MissingOperator(entry["id"], entry["name"], entry["rarity"], entry["element"], entry["profession"])
        for entry in (index.get("operators") or {}).values()
        if entry["name"] in released and query.allows(entry["rarity"], entry["name"], entry_kinds(entry))
    ]
    return sorted(found, key=lambda each: (each.stars, first.get(each.name, datetime.max), each.id), reverse=True)


def skland_number(weapon_id: str) -> str:
    """森空岛的武器编号，是游戏里的编号算出来的。"""
    return hashlib.md5(weapon_id.encode(), usedforsecurity=False).hexdigest()


def usual_stars() -> list[int]:
    """没写星级时列哪几档武器，高的在前。最高的是卡池里开过的，不看还没开放的。"""
    index = wiki._index() or {}
    first = _first_opened(index, "weapon")
    highest = max((each["rarity"] for each in (index.get("weapons") or {}).values() if each["name"] in first), default=0)
    return list(range(highest, max(0, highest - USUAL_LEVELS), -1))


def star_names(stars: list[int]) -> str:
    return "和".join(f"{NUMERALS[each]}星" for each in stars)


def list_weapons(owned: Collection[str], query: OperatorQuery) -> list[MissingWeapon] | None:
    """owned 是森空岛的武器编号；一个也对不上时是 None：是编号换了写法，不是一把都没有。

    先后和干员一样，只是不进卡池的在同星级的最后：武器里它们大多是开服就有的。
    """
    index = wiki._index() or {}
    entries = list((index.get("weapons") or {}).values())
    held = {entry["name"] for entry in entries if skland_number(entry["id"]) in owned}  # 同名的是一把武器的两种样子
    if not held:
        return None
    first = _first_opened(index, "weapon")
    released = (_seen_on_members("wielded") | first.keys()) - held
    stars = query.stars or usual_stars()
    found = {
        entry["name"]: MissingWeapon(entry["icon"], entry["name"], entry["rarity"], entry["type"])
        for entry in reversed(entries) if entry["name"] in released and entry["rarity"] in stars
        and (not query.weapon_types or entry["type"] in query.weapon_types)
    }
    return sorted(found.values(), key=lambda each: (each.stars, first.get(each.name, datetime.min), each.icon), reverse=True)


async def pictures(operators: list[MissingOperator], weapons: list[MissingWeapon]) -> tuple[list[str], list[str]]:
    """资料库存着的头像和武器图，取不到的是空的。"""
    kept = await asyncio.gather(
        *(wiki._cached_image(char_icon_url(each.id), f"chr_{each.id}.png") for each in operators),
        *(wiki._cached_image(weapon_icon_url(each.icon), f"wpn_{each.icon}.png") for each in weapons))
    return kept[: len(operators)], kept[len(operators) :]
