"""资料库同步、图片缓存和夜间练度统计。"""

from __future__ import annotations

import asyncio
import json
import re
import time
from functools import lru_cache
from pathlib import Path

import httpx
from sqlalchemy import select

from plugins.browser.cache import MAX_AGE
from plugins.shared import SSL_CONTEXT, tell_superusers, write_json
from plugins.skland.model import Character
from plugins.skland_activity import status
from priestess import logger
from priestess.app import in_background, on_start, on_stop, scheduler
from priestess.database import get_session
from priestess.paths import data_dir

from . import data, lookup, members

DATA_DIR = data_dir("arknights_wiki")
INDEX_FILE = DATA_DIR / "index.json"
IMAGE_DIR = DATA_DIR / "img"
ALIASES_FILE = Path(__file__).with_name("aliases.json")
ROSTERS = DATA_DIR / "members.sqlite3"
STATS = DATA_DIR / "stats.json"
SYNC_MINUTES = 60
SYNC_TIMEOUT = 60
SYNC_LIMIT = 30 * 60  # 秒：一次同步的上限，平时几分钟
IMAGE_TIMEOUT = 20
IMAGE_SECONDS = 60  # 一张小图从头到尾的上限；对方一点一点地发时上面那个不算超时，会一直占着名额
IMAGE_LIMIT = 6
IMAGE_RETRY = 6 * 3600
_renew_after: dict[Path, float] = {}
_image_slots = asyncio.Semaphore(IMAGE_LIMIT)
_image_client: httpx.AsyncClient | None = None
STATS_ZONE = "Asia/Shanghai"
ALERT_AFTER = 3
WHO = "Arknights wiki"
LATEST = "已是最新版本 {version}"
UPDATED = "已同步 {version}（干员 {count}）"
FAILED = "同步失败：{reason}"
ALERT = "明日方舟资料库同步失败（{reason}）。我每 {minutes} 分钟会自动重试，也可以发 /mrfz资料库更新 手动重试。"
COSTS_ALERT = "明日方舟的材料表读不懂了，多半是出了新材料，需要改代码。养成统计里的折合理智先用上一版的，新干员不算。"
ASSETS = data.BASE + "assets/"
AVATAR = "char_avatar/{id}.png"
PROFESSION = "profession_icon/icon_profession_{icon}.png"
SKILL = "skill_icon/skill_icon_{icon}.png"
MODULE = "uniequip_direction/{icon}.png"
_last_resolver: lookup.Resolver | None = None
_sync_lock = asyncio.Lock()
_stats_lock = asyncio.Lock()
_failures = {"count": 0, "alerted": False, "building": False, "pending": []}


@lru_cache(maxsize=1)
def _index(path: Path, mtime: int) -> dict:
    return json.loads(path.read_text("utf-8"))


def index() -> dict | None:
    if not INDEX_FILE.exists():
        return None
    try:
        return _index(INDEX_FILE, INDEX_FILE.stat().st_mtime_ns)
    except (ValueError, OSError) as e:
        logger.warning(f"Arknights wiki index unreadable: {type(e).__name__}")
        return None


@lru_cache(maxsize=1)
def _resolver(path: Path, mtime: int, aliases: Path, changed: int) -> lookup.Resolver:
    return lookup.Resolver(_index(path, mtime), json.loads(aliases.read_text("utf-8")))


def resolver() -> lookup.Resolver | None:
    global _last_resolver
    current = index()
    if current is None:
        return None
    try:
        _last_resolver = _resolver(INDEX_FILE, INDEX_FILE.stat().st_mtime_ns,
                                   ALIASES_FILE, ALIASES_FILE.stat().st_mtime_ns)
    except (OSError, ValueError, TypeError, AttributeError) as e:
        logger.warning(f"Arknights wiki aliases unavailable: {type(e).__name__}")
        if _last_resolver is None:
            _last_resolver = lookup.Resolver(current, {})
    return _last_resolver


def _warmup() -> dict | None:
    """预热查询缓存，解析器失败时仍用已读的索引判断是否需要同步。"""
    current = None
    try:
        current = index()
        if current is not None:
            resolver()
    except Exception as e:
        logger.warning(f"Arknights wiki warmup failed: {type(e).__name__}")
    return current


def _refresh(client: httpx.Client, force: bool) -> str:
    """下载、解析和原子替换都在线程里完成。"""
    tables = data.Tables(client, SYNC_LIMIT)
    version = tables.fetch("data_version.txt").decode().strip()
    if not version:
        raise ValueError
    current = index() or {}
    usable = current.get("operators") and current.get("schema") == data.SCHEMA
    if not force and usable and current.get("version") == version:
        return LATEST.format(version=data.version_label(version))
    _failures["building"] = True
    tables.previous = current.get("resources", {})
    built = data.build_index(tables)
    if tables.fetch("data_version.txt").decode().strip() != version:
        raise ValueError
    count = len(built["operators"])
    if not count or count < len(current.get("operators", {})) * 0.8:
        raise ValueError
    notices = [message for key, message in built.get("warnings", {}).items()
               if key not in current.get("warnings", {})]
    if not built["training_costs"]:
        built["costs_stale"] = True
        if not current.get("costs_stale"):
            notices.append(COSTS_ALERT)
        built["training_costs"] = current.get("training_costs") or {}
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(INDEX_FILE, dict(built, version=version), separators=(",", ":"))
    _failures.setdefault("pending", []).extend(notices)
    _warmup()
    return UPDATED.format(version=data.version_label(version), count=count)


