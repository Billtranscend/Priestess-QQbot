"""直接发名字优先于终末地单独查询，指定游戏时只使用相应的资料库。"""

from __future__ import annotations

import re

from plugins import ef_theme
from plugins.command_words import MENTION_NOT_SEEN, glues, typed_mention
from plugins.members import member_id
from priestess import Asked, Message, Work, answer, command, escaped, finish, logger, on_message, send_buttons
from priestess.buttons import rows_fit, rows_of
from priestess.database import get_session

from . import lookup, members, render, services

USAGE = "发 /干员 名字 查干员资料，明日方舟和终末地都能查，外号也行，比如 /干员 能天使。"
ARK_USAGE = "发 /mrfz干员 名字 查明日方舟的干员资料，外号也行，比如 /mrfz干员 能天使。写分支会列出里面的干员，点名字看资料，比如 /mrfz干员 陷阱师。"
NOT_FOUND = "没找到叫「{name}」的干员，换个名字或外号试试。"
ARK_NOT_FOUND = "没找到叫「{name}」的明日方舟干员，换个名字或外号试试。"
NOT_READY = "明日方舟的干员资料还没准备好，请稍后再试"
RENDER_FAILED = "资料图生成失败，请稍后再试"
BOTH = "**{name}** 两款游戏里都有，要看哪一个？"
MULTIPLE = "**{name}** 有 {n} 个结果，要看哪一个？"
CANDIDATES = "**{name}** 可能是下面几位，点一个："
BRANCH = "**{name}**（{profession}）有 {n} 位，点名字看资料"
BRANCH_WORDS = "{name}（{profession}）有 {n} 位：{names}\n看资料发 /mrfz干员 名字"  # 按钮发不出时
FALLBACK = "「{name}」有多个结果：{names}\n请输入更完整的名字，或在前面写明游戏：/mrfz干员 名字、/zmd干员 名字"
ARK, EF = "明日方舟", "终末地"
ARK_COMMAND, EF_COMMAND = "/mrfz干员 ", "/zmd干员 "


def _endfield(name: str, named: bool) -> lookup.Matches:
    try:
        # 用到时再取：不依赖插件的加载顺序
        from plugins import endfield_wiki

        return lookup.endfield(endfield_wiki.resolve_query(name, operators_only=named))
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


@on_message(94)  # 排在终末地的（95）前面
def _look(message: Message) -> Work | None:
    text = message.text
    if not text.startswith("/") or len(text) > 30:
        return None
    name = text[1:].strip()
    decision = _query(name, False)
    return _respond(name, decision) if decision and decision.choices else None


async def _menu(name: str, decision: lookup.Matches) -> None:
    choices = decision.choices
    mixed = any(c.cid for c in choices) and any(not c.cid for c in choices)
    pair = mixed and len(choices) == 2 and not decision.candidates
    template = CANDIDATES if decision.candidates else BOTH if pair else MULTIPLE
    title = template.format(name=escaped(name), n=len(choices))
    buttons = []
    for choice in choices:
        game, before_name = (ARK, ARK_COMMAND) if choice.cid else (EF, EF_COMMAND)
        label = game if pair else f"{game} {choice.name}"
        if decision.candidates and (choice.cid or not mixed):
            label = choice.name
        buttons.append((label, before_name + choice.written))
    fallback = FALLBACK.format(name=name, names="、".join(c.written for c in choices))
    await send_buttons(title, rows_of(buttons, 2), fallback=fallback, recall_text=True)


async def _branch_menu(branch: lookup.Branch) -> None:
    told = {"name": branch.name, "profession": branch.profession, "n": len(branch.operators)}
    buttons = [(choice.name, ARK_COMMAND + choice.written) for choice in branch.operators]
    words = BRANCH_WORDS.format(**told, names="、".join(choice.written for choice in branch.operators))
    await send_buttons(BRANCH.format(**told), rows_fit(buttons), fallback=words, recall_text=True)


async def _draw(cid: str) -> bytes:
    index = services.index()
    op = index["operators"][cid]
    try:
        stats = members.read(services.STATS)
    except Exception as e:
        logger.warning(f"Arknights wiki statistics unavailable: {type(e).__name__}")
        stats = {}
    html = render.operator_html(op, index, await services.images(op), stats)
    return await ef_theme.render_page(html, render.WIDTH, height=1, template_path=services.DATA_DIR.as_uri())


async def _respond(name: str, decision: lookup.Matches) -> None:
    if len(decision.choices) > 1:
        await _menu(name, decision)
        return
    choice = decision.choices[0]
    if not choice.cid:
        # 用到时再取：不依赖插件的加载顺序
        from plugins import endfield_wiki

        await endfield_wiki.send_result(choice.result)
        return
    try:
        image = await _draw(choice.cid)
    except Exception as e:
        logger.warning(f"Arknights wiki render failed: {type(e).__name__}")
        await finish(RENDER_FAILED)
    await answer(image)


async def _named(name: str, ark_only: bool) -> None:
    if not name:
        await finish(ARK_USAGE if ark_only else USAGE)
    decision = _query(name, True, ark_only)
    if decision is None:
        await finish(NOT_READY)
    if not decision.choices:
        template = ARK_NOT_FOUND if ark_only else NOT_FOUND
        await finish(template.format(name=re.sub(r"\d{5,}", "<id>", name[:lookup.MAX_NAME])))
    await _respond(name, decision)


@command("干员")
async def operator(asked: Asked) -> None:
    await _named(asked.text, False)


@command("mrfz干员", rule=glues(mention=True))
async def ark_operator(asked: Asked) -> None:
    """写的是一个分支时列出里面的干员。写了职业，或者分支加上别的筛选词时，和写在 /mrfz开盒 后面一样。"""
    if typed_mention(asked):
        await finish(MENTION_NOT_SEEN, at_sender=True)
    known = _query(asked.text, True, ark_only=True)
    if len(asked.text) > lookup.MAX_NAME or known and known.exact:
        await _named(asked.text, True)
        return
    # 用到时再取：不依赖插件的加载顺序
    from plugins import arknights_roster

    resolver = services.resolver()
    if resolver and not asked.mentions and (branch := resolver.branch(asked.text)):
        await _branch_menu(branch)
    elif arknights_roster.by_class(asked):
        owner = await member_id(asked.sender.id)
        async with get_session() as session:
            await arknights_roster.show_card(asked, owner, session)
    else:
        await _named(asked.text, True)


@command("mrfz资料库更新", owners_only=True)
async def force_sync() -> None:
    await finish(await services.sync(force=True))
