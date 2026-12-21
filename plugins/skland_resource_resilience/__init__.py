"""Skland 资源数据的四处补丁：GitHub 文件列表请求的重试和缓存；启动时不等网络检查；不抓终末地图标表；图片资源自动补缺。

文件列表：上游下载图片资源时，每个资源路径都要拉一次完整的递归 GitHub 目录树（好几 MB），
用的是 httpx 默认的 5 秒超时、没有重试，所以偶尔会报 ``获取文件列表失败: ReadTimeout``。
这里给 ``GameResourceDownloader.fetch_file_list`` 套上更长的超时、最多三次尝试，
以及按 URL 和已确认版本的短时目录索引，免得每个路径都把同一份列表重新下载一遍。

启动：上游的启动钩子依次检查方舟数据和终末地卡池表，全部做完前机器人连不上 QQ，而结果几乎总是
“已是最新”。这里只换掉启动钩子里的那次调用：先只读这两项在磁盘上的缓存，等启动完成（ready）后
再在后台跑同一个检查。缓存缺文件或读不出来（全新部署）时，这次启动照旧先等网络检查。
每日更新和 /资源更新 用的是上游各自的引用，不受影响。

图标表：上游检查的第三项要抓终末地官网（时常连不上），得到的图标表只有上游自己的抽卡模板用，
我们的抽卡页用的是 AKEData 的图。所以这一步换成空操作，启动、每日更新和 /资源更新 都不再抓官网。

图片：启动完成后只比版本号（一个很小的请求），版本变了才下载；每天清晨那次还按目录树补缺，
版本没变也能补回丢失和零字节的文件。手动更新单独导入了下载函数，两个入口都要替换才能共用下载限额。

上游挪了模块、版本或源码哈希对不上时，对应的补丁跳过并给出警告，不会卡住启动。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable, Iterator
from contextlib import ExitStack, asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from types import ModuleType
from typing import Any, BinaryIO, Literal

from httpx import AsyncClient, HTTPError, Response, Timeout
from nonebot import get_driver, logger, require
from nonebot.exception import MatcherException
from nonebot.plugin import PluginMetadata
from pydantic import BaseModel, ValidationError

from plugins import ark_images

require("nonebot_plugin_apscheduler")
require("nonebot_plugin_skland")

from nonebot_plugin_apscheduler import scheduler  # noqa: E402

try:
    from nonebot_plugin_skland import data_source as skland_data
    from nonebot_plugin_skland import download as skland_download
    from nonebot_plugin_skland import hook as skland_hook
    from nonebot_plugin_skland.commands import sync as skland_sync
    from nonebot_plugin_skland.config import GACHA_DATA_PATH
    from nonebot_plugin_skland.download import DownloadResult, File, GameResourceDownloader
    from nonebot_plugin_skland.exception import RequestException, ResourceUpdateInProgress
    from nonebot_plugin_skland.services import resources as skland_resources
    from nonebot_plugin_skland.utils.files import atomic_write
except ImportError as e:  # 上游挪了模块：两处补丁都跳过，不让启动失败
    _import_error: ImportError | None = e
else:
    _import_error = None

__plugin_meta__ = PluginMetadata(
    name="Skland resource resilience",
    description="Skland GitHub 文件列表加长超时、重试和缓存；启动时先用本地数据，网络检查在启动完成后进行；不抓终末地图标表；图片资源自动补缺。",
    usage="无指令，自动生效。",
    type="application",
)

FILE_LIST_FAILED = "获取文件列表失败"
_EXPECTED_VERSION = "0.7.4"
_EXPECTED_SHA256 = {
    "nonebot_plugin_skland.commands.sync": "c6092cfe8d8adbf7fc570673faa0a9ab3b88b25481fb08facdca173a203e08d8",
    "nonebot_plugin_skland.download": "d80bdb4a8fe9b26259b93817296d7be7508207b2d13aa8058e7f776590e0be74",
    "nonebot_plugin_skland.hook": "1e1bcd23252c90f8b215d088c4fde0b44bde7fe6f5daca06f00be3e51b5cb703",
    "nonebot_plugin_skland.services.resources": "fee7449a65c426d63b91506964293102d9d68649dffefc256603977486a0dca7",
    "nonebot_plugin_skland.data_source": "9f276d0df70e504d7422959e54297fb2772a991b568628315420672cd01ab637",
}
_TIMEOUT = Timeout(60.0, connect=15.0)
_ATTEMPTS = 3
_BACKOFF_SECONDS = (3, 10)
_CACHE_TTL_SECONDS = 600
_IMAGE_TIMEOUT = Timeout(300.0, connect=30.0, read=60.0, write=30.0, pool=10.0)
_CHUNK_BYTES = 64 * 1024
_MAX_FILES = 512
_MAX_BYTES = 256 * 1024 * 1024
_ROUND_SECONDS = 600
_round_lock = asyncio.Lock()
# 覆盖更新不能靠文件是否存在来续传；只保留当前版本尚未完成的一轮。
_overwritten: dict[tuple[Path, str], set[Path]] = {}


class _TreeEntry(BaseModel):
    type: str
    path: str


class _ResourceTree(BaseModel):
    truncated: Literal[False] = False
    tree: list[_TreeEntry]


_tree_cache: dict[str, tuple[float, str | None, dict[str, list[str]]]] = {}
_tree_locks: dict[str, asyncio.Lock] = {}

_CACHE_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError)  # 和上游读缓存时接的一样
_on_ready = getattr(getattr(get_driver(), "_lifespan", None), "on_ready", None)  # driver 没有公开的 on_ready
_pending: dict[str, bool] | None = None  # None 表示没有任务，空字典表示只补图片
_tasks: set[asyncio.Task] = set()
_images = asyncio.Lock()


def _upstream_matches(patch: str, *modules: ModuleType) -> bool:
    installed = version("nonebot-plugin-skland")
    if installed != _EXPECTED_VERSION:
        logger.warning(f"Skland {installed} is not {_EXPECTED_VERSION}; {patch} patch skipped")
        return False
    for module in modules:
        path = Path(module.__file__)
        if hashlib.sha256(path.read_bytes()).hexdigest() != _EXPECTED_SHA256[module.__name__]:
            logger.warning(f"Skland {path.name} hash changed; {patch} patch skipped")
            return False
    return True


def _index_tree(content: bytes, routes: set[str] | None) -> dict[str, list[str]]:
    """只保留文件路径，不在缓存里留下整棵树的模型。"""
    tree = _ResourceTree.model_validate_json(content)
    index: dict[str, list[str]] = defaultdict(list)
    for item in tree.tree:
        if item.type != "blob":
            continue
        folder, slash, _ = item.path.partition("/")
        if routes is None or (slash and folder in routes):
            index[folder].append(item.path)
    return index


async def _fetch_tree(url: str, revision: str | None = None) -> dict[str, list[str]]:
    lock = _tree_locks.setdefault(url, asyncio.Lock())
    async with lock:
        cached = _tree_cache.get(url)
        if cached and cached[1] == revision and time.monotonic() - cached[0] < _CACHE_TTL_SECONDS:
            return cached[2]

        from nonebot_plugin_skland.config import RESOURCE_ROUTES, config

        routes = set(RESOURCE_ROUTES) if revision is not None else None
        headers = {"Authorization": f"{config.github_token}"} if config.github_token else {}
        last_error: HTTPError | None = None
        async with AsyncClient(timeout=_TIMEOUT) as client:
            for attempt in range(_ATTEMPTS):
                try:
                    response = await client.get(url, headers=headers)
                    response.raise_for_status()
                    index = await asyncio.to_thread(_index_tree, response.content, routes)
                    _tree_cache[url] = (time.monotonic(), revision, index)
                    return index
                except ValidationError:
                    raise RequestException(FILE_LIST_FAILED) from None
                except HTTPError as e:
                    last_error = e
                    if attempt < _ATTEMPTS - 1:
                        delay = _BACKOFF_SECONDS[attempt]
                        logger.warning(
                            f"Skland file list attempt {attempt + 1}/{_ATTEMPTS} failed "
                            f"({type(e).__name__}); retrying in {delay}s"
                        )
                        await asyncio.sleep(delay)
        raise RequestException(f"{FILE_LIST_FAILED}: {type(last_error).__name__}: {last_error}")


def _scan(
    folder: Path, paths: list[str], overwritten: set[Path] | None, limit: int,
) -> tuple[dict[Path, str], int, list[Path]]:
    """只为本轮能领取的缺图保留路径，其余计数，下一轮重新核对磁盘。"""
    jobs = {}
    empty = []
    total = 0
    for remote in paths:
        path = folder / remote.rsplit("/", 1)[-1]
        try:
            if path.stat().st_size == 0:
                empty.append(path)
            elif overwritten is None or path in overwritten:
                continue
        except FileNotFoundError:
            pass
        total += 1
        if len(jobs) < limit:
            jobs[path] = remote
    return jobs, total, empty


async def _targets(
    folder: Path, paths: list[str], overwritten: set[Path] | None, limit: int,
) -> tuple[dict[Path, str], int]:
    jobs, total, empty = await asyncio.to_thread(_scan, folder, paths, overwritten, limit)
    for path in empty:
        ark_images.remove_empty(path)
    return jobs, total


async def fetch_file_list(cls: type[GameResourceDownloader], url: str, dl_url: str, route: str) -> list[File]:
    """保留上游单独列目录或单个文件的接口。"""
    from nonebot_plugin_skland.config import CACHE_DIR, RESOURCE_ROUTES

    index = await _fetch_tree(url)
    paths = index.get(route.partition("/")[0], [])
    if "." in route.split("/")[-1]:
        matches = [route] if route in paths else []
    else:
        prefix = route.rstrip("/") + "/"
        matches = [path for path in paths if path.startswith(prefix)]
    if route in RESOURCE_ROUTES:
        await _targets(CACHE_DIR / route, matches, None, 0)
    return [File(name=path.rsplit("/", 1)[-1], download_url=dl_url + path) for path in matches]


@asynccontextmanager
async def _open_image(path: Path) -> AsyncIterator[BinaryIO]:
    """沿用上游的原子发布逻辑，打开临时文件时被取消也要清理。"""
    stack = ExitStack()
    try:
        yield await ark_images.file_io(stack.enter_context, atomic_write(path))
    except BaseException:
        await ark_images.file_io(stack.__exit__, *sys.exc_info())
        raise
    else:
        await ark_images.file_io(stack.close)


class _ImageRound:
    """三个目录共用限额，未完成的文件也计入失败数，不能提前写版本。"""

    def __init__(self, update: bool) -> None:
        self.client: AsyncClient
        self.update = update
        self.remaining = _MAX_BYTES
        self.total = 0
        self.completed: set[Path] = set()
        self.exhausted = False
        self.last_error: str | None = None

    def jobs(self, targets: dict[Path, str]) -> Iterator[tuple[Path, str]]:
        for path, remote in targets.items():
            if self.exhausted or self.remaining <= 0:
                break
            file = File(name=path.name, download_url=_RAW_URL + remote)
            yield path, file.download_url

    async def fetch(self, path: Path, url: str) -> bool:
        if self.exhausted or self.remaining <= 0:
            return False
        try:
            async with self.client.stream("GET", url) as response:
                response.raise_for_status()
                size = 0 if response.headers.get("Content-Encoding") else int(response.headers.get("Content-Length", 0))
                if size > self.remaining:
                    self.exhausted = True
                    return False
                # 先为已知长度预留整张图的额度，避免并发的大图各下一半就都得放弃。
                if size < 0:
                    raise ValueError
                self.remaining -= size
                await self.save(path, response, size)
            return True
        except (HTTPError, OSError, ValueError) as e:
            self.last_error = type(e).__name__
            return False

    async def save(self, path: Path, response: Response, size: int) -> None:
        written = 0
        async with _open_image(path) as output:
            async for chunk in response.aiter_bytes(_CHUNK_BYTES):
                written += len(chunk)
                if not size:
                    # 代理可能省掉长度或压缩内容，按解码后的实际数据扣减。
                    if len(chunk) > self.remaining:
                        self.remaining = 0
                        raise ValueError
                    self.remaining -= len(chunk)
                elif written > size:
                    raise ValueError
                await ark_images.file_io(output.write, chunk)
            if not written or (size and written != size):
                raise ValueError

    async def run(self, force: bool) -> DownloadResult:
        from nonebot_plugin_skland.config import CACHE_DIR, RESOURCE_ROUTES

        revision = await GameResourceDownloader.get_version()
        version_file = CACHE_DIR / "version"
        if not force and version_file.exists() and version_file.read_text(encoding="utf-8") == revision:
            return DownloadResult(version=None, success_count=0, failed_count=0)

        index = await _fetch_tree(_TREE_URL, revision)
        key = CACHE_DIR, revision
        if key not in _overwritten:
            _overwritten.clear()
        overwritten = _overwritten.setdefault(key, set()) if self.update else None
        targets = {}
        for route in RESOURCE_ROUTES:
            limit = _MAX_FILES - len(targets)
            jobs, count = await _targets(CACHE_DIR / route, index.get(route, []), overwritten, limit)
            targets.update(jobs)
            self.total += count
        if targets:
            try:
                async with AsyncClient(timeout=_IMAGE_TIMEOUT) as self.client:
                    await ark_images.run(self.jobs(targets), self.fetch, len(targets),
                                         update=self.update, completed=self.completed)
            finally:
                if overwritten is not None:
                    overwritten.update(self.completed)
        success = len(self.completed)
        failed = self.total - success
        if failed:
            logger.warning(f"Skland image round incomplete: {success}/{self.total}, last error: {self.last_error}")
        else:
            await ark_images.file_io(GameResourceDownloader.update_version_file, revision)
            if self.update:
                _overwritten.clear()
        return DownloadResult(version=None if failed else revision, success_count=success, failed_count=failed)


async def download_img_resource(force: bool, update: bool) -> DownloadResult:
    batch = _ImageRound(update)
    try:
        async with asyncio.timeout(_ROUND_SECONDS):
            async with _round_lock:
                return await batch.run(force)
    except TimeoutError:
        logger.warning(f"Skland image round timed out after {_ROUND_SECONDS}s")
        success = len(batch.completed)
        return DownloadResult(version=None, success_count=success, failed_count=max(1, batch.total - success))


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


async def _skip_item_icons(pools: Iterable[object], *, force: bool = False) -> bool:
    """顶替上游的图标表更新：不抓官网，按“没有变化”回答。"""
    return False


def _load_local_data() -> None:
    """把两项检查在磁盘上的缓存读进内存；缺文件或读不出来时抛异常，内存里什么都不改。"""
    ark, pools = skland_data.gacha_table_data, skland_data.ef_gacha_pool_data
    pool_table = pools._parse(_read_json(pools._file_path))
    data_version = ark.version_file.read_text(encoding="utf-8").strip()
    if not data_version:
        raise ValueError("empty Arknights data version")
    metadata = ark._load_operator_metadata()
    if metadata is None:
        raise FileNotFoundError("operator metadata")
    tables = ark._load_operator_tables()
    tables["gacha_table.json"] = _read_json(GACHA_DATA_PATH / "gacha_table.json")
    state = ark._parse_tables(tables, metadata)

    ark.character_table, ark.gacha_table, ark.operator_catalog = state
    ark.version, ark._metadata_snapshot = data_version, metadata
    ark._load_gacha_details()  # 卡池详情上游本来就可有可无：有缓存就用，没有等后台检查去取
    pools.pool_table = pool_table


async def _startup_update(*, force: bool = False, refresh_metadata: bool = True) -> skland_resources.ResourceUpdateResult:
    """启动钩子里的 update_data_resources：缓存齐全就只读缓存，网络检查推迟到启动完成后。"""
    global _pending
    try:
        _load_local_data()
    except _CACHE_ERRORS as e:
        _pending = {}
        logger.info(f"Skland local data incomplete ({type(e).__name__}); checking resources before startup")
        return await skland_resources.update_data_resources(force=force, refresh_metadata=refresh_metadata)
    _pending = {"force": force, "refresh_metadata": refresh_metadata}
    logger.info("Skland data loaded from local cache; resource check runs after startup")
    return skland_resources.ResourceUpdateResult(messages=(), failed=False)


async def _defer_images(force: bool, update: bool) -> None:
    """上游启动钩子开启图片检查时，统一交给启动完成后的任务。"""


async def _check(**options: bool) -> None:
    try:
        await skland_resources.update_data_resources(**options)
    except ResourceUpdateInProgress:
        logger.info("Skland startup resource check skipped: an update is already running")
    except MatcherException:
        raise
    except Exception as e:  # 后台任务的异常没人接：记下来
        logger.warning(f"Skland startup resource check failed: {type(e).__name__}")
    await check_images()


async def check_images(repair: bool = False) -> None:
    """repair：版本没变也按目录树补缺（上游的 force）；已有的图片两种情况都不重下。"""
    if _images.locked():
        return
    async with _images:
        try:
            await skland_download.download_img_resource(force=repair, update=False)
        except MatcherException:
            raise
        except Exception as e:  # 后台任务和定时任务的异常没人接
            logger.warning(f"Skland image resource check failed: {type(e).__name__}")


async def _check_after_startup() -> None:
    """启动完成后把推迟的检查放到后台跑一次。"""
    global _pending
    if _pending is None:
        return
    options, _pending = _pending, None
    task = asyncio.get_running_loop().create_task(_check(**options) if options else check_images())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def _install() -> None:
    """上游模块、版本和源码哈希都对得上的补丁才装上，其余跳过并警告。"""
    global _RAW_URL, _TREE_URL
    if _import_error is not None:
        logger.warning(f"Skland modules changed ({_import_error}); resource patches skipped")
        return
    images_supported = _upstream_matches("resource list", skland_download, skland_sync)
    if images_supported:
        repo = dict(owner="yuanyan3060", repo="ArknightsGameResource", branch="main")
        _RAW_URL = GameResourceDownloader.RAW_BASE_URL.format(**repo)
        _TREE_URL = GameResourceDownloader.BASE_URL.format(**repo)
        GameResourceDownloader.fetch_file_list = classmethod(fetch_file_list)
        skland_download.download_img_resource = skland_sync.download_img_resource = download_img_resource
        scheduler.add_job(check_images, "cron", kwargs={"repair": True}, hour=4, minute=40, timezone="Asia/Shanghai",
                          id="skland_image_resources", misfire_grace_time=3600, replace_existing=True)
        logger.info("Skland resource list resilience patch active")
    if _on_ready is None:
        logger.warning("NoneBot driver has no ready hook; Skland startup resource patch skipped")
    elif _upstream_matches("startup resource", skland_hook, skland_resources, skland_data):
        skland_data.ef_item_icon_data.load = _skip_item_icons
        skland_hook.update_data_resources = _startup_update
        if images_supported:
            skland_hook.download_img_resource = _defer_images
        _on_ready(_check_after_startup)
        logger.info("Skland startup resource patch active")


_install()
