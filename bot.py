import asyncio
import faulthandler
import fcntl
import gc
import os
import signal
import socket
import time
from collections.abc import Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

import nonebot
import uvloop
from loguru import logger
from nonebot.adapters.onebot.v11 import Adapter as OneBotV11Adapter

from plugins.shared import share_default_ssl
from priestess import app, under_nonebot

faulthandler.enable()  # 卡死被 systemd 结束时，先把各线程停在哪一行写进日志

nonebot.init(
    driver="~httpx+~websockets",  # 只往外连，不开端口。在这里定下，.env 里写着别的 DRIVER 也不用管
    localstore_use_cwd=True,
    alembic_startup_check=True,
)
share_default_ssl()  # 先于适配器和插件：不传 verify 的 httpx 客户端共用一份证书配置

driver = nonebot.get_driver()
# 年轻代每 5 万次净分配才回收一次：处理消息时的临时对象来不及晋升进老年代，第 2 代全量回收少得多。
# 按 CPython 3.12 的分代回收器标定，换解释器版本要重测。.env 里写 GC_TUNING=false 就用回默认阈值、不冻结（计时照记）。
GC_TUNING = str(getattr(driver.config, "gc_tuning", True)).lower() not in ("false", "0", "no", "off")
if GC_TUNING:
    gc.set_threshold(50_000, 20, 10)
# 桥接把平台来的事转成 OneBot V11 事件，还没搬到 priestess 的插件按它写。
driver.register_adapter(OneBotV11Adapter)

GC_FREEZE_DELAY = 180  # 启动后多少秒冻结现有对象：启动任务和第一批缓存到那时都已装好
GC_REPORT_EVERY = 3600


@dataclass(slots=True)
class FullGcStats:
    """一段时间里第 2 代全量回收的次数和耗时（秒）。"""

    count: int = 0
    seconds: float = 0.0
    longest: float = 0.0


_full_gc = FullGcStats()
_full_gc_started = 0.0
_background: set[asyncio.Task] = set()


def _time_full_gc(phase: str, info: dict) -> None:
    """gc.callbacks 钩子：只给全量回收计时，出错也不影响回收。"""
    global _full_gc_started
    try:
        if info["generation"] != 2:
            return
        if phase == "start":
            _full_gc_started = time.perf_counter()
            return
        took = time.perf_counter() - _full_gc_started
        _full_gc.count += 1
        _full_gc.seconds += took
        _full_gc.longest = max(_full_gc.longest, took)
    except Exception:
        pass


gc.callbacks.append(_time_full_gc)


def _freeze_startup_heap() -> None:
    """先回收一次再冻结：现有对象移进永久代，之后的全量回收不再扫它们。"""
    started = time.perf_counter()
    gc.collect()
    gc.freeze()
    took = time.perf_counter() - started
    logger.info(f"GC: froze {gc.get_freeze_count()} startup objects (the collection before took {took:.2f} s)")


def _young_collections() -> tuple[int, int]:
    """第 0、1 代至今各自的回收次数。"""
    stats = gc.get_stats()
    return stats[0]["collections"], stats[1]["collections"]


def _rss_mb() -> str:
    """当前常驻内存（MB），读不到记 ?。"""
    try:
        pages = int(Path("/proc/self/statm").read_text().split()[1])
        return str(pages * os.sysconf("SC_PAGE_SIZE") >> 20)
    except Exception:
        return "?"


async def _watch_gc() -> None:
    """启动稳定后冻结启动时的对象，之后每小时记一行各代回收的次数、全量回收的耗时和当时的内存。"""
    global _full_gc
    await asyncio.sleep(GC_FREEZE_DELAY)
    try:
        if GC_TUNING:
            _freeze_startup_heap()
    except Exception as e:
        logger.warning(f"GC: startup objects not frozen ({type(e).__name__})")
    _full_gc, young = FullGcStats(), _young_collections()
    while True:
        await asyncio.sleep(GC_REPORT_EVERY)
        hour, _full_gc = _full_gc, FullGcStats()
        now = _young_collections()
        logger.info(f"GC: {hour.count} full collections in the last hour, {hour.seconds:.1f} s in total, "
                    f"longest {hour.longest:.2f} s; {now[0] - young[0]} gen-0 and {now[1] - young[1]} gen-1 "
                    f"collections; RSS {_rss_mb()} MB")
        young = now


async def _report_alive(every: float) -> None:
    """定期告诉 systemd 事件循环还在转。服务单元的 WatchdogSec 时间内一次都没收到，systemd 就当机器人卡死，结束并重启它。"""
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


