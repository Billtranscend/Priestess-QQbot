"""定时读游戏内的官方公告，存成一份快照给终末地日历用；一整天都读不到时私聊超级用户一次。

明日方舟的公告在 ark_sources.py，重试、存盘和私聊用这里的。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from loguru import logger
from pydantic import BaseModel

from plugins.shared import tell_superusers, write_json

from ..api import endfield as api
from ..schemas.endfield import Article, Failure, Snapshot, Version
from . import guide, official
from .merge import normalize

FAILED = "终末地日历：官方公告 已连续 24 小时刷新失败，我会继续使用已有数据。"
UNREAD = "终末地日历：这一版的更新说明可能换了写法，我没有全读懂，/zmd活动 上会缺东西。{}"
UNREAD_SECTION = "「{}」这一节一条都没读出来（这一版本来就没有的话不用管）。"
GUIDE_UNREAD = "终末地日历：官方的新版本导览页换了写法，我读不懂，/zmd活动 上先不写下个版本开什么。"
UNREAD_NAMES = "解包里这一版开的 {} 个活动，有 {} 个在公告里对不上：{}。"
WHO = "Endfield calendar"
SOURCE_LIMIT = 300  # 秒：读一次公告的上限，平时几秒。httpx 的超时管不住一点一点发数据的服务器
RETRY_SECONDS = 10  # 官方公告偶尔回 522 或超时：同一次刷新里隔一会儿再取一次
_lock = asyncio.Lock()


def load[S: BaseModel](path: Path, kind: type[S] = Snapshot, who: str = WHO) -> S:
    try:
        return kind.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return kind()
    except (ValueError, OSError) as e:
        logger.warning(f"{who} cache: {type(e).__name__}")
        return kind()


class Incomplete(Exception):
    """公告解析不完整，这次刷新仍算失败。"""


def _carry(notices: dict[str, Article], previous: dict[str, Article]) -> None:
    """挤出列表、但还有用的公告留下：版本说明，和它之后发的卡池公告（改期、补充）。"""
    release = next((a for a in notices.values() if a.title.endswith(api.VERSION_SUFFIX)), None)
    if not release:
        release = next((a for a in previous.values() if a.title.endswith(api.VERSION_SUFFIX)), None)
        if release:
            notices[release.cid] = release
    for cid, old in previous.items():
        if cid not in notices and release and old.displayTime > release.displayTime:
            notices[cid] = old


def _version(article: Article, data: dict, last: Version | None) -> Version | None:
    """公告只写“维护前”，没有日子：什么时候结束看解包里这个版本的时间；解包一时没有（索引正在重建）就用上次的。"""
    version = official.version_of(article)
    if version:
        known = last.endsAt if last and last.title == version.title else None
        version.endsAt = next((end for start, end in data["versions"] if start and end and start <= version.startsAt < end), known)
    return version


def _parse(notices: dict[str, Article], snapshot: Snapshot, data: dict) -> bool:
    """解析公告，返回是否完整。取到的公告总是存下；版本说明解析不出时保留上一次的结果。"""
    snapshot.notices = notices
    release = next((a for a in notices.values() if a.title.endswith(api.VERSION_SUFFIX)), None)
    version = _version(release, data, snapshot.version) if release else None
    events = official.release(release, version) if release else []
    if release and not events:
        return False
    if release and release.cid == snapshot.release and _worse(events, version, snapshot):
        # 同一篇版本说明这次解析出的比上次少：多半是公告改了写法，先用上次的
        logger.warning("Endfield calendar release notes parsed less than before")
        return False
    # 同一卡池的单独公告和版本说明只留一份，发布得晚的为准。列表里都是近期公告，卡池名字不会重复
    unique = {(e.pool, normalize(e.title), e.start): (release.displayTime, e) for e in events}
    for article in notices.values():
        if article is release:
            continue
        for event in official.pools(article, version):
            name = normalize(event.title)
            key = next((k for k in unique if k[0] and k[1] == name), (True, name, event.start))
            if key not in unique or unique[key][0] <= article.displayTime:
                unique[key] = (article.displayTime, event)
    if not unique:
        return False
    snapshot.version = version
    snapshot.official = [event for _, event in unique.values()]
    if release:
        snapshot.release, snapshot.release_events = release.cid, len(events)
    return True


def _worse(events: list, version: Version | None, snapshot: Snapshot) -> bool:
    return len(events) < snapshot.release_events or snapshot.version is not None and version is None


def _doubts(snapshot: Snapshot, data: dict) -> str:
    """这一版的更新说明哪里没读懂；都读懂了是空的。"""
    version, release = snapshot.version, snapshot.notices[snapshot.release]
    opened = [a["name"] for a in data["activities"] if version.closedAt <= a["start"] < version.endsAt]
    said = {normalize(event.title) for event in snapshot.official if not event.pool}
    lost = [name for name in opened if normalize(name) not in said]
    names = UNREAD_NAMES.format(len(opened), len(lost), "、".join(lost)) if len(lost) * 2 > len(opened) else ""
    return "".join(map(UNREAD_SECTION.format, official.unread(release, version))) + names


async def _check(path: Path, snapshot: Snapshot, data: dict) -> None:
    """一篇新的版本说明，等解包也换到这一版（知道它哪天结束）再对一遍；一篇只说一次。"""
    if snapshot.checked == snapshot.release or not (snapshot.version and snapshot.version.endsAt):
        return
    if (doubts := _doubts(snapshot, data)) and not await _tell(UNREAD.format(doubts), WHO):
        return
    snapshot.checked = snapshot.release
    _save(path, snapshot)


async def _tell(text: str, who: str) -> bool:
    try:
        return await tell_superusers(text, who)
    except Exception as e:
        logger.warning(f"{who} alert: {type(e).__name__}")
        return False


def _transient(e: Exception) -> bool:
    """连不上、超时或服务器出错时再取一次可能就好了；内容不对再取也一样。"""
    if isinstance(e, httpx.HTTPStatusError):
        return e.response.status_code >= 500
    return isinstance(e, httpx.TransportError)


async def again[T](ask: Callable[[], Awaitable[T]], who: str) -> T:
    """取一次；连不上、服务器出错的话歇一会儿再取一次。"""
    try:
        return await ask()
    except Exception as e:
        if not _transient(e):
            raise
        logger.info(f"{who} official: {type(e).__name__}, retrying in {RETRY_SECONDS}s")
    await asyncio.sleep(RETRY_SECONDS)
    return await ask()


async def _read(snapshot: Snapshot, data: dict) -> None:
    async with asyncio.timeout(SOURCE_LIMIT), httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
        notices = {a.cid: a for a in await again(lambda: api.notices(client), WHO)}
    _carry(notices, snapshot.notices)
    if not _parse(notices, snapshot, data):
        raise Incomplete


async def _look_ahead(snapshot: Snapshot, version: str, now: datetime) -> None:
    """下个版本开什么。读不到不算这次刷新失败：下一次再看；换了写法的只说一次。"""
    if not version:  # 索引正在重建，不知道现在是哪一版
        return
    if snapshot.guide and not guide.is_next(snapshot.guide, version, now):
        snapshot.guide = None
    page = ""
    try:
        async with asyncio.timeout(SOURCE_LIMIT), httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            page = await api.guide_script(client)
            if page == snapshot.guide_page:
                return
            script = await api.text(client, page)
        found = await asyncio.to_thread(guide.read, script, page)
    except (httpx.HTTPError, TimeoutError) as e:
        logger.info(f"{WHO} guide: {type(e).__name__}")
        return
    except Exception as e:
        logger.warning(f"{WHO} guide not understood: {type(e).__name__}")
        found = None
    if not page:
        return
    snapshot.guide_page = page
    snapshot.guide = found if guide.is_next(found, version, now) else None
    if found is None:
        await _tell(GUIDE_UNREAD, WHO)


def _save(path: Path, snapshot: BaseModel) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(path, snapshot.model_dump(mode="json"))


async def settle(path: Path, snapshot: Any, error: Exception | None, now: datetime, who: str, failed: str) -> None:
    """记下这次读成了没有，存盘；一整天都没读成时私聊超级用户一次。snapshot 有 failure 这一项。"""
    tell = False
    if error is None:
        snapshot.failure = None
    else:
        if snapshot.failure is None:  # 只在开始坏的时候记一行：有的公告每分钟读一次
            logger.warning(f"{who} official: {type(error).__name__}")
        failure = snapshot.failure = snapshot.failure or Failure(since=now)
        tell = not failure.notified and now - failure.since >= timedelta(hours=24)
        failure.notified |= tell
    # 先落盘再私聊：快照写不进去时这次不说，免得每次刷新都重复说
    _save(path, snapshot)
    if tell and not await _tell(failed, who):
        snapshot.failure.notified = False
        _save(path, snapshot)


async def refresh(path: Path, raw: Callable[[], dict], now: datetime) -> None:
    if _lock.locked():
        return
    async with _lock:
        snapshot, data, error = load(path), raw(), None
        try:
            await _read(snapshot, data)
        except Exception as e:
            error = e
        await _look_ahead(snapshot, data["version"], now)
        await settle(path, snapshot, error, now, WHO, FAILED)
        if error is None:
            await _check(path, snapshot, data)
