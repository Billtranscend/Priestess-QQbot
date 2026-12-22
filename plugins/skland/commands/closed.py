"""依赖的插件自带、本项目不用的指令：完全不回应。"""

from __future__ import annotations

import re

from nonebot import logger, on_message
from nonebot.adapters import Event

# /user、/bind 会把两个账号合并成同一个成员，两人就共用森空岛绑定。
BUILT_IN = re.compile(r"^\s*/\s*(?:user|bind)(?=\s|$)", re.I)


def _is_built_in(event: Event) -> bool:
    return event.get_type() == "message" and BUILT_IN.match(event.get_plaintext()) is not None


closed = on_message(rule=_is_built_in, priority=0, block=True)


@closed.handle()
async def _() -> None:
    logger.info("Skland: a built-in command that is not offered was ignored")
