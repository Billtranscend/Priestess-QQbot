"""签到和预刷新的限速：按出口排队，被拦时停顿、降速，连续被拦或额外出口持续无响应时停用。"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any, ClassVar

import httpx
from loguru import logger

BLOCK_SECONDS = 190  # 拦截持续 180 秒
SLOWEST = 4  # 每次被拦把间隔乘 1.5，最多放宽到原来的这么多倍
STUCK_BLOCKS = 3  # 连着被拦这么多次、中间没有一个请求得到答复，这个出口这一轮就不再发请求
NETWORK_ERRORS = 20  # 额外出口连着这么多次没有答复，中间哪怕有一次都不算；
OTHERS_ANSWER = 10  # 而且这么多秒以后别的出口还有答复，才是它自己断了。森空岛一时不答的话，每个出口都会连着错


class ExitStopped(Exception):
    """本轮已停用这个出口，尚未发出的请求留给其他出口。"""


class Pace:
    """签到轮和预刷新要共用每分钟的请求限额，光靠同时处理几个账号管不住请求速度。"""

    heard_at: ClassVar[float] = float("-inf")  # 不管哪个出口，最近一次有答复的时刻

    def __init__(self, *, extra: bool = False, **per_minute: int) -> None:
        self._extra = extra
        self._interval = {lane: 60 / rate for lane, rate in per_minute.items()}
        self._next = dict.fromkeys(per_minute, 0.0)
        self._ready = dict.fromkeys(per_minute, 0.0)
        self._until = 0.0
        self.counts: Counter[str] = Counter()
        self.reset()

    def run_at(self, per_minute: int) -> None:
        """所有的道改成每分钟这么多个。"""
        self._interval = dict.fromkeys(self._interval, 60 / per_minute)

    def reset(self) -> None:
        """新一轮从正常速度开始，上一轮的停顿和已排好的请求仍然有效。"""
        self._factor = 1.0
        self.counts.clear()
        self.blocks = 0
        self._streak = 0
        self._unanswered = 0
        self._silent_since = 0.0
        self._stopped = asyncio.Event()

    def network_error(self) -> None:
        """只有额外出口能因断线停用，默认出口要留给第二遍。"""
        if self._extra and not self.stuck:
            if not self._unanswered:
                self._silent_since = asyncio.get_running_loop().time()
            self._unanswered += 1
            if self._unanswered >= NETWORK_ERRORS and Pace.heard_at > self._silent_since + OTHERS_ANSWER:
                self._stopped.set()
                logger.warning(f"Skland extra exit stopped after {self._unanswered} consecutive network errors")

    def refused(self) -> None:
        """同一次拦截可能有好几个在途的请求陆续被拒，只算一次。"""
        self._unanswered = 0  # 拦截页也说明出口还有答复。
        now = Pace.heard_at = asyncio.get_running_loop().time()
        if now < self._until:
            return
        self.blocks += 1
        self._streak += 1
        self._until = now + BLOCK_SECONDS
        self._factor = min(SLOWEST, self._factor * 1.5)
        if self._streak >= STUCK_BLOCKS:
            self._stopped.set()

    def answered(self, *, api: bool = True) -> None:
        self._unanswered = 0
        Pace.heard_at = asyncio.get_running_loop().time()
        if api:  # 终末地签到能通，不代表 /api/v1 的拦截已解除。
            self._streak = 0

    @property
    def stuck(self) -> bool:
        """这一轮停用后，迟到的答复不能重新打开出口。"""
        return self._stopped.is_set()

    async def wait(self, seconds: float) -> None:
        """停用出口时同时唤醒正在排队和等待网络重试的任务。"""
        try:
            await asyncio.wait_for(self._stopped.wait(), timeout=seconds)
        except TimeoutError:
            return
        raise ExitStopped

    async def take(self, *lanes: str) -> None:
        """一次占齐需要的道，先排好放行时刻再让出执行权。"""
        if self.stuck:
            raise ExitStopped
        loop = asyncio.get_running_loop()
        at = max(loop.time(), self._until, *(self._next[lane] for lane in lanes))
        for lane in lanes:
            self._next[lane] = at + self._interval[lane] * self._factor

        # 停顿或事件循环繁忙会让排好队的请求同时醒来，实际放行也要隔够时间。
        while True:
            now = loop.time()
            ready = max(at, self._until, *(self._ready[lane] for lane in lanes))
            if ready <= now:
                break
            await self.wait(ready - now)
        for lane in lanes:
            self._ready[lane] = now + self._interval[lane] * self._factor
            self._next[lane] = max(self._next[lane], self._ready[lane])
            self.counts[lane] += 1


paced_by: ContextVar[Pace | None] = ContextVar("skland_paced_by", default=None)  # 只在签到和预刷新的 worker 里设


def gateway_page(e: Exception) -> bool:
    """防火墙的拦截页是 HTML；登录过期的 401 仍有 JSON。"""
    if isinstance(e, httpx.HTTPStatusError):
        try:
            e.response.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return True
    return isinstance(e, json.JSONDecodeError)


async def before_attempt(attempt: int) -> None:
    """重试前等一会儿。终末地签到和换授权码不占限速额度，但也不能从已停用的出口发出。"""
    pace = paced_by.get()
    if pace is not None and pace.stuck:
        raise ExitStopped
    if attempt:
        if pace is None:
            await asyncio.sleep(2 * attempt)
        else:
            await pace.wait(2 * attempt)


async def in_lanes[T](send: Callable[..., Awaitable[T]], lanes: tuple[str, ...], *args: Any, **kwargs: Any) -> T:
    """只在签到和预刷新的 worker 里限速，每次网络重试都要重新排队。"""
    pace = paced_by.get()
    if pace is None:
        return await send(*args, **kwargs)
    if lanes:
        await pace.take(*lanes)
    elif pace.stuck:
        raise ExitStopped
    try:
        result = await send(*args, **kwargs)
    except httpx.TransportError:
        pace.network_error()
        raise
    except Exception as e:
        if lanes and gateway_page(e):
            pace.refused()
        else:  # 重复签到、登录过期和有响应的 HTTP 错误也算答复。
            pace.answered(api=bool(lanes))
        raise
    pace.answered(api=bool(lanes))
    return result
