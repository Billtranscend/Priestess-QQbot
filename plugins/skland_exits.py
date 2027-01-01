"""发往森空岛的请求从哪个本机出口走、多快走。

- 全员任务的 worker 各选一个出口（send_from），在那个出口排队，一分钟不超过 per_minute() 个；签到和预刷新另有自己的限速（plugins/skland/pace.py）。
- 成员的指令走默认出口，从不等待，只把那里排着的任务往后推一格：两边合起来仍不超过那个数。
- 一个出口被防火墙拦住的那几分钟，它的请求改走别的出口；都被拦着时，任务等着，指令照常去问。一直拦着不放就不等了，照读不到办。
"""

from __future__ import annotations

import asyncio
import json
import socket
from collections import Counter, defaultdict, deque
from collections.abc import Coroutine
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.cookiejar import CookieJar
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any

import httpx
from loguru import logger

from priestess.app import on_stop, scheduler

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
# 一分钟内的第 353 个被拦，拦 180 秒。余下的留给刚好赶在一起的指令：已经排上的任务不再往后推。零点前后指令少，可以再快一点。
API_PER_MINUTE = 300
NIGHT_PER_MINUTE = 325
NIGHT_HOURS = (23, 0)
BLOCK_SECONDS = 190
TRIES = 3  # 被拦的请求换个出口、或者等拦截过去再发，一共最多发几次
STUCK_BLOCKS = 3  # 连着被拦这么多次、中间没有一次回答，就不再等它过去：全员任务不能挂在那里几十个小时
FULL = 340  # 一分钟里已经发了这么多，指令不再绕过来：不然拦截会一个出口接一个出口地传过去
NOTABLE = 150  # 最忙的一分钟不到这么多次，就不写进日志
BEIJING = timezone(timedelta(hours=8))

_address: ContextVar[str | None] = ContextVar("skland_exit_address", default=None)
_paced: ContextVar[bool | None] = ContextVar("skland_exit_paced", default=None)  # None 是成员的指令
_down: set[str] = set()  # 上一轮探测时不通的出口


@dataclass(slots=True)
class _Line:
    """一个出口。"""

    free_at: float = 0  # 下一个名额的放行时刻
    blocked_until: float = 0
    blocks: int = 0  # 连着被拦了几次
    sent: defaultdict[str, deque[float]] = field(default_factory=lambda: defaultdict(deque))  # 最近一分钟发出去的，按种类
    most: Counter[str] = field(default_factory=Counter)  # 上次写日志以来，最忙的一分钟各发了几次


_lines: defaultdict[str | None, _Line] = defaultdict(_Line)
tally: Counter[str] = Counter()  # 别处也要写进那行日志的次数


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
        _down.clear()
        return [None], 0
    results = await asyncio.gather(*(reachable(address) for address in addresses))
    available: list[str | None] = [None]
    for address, ok in zip(addresses, results):
        if ok:
            available.append(address)
        else:
            logger.warning(f"Skland exits: {address} unreachable, skipped this round")
    _down.clear()
    _down.update(address for address in addresses if address not in available)
    return available, len(_down)


def send_from(address: str | None, *, paced: bool = True) -> None:
    """只在当前任务选择出口，None 让系统按默认路由发送。自己选出口的都是全员任务：发往森空岛的请求要排队，
    有自己的限速时才写 paced=False。"""
    _address.set(address)
    _paced.set(paced)


def per_minute() -> int:
    """现在每个出口每分钟最多问多少次。"""
    return NIGHT_PER_MINUTE if datetime.now(BEIJING).hour in NIGHT_HOURS else API_PER_MINUTE


def _now() -> float:
    return asyncio.get_running_loop().time()


def _way(address: str | None) -> str | None:
    """选定的出口被拦着时改走的那个；都被拦着就还是它。先用额外的出口：默认的那个留给成员的指令。"""
    if _lines[address].blocked_until <= _now():
        return address
    return next((other for other in (*extra_addresses(), None) if other not in _down and _lines[other].blocked_until <= _now()), address)


async def _wait_turn(address: str | None) -> str | None:
    """排到一个名额再放行，返回从哪个出口走。先占好时刻再让出执行权，几个任务才不会挑中同一刻。"""
    while True:
        way = _way(address)
        line, now = _lines[way], _now()
        at = max(now, line.free_at, 0 if line.blocks >= STUCK_BLOCKS else line.blocked_until)
        line.free_at = at + 60 / per_minute()
        await asyncio.sleep(at - now)
        if line.blocked_until <= _now() or line.blocks >= STUCK_BLOCKS:  # 排着的时候可能刚被拦
            return way


