"""角色都很久没登录游戏的森空岛账号（14 天规则）：怎么判断，怎么问，所有账号查完以后怎么清。

账号下每个明日方舟、终末地角色都超过 DAYS 天没登录游戏，每天的体检就解绑这个账号并清除它的记录，不留备份。
最后登录时间：明日方舟看 player/info 的 status.lastOnlineTs，终末地看角色卡片的 base.lastLoginTime（都是秒）。
用机器人不算登录；每晚签到也不会改这两个时间。最近 DAYS 天里有官方抽卡记录的角色一定登录过，不用再问。
"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from urllib.parse import urlencode

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from plugins import skland_away
from plugins.skland.db_handler import get_account_characters
from plugins.skland.errors import AccountOperationInProgress
from plugins.skland.model import Character, GachaRecord, SkUser
from plugins.skland.services import login_check, removal
from plugins.skland.services.accounts import managing, stored_key
from priestess.database import get_session

from . import probing, removing

DAYS = 14
DAY = 86400
UNCLEAR_MIN = 1  # 问不清的多于这么多个、又多于一成，这次就一个都不清：森空岛的回答靠不住
INACTIVE, ACTIVE, UNCLEAR = "inactive", "active", "unclear"
PLAYER_INFO_URL = f"{login_check.BASE}/game/player/info"  # 明日方舟：status.lastOnlineTs
EF_CARD_URL = "https://zonai.skland.com/web/v1/game/endfield/card/detail"  # 终末地：base.lastLoginTime

candidates: list[tuple[int, int, str | None]] = []  # 这次运行按 14 天规则该清的（账号, 所有者, 森空岛用户 id）：所有账号查完再一起处理
superusers: set[int] = set()  # 超级用户自己是哪几个成员：不按 14 天规则清（和按离开解绑一样免）


def login_of(app_code: str, payload: dict) -> int | None:
    """回答里的最后登录时间（秒）；没有、不是整数、不是 10 位的秒数时为 None。"""
    raw = _dig(payload, ("data", "status", "lastOnlineTs") if app_code == "arknights" else ("data", "detail", "base", "lastLoginTime"))
    if isinstance(raw, bool):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if 10**9 <= value < 10**10 else None


def _dig(payload, keys: tuple[str, ...]):
    """一层层往下取；哪一层不是字典（森空岛维护时会回别的东西）就是 None。"""
    for key in keys:
        if not isinstance(payload, dict):
            return None
        payload = payload.get(key)
    return payload


def pulled_lately(pulls: list[int | None], now: float) -> bool:
    """有角色最近 DAYS 天里有官方抽卡记录：一定登录过。"""
    return any(p is not None and now - p <= DAYS * DAY for p in pulls)


def verdict(logins: list[int | None], pulls: list[int | None], now: float) -> str:
    """一个账号的结论。logins、pulls 按角色一一对应：最后登录时间、最后一次官方抽卡的时间（没有为 None）。

    UNCLEAR：没有角色；有角色读不到；有登录时间在将来；或者登录之后一天以上还有官方抽卡（这个登录时间不对）。
    INACTIVE：每个角色都超过 DAYS 天没登录。其余是 ACTIVE。
    """
    if not logins or any(t is None or t > now + DAY for t in logins):
        return UNCLEAR
    if any(p is not None and p > t + DAY for t, p in zip(logins, pulls)):
        return UNCLEAR
    return INACTIVE if all(now - t > DAYS * DAY for t in logins) else ACTIVE


# ── 问和清 ─────────────────────────────────────────────────────────


async def _last_pulls(session, roles: list[Character]) -> dict[int, int]:
    """每个角色最后一次官方抽卡的时间（不算从小黑盒导入的，那些位置是负数）。"""
    rows = await session.execute(
        select(GachaRecord.character_id, func.max(GachaRecord.gacha_ts))
        .where(GachaRecord.character_id.in_([char.id for char in roles]), GachaRecord.pos >= 0).group_by(GachaRecord.character_id))
    return {character_id: ts for character_id, ts in rows.all()}


async def _last_login(user: SkUser, char: Character) -> int | None:
    """森空岛给的这个角色最后一次登录游戏的时间（秒）；问不到、回答不对时为 None。"""
    if char.app_code == "endfield":
        url = f"{EF_CARD_URL}?" + urlencode({"roleId": char.role_id, "serverId": char.channel_master_id, "userId": user.skland_user_id})
    else:
        url = f"{PLAYER_INFO_URL}?" + urlencode({"uid": char.uid})
    payload = await login_check.signed_get(url, user)
    return login_of(char.app_code, payload) if payload.get("code") == 0 else None


async def state_of(user: SkUser, session, now: float, listed: set[tuple[str, str, str]] | None) -> tuple[str, int, list]:
    """（这个账号按 14 天规则的结论，问了森空岛没有：1 或 0，每个角色几天没登录）。最近有官方抽卡的不用问。

    listed 是这次绑定列表里可用的角色：没读到列表，或者列表里有数据库还没存的角色（新绑的、这次没同步上的），
    只看存着的角色会漏掉刚玩过的那个，所以不判。"""
    roles = [c for c in await get_account_characters(user.id, session) if c.app_code in probing.CHECKED_APPS and c.role_id]
    if not roles or listed is None or not listed <= set(map(stored_key, roles)):
        return UNCLEAR, 0, []
    pulls = await _last_pulls(session, roles)
    if pulled_lately(list(pulls.values()), now):
        return ACTIVE, 0, []
    logins = []
    for char in roles:
        logins.append(await _last_login(user, char))
        await asyncio.sleep(probing.GAP)
    days = [f"{char.app_code} {'?' if t is None else int((now - t) // 86400)}d" for char, t in zip(roles, logins)]
    return verdict(logins, [pulls.get(char.id) for char in roles], now), 1, days


async def settle(apply: bool, stats: Counter, touched: set[int]) -> None:
    """所有账号都查完以后处理 14 天规则找到的账号。不留备份，所以多得不正常（超过本次上限，或问不清的太多）
    就一个都不清；预览只数人数。清之前在账号锁里重新问一遍。"""
    found = sorted(candidates)
    stats["inactive_found"] = len(found)
    if not found:
        return
    limit = removing.limits.get("inactive_accounts")
    if limit is not None and len(found) > limit:
        stats["inactive_braked"] = len(found)
    elif stats["inactive_unclear"] > max(UNCLEAR_MIN, stats["inactive_read"] // 10):
        stats["inactive_braked"], stats["inactive_braked_unclear"] = len(found), 1  # 「不限」也不解除这一条
    if stats["inactive_braked"]:
        logger.warning(f"Skland health check: {len(found)} inactive accounts found but none erased (over the cap, or too many unclear)")
        return
    if not apply:
        return
    for account_id, owner_id, skland_user_id in found:
        try:
            if await _erase(account_id, owner_id, skland_user_id, stats):
                touched.add(owner_id)
        except Exception as e:  # 一个账号出错不能停下其余的，也不能让已经清掉的不进报告
            stats["errors"] += 1
            logger.warning(f"Skland health check: inactive account {account_id} skipped after {removing.why(e)}")


async def _keep_token(session: AsyncSession) -> None:
    """刚才续期的 token 留着；存不下就算了，下次用到时会再续。"""
    try:
        await session.commit()
    except Exception as e:
        await session.rollback()
        logger.warning(f"Skland health check: refreshed tokens of one account not saved ({type(e).__name__})")


async def _erase(account_id: int, owner_id: int, skland_user_id: str | None, stats: Counter) -> bool:
    """在账号锁里重新登录、重新读绑定列表、重新问一遍，还是每个角色都超过 14 天没登录才清：
    账号连同角色、默认角色和全部抽卡记录，不留备份。扫描之后换了人（编号被别的账号用了、交给了别人、
    换了森空岛账号）或者成了超级用户的，都不清。"""
    try:
        with managing(owner_id):
            async with get_session(autoflush=False, expire_on_commit=False) as session:
                user = await session.get(SkUser, account_id)
                if user is None or user.owner_id != owner_id or user.skland_user_id != skland_user_id or owner_id in await skland_away.superuser_owners(session):
                    stats["inactive_spared"] += 1
                    return False
                state, apps = await login_check.login(user)
                found = (await state_of(user, session, time.time(), probing.available(user, apps)))[0] if state == "ok" else UNCLEAR
                if found != INACTIVE:
                    stats["inactive_spared"] += 1  # 这期间登录过游戏，或者这次问不清
                    if session.dirty:
                        await _keep_token(session)
                    return False
                await removal.erase_user(user, session)
                await session.commit()
    except AccountOperationInProgress:
        stats["busy_skipped"] += 1
        return False
    except login_check.NetworkError:
        stats["network_skipped"] += 1
        return False
    stats["inactive_accounts"] += 1
    logger.info(f"Skland health check: erased account {account_id} (inactive_accounts, no backup)")
    return True
