"""问成员一句话，等他回答：他接下来在同一个聊天里发的消息就是回答，不再当作别的指令。"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable

from nonebot import on_message
from nonebot.adapters.onebot.v11 import Message, MessageEvent
from nonebot.matcher import current_event

from plugins import answers

RETRIES = 2  # 答得不对时再问几次

_waiting: dict[str, asyncio.Future[str]] = {}  # 会话（哪个聊天里的谁）-> 等着的回答


async def _is_answer(event: MessageEvent) -> bool:
    """正等着他说话的话，就把这条消息收下。看和收之间不能让出：他连着发两条时，只有前一条是回答，后一条照常当指令。"""
    answer = _waiting.get(event.get_session_id())
    if answer is None or answer.done():
        return False
    answer.set_result(event.get_plaintext().strip())
    return True


on_message(rule=_is_answer, priority=0, block=True)  # 没有处理函数：回答在规则里就收下了，这里只是不让它再当指令


async def _next_words(seconds: float, first: str) -> str | None:
    """他接下来说的话，等不到是 None。first 是先对他说的一句，还没发到就开始听：他可能回得比它快。"""
    session = current_event.get().get_session_id()
    answer = _waiting[session] = asyncio.get_running_loop().create_future()
    try:
        if first:
            await answers.send(first)
        with contextlib.suppress(TimeoutError):
            return await asyncio.wait_for(answer, seconds)
        return None
    finally:
        del _waiting[session]


async def ask(
    question: Message, right: Callable[[str], bool], *, seconds: float, late: str, again: str = "", used_up: str = "",
) -> str | None:
    """发出问题，返回他的回答（文字，去掉两头的空白）。答得不对就说 again，再给他 seconds 秒。

    等不到时说 late，RETRIES 次以后还不对时说 used_up，都返回 None。
    """
    await answers.send(question)
    for first in ("", *[again] * RETRIES):
        if (said := await _next_words(seconds, first)) is None:
            await answers.send(late)
            return None
        if right(said):
            return said
    await answers.send(used_up)
    return None
