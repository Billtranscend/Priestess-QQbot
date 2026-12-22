"""绑定保存之后，在后台做的事：签到一次，更新一次卫戍榜成绩。"""

from __future__ import annotations

import asyncio
import sys
from collections import Counter
from contextvars import Context

from nonebot import logger
from nonebot_plugin_orm import get_session
from plugins.skland.db_handler import get_accounts

from plugins.skland.services.sign import sign_failed

_tasks: set[asyncio.Task] = set()


def after_binding(owner_id: int, qq: str) -> None:
    """首次绑定和新加的账号才需要：每晚的签到只有午夜之前绑定的账号，全员的卫戍榜每天 10:30 才更新。"""
    task = asyncio.get_running_loop().create_task(_sign_and_rank(owner_id, qq))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _sign_and_rank(owner_id: int, qq: str) -> None:
    try:
        logger.info(f"Skland sign-in after binding done: {await sign_once(owner_id)}")
    except Exception as e:
        logger.warning(f"Skland sign-in after binding failed: {type(e).__name__}")
    garrison = sys.modules.get("plugins.arknights_garrison")  # 加载了卫戍榜才有；绝不从这里导入
    if garrison is None:
        return
    try:
        # 在空的上下文里运行：卫戍榜更新是独立的后台任务，不沿用绑定那条指令的上下文
        said = await asyncio.get_running_loop().create_task(garrison.refresh_one(qq), context=Context())
        updated = said.startswith("卫戍榜成绩已更新")
        logger.info(f"Stronghold board after binding: {'updated' if updated else 'nothing to show'}")
    except Exception as e:
        logger.warning(f"Stronghold board after binding failed: {type(e).__name__}")


async def sign_once(owner_id: int) -> dict[str, int]:
    """为成员的每个角色签到；返回用于日志的计数。今天已经签过的角色会回答“重复签到”，这不算失败。"""
    from plugins import skland_health  # 在本插件之后加载

    async with get_session() as session:
        account_ids = [account.id for account in await get_accounts(owner_id, session)]
    stats = Counter()
    for account_id in account_ids:
        for game in ("arknights", "endfield"):
            broken = [0]
            for entry in await skland_health.sign_account(account_id, game, broken, "Sign-in after binding"):
                stats[f"{game}_{'failed' if sign_failed(entry['result']) else 'ok'}"] += 1
            stats[f"{game}_failed"] += broken[0]
    return dict(+stats)
