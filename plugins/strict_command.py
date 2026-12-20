"""公用规则：指令后面必须是消息结尾、空白或非文字消息段。

防止 "/欧非榜真好玩" 这类误触发，同时仍接受 "/zmd开盒@某人"——QQ 经常把 @ 消息段直接接在指令文字后面。
个别指令允许选项紧贴指令名（"/卫3"、"/zmd开盒-r 2"），用 command_ends_cleanly 的参数说明哪些开头算选项。

另有 about_member：指令后面只有 @群友（可再带角色序号）。抽卡记录的快捷指令按整句匹配，带 @ 的写法由它另接。
看群友记录时的卡池按钮放不了真的 @，按钮里带一个编号（code_for），按下去发的"限定池 #1234"由 about_kind 认出来。
翻页时编号前还有页码，例如"武器池 第2页 #1234"。
"""

from __future__ import annotations

import random
import re
import time

from nonebot.adapters import Event, Message
from nonebot.consts import CMD_ARG_KEY, PREFIX_KEY, RAW_CMD_KEY
from nonebot.matcher import current_event
from nonebot.rule import Rule
from nonebot.typing import T_State

MEMBER_ROLE = re.compile(r"(?:-r\s*(\d+))?")  # "角色2" 已由 command_tolerance 换成 "-r 2"
TYPED_NUMBER = re.compile(r"\d{5,}")
TYPED_MENTION = re.compile(r"[@＠]")  # 半角、全角都算，后面有没有空格都算：指令的参数里本来就没有带 @ 的
MENTION_NOT_SEEN = "无法识别 @ 的是谁，请输入 @ 后从成员列表里点选群友，手打或复制的名字我认不出来。"
AT_TO_VIEW = "看群友的记录请 @ 对方（不能直接写号码）"
CODE_EXPIRED = "按钮已过期，请重新 @ 对方查一次"
# 两款游戏的卡池类型（同 skland_shortcuts 的按钮快捷指令），可带页码
KIND_CODE = re.compile(r"(限定池|武器池|其他卡池|常驻池|中坚池)(?:\s*第\s*(\d+)\s*页)?\s*#(\d+)")
CODE_SECONDS = 3600  # 按钮里的编号最后一次用到之后这么久有效（群里的按钮 90 秒没人按就撤回了，私聊里的留着）
CODE_LIMIT = 1000  # 同时有效的编号最多这么多，满了丢掉最久没用的（四位数的编号不会挑不出来）
_codes: dict[str, tuple[str, str, str, int | None, float]] = {}  # 编号 → （会话，游戏，被查的人，角色序号，最后用到的 time.monotonic()）


def command_ends_cleanly(event: Event, state: T_State, glued: tuple[str, ...] = (), digits: bool = False) -> bool:
    """只放行干净结尾和调用方指定的紧贴选项（glued 用小写，digits 允许数字）。"""
    message = event.get_message()
    if not message or message[0].type != "text":
        return True
    raw = state.get(PREFIX_KEY, {}).get(RAW_CMD_KEY) or ""
    text = str(message[0]).lstrip()
    if not raw or not text.startswith(raw):
        return True
    rest = text[len(raw) :]
    return not rest or rest[0].isspace() or (digits and rest[0].isdigit()) or rest.lower().startswith(glued)


def command_with_mention(event: Event, state: T_State, glued: tuple[str, ...] = (), digits: bool = False) -> bool:
    """只供会用 typed_mention 提醒群友的指令放行紧贴的手打 @。"""
    return command_ends_cleanly(event, state, ("@", "＠", *glued), digits)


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


def about_kind(arg: Message) -> tuple[str, str, int | None] | None:
    """从群友记录的按钮指令读出卡池类型、编号和可选的页码。"""
    if any(seg.type != "text" for seg in arg):
        return None
    match = KIND_CODE.fullmatch(arg.extract_plain_text().strip())
    return (match[1], match[3], int(match[2]) if match[2] else None) if match else None


def _chat() -> str:
    """当前消息所在的会话。编号只在发出它的群里认得：拿到别的群去用，就能看到不在那个群的人的记录。"""
    event = current_event.get(None)
    group = getattr(event, "group_id", None)
    return f"group {group}" if group else f"private {getattr(event, 'user_id', None)}"


def code_for(game: str, at: str, role_index: int | None) -> str:
    """记下这次在这个会话里看的是谁，返回按钮里用的编号。同一个人、同一个角色接着看时用同一个编号。"""
    chat, now = _chat(), time.monotonic()
    for code, (seen_chat, seen_game, seen_at, seen_role, used) in list(_codes.items()):
        if now - used > CODE_SECONDS:
            del _codes[code]
        elif (seen_chat, seen_game, seen_at, seen_role) == (chat, game, at, role_index):
            _codes[code] = (chat, game, at, role_index, now)
            return code
    if len(_codes) >= CODE_LIMIT:
        del _codes[min(_codes, key=lambda code: _codes[code][4])]
    code = str(random.randint(1000, 9999))  # 随机：重启后旧按钮上的编号多半认不出，而不是指到别人
    while code in _codes:
        code = str(random.randint(1000, 9999))
    _codes[code] = (chat, game, at, role_index, now)
    return code


def member_of(game: str, code: str) -> tuple[str, int | None] | None:
    """编号对应的（被查的人，角色序号），用到就续期；过期的、别的群或别的游戏的、不认识的编号返回 None。"""
    entry, now = _codes.get(code), time.monotonic()
    if entry is None or entry[:2] != (_chat(), game) or now - entry[4] > CODE_SECONDS:
        return None
    _codes[code] = (*entry[:4], now)
    return entry[2], entry[3]


def typed_mention(arg: Message) -> bool:
    """指令后面有打出来的 @（半角或全角），却没有真 @ 到人。真 @ 是单独的一段，不在文字里：只剩文字的 @ 认不出是谁，不能当成查自己。"""
    real = any(seg.type == "at" and seg.data.get("qq") not in (None, "all") for seg in arg)
    return not real and bool(TYPED_MENTION.search(arg.extract_plain_text()))


def typed_number(arg: Message) -> bool:
    """指令后面只写了一个号码（想看别人却没有 @）。"""
    return all(seg.type == "text" for seg in arg) and bool(TYPED_NUMBER.fullmatch(arg.extract_plain_text().strip()))


async def _member_or_number(event: Event, state: T_State) -> bool:
    arg = state.get(PREFIX_KEY, {}).get(CMD_ARG_KEY)
    return command_with_mention(event, state) and arg is not None and (
        about_member(arg) is not None or about_kind(arg) is not None or typed_number(arg) or typed_mention(arg)
    )


member_or_number = Rule(_member_or_number)