def _in_background(job: Coroutine[None, None, None]) -> None:
    task = asyncio.get_running_loop().create_task(job)
    _background.add(task)
    task.add_done_callback(_background.discard)


@driver.on_startup
async def _start_gc_watch() -> None:
    _in_background(_watch_gc())


@driver.on_startup
async def _start_watchdog() -> None:
    if limit := int(os.environ.get("WATCHDOG_USEC", 0)) / 1_000_000:  # 没有设 WatchdogSec 时 systemd 不给这个变量
        _in_background(_report_alive(limit / 5))
        logger.info(f"Watchdog: systemd restarts the bot if it stops answering for {limit:.0f} s")


def load_required_plugin(module_name: str) -> None:
    if nonebot.load_plugin(module_name) is None:
        raise RuntimeError(f"Required plugin failed to load: {module_name}")


load_required_plugin("plugins.log_privacy")
load_required_plugin("plugins.sqlite_foreign_keys")
under_nonebot.take_part()  # 搬到 priestess 的插件从这里开始登记
# 排在定时任务和别的插件前面：它启动时先给按号码记人的旧文件补上成员编号，它们才能开始读
load_required_plugin("plugins.members")
load_required_plugin("plugins.command_tolerance")
load_required_plugin("plugins.official_bridge")
load_required_plugin("plugins.group_check")
load_required_plugin("plugins.browser")
load_required_plugin("plugins.skland")
load_required_plugin("plugins.endfield_wiki")
load_required_plugin("plugins.arknights_wiki")
load_required_plugin("plugins.skland_ef_pools")
load_required_plugin("plugins.skland_resource_resilience")
load_required_plugin("plugins.skland_ark_assets")
load_required_plugin("plugins.skland_ef_theme")
load_required_plugin("plugins.skland_auto_gacha")
load_required_plugin("plugins.skland_ark_gacha")
load_required_plugin("plugins.skland_bind_sign")
load_required_plugin("plugins.skl_help")
load_required_plugin("plugins.friend_welcome")
load_required_plugin("plugins.skland_gacha_rank")
load_required_plugin("plugins.endfield_roster")
load_required_plugin("plugins.arknights_roster")
load_required_plugin("plugins.arknights_recruit")
load_required_plugin("plugins.arknights_garrison")
load_required_plugin("plugins.skland_sanity")
load_required_plugin("plugins.endfield_guide")
load_required_plugin("plugins.weekly_report")
load_required_plugin("plugins.game_calendar")
load_required_plugin("plugins.bans")
load_required_plugin("plugins.skland_health")
load_required_plugin("plugins.heybox_import")

# 只保存在本机的插件：local_plugins/ 下的每个包（这个文件夹不在仓库里）。
for _local in sorted(Path(__file__).with_name("local_plugins").glob("*/__init__.py")):
    load_required_plugin(f"local_plugins.{_local.parent.name}")


STARTUP_FAILED = 3  # 退出码：不是 0，systemd 才会再启动一次


def _only_copy() -> None:
    """同一个文件夹里只能开一个：开了两个的话，签到、同步、推送都会来两遍。锁的是文件夹本身，进程一没就放开，不留文件。"""
    try:
        fcntl.flock(os.open(Path(__file__).parent, os.O_RDONLY), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        logger.error("Another copy of the bot is running in this folder. Exiting.")
        os._exit(STARTUP_FAILED)


async def _serve() -> NoReturn:
    """跑完启动钩子，等到 systemd 的 SIGTERM（终端里是 Ctrl+C），跑完停机钩子，马上退出。

    不用 nonebot.run()：启动失败时它以 0 退出，systemd 就不会再启动；启动途中收到信号，它不跑停机钩子；
    停机后它还要等每个后台线程做完手上的事，一个慢的下载就能拖几分钟。
    """
    stop = asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    driver.on_startup(app.start)  # 最后一个登记：数据库检查过了才轮到插件的准备，它们都做好了才连平台
    try:
        await driver._lifespan.startup()
    except BaseException:  # 连 SystemExit、被取消也算：以 0 退出的话 systemd 不会再启动
        logger.exception("Application startup failed. Exiting.")
        os._exit(STARTUP_FAILED)
    logger.info("Application startup complete.")
    await stop.wait()
    logger.info("Shutting down")
    driver.on_shutdown(app.stop)  # 后登记的先跑，桥接连上以后还会登记，所以到这时才登记：插件收尾时和平台还连着
    try:
        await driver._lifespan.shutdown()
        logger.info("Application shutdown complete.")
    except BaseException:
        logger.exception("Application shutdown failed. Exiting.")
    os._exit(0)


if __name__ == "__main__":
    _only_copy()
    asyncio.run(_serve(), loop_factory=uvloop.new_event_loop)
