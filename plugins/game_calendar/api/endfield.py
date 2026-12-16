"""读取 ef-cal 和官网公告的 Next.js 数据。"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from html import unescape

import httpx
from nonebot import logger
from pydantic import ValidationError

from ..schemas.endfield import Article, Bulletin, Community, Detail, Response

EVENTS = "https://ef-cal.mogujun.icu/api/v1/events"
NEWS = "https://endfield.hypergryph.com/news"
VERSION_SUFFIX = "版本更新说明"
DECODER = json.JSONDecoder()


async def community(client: httpx.AsyncClient, now: datetime) -> Community:
    params = {"from": (now - timedelta(days=45)).isoformat(), "to": (now + timedelta(days=60)).isoformat()}
    response = await client.get(EVENTS, params=params)
    response.raise_for_status()
    data = Response.model_validate_json(response.content).data
    if not data.events:  # 只有版本、没有条目的返回不能顶掉上一次的结果
        raise ValueError
    return data


async def _flight(client: httpx.AsyncClient, url: str) -> str:
    response = await client.get(url)
    response.raise_for_status()
    # 一个 JSON 对象或一段正文可能跨多个脚本块。
    return "".join(
        DECODER.raw_decode(response.text, m.end())[0]
        for m in re.finditer(r'self\.__next_f\.push\(\[1,\s*(?=")', response.text)
    )


def _value(stream: str, key: str) -> object:
    """取数据流里第一个 "key": 后面的 JSON 值；冒号后可能有空白。"""
    match = re.search(rf'"{re.escape(key)}":\s*', stream)
    if match is None:
        raise ValueError
    return DECODER.raw_decode(stream, match.end())[0]


async def bulletins(client: httpx.AsyncClient) -> list[Bulletin]:
    stream = await _flight(client, NEWS)
    entries = _value(stream, "bulletins")
    selected, valid = [], 0
    for item in entries:
        try:
            news = Bulletin.model_validate(item)
        except ValidationError:
            logger.debug(f"Endfield official bulletin skipped: invalid metadata")
            continue
        valid += 1
        if news.title.endswith(VERSION_SUFFIX) or (
            re.search("寻访|申领", news.title) and news.title.endswith(("开放", "说明"))
        ):
            selected.append(news)
    if not valid:  # 列表为空或一条都校验不过：多半是页面出错或结构变了，不能当成刷新成功
        raise ValueError
    selected.sort(key=lambda n: n.displayTime, reverse=True)
    versions = [n for n in selected if n.title.endswith(VERSION_SUFFIX)]
    return versions[:1] + [n for n in selected if not n.title.endswith(VERSION_SUFFIX)]


async def article(client: httpx.AsyncClient, cid: str) -> Article:
    stream = await _flight(client, f"{NEWS}/{cid}")
    detail = Detail.model_validate(_value(stream, "bulletin"))
    if detail.cid != cid:
        raise ValueError
    body = detail.data
    # 长正文是 Flight 的 UTF-8 字节长度引用，短正文直接内嵌。
    if re.fullmatch(r"\$[\da-f]+", body):
        match = re.search(rf"\b{body[1:]}:T([\da-f]+),", stream)
        if not match:
            raise ValueError
        body = stream[match.end():].encode()[:int(match[1], 16)].decode()
    body = re.sub(r"<(?:br\b|/p\b|/h\d\b|/li\b|/div\b)[^>]*>", "\n", body, flags=re.I)
    lines = unescape(re.sub(r"<[^>]+>", "", body)).splitlines()
    return Article(**detail.model_dump(exclude={"data"}), lines=[s.strip() for s in lines if s.strip()])
