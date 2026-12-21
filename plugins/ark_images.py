"""方舟图片共用下载名额，按最终缓存路径合并请求。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from stat import S_ISREG
from typing import TypeVar

import httpx

WORKERS = 8
# 所有入口合计至多一组在下载、一组等名额，满时各批次暂停从清单取下一项。
_capacity = asyncio.Semaphore(2 * WORKERS)
_slots = asyncio.Semaphore(WORKERS)
_pending: dict[Path, tuple[str, asyncio.Future[bool | None]]] = {}
Fetch = Callable[[Path, str], Awaitable[bool]]
T = TypeVar("T")


def cached(path: Path) -> bool:
    try:
        info = path.stat()
        return info.st_size > 0 and S_ISREG(info.st_mode)
    except FileNotFoundError:
        return False


def remove_empty(path: Path) -> None:
    # 线程扫描期间另一个入口可能已经发布了新文件，回到事件循环再确认一次。
    if path not in _pending:
        try:
            if path.stat().st_size == 0:
                path.unlink()
        except FileNotFoundError:
            pass


async def _one(path: Path, url: str, fetch: Fetch, update: bool) -> bool:
    while current := _pending.get(path):
        source, done = current
        # 等待者超时不能取消别人的下载。覆盖更新仍须拿到指定来源的内容。
        success = await asyncio.shield(done)
        if success is not None and (source == url or (success and not update)):
            return success

    done = asyncio.get_running_loop().create_future()
    _pending[path] = url, done
    success = None  # 领取者被取消时，等待者可以接手
    try:
        async with _slots:
            if not update and cached(path):
                success = True
            else:
                success = await fetch(path, url)
            return success
    finally:
        del _pending[path]
        done.set_result(success)


async def run(
    jobs: Iterable[tuple[Path, str]], fetch: Fetch, workers: int, *, update: bool = False,
    completed: set[Path] | None = None,
) -> int:
    """各批次按需取下一张，排队时不为整份清单创建协程或占用连接。"""
    queue = iter(jobs)
    count = 0

    async def worker() -> None:
        nonlocal count
        while True:
            async with _capacity:
                job = next(queue, None)
                if job is None:
                    return
                path, url = job
                if await _one(path, url, fetch, update):
                    count += 1
                    if completed is not None:
                        completed.add(path)

    try:
        async with asyncio.TaskGroup() as group:
            for _ in range(min(workers, WORKERS)):
                group.create_task(worker())
    except ExceptionGroup as errors:
        # 退出客户端之前等同批任务停下，调用方仍接到原来的异常（包括 NoneBot 流程异常）。
        raise errors.exceptions[0] from None
    return count


def _save(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        try:
            tmp.write_bytes(data)
        except FileNotFoundError:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(data)
        tmp.replace(path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


async def file_io(func: Callable[..., T], *args: object) -> T:
    """线程不能随协程取消，交还路径或关闭文件前等正在进行的操作完成。"""
    work = asyncio.get_running_loop().run_in_executor(None, func, *args)
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        await work
        raise


async def fetch_png(client: httpx.AsyncClient, path: Path, url: str, max_bytes: int | None = None) -> bool:
    try:
        response = await client.get(url)
    except httpx.HTTPError:
        return False
    data = response.content
    if response.status_code != 200 or not data.startswith(b"\x89PNG") or (max_bytes is not None and len(data) > max_bytes):
        return False
    await file_io(_save, path, data)
    return True
