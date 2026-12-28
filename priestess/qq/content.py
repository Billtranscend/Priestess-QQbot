"""要发的内容，和它在平台上的样子。

插件给的是文字、图片、@、一段带按钮的话；这里切成平台一条一条的消息，写成请求。平台的规矩：
- 一条消息里只有文字和至多一张图，图和按钮不能在一条里；
- @ 只在 markdown 消息里是真的（点得开、有提醒），图片和普通文字里 @ 不了人；@全体 正好相反，只在普通文字里管用；
- 平台自己的标记（@某人、@全体、一点就发的指令）写在哪里都管用，所以别人写的字（昵称、动态正文）发出去之前要先弄成普通的字。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

ROWS, PER_ROW = 5, 5  # 平台一条消息最多这么多排按钮，每排这么多个
EVERYONE_MARK = "<qqbot-at-everyone />"
MARKS = re.compile(r"<(?=qqbot-|@)|@(?=everyone)")
LINK = re.compile(r"https?://[^\s<\[\\]+")  # 标记都以 < 或 [ 开头，反斜杠能抵消转义：到它们就停，后面的照样转义
REFUSED_LINK = re.compile(r"https?://[^\s]+|(?<![\w@])(?:[\w-]+\.)+[a-z]{2,}(?:/[^\s]*)?", re.I)

Button = tuple[str, str] | tuple[str, str, bool]  # 按钮上的字，点了发出的指令；第三项为 False 时只填进输入框


# ── 插件给的 ──────────────────────────────────────────────────

@dataclass(frozen=True, slots=True)
class Mention:
    """@ 一个人。写不了真的 @ 的地方写他的名字。"""

    person: str = field(repr=False)
    name: str = field(default="", repr=False, compare=False)


@dataclass(frozen=True, slots=True)
class Everyone:
    """@全体成员：只有当了群管理员才行，一个群一天一次。"""


@dataclass(frozen=True, slots=True)
class Picture:
    """一张图：内容，或者网址（平台自己去取）。"""

    data: bytes | None = field(default=None, repr=False)
    url: str = ""


@dataclass(frozen=True, slots=True)
class Card:
    """一段 markdown，下面几排按钮。text 里别人写的字要先过 escaped。"""

    text: str
    rows: Sequence[Sequence[Button]]


@dataclass(frozen=True, slots=True)
class Hints:
    """私聊里的一段 markdown，下面列出点一下就发出去的指令。平台的文档里没有它，实际能用。"""

    text: str
    commands: Sequence[str]


Word = str | Mention | Everyone
Part = Word | bytes | Picture
Content = Part | Card | Hints | Sequence[Part]


def parts_of(content: Content) -> list[Part]:
    """文字、图和 @，照次序；带按钮的那两种是整条发的，没有。"""
    if isinstance(content, (Card, Hints)):
        return []
    return [content] if isinstance(content, (str, bytes, Mention, Everyone, Picture)) else list(content)


def has_picture(content: Content) -> bool:
    return any(isinstance(part, (bytes, Picture)) for part in parts_of(content))


# ── 写成平台的样子 ──────────────────────────────────────────────

def mention_mark(person: str) -> str:
    return f'<qqbot-at-user id="{person}" />'


def harmless(text: str) -> str:
    """里面的平台标记换成全角的：看起来差不多，不再起作用。"""
    return MARKS.sub(lambda found: {"<": "＜", "@": "＠"}[found[0]], text)


def escaped(text: str) -> str:
    """普通文字放进 markdown 后照原样显示（在群里实测过）。网址不动：QQ 不处理网址里的转义。

    [ 用实体，反斜杠加 [ 或 ( 会被当成公式；] ( ) 不动；其余格式符号加反斜杠，$ 也是（成对时是公式）。
    """
    out, last = [], 0
    for link in LINK.finditer(text):
        out += [_escaped_words(text[last : link.start()]), link[0]]
        last = link.end()
    return "".join([*out, _escaped_words(text[last:])])


def _escaped_words(text: str) -> str:
    return "".join("&#91;" if c == "[" else "\\" + c if c in "\\`*_{}#+-.!>~|<$" else c for c in text)


def without_links(text: str) -> str:
    """平台不收的网址改成不带链接、也看得懂的写法。"""
    return REFUSED_LINK.sub(lambda link: re.sub(r"^https?://", "", link[0]).replace(".", "。"), text)


@dataclass(slots=True)
class Piece:
    """平台的一条消息：文字，和至多一张图。"""

    words: list[Word] = field(default_factory=list)
    picture: Picture | None = None

    @property
    def mentions(self) -> list[Mention]:
        return [word for word in self.words if isinstance(word, Mention)]

    @property
    def everyone(self) -> bool:
        return any(isinstance(word, Everyone) for word in self.words)

    @property
    def empty(self) -> bool:
        return self.picture is None and not self.plain()

    def plain(self, *, mentions: bool = True) -> str:
        """普通文字：@ 写成 @名字，mentions 为假时不写。"""
        out = []
        for word in self.words:
            if isinstance(word, str):
                out.append(harmless(word))
            elif isinstance(word, Everyone):
                out.append(f"{EVERYONE_MARK} ")
            elif mentions:
                out.append(f"@{harmless(word.name)} " if word.name else "")
        return "".join(out).strip()

    def markdown(self) -> str:
        return "".join(escaped(word) if isinstance(word, str) else f"{mention_mark(word.person)} "
                       for word in self.words if not isinstance(word, Everyone)).strip()

    def body(self, real_mentions: bool = True) -> dict[str, Any]:
        """请求里的内容；图的凭据交上去之后再填。"""
        if self.picture is not None:
            return {"msg_type": 7, "content": self.plain(mentions=False) or None}
        if self.mentions and real_mentions and not self.everyone:
            return {"msg_type": 2, "markdown": {"content": self.markdown()}}
        return {"msg_type": 0, "content": self.plain()}


def cut(content: Part | Sequence[Part], in_group: bool = True) -> list[Piece]:
    """切成一条一条：碰到第二张图就另起一条；挨着的两个一样的 @ 只留一个。"""
    pieces = [Piece()]
    for part in parts_of(content):
        if isinstance(part, bytes):
            part = Picture(part)
        if isinstance(part, Picture):
            if pieces[-1].picture is not None:
                pieces.append(Piece())
            pieces[-1].picture = part
        elif not (isinstance(part, Mention) and _last_word(pieces[-1].words) == part):
            pieces[-1].words.append(part)
    return [piece for whole in pieces for piece in (_apart(whole) if in_group else [whole]) if not piece.empty]


def _last_word(words: list[Word]) -> Word | None:
    return next((word for word in reversed(words) if not isinstance(word, str) or word.strip()), None)


def _apart(piece: Piece) -> list[Piece]:
    """图里写不了的分出去：@全体 先单独发；@ 着人还说了话的（比如角色列表下面的说明），话跟在图后面。

    只有 @ 没有话的图照旧一条：这个 @ 由后面的按钮消息带上，或者晚一点补上（见 answers.py）。
    """
    if piece.picture is None:
        return [piece]
    if piece.everyone:
        return [Piece(piece.words), Piece(picture=piece.picture)]
    if piece.mentions and piece.plain(mentions=False):
        return [Piece(picture=piece.picture), Piece(piece.words)]
    return [piece]


def card_body(card: Card) -> dict[str, Any]:
    """带按钮的消息。点一下就以他的名义发出那条指令；只填进输入框的，由他接着写完。"""
    rows = [{"buttons": [_button(f"{r}-{c}", *button) for c, button in enumerate(row[:PER_ROW])]}
            for r, row in enumerate(card.rows[:ROWS])]
    return {"msg_type": 2, "markdown": {"content": card.text}, "keyboard": {"content": {"rows": rows}}}


def _button(name: str, label: str, command: str, send: bool = True) -> dict[str, Any]:
    return {
        "id": name, "render_data": {"label": label, "visited_label": label, "style": 1},
        "action": {"type": 2, "permission": {"type": 2}, "data": command, "enter": send,
                   "unsupport_tips": f"请手动发送：{command}"},
    }


def hints_body(hints: Hints) -> dict[str, Any]:
    buttons = [{"render_data": {"label": command, "style": 2}, "action": {"type": 2}} for command in hints.commands]
    return {"msg_type": 2, "markdown": {"content": hints.text},
            "prompt_keyboard": {"keyboard": {"content": {"rows": [{"buttons": [button]} for button in buttons]}}}}
