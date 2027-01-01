"""账号怎么分给各个出口：每个出口一条队、一个限速器，几个 worker 共用。签到和预刷新用同一套。"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from itertools import islice

from plugins import skland_exits as exits
from plugins.skland_exits import NIGHT_PER_MINUTE as NIGHT_PER_MINUTE

from ..pace import Pace, paced_by
from . import accounts

SIGN_READ_SIZE = 200  # 每个出口只预取一批，避免后面账号的凭证在排队时过期

_pace = Pace(api=NIGHT_PER_MINUTE, refresh=NIGHT_PER_MINUTE)  # refresh 道与 api 道同速，只用来数这一轮刷新了几次
_extra_paces: dict[str, Pace] = {}  # 按地址跨轮保留，预刷新遇到的停顿在签到时仍然有效。


@dataclass(frozen=True)
class Exit:
    address: str | None
    pace: Pace


async def live_exits() -> tuple[list[Exit], int]:
    """预刷新和签到按地址复用各自的限速器。"""
    addresses, down = await exits.live()
    live = []
    for address in addresses:
        if address is None:
            live.append(Exit(None, _pace))
            continue
        if address not in _extra_paces:
            _extra_paces[address] = Pace(extra=True, api=NIGHT_PER_MINUTE, refresh=NIGHT_PER_MINUTE)
        live.append(Exit(address, _extra_paces[address]))
    for route in live:
        route.pace.run_at(exits.per_minute())
    return live, down


def _exit_for(account_id: int, live: list[Exit]) -> Exit:
    """按账号 id 分配，避免其他账号绑定或解绑时跟着换出口。"""
    return live[account_id % len(live)]


@dataclass
class AccountQueue:
    """同一出口的 worker 共用一批。预读不算领取，出口停用时队列中剩下的下标还能转交。"""

    indices: deque[int] = field(default_factory=deque)
    ready: dict[int, accounts.AccountRead] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def fill(
        self, todo: list[int], games: tuple[str, ...] = (), retry: list[set[int] | None] | None = None,
    ) -> None:
        async with self.lock:
            if self.ready or not self.indices:
                return
            wanted = {todo[i]: retry[i] if retry is not None else None for i in islice(self.indices, SIGN_READ_SIZE)}
            self.ready = await accounts.read_accounts(wanted, games)


def exit_queues(todo: list[int], live: list[Exit], indices: list[int] | None = None) -> dict[Exit, AccountQueue]:
    """排入下标，多个出口并行处理后仍能按原顺序写回。"""
    queues = {route: AccountQueue() for route in live}
    for index in (range(len(todo)) if indices is None else indices):
        queues[_exit_for(todo[index], live)].indices.append(index)
    return queues


async def run_workers(
    queues: dict[Exit, AccountQueue], limit: int, consume: Callable[[AccountQueue], Awaitable[None]],
) -> None:
    """只在各自的 worker 任务里同时设置限速器和请求来源。"""
    async def worker(route: Exit, queue: AccountQueue) -> None:
        paced_by.set(route.pace)
        exits.send_from(route.address, paced=False)  # 限速由上面的 pace 管
        await consume(queue)

    await asyncio.gather(*(
        worker(route, queue) for route, queue in queues.items() for _ in range(min(limit, len(queue.indices)))
    ))


def exit_suffix(sizes: list[int]) -> str:
    return f"; exits {'/'.join(map(str, sizes))}" if len(sizes) > 1 else ""
