"""群里不发多页结果前的预告。

上游的干员列表等多页结果会先发一句预告（"…过多，将以多张图片形式发送"）。
为省下一次被动回复（桥接的 PASSIVE），群里拦下这句预告，私聊照常发出。
"""

from __future__ import annotations

import re
from typing import Any

from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message
from nonebot.exception import MockApiException
from nonebot.matcher import current_event
from nonebot.plugin import PluginMetadata

__plugin_meta__ = PluginMetadata(
    name="Forward reply owner",
    description="群里不发「…过多，将以多张图片形式发送」这类预告。",
    usage="无指令，自动生效。",
    type="application",
)

NOTICE = re.compile(r"^.+?过多，将以多张图片形式发送$")


def _plain(message: Any) -> str:
    if isinstance(message, str):
        return message.strip()
    try:
        return Message(message).extract_plain_text().strip()
    except Exception:
        return ""


@Bot.on_calling_api
async def _drop_notice(bot: Bot, api: str, data: dict[str, Any]) -> None:
    if api not in ("send_msg", "send_group_msg") or not isinstance(current_event.get(None), GroupMessageEvent):
        return
    if NOTICE.match(_plain(data.get("message"))):
        raise MockApiException({"message_id": 0})
