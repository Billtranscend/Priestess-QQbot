"""签到和预刷新要处理的账号：按签到顺序取编号，一批一批读凭证和角色，刷新过的凭证存回去。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from itertools import batched

from loguru import logger
from nonebot.exception import MatcherException
from sqlalchemy import bindparam, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from plugins import skland_away, skland_roles  # 按模块取：它们自己也要导入 plugins.skland，按名字取会转圈
from priestess.database import get_session

from ..model import SkUser
from ..services.auth import CredentialState

DB_WAITS = (5, 15, 40)  # 数据库连不上时，隔这么多秒再读


async def once_reachable[T](read: Callable[[], Awaitable[T]]) -> T:
    """数据库重启或一时连不上时等一等再读，免得当晚谁都没签上；等完还不行就照常抛出。"""
    for wait in DB_WAITS:
        try:
            return await read()
        except (DBAPIError, OSError) as e:
            logger.warning(f"Nightly sign-in: accounts not read ({type(e).__name__}), again in {wait} s")
        await asyncio.sleep(wait)
    return await read()


async def accounts_to_sign(tell: bool = False) -> tuple[list[int], set[int], set[int]]:
    """按签到顺序取要处理的账号，另留超级用户自己的账号和全部在绑账号给过期提醒。"""
    async with get_session() as session:
        away = await skland_away.paused_owners(session)
        own = await skland_away.superuser_owners(session) if tell else set()
        accounts = await session.execute(select(SkUser.id, SkUser.owner_id).order_by(SkUser.owner_id, SkUser.id))
        todo, mine, present = [], set(), set()
        for key, owner in accounts:
            present.add(key)
            if owner not in away:
                todo.append(key)
            if owner in own:
                mine.add(key)
    return todo, mine, present


@dataclass(slots=True, repr=False)
class SignRole:
    id: int
    app_code: str
    uid: str
    role_id: str
    channel_master_id: str
    server_name: str
    nickname: str


@dataclass(repr=False)  # 默认表示会带上继承来的凭证
class SignAccount(CredentialState):
    """签到会就地更新凭证，两款游戏共用同一份普通值。"""

    id: int
    owner_id: int
    roles: list[SignRole] = field(default_factory=list)


AccountRead = SignAccount | None | type[Exception]


async def _select_accounts(
    wanted: dict[int, set[int] | None], games: tuple[str, ...],
) -> dict[int, AccountRead]:
    accounts: dict[int, AccountRead] = dict.fromkeys(wanted)
    async with get_session() as session:
        if games:
            rows = await session.execute(skland_roles.sign_roles(wanted, games))
            for key, owner, cred, token, access, *role in rows:
                account = accounts[key]
                if not isinstance(account, SignAccount):
                    account = accounts[key] = SignAccount(access, cred, token, key, owner)
                account.roles.append(SignRole(*role))
        else:
            query = select(SkUser.id, SkUser.owner_id, SkUser.cred, SkUser.cred_token).where(SkUser.id.in_(wanted))
            for key, owner, cred, token in await session.execute(query):
                accounts[key] = SignAccount(None, cred, token, key, owner)
    return accounts


async def read_accounts(
    wanted: dict[int, set[int] | None], games: tuple[str, ...] = (),
) -> dict[int, AccountRead]:
    """只在出队前读这一批，预刷新不读角色和授权用的 access_token。"""
    try:
        return await once_reachable(lambda: _select_accounts(wanted, games))
    except MatcherException:
        raise
    except Exception as e:
        # 单个账号读不出来时拆开重读。连接或数据库出错时拆批只会增加负担，留给补签处理。
        if len(wanted) == 1 or isinstance(e, (DBAPIError, PoolTimeout, OSError)):
            return dict.fromkeys(wanted, type(e))
        accounts: dict[int, AccountRead] = {}
        for part in batched(wanted.items(), (len(wanted) + 1) // 2):
            accounts.update(await read_accounts(dict(part), games))
        return accounts


# 解绑后 id 可能复用，核对所有者和旧凭证与写入必须是同一条语句。预刷新只更新 token。
_SAVE_TOKEN = (
    update(SkUser)
    .where(
        SkUser.id == bindparam("account_id"), SkUser.owner_id == bindparam("owner"),
        SkUser.cred == bindparam("old_cred"), SkUser.cred_token == bindparam("old_token"),
    )
    .values(cred_token=bindparam("new_token"))
    .returning(SkUser.id)
    .execution_options(synchronize_session=False)
)
_SAVE_LOGIN = _SAVE_TOKEN.values(cred=bindparam("new_cred"))


async def _save_tokens(session: AsyncSession, label: str, change: dict[str, str | int] | None = None) -> bool:
    """提交签到刷新的 token；保存不了（数据库忙、账号刚被解绑）就放弃，绝不致命：下次用到时会再刷新。
    提交失败后会话必须先回滚才能再用，所以不在这里重试。"""
    try:
        if change is not None:
            statement = _SAVE_LOGIN if "new_cred" in change else _SAVE_TOKEN
            if await session.scalar(statement, change) is None:
                raise StaleDataError
        await session.commit()
        return True
    except MatcherException:
        raise
    except Exception as e:
        await session.rollback()
        logger.warning(f"{label}: refreshed tokens of one account not saved ({type(e).__name__})")
        return False


async def store_refresh(account: SignAccount, before: tuple[str, str], label: str) -> bool:
    """网络请求结束才开短会话，只有重新授权时需要同时写回 cred。"""
    change: dict[str, str | int] = {
        "account_id": account.id, "owner": account.owner_id, "old_cred": before[0],
        "old_token": before[1], "new_token": account.cred_token,
    }
    if account.cred != before[0]:
        change["new_cred"] = account.cred
    async with get_session() as session:
        return await _save_tokens(session, label, change)
