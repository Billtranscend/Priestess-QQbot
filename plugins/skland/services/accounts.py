"""森空岛账号下的角色：和森空岛的列表对齐、选默认角色、角色列表卡片上的内容。

改自 nonebot-plugin-skland 的 account.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial

from loguru import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from plugins.shared import begin_write, retry_deadlock
from priestess.database import get_session

from ..api import SklandAPI
from ..db_handler import get_account_characters, get_accounts, get_user_characters
from ..errors import AccountOperationInProgress, SklandException, says_expired
from ..model import Character, CharacterDefault, SkUser
from ..schemas.account import (
    CRED, BindingAccountSnapshot, BindingCardMode, BindingRoleSnapshot, BoundRoleCardAccount, BoundRoleCardItem,
    BoundRolesCard,
)
from .auth import CredentialState, refresh_credentials

GAME_NAMES = {"arknights": "明日方舟", "endfield": "明日方舟：终末地"}  # 顺序就是卡片上的先后

RoleKey = tuple[str, str, str]  # 游戏、服务器、游戏内的角色 id：一个账号里认得出是同一个角色

_managed: set[int] = set()


@contextmanager
def managing(owner_id: int) -> Iterator[None]:
    """绑定、解绑、换默认角色、更新角色，同一个成员一次只做一件；已经有一件在做时抛 AccountOperationInProgress。"""
    if owner_id in _managed:
        raise AccountOperationInProgress("an account-management operation is already active")
    _managed.add(owner_id)
    try:
        yield
    finally:
        _managed.discard(owner_id)


def listed_key(role: BindingRoleSnapshot) -> RoleKey:
    return role.app_code, role.server_id, role.game_role_id


def stored_key(role: Character) -> RoleKey:
    return role.app_code, role.channel_master_id, role.role_id


def stored_role(role: Character) -> BindingRoleSnapshot:
    """已存的角色，写成和森空岛列表里一样的形状。"""
    return BindingRoleSnapshot(
        app_code=role.app_code, nickname=role.nickname, binding_uid=role.uid, game_role_id=role.role_id,
        server_id=role.channel_master_id, server_name=role.server_name, level=role.level,
        is_skland_default=role.is_skland_default, unavailable_reason=None,
    )


def missing_games(stored: Iterable[Character], snapshot: BindingAccountSnapshot) -> set[str]:
    """已存的角色里，森空岛这次整款没列的游戏。列表里有、只是标着删除或封禁的不算。"""
    return {role.app_code for role in stored} & GAME_NAMES.keys() - {role.app_code for role in snapshot.roles}


def nothing_usable(stored: Iterable[Character], snapshot: BindingAccountSnapshot) -> bool:
    """森空岛这次多半没给全：一个能用的角色都没列，已存的某款游戏又整个不见了。"""
    return bool(missing_games(stored, snapshot)) and not any(role.is_available for role in snapshot.roles)


def first_default(roles: list[BindingRoleSnapshot]) -> BindingRoleSnapshot | None:
    """成员头一次有这款游戏的角色时，拿哪个当默认：森空岛标了一个就用它，只有一个角色就是它；否则让他自己选。"""
    marked = [role for role in roles if role.is_skland_default]
    return marked[0] if len(marked) == 1 else roles[0] if len(roles) == 1 else None


async def lock_account(session: AsyncSession, account_id: int) -> SkUser | None:
    """改一个账号之前先锁住它：按编号锁它的每个角色，最后才锁账号，和抽卡同步保存时的顺序一致。

    一句连表的 FOR UPDATE 会锁一个角色、账号、再下一个角色，这时另一个角色的保存（先锁角色再锁账号）正好能和它
    互相等。锁住之后读到的也是全部记录，包括刚保存进来的。SQLite 锁整个库，这两句不加锁。
    """
    roles = select(Character.id).where(Character.account_id == account_id)
    await session.execute(roles.order_by(Character.id).with_for_update())
    return await session.get(SkUser, account_id, with_for_update=True)


async def save_roles(account: SkUser, snapshot: BindingAccountSnapshot, session: AsyncSession) -> set[str]:
    """让这个账号的角色和森空岛的列表一致，返回默认角色因此没了的游戏。由调用方提交。

    列表里整款不见了的游戏，已存的角色先留着：可能是玩家注销了那款游戏，也可能只是森空岛这次没给全，
    而删角色会连抽卡记录一起删。确认真的没了由每天的体检来做。
    """
    had = {role.app_code for role in await get_user_characters(account.owner_id, None, session)}
    defaults = set(await session.scalars(
        select(CharacterDefault.character_id).where(CharacterDefault.owner_id == account.owner_id)))
    listed = {listed_key(role): role for role in snapshot.roles if role.is_available}
    games = {role.app_code for role in snapshot.roles}
    lost: set[str] = set()
    saved: dict[RoleKey, Character] = {}
    for role in await get_account_characters(account.id, session):
        if role.app_code not in games:
            continue
        if stored_key(role) in listed:
            saved[stored_key(role)] = role
            continue
        if role.id in defaults:
            lost.add(role.app_code)
        await session.delete(role)
    for key, role in listed.items():
        if (stored := saved.get(key)) is None:
            stored = saved[key] = Character(
                account_id=account.id, app_code=role.app_code, channel_master_id=role.server_id,
                role_id=role.game_role_id)
            session.add(stored)
        stored.uid, stored.nickname, stored.server_name = role.binding_uid, role.nickname, role.server_name
        stored.level, stored.is_skland_default = role.level, role.is_skland_default
    await session.flush()
    for game in GAME_NAMES.keys() - had:
        if (chosen := first_default([role for role in listed.values() if role.app_code == game])) is not None:
            role_id = saved[listed_key(chosen)].id
            session.add(CharacterDefault(owner_id=account.owner_id, app_code=game, character_id=role_id))
    await session.flush()
    return lost


@refresh_credentials
async def _bound_apps(state: CredentialState) -> list:
    return await SklandAPI.get_binding(CRED(cred=state.cred, token=state.cred_token))


async def games_left(login: SkUser | CredentialState, role: Character) -> set[str] | None:
    """这个角色已经不在森空岛的列表里时，列表里还有哪几款游戏的角色；角色还在、或者问不清时是 None。"""
    try:
        snapshot = BindingAccountSnapshot.from_apps("", await _bound_apps(login))
    except SklandException:
        return None
    usable = {listed_key(one) for one in snapshot.roles if one.is_available}
    # 一个能用的角色都没列，多半是森空岛这次没给全
    return {game for game, _, _ in usable} if usable and stored_key(role) not in usable else None


@dataclass
class Synced:
    """一个账号的角色更新完，要告诉成员的。"""

    lost: set[str]  # 默认角色因此没了的游戏
    listed: set[str]  # 森空岛列了能用的角色的游戏
    missing: set[str]  # 森空岛整款没列、已存的角色先留着的游戏
    dropped: bool  # 有角色连同记录清掉了


async def sync_account(account_id: int, expired: list[int]) -> Synced | None:
    """重新读这个账号的角色并存下；没更新成为 None，其中登录过期的记进 expired。请求期间不占数据库连接。"""
    async with get_session() as session:
        account = await session.get(SkUser, account_id)
        if account is None:
            return None
        state, user_id = CredentialState(account.access_token, account.cred, account.cred_token), account.skland_user_id
    before = state.cred, state.cred_token
    try:
        snapshot = BindingAccountSnapshot.from_apps(user_id, await _bound_apps(state))
        renewed = state if (state.cred, state.cred_token) != before else None
        return await retry_deadlock(partial(_save_sync, account_id, snapshot, renewed))
    except Exception as e:  # 一个账号出什么错都只算它没更新：后面可能还有别的账号
        logger.warning(f"Skland roles not updated: {type(e).__name__}")
        if isinstance(e, SklandException) and says_expired(str(e)):
            expired.append(account_id)
        return None


async def _save_sync(
    account_id: int, snapshot: BindingAccountSnapshot, renewed: CredentialState | None,
) -> Synced | None:
    async with get_session() as session:
        await begin_write(session)
        if (account := await lock_account(session, account_id)) is None:  # 读列表期间解绑了
            return None
        if renewed is not None:
            account.cred, account.cred_token = renewed.cred, renewed.cred_token
        stored = await get_account_characters(account_id, session)
        missing, before = missing_games(stored, snapshot), set(map(stored_key, stored))
        if nothing_usable(stored, snapshot):
            logger.warning("Skland roles not updated: the list has no usable role and lacks a game this account has")
            synced = None
        else:
            lost = await save_roles(account, snapshot, session)
            after = set(map(stored_key, await get_account_characters(account_id, session)))
            listed = {role.app_code for role in snapshot.roles if role.is_available}
            synced = Synced(lost, listed, missing, bool(before - after))
        await session.commit()
    return synced


async def numbered_roles(
    owner_id: int, games: Collection[str], session: AsyncSession,
) -> Sequence[tuple[Character, bool]]:
    """按指令序号查角色和默认标记。旧记录可能把另一款游戏的角色设成默认。"""
    rows = await session.execute(
        select(Character, CharacterDefault.character_id.is_not(None))
        .join(Character.account)
        .outerjoin(Character.default_records.and_(
            CharacterDefault.owner_id == owner_id, CharacterDefault.app_code == Character.app_code))
        .where(SkUser.owner_id == owner_id, Character.app_code.in_(games))
        .order_by(SkUser.id, Character.channel_master_id, Character.role_id))
    return rows.tuples().all()


async def roles_card(
    owner_id: int, session: AsyncSession, *, mode: BindingCardMode = "overview",
    adding: BindingAccountSnapshot | None = None, unbinding: Collection[int] = (),
) -> BoundRolesCard:
    """角色列表卡片的内容。adding：正要添加、还没存的账号；unbinding：正要解绑的账号 id。"""
    shown: dict[int, list[tuple[BindingRoleSnapshot, bool]]] = {}
    had: set[str] = set()
    for role, default in await numbered_roles(owner_id, GAME_NAMES, session):
        had.add(role.app_code)
        is_default = default and role.account_id not in unbinding
        shown.setdefault(role.account_id, []).append((stored_role(role), is_default))
    accounts = [
        (account.id, "pending_unbind" if account.id in unbinding else "bound", shown.get(account.id, []))
        for account in await get_accounts(owner_id, session)
    ]
    if adding is not None:
        chosen = [first_default([role for role in adding.roles if role.is_available and role.app_code == game])
                  for game in GAME_NAMES.keys() - had]
        accounts.append((None, "pending_bind", [(role, any(role is one for one in chosen)) for role in adding.roles]))
    return BoundRolesCard(mode=mode, accounts=_numbered(accounts))


def _numbered(
    accounts: list[tuple[int | None, str, list[tuple[BindingRoleSnapshot, bool]]]],
) -> list[BoundRoleCardAccount]:
    """给账号和角色编号：角色的序号是它在这款游戏里的位置，跨账号接着数，和 get_user_characters 的顺序一致。"""
    games = list(GAME_NAMES)
    counts = dict.fromkeys(games, 0)
    out = []
    for index, (account_id, state, roles) in enumerate(accounts, 1):
        items = []
        roles = sorted(roles, key=lambda pair: (games.index(pair[0].app_code), *listed_key(pair[0])[1:]))
        for role, is_default in roles:
            counts[role.app_code] += role.is_available
            index_in_game = counts[role.app_code] if role.is_available else None
            items.append(BoundRoleCardItem(**role.model_dump(), index=index_in_game, is_local_default=is_default))
        out.append(BoundRoleCardAccount(account_id=account_id, index=index, state=state, roles=items))
    return out
