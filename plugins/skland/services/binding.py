"""扫码换来的登录，以及绑定和解绑怎么存。

改自 nonebot-plugin-skland 的 services/binding.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from functools import partial
from typing import Any

from sqlalchemy import Select, select

from plugins.shared import begin_write, retry_deadlock
from priestess.database import get_session

from ..api import SklandAPI, SklandLoginAPI
from ..db_handler import get_account_characters
from ..errors import BindingStateChangedError
from ..model import SkUser
from ..schemas.account import BindingAccountSnapshot
from .accounts import lock_account, save_roles, stored_key


@dataclass(frozen=True, repr=False)  # 默认表示里有凭证
class Login:
    access_token: str
    cred: str
    cred_token: str
    skland_user_id: str


async def login_by_scan(scan_code: str) -> tuple[Login, BindingAccountSnapshot]:
    """扫码确认之后：换登录凭证，读这个账号下的角色。什么都不存。"""
    token = await SklandLoginAPI.get_token_by_scan_code(scan_code)
    cred = await SklandLoginAPI.get_cred(await SklandLoginAPI.get_grant_code(token, 0))
    user_id = cred.userId or await SklandAPI.get_user_ID(cred)
    snapshot = BindingAccountSnapshot.from_apps(user_id, await SklandAPI.get_binding(cred))
    return Login(token, cred.cred, cred.token, user_id), snapshot


def rows_of(what: Any, login: Login, owner_id: int) -> Select:
    """存着这个森空岛账号的行，owner_id 自己的排在前面。"""
    return select(what).where(SkUser.skland_user_id == login.skland_user_id).order_by(SkUser.owner_id != owner_id)


async def save_login(owner_id: int, login: Login, snapshot: BindingAccountSnapshot) -> bool:
    """存下这个账号和它的角色：没有就新建，已经是本人的就换上新凭证。返回原有的角色有没有因此清掉。

    这期间账号绑到了别人名下时抛 BindingStateChangedError，什么都不存。
    """
    return await retry_deadlock(partial(_save_login, owner_id, login, snapshot))


async def _save_login(owner_id: int, login: Login, snapshot: BindingAccountSnapshot) -> bool:
    async with get_session() as session:
        await begin_write(session)
        account_id = await session.scalar(rows_of(SkUser.id, login, owner_id))
        account = await lock_account(session, account_id) if account_id is not None else None
        if account is None:
            account = SkUser(owner_id=owner_id, skland_user_id=login.skland_user_id)
            session.add(account)
        elif account.owner_id != owner_id:
            raise BindingStateChangedError
        account.access_token, account.cred, account.cred_token = login.access_token, login.cred, login.cred_token
        await session.flush()
        before = {stored_key(role) for role in await get_account_characters(account.id, session)}
        await save_roles(account, snapshot, session)
        after = {stored_key(role) for role in await get_account_characters(account.id, session)}
        await session.commit()
    return bool(before - after)


async def unbind(owner_id: int, account_ids: Collection[int]) -> None:
    """删掉这些账号，连同它们的角色、默认角色和抽卡记录。"""
    await retry_deadlock(partial(_unbind, owner_id, account_ids))


async def _unbind(owner_id: int, account_ids: Collection[int]) -> None:
    async with get_session() as session:
        await begin_write(session)
        for account_id in sorted(account_ids):
            account = await lock_account(session, account_id)
            if account is not None and account.owner_id == owner_id:
                await session.delete(account)
        await session.commit()
