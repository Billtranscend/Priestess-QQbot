"""启动和停止，和定时任务。

    @on_start
    async def _() -> None: ...     接收消息之前做好的准备：按登记的次序一个一个来，有一个出错就不启动。都做完了才连平台
    @on_stop
    async def _() -> None: ...     倒着来，一个出错不耽误别的；这时和平台还连着
    @scheduler.scheduled_job("cron", hour=1, minute=8, id="…")     定时任务，按北京时间；准备都做好了才开始
"""

from __future__ import annotations

import asyncio
import fcntl
import importlib
import os
import signal
from collections.abc import Awaitable, Callable, Coroutine, Iterable
from typing import NoReturn

import uvloop
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from loguru import logger

from . import blocked, bot, buttons, commands, database, log, settings, watch
from .paths import data_dir
from .qq.api import Platform
from .qq.events import OPENID_LENGTH, Message
from .qq.gateway import Gateway
from .qq.inbox import Inbox
from .qq.outbox import Outbox
from .qq.people import People
from .qq.switch import Switch

STARTUP_FAILED = 3  # 退出码：不是 0，systemd 才会再启动
GOODBYE_SECONDS = 1  # 停下时等和平台的线道完别，最多这么久

# 上一次还没做完，到点了就跳过这一次；错过了时间（机器忙、还在启动）的，15 分钟之内补做一次。停机时错过的不补
scheduler = AsyncIOScheduler(timezone="Asia/Shanghai", job_defaults={"misfire_grace_time": 900, "coalesce": True, "max_instances": 1})

Hook = Callable[[], Awaitable[None] | None]  # 普通函数也行
_starting: list[Hook] = []
_stopping: list[Hook] = []
_background: set[asyncio.Task[None]] = set()
_address: asyncio.Task[None] | None = None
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


# ── 从头到尾 ──────────────────────────────────────────────────

def run(plugins: Iterable[str]) -> NoReturn:
    """bot.py 只叫这一个：读设置，装好各部分，按次序加载插件，然后跑到 systemd 叫停。"""
    _only_copy()
    found = settings.read()
    log.set_up(found.log_level)
    watch.prepare(found.gc_tuning)
    put_together(found)
    if not found.superusers:
        commands.on_message(0)(_who_wrote)
    for plugin in plugins:
        importlib.import_module(plugin)
    asyncio.run(_serve(found.gc_tuning), loop_factory=uvloop.new_event_loop)
    raise AssertionError("_serve ends the process")


