"""发消息的规则。全机器人只有这里往平台发，所以平台的限制只在这里数。

- 回复：挂在成员的一条消息（或者加好友、拉进群的事件）上，一段时间里只能回几次，不占主动消息的份额；
- 主动发：群里要开着「机器人主动发言」，每个聊天、整个机器人一分钟各有上限；
- 平台不收的，照它的错误码办：它自己出错、说请求太多的，隔一会儿原样再来（交图、撤回也是），序号不变，平台靠它去重；
  这条不能再回复了，换一条或者主动发；别的，写得最简单再来一次。没等到回答的绝不再发。
"""

from __future__ import annotations

import asyncio
import random
import time
from collections import Counter, deque
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import Enum, auto
from functools import partial
from typing import Any

from loguru import logger

from .api import Chat, NotReached, Platform, PlatformError, Posted, Refused, Unclear
from .content import Card, Content, Everyone, Hints, Picture, Piece, card_body, cut, has_picture, hints_body, without_links
from .events import Ticket
from .switch import Switch

# 每条消息能回几次。平台写的是 60 分钟，留一点余地：上传慢时不会越过去。
ANSWERS = {"group": 5, "private": 4}
ANSWER_SECONDS = 3500
KEPT_TICKETS = 4  # 每个人在每个聊天里留着最近几条，前一条的次数用完了接着用

MINUTE = 60.0
PER_CHAT = 18  # 平台：一个聊天一分钟 20 条主动消息
PER_BOT = 55  # 平台：整个机器人一分钟往群里主动发 60 条

# 平台的错误码，在它文档的「接口调用指南」「发送群聊消息」「发送单聊消息」三页
NO_UNPROMPTED = 40_034_105  # 这个群没开「机器人主动发言」
TOO_FAST = 40_034_100  # 主动消息发得太快
TOO_MANY = {40_011_003, 40_023_001, 40_034_133}  # 请求太多，和 HTTP 429 一样
LINK_REFUSED = 40_054_010
# 这条过期了，或者次数用完了，或者不让回复
NOT_ANSWERABLE = {304_026, 304_027, 304_103, 40_034_005, 40_034_024, 40_034_025, 40_034_026, 40_034_027, 40_034_031, 40_034_036, 40_034_128}
SEQ_USED = {40_034_014, 40_054_005}  # 这个序号收到过了
# 再怎么写也不行：我不在群里、被禁言、群或人没了、不是好友、对方拒收、今天的条数用完了
FINAL = {NO_UNPROMPTED, TOO_FAST, 11_255, 11_293, 40_011_026, 40_011_028, 40_034_101, 40_034_145, 40_034_146,
         40_054_002, 40_054_003, 40_054_004, 40_054_008, 40_054_013, 40_054_016}
PICTURE_INVALID = {304_080, 850_026, 40_034_032}  # 不认图的凭据：多半是在别的群交的那一份，得自己交
TRY_AGAIN = {304_010, 40_034_004, 40_034_023, 40_034_141, 40_054_006}  # 图没转存成、没查成是不是好友：平台让再试一次
# 平台的入口自己没查成（token、权限），还没办到正事：文档说再来一次一般会好，最多一次。11200 它没写，跟着 HTTP 500 来
ONCE_MORE = {11_200, 11_242, 11_252, 11_263, 11_281}
PLATFORM_BROKE = range(50_000_000, 60_000_000)  # 平台自己出错，也让再试；说不准这一条收没收下
NOT_FETCHED = {408, 850_027, 40_093_001, 40_093_002, 40_093_007, 40_093_010, LINK_REFUSED}  # 平台自己没取到网址上的图
POSTS_AT_MOST = 3  # 一条消息最多发这么多次：平台对反复被拒的调用会罚
PAUSES = {1: 2.0, 2: 1.0}  # 还剩几次 → 原样再来之前等几秒，另加不到一秒的零头。平台要越隔越久
SHARED_SECONDS = 15.0  # 同一张图别的群正在交，最多等它这么久，等不到就自己交


