"""/skl角色、/skl角色更新、/skl切换…角色：看角色列表，重新读角色，换默认角色。

改自 nonebot-plugin-skland 的 commands/char.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from nonebot import logger, on_command
from nonebot.adapters import Message
from nonebot.params import CommandArg, RawCommand
from nonebot.permission import SUPERUSER
from nonebot_plugin_alconna import UniMessage
from nonebot_plugin_orm import async_scoped_session, get_session
from nonebot_plugin_user import UserSession

from plugins import skland_exits as exits, skland_roles
from plugins.quick_buttons import Button, Rows, plain, rows_fit, rows_of, send_buttons
from plugins.strict_command import alone

from ..db_handler import get_accounts, get_default_character, get_user_characters, select_all_accounts
from ..errors import AccountOperationInProgress
from ..model import Character
from ..replies import BUSY, NO_SUCH_ROLE, NOT_BOUND, SHORT_NAMES, SWITCHES, send_roles
from ..services.accounts import GAME_NAMES, managing, sync_account

UPDATED = "角色更新完成\n成功: {}, 失败: {}"
DEFAULTS_LOST = "\n以下游戏的默认角色已失效，请重新选择：{}"
ALL_UPDATED = "全体角色更新完成\n成功: {}, 失败: {}"
SWITCHED = "默认角色已切换为：{} / {} / {}"
SWITCH_USAGE = "请在指令后面空一格写上角色序号，例如 {} 2。序号在 /skl角色 的卡片上，每个角色前面的数字就是"
CHANGED = "角色数据已变化，请以 /skl角色 的最新卡片为准"
CURRENT = "该角色已是当前游戏的默认角色"
ONLY_ONE = "你只有 1 个{game}角色（{name}），就是你现在在用的，不用切换。"
NONE_BOUND = "你绑定的{accounts}森空岛账号里{all}没有{game}角色，没有可以切换的。如果刚创建了角色，请先发送 /skl角色更新"
OTHER_GAME = "\n如果想换的是{}角色，请发送 {} 序号；刚在另一个账号建了{}角色的话，先发送 /skl角色更新"
FEWER_ACCOUNTS = ("你绑定了 {accounts} 个森空岛账号，但只有 {having} 个账号有{game}角色，所以{game}角色一共只有 {roles} 个，"
                  "序号是在这些角色里排的，不是账号的顺序。")
IN_USE = "\n序号 {} 就是你现在在用的{}角色（{}），不用切换。"
NUMBERS = "\n序号只能填 {}。"
PICK = "**切换{}默认角色** 点一下设为默认"
PICK_IN_WORDS = "切换{}默认角色，发送对应的指令："
PICK_GAME = "**选择你要切换角色的游戏**"
UPDATE = ("更新角色列表", "/skl角色更新")

Role = tuple[int, str]  # 角色的序号和昵称
Offers = dict[str, list[Role]]  # 每款游戏里可以换过去的角色


# ── 切换按钮 ───────────────────────────────────────────────────

async def switchable(owner_id: int, session: async_scoped_session) -> Offers:
    """成员有多个角色的每款游戏：默认角色以外的角色。"""
    offers = {}
    for game in SWITCHES:
        if others := await skland_roles.other_roles(session, owner_id, game):
            offers[game] = [(number, role.nickname) for number, role in others]
    return offers


def role_choices(game: str, roles: list[Role]) -> list[Button]:
    return [(f"{number}.{name}"[:14], f"{SWITCHES[game]} {number}") for number, name in roles]


def role_offer(offers: Offers) -> tuple[str, Rows] | None:
    """角色列表后面跟什么：没有别的角色就什么都不跟；只有一款游戏可选时列出它的角色；否则先选游戏。"""
    if not offers:
        return None
    if len(offers) == 1:
        game, roles = next(iter(offers.items()))
        return PICK.format(SHORT_NAMES[game]), rows_fit(role_choices(game, roles))
    return PICK_GAME, rows_of([(SHORT_NAMES[game], SWITCHES[game]) for game in ("endfield", "arknights")], per_row=2)


async def _offer_roles(game: str, offers: Offers) -> None:
    """没写序号的切换指令：列出这款游戏的角色，另一款也能换时最后一行给出它的指令。按钮发不出时是同样内容的文字。"""
    rows = rows_fit(role_choices(game, offers[game]))
    words = [PICK_IN_WORDS.format(SHORT_NAMES[game])]
    words += [f"{number}. {name}：{SWITCHES[game]} {number}" for number, name in offers[game]]
    for other in offers.keys() - {game}:
        rows.append([(f"切换{SHORT_NAMES[other]}角色", SWITCHES[other])])
        words.append(f"切换{SHORT_NAMES[other]}角色：{SWITCHES[other]}")
    await send_buttons(PICK.format(SHORT_NAMES[game]), rows, fallback="\n".join(words))


async def _explain(game: str, text: str, offers: Offers) -> None:
    """切换做不了时的说明，下面挂上另一款游戏可以换的角色。"""
    rows = [row for other, roles in offers.items() if other != game for row in rows_fit(role_choices(other, roles))]
    # 无文字兜底：说明里已经写了要发的指令，按钮发不出时在这里带 @ 发一遍
    if not await send_buttons(plain(text), [*rows, [UPDATE]]):
        await UniMessage.text(text).send(at_sender=True)


# ── 看和更新 ───────────────────────────────────────────────────

show = on_command("skl角色", aliases={"森空岛角色", "skd角色"}, rule=alone, priority=5, block=True)
update = on_command(
    "skl角色更新", aliases={"森空岛角色更新", "skd角色更新", "角色更新"}, rule=alone, priority=5, block=True)
update_all = on_command(
    "skl全体角色更新", aliases={"森空岛全体角色更新", "skd全体角色更新", "全体角色更新"},
    rule=alone, permission=SUPERUSER, priority=5, block=True)


@show.handle()
async def _(user_session: UserSession, session: async_scoped_session) -> None:
    owner_id = user_session.user_id
    if await send_roles(owner_id, session) and (offer := role_offer(await switchable(owner_id, session))):
        await send_buttons(*offer)  # 无文字兜底：图上已有结果，图后再跟一条文字会刷屏


@update.handle()
async def _(user_session: UserSession, session: async_scoped_session) -> None:
    owner_id = user_session.user_id
    account_ids = [account.id for account in await get_accounts(owner_id, session)]
    await session.rollback()
    if not account_ids:
        await update.finish(NOT_BOUND, at_sender=True)
    try:
        with managing(owner_id):
            updated = [await sync_account(account_id) for account_id in account_ids]
    except AccountOperationInProgress:
        await update.finish(BUSY, at_sender=True)
    done = [lost for lost in updated if lost is not None]
    text = UPDATED.format(len(done), len(updated) - len(done))
    if lost := set().union(*done):
        text += DEFAULTS_LOST.format("、".join(GAME_NAMES[game] for game in sorted(lost)))
    await send_roles(owner_id, session, text)


@update_all.handle()
async def _(session: async_scoped_session) -> None:
    accounts = [(account.owner_id, account.id) for account in await select_all_accounts(session)]
    await session.rollback()
    exits.send_from(None, paced=True)
    done = 0
    for owner_id, account_id in accounts:
        try:
            with managing(owner_id):
                done += await sync_account(account_id) is not None
        except AccountOperationInProgress:
            continue
    await update_all.finish(ALL_UPDATED.format(done, len(accounts) - done), at_sender=True)


# ── 换默认角色 ─────────────────────────────────────────────────

switch = on_command(
    "skl切换终末地角色",
    aliases={f"{who}切换{game}角色" for who in ("", "skl", "skd", "森空岛")
             for game in ("终末地", "zmd", "ef", "明日方舟", "方舟", "mrfz")},
    priority=5, block=True)


def _other(game: str) -> str:
    return "endfield" if game == "arknights" else "arknights"


def _elsewhere(game: str) -> str:
    other = _other(game)
    return OTHER_GAME.format(SHORT_NAMES[other], SWITCHES[other], SHORT_NAMES[game])


def nothing_to_switch(game: str, roles: list[Character]) -> str:
    """成员在这款游戏里只有一个角色或一个都没有。"""
    if not roles:
        return NONE_BOUND.format(accounts="", all="", game=SHORT_NAMES[game])
    return ONLY_ONE.format(game=SHORT_NAMES[game], name=roles[0].nickname) + _elsewhere(game)


def number_explained(game: str, number: int, accounts: int, roles: list[Character], picked: Character | None) -> str:
    """绑了几个账号、但不是每个都有这款游戏的成员，会把序号当成“第几个账号”：说清楚序号怎么排。"""
    name = SHORT_NAMES[game]
    if not roles:
        return NONE_BOUND.format(accounts=f" {accounts} 个", all="都", game=name)
    having = len({role.account_id for role in roles})
    text = FEWER_ACCOUNTS.format(accounts=accounts, having=having, game=name, roles=len(roles))
    if picked:
        text += IN_USE.format(number, name, picked.nickname)
    else:
        text += NUMBERS.format("1" if len(roles) == 1 else f"1 到 {len(roles)}")
    return text + _elsewhere(game)


@switch.handle()
async def _(
    user_session: UserSession, session: async_scoped_session, raw: str = RawCommand(), arg: Message = CommandArg(),
) -> None:
    game = "arknights" if "方舟" in raw or "mrfz" in raw else "endfield"
    owner_id = user_session.user_id
    asked = arg.extract_plain_text().strip()
    number = int(asked) if asked.isdecimal() else None
    if asked and number is None:
        await switch.finish(SWITCH_USAGE.format(SWITCHES[game]), at_sender=True)

    roles = await get_user_characters(owner_id, game, session)
    accounts = len(await get_accounts(owner_id, session))
    if not accounts:
        await session.rollback()
        await switch.finish(NOT_BOUND, at_sender=True)
    offers = await switchable(owner_id, session)
    current = await get_default_character(owner_id, game, session)
    if number is None and current is None and len(roles) == 1:
        number = 1  # 原来的默认角色没了，只剩这一个：不用他选，直接设上
    if number is None:
        text = nothing_to_switch(game, roles)
        await session.rollback()
        await (_offer_roles(game, offers) if game in offers else _explain(game, text, offers))
        return
    picked = roles[number - 1] if 1 <= number <= len(roles) else None
    in_use = picked is not None and current is not None and picked.id == current.id
    if (picked is None or in_use) and len({role.account_id for role in roles}) < accounts:
        text = number_explained(game, number, accounts, roles, picked)
        await session.rollback()
        await _explain(game, text, offers)
        return
    await _switch(owner_id, game, picked, in_use, session)


async def _switch(
    owner_id: int, game: str, picked: Character | None, in_use: bool, session: async_scoped_session,
) -> None:
    if picked is None:
        await session.rollback()
        await send_roles(owner_id, session, NO_SUCH_ROLE)
        return
    if in_use:
        await session.rollback()
        await switch.finish(CURRENT, at_sender=True)
    text = SWITCHED.format(GAME_NAMES[game], picked.nickname, picked.server_name)
    role_id = picked.id
    await session.rollback()
    try:
        async with get_session() as own:
            switched = await skland_roles.switch_default(own, owner_id, role_id, game)
    except AccountOperationInProgress:
        await switch.finish(BUSY, at_sender=True)
    if not switched:
        logger.info("Skland default role not switched: the roles changed meanwhile")
    await send_roles(owner_id, session, text if switched else CHANGED)
