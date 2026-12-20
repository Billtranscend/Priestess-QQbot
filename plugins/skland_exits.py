"""为森空岛请求选择当前任务的本机出口。签到和预刷新的限速由 skland_health 负责。"""

from __future__ import annotations

import asyncio
import json
import socket
from contextvars import ContextVar
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any

import httpx
from nonebot import logger
from nonebot_plugin_skland.api import login, request
from nonebot_plugin_skland.services import gacha as gacha_pages

ROOT = Path(__file__).resolve().parents[1]
EXITS_FILE = ROOT / "data" / "skland_health" / "exits.json"
# 连默认出口在内。签到和战争回响采集在每个出口各占 10 条数据库连接，连接池是 20+40，三个出口时还剩一半给成员的指令。
EXITS_MAX = 3
PROBE_SECONDS = 5

_address: ContextVar[str | None] = ContextVar("skland_exit_address", default=None)


def extra_addresses() -> list[str]:
    """每轮重读额外出口，整份校验通过后才按文件顺序取用。"""
    try:
        items = json.loads(EXITS_FILE.read_text("utf-8"))
        if not isinstance(items, list):
            raise TypeError
        for item in items:
            if not isinstance(item, str):  # IPv4Address 也接受整数。
                raise TypeError
            address = IPv4Address(item)
            if address.is_unspecified or address.is_loopback or address.is_link_local or address.is_multicast:
                raise ValueError  # 0.0.0.0 就是默认出口：当成另一个出口，同一个公网地址上的请求就翻倍
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError, RecursionError) as e:
        logger.warning(f"Skland exits: configuration ignored ({type(e).__name__})")
        return []

    addresses = list(dict.fromkeys(items))
    limit = EXITS_MAX - 1
    if len(addresses) > limit:
        logger.warning(f"Skland exits: using {limit} extra addresses, ignoring {len(addresses) - limit}")
    return addresses[:limit]


async def reachable(address: str) -> bool:
    """只探测 TCP，避免占用接口额度；本机地址没有公网出口时连接可能一直等。"""
    try:
        _, writer = await asyncio.wait_for(
            asyncio.open_connection("zonai.skland.com", 443, family=socket.AF_INET, local_addr=(address, 0)),
            timeout=PROBE_SECONDS,
        )
        writer.close()
    except OSError:  # 超时的 TimeoutError 也是 OSError
        return False
    return True


async def live() -> tuple[list[str | None], int]:
    """默认出口不探测，额外出口并行探测后按配置顺序取用。"""
    addresses = extra_addresses()
    if not addresses:
        return [None], 0
    results = await asyncio.gather(*(reachable(address) for address in addresses))
    available: list[str | None] = [None]
    down = 0
    for address, ok in zip(addresses, results):
        if ok:
            available.append(address)
        else:
            logger.warning(f"Skland exits: {address} unreachable, skipped this round")
            down += 1
    return available, down


def send_from(address: str | None) -> None:
    """只在当前任务选择出口，None 让系统按默认路由发送。"""
    _address.set(address)


class _Httpx:
    def AsyncClient(self, *args: Any, **kwargs: Any) -> httpx.AsyncClient:
        address = _address.get()
        if address is not None and "transport" not in kwargs:
            kwargs["transport"] = httpx.AsyncHTTPTransport(local_address=address, verify=kwargs.pop("verify", True))
        return httpx.AsyncClient(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(httpx, name)


_httpx = _Httpx()


def client(**kwargs: Any) -> httpx.AsyncClient:
    """按当前任务的出口创建客户端。

    指定 transport 后客户端的 verify 不再生效，因此绑定出口时要把 verify 交给 transport。
    """
    return _httpx.AsyncClient(**kwargs)


def install() -> None:
    """上游自行创建客户端，只替换这三个模块的引用，其他插件仍直接使用 httpx。

    抽卡记录的分页（services/gacha.py）用的是另一个域名，但凭证是同一轮里从选定的出口取的：
    分页不跟着走，就成了从一个地址取凭证、从另一个地址用，而且几个出口的分页全压在默认出口上。"""
    request.httpx = login.httpx = gacha_pages.httpx = _httpx


install()
