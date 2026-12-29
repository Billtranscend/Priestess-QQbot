"""定时看明日方舟游戏内的公告列表，有新的、改过的才取正文，存成一份快照给日历和开启通知用。"""

from __future__ import annotations

import asyncio
from collections.abc import Collection
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from loguru import logger

from ..api import arknights as api
from ..arknights import GARRISON_ISSUE, plain
from ..schemas.arknights import Ahead, Event, Notice, Snapshot
from . import ark_ahead, ark_merge, ark_official
from .sources import SOURCE_LIMIT, _save, _tell, again, load, settle

PROBLEM = "明日方舟数据需要核对：{}"
MISSED = "公告有日期却没读出日程（{}）"
UNLISTED = "游戏表有日程，公告里没读到（{}）"
OPEN_ENDED = timedelta(days=21)  # 没写哪天结束的新玩法，开放后这么久公告才算过去：撤下得早，它会跑回「接下来」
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
    return now < (event.shop_end or event.end or event.start + OPEN_ENDED)


def _letter(notice: Notice, missed: set[str]) -> list[Ahead]:
    """制作组通讯读不懂时只少这一份预告，别的公告照样读。"""
    try:
        return ark_ahead.read(notice, missed)
    except ValueError as e:
        logger.warning(f"{WHO} newsletter: {type(e).__name__}")
        missed.add(notice.title)
        return []


def _read_all(snapshot: Snapshot, listed: Collection[str], now: datetime) -> dict[str, str]:
    """从存着的公告里读出日程。

    撤下了的公告，写着的事都过去了才丢：大活动后半段的卡池也写在最早那一篇里。一件都还没开始就撤下的不要：是换成了另一篇（改期）。
    """
    found: dict[tuple[bool, str, object], Event] = {}
    problems = {}
    ahead, letters = [], {ark_ahead.number(notice) for notice in snapshot.notices.values()}
    for notice in sorted(snapshot.notices.values(), key=lambda one: one.updated):  # 同一件事写在两篇里：后改的为准
        missed: set[str] = set()
        events = ark_official.read(notice, missed)
        ahead = ark_ahead.join(ahead, _letter(notice, missed), {ark_ahead.number(notice)}, now.date())
        if notice.cid in listed:
            for name in missed:
                problems[f"{notice.day.year}/{plain(name) or name}"] = MISSED.format(name)
        if notice.cid not in listed:
            events = [event for event in events if not event.web]
            if all(event.start > now or not _going_on(event, now) for event in events):
                del snapshot.notices[notice.cid]
                continue
        found.update({(event.pool, plain(event.name), event.start.date()): event for event in events})
    snapshot.events = [*found.values()]
    snapshot.ahead = ark_ahead.join(snapshot.ahead, ahead, letters, now.date())  # 通讯只在列表里挂几天，撤下以后还留着
    # 常驻的标准寻访、中坚寻访没有写成文字的公告，只有一张图，点开去的就是那个卡池
    snapshot.banners = {one.pool: one.banner for one in snapshot.notices.values() if one.pool and one.banner}
    return problems


async def _report(path: Path, snapshot: Snapshot, problems: dict[str, str]) -> None:
    keys = problems.keys() - snapshot.reported
    if not keys:
        return
    snapshot.reported.update(keys)
    _save(path, snapshot)
    logger.warning(f"Arknights calendar: {len(keys)} new game data issues")
    if not await _tell(PROBLEM.format("、".join(sorted({problems[k] for k in keys}))), WHO):
        snapshot.reported.difference_update(keys)
        _save(path, snapshot)


def missing_rows(snapshot: Snapshot, table: dict, now: datetime) -> dict[str, str]:
    """只核对近期开放的有名日程。过期的公告会撤下，常驻池只有图，甄选不列。"""
    if not snapshot.notices or snapshot.failure:
        return {}
    problems = {}
    for pool, part in ((False, "game_activities"), (True, "pools")):
        rows = []
        for row in table.get(part) or ():
            start = datetime.fromtimestamp(row["start"], now.tzinfo)
            if not now - timedelta(days=1) <= start <= now or row["end"] < now.timestamp():
                continue
            if pool and (row["name"] == row["kind"] or row["id"] in snapshot.banners
                         or ark_official.CHOSEN.search(row["name"])):
                continue
            rows.append(dict(row, start=start, end=datetime.fromtimestamp(row["end"], now.tzinfo)))
        ark_merge._pair(rows, [event for event in snapshot.events if event.pool == pool])
        for row in rows:
            name = plain(row["name"])
            year = row["start"].year
            if not any(f"{one}/{name}" in snapshot.reported for one in (year, year - 1)):
                problems[f"table:{row['id']}"] = UNLISTED.format(row["name"])
    return problems


async def check_table(path: Path, table: dict, now: datetime, issues: set[str]) -> None:
    async with _lock:
        snapshot = load(path, Snapshot, WHO)
        problems = missing_rows(snapshot, table, now)
        if table.get("garrison_issue"):
            problems[GARRISON_ISSUE] = GARRISON_ISSUE
        problems.update({issue: issue for issue in issues})
        await _report(path, snapshot, problems)


async def refresh(path: Path, now: datetime) -> None:
    if _lock.locked():
        return
    async with _lock:
        before, snapshot, error = load(path, Snapshot, WHO), load(path, Snapshot, WHO), None
        try:
            async with asyncio.timeout(SOURCE_LIMIT), httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
                listed = await again(lambda: api.listed(client), WHO)
                error = await _catch_up(client, snapshot.notices, listed)
            problems = _read_all(snapshot, listed, now)
        except Exception as e:
            error = e
        if error or snapshot.failure or snapshot != before:  # 每分钟看一次，多半什么都没变：不用再存
            await settle(path, snapshot, error, now, WHO, FAILED)
        if not error:
            await _report(path, snapshot, problems)
