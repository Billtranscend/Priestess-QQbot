"""体检怎么删：删之前先把删掉的行追加进这次运行的备份（backup.py），每种原因一次最多删几个，删完清掉排着的抽卡同步。"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sqlite3
from collections import Counter
from pathlib import Path

from loguru import logger
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from plugins.shared import prepare_text
from plugins.skland.model import Character, SkUser
from plugins.skland.services import removal

from . import backup

ROOT = Path(__file__).resolve().parents[2]
BACKUP_DIR = ROOT / "backups" / "skland-health"
BACKUP_DAYS = 14  # 删除前的备份留这么多天，之后每次清理时删掉；这期间角色又绑回来，抽卡记录自动补回去（returning.py）
AUTO_GACHA_QUEUE = ROOT / "data" / "skland_auto_gacha" / "queue.sqlite3"  # 终末地
ARK_GACHA_QUEUE = ROOT / "data" / "skland_auto_gacha" / "ark_queue.sqlite3"  # 明日方舟
CAP_MIN, CAP_SHARE = 10, 0.01  # 每种原因一次（也就是一天）最多删 max(CAP_MIN, 绑定总数 × CAP_SHARE) 个
CAPPED = {"invalid_accounts": "accounts", "empty_accounts": "accounts", "left_accounts": "accounts", "invalid_roles": "roles",
          "erased_roles": "roles", "erased_accounts": "accounts", "inactive_accounts": "accounts"}

limits: dict[str, int] = {}  # 这次运行每种原因最多删几个（不限时为空）
taken: Counter = Counter()  # 这次运行每种原因已经删了（或正在删）几个
export_path: Path | None = None  # 这次运行的备份文件；预览时为 None，什么都不写


async def drop_role(char: Character, session, export: Counter, why: dict) -> None:
    """删掉这个角色（未提交）并把删掉的追加进备份，why 是这次删除的原因；提交由调用方做。"""
    removed = backup.empty()
    await removal.remove_role(char, session, removed)
    removed["why"] = why  # 备份和恢复只认三张表的键，多一个键不影响
    await _checkpoint(removed, export)


async def drop_user(user: SkUser, session, export: Counter, why: dict) -> None:
    """解绑这个账号（未提交）并把删掉的追加进备份，why 是这次删除的原因；提交由调用方做。"""
    removed = backup.empty()
    await removal.remove_user(user, session, removed)
    removed["why"] = why
    await _checkpoint(removed, export)


async def _checkpoint(removed: dict, export: Counter) -> None:
    """删除提交之前先把这次删的追加进备份（一行）：运行中途出错或被重启，已经删掉的也都在备份里。
    写不成就抛出：调用方回滚，这个账号这次不删。export 累计这次运行备份了每张表多少行。"""
    if export_path is None:
        return
    await asyncio.to_thread(backup.append, export_path, removed)
    export.update({table: len(removed[table]) for table in backup.TABLES})


async def backup_complete(path: Path, export: Counter) -> bool:
    """删完之后再读一遍备份：每行都读得出，每张表的行数等于这次删的。不抛出：核对不了也要照常报告结果。"""
    try:
        found = await asyncio.to_thread(backup.tally, path)
    except Exception as e:
        logger.warning(f"Skland health check: backup {path.name} not readable ({type(e).__name__})")
        return False
    if all(found[table] == export[table] for table in backup.TABLES):
        return True
    logger.warning(f"Skland health check: backup {path.name} holds {dict(found)} rows, {dict(export)} were removed")
    return False


def prune(now: float) -> int:
    """删掉超过 BACKUP_DAYS 天的删除前备份，返回删了几个文件。"""
    if not BACKUP_DIR.is_dir():  # 还没有任何删除前备份
        return 0
    with backup.lock:  # forget 正在改写的那份，要等它换好
        old = [path for path in BACKUP_DIR.iterdir() if path.is_file() and (
               path.suffix == ".tmp"  # forget 写到一半停了机剩下的：拿着锁还看得到，就没有人在写了
               or path.suffix in (".json", ".jsonl") and now - path.stat().st_mtime > BACKUP_DAYS * 86400)]
        for path in old:
            path.unlink()
    return len(old)


def forget(owners: set[int], accounts: set[int]) -> set[str]:
    """封禁不留备份：这些成员的账号，和 accounts 名下单独删过的角色，从备份里去掉；返回去掉的是哪些森空岛账号。

    原处留一个空的删除：别人的是第几条还是第几条，正照着补抽卡记录的（returning.py）不会拿错。"""
    with backup.lock:
        files = {path: [*backup.records(path)] for path in BACKUP_DIR.glob("*.jsonl")}
        users = [user for records in files.values() for record in records if record
                 for user in record["skland_user"] if user["owner_id"] in owners]
        theirs = accounts | {user["id"] for user in users}
        for path, records in files.items():
            kept = [backup.empty() if record and _holds(record, theirs) else record for record in records]
            if kept != records:
                written = path.stat().st_mtime
                new = prepare_text(path, (json.dumps(record, ensure_ascii=False) + "\n" for record in kept))
                os.utime(new, (written, written))  # 留几天照旧从删的那天算
                new.replace(path)
    return {user["skland_user_id"] for user in users if user["skland_user_id"]}


def _holds(record: dict, accounts: set[int]) -> bool:
    return any(user["id"] in accounts for user in record["skland_user"]) or any(
        role["account_id"] in accounts for role in record["skland_characters"])


async def unchanged(session, user: SkUser) -> bool:
    """数据库里这个账号还在，凭证还是检查时手里的那份（绕过会话缓存直接读）。"""
    current = (await session.execute(select(SkUser.cred, SkUser.access_token).where(SkUser.id == user.id))).first()
    return current is not None and tuple(current) == (user.cred, user.access_token)


def drop_queue(user_ids: list[int]) -> None:
    """清掉已经没有账号的成员（所有者 id）在两款游戏队列里的抽卡同步。"""
    for path in (AUTO_GACHA_QUEUE, ARK_GACHA_QUEUE):
        if not user_ids or not path.exists():
            continue
        with contextlib.closing(sqlite3.connect(path, timeout=15)) as queue, queue:
            queue.execute(f"delete from pending where user_id in ({','.join('?' * len(user_ids))})", user_ids)


def why(e: Exception) -> str:
    """日志里写的出错原因：异常类型，数据库报错再加驱动的说明（例如 database is locked）。
    不写 str(e)：SQLAlchemy 的报错文字带着 SQL 和参数（含凭证）；驱动的说明 e.orig 不带。"""
    if isinstance(e, DBAPIError):
        return f"{type(e).__name__}: {str(e.orig)[:80]}"
    return type(e).__name__
