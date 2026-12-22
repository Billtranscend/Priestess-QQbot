"""为森空岛请求选择当前任务的本机出口，并给没有自己限速的全员采集限速。签到和预刷新的限速由 skland_health 负责。"""

from __future__ import annotations

import asyncio
import json
import socket
import ssl
from collections.abc import Coroutine
from contextvars import ContextVar
from dataclasses import dataclass, field
from http.cookiejar import CookieJar
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any

import httpx
from nonebot import get_driver, logger
from nonebot.exception import MatcherException
from nonebot_plugin_skland.api import login, request
from nonebot_plugin_skland.services import gacha as gacha_pages

ROOT = Path(__file__).resolve().parents[1]
EXITS_FILE = ROOT / "data" / "skland_health" / "exits.json"
# 连默认出口在内。战争回响采集在每个出口各占 10 条数据库连接（签到等网络时不占），连接池是 20+60，三个出口时还剩一半多给成员的指令。
EXITS_MAX = 3
PROBE_SECONDS = 5
# 签到和预刷新每个出口 20 个 worker，战争回响 10 个，还要给成员指令留余量。
LIMITS = httpx.Limits(max_connections=40, max_keepalive_connections=10, keepalive_expiry=5)
MAX_POOLS = 32  # 换出口或导入外部抽卡链接不能一直留下旧客户端。
# 森空岛的防火墙按来源地址统计发往 /api/v1 的全部请求，刷新不单独计：每分钟 347 个持续一分钟未遇拦截，
# 一分钟内的第 353 个被拦。余下的每分钟约 50 个留给成员自己的指令：最忙的一分钟也只有几条指令。
API_PER_MINUTE = 300

_address: ContextVar[str | None] = ContextVar("skland_exit_address", default=None)
_paced: ContextVar[bool] = ContextVar("skland_exit_paced", default=False)
_turns: dict[str | None, float] = {}  # 每个出口下一个限速请求的放行时刻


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


def send_from(address: str | None, *, paced: bool = False) -> None:
    """只在当前任务选择出口，None 让系统按默认路由发送。paced：这个任务发往森空岛的请求按 API_PER_MINUTE 排队。"""
    _address.set(address)
    _paced.set(paced)


async def _wait_turn(address: str | None) -> None:
    """同一出口的限速请求隔开放行；先占好时刻再让出执行权，几个任务才不会挑中同一刻。"""
    now = asyncio.get_running_loop().time()
    at = max(now, _turns.get(address, now))
    _turns[address] = at + 60 / API_PER_MINUTE
    await asyncio.sleep(at - now)


class _NoCookies(CookieJar):
    """登录要读 response.cookies，但共享客户端不能收下任何账号的 Set-Cookie。"""

    def extract_cookies(self, response: Any, request: Any) -> None:
        pass


async def _keep_alive(request: httpx.Request) -> None:
    """只改已支持长连接的两个服务的出站请求，不动上游签名和公用请求头。"""
    if request.url.scheme == "https" and request.url.netloc in (b"zonai.skland.com", b"as.hypergryph.com"):
        if request.headers.get("Connection", "").lower() == "close":
            request.headers["Connection"] = "keep-alive"


Verify = bool | str | ssl.SSLContext


def _new_client(address: str | None, verify: Verify) -> httpx.AsyncClient:
    options: dict[str, Any] = {"cookies": _NoCookies(), "event_hooks": {"request": [_keep_alive]}}
    if address is None:  # 保留默认路由的环境代理设置。
        return httpx.AsyncClient(verify=verify, limits=LIMITS, **options)
    # 指定 transport 后客户端的 verify 和 limits 都不再生效。
    transport = httpx.AsyncHTTPTransport(local_address=address, verify=verify, limits=LIMITS)
    return httpx.AsyncClient(transport=transport, **options)


@dataclass(slots=True)
class _Pool:
    client: httpx.AsyncClient
    active: int = 0


