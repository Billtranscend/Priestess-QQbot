"""/理智：明日方舟和终末地默认角色当前的理智，以及多久后回满。"""

from __future__ import annotations

import time
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from plugins.members import owner_id_of
from plugins.skland.api import BAD_ANSWER, SklandAPI
from plugins.skland.db_handler import get_accounts, keep_tokens
from plugins.skland.errors import RequestException, SklandException, role_refused
from plugins.skland.model import Character, SkUser
from plugins.skland.replies import ROLE_CHANGED, not_bound, reason
from plugins.skland.schemas.account import CRED
from plugins.skland.services.accounts import games_left
from plugins.skland.services.auth import refresh_credentials
from plugins.skland_roles import default_role
from priestess import Asked, command, finish
from priestess.database import get_session


@dataclass
class Sanity:
    current: int
    maximum: int
    full_ts: float

    @property
    def is_full(self) -> bool:
        return self.current >= self.maximum or time.time() >= self.full_ts


@refresh_credentials
async def _arknights(user: SkUser, role: Character) -> Sanity:
    card = await SklandAPI.ark_card(CRED(cred=user.cred, token=user.cred_token), role.uid)
    ap = card.status.ap
    return Sanity(ap.ap_now, ap.max, float(ap.completeRecoveryTime))


@refresh_credentials
async def _endfield(user: SkUser, role: Character) -> Sanity | None:
    card = await SklandAPI.endfield_card(
        CRED(cred=user.cred, token=user.cred_token),
        user_id=user.skland_user_id, role_id=role.role_id, server_id=role.channel_master_id,
    )
    dungeon = card.dungeon
    try:
        current, maximum = int(dungeon.curStamina or 0), int(dungeon.maxStamina or 0)
        if maximum <= 0 or not dungeon.maxTs:  # 森空岛没给上限或回满时间：说明不了什么，当作这次没读到（不能报“已回满”）
            return None
        return Sanity(current, maximum, int(float(dungeon.maxTs)))  # nan 和 inf 到 int 这一步才报错
    except (ValueError, OverflowError):
        raise RequestException(BAD_ANSWER) from None


NO_ROLES = "没有找到已绑定的明日方舟或终末地角色"
GAMES = {"arknights": ("明日方舟", _arknights), "endfield": ("终末地", _endfield)}


async def _fetch(session: AsyncSession, owner_id: int, game: str) -> Sanity | None:
    """成员在某个游戏里默认角色的理智（None：没有该角色，或者没读到）。"""
    selected = await default_role(session, owner_id, game)
    return await GAMES[game][1](*selected) if selected is not None else None


async def _why(session: AsyncSession, owner_id: int, game: str, e: SklandException) -> str | None:
    """这款游戏为什么没查到；森空岛里已经没有它的角色时是 None：和没绑过一样，不说。"""
    selected = await default_role(session, owner_id, game)
    left = await games_left(*selected) if selected is not None and role_refused(e) else None
    if left is None:
        return reason(str(e))
    return ROLE_CHANGED.format(GAMES[game][0]) if game in left else None


def _remaining(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}小时{seconds % 3600 // 60}分"


@command("理智")
async def sanity(asked: Asked) -> None:
    lines, unread = [], False
    async with get_session(autoflush=False) as session:  # 刷新的 token 留到最后才提交：查下一个游戏时不占着写锁
        owner_id = await owner_id_of(session, asked.sender.id)
        if owner_id is None or not await get_accounts(owner_id, session):
            await finish(await not_bound(owner_id), at_sender=True)
        for game, (label, _) in GAMES.items():
            try:
                state = await _fetch(session, owner_id, game)
            except SklandException as e:
                if (why := await _why(session, owner_id, game, e)) is not None:
                    lines.append(f"{label}：查询失败（{why}）")
                continue
            if state is None:
                unread = unread or await default_role(session, owner_id, game) is not None
                continue
            note = "已回满" if state.is_full else f"约 {_remaining(state.full_ts - time.time())}后回满"
            lines.append(f"{label}：理智 {min(state.current, state.maximum)}/{state.maximum}，{note}")
        await keep_tokens(session, "Sanity")
    await finish("\n".join(lines) or (BAD_ANSWER if unread else NO_ROLES), at_sender=True)