def _download(force: bool) -> str:
    with httpx.Client(verify=SSL_CONTEXT, timeout=SYNC_TIMEOUT, follow_redirects=True) as client:
        return _refresh(client, force)


async def _sync_failed(error: Exception) -> None:
    """版本检查连败才提醒，重建失败立即提醒，同一轮只私聊一次。"""
    _failures["count"] += 1
    if _failures["alerted"] or (not _failures["building"] and _failures["count"] < ALERT_AFTER):
        return
    message = ALERT.format(reason=type(error).__name__, minutes=SYNC_MINUTES)
    _failures["alerted"] = await tell_superusers(message, WHO)


async def sync(force: bool = False) -> str:
    async with _sync_lock:
        _failures["building"] = False
        try:
            message = await asyncio.to_thread(_download, force)
        except Exception as e:
            logger.warning(f"Arknights wiki sync failed: {type(e).__name__}")
            await _sync_failed(e)
            message = FAILED.format(reason=type(e).__name__)
        else:
            _failures.update(count=0, alerted=False, building=False)
        pending = _failures.get("pending")
        if pending and await tell_superusers("\n".join(dict.fromkeys(pending)), WHO):
            pending.clear()
        return message


async def collect(char: Character, answer: dict) -> None:
    await asyncio.to_thread(members.save, ROSTERS, char.id, answer.get("chars") or [], time.time())


status.ARK_READERS.append(collect)


async def forget(roles: set[int]) -> None:
    """主库提交后清除快照，立即刷新资料卡上的汇总。"""
    if roles:
        await asyncio.to_thread(members.forget, ROSTERS, roles)
        await aggregate()


def _aggregate(alive: set[int], cutoff: float) -> None:
    current = index()
    stats = members.summarize(ROSTERS, alive, cutoff, current["operators"] if current else {})
    if current:
        write_json(STATS, stats, separators=(",", ":"))


@scheduler.scheduled_job("cron", hour=2, minute=10, timezone=STATS_ZONE, id="arknights_wiki_stats")
async def aggregate() -> None:
    async with _stats_lock:
        try:
            async with get_session() as session:
                cutoff = time.time()
                alive = set(await session.scalars(select(Character.id).where(Character.app_code == "arknights")))
            await asyncio.to_thread(_aggregate, alive, cutoff)
        except Exception as e:
            logger.warning(f"Arknights wiki aggregation failed: {type(e).__name__}")


@scheduler.scheduled_job("interval", minutes=SYNC_MINUTES, id="arknights_wiki_sync")
async def scheduled_sync() -> None:
    await sync()
    if not STATS.exists():
        await aggregate()


async def _first_look() -> None:
    current = await asyncio.to_thread(_warmup) if INDEX_FILE.exists() else None
    if not current or current.get("schema") != data.SCHEMA:
        await scheduled_sync()
    elif not STATS.exists():
        await aggregate()


@on_start
def startup() -> None:
    in_background(_first_look(), "Arknights wiki: the first check")


async def _download_image(client: httpx.AsyncClient, asset: str, path: Path) -> None:
    """同一张图可能有多个请求同时下载，各用自己的临时文件。"""
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        async with _image_slots, asyncio.timeout(IMAGE_SECONDS):
            response = await client.get(ASSETS + asset)
        response.raise_for_status()
        if not response.content.startswith(b"\x89PNG"):
            raise ValueError
        tmp = path.with_name(f"{path.name}.{time.monotonic_ns()}.part")
        tmp.write_bytes(response.content)
        tmp.replace(path)
    except Exception as e:
        logger.warning(f"Arknights wiki image unavailable: {type(e).__name__}")


async def _cached_image(client: httpx.AsyncClient, asset: str) -> str:
    """有旧图就立即用，刷新失败也不能让后面的资料卡反复等图源。"""
    if not re.fullmatch(r"[\w-]+/[\w.\[\]-]+\.png", asset):
        return ""
    path = IMAGE_DIR / asset
    try:
        age = time.time() - path.stat().st_mtime
    except FileNotFoundError:
        await _download_image(client, asset, path)
        return path.as_uri() if path.is_file() else ""
    except OSError as e:
        logger.warning(f"Arknights wiki image unavailable: {type(e).__name__}")
        return ""
    if age >= MAX_AGE and time.monotonic() >= _renew_after.get(path, 0):
        _renew_after[path] = time.monotonic() + IMAGE_RETRY
        in_background(_download_image(client, asset, path), "Arknights wiki: refresh image")
    return path.as_uri()


async def images(op: dict) -> dict[str, str]:
    global _image_client
    assets = {"avatar": AVATAR.format(**op), "job": PROFESSION.format(**op)}
    assets.update({s["id"]: SKILL.format(**s) for s in op["skills"]})
    # 图源的文件名一律小写，数据表里个别模组（dec-X、WAH-Y）写成了大小写混排。
    assets.update({m["id"]: MODULE.format(icon=m["icon"].lower()) for m in op["modules"]})
    if _image_client is None:
        _image_client = httpx.AsyncClient(verify=SSL_CONTEXT, timeout=IMAGE_TIMEOUT, follow_redirects=True)
    unique = dict.fromkeys(assets.values())
    paths = await asyncio.gather(*(_cached_image(_image_client, asset) for asset in unique))
    sources = dict(zip(unique, paths))
    return {key: sources[asset] for key, asset in assets.items()}


@on_stop
async def _close_images() -> None:
    global _image_client
    if _image_client is not None:
        await _image_client.aclose()
        _image_client = None
