"""用户练度快照和每日汇总。只保留本地角色行号和干员练度。"""

from __future__ import annotations

import json
import sqlite3
import zlib
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from loguru import logger
from pydantic import TypeAdapter, ValidationError

from .schemas import Owned

TrainingRow = tuple[int, int, int, int, dict[str, int], str, dict[str, int]]
ROSTER = TypeAdapter(dict[str, TrainingRow])

_ready: set[Path] = set()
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
    if path in _ready:
        return sqlite3.connect(path)
    # 并发首次打开时允许重复初始化，建表语句已带 IF NOT EXISTS。
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    try:
        path.chmod(0o600)
        db.execute(CREATE)
    except Exception:
        db.close()
        raise
    _ready.add(path)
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


def _skill_counts() -> dict[str, int]:
    return {"mastery": 0, "default": 0}


def _module_counts() -> dict[str, int]:
    return {"unlocked": 0, "third": 0}


def _operator_counts() -> dict:
    return {
        "owned": 0, "elite": 0, "maxed": 0, "full": 0,
        "skills": defaultdict(_skill_counts), "modules": defaultdict(_module_counts),
    }


def _count(
    stats: dict, row: TrainingRow, op: dict, masteries: dict[str, int], grades: dict[str, int],
) -> None:
    phase, level, potential, _, skills, default, modules = row
    stats["owned"] += 1
    at_top = phase == op["maxPhase"]
    stats["elite"] += at_top
    stats["maxed"] += at_top and level >= op["maxLevel"]
    stats["full"] += op["maxPotentialLevel"] > 0 and potential >= op["maxPotentialLevel"]
    for sid, mastery in skills.items():
        counts = stats["skills"][sid]
        cap = masteries.get(sid, 3)
        counts["mastery"] += cap > 0 and mastery >= cap
        counts["default"] += sid == default
    for mid, grade in modules.items():
        counts = stats["modules"][mid]
        counts["unlocked"] += grade >= 1
        counts["third"] += grade >= grades.get(mid, 3)


def summarize(path: Path, alive: set[int], now: float, operators: dict) -> dict:
    """先清除解绑、过期角色，再逐行解压统计，避免把所有账号同时放进内存。"""
    result = {"total": 0, "operators": defaultdict(_operator_counts)}
    # 升变的技能和模组可能都记在本体的快照里，按各自的编号找上限。
    masteries = {s["id"]: s.get("maxMastery", 3) for op in operators.values() for s in op.get("skills", ())}
    grades = {m["id"]: m.get("maxLevel", 3) for op in operators.values() for m in op.get("modules", ())}
    skipped = 0
    with closing(_connect(path)) as db:
        with db:
            db.execute("DELETE FROM rosters WHERE seen < ?", (now - KEEP_SECONDS,))
            # 读绑定名单之后的新绑定不在 alive 中，留到下一轮再判断。
            stale = {role for role, in db.execute("SELECT role FROM rosters WHERE seen <= ?", (now,))} - alive
            db.executemany("DELETE FROM rosters WHERE role = ?", ((role,) for role in stale))
        for role, payload in db.execute("SELECT role, roster FROM rosters"):
            # 清理提交后，在途采集仍可能写回已解绑的角色。
            if role not in alive:
                continue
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
                _count(result["operators"][cid], row, operators[cid], masteries, grades)
    if skipped:
        logger.warning(f"Arknights wiki aggregation skipped {skipped} invalid rosters")
    return result


@lru_cache(maxsize=1)
def _cached(path: Path, mtime: int) -> dict:
    return json.loads(path.read_text("utf-8"))


def read(path: Path) -> dict:
    return _cached(path, path.stat().st_mtime_ns) if path.exists() else {}