def _only_copy() -> None:
    """同一个工作目录里只能开一个：开了两个的话，签到、同步、推送都会来两遍。锁的是文件夹本身，进程一没就放开，不留文件。"""
    try:
        fcntl.flock(os.open(".", os.O_RDONLY), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        logger.error("Another copy of the bot is running in this folder. Exiting.")
        os._exit(STARTUP_FAILED)


def put_together(found: settings.Settings) -> None:
    """收和发各一份，全机器人共用。"""
    if unread := settings.unread():  # 升级数据库的命令也走这里：不说的话，它会建好一个空的库，还说一切都好
        logger.warning(f"Settings nobody reads any more: {', '.join(unread)}. See .env.example for what this version takes")
    database.use(found.sqlalchemy_database_url, **found.sqlalchemy_engine_options)
    account = found.qq_bots[0] if found.qq_bots else settings.Account(id="0", secret="")
    bot.session, bot.names = database.get_session, found.nickname
    bot.platform = Platform(account.id, account.secret, base=found.qq_api_base)
    bot.people = People(data_dir("official_bridge") / "idmap.sqlite3")
    bot.owners = _owners(found.superusers)
    bot.switch = Switch(bot.platform, bot.people)
    bot.outbox = Outbox(bot.platform, bot.switch)
    bot.inbox = Inbox(bot.people, bot.switch, bot.outbox.tickets, commands.dispatch, blocked.is_blocked)
    if found.qq_bots:
        bot.gateway = Gateway(bot.platform, account.intents, bot.inbox.arrived, _connected)
    else:
        logger.warning("QQ_BOTS is not set, there is no bot to connect")


def _owners(written: set[str]) -> frozenset[str]:
    """SUPERUSERS 里写的是 openid，写成号码的不知道是谁。"""
    known = frozenset(one for one in written if len(one) == OPENID_LENGTH)
    if wrong := len(written) - len(known):
        logger.error(f"SUPERUSERS: {wrong} of {len(written)} entries are no OpenID and count for nobody. A number does "
                     "not work, write the 32 characters of the OpenID. To learn yours, leave SUPERUSERS empty, "
                     "restart, write to the bot in private: the log shows it")
    return known


def _who_wrote(message: Message) -> None:
    """平台不给 QQ 号。第一次部署时，主人私聊我一句，就从日志里知道 SUPERUSERS 该填什么。"""
    if not message.in_group:
        logger.warning(f"SUPERUSERS is not set. The one who has just written to me in private is {message.sender.id}")


def _connected(online: bool) -> None:
    bot.online = online
    if online:
        logger.info(f"Connected to the platform as {bot.gateway.name}")
        bot.names |= {bot.gateway.name} - {""}  # 成员会手打“@昵称 /指令”


async def _serve(tuned: bool) -> NoReturn:
    """做好准备，等到 systemd 的 SIGTERM（终端里是 Ctrl+C），收好尾，马上退出：不等后台线程做完手上的事，一个慢的下载就能拖几分钟。"""
    told = asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, told.set)
    in_background(watch.collections(tuned), "Watching the garbage collector")
    if limit := watch.limit():
        in_background(watch.alive(limit / 5), "Telling systemd I am alive")
        logger.info(f"Watchdog: systemd restarts the bot if it stops answering for {limit:.0f} s")
    try:
        await start()
    except BaseException:  # 连 SystemExit、被取消也算：以 0 退出的话 systemd 不会再启动
        logger.exception("Application startup failed. Exiting.")
        os._exit(STARTUP_FAILED)
    logger.info("Application startup complete.")
    await told.wait()
    logger.info("Shutting down")
    try:
        await stop()
        logger.info("Application shutdown complete.")
    except BaseException:
        logger.exception("Application shutdown failed. Exiting.")
    os._exit(0)


async def start() -> None:
    """数据都备好了才有定时任务，才收消息。定时任务先停着，每一步都做完再放开，这中间到了点的马上补上。

    等最后再启动它的话，时间从那时算起：每晚一次的任务正好落在这几秒里，当晚就没有了。
    """
    global _address, _connection
    await database.ready()
    scheduler.start(paused=True)
    if bot.gateway is not None:  # 换 token、问网关地址要一秒多：趁别的还在准备先问好，重启时就少聋这么久
        _address = in_background(bot.gateway.find_address(), "Asking for the address of the platform")
    for hook in _starting:
        await _run(hook)
    scheduler.resume()
    if bot.gateway is not None:
        _connection = in_background(bot.gateway.run(), "The connection to the platform")
        _connection.add_done_callback(_ended_by_itself)


def _ended_by_itself(_: asyncio.Task[None]) -> None:
    """它本来一直连着。自己停了的话我就成了聋子，看着却好好的：退出，让 systemd 再启动。"""
    logger.critical("The connection to the platform is gone for good. Exiting.")
    os._exit(STARTUP_FAILED)


async def stop() -> None:
    """插件收尾时和平台还连着；断开以后才撤菜单，不会又发出新的来。认识的人最后关：关了才全写进那一个文件，备份的就是它。"""
    if scheduler.running:
        scheduler.shutdown(wait=False)
    for hook in [*reversed(_stopping), _cut, buttons.recall_open_menus, bot.platform.close, bot.people.close]:
        try:
            await _run(hook)
        except Exception as e:
            logger.opt(exception=e).error(f"Stopping: {hook.__module__} failed")


async def _cut() -> None:
    """和平台断开，等它道完别：不说一声就走的话，平台要过一阵才知道我不在了。"""
    if _connection is not None:
        _connection.remove_done_callback(_ended_by_itself)
    pending = [task for task in (_address, _connection) if task is not None and not task.done()]
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.wait(pending, timeout=GOODBYE_SECONDS)


async def _run(hook: Hook) -> None:
    if (work := hook()) is not None:
        await work
