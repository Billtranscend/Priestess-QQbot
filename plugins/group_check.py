"""向平台核对我记着的群和好友：叫什么，还在不在，开没开主动发言。平台不主动说群名和昵称，也不说群解散了。

每天北京时间 23:50 查一遍，赶在零点的签到之前；所有者发 /群检查 马上查。新进的群（连同开没开主动发言）、新加的好友当场问一次。
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from datetime import datetime
from datetime import time as time_of_day

from priestess import answer, bot, command, logger, on_event
from priestess.app import in_background, on_start, scheduler
from priestess.qq.api import Chat, PlatformError, Refused
from priestess.qq.events import Befriended, Invited

START = "开始检查 {count} 个群。"
DONE = "检查完成："
OUTCOMES = {"named": "取到群名", "gone": "已解散或机器人已不在，已清除", "failed": "查询失败（下次再查）"}

GONE = {11_255, 40_184_001}  # 平台的错误码：没有这个群（解散了，或者我不在里面）；不是好友
PACE = 0.1  # 秒：两次询问至少隔这么久。平台每秒最多让问 30 次
AT_ONCE = 5  # 一次查出来不见的群多于这么多、又超过四分之一，多半是平台答错了：一个都不清
UNANSWERED_IN_A_ROW = 3  # 问开关接连这么多次问不到，多半是问得太快：下次再问，平台对反复被拒的会罚
JOINED_FOR = 5  # 秒：刚进的群等这么久再问
AFTER_START = 120  # 秒：启动后等这么久再补问，先让别的忙完
OVERDUE = 20 * 3600  # 秒：上次查完过了这么久，启动后就补查一次
CHECK_AT = time_of_day(23, 50)  # 北京时间
TONIGHT = time_of_day(18)  # 从这时起到 CHECK_AT 不补，等当晚那一次
CHECKED = "groups_checked_at"

_next_turn = 0.0  # 下一次询问不早于这时（time.monotonic）


# ── 问一个 ─────────────────────────────────────────────────────

async def _ask_name(chat: Chat) -> str:
    """问平台叫什么，记下来：named；平台说没有的是 gone。"""
    global _next_turn
    now = time.monotonic()
    turn = max(now, _next_turn)
    _next_turn = turn + PACE  # 先占下这一格：同时来问的各等各的
    await asyncio.sleep(turn - now)
    try:
        info = await bot.platform.info(chat)
    except Refused as e:
        if e.code in GONE:
            return "gone"
        raise
    name = str(info.get("group_name" if chat.kind == "group" else "username") or "").strip()
    if name and chat.kind == "group":
        bot.people.note_group(chat.id, name=name)
    elif name:
        bot.people.touch_person(chat.id, name)
    return "named"


async def _tried(chat: Chat) -> str:
    try:
        return await _ask_name(chat)
    except PlatformError as e:
        logger.info(f"Group check: {chat} not read ({e})")
    except Exception as e:  # 一个群查不成，别的还要查
        logger.warning(f"Group check: {chat} not read ({type(e).__name__})")
    return "failed"


@on_event(Invited)
async def _(invited: Invited) -> None:
    chat = invited.ticket.chat
    await asyncio.sleep(JOINED_FOR)
    if await _tried(chat) == "gone":
        bot.inbox.gone(chat)
    else:
        await bot.switch.ask(chat)  # 新群多半没开主动发言：现在就记下，不等第一条推送去碰


@on_event(Befriended)
async def _(befriended: Befriended) -> None:
    await _tried(befriended.ticket.chat)


# ── 全部 ──────────────────────────────────────────────────────

async def check_groups() -> Counter[str]:
    """查完全部再清，清掉就找不回来。"""
    found: Counter[str] = Counter()
    gone: list[Chat] = []
    groups = bot.people.groups()
    for group in groups:
        chat = Chat("group", group.id)
        if (outcome := await _tried(chat)) == "gone":
            gone.append(chat)
        else:
            found[outcome] += 1
    if len(gone) > AT_ONCE and len(gone) * 4 > len(groups):
        logger.error(f"Group check: {len(gone)} of {len(groups)} groups reported as gone at once: none removed")
        found["failed"] += len(gone)
    else:
        for chat in gone:
            bot.inbox.gone(chat)
            found["gone"] += 1
    bot.people.set_meta(CHECKED, str(time.time()))
    logger.info(f"Group check: {dict(found)}")
    return found


async def ask_closed() -> None:
    """关着主动发言的群，再问一次开没开：群主打开的时候我可能正在重启，没听到。"""
    unanswered = 0
    for group in bot.people.groups():
        if group.muted:
            unanswered = 0 if await bot.switch.ask(Chat("group", group.id)) is not None else unanswered + 1
            if unanswered == UNANSWERED_IN_A_ROW:
                return
            await asyncio.sleep(PACE)


async def _name_friends() -> None:
    """加好友时没问到昵称的，补问。"""
    if nameless := [Chat("private", friend) for friend in bot.people.nameless_friends()]:
        logger.info(f"Group check: friends without a name: {dict(Counter([await _tried(chat) for chat in nameless]))}")


@scheduler.scheduled_job("cron", hour=CHECK_AT.hour, minute=CHECK_AT.minute, id="group_check", misfire_grace_time=3600)
async def _every_day() -> None:
    await check_groups()
    await ask_closed()
    await _name_friends()


@on_start
async def _start() -> None:
    in_background(_catch_up(), "Group check after the start")


async def _catch_up() -> None:
    """昨晚那次检查我不在的，补上。"""
    await asyncio.sleep(AFTER_START)
    overdue = time.time() - float(bot.people.meta(CHECKED) or 0) > OVERDUE
    if overdue and not TONIGHT <= datetime.now(scheduler.timezone).time() < CHECK_AT:
        await _every_day()


@command("群检查", owners_only=True)
async def check_now() -> None:
    await answer(START.format(count=len(bot.people.groups())))
    found = await check_groups()
    await answer(DONE + "，".join(f"{OUTCOMES[outcome]} {n} 个" for outcome, n in found.items()))
    await ask_closed()
