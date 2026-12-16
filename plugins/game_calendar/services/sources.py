"""定时刷新终末地日历，只在刷新时私聊报告来源异常和时间差异。"""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from functools import partial
from typing import Callable

import httpx
from nonebot import logger
from nonebot.exception import MatcherException

from plugins.shared import tell_superusers, write_json

from ..api import endfield as api
from ..schemas.endfield import Article, Bulletin, Failure, Snapshot, Version
from . import official
from .merge import OFFICIAL, merge, normalize

FAILED = "终末地日历：{source} 已连续 24 小时刷新失败，我会继续使用已有数据。"
CONFLICTS = "终末地日历：下面这些时间解包和 ef-cal 对不上，我先按解包显示："
NAMES = {"official": OFFICIAL, "ef-cal": "ef-cal"}
WHO = "Endfield calendar"
MAX_ARTICLES = 10
REFETCH = timedelta(hours=6)  # 官网可能原地改公告而不改发布时间
_lock = asyncio.Lock()


def load(path: Path) -> Snapshot:
    try:
        return Snapshot.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return Snapshot()
    except (ValueError, OSError) as e:
        logger.warning(f"Endfield calendar cache: {type(e).__name__}")
        return Snapshot()


class Incomplete(Exception):
    """有公告没取到或解析不出：取到的照常用，这次刷新仍算失败。"""


async def _article(client: httpx.AsyncClient, news: Bulletin, now: datetime) -> Article | None:
    try:
        article = await api.article(client, news.cid)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Endfield calendar article: {type(e).__name__}")
        return None
    article.displayTime, article.fetched = news.displayTime, now
    return article


def _cached(old: Article | None, news: Bulletin, now: datetime) -> bool:
    """版本说明每次都重取；别的公告发布时间没变、取回来不久就用缓存。"""
    return bool(old and old.displayTime == news.displayTime and not news.title.endswith(api.VERSION_SUFFIX)
                and old.fetched and now - old.fetched < REFETCH)


def _carry(articles: dict[str, Article], previous: dict[str, Article]) -> None:
    """挤出新闻列表、但还有用的公告留下：版本说明，和它之后发的卡池公告（改期、补充）。"""
    release = next((a for a in articles.values() if a.title.endswith(api.VERSION_SUFFIX)), None)
    if not release:
        release = next((a for a in previous.values() if a.title.endswith(api.VERSION_SUFFIX)), None)
        if release:
            articles[release.cid] = release
    for cid, old in previous.items():
        if cid not in articles and release and old.displayTime > release.displayTime:
            articles[cid] = old


async def _articles(client: httpx.AsyncClient, previous: dict[str, Article],
                    now: datetime) -> tuple[dict[str, Article], bool]:
    """(公告, 是否有没取到的)。一篇失败不影响别的篇；没取到的留着旧的，下次再取。"""
    articles, count, missed = {}, 0, False
    for news in await api.bulletins(client):
        old = previous.get(news.cid)
        if _cached(old, news, now):
            articles[news.cid] = old
            continue
        if count < MAX_ARTICLES:
            count += 1
            if article := await _article(client, news, now):
                articles[news.cid] = article
                continue
            missed = True
        if old:
            articles[news.cid] = old
    _carry(articles, previous)
    return articles, missed


def _version(article: Article, snapshot: Snapshot, data: dict) -> Version | None:
    version = official.version_of(article, snapshot.community.versions if snapshot.community else [])
    if version and not version.endsAt:
        # 公告只写“维护前”时，取多个对应解包条目共同的截止时间，不把最后一次活动更新当成维护。
        rows = data["activities"] + data["pools"]
        ends = Counter(
            row["end"] for event in official.release(article, version)
            if event.until_maintenance
            for row in rows if row["end"] and normalize(row["name"]) == normalize(event.title)
            and abs(row["start"] - event.start) <= timedelta(days=3)
        )
        common = ends.most_common(2)
        if common and common[0][1] >= 2 and (len(common) == 1 or common[0][1] > common[1][1]):
            version.endsAt = common[0][0]
    return version


