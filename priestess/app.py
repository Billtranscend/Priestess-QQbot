"""启动和停止，和定时任务。

    @on_start
    async def _() -> None: ...     接收消息之前做好的准备：按登记的次序一个一个来，有一个出错就不启动。都做完了才连平台
    @on_stop
    async def _() -> None: ...     倒着来，一个出错不耽误别的；这时和平台还连着
    @scheduler.scheduled_job("cron", hour=1, minute=8, id="…")     定时任务，按北京时间；准备都做好了才开始
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable, Coroutine

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from loguru import logger
from nonebot.log import LoguruHandler

from . import bot

# 上一次还没做完，到点了就跳过这一次；错过了时间（机器忙、还在启动）的，15 分钟之内补做一次。停机时错过的不补
scheduler = AsyncIOScheduler(timezone="Asia/Shanghai", job_defaults={"misfire_grace_time": 900, "coalesce": True, "max_instances": 1})
# 任务里没接住的错误、到点时上一次还没做完，都只由它自己用标准的 logging 说：不转过来，日志里就看不到
logging.getLogger("apscheduler").setLevel(logging.WARNING)
logging.getLogger("apscheduler").addHandler(LoguruHandler())

Hook = Callable[[], Awaitable[None] | None]  # 普通函数也行
_starting: list[Hook] = []
_stopping: list[Hook] = []
_background: set[asyncio.Task[None]] = set()
_connection: asyncio.Task[None] | None = None


def on_start(hook: Hook) -> Hook:
    _starting.append(hook)
    return hook


def on_stop(hook: Hook) -> Hook:
    _stopping.append(hook)
    return hook


def in_background(job: Coroutine[None, None, None], name: str) -> asyncio.Task[None]:
    """在后台做一件事，出错记一行。asyncio 只弱引用任务，留在这里才不会做到一半没了。"""
    task = asyncio.get_running_loop().create_task(_logged(job, name), name=name)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


async def _logged(job: Coroutine[None, None, None], name: str) -> None:
    try:
        await job
    except Exception as e:
        logger.opt(exception=e).error(f"{name} failed")


async def _run(hook: Hook) -> None:
    if (work := hook()) is not None:
        await work


async def start() -> None:
    """数据都备好了才有定时任务，才收消息。定时任务先停着，每一步都做完再放开，这中间到了点的马上补上。

    等最后再启动它的话，时间从那时算起：每晚一次的任务正好落在这几秒里，当晚就没有了。
    """
    global _connection
    scheduler.start(paused=True)
    for hook in _starting:
        await _run(hook)
    scheduler.resume()
    if bot.gateway is not None:
        _connection = in_background(bot.gateway.run(), "The connection to the platform")
        _connection.add_done_callback(_ended_by_itself)


def _ended_by_itself(_: asyncio.Task[None]) -> None:
    """它本来一直连着。自己停了的话我就成了聋子，看着却好好的：退出，让 systemd 再启动。"""
    logger.critical("The connection to the platform is gone for good. Exiting.")
    os._exit(1)


async def stop() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
    for hook in reversed(_stopping):
        try:
            await _run(hook)
        except Exception as e:
            logger.opt(exception=e).error(f"Stopping: {hook.__module__} failed")
    if _connection is not None:
        _connection.remove_done_callback(_ended_by_itself)
        _connection.cancel()
