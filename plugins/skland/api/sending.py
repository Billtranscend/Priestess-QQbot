"""各个接口共用的部分：请求头、签名、读回答、网络重试。

请求头和签名改自 nonebot-plugin-skland 的 api/request.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import functools
import hashlib
import hmac
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

import httpx
from loguru import logger
from pydantic import TypeAdapter, ValidationError

from ..errors import RequestException, SklandUnreachable
from ..pace import before_attempt, in_lanes, paced_by
from ..schemas.account import CRED

V1 = "https://zonai.skland.com/api/v1"
BAD_ANSWER = "森空岛暂时没有正常返回数据，请稍后再试"
UNREACHABLE = "连接森空岛失败（网络超时或中断），请稍后重试"
HEADERS = {
    "User-Agent": "Skland/1.32.1 (com.hypergryph.skland; build:103201004; Android 33; ) Okhttp/4.11.0",
    "Accept-Encoding": "gzip",
    "Connection": "keep-alive",
}


def signed_headers(cred: CRED, url: str, body: str = "") -> dict[str, str]:
    """带签名的请求头。body 必须和实际发出的内容逐字相同。"""
    signed = {"platform": "", "timestamp": str(int(time.time()) - 1), "dId": "", "vName": ""}
    parts = urlsplit(url)
    message = f"{parts.path}{parts.query}{body}{signed['timestamp']}{json.dumps(signed, separators=(',', ':'))}"
    digest = hmac.new(cred.token.encode(), message.encode(), hashlib.sha256).hexdigest()
    return {"cred": cred.cred, **HEADERS, "sign": hashlib.md5(digest.encode()).hexdigest(), **signed}


def read_answer(response: httpx.Response, failed: str) -> dict[str, Any]:
    """回答里的 JSON。读不了的多半是防火墙的拦截页：签到和预刷新要认出它来停顿，原样抛出；成员的指令要有话可回。"""
    try:
        payload = response.json()
    except ValueError:
        if paced_by.get() is not None:
            raise
        where = f"{response.url.host}{response.url.path}"
        logger.warning(f"Skland answer unreadable: HTTP {response.status_code} from {where}")
        raise RequestException(f"{failed}：{BAD_ANSWER}") from None
    if not isinstance(payload, dict):
        raise RequestException(f"{failed}：{BAD_ANSWER}")
    return payload


def data_of(payload: dict[str, Any], failed: str, *needed: str, at: str = "data") -> dict[str, Any]:
    data = payload.get(at)
    if not isinstance(data, dict) or any(data.get(name) is None for name in needed):
        raise RequestException(f"{failed}：{BAD_ANSWER}")
    return data


_reader = functools.cache(TypeAdapter)  # 一种回答一个，建好了留着用


def parsed[T](model: type[T], data: Any, failed: str) -> T:
    """按模型读数据；缺了字段的回答和读不了的一样处理。"""
    try:
        return _reader(model).validate_python(data)
    except ValidationError:
        raise RequestException(f"{failed}：{BAD_ANSWER}") from None


def retried[**P, T](
    *, lanes: tuple[str, ...] = (), attempts: int = 3,
) -> Callable[[Callable[P, Awaitable[T]]], Callable[P, Awaitable[T]]]:
    """连不上时重试，都不成就告诉成员是网络问题：httpx 的超时异常不带文字，照抄进回复是空的。

    lanes 是签到和预刷新时占的限速道。防火墙只数 /api/v1，发往别处的请求不占。
    """
    def decorate(send: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
        @functools.wraps(send)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
            attempt = 0
            while True:
                await before_attempt(attempt)
                attempt += 1
                try:
                    return await in_lanes(send, lanes, *args, **kwargs)
                except httpx.HTTPError as e:
                    if attempt < attempts:
                        continue
                    why = f"HTTP {e.response.status_code}" if isinstance(e, httpx.HTTPStatusError) else type(e).__name__
                    logger.warning(f"Skland call {send.__name__} unreachable after {attempts} tries: {why}")
                    raise SklandUnreachable(UNREACHABLE) from e

        return wrapper

    return decorate
