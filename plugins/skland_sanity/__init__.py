"""/理智：明日方舟和终末地默认角色当前的理智，以及多久后回满。"""

from __future__ import annotations

import time
from dataclasses import dataclass

from nonebot import require
from nonebot.plugin import PluginMetadata
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

require("plugins.skland")

from plugins.members import owner_id_of
from plugins.skland.api import BAD_ANSWER, SklandAPI
from plugins.skland.db_handler import keep_tokens
from plugins.skland.errors import RequestException, SklandException
from plugins.skland.model import Character, SkUser
from plugins.skland.replies import NOT_BOUND, reason
from plugins.skland.schemas.account import CRED
from plugins.skland.services.auth import refresh_credentials
from plugins.skland_roles import default_role
from priestess import Asked, command, finish
from priestess.database import get_session

__plugin_meta__ = PluginMetadata(
    name="Sanity",
    description="明日方舟和终末地当前的理智，以及多久后回满。",
    usage="/理智",
    type="application",
)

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


GAMES = {"arknights": ("明日方舟", _arknights), "endfield": ("终末地", _endfield)}


async def _fetch(session: AsyncSession, owner_id: int, game: str) -> Sanity | None:
    """成员在某个游戏里默认角色的理智（None：没有该角色，或者没读到）。"""
    selected = await default_role(session, owner_id, game)
    return await GAMES[game][1](*selected) if selected is not None else None


async def _bound(session: AsyncSession, person: str) -> int | None:
    """这个人的成员编号；一个森空岛账号都没绑的是 None。"""
    owner_id = await owner_id_of(session, person)
    if owner_id is None or (await session.scalars(select(SkUser.id).where(SkUser.owner_id == owner_id).limit(1))).first() is None:
        return None
    return owner_id


def _remaining(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}小时{seconds % 3600 // 60}分"


@command("理智")
async def sanity(asked: Asked) -> None:
    lines = []
    async with get_session(autoflush=False) as session:  # 刷新的 token 留到最后才提交：查下一个游戏时不占着写锁
        user = await _bound(session, asked.sender.id)
        if user is None:
            await finish(NOT_BOUND, at_sender=True)
        for game, (label, _) in GAMES.items():
            try:
                state = await _fetch(session, user, game)
            except SklandException as e:
                lines.append(f"{label}：查询失败（{reason(str(e))}）")
                continue
            if state is None:
                continue
            note = "已回满" if state.is_full else f"约 {_remaining(state.full_ts - time.time())}后回满"
            lines.append(f"{label}：理智 {min(state.current, state.maximum)}/{state.maximum}，{note}")
        await keep_tokens(session, "Sanity")
    await finish("\n".join(lines) or "没有找到已绑定的明日方舟或终末地角色", at_sender=True)
