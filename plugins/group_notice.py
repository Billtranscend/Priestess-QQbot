"""把一条通知发到各个群，活动开启提醒和资料库更新通知都用它。

开着主动发言的群先发，而且一起发：同一张图桥接只上传一次，几秒内都收到。没开的放在后面，也是一起：桥接自己就知道不能发，
只挑几个问平台是不是刚打开了。
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from itertools import batched
from typing import Any

from loguru import logger
from nonebot.exception import MatcherException

from plugins import shared
from priestess import bot as own

AT_ONCE = 55  # 平台整个机器人每分钟只让发 60 条主动消息
MINUTE = 60.0  # 秒
AGAIN_AFTER = (6.0, MINUTE)  # 秒：肯定没发成的，隔这么久再试
PATIENCE = 900.0  # 秒：最多等这么久的名额
SENT = "sent"
REFUSED = "refused"  # 平台说不行：没开主动发言、群已经解散。再发也一样
UNCLEAR = "unclear"  # 没等到平台的回答：可能已经到了，再发会重复
FAILED = "failed"  # 肯定没发成：平台出错、发得太快、断线
SKIPPED = "skipped"  # 以前发过了


def _open_groups() -> set[int] | None:
    """开着主动发言的群，桥接记着，不用现问；没有桥接时是 None。"""
    bridge = sys.modules.get("plugins.official_bridge")  # 用到时再取：不依赖插件的加载顺序
    return bridge.unprompted_groups() if bridge is not None else None


def _room_in() -> float:
    """还要几秒，机器人才有主动往群里说的名额。推送和通知碰在一起时名额不够，先到先得。"""
    return own.outbox.room_in()


async def _to_one(group_id: int, message: Any) -> str:
    waits, until = iter((*AGAIN_AFTER, None)), time.monotonic() + PATIENCE
    while True:
        await asyncio.sleep(_room_in())
        bot, why, too_fast = shared.first_bot(), "no bot online", False  # 发送期间连接可能已经重建
        if bot is not None:
            try:
                await bot.send_group_msg(group_id=group_id, message=message, wait=False)
                return SENT
            except MatcherException:
                raise
            except Exception as e:
                why, too_fast = shared.reason(e), shared.too_fast(e)
                if not (shared.not_taken(e) or shared.nothing_sent(e)):
                    if not shared.unprompted_refused(e):
                        logger.warning(f"Group notice: not sent to a group ({why})")
                    return REFUSED if shared.answered(e) else UNCLEAR
        if too_fast and _room_in() and time.monotonic() < until:  # 最后的名额刚被别的群用掉，不算试过一次
            continue
        if (wait := next(waits)) is None:
            break
        await asyncio.sleep(MINUTE if too_fast else wait)
    logger.warning(f"Group notice: not sent to a group ({why})")
    return FAILED


async def to_groups(
    groups: Iterable[int], message: Any, done: list[int], saved: Callable[[], None], reached: list[int] | None = None,
) -> Counter[str]:
    """发给这些群，返回各种结果各几个。

    done 是不用再发的群，里面的跳过。发之前就记进去、调用 saved 存下：进程这时停掉，重启后宁可漏也不发两遍。只有 FAILED 的
    再拿掉，调用方以后可以补。reached 只记真正收到的。
    """
    groups, is_open, skip = [*groups], _open_groups(), {*done}
    left = [group for group in groups if group not in skip]
    outcomes = Counter({SKIPPED: len(groups) - len(left)})

    async def one(group: int) -> None:
        outcome = await _to_one(group, message)
        outcomes[outcome] += 1
        if outcome == FAILED:
            done.remove(group)
        elif outcome == SENT and reached is not None:
            reached.append(group)
        saved()

    async def together(batch: Iterable[int], after: float = 0) -> None:
        await asyncio.sleep(after)
        done.extend(batch)
        saved()
        await asyncio.gather(*map(one, batch))

    first = [group for group in left if is_open is None or group in is_open]
    logger.info(f"Group notice: sending, {len(first)} groups at once, {len(left) - len(first)} that take no pushes")
    batches = enumerate(batched(first, AT_ONCE))
    try:  # 每批在自己的那一分钟开始，不等前一批里慢的
        await asyncio.gather(*(together(batch, number * MINUTE) for number, batch in batches))
        await together([group for group in left if group not in {*first}])
    finally:  # 重启脚本看这两行，中间不重启（deploy/restart_when_idle.py）
        logger.info(f"Group notice: finished, {dict(outcomes)}")
    return outcomes
