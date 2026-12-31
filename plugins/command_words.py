"""指令后面写了什么：几个插件共用的写法，和给 @command 用的规则。

不写规则的指令，后面要么没有了，要么隔着空白或者直接 @ 人（priestess/commands.py 的 ends_cleanly）。这里的几个：
glues 放行紧贴着的选项（"/卫3"、"/zmd开盒-r 2"）；alone 和 with_role 更严，后面什么都不能有，或者只能有角色序号，
多写了别的就当没发这条指令，不回应。"角色2" 在认指令之前已经换成 "-r 2"。

两款游戏的抽卡记录写法相同，由 asks_pulls 放行、pulls_asked 读出来：卡池类型、当过 UP 的干员或者卡池的名字，第几页，角色序号，@群友，
或者看群友记录时按钮发的"武器池 第2页 #1234"。按钮里放不了真的 @，编号（code_for）记着是在看谁。
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable, Collection, Iterable, Sequence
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
NAME_NOT_FOUND = "没找到叫「{}」的{}，记录里也没有这个卡池"
NOT_LIMITED = "{}没当过限定 UP，没有单独的卡池可以看"
NOT_PULLED_IN = "记录里没有「{}」这个卡池"
WORD = r"(?!-)[^\s#@＠]+?"
# 看什么（卡池类型，或者一个名字，外文名里可以有空格）和第几页，然后是角色序号，或者按钮带的编号
PULLS = re.compile(rf"(?:({WORD}(?:(?<=[A-Za-z]) {WORD})*?)(?:\s*第\s*(\d+)\s*页)?(?=[\s#]|$)\s*)?(?:{ROLE_OPTION.pattern}|#(\d+))")
ROLE_FIRST = re.compile(r"^((?:-r|--role)\s*\d+)\s+(.+)")  # 角色序号写在前面的
BEFORE_POOL = re.compile(r"\s+(?=专武|专属武器|UP\s*卡?池|卡池)", re.I)  # “庄方宜 专武”“庄方宜的 UP 卡池”中间的空格
KIND_WORD = re.compile(r"(限定|武器|常驻|中坚|角色|其他|)(?:卡?池)?")  # 两款游戏里叫得出来的卡池类型，“池”可以不写
OWN_POOL = re.compile(r"的?(?:UP)?(?:限定|武器)?卡?池子?$", re.I)  # “庄方宜的卡池”：名字后面的这一截
MAX_NAME = 32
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
    return text is not None and ROLE_OPTION.fullmatch(text) is not None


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


def ending(game: str, wanted: PullsAsked) -> str:
    """按钮指令的结尾。按钮里放不了真的 @：看群友的记录时带编号，编号记着是谁、哪个角色。"""
    if wanted.at is not None:
        return f" #{code_for(game, wanted.at, wanted.role)}"
    return f" 角色{wanted.role}" if wanted.role is not None else ""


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
    name: str | None = None  # 不是卡池类型的那个词：只看谁的 UP 卡池，或者哪个卡池，由各游戏自己认
    page: int | None = None
    role: int | None = None
    refusal: str = ""  # 认不出要看谁时该回的话


def pulls_asked(asked: Asked, game: str, kinds: Collection[str]) -> PullsAsked | None:
    """读出抽卡记录指令后面写的内容；读不懂时是 None。kind 可能是另一款游戏的，或者根本没有的卡池类型。

    game 是编号所属的游戏，kinds 是它的卡池类型。@ 自己、点别人看自己的那张图的按钮，都是看自己的。
    """
    person = asked.mentions[0].id if asked.mentions else None
    if person is None and typed_mention(asked):
        return PullsAsked(refusal=MENTION_NOT_SEEN)
    if asked.message.files:
        return None
    if person is None and TYPED_NUMBER.fullmatch(asked.text):
        return PullsAsked(refusal=AT_TO_VIEW)
    if (found := PULLS.fullmatch(ROLE_FIRST.sub(r"\2 \1", BEFORE_POOL.sub("", asked.text)))) is None:
        return None
    what, page, role, code = found.groups()
    if what and not _could_be_name(what):
        return None
    if code is not None:
        if person is not None or what is None:
            return None
        if (member := member_of(game, code)) is None:
            return PullsAsked(refusal=CODE_EXPIRED)
        person, role = member
    kind, name = _kind_or_name(what, kinds) if what else (None, None)
    return PullsAsked(at=person if person != asked.sender.id else None, kind=kind, name=name, page=_number(page), role=_number(role))


def _kind_or_name(what: str, kinds: Collection[str]) -> tuple[str | None, str | None]:
    """（卡池类型，名字），只有一个有。这款游戏没有的类型照样返回，好告诉他有哪几类。"""
    if (word := KIND_WORD.fullmatch(what)) is None:
        return None, OWN_POOL.sub("", what)
    named = what if what.endswith("池") else f"{what}池"
    return next((kind for kind in kinds if word[1] and kind.startswith(word[1])), named), None


def _could_be_name(word: str) -> bool:
    """有字、不太长的才当名字去认；符号、一位数字、只写着第几页的当没发这条指令。外号有全是数字的，没人叫这个时由各游戏不回应。"""
    return len(word) <= MAX_NAME and re.search(r"[^\W_]", word) is not None and not re.fullmatch(r"第.*页|\d|更新", word)


def name_not_found(name: str, of: str) -> str:
    """没有叫这个名字的（of：干员，干员或武器），也没有这样的卡池。"""
    return NAME_NOT_FOUND.format(TYPED_NUMBER.sub("<id>", name), of)


def _plain(text: str) -> str:
    """名字里的标点、空格、大小写都不看。"""
    return re.sub(r"[\W_]+", "", text).casefold()


def _one_off(word: str, name: str) -> bool:
    """只写错了一个字。差一个字就是另一个卡池的不算：期数那样的数字，联合寻访和联动寻访那样的种类。"""
    wrong = [pair for pair in zip(word, name) if pair[0] != pair[1]]
    return len(word) == len(name) >= 4 and len(wrong) == 1 and not any(map(str.isdigit, wrong[0])) and not name.endswith("寻访")


def called(word: str, names: Iterable[str]) -> set[str]:
    """哪些卡池叫这个：一字不差的；没有就找名字里有这个词的；再没有就找只写错一个字的。"""
    word, plain = _plain(word), {name: _plain(name) for name in names}
    for fits in (word.__eq__, lambda name: len(word) > 1 and word in name, lambda name: _one_off(word, name)):
        if found := {name for name, text in plain.items() if fits(text)}:
            return found
    return set()


async def pools_called[P](
    word: str, pools: Sequence[P], names_of: Callable[[P], Sequence[str]], listed: Iterable[str], *, reason: str, own: bool, older: str,
) -> tuple[str, list[P]]:
    """（图的标题，记录里叫这个名字的卡池）。pools 是记录里的，先后不变；names_of 是它的名字，和它这种卡池的叫法；listed 是游戏里有过的。

    记录里没有时到此为止：游戏里有这个卡池的说记录里没有，后面接上 older；连这样的卡池都没有的说 reason。
    """
    if not (names := called(word, {*listed, *(name for pool in pools for name in names_of(pool))})):
        await answers.finish(reason, reply_to=True)
    found = [pool for pool in pools if not names.isdisjoint(names_of(pool))]
    shown = {names_of(pool)[0] for pool in found} or names
    title = "".join(shown.pop().split()) if len(shown) == 1 else _plain(word)  # 按钮的指令里也用它，中间不能有空格
    if not found:
        await answers.finish(("" if own else "对方的") + NOT_PULLED_IN.format(title) + older, reply_to=True)
    return title, found


def _number(text: str | int | None) -> int | None:
    return int(text) if text else None


def asks_pulls(game: str, kinds: Collection[str]) -> Rule:
    """抽卡记录的指令只收 pulls_asked 读得懂的写法。"""
    fits = glues(*kinds, mention=True)
    return lambda asked: fits(asked) and pulls_asked(asked, game, kinds) is not None
