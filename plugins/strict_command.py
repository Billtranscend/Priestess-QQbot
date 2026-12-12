"""公用规则：指令后面必须是消息结尾、空白或非文字消息段。

防止 "/欧非榜真好玩" 这类误触发，同时仍接受 "/zmd开盒@某人"——QQ 经常把 @ 消息段直接接在指令文字后面。
个别指令允许选项紧贴指令名（"/卫3"、"/zmd开盒-r 2"），用 command_ends_cleanly 的参数说明哪些开头算选项。

另有 about_member：指令后面只有 @群友（可再带角色序号）。抽卡记录的快捷指令按整句匹配，带 @ 的写法由它另接。
"""

import re

from nonebot.adapters import Event, Message
from nonebot.consts import CMD_ARG_KEY, PREFIX_KEY, RAW_CMD_KEY
from nonebot.rule import Rule
from nonebot.typing import T_State

MEMBER_ROLE = re.compile(r"(?:-r\s*(\d+))?")  # "角色2" 已由 command_tolerance 换成 "-r 2"
TYPED_NUMBER = re.compile(r"\d{5,}")
AT_TO_VIEW = "看群友的记录请 @ 对方（不能直接写号码）"


def command_ends_cleanly(event: Event, state: T_State, glued: tuple[str, ...] = (), digits: bool = False) -> bool:
    """指令文字后面没有多余的字。glued：可以紧贴指令名的选项开头（小写，比较时不分大小写）；
    digits：紧贴的数字也算（"/卫3"、"/导入小黑盒12345678"）。"""
    message = event.get_message()
    if not message or message[0].type != "text":
        return True
    raw = state.get(PREFIX_KEY, {}).get(RAW_CMD_KEY) or ""
    text = str(message[0]).lstrip()
    if not raw or not text.startswith(raw):
        return True
    rest = text[len(raw) :]
    return not rest or rest[0].isspace() or (digits and rest[0].isdigit()) or rest.lower().startswith(glued)


async def _command_ends_cleanly(event: Event, state: T_State) -> bool:
    return command_ends_cleanly(event, state)


strict = Rule(_command_ends_cleanly)


def about_member(arg: Message) -> tuple[str, int | None] | None:
    """指令后面只有 @群友、至多再带 -r 序号时：（第一个被 @ 的人，角色序号）；否则 None。@全体 不算。"""
    if any(seg.type not in ("text", "at") for seg in arg):
        return None
    at = next((str(seg.data["qq"]) for seg in arg if seg.type == "at" and seg.data.get("qq") not in (None, "all")), None)
    role = MEMBER_ROLE.fullmatch(arg.extract_plain_text().strip())
    return (at, int(role[1]) if role[1] else None) if at and role else None


def typed_number(arg: Message) -> bool:
    """指令后面只写了一个号码（想看别人却没有 @）。"""
    return all(seg.type == "text" for seg in arg) and bool(TYPED_NUMBER.fullmatch(arg.extract_plain_text().strip()))


async def _member_or_number(event: Event, state: T_State) -> bool:
    arg = state.get(PREFIX_KEY, {}).get(CMD_ARG_KEY)
    return command_ends_cleanly(event, state) and arg is not None and (about_member(arg) is not None or typed_number(arg))


member_or_number = Rule(_member_or_number)