class NoRoom(Refused):
    """我们自己这一分钟的名额用完了，没有去问平台。"""

    def __init__(self) -> None:
        super().__init__(429, TOO_FAST)


class NotSent(Exception):
    """没发成。sent 是同一次里前面已经到了的那几条，code 是平台的错误码。

    unclear：没等到回答，可能已经到了，再发会重复；again：肯定没到，过一会儿再发也许就行；都不是：平台说不行。
    too_fast：再发之前要等久一点，平台说发得太快了；no_room：是我们自己没有名额了，平台没有说什么。
    picture：图没交上去，或者回答时带图的这一条平台不收：还一个字都没发，去掉图可以马上再发。
    """

    def __init__(self, cause: PlatformError, sent: Sent, picture: bool = False) -> None:
        self.sent, self.code = sent, cause.code
        self.picture = picture and cause.code != NO_UNPROMPTED and not sent.posted
        self.unclear = not picture and _uncertain(cause)
        self.again = not (self.unclear or sent.posted) and _passing(cause)
        self.too_fast, self.no_room = _too_fast(cause), isinstance(cause, NoRoom)
        super().__init__(f"code {cause.code}" if cause.code else str(cause) or type(cause).__name__)


def _uncertain(cause: PlatformError) -> bool:
    """平台内部出错，即使给了错误码也不能确定消息没有送达。入口自己没查成的那一族不算：还没办到正事。"""
    return isinstance(cause, Unclear) or _broke(cause.code)


def _passing(cause: PlatformError) -> bool:
    """一时的毛病：没连上，或者平台这会儿办不了。"""
    return cause.code != NO_UNPROMPTED and (isinstance(cause, NotReached) or _busy(cause))


def _busy(cause: PlatformError) -> bool:
    return _too_fast(cause) or cause.code in TRY_AGAIN | ONCE_MORE or _broke(cause.code)


def _too_fast(cause: PlatformError) -> bool:
    return cause.code == TOO_FAST or cause.code in TOO_MANY or getattr(cause, "status", None) == 429


def _broke(code: int | None) -> bool:
    """平台说是它自己出错。没给错误码的先挡住：不是整数的，range 会拿一千万个数挨个去比，整个机器人停住三分之一秒。"""
    return isinstance(code, int) and code in PLATFORM_BROKE


async def _twice[T](ask: Callable[[], Awaitable[T]]) -> T:
    """一时的毛病隔一会儿再来一次。只给多来一次也没关系的事用：交图，撤回。"""
    try:
        return await ask()
    except PlatformError as e:
        if not _passing(e):
            raise
    await asyncio.sleep(PAUSES[POSTS_AT_MOST - 1] + random.random())
    return await ask()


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
        aside = ticket is not None and to == Chat("private", person) and not ticket.event and not ticket.group_only
        others = [ticket] if aside else []
        return next(filter(usable, [*own, *reversed(self._kept.get((to, person), ())), *others]), None)

    def forget(self, chat: Chat) -> None:
        self._kept = {key: kept for key, kept in self._kept.items() if key[0] != chat}


class Budget:
    """一分钟里最多这么多条主动消息，满了不硬发。booked 是占好了还没发的：图还在传。"""

    def __init__(self, limit: int) -> None:
        self.limit, self.booked, self._queueing = limit, 0, 0
        self._spent: deque[float] = deque()

    @property
    def free_in(self) -> float:
        """还要几秒才有名额，现在就有是 0。"""
        now = time.monotonic()
        while self._spent and now - self._spent[0] >= MINUTE:
            self._spent.popleft()
        if len(self._spent) + self.booked < self.limit:
            return 0
        return MINUTE - (now - self._spent[0]) + 0.05 if self._spent else 1  # 全都占好了，一条也还没发

    def spend(self) -> None:
        self._spent.append(time.monotonic())

    async def take(self) -> None:
        """占一份，满了就等到有。"""
        self._queueing += 1
        try:
            while wait := self.free_in:
                await asyncio.sleep(wait)
            self.spend()
        finally:
            self._queueing -= 1

    @property
    def idle(self) -> bool:
        """可以不再记着了。还有人等着的不行：丢掉重新数的话，等着的和新来的各数各的，会超。"""
        return not (self.booked or self._queueing) and (not self._spent or time.monotonic() - self._spent[-1] >= MINUTE)


