"""取一个网上的文件。游戏数据表和图片都来自 GitHub 上的 yuanyan3060/ArknightsGameResource。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from httpx import AsyncClient, HTTPError, HTTPStatusError, Timeout

from plugins.skland.errors import RequestException

REPO = "yuanyan3060/ArknightsGameResource"
RAW = f"https://raw.githubusercontent.com/{REPO}"
API = f"https://api.github.com/repos/{REPO}"
FAILED = "数据下载失败：{}"
UNREADABLE = "返回的数据格式无效"
TIMEOUT = Timeout(60.0, connect=15.0)
FETCH_LIMIT = 300  # 秒：一次请求从头到尾的上限；对方一点一点地发时 httpx 不算超时，会一直占着检查的锁
USER_AGENT = "QQBot-GameData/1.0 (non-commercial QQ group bot; daily game data check)"


def open_client() -> AsyncClient:
    """一轮检查共用一个客户端。"""
    return AsyncClient(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT}, follow_redirects=True)


async def fetch[T](
    client: AsyncClient, url: str, parse: Callable[[bytes], T], *, params: dict[str, Any] | None = None,
    pauses: tuple[float, ...] = (0.5,),
) -> T:
    """取下来交给 parse 读懂。连不上、服务器出错时隔 pauses 里的秒数再试，还不行或者读不懂就抛 RequestException。"""
    for pause in (*pauses, None):
        try:
            async with asyncio.timeout(FETCH_LIMIT):
                response = await client.get(url, params=params)
            return parse(response.raise_for_status().content)
        except HTTPStatusError as e:
            code = e.response.status_code
            failure = f"HTTP {code}"
            if code < 500 and code not in (408, 429):
                break
        except (HTTPError, TimeoutError) as e:
            failure = type(e).__name__
        except (ValueError, LookupError, TypeError):
            failure = UNREADABLE
            break
        if pause is not None:
            await asyncio.sleep(pause)
    raise RequestException(FAILED.format(failure))


def json_object(content: bytes) -> dict[str, Any]:
    value = json.loads(content)
    if not isinstance(value, dict) or not value:
        raise ValueError("not a JSON object")
    return value


def one_word(content: bytes) -> str:
    """版本号：一个词。空的、网页都不是。"""
    value = content.decode("utf-8-sig").strip()
    if not value or "<" in value or len(value.split()) > 1:
        raise ValueError("not a version")
    return value
