"""明日方舟的技能图标、头像和半身立绘：按 GitHub 上图片仓库的目录树补齐本地缺的。

版本没变就不用看；清晨那次（repair）版本没变也逐个核对，丢了的、零字节的和内容变了的都补上。一轮下载的数量和大小有上限，没补齐的
下一轮接着补，全部齐了才把版本号写下来。
"""

from __future__ import annotations

import asyncio
import hashlib
import sys
from collections import defaultdict
from collections.abc import AsyncIterator, Iterator
from contextlib import ExitStack, asynccontextmanager, contextmanager
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO, Literal
from urllib.parse import quote

from httpx import AsyncClient, HTTPError, Response
from loguru import logger
from pydantic import BaseModel

from plugins import ark_images
from plugins.skland.config import CACHE_DIR

from .download import API, RAW, fetch, one_word

FOLDERS = ("skill", "avatar", "portrait")  # 只取有页面会画的；这几个文件夹在本地和仓库里同名
VERSION_URL = f"{RAW}/refs/heads/main/version"
TREE_URL = f"{API}/git/trees/main?recursive=1"
FILE_URL = f"{RAW}/main/"
TREE_PAUSES = (3, 10)  # 目录树有好几 MB，GitHub 偶尔超时：多试一次，隔得也久一点
CHUNK_BYTES = 64 * 1024
MAX_FILES = 512
MAX_BYTES = 256 * 1024 * 1024


class _TreeEntry(BaseModel):
    type: str
    path: str
    sha: str = ""
    size: int | None = None


class _Tree(BaseModel):
    truncated: Literal[False] = False
    tree: list[_TreeEntry]


def _index_tree(content: bytes) -> dict[str, list[_TreeEntry]]:
    """文件夹 -> 其中的文件；用不到的文件夹不留。"""
    index: dict[str, list[_TreeEntry]] = defaultdict(list)
    for item in _Tree.model_validate_json(content).tree:
        folder, slash, _ = item.path.partition("/")
        if item.type == "blob" and slash and folder in FOLDERS:
            index[folder].append(item)
    return index


@lru_cache(maxsize=32768)
def _blob(path: Path, size: int, mtime: int) -> str:
    """Git 的对象编号包含文件头。文件大小和修改时间没变，不必每天把整套立绘再读一遍。"""
    digest = hashlib.sha1(f"blob {size}\0".encode(), usedforsecurity=False)
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _scan(folder: Path, paths: list[_TreeEntry], limit: int) -> tuple[dict[Path, _TreeEntry], int, list[Path]]:
    """只为本轮能领取的缺图保留路径，其余计数，下一轮重新核对磁盘。"""
    jobs = {}
    empty = []
    total = 0
    for remote in paths:
        path = folder / remote.path.rsplit("/", 1)[-1]
        try:
            info = path.stat()
            if info.st_size == 0:
                empty.append(path)
            elif remote.size in (None, info.st_size):
                if not remote.sha or _blob(path, info.st_size, info.st_mtime_ns) == remote.sha:
                    continue
        except FileNotFoundError:
            pass
        total += 1
        if len(jobs) < limit:
            jobs[path] = remote
    return jobs, total, empty


async def _targets(folder: Path, paths: list[_TreeEntry], limit: int) -> tuple[dict[Path, _TreeEntry], int]:
    jobs, total, empty = await asyncio.to_thread(_scan, folder, paths, limit)
    for path in empty:
        ark_images.remove_empty(path)
    return jobs, total


@contextmanager
def atomic_write(path: Path) -> Iterator[BinaryIO]:
    """写完整了才换上正式的文件名。同一张图同时只有一处在下载（ark_images 管着），临时文件的名字可以固定。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        with temporary.open("wb") as file:
            yield file
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


@asynccontextmanager
async def _open_image(path: Path) -> AsyncIterator[BinaryIO]:
    """打开、写和改名都在线程里做；打开临时文件时被取消也要清理。"""
    stack = ExitStack()
    try:
        yield await ark_images.file_io(stack.enter_context, atomic_write(path))
    except BaseException:
        await ark_images.file_io(stack.__exit__, *sys.exc_info())
        raise
    else:
        await ark_images.file_io(stack.close)


class Round:
    """一轮补缺：几个文件夹共用限额，没下载成的也算缺，不能提前写版本。"""

    def __init__(self, client: AsyncClient) -> None:
        self.client = client
        self.remaining = MAX_BYTES
        self.exhausted = False
        self.last_error: str | None = None
        self.targets: dict[Path, _TreeEntry] = {}

    def jobs(self) -> Iterator[tuple[Path, str]]:
        for path, remote in self.targets.items():
            if self.exhausted or self.remaining <= 0:
                break
            yield path, FILE_URL + quote(remote.path)  # 名字里有 #、+ 和空格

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
            async for chunk in response.aiter_bytes(CHUNK_BYTES):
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
            if entry := self.targets.get(path):
                if entry.size is not None and entry.size != written:
                    raise ValueError
                if entry.sha:
                    # CDN 可能还在发旧文件，核对通过才原子替换。
                    await ark_images.file_io(output.flush)
                    tmp = Path(output.name)
                    if await ark_images.file_io(_blob, tmp, written, tmp.stat().st_mtime_ns) != entry.sha:
                        raise ValueError

    async def run(self, repair: bool) -> None:
        version = await fetch(self.client, VERSION_URL, one_word)
        version_file = CACHE_DIR / "version"
        if not repair and version_file.exists() and version_file.read_text(encoding="utf-8") == version:
            return

        content = await fetch(self.client, TREE_URL, bytes, pauses=TREE_PAUSES)
        index = await asyncio.to_thread(_index_tree, content)
        targets, total, got = self.targets, 0, 0
        for folder in FOLDERS:
            jobs, count = await _targets(CACHE_DIR / folder, index.get(folder, []), MAX_FILES - len(targets))
            targets.update(jobs)
            total += count
        if targets:
            got = await ark_images.run(self.jobs(), self.fetch, len(targets), refresh=True)
        if got < total:
            logger.warning(f"Skland image round incomplete: {got}/{total}, last error: {self.last_error}")
        else:
            await ark_images.file_io(version_file.write_text, version, "utf-8")
            logger.info(f"Skland images checked: {got} fetched")
