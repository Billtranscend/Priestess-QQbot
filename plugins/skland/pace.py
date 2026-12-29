"""签到和预刷新的限速：按出口排队，被防火墙拦住时停顿、降速，一直被拦就停用这个出口。"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

import httpx

BLOCK_SECONDS = 190  # 拦截持续 180 秒
SLOWEST = 4  # 每次被拦把间隔乘 1.5，最多放宽到原来的这么多倍
STUCK_BLOCKS = 3  # 连着被拦这么多次、中间没有一个请求得到答复，这个出口这一轮就不再发请求


class ExitStopped(Exception):
    """本轮已停用这个出口，尚未发出的请求留给其他出口。"""


class Pace:
    """签到轮和预刷新要共用每分钟的请求限额，光靠同时处理几个账号管不住请求速度。"""

    def __init__(self, **per_minute: int) -> None:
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
        self._stopped = asyncio.Event()

    def refused(self) -> None:
        """同一次拦截可能有好几个在途的请求陆续被拒，只算一次。"""
        now = asyncio.get_running_loop().time()
        if now < self._until:
            return
        self.blocks += 1
        self._streak += 1
        self._until = now + BLOCK_SECONDS
        self._factor = min(SLOWEST, self._factor * 1.5)
        if self.stuck:
            self._stopped.set()

    def answered(self) -> None:
        if not self.stuck:
            self._streak = 0

    @property
    def stuck(self) -> bool:
        """每次只放过去几个请求就又停三分钟，剩下的账号要排上几个小时。"""
        return self._streak >= STUCK_BLOCKS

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
    if pace is None or not lanes:
        return await send(*args, **kwargs)
    await pace.take(*lanes)
    try:
        result = await send(*args, **kwargs)
    except Exception as e:
        if gateway_page(e):
            pace.refused()
        elif not isinstance(e, httpx.HTTPError):  # 重复签到、登录过期也是平台的答复
            pace.answered()
        raise
    pace.answered()
    return result
