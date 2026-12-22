"""公用规则：指令后面必须是消息结尾、空白或非文字消息段。

防止 "/欧非榜真好玩" 这类误触发，同时仍接受 "/zmd开盒@某人"——QQ 经常把 @ 消息段直接接在指令文字后面。
个别指令允许选项紧贴指令名（"/卫3"、"/zmd开盒-r 2"），用 command_ends_cleanly 的参数说明哪些开头算选项。

alone 和 with_role 更严：后面什么都不能有，或者只能有角色序号；多写了别的就当没发这条指令，不回应。

两款游戏的抽卡记录写法相同，由 asks_pulls 放行、pulls_asked 读出来：卡池类型、第几页、角色序号，@群友，
或者看群友记录时按钮发的"武器池 第2页 #1234"。按钮里放不了真的 @，编号（code_for）记着是在看谁。
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Collection
from dataclasses import dataclass

from nonebot.adapters import Event, Message
from nonebot.consts import CMD_ARG_KEY, PREFIX_KEY, RAW_CMD_KEY
from nonebot.matcher import current_event
from nonebot.rule import Rule
from nonebot.typing import T_State

ROLE_OPTION = re.compile(r"(?:(?:-r|--role)\s*(\d+))?")  # "角色2" 已由 command_tolerance 换成 "-r 2"
TYPED_NUMBER = re.compile(r"\d{5,}")
TYPED_MENTION = re.compile(r"[@＠]")  # 半角、全角都算，后面有没有空格都算：指令的参数里本来就没有带 @ 的
MENTION_NOT_SEEN = "无法识别 @ 的是谁，请输入 @ 后从成员列表里点选群友，手打或复制的名字我认不出来。"
AT_TO_VIEW = "看群友的记录请 @ 对方（不能直接写号码）"
CODE_EXPIRED = "按钮已过期，请重新 @ 对方查一次"
KIND_PAGE = r"(限定池|武器池|其他卡池|常驻池|中坚池)(?:\s*第\s*(\d+)\s*页)?"  # 两款游戏的卡池类型，可带页码
KIND_CODE = re.compile(KIND_PAGE + r"\s*#(\d+)")
KIND_ROLE = re.compile(rf"(?:{KIND_PAGE}(?=\s|$)\s*)?{ROLE_OPTION.pattern}")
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


def _only_text(arg: Message | None) -> str | None:
    """指令后面只有文字时是那些文字；有图片、@ 之类，或者这条消息根本不是指令时是 None。"""
    if arg is None or any(seg.type != "text" for seg in arg):
        return None
    return arg.extract_plain_text().strip()


def role_index(arg: Message) -> int | None:
    """指令后面写的角色序号；没写是 None。"""
    match = ROLE_OPTION.fullmatch(_only_text(arg) or "")
    return int(match[1]) if match and match[1] else None


async def _alone(state: T_State) -> bool:
    return _only_text(state.get(PREFIX_KEY, {}).get(CMD_ARG_KEY)) == ""


async def _with_role(state: T_State) -> bool:
    text = _only_text(state.get(PREFIX_KEY, {}).get(CMD_ARG_KEY))
    return text is not None and ROLE_OPTION.fullmatch(text) is not None


alone = Rule(_alone)
with_role = Rule(_with_role)


def about_member(arg: Message) -> tuple[str, int | None] | None:
    """指令后面只有 @群友、至多再带 -r 序号时：（第一个被 @ 的人，角色序号）；否则 None。@全体 不算。"""
    if any(seg.type not in ("text", "at") for seg in arg):
        return None
    mentioned = (seg.data.get("qq") for seg in arg if seg.type == "at")
    at = next((str(qq) for qq in mentioned if qq not in (None, "all")), None)
    role = ROLE_OPTION.fullmatch(arg.extract_plain_text().strip())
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


@dataclass(frozen=True)
class PullsAsked:
    """抽卡记录的指令后面写了什么。"""

    at: str | None = None  # 被 @ 的群友；看自己的是 None
    kind: str | None = None
    page: int | None = None
    role: int | None = None
    refusal: str = ""  # 认不出要看谁时该回的话


def pulls_asked(arg: Message, game: str, kinds: Collection[str], asker: str = "") -> PullsAsked | None:
    """读出抽卡记录指令后面写的内容；写了别的什么是 None。

    game 是编号所属的游戏，kinds 是它的卡池类型，asker 是发指令的人：@ 自己、点别人看自己的那张图的按钮，都是看自己的。
    """
    if (member := about_member(arg)) is not None:
        return PullsAsked(at=member[0] if member[0] != asker else None, role=member[1])
    if (button := about_kind(arg)) is not None:
        kind, code, page = button
        if (member := member_of(game, code)) is None:
            return PullsAsked(refusal=CODE_EXPIRED)
        return PullsAsked(at=member[0] if member[0] != asker else None, kind=kind, page=page, role=member[1])
    if typed_mention(arg):
        return PullsAsked(refusal=MENTION_NOT_SEEN)
    if typed_number(arg):
        return PullsAsked(refusal=AT_TO_VIEW)
    text = _only_text(arg)
    own = KIND_ROLE.fullmatch(text) if text is not None else None
    if own is None or (own[1] is not None and own[1] not in kinds):
        return None
    return PullsAsked(kind=own[1], page=int(own[2]) if own[2] else None, role=int(own[3]) if own[3] else None)


def asks_pulls(game: str, kinds: Collection[str]) -> Rule:
    """抽卡记录的指令只收 pulls_asked 读得懂的写法。"""

    async def understood(event: Event, state: T_State) -> bool:
        arg = state.get(PREFIX_KEY, {}).get(CMD_ARG_KEY)
        if arg is None or not command_ends_cleanly(event, state, ("@", "＠", *kinds)):
            return False
        return pulls_asked(arg, game, kinds) is not None

    return Rule(understood)
