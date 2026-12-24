"""NoneBot 还在的时候：搬过来的指令和旁听仍由它的主循环来问，和还没搬的插件排在同一个队里，谁先谁后不变。

每登记一个，就在它那边也登记一个：一样的写法，一样的先后。归不归它由 take 说，归它的由 commands.run 去办，
它自己接住所有错误：NoneBot 那些收尾的钩子（关会话、出错回一句）只管还没搬的。
"""

from __future__ import annotations

from nonebot import on_command, on_message
from nonebot.rule import Rule
from nonebot.typing import T_State

from . import answers, bot, commands
from .qq.events import Message

JOB = "priestess_job"
PLUGIN = 2  # NoneBot 往上数两层就是登记它的插件：join 上面是 commands 里的 register，再上面是插件


def take_part() -> None:
    """加载插件之前叫一次。"""
    from .database import get_session  # 用到时再取：它要等 NoneBot 初始化好

    bot.session = get_session
    commands.registered.append(join)


def join(names: tuple[str, ...], order: int, take: commands.Take) -> None:
    async def takes(state: T_State) -> bool:
        message = answers.current.get(None)
        state[JOB] = commands.ask(take, message) if isinstance(message, Message) else None
        return state[JOB] is not None

    async def run(state: T_State) -> None:
        await commands.run(state[JOB], answers.current.get())

    how = {"rule": Rule(takes), "priority": order, "block": True, "_depth": PLUGIN}
    matcher = on_command(names[0], aliases=set(names[1:]), **how) if names else on_message(**how)
    matcher.append_handler(run)
