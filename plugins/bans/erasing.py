"""封禁名单上的人还绑着什么，连同别处记着的一起删掉，不留备份。别的插件按名字从已经加载的里面找，绝不导入。"""

from __future__ import annotations

import asyncio
import sys
from collections import Counter

from loguru import logger
from sqlalchemy import func, or_, select

from plugins.members.model import OPENID, Bind
from plugins.shared import blocked_skland
from plugins.skland.errors import AccountOperationInProgress
from plugins.skland.model import Character, GachaRecord, SkUser
from plugins.skland.services import removal
from plugins.skland.services.accounts import managing
from priestess import blocked
from priestess.database import get_session


async def _erase_account(account_id: int, owner_id: int, done: Counter) -> set[int]:
    """在账号锁里删掉这个账号，连同角色、默认角色和抽卡记录，不留备份；删了多少计入 done。
    只返回已提交删除的方舟角色号。账号正忙时计入 done["busy"]，这次不删。"""
    try:
        with managing(owner_id):
            async with get_session(autoflush=False, expire_on_commit=False) as session:
                user = await session.get(SkUser, account_id)
                if user is None:
                    return set()
                roles = select(Character.id).where(Character.account_id == account_id)
                ark_roles = set(await session.scalars(roles.where(Character.app_code == "arknights")))
                role_count = await session.scalar(select(func.count()).select_from(roles.subquery()))
                record_count = await session.scalar(select(func.count(GachaRecord.id)).where(GachaRecord.character_id.in_(roles)))
                await removal.erase_user(user, session)
                await session.commit()
        done.update(accounts=1, roles=role_count or 0, records=record_count or 0)
        return ark_roles
    except AccountOperationInProgress:
        done["busy"] += 1
        logger.warning("Skland blocked: one account is busy, left for the next night or start")
        return set()


async def forget_backups(owners: set[int], accounts: set[int]) -> set[str]:
    """体检删除前的备份里有他们的登录和抽卡记录，谁再绑同一个森空岛账号就补给谁：去掉，返回是哪些森空岛账号。

    现在绑在别人那里的不算在内：进了封禁名单，那个人的也会被删掉。"""
    health = sys.modules.get("plugins.skland_health.removing")
    if health is None:
        return set()
    try:
        found = await asyncio.to_thread(health.forget, owners, accounts)
    except Exception as e:
        logger.warning(f"Skland blocked: the removal backups still know them ({type(e).__name__})")
        return set()
    async with get_session() as session:
        held = select(SkUser.skland_user_id).where(SkUser.skland_user_id.in_(found), SkUser.owner_id.not_in(owners))
        return found - set(await session.scalars(held))


async def _forget_locally(names: set[str]) -> None:
    """只在本机的插件（local_plugins）也可能记着成员：有 forget_members 的，请它自己清掉。只看已经加载的，绝不导入。"""
    for name, plugin in [*sys.modules.items()]:
        if name.startswith("local_plugins.") and name.count(".") == 1 and hasattr(plugin, "forget_members"):
            try:
                await plugin.forget_members(names)
            except Exception as e:
                logger.warning(f"Skland blocked: a local plugin still knows them ({type(e).__name__})")


async def _forget_on_boards(owners: set[int], names: set[str], ark_roles: set[int]) -> int:
    """清除方舟练度快照、回响榜和配装记录，只把后两项计入榜单份数；本机的插件记着的也清掉。

    终末地攻略按成员编号记人（owners），本机的插件按 openid（names）。两样分开给：给错了不会报错，只是一条也没删。"""
    if names:
        await _forget_locally(names)
    wiki = sys.modules.get("plugins.arknights_wiki.services")
    if wiki is not None and ark_roles:
        try:
            await wiki.forget(ark_roles)
        except Exception as e:
            logger.warning(f"Skland blocked: roster snapshots not removed ({type(e).__name__})")
    guide = sys.modules.get("plugins.endfield_guide")  # 没加载终末地攻略时没有它；这里绝不导入
    if guide is None or not owners:
        return 0
    try:
        return await guide.forget_members(owners)
    except Exception as e:
        logger.warning(f"Skland health check: board records not removed ({type(e).__name__})")
        return 0


async def _forget_heybox() -> None:
    """导入小黑盒时保存的回答也马上删。没删成的，它自己每天那一次会删。"""
    heybox = sys.modules.get("plugins.heybox_import")
    if heybox is None:
        return
    try:
        await heybox.drop_unbound()
    except Exception as e:
        logger.warning(f"Skland blocked: kept Heybox answers not removed ({type(e).__name__})")


async def erase_blocked() -> Counter:
    """封禁名单上的人（openid，或森空岛账号）还绑着的账号：连同角色、默认角色和抽卡记录删掉，不留备份；
    回响榜和配装里他们的那份、和这些账号主人的也删掉。返回 Counter：accounts、roles、records、boards、busy。"""
    people, skland = blocked.everybody(), blocked_skland()
    done: Counter = Counter()
    if not people and not skland:
        return done
    async with get_session() as session:
        banned = select(Bind.bind_id).where(Bind.platform == OPENID, Bind.platform_id.in_(people))
        owners = set((await session.scalars(banned)).all())
        found = (await session.execute(select(SkUser.id, SkUser.owner_id).where(or_(SkUser.owner_id.in_(owners), SkUser.skland_user_id.in_(skland))))).all()
        owners |= {owner for _, owner in found}
        theirs = select(Bind.platform_id).where(Bind.platform == OPENID, Bind.bind_id.in_(owners))
        names = {*people, *await session.scalars(theirs)}
    ark_roles: set[int] = set()
    try:
        for account_id, owner_id in found:
            ark_roles.update(await _erase_account(account_id, owner_id, done))
    finally:
        # 后一个账号提交失败时，前面已提交的快照仍须清除。
        done["boards"] += await _forget_on_boards(owners, names, ark_roles)
    if done["accounts"]:
        logger.info(f"Skland blocked: {done['accounts']} account(s) unbound and erased, {done['records']} gacha record(s), no backup")
        await _forget_heybox()
    return done
