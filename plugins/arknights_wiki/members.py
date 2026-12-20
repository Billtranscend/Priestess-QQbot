"""用户练度快照和每日汇总。只保留本地角色行号和干员练度。"""

from __future__ import annotations

import json
import sqlite3
import zlib
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from nonebot import logger
from pydantic import TypeAdapter, ValidationError

from .schemas import Owned

TrainingRow = tuple[int, int, int, int, dict[str, int], str, dict[str, int]]
ROSTER = TypeAdapter(dict[str, TrainingRow])

KEEP_SECONDS = 14 * 86400
CREATE = """CREATE TABLE IF NOT EXISTS rosters (
    role INTEGER PRIMARY KEY, seen REAL NOT NULL, roster BLOB NOT NULL
)"""


def pack(chars: list[dict]) -> bytes:
    """只取白名单字段，不把账号资料或整份接口回答写进快照。

    没解锁的模组森空岛也会列出来（等级 1、locked 为真），不存：存下来就会被算成已解锁。"""
    roster = {}
    for row in chars:
        op = Owned.model_validate(row)
        roster[op.charId] = [
            op.evolvePhase, op.level, op.potentialRank, op.mainSkillLvl,
            {s.id: s.specializeLevel for s in op.skills}, op.defaultSkillId,
            {m.id: m.level for m in op.equip if not m.locked},
        ]
    return zlib.compress(json.dumps(roster, separators=(",", ":")).encode())


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    path.chmod(0o600)
    db.execute(CREATE)
    return db


def save(path: Path, role: int, chars: list[dict], now: float) -> None:
    """缺失或空名单可能是未公开，不覆盖上一次读到的练度。"""
    if chars:
        payload = pack(chars)
        with closing(_connect(path)) as db, db:
            db.execute(
                """INSERT INTO rosters VALUES (?, ?, ?)
                   ON CONFLICT(role) DO UPDATE SET seen = excluded.seen, roster = excluded.roster
                   WHERE excluded.seen >= rosters.seen""",
                (role, now, payload),
            )


def forget(path: Path, roles: set[int]) -> None:
    """只删除已解绑角色的快照。"""
    with closing(_connect(path)) as db, db:
        db.executemany("DELETE FROM rosters WHERE role = ?", ((role,) for role in roles))


def _count(stats: dict, row: TrainingRow, op: dict) -> None:
    phase, level, potential, _, skills, default, modules = row
    stats["owned"] += 1
    at_top = phase == op["maxPhase"]
    stats["elite"] += at_top
    stats["maxed"] += at_top and level >= op["maxLevel"]
    stats["full"] += op["maxPotentialLevel"] > 0 and potential >= op["maxPotentialLevel"]
    for sid, mastery in skills.items():
        counts = stats["skills"].setdefault(sid, {"mastery": 0, "default": 0})
        counts["mastery"] += mastery == 3
        counts["default"] += sid == default
    for mid, grade in modules.items():
        counts = stats["modules"].setdefault(mid, {"unlocked": 0, "third": 0})
        counts["unlocked"] += grade >= 1
        counts["third"] += grade == 3


def summarize(path: Path, alive: set[int], now: float, operators: dict) -> dict:
    """先清除解绑、过期角色，再逐行解压统计，避免把所有账号同时放进内存。"""
    result = {"total": 0, "operators": {}}
    skipped = 0
    with closing(_connect(path)) as db:
        with db:
            db.execute("DELETE FROM rosters WHERE seen < ?", (now - KEEP_SECONDS,))
            stale = {role for role, in db.execute("SELECT role FROM rosters")} - alive
            db.executemany("DELETE FROM rosters WHERE role = ?", ((role,) for role in stale))
        for payload, in db.execute("SELECT roster FROM rosters"):
            try:
                # 整份名单先校验，避免后面的干员损坏时前面的已计入汇总。
                roster = ROSTER.validate_json(zlib.decompress(payload), strict=True)
            except (zlib.error, TypeError, ValidationError):
                skipped += 1
                continue
            result["total"] += 1
            for cid, row in roster.items():
                if cid not in operators:
                    continue
                stats = result["operators"].setdefault(cid, {
                    "owned": 0, "elite": 0, "maxed": 0, "full": 0, "skills": {}, "modules": {},
                })
                _count(stats, row, operators[cid])
    if skipped:
        logger.warning(f"Arknights wiki aggregation skipped {skipped} invalid rosters")
    return result


@lru_cache(maxsize=1)
def _cached(path: Path, mtime: int) -> dict:
    return json.loads(path.read_text("utf-8"))


def read(path: Path) -> dict:
    return _cached(path, path.stat().st_mtime_ns) if path.exists() else {}
