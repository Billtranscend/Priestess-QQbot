"""直接发名字优先于终末地单独查询，指定游戏时只使用相应的资料库。"""

from __future__ import annotations

import re

from nonebot import logger, on_command, on_message
from nonebot.adapters.onebot.v11 import Message, MessageEvent
from nonebot.exception import MatcherException
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.permission import SUPERUSER
from nonebot.typing import T_State
from nonebot_plugin_alconna import UniMessage

from plugins import ef_theme, quick_buttons
from plugins.strict_command import strict

from . import lookup, members, render, services

USAGE = "发 /干员 名字 查干员资料，明日方舟和终末地都能查，外号也行，比如 /干员 能天使。"
ARK_USAGE = "发 /mrfz干员 名字 查明日方舟的干员资料，外号也行，比如 /mrfz干员 能天使。"
NOT_FOUND = "没找到叫「{name}」的干员，换个名字或外号试试。"
ARK_NOT_FOUND = "没找到叫「{name}」的明日方舟干员，换个名字或外号试试。"
NOT_READY = "明日方舟的干员资料还没准备好，请稍后再试"
RENDER_FAILED = "资料图生成失败，请稍后再试"
BOTH = "**{name}** 两款游戏里都有，要看哪一个？"
MULTIPLE = "**{name}** 有 {n} 个结果，要看哪一个？"
CANDIDATES = "**{name}** 可能是下面几位，点一个："
FALLBACK = "「{name}」有多个结果：{names}\n请输入更完整的名字，或在前面写明游戏：/mrfz干员 名字、/zmd干员 名字"
ARK, EF = "明日方舟", "终末地"
ARK_COMMAND, EF_COMMAND = "/mrfz干员 ", "/zmd干员 "


def _endfield(name: str, named: bool) -> lookup.Matches:
    try:
        # 用到时再取：不依赖插件的加载顺序
        from plugins import endfield_wiki

        return lookup.endfield(endfield_wiki.resolve_query(name, operators_only=named))
    except MatcherException:
        raise
    except Exception as e:
        logger.debug(f"Arknights wiki Endfield lookup unavailable: {type(e).__name__}")
        return lookup.Matches()


def _query(name: str, named: bool, ark_only: bool = False) -> lookup.Matches | None:
    if len(name) > lookup.MAX_NAME:
        return lookup.Matches()
    resolver = services.resolver()
    if not named:
        if not resolver or not (ark := resolver.resolve(name)).exact:
            return None
        return ark if ark_only else lookup.decide(ark, _endfield(name, False), False)
    ef = lookup.Matches() if ark_only else _endfield(name, named)
    if not resolver:
        return ef if ef.choices else None
    return lookup.decide(resolver.resolve(name, named, exact_only=ef.exact), ef, named)


async def _lookup_rule(event: MessageEvent, state: T_State) -> bool:
    text = event.get_plaintext().strip()
    if not text.startswith("/") or len(text) > 30:
        return False
    name = text[1:].strip()
    decision = _query(name, False)
    if not decision or not decision.choices:
        return False
    state["ark_wiki"] = name, decision
    return True


async def _menu(name: str, decision: lookup.Matches) -> None:
    choices = decision.choices
    mixed = any(c.cid for c in choices) and any(not c.cid for c in choices)
    pair = mixed and len(choices) == 2 and not decision.candidates
    template = CANDIDATES if decision.candidates else BOTH if pair else MULTIPLE
    title = template.format(name=quick_buttons.plain(name), n=len(choices))
    buttons = []
    for choice in choices:
        game, command = (ARK, ARK_COMMAND) if choice.cid else (EF, EF_COMMAND)
        label = game if pair else f"{game} {choice.name}"
        if decision.candidates and (choice.cid or not mixed):
            label = choice.name
        buttons.append((label, command + choice.name))
    fallback = FALLBACK.format(name=name, names="、".join(c.name for c in choices))
    await quick_buttons.send_buttons(title, quick_buttons.rows_of(buttons, 2), fallback=fallback, recall_text=True)


async def _send_page(cid: str) -> None:
    index = services.index()
    op = index["operators"][cid]
    try:
        stats = members.read(services.STATS)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Arknights wiki statistics unavailable: {type(e).__name__}")
        stats = {}
    html = render.operator_html(op, index, await services.images(op), stats)
    image = await ef_theme.render_page(html, render.WIDTH, height=1, template_path=services.DATA_DIR.as_uri())
    await UniMessage.image(raw=image).send()


async def _respond(matcher: type[Matcher], name: str, decision: lookup.Matches) -> None:
    if len(decision.choices) > 1:
        await _menu(name, decision)
        return
    choice = decision.choices[0]
    try:
        if choice.cid:
            await _send_page(choice.cid)
        else:
            # 用到时再取：不依赖插件的加载顺序
            from plugins import endfield_wiki

            await endfield_wiki.send_result(choice.result, matcher)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Arknights wiki render failed: {type(e).__name__}")
        await matcher.finish(RENDER_FAILED)


async def _named(matcher: type[Matcher], arg: Message, ark_only: bool) -> None:
    name = arg.extract_plain_text().strip()
    if not name:
        await matcher.finish(ARK_USAGE if ark_only else USAGE)
    decision = _query(name, True, ark_only)
    if decision is None:
        await matcher.finish(NOT_READY)
    if not decision.choices:
        template = ARK_NOT_FOUND if ark_only else NOT_FOUND
        await matcher.finish(template.format(name=re.sub(r"\d{5,}", "<id>", name[:lookup.MAX_NAME])))
    await _respond(matcher, name, decision)


bare = on_message(rule=_lookup_rule, priority=94, block=True)
operator = on_command("干员", rule=strict, priority=5, block=True)
ark_operator = on_command("mrfz干员", rule=strict, priority=5, block=True)
force_sync = on_command("mrfz资料库更新", rule=strict, permission=SUPERUSER, priority=5, block=True)


@bare.handle()
async def _handle_lookup(state: T_State) -> None:
    await _respond(bare, *state["ark_wiki"])


@operator.handle()
async def _handle_operator(arg: Message = CommandArg()) -> None:
    await _named(operator, arg, False)


@ark_operator.handle()
async def _handle_ark(arg: Message = CommandArg()) -> None:
    await _named(ark_operator, arg, True)


@force_sync.handle()
async def _handle_sync() -> None:
    await force_sync.finish(await services.sync(force=True))
