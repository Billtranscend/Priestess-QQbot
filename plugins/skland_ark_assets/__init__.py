"""明日方舟干员头像的本地缓存。

/mrfz抽卡记录 画图前用 ensure_avatars 补上缺的，最多等 WAIT 秒；启动时和每隔 PREFETCH_HOURS 小时按图鉴先下载好。
和 skland_resource_resilience 从 GitHub 补的头像放在同一个文件夹，这里从森空岛的图床取，图鉴还没收录的新干员也有。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Coroutine, Iterable
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from nonebot import get_driver, logger, require

require("plugins.skland")
require("nonebot_plugin_apscheduler")

from nonebot_plugin_apscheduler import scheduler

from plugins import ark_images
from plugins.ark_tables import gacha_table_data
from plugins.skland.config import CACHE_DIR
from plugins.skland.errors import RequestException

AVATAR_URL = "https://web.hycdn.cn/arknights/game/assets/char/avatar/{}.png"
TIMEOUT = 20
MAX_BYTES = 10 * 1024 * 1024
WAIT = 8  # 秒：一张图最多为缺的头像等这么久
SLOW_RETRY = 300  # 秒：等过一次还没拿到的头像，这么久之内画图不再为它等
PREFETCH_HOURS = 6
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0 Safari/537.36"}
# 1x1 透明 PNG：没有图源的 <img> 会显示浏览器的破图标记
BLANK = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAA"
         "SUVORK5CYII=")

_slow: dict[Path, float] = {}  # 头像 -> 到什么时候为止不再为它等
_loading: set[Path] = set()  # 正在下载的头像：再要一次只会多占下载的名额，别的图就得排队
_tasks: set[asyncio.Task] = set()


def _avatar_path(char_id: str) -> Path:
    """编号里皮肤的标记（@ 或 #）在文件名里是下划线。"""
    name = next((char_id.replace(symbol, "_", 1) for symbol in ("@", "#") if symbol in char_id), char_id)
    return CACHE_DIR / "avatar" / f"{name}.png"


def charId_to_avatarUrl(char_id: str) -> str:
    path = _avatar_path(char_id)
    return path.as_uri() if ark_images.cached(path) else BLANK


def _missing(char_ids: Iterable[str]) -> dict[Path, str]:
    """还没有的头像：放在哪里 -> 从哪里取。"""
    return {path: AVATAR_URL.format(quote(char_id, safe="")) for char_id in char_ids
            if char_id and not ark_images.cached(path := _avatar_path(char_id))}


async def _download(jobs: dict[Path, str], workers: int) -> int:
    async def fetch(path: Path, url: str) -> bool:
        try:
            return await ark_images.fetch_png(client, path, url, MAX_BYTES)
        except OSError as e:
            logger.warning(f"Skland Arknights asset save failed: {type(e).__name__}")
            return False

    _loading.update(jobs)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS, follow_redirects=True) as client:
            return await ark_images.run(jobs.items(), fetch, workers)
    finally:
        _loading.difference_update(jobs)


def _in_background(job: Coroutine[Any, Any, int | None]) -> asyncio.Task:
    task = asyncio.get_running_loop().create_task(job)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task


async def ensure_avatars(char_ids: Iterable[str]) -> None:
    """画图前补上缺的头像，最多等 WAIT 秒。没拿到的这次画成空白，在后台再要一次；SLOW_RETRY 秒之内的下一张图不再为它等。"""
    now = time.monotonic()
    jobs = _missing(char_ids)
    if fresh := {path: url for path, url in jobs.items() if _slow.get(path, 0) <= now}:
        await asyncio.wait({_in_background(_download(fresh, 6))}, timeout=WAIT)
        _slow.update(dict.fromkeys(fresh, now + SLOW_RETRY))
        got = sum(map(ark_images.cached, fresh))
        logger.info(f"Skland Arknights assets: page waited for {got}/{len(fresh)} missing pictures")
    if lost := {path: url for path, url in jobs.items() if path not in _loading and not ark_images.cached(path)}:
        _in_background(_download(lost, 6))


async def prefetch() -> None:
    """图鉴里每名干员的头像。"""
    try:
        catalog = gacha_table_data.operator_catalog
        if not catalog.entries:
            catalog = gacha_table_data.load_operator_catalog()
    except RequestException as e:
        logger.warning(f"Skland Arknights assets: catalog unavailable ({type(e).__name__})")
        return
    jobs = _missing(entry.char_id for entry in catalog.entries)
    got = await _download(jobs, 4) if jobs else 0
    logger.info(f"Skland Arknights assets: {got}/{len(jobs)} fetched")


@get_driver().on_startup
async def _prefetch_at_startup() -> None:
    _in_background(prefetch())


@scheduler.scheduled_job("interval", hours=PREFETCH_HOURS, id="skland_ark_assets_prefetch")
async def _periodic_prefetch() -> None:
    await prefetch()
