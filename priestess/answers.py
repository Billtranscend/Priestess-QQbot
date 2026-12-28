"""回答正在处理的那条消息。成员看到的规矩都在这里：

- 群里对一条指令的第一句回答点出问的人；他问的是别人时改成引用他的指令，看得出是谁问了谁；
- 图里 @ 不了人：后面跟着按钮的，由按钮那条带上这个 @，没有就过几秒补一句；
- 只有文字的回答里叫他接着发某条指令时，下面给那条指令的按钮（怎么认由 next_step 决定）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import NoReturn

from loguru import logger

from . import bot
from .qq.api import Chat
from .qq.content import Card, Content, Hints, Mention, has_picture, mention_mark, parts_of
from .qq.events import Befriended, Invited, Message
from .qq.outbox import NotSent, Sent

MENTION_WAIT = 4.0  # 秒：图后面这么久没有按钮带上 @，就单独补一句
MENTION_HOLD_MAX = 120.0  # 秒：这个群还有图在发（下一张还在上传）时最多再等这么久
START = "/"  # 群里的消息这样开头的才是指令
RESULT_OF = "以上是 {} 的结果"
RESULT = "以上是结果"
ASKED_SHOWN = 30  # 补的那一句里，指令最多写这么多字

current: ContextVar[Message | Invited | Befriended] = ContextVar("message being handled")
# （回答里的文字）-> 改成带按钮的一段，和按钮发不出时换用的文字；不用按钮时是 None
next_step: Callable[[str], tuple[Card, str] | None] = lambda words: None
answered: list[Callable[[Message], None]] = []  # 一次回答发出以后要做的事（buttons.py 在这里撤回选过的菜单）

_owed: dict[tuple[Chat, str], asyncio.Task[None]] = {}  # （群，成员）→ 图里没 @ 上他，等着补的那一句


class Finished(BaseException):
    """这条指令到此为止。不是 Exception：处理函数里接住各种错误的 except Exception 不会把它也接住。"""


async def answer(content: Content, *, at_sender: bool = False, reply_to: bool = False) -> Sent:
    """回答正在处理的那条消息；发不出去时抛 NotSent。指令的第一句回答自动 @ 问的人，问起别人的除外。

    at_sender：不管怎样都 @ 他。reply_to：让人看得出是回答谁的：@ 他；问起别人时、在私聊里引用他的话。
    """
    about = current.get()
    if not isinstance(about, Message):
        return await bot.outbox.answer(about.ticket.chat, content, about.ticket)
    if not reply_to and (step := _step(content, about.sender.id)) is not None:
        card, content = step
        if (sent := await _offered(_to(about, card, at_sender=True))) is not None:
            return sent
    return await _to(about, content, at_sender=at_sender, reply_to=reply_to)


async def finish(content: Content | None = None, *, at_sender: bool = False, reply_to: bool = False) -> NoReturn:
    """回答，然后结束这条指令。"""
    if content is not None:
        await answer(content, at_sender=at_sender, reply_to=reply_to)
    raise Finished


@contextmanager
def answering(about: Message) -> Iterator[None]:
    """这里面说的话都算回答 about：事情在后台做完了，再回去告诉他。"""
    token = current.set(about)
    try:
        yield
    finally:
        current.reset(token)


async def push(group: str, content: Content, *, wait: bool = True) -> Sent:
    """主动发到一个群。发给很多群的，自己记着谁还没收到，wait 写假（见 Outbox.push）。"""
    return await bot.outbox.push(Chat("group", group), content, wait=wait)


async def whisper(person: str, content: Content) -> Sent:
    """私下对一个人说。正在回答他的群消息时算作对那条的回复，不占主动消息的份额。"""
    about, chat = current.get(None), Chat("private", person)
    ticket = about.ticket if isinstance(about, Message) and about.sender.id == person else None
    if (step := _step(content, person)) is not None:
        card, content = step
        if (sent := await _offered(bot.outbox.answer(chat, card, ticket, person))) is not None:
            return sent
    return await bot.outbox.answer(chat, content, ticket, person)


# ── 点出问的人 ─────────────────────────────────────────────────

async def _to(about: Message, content: Content, *, at_sender: bool = False, reply_to: bool = False) -> Sent:
    owed = isinstance(content, Card) and _take_owed(about)  # 前面那张图欠他的 @，按钮这条带上
    quote = reply_to and bool(about.ref) and (about.about_others or not about.in_group)
    if about.in_group:
        first = not about.about_others and not about.named and about.said.startswith(START)
        content = _named(about, content, at_sender or owed, not quote and (reply_to or first))
    try:
        sent = await bot.outbox.answer(about.chat, content, about.ticket, about.sender.id, quote=about.ref if quote else "")
    except NotSent:
        if owed:
            _owe_mention(about)
        raise
    if about.in_group:
        about.named |= _names(content, about.sender.id)
        if _shows_only_a_picture(content):
            _owe_mention(about)
    for then in answered:
        then(about)
    return sent


def _names(content: Content, person: str) -> bool:
    if isinstance(content, Card):
        return content.text.startswith(mention_mark(person))
    return Mention(person) in parts_of(content)


def _asker(about: Message) -> Mention:
    return Mention(about.sender.id, bot.people.name_of(about.sender.id, about.chat.id) or about.sender.name)


def _named(about: Message, content: Content, always: bool, unless_others: bool) -> Content:
    """开头点出问的人。always：不管怎样都点；unless_others：已经以 @ 开头的（多半是 @ 着别人）就不点。"""
    if isinstance(content, Hints) or not (always or unless_others):
        return content
    if isinstance(content, Card):
        mark = mention_mark(about.sender.id)
        return content if content.text.startswith(mark) else replace(content, text=f"{mark} {content.text}")
    asker, parts = _asker(about), parts_of(content)
    leading = next((part for part in parts if not isinstance(part, str) or part.strip()), None)
    return parts if leading == asker or isinstance(leading, Mention) and not always else [asker, *parts]


# ── 图里 @ 不了人 ────────────────────────────────────────────────

def _shows_only_a_picture(content: Content) -> bool:
    """最后一条是图，而且除了 @ 没有别的话：这个 @ 成员看不到。"""
    parts = parts_of(content)
    return (has_picture(parts) and any(isinstance(part, Mention) for part in parts)
            and not any(isinstance(part, str) and part.strip() for part in parts))


def _take_owed(about: Message) -> bool:
    """还欠着他一个 @ 的话，不再单独补了，由这一条带上。"""
    if (owed := _owed.pop((about.chat, about.sender.id), None)) is None:
        return False
    owed.cancel()
    return True


def _owe_mention(about: Message) -> None:
    _take_owed(about)
    key = (about.chat, about.sender.id)
    _owed[key] = asyncio.create_task(_mention_late(about, key))


async def _mention_late(about: Message, key: tuple[Chat, str]) -> None:
    """单独补一句 @，说明上面是他要的结果。这个群还有图在发时等它们发完，让 @ 落在最后。"""
    await asyncio.sleep(MENTION_WAIT)
    waited = 0.0
    while bot.outbox.sending.get(about.chat) and waited < MENTION_HOLD_MAX:
        while bot.outbox.sending.get(about.chat) and waited < MENTION_HOLD_MAX:
            await asyncio.sleep(0.2)
            waited += 0.2
        await asyncio.sleep(MENTION_WAIT)
        waited += MENTION_WAIT
    _owed.pop(key, None)
    words = RESULT_OF.format(about.said[:ASKED_SHOWN]) if about.said.startswith(START) else RESULT
    try:
        await bot.outbox.answer(about.chat, [_asker(about), words], about.ticket, about.sender.id)
    except NotSent as e:
        logger.info(f"Answers: the mention after a picture was not sent ({e})")


# ── 接着发哪条指令 ───────────────────────────────────────────────

def _step(content: Content, person: str) -> tuple[Card, Content] | None:
    """只有文字、至多 @ 了他的话，是叫他接着发某条指令的：带按钮的一段，和按钮发不出时换用的。"""
    if isinstance(content, (Card, Hints)):
        return None
    parts = parts_of(content)
    if any(not isinstance(part, str) and part != Mention(person) for part in parts):
        return None
    if (step := next_step("".join(part for part in parts if isinstance(part, str)).strip())) is None:
        return None
    card, words = step
    return card, [*(part for part in parts if not isinstance(part, str)), words]


async def _offered(sending: Awaitable[Sent]) -> Sent | None:
    """发带按钮的那一段。肯定没发成时是 None，改发文字；没等到回答的照样抛出，多半已经到了。"""
    try:
        return await sending
    except NotSent as e:
        if e.unclear:
            raise
        logger.info(f"Answers: next-step buttons not sent ({e}); the plain words are used")
        return None


# ── 问一句，等他回答 ─────────────────────────────────────────────

RETRIES = 2  # 答得不对时再问几次
_waiting: dict[tuple[Chat, str], asyncio.Future[str]] = {}  # （聊天，成员）→ 等着的回答


def takes(message: Message) -> bool:
    """正等着他说话的话，就把这条收下，不再当指令。看和收之间不能让出：他连着发两条时，只有前一条是回答。"""
    waiting = _waiting.get((message.chat, message.sender.id))
    if waiting is None or waiting.done():
        return False
    waiting.set_result(message.text)
    return True


async def ask(question: Content, right: Callable[[str], bool], *, seconds: float, late: str, again: str = "",
              used_up: str = "", privately: bool = False) -> str | None:
    """发出问题，返回他接下来说的话。答得不对就说 again，再给他 seconds 秒。

    等不到时说 late，RETRIES 次以后还不对时说 used_up（空的就不说），都返回 None。
    privately：指令是在群里发的，问和答都换到他的私聊里。
    """
    await _say(question, privately)
    for first in ("", *[again] * RETRIES):
        if (said := await _next_words(seconds, first, privately)) is None:
            await _say(late, privately)
            return None
        if right(said):
            return said
    await _say(used_up, privately)
    return None


async def _say(content: Content, privately: bool) -> None:
    if not content:
        return
    try:
        await (whisper(current.get().sender.id, content) if privately else answer(content))
    except NotSent as e:
        if not e.unclear:  # 没等到平台的回答，多半已经到了：照样等他回话
            raise


async def _next_words(seconds: float, first: str, privately: bool) -> str | None:
    """他接下来说的话，等不到是 None。first 是先对他说的一句，还没发到就开始听：他可能回得比它快。

    同一条指令连点两下就会问他两遍，他答的是后一遍：前一条指令到此为止，什么也不说。
    """
    about = current.get()
    person = about.sender.id if isinstance(about, Message) else about.ticket.chat.id
    key = (Chat("private", person) if privately else about.ticket.chat, person)
    if (earlier := _waiting.get(key)) is not None and not earlier.done():
        earlier.set_exception(Finished())
    waiting = _waiting[key] = asyncio.get_running_loop().create_future()
    try:
        await _say(first, privately)
        async with asyncio.timeout(seconds):
            return await waiting
    except TimeoutError:
        return None
    finally:
        if _waiting.get(key) is waiting:
            del _waiting[key]
