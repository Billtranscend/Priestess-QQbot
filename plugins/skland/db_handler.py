"""账号、角色和抽卡记录的查询。角色的先后就是成员看到的序号，别处要按序号找角色都从这里来。

改自 nonebot-plugin-skland 的 db_handler.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from nonebot import logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_scoped_session
from sqlalchemy.orm import joinedload

from .model import Character, CharacterDefault, SkUser

Session = AsyncSession | async_scoped_session


async def get_accounts(owner_id: int, session: Session) -> list[SkUser]:
    return list(await session.scalars(select(SkUser).where(SkUser.owner_id == owner_id).order_by(SkUser.id)))


async def select_all_accounts(session: Session) -> list[SkUser]:
    return list(await session.scalars(select(SkUser).order_by(SkUser.owner_id, SkUser.id)))


async def get_account_characters(account_id: int, session: Session) -> list[Character]:
    return list(await session.scalars(
        select(Character)
        .where(Character.account_id == account_id)
        .order_by(Character.app_code, Character.channel_master_id, Character.role_id)
    ))


async def get_user_characters(owner_id: int, app_code: str | None, session: Session) -> list[Character]:
    """成员在这款游戏（None 为两款）里的角色，排在第几个就是几号。"""
    query = (
        select(Character)
        .join(Character.account)
        .where(SkUser.owner_id == owner_id)
        .options(joinedload(Character.account))
        .order_by(SkUser.id, Character.channel_master_id, Character.role_id)
    )
    if app_code is not None:
        query = query.where(Character.app_code == app_code)
    return list(await session.scalars(query))


async def get_default_character(owner_id: int, app_code: str, session: Session) -> Character | None:
    return await session.scalar(
        select(Character)
        .join(CharacterDefault, CharacterDefault.character_id == Character.id)
        .join(Character.account)
        .where(
            CharacterDefault.owner_id == owner_id, CharacterDefault.app_code == app_code,
            Character.app_code == app_code, SkUser.owner_id == owner_id,
        )
        .options(joinedload(Character.account))
    )


async def get_character_by_index(owner_id: int, app_code: str, index: int, session: Session) -> Character | None:
    roles = await get_user_characters(owner_id, app_code, session)
    return roles[index - 1] if 1 <= index <= len(roles) else None


async def set_default_character(owner_id: int, app_code: str, character_id: int, session: Session) -> None:
    """换默认角色，由调用方提交。角色不是他的，或者不是这款游戏的，抛 ValueError。"""
    own = select(Character.id).join(Character.account).where(
        Character.id == character_id, Character.app_code == app_code, SkUser.owner_id == owner_id)
    if await session.scalar(own) is None:
        raise ValueError("character does not belong to the requested owner and game")
    await session.merge(CharacterDefault(owner_id=owner_id, app_code=app_code, character_id=character_id))


async def keep_tokens(session: Session, who: str) -> None:
    """保存途中续期的 token。数据库忙时只记一条（who 是哪条指令）：该给成员的回答不作废，token 下次用到时再续。"""
    try:
        await session.commit()
    except Exception as e:
        logger.warning(f"{who}: refreshed token not saved ({type(e).__name__})")
