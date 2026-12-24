"""发消息的规则。全机器人只有这里往平台发，所以平台的限制只在这里数。

- 回复：挂在成员的一条消息（或者加好友、拉进群的事件）上，一段时间里只能回几次，不占主动消息的份额；
- 主动发：群里要开着「机器人主动发言」，每个聊天、整个机器人一分钟各有上限；
- 平台不收的，照它的错误码办：这条不能再回复了，换一条或者主动发；别的，写得最简单再来一次。没等到回答的绝不再发。
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from .api import Chat, NotReached, Platform, PlatformError, Posted, Refused, Unclear
from .content import Card, Content, Everyone, Hints, Picture, Piece, card_body, cut, hints_body, without_links
from .events import Ticket
from .switch import Switch

# 每条消息能回几次。平台写的是 60 分钟，留一点余地：上传慢时不会越过去。
ANSWERS = {"group": 5, "private": 4}
ANSWER_SECONDS = 3500
KEPT_TICKETS = 4  # 每个人在每个聊天里留着最近几条，前一条的次数用完了接着用

MINUTE = 60.0
PER_CHAT = 18  # 平台：一个聊天一分钟 20 条主动消息
PER_BOT = 55  # 平台：整个机器人一分钟往群里主动发 60 条

# 平台的错误码，在它文档的「发送群聊消息」「发送单聊消息」两页
NO_UNPROMPTED = 40_034_105  # 这个群没开「机器人主动发言」
TOO_FAST = 40_034_100
LINK_REFUSED = 40_054_010
NOT_ANSWERABLE = {304_103, 40_034_005, 40_034_024, 40_034_025, 40_034_026, 40_034_027, 40_034_128}  # 这条过期了，或者次数用完了
SEQ_USED = 40_054_005  # 这个序号用过了，换下一个
# 再怎么写也不行：不是群成员、被禁言、群没了、不是好友、对方拒收
FINAL = {NO_UNPROMPTED, TOO_FAST, 40_034_101, 40_054_002, 40_054_003, 11_255, 40_054_004, 40_054_013}
TRY_AGAIN = {40_034_004, 40_054_006}  # 图没转存成、没查成是不是好友：平台让再试一次
PLATFORM_BROKE = range(50_000_000, 60_000_000)  # 平台自己出错，也让再试一次
POSTS_AT_MOST = 3  # 一条消息最多发这么多次：平台对反复被拒的调用会罚
BUSY_WAIT = 2.0  # 秒：回复赶上平台限流时等这么久再试：没开主动发言的群里，只有回复发得出去


class NotSent(Exception):
    """没发成。sent 是同一次里前面已经到了的那几条，code 是平台的错误码。

    unclear：没等到回答，可能已经到了，再发会重复；again：肯定没到，过一会儿再发也许就行；都不是：平台说不行。
    picture：是图没交上去，这一条还一个字都没发，去掉图可以马上再发。
    """

    def __init__(self, cause: PlatformError, sent: Sent, picture: bool = False) -> None:
        self.sent, self.code, self.picture = sent, cause.code, picture
        self.unclear = isinstance(cause, Unclear) and not picture
        self.again = isinstance(cause, NotReached) or isinstance(cause, Unclear) and picture or _busy(cause)
        super().__init__(f"code {cause.code}" if cause.code else str(cause) or type(cause).__name__)


def _busy(cause: PlatformError) -> bool:
    return (cause.code == TOO_FAST or cause.code in TRY_AGAIN or cause.code in PLATFORM_BROKE
            or getattr(cause, "status", None) == 429)


@dataclass(slots=True)
class Sent:
    """发出去的一次：可能是平台上的好几条。"""

    chat: Chat
    posted: list[Posted] = field(default_factory=list)


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600))  # 平台按北京时间算一天


# ── 能回复的消息 ─────────────────────────────────────────────────

def usable(ticket: Ticket) -> bool:
    return bool(ticket.id) and ticket.used < ANSWERS[ticket.chat.kind] and time.time() - ticket.arrived < ANSWER_SECONDS


class Tickets:
    """最近收到的消息：一条的次数用完了，就回复同一个人在同一个聊天里别的消息。绝不借用别人的。"""

    def __init__(self) -> None:
        self._kept: dict[tuple[Chat, str], deque[Ticket]] = {}
        self._cleaned_at = 0.0

    def note(self, person: str, ticket: Ticket) -> None:
        if (now := time.time()) - self._cleaned_at >= MINUTE:
            self._cleaned_at = now
            self._kept = {key: kept for key, kept in self._kept.items() if now - kept[-1].arrived < ANSWER_SECONDS}
        self._kept.setdefault((ticket.chat, person), deque(maxlen=KEPT_TICKETS)).append(ticket)

    def pick(self, to: Chat, ticket: Ticket | None, person: str) -> Ticket | None:
        """往这个聊天说话时挂在哪一条上；没有时是 None，只能主动发。他在群里问的，也可以私聊回他，次数一起算。"""
        own = [ticket] if ticket is not None and ticket.chat == to else []
        others = [ticket] if ticket is not None and to == Chat("private", person) and not ticket.event else []
        return next(filter(usable, [*own, *reversed(self._kept.get((to, person), ())), *others]), None)

    def forget(self, chat: Chat) -> None:
        self._kept = {key: kept for key, kept in self._kept.items() if key[0] != chat}


class Budget:
    """一分钟里最多这么多条主动消息；满了就等，不硬发。"""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._taken: deque[float] = deque()

    async def take(self) -> None:
        while True:
            now = time.monotonic()
            while self._taken and now - self._taken[0] >= MINUTE:
                self._taken.popleft()
            if len(self._taken) < self.limit:
                self._taken.append(now)
                return
            await asyncio.sleep(MINUTE - (now - self._taken[0]) + 0.05)

    @property
    def idle(self) -> bool:
        return not self._taken or time.monotonic() - self._taken[-1] >= MINUTE


# ── 发 ─────────────────────────────────────────────────────

class Outbox:
    def __init__(self, platform: Platform, switch: Switch) -> None:
        self.platform, self.switch = platform, switch
        self.tickets = Tickets()
        self.sending: dict[Chat, int] = {}  # 正在往这个聊天发的有几处（传图可能要好几秒）
        self._chats: dict[Chat, Budget] = {}
        self._bot = Budget(PER_BOT)
        self._uploads: dict[Picture, asyncio.Task[str]] = {}
        self._burst = _Burst()

    async def answer(self, to: Chat, content: Content, ticket: Ticket | None, person: str = "", *, quote: str = "",
                     only_answer: bool = False) -> Sent:
        """回答 person 的一条消息（ticket），quote 是要引用的消息。

        这条不能再回复了，就挂在他别的消息上，再没有就主动发一次；only_answer 时只认这一条，宁可不发。
        """
        return await self._send(to, content, _To(to, ticket, person, only_answer), quote)

    async def push(self, to: Chat, content: Content) -> Sent:
        """主动说。同一张图同时发往几个群时只上传一次，各群差不多同一刻收到。"""
        with self._burst_of(to):
            return await self._send(to, content, _To(to), "")

    async def recall(self, sent: Sent) -> None:
        """撤回这一次发的每一条。平台只让撤回约两分钟内的。"""
        for posted in sent.posted:
            if posted.id:
                await self.platform.recall(sent.chat, posted.id)

    def everyone_used(self, to: Chat) -> bool:
        """平台一个群一天只让 @全体 一次。"""
        return self.switch.marks.meta(f"everyone:{to.id}") == _today()

    async def _send(self, to: Chat, content: Content, on: _To, quote: str) -> Sent:
        sent = Sent(to)
        self.sending[to] = self.sending.get(to, 0) + 1
        try:
            for draft in self._drafts(to, content):
                if quote:
                    draft.body["message_reference"], quote = {"message_id": quote}, ""
                if draft.piece is not None and draft.piece.picture is not None:
                    await self._attach_picture(draft, on, sent)
                sent.posted.append(await self._one(draft, on))
        except PlatformError as e:
            raise NotSent(e, sent) from e
        finally:
            self.sending[to] -= 1
            if not self.sending[to]:
                del self.sending[to]
        return sent

    def _drafts(self, to: Chat, content: Content) -> Iterator[_Draft]:
        if isinstance(content, (Card, Hints)):
            yield _Draft(None, card_body(content) if isinstance(content, Card) else hints_body(content))
            return
        for piece in cut(content, to.kind == "group"):
            if piece.everyone and self.everyone_used(to):
                piece.words = [word for word in piece.words if not isinstance(word, Everyone)]
            if not piece.empty:
                yield _Draft(piece, piece.body(to.kind == "group"))

    async def _one(self, draft: _Draft, on: _To) -> Posted:
        for left in reversed(range(POSTS_AT_MOST)):
            hung = self._hang_on(on)
            if hung is None:
                await self._take_share(on.chat)
            else:
                hung.used += 1
            if draft.everyone:
                self.switch.marks.set_meta(f"everyone:{on.chat.id}", _today())  # 不管成不成，今天这一次都算用掉
            try:
                posted = await self.platform.post(on.chat, draft.body | _attached(hung))
            except Refused as e:
                if not left or not await self._another_way(on.chat, e, hung, draft):
                    raise
                logger.info(f"Outbox: refused ({e.code}), trying another way")
                continue
            if hung is None:
                self.switch.set(on.chat, True, "sent")
            return posted
        raise AssertionError("the last try returns or raises")

    def _hang_on(self, on: _To) -> Ticket | None:
        """这一次挂在哪条消息上；None 是主动发，不让主动发的当场拒绝。"""
        hung = self.tickets.pick(on.chat, on.ticket, on.person)
        if on.only_answer and (hung is None or hung is not on.ticket):
            raise Refused(400)
        if hung is None and not self.switch.allows(on.chat):
            raise Refused(403, NO_UNPROMPTED)
        return hung

    async def _another_way(self, to: Chat, refusal: Refused, hung: Ticket | None, draft: _Draft) -> bool:
        """被拒了还有没有别的办法。"""
        if refusal.code == NO_UNPROMPTED:
            self.switch.set(to, False, "send")
        if hung is not None and refusal.code in NOT_ANSWERABLE:
            hung.used = ANSWERS[hung.chat.kind]
            return True
        if refusal.code in FINAL or draft.simplified:
            return False
        if hung is not None and refusal.status == 429:
            await asyncio.sleep(BUSY_WAIT)
            return True
        if refusal.code == SEQ_USED:
            return hung is not None
        if refusal.status == 429 or refusal.code in TRY_AGAIN or refusal.code in PLATFORM_BROKE:
            return hung is not None  # 主动发的由调用方过一会儿再来
        return draft.simplify(refusal.code == LINK_REFUSED)

    async def _take_share(self, to: Chat) -> None:
        """占这一分钟主动消息的份额，满了就等。"""
        self._chats = {chat: budget for chat, budget in self._chats.items() if chat == to or not budget.idle}
        await self._chats.setdefault(to, Budget(PER_CHAT)).take()
        if to.kind == "group":
            await self._bot.take()

    # ── 图 ────────────────────────────────────────────────

    async def _attach_picture(self, draft: _Draft, on: _To, sent: Sent) -> None:
        self._hang_on(on)  # 不能发的先拦下，图就不用传了
        try:
            info = await self._upload(on.chat, draft.piece.picture, shared=on.ticket is None and not on.person)
        except PlatformError as e:
            raise NotSent(e, sent, picture=True) from e
        draft.body["media"] = {"file_info": info}

    async def _upload(self, to: Chat, picture: Picture, shared: bool) -> str:
        """交上一张图。同时推送到几个群的同一张只交一次：在哪个群交的，别的群也能用。"""
        if not shared:
            return await self._hand_in(to, picture)
        if (task := self._uploads.get(picture)) is None:
            task = self._uploads[picture] = asyncio.create_task(self._hand_in(to, picture))
            task.add_done_callback(lambda done: (self._uploads.pop(picture, None), done.cancelled() or done.exception()))
        return await asyncio.shield(task)  # 这个群不等了，别的群仍要用这次上传

    async def _hand_in(self, to: Chat, picture: Picture) -> str:
        """网址先让平台自己取，它取不到再下载了交内容。"""
        self._burst.uploads += 1
        if not picture.url:
            return await self.platform.upload(to, data=picture.data)
        try:
            return await self.platform.upload(to, url=picture.url)
        except PlatformError as e:
            logger.info(f"Outbox: the platform did not fetch a picture ({e}), sending it along")
            try:
                data = await self.platform.download(picture.url)
            except PlatformError:
                raise e from None  # 我们也取不到：平台说的才是原因
            return await self.platform.upload(to, data=data)

    # ── 一批推送 ──────────────────────────────────────────────

    @contextmanager
    def _burst_of(self, to: Chat) -> Iterator[None]:
        """同时往几个群发的算一批，最后一条发完时记一行：看得出各群是不是差不多同时收到。"""
        if to.kind != "group":
            yield
            return
        burst = self._burst = self._burst if self._burst.running else _Burst()
        burst.running += 1
        try:
            yield
            burst.arrived.append(time.monotonic() - burst.began)
        finally:
            burst.running -= 1
            if not burst.running and len(burst.arrived) > 1:
                logger.info(f"Outbox: {len(burst.arrived)} messages pushed to groups together: the first there after "
                            f"{burst.arrived[0]:.1f} s, the last after {burst.arrived[-1]:.1f} s, "
                            f"pictures uploaded {burst.uploads} times")


@dataclass(frozen=True, slots=True)
class _To:
    """发给哪个聊天，是在回答谁的哪一条。"""

    chat: Chat
    ticket: Ticket | None = None
    person: str = ""
    only_answer: bool = False


@dataclass(slots=True)
class _Burst:
    began: float = field(default_factory=time.monotonic)
    running: int = 0
    arrived: list[float] = field(default_factory=list)
    uploads: int = 0


@dataclass(slots=True)
class _Draft:
    """一条正在发的消息。平台不收时，换成最简单的写法再来一次。"""

    piece: Piece | None  # 卡片和推荐指令没有，只有写好的 body
    body: dict[str, Any]
    simplified: bool = False

    @property
    def everyone(self) -> bool:
        return self.piece is not None and self.piece.everyone

    def simplify(self, only_links: bool = False) -> bool:
        """网址不带链接；不引用，@ 写成名字，不 @全体。没有什么可改的是 False。"""
        before, self.simplified = repr(self.body), True
        if not only_links:
            self.body.pop("message_reference", None)
        if self.piece is None:
            self.body["markdown"] = {"content": without_links(self.body["markdown"]["content"])}
            return repr(self.body) != before
        self.piece.words = [without_links(word) if isinstance(word, str) else word
                            for word in self.piece.words if only_links or not isinstance(word, Everyone)]
        self.body.pop("markdown", None)
        self.body |= self.piece.body(real_mentions=only_links)
        return repr(self.body) != before and not self.piece.empty


def _attached(ticket: Ticket | None) -> dict[str, Any]:
    """让一条消息成为对它的回复；几次回复的序号不能一样。"""
    if ticket is None:
        return {}
    return {"event_id": ticket.id} if ticket.event else {"msg_id": ticket.id, "msg_seq": ticket.used}