def _detour(address: str | None) -> str | None:
    """成员的指令从哪个出口走。"""
    way = _way(address)
    crowded = sum(at > _now() - 60 for at in _lines[way].sent["api"]) >= FULL
    return address if crowded else way


def _slip_in(address: str | None) -> str | None:
    """成员的指令不等，把还没排上的任务往后推一格。"""
    way = _detour(address)
    line = _lines[way]
    line.free_at = max(line.free_at, _now()) + 60 / per_minute()
    return way


def _count(address: str | None, *kinds: str) -> None:
    line, now = _lines[address], _now()
    for kind in kinds:
        sent = line.sent[kind]
        sent.append(now)
        while sent[0] <= now - 60:
            sent.popleft()
        line.most[kind] = max(line.most[kind], len(sent))


def _blocked(address: str | None, response: httpx.Response) -> bool:
    """防火墙的拦截页是 405 的 HTML。"""
    line = _lines[address]
    if response.status_code != httpx.codes.METHOD_NOT_ALLOWED or "json" in response.headers.get("content-type", ""):
        line.blocks = 0
        return False
    if line.blocked_until <= _now():  # 同一次拦截里，一起发出去的几个都会收到
        line.blocks += 1
        logger.warning(f"Skland exits: {address or 'the default exit'} blocked by the firewall, resting {BLOCK_SECONDS} s")
        line.blocked_until = _now() + BLOCK_SECONDS
        tally["blocks"] += 1
    return True


@scheduler.scheduled_job("cron", minute="4,19,34,49", id="skland_exits_busiest")
async def note_busiest() -> None:
    """这一刻钟里每个出口最忙的一分钟问了多少次：api 算在防火墙的数里，其中 commands 是成员的指令；web 不算在里面。"""
    lines = {address or "default": dict(line.most) for address, line in _lines.items() if max(line.most.values(), default=0) >= NOTABLE}
    if lines or tally:
        logger.info(f"Skland exits: busiest minute {lines}, {dict(tally)}")
    for line in _lines.values():
        line.most.clear()
    tally.clear()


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
    paced: bool | None = field(default_factory=_paced.get)

    def get(self, url: str | httpx.URL, **kwargs: Any) -> Coroutine[Any, Any, httpx.Response]:
        return self.request("GET", url, **kwargs)

    def post(self, url: str | httpx.URL, **kwargs: Any) -> Coroutine[Any, Any, httpx.Response]:
        return self.request("POST", url, **kwargs)

    async def request(self, method: str, url: str | httpx.URL, **kwargs: Any) -> httpx.Response:
        """headers 可以是一个函数，要发的那一刻才调用：签名里有时间，排队可能排上几分钟。"""
        target = httpx.URL(url)
        kwargs.setdefault("timeout", self.timeout)
        if target.host != "zonai.skland.com":
            return await self._send(self.address, method, target, **kwargs)
        if not target.path.startswith("/api/"):  # 防火墙不数 /web/v1；/api/ms 算不算还不知道，一起排队
            _count(self.address, "web")
            return await self._send(self.address, method, target, **kwargs)
        for _ in range(TRIES):
            address = self.address
            if self.paced:
                address = await _wait_turn(address)
            elif self.paced is None:
                address = _slip_in(address)
            _count(address, "api", *["commands"] * (self.paced is None))
            response = await self._send(address, method, target, **kwargs)
            if not _blocked(address, response) or self.paced is False:  # 有自己限速的由它自己停顿、换出口
                break
            following = _lines[_detour(self.address)]
            if following.blocked_until > _now() and (self.paced is None or following.blocks >= STUCK_BLOCKS):  # 没有别的出口可走
                break
        return response

    async def _send(self, address: str | None, method: str, target: httpx.URL, **kwargs: Any) -> httpx.Response:
        if callable(headers := kwargs.get("headers")):
            kwargs["headers"] = headers()
        key = (asyncio.get_running_loop(), address, target.scheme, target.netloc)
        pool = _pools.get(key)
        retired = None
        if pool is None:
            pool = _Pool(_new_client(address))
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
