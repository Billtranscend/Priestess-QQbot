"""定时看明日方舟游戏内的公告列表，有新的、改过的才取正文，存成一份快照给日历和开启通知用。"""

from __future__ import annotations

import asyncio
from collections.abc import Collection
from datetime import datetime
from pathlib import Path

import httpx
from nonebot.exception import MatcherException

from ..api import arknights as api
from ..arknights import plain
from ..schemas.arknights import Event, Notice, Snapshot
from . import ark_official
from .sources import SOURCE_LIMIT, again, load, settle

GAP = 1.0  # 秒：正文一篇一篇地取，中间歇一下
FAILED = "明日方舟日历：官方公告 已连续 24 小时刷新失败，我会继续使用已有数据。"
WHO = "Arknights calendar"
_lock = asyncio.Lock()


async def _catch_up(client: httpx.AsyncClient, known: dict[str, Notice], listed: dict[str, int]) -> Exception | None:
    """把新的、改过的取来放进 known。哪一篇取不到、读不懂，就少那一篇，下次再取；返回最后遇到的错误。"""
    error = None
    for cid, updated in listed.items():
        if cid in known and known[cid].updated == updated:
            continue
        await asyncio.sleep(GAP)
        try:
            known[cid] = await api.notice(client, cid)
        except (httpx.HTTPError, ValueError) as e:
            error = e
    return error


def _going_on(event: Event, now: datetime) -> bool:
    return now < (event.shop_end or event.end or event.start)


def _read_all(snapshot: Snapshot, listed: Collection[str], now: datetime) -> None:
    """从存着的公告里读出日程。

    撤下了的公告，写着的事都过去了才丢：大活动后半段的卡池也写在最早那一篇里。一件都还没开始就撤下的不要：是换成了另一篇（改期）。
    """
    found: dict[tuple[bool, str, object], Event] = {}
    for notice in sorted(snapshot.notices.values(), key=lambda one: one.updated):  # 同一件事写在两篇里：后改的为准
        events = ark_official.read(notice)
        if notice.cid not in listed:
            events = [event for event in events if not event.web]
            if all(event.start > now or not _going_on(event, now) for event in events):
                del snapshot.notices[notice.cid]
                continue
        found.update({(event.pool, plain(event.name), event.start.date()): event for event in events})
    snapshot.events = [*found.values()]
    # 常驻的标准寻访、中坚寻访没有写成文字的公告，只有一张图，点开去的就是那个卡池
    snapshot.banners = {one.pool: one.banner for one in snapshot.notices.values() if one.pool and one.banner}


async def refresh(path: Path, now: datetime) -> None:
    if _lock.locked():
        return
    async with _lock:
        before, snapshot, error = load(path, Snapshot, WHO), load(path, Snapshot, WHO), None
        try:
            async with asyncio.timeout(SOURCE_LIMIT), httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
                listed = await again(lambda: api.listed(client), WHO)
                error = await _catch_up(client, snapshot.notices, listed)
            _read_all(snapshot, listed, now)
        except MatcherException:
            raise
        except Exception as e:
            error = e
        if error or snapshot.failure or snapshot != before:  # 每分钟看一次，多半什么都没变：不用再存
            await settle(path, snapshot, error, now, WHO, FAILED)
