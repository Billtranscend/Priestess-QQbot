"""/skl角色、/skl角色更新、/skl切换…角色：看角色列表，重新读角色，换默认角色。

改自 nonebot-plugin-skland 的 commands/char.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from collections.abc import Collection, Sequence

from plugins import skland_roles
from plugins.command_words import alone
from plugins.members import MemberId
from priestess import Asked, AsyncSession, answer, command, escaped, finish, logger, send_buttons
from priestess.buttons import Button, Rows, rows_fit, rows_of
from priestess.database import get_session

from ..db_handler import character_by_index, get_accounts
from ..errors import AccountOperationInProgress
from ..model import Character
from ..replies import BUSY, CANCELLED, DROPPED, NO_SUCH_ROLE, RESCAN, SHORT_NAMES, SWITCHES, not_bound, send_roles
from ..schemas.account import BoundRolesCard
from ..services.accounts import GAME_NAMES, listed_key, managing, numbered_roles, stored_key, sync_account

UPDATED = "角色更新完成\n成功: {}, 失败: {}"
NOT_LISTED = f"森空岛这次没有列出你的{{}}角色，我先留着。{CANCELLED}"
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

def switchable(current: Sequence[tuple[Character, bool]]) -> Offers:
    """每款游戏按指令序号列出默认以外的角色。"""
    offers = {}
    for game in SWITCHES:
        roles = [(r, default) for r, default in current if r.app_code == game]
        if len(roles) > 1:
            offers[game] = [(n, r.nickname) for n, (r, default) in enumerate(roles, 1) if not default]
    return offers


async def _offer_card(owner_id: int, session: AsyncSession, card: BoundRolesCard, games: Collection[str]) -> None:
    """按钮只带序号，画图期间换过绑定或默认角色就不再发旧选项。"""
    shown = {game: [(a.account_id, r) for a in card.accounts for r in a.roles if r.app_code == game and r.index]
             for game in games}
    choices = {game for game, roles in shown.items() if len(roles) > 1}
    if not choices:
        return
    try:
        current = await numbered_roles(owner_id, choices, session)
        offers = switchable(current)
        for game in choices:
            before = [(account, listed_key(r), r.binding_uid, r.nickname, r.is_local_default)
                      for account, r in shown[game]]
            after = [(r.account_id, stored_key(r), r.uid, r.nickname, default)
                     for r, default in current if r.app_code == game]
            if before != after:
                offers.pop(game, None)
        await session.rollback()
        if offer := role_offer(offers):
            await send_buttons(*offer)  # 无文字兜底：图上已有结果
    except Exception as e:
        logger.warning(f"Skland role buttons not sent: {type(e).__name__}")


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
    if not await send_buttons(escaped(text), [*rows, [UPDATE]]):
        await answer(text, at_sender=True)


# ── 看和更新 ───────────────────────────────────────────────────

@command("skl角色", "森空岛角色", "skd角色", rule=alone)
async def show(owner_id: MemberId, session: AsyncSession) -> None:
    if card := await send_roles(owner_id, session):
        await _offer_card(owner_id, session, card, SWITCHES)


@command("skl角色更新", "森空岛角色更新", "skd角色更新", "角色更新", rule=alone)
async def update(owner_id: MemberId, session: AsyncSession) -> None:
    account_ids = [account.id for account in await get_accounts(owner_id, session)]
    await session.rollback()
    if not account_ids:
        await finish(await not_bound(owner_id), at_sender=True)
    expired: list[int] = []
    try:
        with managing(owner_id):
            updated = [await sync_account(account_id, expired) for account_id in account_ids]
    except AccountOperationInProgress:
        await finish(BUSY, at_sender=True)
    done = [account for account in updated if account is not None]
    if lost := set().union(*(account.lost for account in done)):
        await skland_roles.restore_defaults(owner_id, "Skland roles")
    text = UPDATED.format(len(done), len(updated) - len(done))
    if expired:
        text += "\n" + RESCAN
    if any(account.dropped for account in done):
        text += "\n" + DROPPED
    listed = set().union(*(account.listed for account in done))  # 别的登录下还有的，图上看得到，不说
    for game in sorted(set().union(*(account.missing for account in done)) - listed):
        text += "\n" + NOT_LISTED.format(SHORT_NAMES[game])
    card = await send_roles(owner_id, session, text)
    if card and lost:
        await _offer_card(owner_id, session, card, lost)


# ── 换默认角色 ─────────────────────────────────────────────────

SPELLINGS = [f"{who}切换{game}角色" for who in ("skl", "skd", "森空岛", "")
             for game in ("终末地", "zmd", "ef", "明日方舟", "方舟", "mrfz")]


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


@command(*SPELLINGS, rule=lambda asked: True)  # 后面写什么都收：序号可以紧贴着，写了别的就告诉他怎么写
async def switch(asked: Asked, owner_id: MemberId, session: AsyncSession) -> None:
    game = "arknights" if "方舟" in asked.typed or "mrfz" in asked.typed else "endfield"
    number = int(asked.text) if asked.text.isdecimal() else None
    if asked.text and number is None:
        await finish(SWITCH_USAGE.format(SWITCHES[game]), at_sender=True)

    accounts = len(await get_accounts(owner_id, session))
    if not accounts:
        await session.rollback()
        await finish(await not_bound(owner_id), at_sender=True)
    numbered = await numbered_roles(owner_id, SWITCHES, session)
    roles = [r for r, _ in numbered if r.app_code == game]
    current = next((r for r, default in numbered if default and r.app_code == game), None)
    if number is None and current is None and len(roles) == 1:
        number = 1  # 原来的默认角色没了，只剩这一个：不用他选，直接设上
    picked = character_by_index(roles, number) if number is not None else None
    in_use = picked is not None and current is not None and picked.id == current.id
    explain = (picked is None or in_use) and len({role.account_id for role in roles}) < accounts
    if number is not None and not explain:
        await _switch(owner_id, game, picked, in_use, session)
        return
    offers = switchable(numbered)
    if number is None and len(roles) > 1:
        await session.rollback()
        await _offer_roles(game, offers)
        return
    text = nothing_to_switch(game, roles) if number is None else number_explained(game, number, accounts, roles, picked)
    await session.rollback()
    await _explain(game, text, offers)


async def _switch(
    owner_id: int, game: str, picked: Character | None, in_use: bool, session: AsyncSession,
) -> None:
    if picked is None:
        await session.rollback()
        await send_roles(owner_id, session, NO_SUCH_ROLE)
        return
    if in_use:
        await session.rollback()
        await finish(CURRENT, at_sender=True)
    text = SWITCHED.format(GAME_NAMES[game], picked.nickname, picked.server_name)
    role_id = picked.id
    await session.rollback()
    try:
        async with get_session() as own:
            switched = await skland_roles.switch_default(own, owner_id, role_id, game)
    except AccountOperationInProgress:
        await finish(BUSY, at_sender=True)
    if not switched:
        logger.info("Skland default role not switched: the roles changed meanwhile")
    await send_roles(owner_id, session, text if switched else CHANGED)
