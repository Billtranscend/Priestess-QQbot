"""读取明日方舟游戏内的官方公告：一份列表，正文要一篇一篇地取。"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

import httpx
from nonebot import logger
from pydantic import ValidationError

from ..schemas.arknights import Listed, Listing, Notice, Opened
from .endfield import plain_lines

LIST = "https://ak-webview.hypergryph.com/api/game/bulletinList"
ONE = "https://ak-webview.hypergryph.com/api/game/bulletin/{cid}"
PICTURE = "[图] "  # 正文里的图留成单独一行：每一节的标题上面是它的横幅
_IMAGE = re.compile(r"<img\b[^<>]*?\bsrc=[\"'](https://[^\"'\s]+)[\"'][^>]*>", re.I)


async def listed(client: httpx.AsyncClient) -> dict[str, int]:
    """列表里现在有哪些：cid → 最后一次改动的时间。"""
    response = await client.get(LIST, params={"target": "Android"})
    response.raise_for_status()
    answer = Listing.model_validate_json(response.content)
    found = []
    for item in answer.data.entries:
        try:
            found.append(Listed.model_validate(item))
        except ValidationError:
            logger.debug("Arknights official bulletin skipped: invalid entry")
    if answer.code != 0 or not found:
        raise ValueError
    return {one.cid: one.updatedAt for one in found}


def _pool(link: str) -> str:
    """图公告的跳转：uniwebview://move?target=recruit&param1=<卡池 id>。"""
    query = parse_qs(urlsplit(link).query)
    return (query.get("param1") or [""])[0] if query.get("target") == ["recruit"] else ""


async def notice(client: httpx.AsyncClient, cid: str) -> Notice:
    response = await client.get(ONE.format(cid=cid))
    response.raise_for_status()
    answer = Opened.model_validate_json(response.content)
    if answer.code != 0:
        raise ValueError
    found = answer.data
    title = found.header or re.sub(r"\s*(?:\\n|\n)\s*", " ", found.title)  # 列表里的标题带着写成两个字符的换行
    banner = found.bannerImageUrl if found.bannerImageUrl.startswith("https://") else ""
    return Notice(cid=found.cid, updated=found.updatedAt, day=found.displayTime, title=title.strip(),
                  lines=plain_lines(_IMAGE.sub(rf"<br>{PICTURE}\1<br>", found.content)), banner=banner,
                  pool=_pool(found.jumpLink))
