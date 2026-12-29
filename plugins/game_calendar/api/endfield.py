"""读取游戏内的官方公告。"""

from __future__ import annotations

import re
from html import unescape

import httpx
from loguru import logger
from pydantic import ValidationError

from ..schemas.endfield import Aggregate, Article, Notice

AGGREGATE = "https://game-hub.hypergryph.com/bulletin/v2/aggregate"
GAME_CODE = "endfield_5SD9TN"
VERSION_SUFFIX = "版本更新说明"
GUIDE = "https://endfield.hypergryph.com/version_briefing/latest"
GUIDE_SCRIPT = re.compile(r'src="(https://web\.hycdn\.cn/[^"]+/version-[^"/]+\.js)"')


def plain_lines(body: str) -> list[str]:
    """公告正文的文字，一段一行。"""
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
                              displayTime=notice.startAt, lines=plain_lines(notice.data.html))
        except ValidationError:
            logger.debug("Endfield official bulletin skipped: invalid notice")
            continue
        valid += 1
        if article.title.endswith(VERSION_SUFFIX) or re.search("寻访|申领", article.title):
            selected.append(article)
    if not valid:
        raise ValueError
    selected.sort(key=lambda n: n.displayTime, reverse=True)
    versions = [n for n in selected if n.title.endswith(VERSION_SUFFIX)]
    return versions[:1] + [n for n in selected if not n.title.endswith(VERSION_SUFFIX)]


async def guide_script(client: httpx.AsyncClient) -> str:
    """新版本导览页现在用的脚本：内容都在里面，换了一期地址就不一样。"""
    response = await client.get(GUIDE)
    response.raise_for_status()
    found = GUIDE_SCRIPT.search(response.text)
    if not found:
        raise ValueError("no script on the guide page")
    return found[1]


async def text(client: httpx.AsyncClient, address: str) -> str:
    response = await client.get(address)
    response.raise_for_status()
    return response.text
