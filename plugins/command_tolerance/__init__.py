"""指令进来之前统一写法，出错时替它回一句，让各个指令不用各自处理。

- 写在纯文字 "@<机器人名>" 后面的指令：群友互相复制消息或手打 @ 时，"@Priestess /cmd ..." 会作为
  普通文字发出，而不是真正的 @ 消息段，没有任何指令会响应。如果开头是对本机器人的文字 @（它的 QQ
  昵称或在该群的群名片），且后面跟着指令，就把这段文字 @ 去掉。
- 选角色的中文写法：指令后面的 "角色2" / "角色 2"（紧挨着指令也行）换成各指令认的 " -r 2"（/skl角色 卡片上的序号）。
  森空岛账号管理的指令（/skl角色、/skl切换终末地角色 2 ……）本身带“角色”二字，不换。
- 指令自己没接住的错误：回一句“出错了”，成员不会对着没有回应的指令干等。
- 一条消息只问用得着的响应器：群里绝大多数是闲聊，用不着把每条指令都问一遍（见 _Relevant）。

前两样只改 event.get_message()，原文留给按钮比对用。
"""

from __future__ import annotations

import re
import time
from collections.abc import KeysView
from contextvars import ContextVar
from importlib.metadata import version
from typing import Any

import nonebot.message as dispatch
from loguru import logger
from nonebot import get_driver
from nonebot.adapters import Event
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, MessageEvent
from nonebot.consts import CMD_KEY
from nonebot.exception import AdapterException
from nonebot.matcher import Matcher, matchers
from nonebot.message import event_preprocessor, run_postprocessor
from nonebot.plugin import PluginMetadata
from nonebot.rule import CommandRule, TrieRule

__plugin_meta__ = PluginMetadata(
    name="Command tolerance",
    description="识别开头的文字版「@机器人」，让其后的指令照常生效；指令出错时回一句话。",
    usage="无指令。",
    type="application",
)

CARD_TTL = 3600
FAILED = "处理这条指令时出错了，请稍后再试"
ROLE_WORD = re.compile(r"\s*角色\s*(\d+)(?=\s|$)")
ACCOUNT_COMMANDS = re.compile(r"^\s*/\s*(?:森空岛|sk|切换)", re.I)
_nicknames: dict[str, str] = {}
_cards: dict[tuple[str, int], tuple[float, str]] = {}


async def _names(bot: Bot, event: MessageEvent) -> list[str]:
    if bot.self_id not in _nicknames:
        _nicknames[bot.self_id] = str((await bot.get_login_info()).get("nickname") or "")
    names = {_nicknames[bot.self_id], *get_driver().config.nickname}
    if isinstance(event, GroupMessageEvent):
        key = (bot.self_id, event.group_id)
        cached = _cards.get(key)
        if cached is None or time.time() - cached[0] > CARD_TTL:
            info = await bot.get_group_member_info(group_id=event.group_id, user_id=int(bot.self_id))
            cached = _cards[key] = (time.time(), str(info.get("card") or ""))
        names.add(cached[1])
    return sorted((n for n in names if n), key=len, reverse=True)


@event_preprocessor
async def _tolerate(bot: Bot, event: MessageEvent) -> None:
    """一个预处理器、固定顺序：NoneBot 会同时运行各个预处理器，分开写的话“角色2”的改写可能抢在
    去掉打字的 @机器人名 之前，那时文字还不是以 / 开头，就不改写了。"""
    await _strip_text_mention(bot, event)
    _role_in_words(event)


async def _strip_text_mention(bot: Bot, event: MessageEvent) -> None:
    message = event.get_message()
    if not message or message[0].type != "text":
        return
    text = str(message[0].data.get("text", "")).lstrip()
    if not text.startswith("@"):
        return
    starts = tuple(s for s in get_driver().config.command_start if s)
    try:
        names = await _names(bot, event)
    except Exception as e:
        logger.warning(f"Command tolerance: bot names unavailable ({type(e).__name__})")
        return
    for name in names:
        rest = text[1 + len(name) :]
        if text[1:].startswith(name) and starts and rest.lstrip().startswith(starts):
            message[0].data["text"] = rest.lstrip()
            event.to_me = True
            return


def _role_in_words(event: MessageEvent) -> None:
    """"/zmd开盒 角色2" -> "/zmd开盒 -r 2"。"""
    message = event.get_message()
    if not message or message[0].type != "text":
        return
    first = str(message[0].data.get("text", ""))
    if not first.lstrip().startswith("/") or ACCOUNT_COMMANDS.match(first):
        return
    for segment in message:
        if segment.type == "text":
            segment.data["text"] = ROLE_WORD.sub(r" -r \1", str(segment.data.get("text", "")))


@run_postprocessor
async def _say_failed(matcher: Matcher, bot: Bot, event: MessageEvent, exception: Exception | None) -> None:
    """block 为假的只是旁听消息，不是谁发的指令，出错不回话。消息本身发不出去的，再发一条也发不出去。"""
    if exception is None or isinstance(exception, AdapterException) or not matcher.block:
        return
    try:
        await bot.send(event, FAILED, at_sender=True)
    except AdapterException as e:
        logger.warning(f"Command tolerance: the failure was not reported ({type(e).__name__})")


# ── 只问用得着的 ─────────────────────────────────────────────────

NONEBOT_CHECKED = "2.5.0"  # 下面换的是 nonebot.message 里的两个名字，只认按它核对过的版本
_EVERY = object()  # 不是消息，或者没能认：照旧全部问一遍
_command: ContextVar[Any] = ContextVar("command_in_message", default=_EVERY)


class _Noted(TrieRule):
    """NoneBot 问各个响应器之前先认出消息里是哪条指令，这里顺便记下来（没有指令时是 None）。"""

    @classmethod
    def get_value(cls, bot: Bot, event: Event, state: dict) -> Any:
        _command.set(_EVERY)  # 处理一条消息时又分发了另一条：不能带着外面那条的
        found = super().get_value(bot, event, state)
        if event.get_type() == "message":
            _command.set(found[CMD_KEY])
        return found


class _Relevant:
    """代替 nonebot.message 里的 matchers（它只取优先级和每一级的响应器），把别的指令留在外面。

    NoneBot 每条消息都把所有响应器问一遍，每问一个都要开任务、解析参数，七十几条指令要 50 毫秒，
    而它们里头除了消息里的那一条，本来就一定答“不是”。旁听的、等人回答的没有 CommandRule，照旧都问。"""

    def keys(self) -> KeysView[int]:
        return matchers.keys()

    def __getitem__(self, priority: int) -> list[type[Matcher]]:
        command = _command.get()
        return [matcher for matcher in matchers[priority] if command is _EVERY or _may_answer(matcher, command)]


def _may_answer(matcher: type[Matcher], command: tuple[str, ...] | None) -> bool:
    rules = (checker.call for checker in matcher.rule.checkers)
    return all(command in rule.cmds for rule in rules if isinstance(rule, CommandRule))


def _ask_only_relevant() -> bool:
    found = version("nonebot2")
    if found != NONEBOT_CHECKED or dispatch.matchers is not matchers or dispatch.TrieRule is not TrieRule:
        logger.warning(f"Command tolerance: nonebot2 {found} not checked; every command is asked about every message")
        return False
    dispatch.TrieRule, dispatch.matchers = _Noted, _Relevant()
    return True


_ask_only_relevant()
