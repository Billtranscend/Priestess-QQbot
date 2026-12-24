"""一次体检：几个 worker 把每个账号检查一遍，最后处理 14 天规则、默认角色、备份和排着的抽卡同步。同一时间只跑一次。"""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from datetime import datetime, timezone

from loguru import logger
from nonebot_plugin_orm import get_scoped_session
from sqlalchemy import select

from plugins import skland_away, skland_roles
from plugins.skland.model import Character, SkUser
from priestess.database import get_session

from . import inactive, one_account, probing, removing, strikes

WORKERS = 5  # 同时检查的账号数
lock = asyncio.Lock()


async def run(apply: bool, unlimited: bool = False) -> dict:
    """检查每个账号；`apply` 为真时，还会重新同步角色并移除失效的东西。`unlimited` 为真时不设每种原因的上限。

    开始记一行 started，结束记结果（"{'apply': …"）或 failed：deploy/restart_when_idle.py 看到开始了没结束就不重启。
    """
    async with lock:
        logger.info(f"Skland health check: started ({'clean-up' if apply else 'preview'})")
        try:
            result = await _check_all(apply, unlimited)
        except Exception as e:
            logger.warning(f"Skland health check: failed ({removing.why(e)})")
            raise
        logger.info(f"Skland health check: {result}")
        return result


async def _check_all(apply: bool, unlimited: bool = False) -> dict:
    """run 的正文：检查一遍，返回结果。"""
    stats, reasons, export = Counter(), Counter(), Counter()  # export：备份了每张表多少行
    removing.export_path = removing.BACKUP_DIR / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.jsonl" if apply else None
    strikes.suspects.clear()
    strikes.suspects.update(strikes.load())
    probing.list_errors.clear()
    inactive.candidates.clear()
    inactive.superusers.clear()
    touched: set[int] = set()  # 失去了账号或角色的所有者
    removed_owners: list[int] = []  # 其中一个账号都不剩的
    started = time.time()
    session = get_scoped_session()
    try:
        away = await skland_away.away_owners(session)
        if away is None:
            stats["groups_unchecked"] = 1
        inactive.superusers.update(await skland_away.superuser_owners(session))
        now = time.time()
        away = away or {}
        account_ids = list((await session.scalars(select(SkUser.id))).all())
        size = {"accounts": len(account_ids),
                "roles": len((await session.scalars(select(Character.id).join(SkUser, Character.account_id == SkUser.id)
                                                    .where(Character.app_code.in_(probing.CHECKED_APPS)))).all())}
        removing.taken.clear()
        removing.limits.clear()
        if not unlimited:
            removing.limits.update({stat: max(removing.CAP_MIN, int(size[kind] * removing.CAP_SHARE)) for stat, kind in removing.CAPPED.items()})
        queue: asyncio.Queue[int] = asyncio.Queue()
        for account_id in account_ids:
            queue.put_nowait(account_id)

        async def worker() -> None:
            while not queue.empty():
                account_id = queue.get_nowait()
                try:
                    # 不自动 flush、提交后不过期：什么时候写由 one_account.check 决定，提交后手里的账号和角色照样能读
                    async with get_session(autoflush=False, expire_on_commit=False) as own:
                        await one_account.check(account_id, own, apply, away, stats, reasons, export, touched)
                except Exception as e:  # 一个账号出错不能停掉其他 worker；这个账号这次不动
                    stats["errors"] += 1
                    logger.warning(f"Skland health check: account skipped after {removing.why(e)}")
                await asyncio.sleep(probing.GAP)

        await asyncio.gather(*(worker() for _ in range(min(WORKERS, len(account_ids)) or 1)))
        await inactive.settle(apply, stats, touched)
        if probing.list_errors:
            logger.info(f"Skland health check: binding lists not understood: {dict(probing.list_errors)}")
        if apply:
            try:
                if touched:
                    left = set(await session.scalars(select(SkUser.owner_id).where(SkUser.owner_id.in_(touched)).distinct()))
                    removed_owners = sorted(touched - left)
                stats["defaults_set"] = await skland_roles.ensure_defaults(session)  # 所有人：别处丢了默认角色的也补上
                await session.commit()
                if touched:
                    await skland_away.away_owners(session)  # 已解绑的人不再计时：恢复或重新绑定的从头算
            except Exception as e:  # 删掉的都已提交，报告更要紧：默认角色下次启动时会再补
                await session.rollback()
                stats["defaults_unchecked"] = 1
                logger.warning(f"Skland health check: default roles not checked after the run ({removing.why(e)})")
        pending = [since for owner, since in away.items() if owner not in removed_owners and not skland_away.overdue(since, now, skland_away.AWAY_DAYS)]
        if pending:  # 这次已经解绑干净的人不再报成停着任务
            stats["away_members"], stats["away_days_left"] = len(pending), skland_away.days_left(min(pending), now, skland_away.AWAY_DAYS)
    finally:
        await session.close()
        if apply:
            for key in [key for key, entry in strikes.suspects.items() if time.time() - entry[1] > strikes.STRIKE_EXPIRES]:
                del strikes.suspects[key]  # 不再连续的记录：没有用了
            try:
                await asyncio.to_thread(strikes.save, strikes.suspects)
            except Exception as e:  # 存不下名单就还是上次的，只记日志：结果报告更要紧
                logger.warning(f"Skland health check: suspect roles not saved ({type(e).__name__})")
    if apply:
        try:
            if pruned := await asyncio.to_thread(removing.prune, time.time()):
                logger.info(f"Skland health check: {pruned} backup file(s) older than {removing.BACKUP_DAYS} days removed")
        except Exception as e:  # 删不掉旧备份不影响这次结果
            logger.warning(f"Skland health check: old backups not pruned ({type(e).__name__})")
    backup_name = ""
    if apply and any(export.values()):  # 删掉的都已逐次追加进备份，这里只核对
        backup_name = removing.export_path.name
        if not await removing.backup_complete(removing.export_path, export):
            stats["backup_unverified"] = 1
    if apply and removed_owners:  # 直接清除的不留备份，队列照样要清
        try:
            await asyncio.to_thread(removing.drop_queue, removed_owners)
        except Exception as e:  # 结果报告比这个要紧：清不掉只记日志
            logger.warning(f"Skland health check: gacha sync queue not cleared ({type(e).__name__})")
    return {
        "apply": apply, "seconds": round(time.time() - started), "backup": backup_name, "reasons": dict(reasons), **dict(stats),
        "removed_gacha_records": export["skland_gacha_record"],
    }
