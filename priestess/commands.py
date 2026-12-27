"""一条消息归谁办：指令和旁听的；还有进群、退群、加好友这样的事。

    @command("zmd开盒", "终末地开盒")
    async def box(asked: Asked, owner_id: MemberId, session: AsyncSession) -> None:
        await finish("……", at_sender=True)

    @on_message(90)
    def album(message: Message) -> Work | None:      归它的就返回接着要办的事
        return show(found) if (found := search(message.text)) else None

处理函数要什么就在参数里写什么：Asked（这条指令）、AsyncSession（这一次用的数据库会话，跑完就关）、provide() 登记过的类型。
指令后面要么没有了，要么隔着空白或者直接 @ 人；收别的写法的自己给 rule。

认消息时不等任何东西：归谁当场定下，归了谁的才起一个任务，各办各的，绝不排队：等人扫码的那条不能挡住他接着说的话。
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import re
import time
import typing
from collections import defaultdict
from collections.abc import Awaitable, Callable, Collection, Coroutine
from contextvars import copy_context
from dataclasses import dataclass, field
from functools import partial
from operator import itemgetter
from typing import Any, NamedTuple

from loguru import logger
from sqlalchemy.ext.asyncio import AsyncSession

from . import answers, bot
from .answers import START
from .qq.events import Event, Message, Person
from .qq.outbox import NotSent

FAILED = "处理这条指令时出错了，请稍后再试"
COMMAND_ORDER = 5  # 旁听的里排在这前面的先于指令，排在后面的只听没有指令要的消息
ROLE_WORD = re.compile(r"\s*角色\s*(\d+)(?=\s|$)")
ROLE_WORD_KEPT = re.compile(r"/\s*(?:森空岛|sk|切换|图库)", re.I)  # 指令自己带着“角色”二字，或者后面跟的是图的标题

Function = Callable[..., Awaitable[None]]
Rule = Callable[["Asked"], bool]
Work = Coroutine[Any, Any, None]  # 认下以后要办的事


@dataclass(slots=True, eq=False)
class Asked:
    """成员发来的一条指令。"""

    message: Message
    typed: str  # 他用的是哪个写法（不带斜杠）
    parts: list[str | Person] = field(repr=False)  # 指令后面的文字和 @ 的人

    @property
    def sender(self) -> Person:
        return self.message.sender

    @property
    def in_group(self) -> bool:
        return self.message.in_group

    @property
    def by_owner(self) -> bool:
        return self.message.sender.id in bot.owners

    @property
    def text(self) -> str:
        """指令后面的全部文字；@ 的地方断开。"""
        return " ".join(part.strip() for part in self.parts if isinstance(part, str)).strip()

    @property
    def mentions(self) -> list[Person]:
        return list(dict.fromkeys(part for part in self.parts if isinstance(part, Person)))

    @property
    def glued(self) -> str:
        """紧贴在指令后面的字：“/卫3”里的“3”，隔着空白的不算。"""
        first = self.parts[0] if self.parts and isinstance(self.parts[0], str) else ""
        return "" if first[:1].isspace() else first


def ends_cleanly(asked: Asked) -> bool:
    """“/欧非榜真好玩”是在说话，不是发指令。"""
    return not asked.glued


# ── 登记 ────────────────────────────────────────────────────

class Job(NamedTuple):
    name: str  # 日志里写的
    plugin: str
    work: Work


Look = Callable[[Message], Work | None]
Take = Callable[[Message], Job | None]


@dataclass(frozen=True, slots=True, eq=False)
class _Command:
    names: tuple[str, ...]
    function: Function
    wants: dict[str, Any]
    rule: Rule
    owners_only: bool
    names_asker: bool

    def take(self, message: Message) -> Job | None:
        """名字最长的那条指令算数，它不收也不再试短的：“/卫戍榜真好玩”不是“/卫”。"""
        asked = read(message, commands)
        if asked is None or commands[asked.typed] is not self:
            return None
        if self.owners_only and not asked.by_owner or not self.rule(asked):
            return None
        message.named = not self.names_asker
        return Job(f"/{asked.typed}", self.function.__module__, _called(self.function, self.wants, asked))


commands: dict[str, _Command] = {}  # 每个写法 → 指令
_listeners: list[tuple[int, Take]] = []
_told: dict[type, list[Function]] = defaultdict(list)
_providers: dict[Any, Callable[[Asked], Awaitable[Any]]] = {}
before: list[Callable[[str, Message], None]] = []  # 每次办之前叫一声（插件，消息）；出错不挡
after: list[Callable[[Job, Message, Exception | None, float], None]] = []  # 每次办完叫一声（哪件事，消息，没办成时是什么错，用了几秒）；出错不挡


def command(name: str, *aliases: str, rule: Rule = ends_cleanly, owners_only: bool = False,
            names_asker: bool = True) -> Callable[[Function], Function]:
    """names_asker 为假：第一句回答不自动 @ 问的人（图库）。"""
    def register(function: Function) -> Function:
        mine = _Command((name, *aliases), function, _wanted(function), rule, owners_only, names_asker)
        for word in mine.names:
            if commands.setdefault(word, mine) is not mine:
                raise ValueError(f"/{word} belongs to {commands[word].function.__module__} already")
        return function

    return register


def on_message(order: int) -> Callable[[Look], Look]:
    """旁听消息：按 order 从小到大问，认下的那条就归它，后面的不再问。"""
    def register(look: Look) -> Look:
        def take(message: Message) -> Job | None:
            return Job(look.__module__, look.__module__, work) if (work := look(message)) is not None else None

        _listeners.append((order, take))
        _listeners.sort(key=itemgetter(0))
        return look

    return register


def on_event(kind: type) -> Callable[[Function], Function]:
    """进群、退群、加好友这样的事（qq/events.py 里的类型）：登记了的都叫到，各做各的。"""
    return lambda function: _told[kind].append(function) or function


def provide(kind: Any, provider: Callable[[Asked], Awaitable[Any]]) -> None:
    """处理函数的参数写成 kind 时，由 provider 给出值。"""
    _providers[kind] = provider


def _wanted(function: Function) -> dict[str, Any]:
    hints = typing.get_type_hints(function, include_extras=True)
    wants = {name: hints.get(name) for name in inspect.signature(function).parameters}
    if unknown := [name for name, kind in wants.items() if kind not in (Asked, AsyncSession, *_providers)]:
        raise TypeError(f"{function.__module__}.{function.__name__}: nobody provides {', '.join(unknown)}")
    return wants


# ── 归谁 ────────────────────────────────────────────────────

def tidy(message: Message) -> None:
    """指令的几种写法先统一：打字的“@机器人名 /指令”去掉前面的名字；“角色2”换成各指令认的 -r 2（原话留在 said 里）。"""
    if not message.parts or not isinstance(message.parts[0], str):
        return
    first = message.parts[0].lstrip()
    if first.startswith("@"):
        for name in sorted(filter(None, bot.names), key=len, reverse=True):
            if first[1:].startswith(name) and first[1 + len(name) :].lstrip().startswith(START):
                first = first[1 + len(name) :].lstrip()
                message.said = message.said[message.said.index(START) :]
                break
    message.parts[0] = first
    if first.startswith(START) and not ROLE_WORD_KEPT.match(first):
        message.parts[:] = [ROLE_WORD.sub(r" -r \1", part) if isinstance(part, str) else part for part in message.parts]


def read(message: Message, names: Collection[str]) -> Asked | None:
    """names 里最长的那个对得上的名字，和它后面的。"""
    first = message.parts[0] if message.parts and isinstance(message.parts[0], str) else ""
    if not first.startswith(START):
        return None
    longest = min(len(first), 1 + max(map(len, names), default=0))
    typed = next((first[1:end] for end in range(longest, 1, -1) if first[1:end] in names), None)
    if typed is None:
        return None
    rest = first[1 + len(typed) :]
    return Asked(message, typed, [*([rest] if rest.strip() else []), *message.parts[1:]])


def whose(message: Message) -> Job | None:
    """依次问：先听的、指令、后听的。"""
    asked = read(message, commands)
    mine = [commands[asked.typed].take] if asked is not None else []
    takes = [take for order, take in _listeners if order < COMMAND_ORDER] + mine
    takes += [take for order, take in _listeners if order >= COMMAND_ORDER]
    return next((job for take in takes if (job := ask(take, message)) is not None), None)


def ask(take: Take, message: Message) -> Job | None:
    """认的时候出错，当作不归它。"""
    try:
        return take(message)
    except Exception as e:
        logger.opt(exception=e).error("Whether a message is meant for a plugin is unknown")
        return None


# ── 办 ─────────────────────────────────────────────────────

_running: set[asyncio.Task[None]] = set()  # asyncio 只弱引用任务，自己留着才不会办到一半没了


def dispatch(event: Event) -> asyncio.Task[None] | None:
    """一件事来了。正等着他回答的消息当场收下；谁都不要的什么也不做。"""
    return copy_context().run(_dispatch, event)


def _dispatch(event: Event) -> asyncio.Task[None] | None:
    if hasattr(event, "ticket"):
        answers.current.set(event)
    if isinstance(event, Message):
        if answers.takes(event):
            return None
        tidy(event)
        if (job := whose(event)) is None:
            return None
        task = asyncio.create_task(run(job, event))
    elif _told[type(event)]:
        task = asyncio.create_task(_tell(event))
    else:
        return None
    _running.add(task)
    task.add_done_callback(_running.discard)
    return task


async def _tell(event: Any) -> None:
    async def one(function: Function) -> None:
        try:
            await function(event)
        except answers.Finished:
            pass
        except Exception as e:
            logger.opt(exception=e).error(f"{type(event).__name__}: {function.__module__} failed")

    await asyncio.gather(*map(one, _told[type(event)]))


async def run(job: Job, message: Message) -> None:
    """办一件事。开始和结束各记一行，重启脚本（deploy/restart_when_idle.py）靠它们知道有没有人在等回答。"""
    began, how = time.monotonic(), "cancelled"
    logger.info(f"{job.name}: started")
    try:
        for hook in before:
            with contextlib.suppress(Exception):
                hook(job.plugin, message)
        error = await _done(job)
        how = f"failed ({type(error).__name__})" if error else "done"
    finally:
        seconds = time.monotonic() - began
        logger.info(f"{job.name}: {how} after {seconds:.1f} s")
    for hook in after:
        with contextlib.suppress(Exception):
            hook(job, message, error, seconds)


async def _done(job: Job) -> Exception | None:
    """办这件事，返回它自己没接住的错误。出错时回一句，他不会对着没有回应的指令干等。

    话没发出去的，再说一句也发不出去；只是图没交上去的，话还说得出。
    """
    try:
        await job.work
    except answers.Finished:
        return None
    except NotSent as e:
        logger.warning(f"{job.name}: the answer was not sent ({e})")
        error, words_go = e, e.picture and not e.sent.posted
    except Exception as e:
        logger.opt(exception=e).error(f"{job.name} failed")
        error, words_go = e, True
    else:
        return None
    if words_go:
        with contextlib.suppress(NotSent):
            await answers.answer(FAILED, at_sender=True)
    return error


async def _called(function: Function, wants: dict[str, Any], asked: Asked) -> None:
    async with contextlib.AsyncExitStack() as held:
        given = {Asked: partial(_same, asked), AsyncSession: lambda: held.enter_async_context(bot.session())}
        await function(**{name: await (given.get(kind) or partial(_providers[kind], asked))() for name, kind in wants.items()})


async def _same(asked: Asked) -> Asked:
    return asked
