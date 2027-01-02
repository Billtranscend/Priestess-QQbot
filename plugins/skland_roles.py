"""成员的各项功能使用哪个森空岛角色。

一个成员（plugins/members 的编号，即 `SkUser.owner_id`）可以绑定多个森空岛账号，每个账号下
又有多个角色。本项目的排行榜、统计和理智查询按每个成员每个游戏只用一个角色：成员的默认角色
（`skland_character_default`），由 `/skl切换终末地角色` 或 switch_default 修改。例外：定活跃档时看
每个角色（member_roles）；卫戍榜取每个成员奖杯最多的明日方舟角色。
"""

from __future__ import annotations

from loguru import logger
from sqlalchemy import Select, false, or_, select, tuple_
from sqlalchemy.exc import IntegrityError

from plugins.skland.db_handler import get_default_character, get_user_characters, set_default_character
from plugins.skland.model import Character, CharacterDefault, SkUser
from plugins.skland.services.accounts import GAME_NAMES, managing
from priestess.buttons import Rows, rows_fit
from priestess.database import get_session

LOOK_AT = "看 {}"  # 他的另一个角色

def default_roles(*app_codes: str) -> Select:
    """一次查所选游戏的默认角色，并核对角色所属的游戏和成员。"""
    return (
        select(CharacterDefault.owner_id, SkUser, Character)
        .join(Character, Character.id == CharacterDefault.character_id)
        .join(SkUser, SkUser.id == Character.account_id)
        .where(CharacterDefault.app_code.in_(app_codes), Character.app_code == CharacterDefault.app_code,
               SkUser.owner_id == CharacterDefault.owner_id)
    )


def sign_roles(accounts: dict[int, set[int] | None], games: tuple[str, ...]) -> Select:
    """一次取一批账号的签到字段，None 表示该账号还没读过角色。"""
    # 签到包括没有默认角色的账号。补签时同一批里可能既有没轮到的账号，也有只剩几个角色的账号。
    whole = [key for key, pending in accounts.items() if pending is None]
    conditions = [Character.account_id.in_(whole)] if whole else []
    if len(whole) < len(accounts):
        pairs = [(key, role) for key, pending in accounts.items() if pending for role in pending]
        conditions.append(tuple_(Character.account_id, Character.id).in_(pairs))
    return (
        select(
            SkUser.id, SkUser.owner_id, SkUser.cred, SkUser.cred_token, SkUser.access_token,
            Character.id, Character.app_code, Character.uid, Character.role_id, Character.channel_master_id,
            Character.server_name, Character.nickname,
        )
        .join_from(Character, SkUser, SkUser.id == Character.account_id)
        .where(or_(false(), *conditions), Character.app_code.in_(games))
        .order_by(Character.account_id, Character.app_code, Character.channel_master_id, Character.role_id)
    )


async def member_roles(session, owner_id: int, app_code: str) -> list[tuple[SkUser, Character]]:
    """成员在某个游戏里绑定的所有（账号，角色）。"""
    rows = await session.execute(
        select(SkUser, Character).join(Character, Character.account_id == SkUser.id).where(SkUser.owner_id == owner_id, Character.app_code == app_code)
    )
    return [(row[0], row[1]) for row in rows]


async def default_role(session, owner_id: int, app_code: str) -> tuple[SkUser, Character] | None:
    """成员的指令在某个游戏里使用的（账号，角色），没有时为 None。"""
    row = (await session.execute(default_roles(app_code).where(CharacterDefault.owner_id == owner_id))).first()
    return (row[1], row[2]) if row else None


async def other_roles(session, owner_id: int, app_code: str) -> list[tuple[int, Character]]:
    """成员某个游戏里默认角色以外的角色和它们的序号；只有一个角色时为空。序号是角色在
    get_user_characters 里的位置，同 /skl角色 卡片和 /skl切换…角色。"""
    roles = await get_user_characters(owner_id, app_code, session)
    if len(roles) < 2:
        return []
    default = await get_default_character(owner_id, app_code, session)
    return [(number, role) for number, role in enumerate(roles, 1) if default is None or role.id != default.id]


async def look_at_others(session, owner_id: int, app_code: str, command: str, *, with_pulls: bool = False) -> Rows:
    """默认角色没有可看的时挂在那句话下面的按钮：直接看他别的角色，不用先切换。with_pulls 只列有抽卡记录的。"""
    others = await other_roles(session, owner_id, app_code)
    if with_pulls and others:
        has = set(await session.scalars(select(Character.id).where(
            Character.id.in_([role.id for _, role in others]), Character.gacha_records.any())))
        others = [(number, role) for number, role in others if role.id in has]
    rows = rows_fit([(LOOK_AT.format(role.nickname), f"{command} 角色{number}") for number, role in others])
    await session.close()
    return rows


async def switch_default(session, owner_id: int, character_id: int, app_code: str) -> bool:
    """把成员某个游戏的默认角色换成这个角色并提交，同 /skl切换…角色。换了为 True；已经是默认、
    角色已不属于他时不换，为 False。成员正在绑定、解绑或更新角色时抛 AccountOperationInProgress。"""
    try:
        with managing(owner_id):
            current = await default_role(session, owner_id, app_code)
            if current is not None and current[1].id == character_id:
                return False
            await set_default_character(owner_id, app_code, character_id, session)
            await session.commit()
    except (IntegrityError, ValueError):
        await session.rollback()
        return False
    return True


async def ensure_defaults(session, owner_ids: list[int] | None = None) -> int:
    """给每个成员在其有角色的每个游戏里设一个默认角色；返回设置了多少个。

    绑定时只给还没有默认角色的游戏选一个。默认角色随角色一起消失时（上面被移除），成员的指令就会要求他先选一个。
    一次查出所有还缺默认角色的（成员, 游戏）的候选角色，每组取排在最前的一个。
    """
    has_default = select(CharacterDefault.owner_id).where(CharacterDefault.owner_id == SkUser.owner_id, CharacterDefault.app_code == Character.app_code)
    query = (
        select(SkUser.owner_id, Character.app_code, Character.id)
        .select_from(Character)
        .join(Character.account)
        .where(Character.app_code.in_(GAME_NAMES), Character.role_id != "", ~has_default.exists())
        .order_by(SkUser.owner_id, Character.app_code, Character.is_skland_default.desc(), Character.id)
    )
    if owner_ids is not None:
        query = query.where(SkUser.owner_id.in_(owner_ids))
    fixed: set[tuple[int, str]] = set()
    for owner_id, app_code, role_id in await session.execute(query):
        if (owner_id, app_code) not in fixed:
            fixed.add((owner_id, app_code))
            session.add(CharacterDefault(owner_id=owner_id, app_code=app_code, character_id=role_id))
    await session.flush()
    return len(fixed)


async def restore_defaults(owner_id: int, who: str) -> None:
    """默认角色跟着没了的角色或解绑的账号一起没了：马上从剩下的角色里补上，不等明早的体检。
    该存的、该删的都已经存好，补不了也不能说成失败，只记一条（who 是哪件事）。"""
    try:
        async with get_session() as session:
            await ensure_defaults(session, [owner_id])
            await session.commit()
    except Exception as e:
        logger.warning(f"{who}: default roles not checked ({type(e).__name__})")
