"""看着进程自己：垃圾回收少打扰，每小时记一行；卡死了让 systemd 知道，由它重启。"""

from __future__ import annotations

import asyncio
import faulthandler
import gc
import os
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger

# 年轻代每 5 万次净分配才回收一次：处理消息时的临时对象来不及晋升进老年代，第 2 代全量回收少得多。
# 按 CPython 3.12 的分代回收器标定，换解释器版本要重测。.env 里写 GC_TUNING=false 就用回默认阈值、不冻结（计时照记）
THRESHOLD = 50_000, 20, 10
FREEZE_AFTER = 180  # 秒：启动任务和第一批缓存到那时都已装好
REPORT_EVERY = 3600


@dataclass(slots=True)
class _Full:
    """一段时间里第 2 代全量回收的次数和耗时（秒）。"""

    count: int = 0
    seconds: float = 0.0
    longest: float = 0.0


_full, _began = _Full(), 0.0


def prepare(tuned: bool) -> None:
    """进程一开始就叫一次。卡死被 systemd 结束时，faulthandler 先把各线程停在哪一行写进日志。"""
    faulthandler.enable()
    gc.callbacks.append(_time_full)
    if tuned:
        gc.set_threshold(*THRESHOLD)


def _time_full(phase: str, info: dict[str, Any]) -> None:
    global _began
    if info["generation"] != 2:
        return
    if phase == "start":
        _began = time.perf_counter()
        return
    took = time.perf_counter() - _began
    _full.count += 1
    _full.seconds += took
    _full.longest = max(_full.longest, took)


async def collections(tuned: bool) -> None:
    """启动稳定后冻结启动时的对象，之后每小时记一行各代回收的次数、全量回收的耗时和当时的内存。"""
    global _full
    await asyncio.sleep(FREEZE_AFTER)
    if tuned:
        _freeze()
    _full, young = _Full(), _young()
    while True:
        await asyncio.sleep(REPORT_EVERY)
        (hour, _full), (before, young) = (_full, _Full()), (young, _young())
        logger.info(f"GC: {hour.count} full collections in the last hour, {hour.seconds:.1f} s in total, longest {hour.longest:.2f} s; "
                    f"{young[0] - before[0]} gen-0 and {young[1] - before[1]} gen-1 collections; RSS {_memory()} MB")


def _freeze() -> None:
    """先回收一次再冻结：现有对象移进永久代，之后的全量回收不再扫它们。"""
    began = time.perf_counter()
    gc.collect()
    gc.freeze()
    logger.info(f"GC: froze {gc.get_freeze_count()} startup objects (the collection before took {time.perf_counter() - began:.2f} s)")


def _young() -> tuple[int, int]:
    """第 0、1 代至今各自的回收次数。"""
    first, second, _ = gc.get_stats()
    return first["collections"], second["collections"]


def _memory() -> str:
    """当前常驻内存（MB），读不到记 ?。"""
    try:
        return str(int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE") >> 20)
    except (OSError, ValueError):
        return "?"


def limit() -> float:
    """服务单元的 WatchdogSec（秒）；没有设时 systemd 不给这个变量，是 0。"""
    return int(os.environ.get("WATCHDOG_USEC", 0)) / 1_000_000


async def alive(every: float) -> None:
    """定期告诉 systemd 事件循环还在转。WatchdogSec 那么久一次都没收到，它就当机器人卡死，结束并重启它。"""
    address = os.environ["NOTIFY_SOCKET"]
    if address.startswith("@"):  # 抽象套接字：真实地址以零字节开头
        address = "\0" + address[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
        notify.setblocking(False)
        while True:
            try:
                notify.sendto(b"WATCHDOG=1", address)
            except OSError as e:
                logger.warning(f"Watchdog: systemd not told ({type(e).__name__}), trying again in {every:.0f} s")
            await asyncio.sleep(every)
