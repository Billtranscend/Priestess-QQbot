"""平台发来的事件，读成插件用的样子。

平台时常缺字段、多字段：用不着的缺了不要紧，只有不知道在哪个聊天、是谁、是哪一条时才不要这个事件。
人和群只用 openid 认：同一个机器人看同一个人，在哪个群、私聊里都是这一个编号。
"""

from __future__ import annotations

import html
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal

from .api import Chat
from .gateway import Happened

Role = Literal["owner", "admin", "member", ""]
ROLES = ("owner", "admin", "member")
OPENID_LENGTH = 32

# 正文里的标记：@某人（两种写法）、频道、两种表情。@ 换成人，其余去掉。
MARKS = re.compile(r'(?P<everyone><@!?all>|<qqbot-at-everyone\s*/>)|<@!?(?P<at>\w+)>|<qqbot-at-user id="(?P<at2>\w+)"\s*/>'
                   r'|<#\w+>|<emoji:!?\w+>|<faceType=\d+,faceId="\d+",ext="[\w=]+">')
KINDS = {"image": "picture", "voice": "voice", "audio": "voice", "video": "video"}
NUDGE = 104  # 消息的种类：戳一戳。正文「某某戳了戳你」是平台写的，不是他说的话，不能当成他的回答


# ── 人、文件、消息 ─────────────────────────────────────────────

@dataclass(frozen=True, slots=True, eq=False)
class Person:
    """一个人。openid 相同就是同一个人，名字和身份各处给的可能不一样。"""

    id: str = field(repr=False)
    name: str = field(default="", repr=False)  # QQ 昵称
    card: str = field(default="", repr=False)  # 群名片
    role: Role = ""  # 不知道时是空的
    bot: bool = False

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Person) and other.id == self.id

    def __hash__(self) -> int:
        return hash(self.id)


@dataclass(frozen=True, slots=True)
class File:
    """消息里的图片、语音、视频或群文件。大图片也会以群文件的样子到达，靠文件名区分。"""

    kind: Literal["picture", "voice", "video", "file"]
    url: str = field(repr=False)
    name: str = field(default="", repr=False)
    size: int = 0


@dataclass(slots=True)
class Ticket:
    """回复一件事（一条消息、加好友、拉进群）的凭据：平台只让在一段时间里回复几次，回复不占主动消息的份额。"""

    chat: Chat
    id: str = field(repr=False)
    event: bool = False  # 不是消息，是一个可以回复的事件
    arrived: float = field(default_factory=time.time)
    used: int = 0
    group_only: bool = False  # 平台不让拿这条群里的消息在私聊里回他


@dataclass(frozen=True, slots=True)
class Quoted:
    """被引用的那条消息里的文件，和它是谁发的。

    平台给的副本没写是谁发的，但 QQ 引用时自动在最前面 @ 他，author 就是从那个 @ 来的；引用我的时是 None。
    有的引用不带副本，只说是哪一条（ref，和那条消息自己的 Message.ref 一样）。
    """

    files: tuple[File, ...]
    author: Person | None = None
    ref: str = field(default="", repr=False)


@dataclass(slots=True, eq=False)
class Message:
    """一条消息。开头 @ 我、引用时自动带上的 @ 已经去掉。"""

    ticket: Ticket
    sender: Person
    parts: list[str | Person] = field(repr=False)  # 正文：文字和被 @ 的人，照原来的次序
    files: tuple[File, ...] = ()
    quoted: Quoted | None = None
    sent_at: int = 0
    ref: str = field(default="", repr=False)  # 要引用它时用
    said: str = field(default="", repr=False)  # 他打的字，空白规整成一个空格；指令的写法统一之后也不变
    named: bool = False  # 回答里已经点过他的名

    def __post_init__(self) -> None:
        self.said = self.said or " ".join(self.text.split())

    @property
    def chat(self) -> Chat:
        return self.ticket.chat

    @property
    def in_group(self) -> bool:
        return self.ticket.chat.kind == "group"

    @property
    def text(self) -> str:
        """全部文字；@ 的地方断开，前后的字不会连成一个词。"""
        return " ".join(part.strip() for part in self.parts if isinstance(part, str)).strip()

    @property
    def mentions(self) -> list[Person]:
        """被 @ 的人（不含我），照次序，不重复。"""
        return list(dict.fromkeys(part for part in self.parts if isinstance(part, Person)))

    @property
    def about_others(self) -> bool:
        """问起了别人：@ 了别人，或者是在回复别人的消息时说的。回复别人时发的指令不算：说的还是他自己。"""
        quoted = self.quoted.author if self.quoted is not None and not self.said.startswith("/") else None
        return any(person not in (None, self.sender) for person in [*self.mentions, quoted])


# ── 别的事 ────────────────────────────────────────────────────

@dataclass(frozen=True, slots=True)
class Invited:
    """我进了一个群。"""

    ticket: Ticket
    by: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Removed:
    """我不在这个群了。"""

    chat: Chat


