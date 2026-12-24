"""指令后面写了什么：几个插件共用的写法，和给 on_command 用的规则。

不写规则的指令，后面要么没有了，要么隔着空白或者直接 @ 人（priestess/commands.py 的 ends_cleanly）。这里的几个：
glues 放行紧贴着的选项（"/卫3"、"/zmd开盒-r 2"）；alone 和 with_role 更严，后面什么都不能有，或者只能有角色序号，
多写了别的就当没发这条指令，不回应。"角色2" 在认指令之前已经换成 "-r 2"。

两款游戏的抽卡记录写法相同，由 asks_pulls 放行、pulls_asked 读出来：卡池类型、第几页、角色序号，@群友，
或者看群友记录时按钮发的"武器池 第2页 #1234"。按钮里放不了真的 @，编号（code_for）记着是在看谁。
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Collection
from dataclasses import dataclass

from priestess import answers
from priestess.commands import Asked, Rule
from priestess.qq.api import Chat

ROLE_OPTION = re.compile(r"(?:(?:-r|--role)\s*(\d+))?")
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


# ── 规则 ────────────────────────────────────────────────────

def glues(*options: str, digits: bool = False, mention: bool = False) -> Rule:
    """指令后面可以紧贴着写这些（用小写），digits 是数字。mention：手打的 @ 也放进来，由指令提醒他用真的 @。"""
    allowed = (*options, *(("@", "＠") if mention else ()))

    def rule(asked: Asked) -> bool:
        return not asked.glued or digits and asked.glued[0].isdigit() or asked.glued.lower().startswith(allowed)

    return rule


def alone(asked: Asked) -> bool:
    return not asked.glued and only_text(asked) == ""


def with_role(asked: Asked) -> bool:
    text = only_text(asked)
    return text is not None and not asked.glued and ROLE_OPTION.fullmatch(text) is not None


def only_text(asked: Asked) -> str | None:
    """指令后面只有文字时是那些文字；@ 了人、带着图片时是 None。"""
    return None if asked.mentions or asked.message.files else asked.text


# ── 写了什么 ──────────────────────────────────────────────────

def role_index(asked: Asked) -> int | None:
    """指令后面写的角色序号；没写是 None。"""
    match = ROLE_OPTION.fullmatch(only_text(asked) or "")
    return int(match[1]) if match and match[1] else None


def typed_mention(asked: Asked) -> bool:
    """有打出来的 @，却没有真 @ 到人：只剩文字的 @ 认不出是谁，不能当成查自己。"""
    return not asked.mentions and TYPED_MENTION.search(asked.text) is not None


def about_member(asked: Asked) -> tuple[str, int | None] | None:
    """指令后面只有 @群友、至多再带角色序号时：（第一个被 @ 的人，角色序号）；否则 None。"""
    role = ROLE_OPTION.fullmatch(asked.text)
    if not asked.mentions or asked.message.files or role is None:
        return None
    return asked.mentions[0].id, int(role[1]) if role[1] else None


# ── 按钮里的编号 ─────────────────────────────────────────────────

@dataclass(slots=True)
class _Code:
    """这个编号在哪个会话里、为哪款游戏、看的是谁的哪个角色。

    编号只在发出它的会话里认得：拿到别的群去用，就能看到不在那个群的人的记录。
    """

    seen: tuple[Chat, str, str, int | None]
    used: float

    @property
    def alive(self) -> bool:
        return time.monotonic() - self.used <= CODE_SECONDS


_codes: dict[str, _Code] = {}


def _here() -> Chat:
    return answers.current.get().ticket.chat


def code_for(game: str, person: str, role: int | None) -> str:
    """记下这次在这个会话里看的是谁，返回按钮里用的编号。同一个人、同一个角色接着看时用同一个编号。"""
    seen = _here(), game, person, role
    for number in [number for number, code in _codes.items() if not code.alive]:
        del _codes[number]
    for number, code in _codes.items():
        if code.seen == seen:
            code.used = time.monotonic()
            return number
    if len(_codes) >= CODE_LIMIT:
        del _codes[min(_codes, key=lambda number: _codes[number].used)]
    while (number := str(random.randint(1000, 9999))) in _codes:  # 随机：重启后旧按钮上的编号多半认不出，而不是指到别人
        pass
    _codes[number] = _Code(seen, time.monotonic())
    return number


def member_of(game: str, number: str) -> tuple[str, int | None] | None:
    """编号对应的（被查的人，角色序号），用到就续期；过期的、别的群或别的游戏的、不认识的是 None。"""
    code = _codes.get(number)
    if code is None or not code.alive or code.seen[:2] != (_here(), game):
        return None
    code.used = time.monotonic()
    return code.seen[2], code.seen[3]


# ── 抽卡记录 ──────────────────────────────────────────────────

@dataclass(frozen=True)
class PullsAsked:
    """抽卡记录的指令后面写了什么。"""

    at: str | None = None  # 被 @ 的群友；看自己的是 None
    kind: str | None = None
    page: int | None = None
    role: int | None = None
    refusal: str = ""  # 认不出要看谁时该回的话


def pulls_asked(asked: Asked, game: str, kinds: Collection[str]) -> PullsAsked | None:
    """读出抽卡记录指令后面写的内容；写了别的什么是 None。

    game 是编号所属的游戏，kinds 是它的卡池类型。@ 自己、点别人看自己的那张图的按钮，都是看自己的。
    """
    def other(person: str) -> str | None:
        return person if person != asked.sender.id else None

    if (member := about_member(asked)) is not None:
        return PullsAsked(at=other(member[0]), role=member[1])
    text = only_text(asked)
    if text is not None and (button := KIND_CODE.fullmatch(text)) is not None:
        if (member := member_of(game, button[3])) is None:
            return PullsAsked(refusal=CODE_EXPIRED)
        return PullsAsked(at=other(member[0]), kind=button[1], page=_number(button[2]), role=member[1])
    if typed_mention(asked):
        return PullsAsked(refusal=MENTION_NOT_SEEN)
    if text is not None and TYPED_NUMBER.fullmatch(text):
        return PullsAsked(refusal=AT_TO_VIEW)
    own = KIND_ROLE.fullmatch(text) if text is not None else None
    if own is None or (own[1] is not None and own[1] not in kinds):
        return None
    return PullsAsked(kind=own[1], page=_number(own[2]), role=_number(own[3]))


def _number(text: str | None) -> int | None:
    return int(text) if text else None


def asks_pulls(game: str, kinds: Collection[str]) -> Rule:
    """抽卡记录的指令只收 pulls_asked 读得懂的写法。"""
    fits = glues(*kinds, mention=True)
    return lambda asked: fits(asked) and pulls_asked(asked, game, kinds) is not None
