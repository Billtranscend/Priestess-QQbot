"""/zmd开盒 未拥有：已经实装、这张卡上却没有的干员，取自终末地资料库的索引。

游戏数据会提前写进还没开放的干员，所以只收开过的卡池里有的，和有群友持有的（活动送的干员不进卡池）。
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from plugins import endfield_wiki as wiki
from plugins.endfield_wiki.data import char_icon_url

from .query import OperatorQuery, entry_kinds

BEIJING = timezone(timedelta(hours=8))
PLAYER = "管理员"  # 人人都有；索引里还分男女


@dataclass(frozen=True, slots=True)
class MissingOperator:
    id: str
    name: str
    stars: int
    element: str
    profession: str


def ready() -> bool:
    """资料库收录过没有：全新部署的头几分钟还没有索引。"""
    return bool(wiki._index())


def _first_opened(index: dict, now: datetime) -> dict[str, datetime]:
    """开过的角色池里的干员 → 最早那个池的开放时间。日期空着、写法不对的池子不算，和活动日历一样。"""
    lineups = index.get("gacha_pools") or {}
    first: dict[str, datetime] = {}
    for pool in (index.get("calendar") or {}).get("pools") or []:
        try:
            opened = datetime.strptime(pool.get("open"), "%Y/%m/%d %H:%M:%S")
        except (TypeError, ValueError):
            continue
        if pool["kind"] != "char" or opened > now:
            continue
        lineup = (lineups.get(pool["id"]) or {}).get("all") or []
        for name in (*pool["up"], *(operator["name"] for operator in lineup)):
            first[name] = min(opened, first.get(name, opened))
    return first


def _held_by_members() -> set[str]:
    with contextlib.suppress(Exception):
        from plugins import endfield_guide  # 用到时再取：不依赖插件的加载顺序

        return set(endfield_guide.build_store.holdings(endfield_guide.echo_store.optout())[1])
    return set()


def list_missing(owned: Collection[str], query: OperatorQuery) -> list[MissingOperator]:
    """星级高的在前，同星级新实装的在前；不进卡池的没有日期，都比开服时就有的新。"""
    index = wiki._index() or {}
    first = _first_opened(index, datetime.now(BEIJING).replace(tzinfo=None))
    released = (_held_by_members() | first.keys()) - {PLAYER, *owned}
    found = [
        MissingOperator(entry["id"], entry["name"], entry["rarity"], entry["element"], entry["profession"])
        for entry in (index.get("operators") or {}).values()
        if entry["name"] in released and query.allows(entry["rarity"], entry["name"], entry_kinds(entry))
    ]
    return sorted(found, key=lambda each: (each.stars, first.get(each.name, datetime.max), each.id), reverse=True)


async def pictures(operators: list[MissingOperator]) -> list[str]:
    """资料库存着的头像，取不到的是空的。"""
    return await asyncio.gather(*(
        wiki._cached_image(char_icon_url(operator.id), f"chr_{operator.id}.png") for operator in operators
    ))
