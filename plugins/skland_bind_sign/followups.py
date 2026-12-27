"""绑定保存之后，在后台做的事：签到一次，更新一次卫戍榜成绩，读一次高难关卡的通关记录。"""

from __future__ import annotations

import asyncio
import sys
from collections import Counter
from contextvars import Context

from plugins.skland.db_handler import get_accounts
from plugins.skland.nightly import sign_account
from plugins.skland.services.sign import sign_failed
from priestess import logger
from priestess.app import in_background
from priestess.database import get_session


def after_binding(owner_id: int) -> None:
    """首次绑定和新加的账号才需要：每晚的签到和通关记录只有午夜之前绑定的账号，全员的卫戍榜每天 10:30 才更新。"""
    in_background(_follow_up(owner_id), "Skland binding: what follows it")


async def _follow_up(owner_id: int) -> None:
    signed = {}
    try:
        signed = await sign_once(owner_id)
        logger.info(f"Skland sign-in after binding done: {signed}")
    except Exception as e:
        logger.warning(f"Skland sign-in after binding failed: {type(e).__name__}")
    await _rank(owner_id)
    if any(key.startswith("endfield") for key in signed):  # 存记录的文件有几十 MB，没有终末地角色的不去读写它
        await _read_clears(owner_id)


async def _rank(owner_id: int) -> None:
    garrison = sys.modules.get("plugins.arknights_garrison")  # 加载了卫戍榜才有；绝不从这里导入
    if garrison is None:
        return
    try:
        # 在空的上下文里运行：卫戍榜更新是独立的后台任务，不沿用绑定那条指令的上下文
        said = await asyncio.get_running_loop().create_task(garrison.refresh_one(owner_id), context=Context())
        updated = said.startswith("卫戍榜成绩已更新")
        logger.info(f"Stronghold board after binding: {'updated' if updated else 'nothing to show'}")
    except Exception as e:
        logger.warning(f"Stronghold board after binding failed: {type(e).__name__}")


async def _read_clears(owner_id: int) -> None:
    """战争回响和影拓丰碑的通关记录：竞速榜和「我的2026」用。"""
    if (guide := sys.modules.get("plugins.endfield_guide")) is None:
        return
    try:
        outcome, _, clears = await guide.echo_store.refresh(owner_id)
        logger.info(f"Endfield clear times after binding: {outcome}, {len(clears)} of them")
    except Exception as e:
        logger.warning(f"Endfield clear times after binding failed: {type(e).__name__}")


async def sign_once(owner_id: int) -> dict[str, int]:
    """为成员的每个角色签到；返回用于日志的计数。今天已经签过的角色会回答“重复签到”，这不算失败。"""
    async with get_session() as session:
        account_ids = [account.id for account in await get_accounts(owner_id, session)]
    stats = Counter()
    for account_id in account_ids:
        for game in ("arknights", "endfield"):
            broken = [0]
            for entry in await sign_account(account_id, game, broken, "Sign-in after binding"):
                stats[f"{game}_{'failed' if sign_failed(entry['result']) else 'ok'}"] += 1
            stats[f"{game}_failed"] += broken[0]
    return dict(+stats)
