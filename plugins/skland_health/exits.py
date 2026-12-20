"""森空岛防火墙按来源地址限速，签到和预刷新需要让上游请求使用各自限速的本机出口。"""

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

ROOT = Path(__file__).resolve().parents[2]
EXITS_FILE = ROOT / "data" / "skland_health" / "exits.json"
# 每个出口同时开 SIGN_WORKERS 个数据库会话，连接池是 20+20，要给成员的指令留连接。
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
            IPv4Address(item)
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


def send_from(address: str | None) -> None:
    """只在当前任务选择出口，None 让系统按默认路由发送。"""
    _address.set(address)


class _Httpx:
    def AsyncClient(self, *args: Any, **kwargs: Any) -> httpx.AsyncClient:
        address = _address.get()
        if address is not None and "transport" not in kwargs:
            kwargs["transport"] = httpx.AsyncHTTPTransport(local_address=address)
        return httpx.AsyncClient(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(httpx, name)


_httpx = _Httpx()


def install() -> None:
    """上游自行创建客户端，只替换这两个模块的引用，其他插件仍直接使用 httpx。"""
    request.httpx = login.httpx = _httpx
