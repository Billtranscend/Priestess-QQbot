"""读取 ef-cal 和游戏内官方公告。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from html import unescape

import httpx
from nonebot import logger
from pydantic import ValidationError

from ..schemas.endfield import Aggregate, Article, Community, Notice, Response

EVENTS = "https://ef-cal.mogujun.icu/api/v1/events"
AGGREGATE = "https://game-hub.hypergryph.com/bulletin/v2/aggregate"
GAME_CODE = "endfield_5SD9TN"
VERSION_SUFFIX = "版本更新说明"


async def community(client: httpx.AsyncClient, now: datetime) -> Community:
    params = {"from": (now - timedelta(days=45)).isoformat(), "to": (now + timedelta(days=60)).isoformat()}
    response = await client.get(EVENTS, params=params)
    response.raise_for_status()
    data = Response.model_validate_json(response.content).data
    if not data.events:  # 只有版本、没有条目的返回不能顶掉上一次的结果
        raise ValueError
    return data


def _lines(body: str) -> list[str]:
    body = re.sub(r"<(?:br\b|/p\b|/h\d\b|/li\b|/div\b)[^>]*>", "\n", body, flags=re.I)
    lines = unescape(re.sub(r"<[^>]+>", "", body)).splitlines()
    return [s.strip() for s in lines if s.strip()]


async def notices(client: httpx.AsyncClient) -> list[Article]:
    params = {"type": 0, "code": GAME_CODE, "hideDetail": 0}
    response = await client.get(AGGREGATE, params=params)
    response.raise_for_status()
    result = Aggregate.model_validate_json(response.content)
    if result.code != 0:
        raise ValueError
    selected, valid = [], 0
    for item in result.data.entries:
        try:
            notice = Notice.model_validate(item)
            if notice.displayType == "picture" or not notice.header or not notice.data.html:
                continue
            article = Article(cid=notice.cid, tab=notice.tab, title=notice.header,
                              displayTime=notice.startAt, lines=_lines(notice.data.html))
        except ValidationError:
            logger.debug(f"Endfield official bulletin skipped: invalid notice")
            continue
        valid += 1
        if article.title.endswith(VERSION_SUFFIX) or re.search("寻访|申领", article.title):
            selected.append(article)
    if not valid:
        raise ValueError
    selected.sort(key=lambda n: n.displayTime, reverse=True)
    versions = [n for n in selected if n.title.endswith(VERSION_SUFFIX)]
    return versions[:1] + [n for n in selected if not n.title.endswith(VERSION_SUFFIX)]