@dataclass(frozen=True, slots=True)
class MemberMoved:
    """有人进群、退群；平台没说是谁时 member 是空的。"""

    chat: Chat
    member: str = field(repr=False)
    joined: bool
    at: int


@dataclass(frozen=True, slots=True)
class Befriended:
    ticket: Ticket


@dataclass(frozen=True, slots=True)
class Unfriended:
    person: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class UnpromptedSwitched:
    """群里打开或关掉了「机器人主动发言」。"""

    chat: Chat
    allowed: bool


@dataclass(frozen=True, slots=True)
class ScopeChanged:
    """群里改了我能收到哪些消息。"""

    chat: Chat
    old: str
    new: str


Event = Message | Invited | Removed | MemberMoved | Befriended | Unfriended | UnpromptedSwitched | ScopeChanged


class Unreadable(Exception):
    """缺了要紧的字段。"""


def read(happened: Happened) -> Event | None:
    """这件事；用不着的事件是 None，读不懂的抛 Unreadable。"""
    if (reader := READERS.get(happened.type)) is None:
        return None
    if not isinstance(happened.data, dict):
        raise Unreadable("data")
    return None if happened.data.get("message_type") == NUDGE else reader(happened)


# ── 取字段 ────────────────────────────────────────────────────

def _needed(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise Unreadable(key)
    return value


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _moment(value: Any) -> int:
    """平台写的时间：消息里是年月日，别的事件里是秒数。没写或读不懂的当作现在。"""
    text = str(value)
    try:
        return int(text) if text.isdecimal() else int(datetime.fromisoformat(text).timestamp())
    except ValueError:
        return int(time.time())


def _person(raw: dict[str, Any], key: str) -> Person | None:
    """没写 openid 的不认：别的编号可能是名单自己的，认错了会把他的东西记到别人名下。"""
    if not (openid := raw.get(key)):
        return None
    role = raw.get("member_role")
    return Person(str(openid), str(raw.get("username") or ""), str(raw.get("member_nickname") or ""),
                  role if role in ROLES else "", bool(raw.get("bot")))


def _files(raw: Any) -> tuple[File, ...]:
    files = []
    for item in _dicts(raw):
        if not (url := str(item.get("url") or "")):
            continue
        kind = str(item.get("content_type") or "").split("/", 1)[0]
        size = item.get("size")
        files.append(File(KINDS.get(kind, "file"), url if "://" in url else f"https://{url}",
                          str(item.get("filename") or ""), size if isinstance(size, int) else 0))
    return tuple(files)


def _index(data: dict[str, Any], key: str) -> str:
    """平台给消息编的号，用来引用：message_scene.ext 里的 "msg_idx=…" 和 "ref_msg_idx=…"。"""
    scene = data.get("message_scene")
    ext = scene.get("ext") if isinstance(scene, dict) else None
    items = ext if isinstance(ext, list) else []
    return next((item[len(key) + 1 :] for item in items if isinstance(item, str) and item.startswith(f"{key}=")), "")


# ── 消息 ──────────────────────────────────────────────────────

def _message(happened: Happened, chat: Chat, sender: Person) -> Message:
    data = happened.data
    mentioned = _dicts(data.get("mentions"))
    listed = [item for item in mentioned if item.get("scope") != "all" and not item.get("is_you")]
    mine = {str(item.get(key)) for item in mentioned if item.get("is_you") and item.get("scope") != "all"
            for key in ("id", "member_openid") if item.get(key)}
    called = bool(mine) or happened.type == "GROUP_AT_MESSAGE_CREATE"
    parts, quoted = _addressed(_parts(str(data.get("content") or ""), listed, mine), _quoted(data), called)
    return Message(Ticket(chat, _needed(data, "id")), sender, parts, _files(data.get("attachments")), quoted,
                   _moment(data.get("timestamp")), _index(data, "msg_idx"))


def _parts(content: str, listed: list[dict[str, Any]], mine: set[str]) -> list[str | Person | None]:
    """正文拆成文字和人，我自己是 None；平台只写在名单里、正文里没有的人接在后面（别的机器人不算：一起 @ 了两个机器人）。"""
    people = {str(item[key]): person for item in listed if (person := _person(item, "member_openid")) is not None
              for key in ("id", "member_openid") if item.get(key)}
    parts: list[str | Person | None] = []
    end = 0
    for mark in MARKS.finditer(content):
        _add_words(parts, content[end : mark.start()])
        end = mark.end()
        openid = mark["at"] or mark["at2"]
        if mark["everyone"]:  # 以它开头的消息是通知，不是指令，照成员看到的写成字；写在后面的只是想让大家都看到
            parts.append(" " if any(isinstance(part, Person) or part and part.strip() for part in parts) else "@全体成员 ")
        elif openid is None:  # 表情和频道：前后的字不连成一个词
            parts.append(" ")
        elif openid in mine:
            parts.append(None)
        else:  # 手打的 <@123> 不是平台写的
            parts.append(people.get(openid) or (Person(openid) if len(openid) == OPENID_LENGTH else mark[0]))
    _add_words(parts, content[end:])
    return parts + [person for person in dict.fromkeys(people.values()) if person not in parts and not person.bot]


def _add_words(parts: list[str | Person | None], words: str) -> None:
    if words := html.unescape(words) if "&" in words else words:
        parts.append(words)


def _addressed(parts: list[str | Person | None], quoted: Quoted | None, called: bool) -> tuple[list[str | Person], Quoted | None]:
    """去掉 @ 我的，和引用时 QQ 自动加在最前面的那个 @，剩下的才是他说的话；那个 @ 说的是引用了谁。

    引用的是别的机器人、又没有叫我：后面的指令是发给它的，@ 留着，就不会当成给我的指令。
    """
    first = next((n for n, part in enumerate(parts) if not isinstance(part, str) or part.strip()), None)
    if quoted is not None and first is not None and isinstance(author := parts[first], Person):
        quoted = replace(quoted, author=author)
        if called or not author.bot:
            parts = parts[first + 1 :]
    return _joined(part for part in parts if part is not None), quoted


def _joined(parts: Iterable[str | Person]) -> list[str | Person]:
    """挨着的字接成一段（中间只隔着 @ 我的，还是一句话），开头的空白去掉。"""
    out: list[str | Person] = []
    for part in parts:
        if isinstance(part, str) and out and isinstance(out[-1], str):
            out[-1] += part
        else:
            out.append(part)
    if out and isinstance(out[0], str):
        out[0] = out[0].lstrip()
        if not out[0]:
            del out[0]
    return out


def _quoted(data: dict[str, Any]) -> Quoted | None:
    """引用的那条。平台给的副本有的原样带着编号；有的编号是 TMP_ 开头，原话写成「=== 消息 1 ===」那样的一段文字；也有不给副本的。

    群里设成“@ 时带上前十条”时，前面的聊天也照后一种附着，和引用分不开：当成引用也不耽误，要的只是里面的图。
    """
    copies, ref = _dicts(data.get("msg_elements")), _index(data, "ref_msg_idx")
    if not ref:
        return None
    copy = next((item for item in copies if item.get("msg_idx") == ref), copies[0] if copies else {})
    return Quoted(_files(copy.get("attachments")), ref=ref)


def _in_group(happened: Happened) -> Message:
    author = happened.data.get("author")
    sender = _person(author, "member_openid") if isinstance(author, dict) else None
    if sender is None:
        raise Unreadable("author")
    chat = Chat("group", _needed(happened.data, "group_openid"))
    return _message(happened, chat, sender)


def _in_private(happened: Happened) -> Message:
    author = happened.data.get("author")
    sender = _person(author, "user_openid") if isinstance(author, dict) else None
    if sender is None:
        raise Unreadable("author")
    return _message(happened, Chat("private", sender.id), sender)


# ── 别的事 ────────────────────────────────────────────────────

def _group(happened: Happened) -> Chat:
    return Chat("group", _needed(happened.data, "group_openid"))


def _invited(happened: Happened) -> Invited:
    return Invited(Ticket(_group(happened), happened.id, event=True), str(happened.data.get("op_member_openid") or ""))


def _moved(joined: bool) -> Callable[[Happened], MemberMoved]:
    return lambda happened: MemberMoved(_group(happened), str(happened.data.get("member_openid") or ""), joined,
                                        _moment(happened.data.get("timestamp")))


def _befriended(happened: Happened) -> Befriended:
    return Befriended(Ticket(Chat("private", _needed(happened.data, "openid")), happened.id, event=True))


def _switched(happened: Happened) -> UnpromptedSwitched:
    allowed = happened.data.get("allow_proactive_msg")
    if not isinstance(allowed, bool):  # 字符串 "false" 不能当成打开了
        raise Unreadable("allow_proactive_msg")
    return UnpromptedSwitched(_group(happened), allowed)


def _scope(happened: Happened) -> ScopeChanged:
    def word(key: str) -> str:
        """会写进日志：只认平台的枚举值那样的字。"""
        value = str(happened.data.get(key) or "")
        return value if re.fullmatch(r"[a-z_]{1,30}", value) else "unknown"

    return ScopeChanged(_group(happened), word("previous_recv_msg_setting"), word("recv_msg_setting"))


READERS: dict[str, Callable[[Happened], Event]] = {
    "GROUP_AT_MESSAGE_CREATE": _in_group,
    "GROUP_MESSAGE_CREATE": _in_group,
    "C2C_MESSAGE_CREATE": _in_private,
    "GROUP_ADD_ROBOT": _invited,
    "GROUP_DEL_ROBOT": lambda happened: Removed(_group(happened)),
    "GROUP_MEMBER_ADD": _moved(joined=True),
    "GROUP_MEMBER_REMOVE": _moved(joined=False),
    "FRIEND_ADD": _befriended,
    "FRIEND_DEL": lambda happened: Unfriended(_needed(happened.data, "openid")),
    "GROUP_BOT_PROACTIVE_MSG_CHANGE": _switched,
    "GROUP_BOT_RECV_SCOPE_CHANGE": _scope,
}