_pools: dict[tuple[asyncio.AbstractEventLoop, str | None, str, bytes, Verify], _Pool] = {}
_stopping = False


async def _close(client: httpx.AsyncClient) -> None:
    try:
        await client.aclose()
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Skland exits: client close failed ({type(e).__name__})")


@get_driver().on_shutdown
async def close_clients() -> None:
    """由进程统一关闭，单次调用退出 async with 时别关掉其他任务的连接。"""
    global _stopping
    _stopping = True
    clients = [pool.client for pool in _pools.values()]
    _pools.clear()
    for client in clients:
        await _close(client)


@dataclass(frozen=True, slots=True)
class Requests:
    """上游创建客户端时还没有 URL，等发请求时才能按目标服务选池。"""

    address: str | None = field(default_factory=_address.get)
    verify: Verify = True
    timeout: Any = httpx.USE_CLIENT_DEFAULT
    paced: bool = field(default_factory=_paced.get)

    async def __aenter__(self) -> Requests:
        return self

    async def __aexit__(self, *args: object) -> None:
        pass

    def get(self, url: str | httpx.URL, **kwargs: Any) -> Coroutine[Any, Any, httpx.Response]:
        return self.request("GET", url, **kwargs)

    def post(self, url: str | httpx.URL, **kwargs: Any) -> Coroutine[Any, Any, httpx.Response]:
        return self.request("POST", url, **kwargs)

    async def request(self, method: str, url: str | httpx.URL, **kwargs: Any) -> httpx.Response:
        target = httpx.URL(url)
        kwargs.setdefault("timeout", self.timeout)
        # 防火墙不数 /web/v1；/api/ms 算不算还不知道，一起排队。
        if self.paced and target.host == "zonai.skland.com" and target.path.startswith("/api/"):
            await _wait_turn(self.address)
        key = (asyncio.get_running_loop(), self.address, target.scheme, target.netloc, self.verify)
        pool = _pools.get(key)
        retired = None
        if pool is None:
            pool = _Pool(_new_client(self.address, self.verify))
            if _stopping or len(_pools) >= MAX_POOLS:
                idle = next((k for k, p in _pools.items() if not p.active), None)
                if idle is None:  # 不能为了给新服务腾位置打断在途请求。
                    async with pool.client as client:
                        return await client.request(method, target, **kwargs)
                retired = _pools.pop(idle)
            _pools[key] = pool

        # 查找和登记之间不让出执行权，网络等待期间同一个池可以并发使用。
        pool.active += 1
        try:
            return await pool.client.request(method, target, **kwargs)
        finally:
            pool.active -= 1
            if retired is not None:
                await _close(retired.client)


def client(*args: Any, **kwargs: Any) -> httpx.AsyncClient | Requests:
    """只共享无账号状态的常用配置，显式 transport 和其他自定义选项照常独立使用。"""
    if not args and (not kwargs or kwargs.keys() <= {"verify", "timeout"}):
        return Requests(**kwargs)
    address = _address.get()
    if address is not None and "transport" not in kwargs:
        kwargs["transport"] = httpx.AsyncHTTPTransport(local_address=address, verify=kwargs.pop("verify", True))
    return httpx.AsyncClient(*args, **kwargs)


class _Httpx:
    AsyncClient = staticmethod(client)

    def __getattr__(self, name: str) -> Any:
        return getattr(httpx, name)


_httpx = _Httpx()


def install() -> None:
    """上游自行创建客户端，只替换这三个模块的引用，其他插件仍直接使用 httpx。

    抽卡记录的分页（services/gacha.py）用的是另一个域名，但凭证是同一轮里从选定的出口取的：
    分页不跟着走，就成了从一个地址取凭证、从另一个地址用，而且几个出口的分页全压在默认出口上。"""
    request.httpx = login.httpx = gacha_pages.httpx = _httpx


install()
