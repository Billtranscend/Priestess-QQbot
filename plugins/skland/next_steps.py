"""回复里叫成员接着发某条指令时（没绑定、要更新角色、要拉取抽卡记录……），同一句话下面给那条指令的按钮。

对所有插件的回复都生效：各处只管把话写清楚，按钮在发送时加。按钮发不出就照原样发文字。
"""

from __future__ import annotations

import re
from typing import Any

from nonebot import logger
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from nonebot.exception import MockApiException
from nonebot.matcher import current_event

from plugins.quick_buttons import plain

from .replies import NOT_BOUND

BIND_BY_BUTTON = NOT_BOUND + "\n点击下面的按钮进行扫码绑定"
BIND_BY_WORDS = NOT_BOUND + "，请先发送 /skl绑定 扫码绑定"  # 按钮发不出时，得说出下一步发什么
COMMANDS = ("/skl绑定", "/skl添加账号", "/skl角色更新", "/zmd抽卡记录更新", "/mrfz抽卡记录更新")  # 不用再写任何内容的指令
NOT_NOW = ("不要", "别", "如果", "私聊", "对方")  # 指令前面有这些词：不是叫他现在在这里发（“收到通知前请先不要发”）

_COMMAND = re.compile("(" + "|".join(re.escape(c) for c in sorted(COMMANDS, key=len, reverse=True)) + r")(?![\w-])")
_SENTENCE = re.compile(r"[^。；;！!？?\n]+")


def next_steps(text: str) -> list[str]:
    """文字里叫成员现在发的指令，按出现的顺序，不重复：同一句里指令前面要有“发”，而且没有 NOT_NOW 里的词。"""
    found = []
    for sentence in _SENTENCE.findall(text):
        for match in _COMMAND.finditer(sentence):
            before = sentence[: match.start()]
            if "发" in before and not any(word in before for word in NOT_NOW):
                found.append(match[1])
    return list(dict.fromkeys(found))


def _words(message: Any, asker: str) -> str | None:
    """只有文字、至多 @ 了提问的人的回复，它的文字；带图片、引用或者 @ 了别人的是 None。"""
    segments = [message] if isinstance(message, MessageSegment) else message if isinstance(message, Message) else ()
    if not segments or any(
            s.type != "text" and not (s.type == "at" and str(s.data.get("qq")) == asker) for s in segments):
        return None
    return "".join(s.data["text"] for s in segments if s.type == "text").strip()


@Bot.on_calling_api
async def _with_buttons(bot: Bot, api: str, data: dict[str, Any]) -> None:
    if api not in ("send_msg", "send_group_msg", "send_private_msg"):
        return
    asker = getattr(current_event.get(None), "user_id", None)
    words = _words(data.get("message"), str(asker))
    if words is None:
        return
    unbound = words == NOT_BOUND
    steps = ["/skl绑定"] if unbound else next_steps(words)
    if not steps:
        return
    try:
        result = await bot.call_api(
            "send_card", group_id=data.get("group_id"), user_id=data.get("user_id"),
            mention=asker if data.get("group_id") else None,  # 群里由桥接 @ 他（真正的 @）
            text=BIND_BY_BUTTON if unbound else plain(words), rows=[[[step, step] for step in steps]], keep=True)
    except Exception as e:
        logger.info(f"Skland: next-step buttons not sent ({type(e).__name__}); the plain reply is used")
    else:
        raise MockApiException(result)
    if unbound:
        for segment in data["message"]:
            if segment.type == "text":
                segment.data["text"] = segment.data["text"].replace(NOT_BOUND, BIND_BY_WORDS)
