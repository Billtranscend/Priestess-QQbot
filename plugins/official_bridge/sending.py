"""还没搬到 priestess 的插件照 OneBot 的接口发消息，这里换成 priestess 的说法，由它往平台发。

插件给的是一条 OneBot 消息和一个编号。这里只认出三件事：发给哪个聊天、是在回答谁、要不要引用；回复挂在哪条消息上、
什么时候点名、限速、传图、被拒了换个写法，都归 priestess（answers.py、qq/outbox.py）。
"""

from __future__ import annotations

import base64
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from nonebot import logger
from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.adapters.onebot.v11.exception import ActionFailed
from nonebot.matcher import Matcher, current_event, current_matcher
from nonebot.message import run_preprocessor

from priestess import answers, bot
from priestess.qq.api import Chat
from priestess.qq.content import Card, Everyone, Hints, Mention, Part, Picture, escaped, mention_mark
from priestess.qq.events import Befriended, Invited
from priestess.qq.events import Message as Said
from priestess.qq.outbox import TOO_FAST, NotSent, Sent

from .idmap import IdMap

HEARD = 5000  # 留着最近这么多条收到的消息：平台只让回复一小时内的

_heard: OrderedDict[int, Said] = OrderedDict()  # OneBot 的消息编号 → 我们读的那一份


def hear(message_id: int, message: Said) -> None:
    """记下插件拿到的这个编号是哪条消息。"""
    _heard[message_id] = message
    while len(_heard) > HEARD:
        _heard.popitem(last=False)


def _about() -> Said | Invited | Befriended | None:
    """正在回答的是哪一条。

    绑定、导入办完以后才来的通知，在自己的任务里发：插件把当时那条消息设成 NoneBot 的当前事件，就算回答它。
    """
    said = _heard.get(getattr(current_event.get(None), "message_id", None) or 0)
    return said or answers.current.get(None)


def _wants(matcher: Matcher | None) -> dict[str, Any]:
    """插件写在元数据 extra 里的开关：mention_asker 为假，回答指令时不点名提问的人；passive_only，不能作为回复发出就不发。"""
    meta = matcher.plugin.metadata if matcher is not None and matcher.plugin is not None else None
    return meta.extra if meta is not None else {}


@run_preprocessor
async def _names_nobody(matcher: Matcher) -> None:
    """不点名的插件（图库）办这条消息：一开始就记上，它发按钮不经过这里。只旁听的不算，后面可能还有别的插件来答。"""
    about = answers.current.get(None)
    if isinstance(about, Said) and matcher.block and not _wants(matcher).get("mention_asker", True):
        about.named = True


# ── 发 ─────────────────────────────────────────────────────

async def send(idmap: IdMap, to: Chat, message: Any, wait: bool = True) -> Sent:
    """发一条 OneBot 消息。wait 见 Outbox.push。"""
    segments = _as_message(message)
    parts = [part for segment in segments if (part := _part(idmap, segment, to)) is not None]
    quoting = any(segment.type == "reply" for segment in segments)
    if not any(not isinstance(part, str) or part.strip() for part in parts):
        raise ActionFailed(status="failed", retcode=1200, msg="nothing to send", wording="消息为空")
    about = _about()
    if about is None:
        return await (bot.outbox.push(to, parts, wait=wait) if to.kind == "group" else answers.whisper(to.id, parts))
    if not isinstance(about, Said):  # 进群、加好友：能回复，但不是谁发的指令
        return await bot.outbox.answer(to, parts, about.ticket)
    if _wants(current_matcher.get(None)).get("passive_only"):
        return await bot.outbox.answer(to, parts, about.ticket, about.sender.id,
                                       quote=(about.ref or "") if quoting else "", only_answer=True)
    if about.chat != to and to.kind == "group":  # 在一个群里发指令，让我往别的群说话
        return await bot.outbox.answer(to, parts, about.ticket, about.sender.id)
    return await _answer(about, to, parts, reply_to=quoting)


