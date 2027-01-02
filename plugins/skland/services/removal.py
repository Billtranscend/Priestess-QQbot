"""删掉一个账号或一个角色，连同它下面的一切；都不提交，由调用方做。

remove_… 把删掉的整行交回去（体检写进备份），erase_… 什么都不留。显式逐表删：不管数据库是否执行 ON DELETE CASCADE 都正确。
补回抽卡记录时按备份顺序重新编号，同池异名取最先写入的名字，所以备份要按记录编号排。
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db_handler import get_account_characters
from ..model import Character, CharacterDefault, GachaRecord, SkUser
from .accounts import lock_account


def _row(obj) -> dict:
    return {column.name: getattr(obj, column.name) for column in obj.__table__.columns}


async def _lock_role(session: AsyncSession, character_id: int) -> None:
    """删之前按抽卡同步保存时的顺序（角色、再账号，同一句 FOR UPDATE）锁住要删的行（PostgreSQL；SQLite 锁整个库，
    这句不加锁）：不会和正在保存的同步互相等死，备份读到的也是要删的全部记录，包括刚保存进来的。"""
    await session.execute(select(Character.id, SkUser.id).join(Character.account).where(Character.id == character_id).with_for_update())


async def remove_role(char: Character, session: AsyncSession, export: dict | None) -> None:
    """锁住角色后收集所需的备份，再删掉角色、抽卡记录和默认角色。"""
    await _lock_role(session, char.id)
    if export is not None:
        records = await session.scalars(
            select(GachaRecord).where(GachaRecord.character_id == char.id).order_by(GachaRecord.id))
        export["skland_gacha_record"] += [_row(r) for r in records]
        export["skland_characters"].append(_row(char))
    await session.execute(delete(GachaRecord).where(GachaRecord.character_id == char.id))
    await session.execute(delete(CharacterDefault).where(CharacterDefault.character_id == char.id))
    await session.execute(delete(Character).where(Character.id == char.id))
    await session.flush()


async def remove_user(user: SkUser, session: AsyncSession, export: dict | None) -> None:
    """先按编号锁角色，再锁账号，收集所需的备份后解绑。"""
    await lock_account(session, user.id)
    role_ids = select(Character.id).where(Character.account_id == user.id)
    if export is not None:
        records = await session.scalars(
            select(GachaRecord).where(GachaRecord.character_id.in_(role_ids)).order_by(GachaRecord.id))
        export["skland_gacha_record"] += [_row(r) for r in records]
        export["skland_characters"] += [_row(c) for c in await get_account_characters(user.id, session)]
        export["skland_user"].append(_row(user))
    await session.execute(delete(GachaRecord).where(GachaRecord.character_id.in_(role_ids)))
    await session.execute(delete(CharacterDefault).where(CharacterDefault.character_id.in_(role_ids)))
    await session.execute(delete(Character).where(Character.account_id == user.id))
    await session.execute(delete(SkUser).where(SkUser.id == user.id))
    await session.flush()


async def erase_role(char: Character, session: AsyncSession) -> None:
    """删除角色，不留备份。"""
    await remove_role(char, session, None)


async def erase_user(user: SkUser, session: AsyncSession) -> None:
    """解绑账号，不留备份。"""
    await remove_user(user, session, None)
