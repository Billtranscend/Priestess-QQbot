"""明日方舟卡片和抽卡记录的图片缓存。

上游卡片用本地立绘、技能和模组图标，缺图时先用默认立绘或透明像素，后台补下载。
启动时和每隔 PREFETCH_HOURS 小时按图鉴补齐默认立绘、头像和模组图标。

/mrfz抽卡记录 按抽卡记录里的干员编号补头像，最多等 ENSURE_TIMEOUT 秒。
图鉴还没收录的新干员也可以下载，失败的头像隔 AVATAR_RETRY 秒再试。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote

import httpx
from nonebot import get_driver, logger, require
from nonebot.exception import MatcherException

from plugins import ark_images

require("nonebot_plugin_skland")
require("nonebot_plugin_apscheduler")

from nonebot_plugin_apscheduler import scheduler

from nonebot_plugin_skland import filters, render
from nonebot_plugin_skland.commands import gacha as gacha_command
from nonebot_plugin_skland.config import CACHE_DIR
from nonebot_plugin_skland.schemas.arknights import card as card_module
from nonebot_plugin_skland.schemas.arknights.models import assist_chars, chars

ASSETS = CACHE_DIR / "ark_assets"
UNIEQUIP_URL = "https://torappu.prts.wiki/assets/uniequip_direction/{}.png"  # 同上游的 ark_uniequip_icon_url
PORTRAIT_URL = "https://web.hycdn.cn/arknights/game/assets/char_skin/portrait/{}.png"  # 同 ark_skin_portrait_url
SKILL_URL = "https://web.hycdn.cn/arknights/game/assets/char_skill/{}.png"  # 同 ark_skill_icon_url
AVATAR_URL = "https://web.hycdn.cn/arknights/game/assets/char/avatar/{}.png"  # 同 charId_to_avatarUrl
AVATAR_RETRY = 300  # 下载失败的头像，隔多少秒后页面才会再等它
TIMEOUT = 20
ENSURE_TIMEOUT = 8  # 抽卡记录等待缺失头像的秒数
PREFETCH_HOURS = 6
MAX_BYTES = 10 * 1024 * 1024
# 1x1 透明 PNG：没有图源的 <img> 会显示浏览器的破图标记
BLANK = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}

_ORIGINAL = {
    name: getattr(filters, name)
    for name in ("ark_skin_portrait_url", "ark_skill_icon_url", "ark_uniequip_icon_url", "charId_to_avatarUrl")
}
_queued: dict[Path, str] = {}
_drain_task: asyncio.Task[None] | None = None
_page_jobs: set[Path] = set()
_tasks: set[asyncio.Task] = set()


def _uri(path: Path) -> str:
    return path.as_uri() if ark_images.cached(path) else ""


async def _download(jobs: dict[Path, str], workers: int) -> int:
    if not jobs:
        return 0

    async def fetch(path: Path, url: str) -> bool:
        try:
            return await ark_images.fetch_png(client, path, url, MAX_BYTES)
        except OSError as e:
            logger.warning(f"Skland Arknights asset save failed: {type(e).__name__}")
            return False

    async with httpx.AsyncClient(timeout=TIMEOUT, headers=HEADERS, follow_redirects=True) as client:
        return await ark_images.run(jobs.items(), fetch, min(workers, len(jobs)))


async def _page_download(jobs: dict[Path, str]) -> int:
    try:
        return await _download(jobs, 6)
    finally:
        _page_jobs.difference_update(jobs)


async def _drain() -> None:
    # 模板同步渲染时连续发现的缺图合并为一批，共用连接池。
    global _queued, _drain_task
    try:
        while _queued:
            jobs, _queued = _queued, {}
            _page_jobs.update(jobs)
            await _page_download(jobs)
    finally:
        _drain_task = None


def _later(url: str, path: Path) -> None:
    """模板不能等待下载，先用占位图。"""
    global _drain_task
    if path in _page_jobs or path in _queued:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _queued[path] = url
    if _drain_task is None:
        _drain_task = loop.create_task(_drain())


def _portrait_id(skin_id: str) -> str:
    return next((skin_id.replace(symbol, "_", 1) for symbol in ("@", "#") if symbol in skin_id), skin_id)


def ark_skin_portrait_url(skin_id: str) -> str:
    path = CACHE_DIR / "portrait" / f"{_portrait_id(skin_id)}.png"
    if ark_images.cached(path):
        return path.as_uri()
    _later(PORTRAIT_URL.format(quote(skin_id, safe="")), path)
    char_id = skin_id.split("@", 1)[0].split("#", 1)[0]
    return _uri(CACHE_DIR / "portrait" / f"{char_id}_1.png") or _uri(CACHE_DIR / "portrait" / f"{char_id}_2.png") or BLANK


def _avatar_path(char_id: str) -> Path:
    return CACHE_DIR / "avatar" / f"{_portrait_id(char_id)}.png"


def charId_to_avatarUrl(char_id: str) -> str:
    path = _avatar_path(char_id)
    if ark_images.cached(path):
        return path.as_uri()
    _later(AVATAR_URL.format(quote(char_id, safe="")), path)
    return BLANK


def ark_skill_icon_url(skill_id: str) -> str:
    path = CACHE_DIR / "skill" / f"skill_icon_{skill_id}.png"
    if ark_images.cached(path):
        return path.as_uri()
    _later(SKILL_URL.format(quote(skill_id, safe="")), path)
    return BLANK


def _uniequip_path(type_icon: str) -> Path:
    return ASSETS / "uniequip" / f"{type_icon.lower()}.png"


def ark_uniequip_icon_url(type_icon: str | None) -> str:
    if not type_icon:
        return ""
    path = _uniequip_path(type_icon)
    if ark_images.cached(path):
        return path.as_uri()
    _later(UNIEQUIP_URL.format(quote(type_icon.lower(), safe="")), path)
    return BLANK


REPLACEMENTS = {
    "ark_skin_portrait_url": ark_skin_portrait_url,
    "ark_skill_icon_url": ark_skill_icon_url,
    "ark_uniequip_icon_url": ark_uniequip_icon_url,
    "charId_to_avatarUrl": charId_to_avatarUrl,
}
MODULES = (filters, render, card_module, assist_chars, chars)
for _module in MODULES:
    for _name, _replacement in REPLACEMENTS.items():
        if getattr(_module, _name, None) is _ORIGINAL[_name]:
            setattr(_module, _name, _replacement)


async def _wait_for(jobs: dict[Path, str]) -> None:
    """页面只等 ENSURE_TIMEOUT 秒，超时后同一批下载继续在后台完成。"""
    _page_jobs.update(jobs)
    task = asyncio.create_task(_page_download(jobs))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    done, _ = await asyncio.wait({task}, timeout=ENSURE_TIMEOUT)
    if done:
        logger.info(f"Skland Arknights assets: page waited for {task.result()}/{len(jobs)} missing pictures")


_avatar_retry: dict[Path, float] = {}


def _avatar_jobs(char_ids: Iterable[str]) -> dict[Path, str]:
    """这些干员里还没缓存、也不在下载或等重试的头像。"""
    now = time.monotonic()
    jobs = {}
    for char_id in set(char_ids):
        path = _avatar_path(char_id)
        if path in _page_jobs or path in _queued or _avatar_retry.get(path, 0) > now:
            continue
        if not ark_images.cached(path):
            jobs[path] = AVATAR_URL.format(quote(char_id, safe=""))
    return jobs


async def _fetch_avatars(jobs: dict[Path, str]) -> None:
    if jobs:
        await _wait_for(jobs)
        retry = time.monotonic() + AVATAR_RETRY
        _avatar_retry.update((path, retry) for path in jobs if not ark_images.cached(path))


async def ensure_avatars(char_ids: Iterable[str]) -> None:
    """画抽卡记录之前先下载缺的头像（最多等 ENSURE_TIMEOUT）；没拿到的 AVATAR_RETRY 之后再去请求。"""
    await _fetch_avatars(_avatar_jobs(char_ids))


def _gacha_jobs(props, begin: int | None, limit: int | None) -> dict[Path, str]:
    """抽卡记录某一页里还没缓存的头像。"""
    ids: set[str] = set()
    for pool in props.pools[begin:limit]:
        ids.update(pool.up_six_chars)
        ids.update(pull.char_id for group in pool.records for pull in group.pulls)
    return _avatar_jobs(ids)


_original_gacha_render = render.render_gacha_history


async def render_gacha_history(props, status, nickname, channel_master_id, begin=None, limit=None):
    await _fetch_avatars(_gacha_jobs(props, begin, limit))
    return await _original_gacha_render(props, status, nickname, channel_master_id, begin=begin, limit=limit)


render.render_gacha_history = render_gacha_history
gacha_command.render_gacha_history = render_gacha_history


async def prefetch() -> None:
    """整个图鉴里还没缓存的模组图标、默认立绘和头像。"""
    jobs: dict[Path, str] = {}
    with_catalog = 0
    try:
        from nonebot_plugin_skland.data_source import gacha_table_data

        catalog = gacha_table_data.operator_catalog
        if not catalog.entries:
            catalog = gacha_table_data.load_operator_catalog()
        types = {m.type_icon.lower() for e in catalog.entries for m in e.modules if m.type_icon and m.type_icon.lower() != "original"}
        for t in types:
            path = _uniequip_path(t)
            if not ark_images.cached(path):
                jobs[path] = UNIEQUIP_URL.format(quote(t, safe=""))
        with_catalog = len(types)
        for e in catalog.entries:  # 默认立绘；只有 4 星及以上才有精英 2 的图
            avatar = _avatar_path(e.char_id)
            if not ark_images.cached(avatar):
                jobs[avatar] = AVATAR_URL.format(quote(e.char_id, safe=""))
            elite2 = CACHE_DIR / "portrait" / f"{e.char_id}_2.png"
            if ark_images.cached(elite2):  # 有些形态（阿米娅的）只有精英 2 的图
                continue
            elite1 = CACHE_DIR / "portrait" / f"{e.char_id}_1.png"
            if not ark_images.cached(elite1):
                jobs[elite1] = PORTRAIT_URL.format(quote(f"{e.char_id}#1", safe=""))
            if e.rarity >= 3:
                jobs[elite2] = PORTRAIT_URL.format(quote(f"{e.char_id}#2", safe=""))
    except MatcherException:
        raise
    except Exception as e:  # 之后图标会在页面需要时逐个下载
        logger.warning(f"Skland Arknights assets: catalog unavailable ({type(e).__name__})")
    got = await _download(jobs, 4)
    logger.info(f"Skland Arknights assets: {got}/{len(jobs)} fetched, {with_catalog} module types known")


@get_driver().on_startup
async def _verify_and_prefetch() -> None:
    for module in MODULES:
        for name, replacement in REPLACEMENTS.items():
            if hasattr(module, name) and getattr(module, name) is not replacement:
                raise RuntimeError(f"Skland Arknights asset hook missing: {module.__name__}.{name}")
    if render.render_gacha_history is not render_gacha_history or gacha_command.render_gacha_history is not render_gacha_history:
        raise RuntimeError("Skland Arknights gacha hook missing")
    task = asyncio.get_running_loop().create_task(prefetch())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


@scheduler.scheduled_job("interval", hours=PREFETCH_HOURS, id="skland_ark_assets_prefetch")
async def _periodic_prefetch() -> None:
    await prefetch()
