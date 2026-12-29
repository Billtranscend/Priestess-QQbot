"""把一条通知发到我在的每个群，活动开启提醒和资料库更新通知都用它。

开着主动发言的群先发，而且一起发：同一张图只上传一次，几秒内都收到。没开的放在后面：不用问平台，记着的就算数。
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable
from itertools import batched

from priestess import bot, logger, push
from priestess.qq.content import Content
from priestess.qq.outbox import NO_UNPROMPTED, NotSent

AT_ONCE = 55  # 平台整个机器人每分钟只让发 60 条主动消息
MINUTE = 60.0  # 秒
AGAIN_AFTER = (6.0, MINUTE)  # 秒：肯定没发成的，隔这么久再试
PATIENCE = 900.0  # 秒：最多等这么久的名额
SENT = "sent"
REFUSED = "refused"  # 平台说不行：没开主动发言、群已经解散。再发也一样
UNCLEAR = "unclear"  # 没等到平台的回答：可能已经到了，再发会重复
FAILED = "failed"  # 肯定没发成：平台出错、发得太快、断线
SKIPPED = "skipped"  # 以前发过了


def _room_in() -> float:
    """还要几秒，我才有主动往群里说的名额。推送和通知碰在一起时名额不够，先到先得。"""
    return bot.outbox.room_in()


def _called(group: str) -> str:
    """日志里写群名：平台说不行的（比如我被禁言了），看日志就知道是哪个群。"""
    known = bot.people.group(group)
    return f"「{re.sub(r'\d{5,}', '<id>', known.name)}」" if known and known.name else "a group without a name"


async def _to_one(group: str, content: Content) -> str:
    until = time.monotonic() + PATIENCE
    for wait in (*AGAIN_AFTER, None):
        while (room := _room_in()) and time.monotonic() < until:
            await asyncio.sleep(room)
        try:
            await push(group, content, wait=False)
            return SENT
        except NotSent as e:
            why = e
        except Exception as e:  # 没料到的错：说不准到了没有，不再发；别的群照发
            logger.opt(exception=e).error("Group notice: one group failed")
            return UNCLEAR
        if not (why.again or why.picture):
            if why.code != NO_UNPROMPTED:
                logger.warning(f"Group notice: not sent to {_called(group)} ({why})")
            return UNCLEAR if why.unclear else REFUSED
        if wait is not None:
            await asyncio.sleep(MINUTE if why.too_fast else wait)
    logger.warning(f"Group notice: not sent to {_called(group)} ({why})")
    return FAILED


async def to_groups(content: Content, done: list[str], saved: Callable[[], None], reached: list[str] | None = None) -> Counter[str]:
    """发给每个群，返回各种结果各几个。

    done 是不用再发的群，跳过。发之前就记进去、调用 saved 存下：进程这时停掉，重启后宁可漏也不发两遍。只有 FAILED 的
    再拿掉，调用方以后可以补。reached 只记真正收到的。
    """
    groups, is_open = [group.id for group in bot.people.groups()], bot.people.open_groups()
    left = [group for group in groups if group not in done]
    outcomes = Counter({SKIPPED: len(groups) - len(left)})

    async def one(group: str) -> None:
        outcome = await _to_one(group, content)
        outcomes[outcome] += 1
        if outcome == FAILED:
            done.remove(group)
        elif outcome == SENT and reached is not None:
            reached.append(group)
        saved()

    async def together(batch: Iterable[str], after: float = 0) -> None:
        await asyncio.sleep(after)
        done.extend(batch)
        saved()
        await asyncio.gather(*map(one, batch))

    first, others = ([group for group in left if (group in is_open) is wanted] for wanted in (True, False))
    logger.info(f"Group notice: sending, {len(first)} groups at once, {len(others)} that take no pushes")
    batches = enumerate(batched(first, AT_ONCE))
    try:  # 每批在自己的那一分钟开始，不等前一批里慢的
        await asyncio.gather(*(together(batch, number * MINUTE) for number, batch in batches))
        await together(others)
    finally:  # 重启脚本看这两行，中间不重启（deploy/restart_when_idle.py）
        logger.info(f"Group notice: finished, {dict(outcomes)}")
    return outcomes