def _parse(articles: dict[str, Article], snapshot: Snapshot, data: dict, now: datetime) -> bool:
    """解析公告，返回是否完整。取到的公告总是存下，免得下次重取；版本说明解析不出时保留上一次的结果。"""
    snapshot.articles = articles
    versions = snapshot.community.versions if snapshot.community else []
    release = next((a for a in articles.values() if a.title.endswith(api.VERSION_SUFFIX)), None)
    version = _version(release, snapshot, data) if release else next(
        (v for v in versions if v.startsAt <= now and (not v.endsAt or now < v.endsAt)), None
    )
    events = official.release(release, version) if release else []
    if release and not events:
        return False
    if release and release.cid == snapshot.release and _worse(events, version, snapshot):
        # 同一篇版本说明这次解析出的比上次少：多半是官网改了写法，先用上次的
        logger.warning(f"Endfield calendar release notes parsed less than before")
        return False
    # 同一卡池的单独公告和版本说明只留一份，发布得晚的为准。列表里都是近期公告，卡池名字不会重复
    unique = {(e.pool, normalize(e.title), e.start): (release.displayTime, e) for e in events}
    for article in articles.values():
        if article is release:
            continue
        for event in official.pools(article, version, versions):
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
    lost_shutdown = bool(snapshot.version and snapshot.version.closedAt) and not (version and version.closedAt)
    return len(events) < snapshot.release_events or lost_shutdown


async def _tell(text: str) -> bool:
    try:
        return await tell_superusers(text, WHO)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Endfield calendar alert: {type(e).__name__}")
        return False


Message = tuple[str, Callable[[], None]]  # 私聊的话，和发送失败时撤销"已说过"的标记


def _conflicts(snapshot: Snapshot, alerts: dict[str, tuple[str, datetime]], now: datetime) -> Message | None:
    """一次刷新的差异合成一条。同一对时间只说一次，记到那个时间过去为止：
    来源某次暂时少了这一条，下次回来也不会重说；过去的记录会清掉，不会越积越多。"""
    snapshot.reported = {key: until for key, until in snapshot.reported.items() if until > now}
    fresh = [key for key in alerts if key not in snapshot.reported]
    if not fresh:
        return None
    snapshot.reported.update({key: alerts[key][1] for key in fresh})
    return "\n".join([CONFLICTS, *(alerts[key][0] for key in fresh)]), partial(_forget, snapshot.reported, fresh)


def _forget(reported: dict[str, datetime], keys: list[str]) -> None:
    for key in keys:
        reported.pop(key, None)


async def _refresh(client: httpx.AsyncClient, snapshot: Snapshot, data: dict, now: datetime) -> list[Message]:
    messages = []
    for source in ("ef-cal", "official"):
        try:
            if source == "ef-cal":
                snapshot.community = await api.community(client, now)
            else:
                articles, missed = await _articles(client, snapshot.articles, now)
                if not _parse(articles, snapshot, data, now) or missed:
                    raise Incomplete
        except MatcherException:
            raise
        except Exception as e:
            logger.warning(f"Endfield calendar {source}: {type(e).__name__}")
            failure = snapshot.failures.setdefault(source, Failure(since=now))
            if not failure.notified and now - failure.since >= timedelta(hours=24):
                failure.notified = True
                messages.append((FAILED.format(source=NAMES[source]), partial(setattr, failure, "notified", False)))
        else:
            snapshot.failures.pop(source, None)
    return messages


def _save(path: Path, snapshot: Snapshot) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(path, snapshot.model_dump(mode="json"))


async def _send(messages: list[Message]) -> bool:
    """逐条私聊；返回是否有没发出去、已撤销标记的。"""
    undone = False
    for text, undo in messages:
        if not await _tell(text):
            undo()
            undone = True
    return undone


async def refresh(path: Path, raw: Callable[[], dict], now: datetime) -> None:
    if _lock.locked():
        return
    async with _lock:
        snapshot = load(path)
        data = raw()
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
            messages = await _refresh(client, snapshot, data, now)
        alerts = {}
        merge(data, snapshot, alerts, now)
        if conflict := _conflicts(snapshot, alerts, now):
            messages.append(conflict)
        # 先落盘再私聊：快照写不进去时这次不说，免得每次刷新都重复说
        _save(path, snapshot)
        if await _send(messages):
            _save(path, snapshot)
