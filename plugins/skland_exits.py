"""为森空岛请求选择当前任务的本机出口，并给没有自己限速的全员采集限速。签到和预刷新的限速在 plugins/skland/pace.py。"""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import Coroutine
from contextvars import ContextVar
from dataclasses import dataclass, field
from http.cookiejar import CookieJar
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any

import httpx
from loguru import logger

from priestess.app import on_stop

ROOT = Path(__file__).resolve().parents[1]
EXITS_FILE = ROOT / "data" / "skland_health" / "exits.json"
# 连默认出口在内。战争回响采集在每个出口各占 10 条数据库连接（签到等网络时不占），连接池是 20+60，三个出口时还剩一半多给成员的指令。
EXITS_MAX = 3
PROBE_SECONDS = 5
ANSWER_SECONDS = 60  # 一次请求从发出到收完的上限：httpx 的超时只管每次读，对方一点一点地发就永远等不完，整轮签到跟着卡住
# 总数不设上限：各项采集自己限着同时几个。设了的话，刚分到连接就被取消的请求会让 httpcore 把那个连接永远当成占着，
# 占满以后谁都等不到连接，只有重启才好。
# 空闲的连接留 12 秒：下一条指令常常几秒到几十秒后就来，重连要多等一秒。不能更久：实测森空岛那边空闲满 15 秒就关掉
# （14.5 秒还通，16 秒已断），那时再用它，发出去的请求会断在半路。
LIMITS = httpx.Limits(max_connections=None, max_keepalive_connections=10, keepalive_expiry=12)
MAX_POOLS = 32  # 每个出口对每个网站各一个客户端：换过出口以后，旧的不能一直留着。
# 森空岛的防火墙按来源地址统计发往 /api/v1 的全部请求，刷新不单独计：每分钟 347 个持续一分钟未遇拦截，
# 一分钟内的第 353 个被拦。余下的每分钟约 50 个留给成员自己的指令，它们不排队：白天最忙的一分钟有近三十条。
# 零点前后指令少，签到和预刷新可以再快一点，见 plugins/skland/nightly/workers.py。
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


def send_from(address: str | None, *, paced: bool = True) -> None:
    """只在当前任务选择出口，None 让系统按默认路由发送。自己选出口的都是全员任务：发往森空岛的请求按 API_PER_MINUTE
    排队，有自己的限速时才写 paced=False。"""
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


def _new_client(address: str | None) -> httpx.AsyncClient:
    cookies = _NoCookies()
    if address is None:  # 保留默认路由的环境代理设置。
        return httpx.AsyncClient(limits=LIMITS, cookies=cookies)
    # 指定 transport 后客户端的 limits 不再生效。
    transport = httpx.AsyncHTTPTransport(local_address=address, limits=LIMITS)
    return httpx.AsyncClient(transport=transport, cookies=cookies)


@dataclass(slots=True)
class _Pool:
    client: httpx.AsyncClient
    active: int = 0


_pools: dict[tuple[asyncio.AbstractEventLoop, str | None, str, bytes], _Pool] = {}
_stopping = False


async def _close(client: httpx.AsyncClient) -> None:
    try:
        await client.aclose()
    except Exception as e:
        logger.warning(f"Skland exits: client close failed ({type(e).__name__})")


@on_stop
async def close_clients() -> None:
    """连接池大家共用，所以只在机器人关闭时关。"""
    global _stopping
    _stopping = True
    clients = [pool.client for pool in _pools.values()]
    _pools.clear()
    for client in clients:
        await _close(client)


async def _answer(client: httpx.AsyncClient, method: str, url: httpx.URL, **kwargs: Any) -> httpx.Response:
    try:
        async with asyncio.timeout(ANSWER_SECONDS):
            return await client.request(method, url, **kwargs)
    except TimeoutError:
        raise httpx.ReadTimeout(f"no complete answer in {ANSWER_SECONDS} s") from None


@dataclass(frozen=True, slots=True)
class Requests:
    """当前任务选定的出口和限速。创建时还不知道发往哪里，等发请求时才按目标服务选池。"""

    address: str | None = field(default_factory=_address.get)
    timeout: Any = httpx.USE_CLIENT_DEFAULT
    paced: bool = field(default_factory=_paced.get)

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
        key = (asyncio.get_running_loop(), self.address, target.scheme, target.netloc)
        pool = _pools.get(key)
        retired = None
        if pool is None:
            pool = _Pool(_new_client(self.address))
            if _stopping or len(_pools) >= MAX_POOLS:
                idle = next((k for k, p in _pools.items() if not p.active), None)
                if idle is None:  # 不能为了给新服务腾位置打断在途请求。
                    async with pool.client as client:
                        return await _answer(client, method, target, **kwargs)
                retired = _pools.pop(idle)
            _pools[key] = pool

        # 查找和登记之间不让出执行权，网络等待期间同一个池可以并发使用。
        pool.active += 1
        try:
            return await _answer(pool.client, method, target, **kwargs)
        finally:
            pool.active -= 1
            if retired is not None:
                await _close(retired.client)