# ── 发 ─────────────────────────────────────────────────────

class Outbox:
    def __init__(self, platform: Platform, switch: Switch) -> None:
        self.platform, self.switch = platform, switch
        self.tickets = Tickets()
        self.sending: Counter[Chat] = Counter()  # 正在往这个聊天发图的有几处：上传可能要好几秒
        self._chats: dict[Chat, Budget] = {}
        self._bot = Budget(PER_BOT)
        self._uploads: dict[Picture, asyncio.Task[str]] = {}
        self._burst = _Burst()

    async def answer(self, to: Chat, content: Content, ticket: Ticket | None, person: str = "", *,
                     quote: str = "") -> Sent:
        """回答 person 的一条消息（ticket），quote 是要引用的消息。

        这条不能再回复了，就挂在他别的消息上，再没有就主动发一次。
        """
        return await self._send(to, content, _To(to, ticket, person), quote)

    async def push(self, to: Chat, content: Content, *, wait: bool = True) -> Sent:
        """主动说。同一张图同时发往几个群时只上传一次，各群差不多同一刻收到。

        这一分钟的名额用完了就等到有。wait 为假时当场退回（NotSent.too_fast），不在这里排队：发给很多群的，调用方自己记着
        谁还没收到，过一会儿（room_in）再来，这中间重启了也不会丢。
        """
        with self._burst_of(to):
            return await self._send(to, content, _To(to, waits=wait), "")

    def room_in(self) -> float:
        """往群里主动说，还要几秒才有名额；现在就有是 0。"""
        return self._bot.free_in

    async def recall(self, sent: Sent) -> None:
        """撤回这一次发的每一条。平台只让撤回约两分钟内的。"""
        for posted in sent.posted:
            if posted.id:
                await _twice(partial(self.platform.recall, sent.chat, posted.id))

    def everyone_used(self, to: Chat) -> bool:
        """平台一个群一天只让 @全体 一次。"""
        return self.switch.marks.meta(f"everyone:{to.id}") == _today()

    async def _send(self, to: Chat, content: Content, on: _To, quote: str) -> Sent:
        sent, picture = Sent(to), has_picture(content)
        self.sending[to] += picture
        try:
            if not on.waits:
                self._book(on)
            for draft in self._drafts(to, content):
                if quote:
                    draft.body["message_reference"], quote = {"message_id": quote}, ""
                sent.posted.append(await self._with_picture(draft, on, sent))
        except PlatformError as e:
            # 图交上去了，带着它的这一条平台说不收：在回答谁的话，去掉图还说得出。推送的不算，调用方会带着图再来；
            # 平台自己坏了的也不算，说不准收没收下，这时再说别的多半也不行
            words_go = not (isinstance(e, Unclear) or e.code in FINAL or _too_fast(e) or _broke(e.code))
            raise NotSent(e, sent, picture=bool(picture and on.answering and words_go and not sent.posted)) from e
        finally:
            self._give_back(on)
            self.sending[to] -= picture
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

    async def _with_picture(self, draft: _Draft, on: _To, sent: Sent) -> Posted:
        """一条：有图的先交图。"""
        if draft.piece is None or draft.piece.picture is None:
            return await self._one(draft, on, sent)
        await self._attach_picture(draft, on, sent, shared=not on.answering)
        try:
            return await self._one(draft, on, sent)
        except Refused as e:
            if e.code not in PICTURE_INVALID:
                raise
        await self._attach_picture(draft, on, sent, shared=False)
        return await self._one(draft, on, sent)

    async def _one(self, draft: _Draft, on: _To, sent: Sent) -> Posted:
        next_time, hung, attached = _Next.CHANGED, None, {}
        for left in reversed(range(POSTS_AT_MOST)):
            if next_time is _Next.CHANGED:
                hung = self._hang_on(on)
                if hung is None:
                    await self._take_share(on)
                else:
                    hung.used += 1
                attached = _attached(hung)  # 现在就定下：原样再来时，同一条消息的另一句回答可能已经用了下一个序号
            if hung is None:
                self._may_push(on.chat)  # 等名额或等重试的时候可能关了
            news = self.switch.version(on.chat)
            try:
                posted = await self._post(draft, on.chat, attached)
            except Refused as e:
                if e.code == NO_UNPROMPTED:
                    self.switch.set(on.chat, False, "send", since=news)
                    raise
                if "msg_seq" not in attached and _uncertain(e):
                    raise NotSent(e, sent) from e  # 没有去重序号，去掉图或 @全体 再说也会重复
                if next_time is _Next.SAME and e.code in SEQ_USED:
                    return Posted("")  # 上一次说没收下，其实收下了
                next_time = self._another_way(on.chat, e, hung, draft, bool(sent.posted))
                if not left or next_time is _Next.NONE or left == 1 and e.code in ONCE_MORE:
                    raise
                logger.info(f"Outbox: refused ({e.code or e.status}), trying another way")
                if next_time is _Next.SAME:
                    await asyncio.sleep(PAUSES[left] + random.random())
                elif left == 1 and e.code in NOT_ANSWERABLE and self.switch.allows(on.chat):
                    on = _To(on.chat, waits=on.waits)  # 只剩一次了：不再挨条试，直接说
                continue
            if hung is None:
                self.switch.set(on.chat, True, "sent", since=news)
            return posted
        raise AssertionError("the last try returns or raises")

    async def _post(self, draft: _Draft, to: Chat, attached: dict[str, Any]) -> Posted:
        body, refused = draft.body | attached, False
        try:
            try:
                return await self.platform.post(to, body)
            except NotReached:
                if "msg_seq" not in attached:  # 主动发的由调用方再来
                    raise
                return await self.platform.post(to, body)  # 回答连都没连上，一定没到：原样再来一次
        except Refused as e:
            refused = e.code == NO_UNPROMPTED
            raise
        finally:
            if draft.everyone and not refused:  # 不管成不成，今天这一次都算用掉；没开主动发言的，一个字也没发
                self.switch.marks.set_meta(f"everyone:{to.id}", _today())

    def _hang_on(self, on: _To) -> Ticket | None:
        """这一次挂在哪条消息上；None 是主动发，不让主动发的当场拒绝。"""
        hung = self.tickets.pick(on.chat, on.ticket, on.person)
        if hung is None:
            self._may_push(on.chat)
        return hung

    def _may_push(self, to: Chat) -> None:
        if not self.switch.allows(to):
            raise Refused(403, NO_UNPROMPTED)

    def _another_way(self, to: Chat, refusal: Refused, hung: Ticket | None, draft: _Draft, begun: bool) -> _Next:
        """被拒了还有没有别的办法。"""
        if hung is not None and (refusal.code in NOT_ANSWERABLE or hung.event and refusal.code in SEQ_USED):
            # 事件的回复没有序号，平台说这个序号收到过，就是只让回复它一次
            if hung.chat == to:
                hung.used = ANSWERS[to.kind]
            else:  # 只是不让拿群里的消息在私聊里回他，群里照样能回
                hung.group_only = True
            return _Next.CHANGED
        if _busy(refusal):
            if hung is not None or begun:
                return _Next.SAME
            # 主动发的由调用方过一会儿再来；带 @全体 的它不敢再发（今天只有一次），去掉这个 @ 马上再说
            return _Next.CHANGED if draft.everyone and draft.simplify() else _Next.NONE
        if refusal.code in FINAL | PICTURE_INVALID or draft.simplified:
            return _Next.NONE
        if refusal.code in SEQ_USED:
            return _Next.NONE if hung is None else _Next.CHANGED
        return _Next.CHANGED if draft.simplify(refusal.code == LINK_REFUSED) else _Next.NONE

    # ── 主动消息的名额 ─────────────────────────────────────────

    def _budgets(self, to: Chat) -> list[Budget]:
        self._chats = {chat: budget for chat, budget in self._chats.items() if chat == to or not budget.idle}
        own = self._chats.setdefault(to, Budget(PER_CHAT))
        return [own, self._bot] if to.kind == "group" else [own]

    def _book(self, on: _To) -> None:
        """不等的：名额一开始就占好，没有就当场退回。图还要传几秒，这时别处看得到还剩多少。"""
        budgets = self._budgets(on.chat)
        self._may_push(on.chat)
        if any(budget.free_in for budget in budgets):
            raise NoRoom
        for budget in budgets:
            budget.booked += 1
        on.booked = True

    def _give_back(self, on: _To) -> None:
        if on.booked:
            on.booked = False
            for budget in self._budgets(on.chat):
                budget.booked -= 1

    async def _take_share(self, on: _To) -> None:
        """现在要发了：占好的用掉，没有占好的等到有。"""
        if on.booked:
            self._give_back(on)
            for budget in self._budgets(on.chat):
                budget.spend()
        else:
            for budget in self._budgets(on.chat):
                await budget.take()

    # ── 图 ────────────────────────────────────────────────

    async def _attach_picture(self, draft: _Draft, on: _To, sent: Sent, shared: bool) -> None:
        self._hang_on(on)  # 不能发的先拦下，图就不用传了
        upload = partial(self._upload, on.chat, draft.piece.picture, shared)
        try:
            info = await (_twice(upload) if on.answering else upload())  # 推送的由调用方过一会儿再来
        except PlatformError as e:
            raise NotSent(e, sent, picture=True) from e
        draft.body["media"] = {"file_info": info}

    async def _upload(self, to: Chat, picture: Picture, shared: bool) -> str:
        """交上一张图。同时推送到几个群的同一张只交一次：在哪个群交的，别的群也能用。"""
        if not shared:
            return await self._hand_in(to, picture)
        if (task := self._uploads.get(picture)) is None:
            self._burst.uploads += 1
            task = self._uploads[picture] = asyncio.create_task(self._hand_in(to, picture))
            task.add_done_callback(lambda done: (self._uploads.pop(picture, None), done.cancelled() or done.exception()))
            return await asyncio.shield(task)  # 这个群不等了，别的群仍要用这次上传
        try:
            async with asyncio.timeout(SHARED_SECONDS):
                return await asyncio.shield(task)
        except (PlatformError, TimeoutError):  # 多半是那个群自己的事（比如我已经不在里面）：各交各的，不能都跟着没有图
            self._burst.uploads += 1
            return await self._hand_in(to, picture)

    async def _hand_in(self, to: Chat, picture: Picture) -> str:
        """网址先让平台自己取，它取不到再下载了交内容。"""
        if not picture.url:
            return await self.platform.upload(to, data=picture.data)
        try:
            return await self.platform.upload(to, url=picture.url)
        except PlatformError as e:
            if isinstance(e, Refused) and e.status < 500 and not {e.code, e.status} & NOT_FETCHED:
                raise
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


class _Next(Enum):
    """被拒了，下一次怎么发。"""

    NONE = auto()  # 不发了
    SAME = auto()  # 原样再来，序号也不变
    CHANGED = auto()  # 换了写法，或者换一条来挂


@dataclass(slots=True)
class _To:
    """发给哪个聊天，是在回答谁的哪一条。"""

    chat: Chat
    ticket: Ticket | None = None
    person: str = ""
    waits: bool = True  # 只能主动说时，没有名额就等
    booked: bool = False

    @property
    def answering(self) -> bool:
        """有人在等这句话；不是的话是推送。"""
        return self.ticket is not None or bool(self.person)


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