async def send_card(idmap: IdMap, to: Chat, text: str, rows: list[list[Any]], mention: int | None = None) -> Sent:
    """一段 markdown，下面几排按钮；mention 是开头要 @ 的人的编号。"""
    if mention is not None and to.kind == "group":
        person = idmap.user_openid(mention)
        text = f"{mention_mark(person) if person else escaped('@' + _name(idmap, mention, to))} {text}"
    card, about = Card(text, rows), _about()
    if isinstance(about, Said) and about.chat == to:
        return await _answer(about, to, card)
    ticket = about.ticket if about is not None else None
    person = about.sender.id if isinstance(about, Said) else to.id if to.kind == "private" else ""
    return await bot.outbox.answer(to, card, ticket, person)


async def send_hints(to: Chat, text: str, commands: list[str]) -> Sent:
    """私聊里的一段话，下面列出点一下就发出去的指令。"""
    about = _about()
    return await bot.outbox.answer(to, Hints(text, commands), about.ticket if about is not None else None, to.id)


async def _answer(about: Said, to: Chat, content: Any, reply_to: bool = False) -> Sent:
    """在他问的地方回答；群里的指令，也可以私下说。"""
    token = answers.current.set(about)
    try:
        if to != about.chat:
            return await answers.whisper(to.id, content)
        return await answers.answer(content, reply_to=reply_to)
    finally:
        answers.current.reset(token)


def failed(error: NotSent) -> ActionFailed:
    """插件和它们用的那几个帮手（plugins/shared.py）认的样子。没等到平台回答的，错误码是 1。"""
    too_many = getattr(error.__cause__, "status", None) == 429  # 平台有几种错误码，说的都是请求太多
    code = 1 if error.unclear else TOO_FAST if too_many else error.code or 1
    out = ActionFailed(status="failed", retcode=code, msg=str(error), wording=str(error))
    out.nothing_sent = error.picture and not error.sent.posted  # 图没交上去，一个字都还没发：去掉图可以马上再发
    return out


# ── 从 OneBot 换过来 ───────────────────────────────────────────

def _as_message(message: Any) -> Message:
    if isinstance(message, Message):
        return message
    return Message(message if isinstance(message, (str, MessageSegment)) else [MessageSegment(**one) for one in message or ()])


def _part(idmap: IdMap, segment: MessageSegment, to: Chat) -> Part | None:
    data = segment.data
    if segment.type == "text":
        return str(data.get("text", ""))
    if segment.type == "at":
        return _mention(idmap, str(data.get("qq", "")), to)
    if segment.type == "image":
        return _picture(data.get("file") or data.get("url"))
    if segment.type != "reply":
        logger.debug(f"official bridge: a {segment.type} cannot be sent on the platform, left out")
    return None


def _mention(idmap: IdMap, number: str, to: Chat) -> Part:
    if number == "all":
        return Everyone() if to.kind == "group" else "@全体成员 "
    person = idmap.user_openid(int(number)) if number.isdigit() else None
    name = _name(idmap, int(number), to) if number.isdigit() else number
    return Mention(person, name) if person else f"@{name} "


def _name(idmap: IdMap, number: int, to: Chat) -> str:
    person = idmap.user_openid(number)
    return (idmap.name_of(person, to.id) if person else "") or str(number)


def _picture(file: Any) -> Picture:
    if isinstance(file, (bytes, bytearray)):
        return Picture(bytes(file))
    text = str(file or "")
    if text.startswith("base64://"):
        return Picture(base64.b64decode(text[len("base64://") :]))
    if text.startswith(("http://", "https://")):
        return Picture(url=text)
    path = Path(unquote(urlparse(text).path) if text.startswith("file://") else text)
    if text and path.is_file():
        return Picture(path.read_bytes())
    raise ActionFailed(status="failed", retcode=1200, msg="picture not readable", wording="文件读取失败")
