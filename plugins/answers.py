"""回答正在处理的那条消息：一段文字、一张图，或者拼好的一条；可以 @ 发指令的人、引用他的指令。

matcher.send(…, at_sender=True) 会在 @ 后面多放一个空格，图片也要先包成消息段；这里都不用。
"""

from __future__ import annotations

from typing import Any, NoReturn

from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.exception import FinishedException
from nonebot.matcher import current_bot, current_event


async def send(content: str | bytes | Message, *, at_sender: bool = False, reply_to: bool = False) -> Any:
    """发出 content（文字、图片的字节，或拼好的消息），返回接口的回答，里面有这条消息的编号。私聊里不 @。"""
    bot, event = current_bot.get(), current_event.get()
    message = Message()
    if reply_to:
        message.append(MessageSegment.reply(event.message_id))
    if at_sender and getattr(event, "group_id", None) is not None:
        message.append(MessageSegment.at(event.get_user_id()))
    if isinstance(content, Message):
        message.extend(content)
    else:
        message.append(MessageSegment.text(content) if isinstance(content, str) else MessageSegment.image(content))
    return await bot.send(event, message)


async def finish(content: str | bytes | Message, *, at_sender: bool = False, reply_to: bool = False) -> NoReturn:
    """发出 content，然后结束这条指令。"""
    await send(content, at_sender=at_sender, reply_to=reply_to)
    raise FinishedException
