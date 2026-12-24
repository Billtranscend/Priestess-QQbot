"""平台来的每件事从这里进来。从读懂到交出去一步都不等：先到的先记、先问。

先后不能换：见过的不再管；先记下谁在哪（被封的人也记，要知道他还在不在）；能回复的留好凭据；最后才交出去。
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import replace

from loguru import logger

from . import events
from .api import Chat
from .events import (Befriended, Event, File, Invited, MemberMoved, Message, Removed, ScopeChanged, Unfriended,
                     UnpromptedSwitched)
from .gateway import Happened
from .outbox import Tickets
from .people import People
from .switch import Switch

SEEN_KEPT = 5000  # @ 我的一条消息可能分两种事件各来一次
FILES_KEPT = 2000  # 记着最近这么多条带图的消息，有大半天：回复它的人说的就是那张图，平台却不一定再给一份


class Inbox:
    """hand_on 接着办，不能阻塞；要一会儿才办完的，返回那个任务。blocked 说一个人是不是被封了：他说的话、他加好友，都不再往后交。"""

    def __init__(self, people: People, switch: Switch, tickets: Tickets, hand_on: Callable[[Event], asyncio.Task[None] | None],
                 blocked: Callable[[str], bool]) -> None:
        self.people, self.switch, self.tickets = people, switch, tickets
        self.hand_on, self.blocked = hand_on, blocked
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._files: OrderedDict[str, tuple[File, ...]] = OrderedDict()
        self._leaving: set[Chat] = set()  # 正在收拾的群

    def arrived(self, happened: Happened) -> None:
        try:
            event = events.read(happened)
        except events.Unreadable as e:
            logger.info(f"Inbox: {happened.type} without {e}, ignored")
            return
        if event is None or self._again(event):
            return
        if isinstance(event, Removed):
            self.gone(event.chat)
            return
        try:
            self._note(event)
        except sqlite3.Error as e:  # 只是记录：没记下来，他说的照样要回答
            logger.warning(f"Inbox: {type(event).__name__} not written down ({type(e).__name__})")
        if isinstance(event, Message):
            self._look_up_files(event)
        if self._from_blocked(event):
            return
        if isinstance(event, Message):
            self.tickets.note(event.sender.id, event.ticket)
        self.hand_on(event)

    def gone(self, chat: Chat) -> None:
        """我不在这个群了：平台的事件，或者每天查群时查出来的。各处收拾完这个群的东西再删它的记录：收拾时还要查得到它。"""
        if self.people.group(chat.id) is None:
            return
        logger.info(f"Inbox: no longer in {chat}, its records go")
        self.tickets.forget(chat)
        self._leaving.add(chat)
        if (clearing := self.hand_on(Removed(chat))) is None:
            self._forget(chat)
        else:
            clearing.add_done_callback(lambda _: self._forget(chat))

    def _forget(self, chat: Chat) -> None:
        if chat in self._leaving:  # 还没收拾完又拉我进去的，留着
            self._leaving.remove(chat)
            self.people.forget_group(chat.id)

    def _again(self, event: Event) -> bool:
        """这条消息已经来过了。"""
        if not isinstance(event, Message):
            return False
        if event.ticket.id in self._seen:
            return True
        self._seen[event.ticket.id] = None
        if len(self._seen) > SEEN_KEPT:
            self._seen.popitem(last=False)
        return False

    def _look_up_files(self, message: Message) -> None:
        """引用不带副本时，要的图从引用的那条原话里找。"""
        if message.ref and message.files:
            self._files[message.ref] = message.files
            if len(self._files) > FILES_KEPT:
                self._files.popitem(last=False)
        if (quoted := message.quoted) is not None and not quoted.files:
            message.quoted = replace(quoted, files=self._files.get(quoted.ref, ()))

    def _from_blocked(self, event: Event) -> bool:
        if isinstance(event, Message):
            return self.blocked(event.sender.id)
        return isinstance(event, Befriended) and self.blocked(event.ticket.chat.id)

    # ── 记下来 ─────────────────────────────────────────────────

    def _note(self, event: Event) -> None:
        match event:
            case Message():
                self._note_message(event)
            case MemberMoved():
                self._note_move(event)
            case Invited(ticket, by):
                self._leaving.discard(ticket.chat)
                self.people.touch_group(ticket.chat.id)
                if by:  # 拉我进来的人这时一定在群里；他在群里是什么身份没说
                    self.people.touch_person(by)
                    self.people.touch_member(ticket.chat.id, by, listed=True)
            case Befriended(ticket):
                self.people.touch_person(ticket.chat.id, friend=True)
            case Unfriended(person):
                self.people.unfriend(person)
            case UnpromptedSwitched(chat, allowed):
                if self.people.group(chat.id) is not None:
                    self.switch.set(chat, allowed, "event")
            case ScopeChanged(chat, old, new):
                logger.info(f"Inbox: {chat} receive scope {old} -> {new}")

    def _note_message(self, message: Message) -> None:
        """发言的人先记：他刚说了话，不能因为记别人出了错，还算他退了群。"""
        people, who = self.people, message.sender
        if not message.in_group:
            people.touch_person(who.id, who.name, friend=True)
            return
        group = message.chat.id
        people.touch_group(group)
        people.touch_person(who.id, who.name)
        if people.touch_member(group, who.id, who.role or None, who.card or who.name, seen=True, at=message.sent_at):
            logger.info(f"Inbox: a member on record as gone spoke in {message.chat}, counted as back")
        quoted = message.quoted.author if message.quoted is not None else None
        for person in [*message.mentions, *([quoted] if quoted is not None else [])]:
            if not person.bot:  # 群里别的人叫什么、是什么身份，只有 @ 到时平台才说
                people.touch_person(person.id, person.name)
                people.touch_member(group, person.id, person.role or None, person.card or person.name)

    def _note_move(self, moved: MemberMoved) -> None:
        way, chat = "joined" if moved.joined else "left", moved.chat
        if self.people.group(chat.id) is None:  # 我刚被移出、记录已经清掉的群，不能又为它记起来
            logger.info(f"Inbox: a member {way} a group not on record")
        elif not moved.member:
            logger.info(f"Inbox: somebody {way} {chat}, the event does not say who")
        elif moved.joined:
            back = self.people.joined(chat.id, moved.member, moved.at)
            logger.info(f"Inbox: a member joined {chat}{' again' if back else ''}")
        elif self.people.left(chat.id, moved.member, moved.at):
            logger.info(f"Inbox: a member left {chat}")
        else:
            logger.info(f"Inbox: a member left {chat} before joining it last, not noted")
