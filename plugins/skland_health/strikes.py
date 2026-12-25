"""被拒的记录：哪个角色、哪个账号，第一次和最近一次是什么时候。满 DAYS 天、中间没有好过，才删。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from loguru import logger

from plugins.shared import write_json

ROOT = Path(__file__).resolve().parents[2]
SUSPECTS_FILE = ROOT / "data" / "skland_health" / "suspect_roles.json"
DAYS = 5
DUE_AFTER = DAYS * 86400 - 3 * 3600  # 第一次被拒到现在这么久了、还被拒，就该删；每天查到同一个账号的时刻会差几分钟，所以少算几小时
STRIKE_EXPIRES = 9 * 86400  # 最近一次超过这么久（这么多天没查成）就不算连续，从头记
suspects: dict[str, list] = {}  # "role:<id>" / "account:<id>" -> [第一次被拒的时间, 最近一次的时间, 自然键摘要]


def load() -> dict[str, list]:
    try:
        raw = json.loads(SUSPECTS_FILE.read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except Exception as e:  # 读不了就当没有：最多是被拒的晚几天才删
        logger.warning(f"Skland health check: suspect roles not read ({type(e).__name__})")
        return {}
    # 旧格式（角色 id -> 时间）没有摘要，认不出是不是同一个角色：都不算
    return {str(k): [float(v[0]), float(v[1]), v[2]] for k, v in raw.items()
            if isinstance(v, list) and len(v) == 3 and all(isinstance(t, (int, float)) for t in v[:2]) and isinstance(v[2], str)}


def save(suspects: dict[str, list]) -> None:
    SUSPECTS_FILE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_json(SUSPECTS_FILE, suspects)


def digest(*parts) -> str:
    """角色或账号的自然键摘要：数据库 id 删了会被重新用，被拒的记录只认同一个角色或账号。不存原始 UID。"""
    return hashlib.sha256("|".join(map(str, parts)).encode("utf-8")).hexdigest()[:16]


def fresh(key: str, digest: str, now: float) -> list | None:
    """同一个角色或账号、还连续着的记录（最近一次不超过 STRIKE_EXPIRES）。"""
    entry = suspects.get(key)
    return entry if entry is not None and entry[2] == digest and now - entry[1] <= STRIKE_EXPIRES else None


def due(key: str, digest: str, now: float) -> bool:
    """该删了：第一次被拒至少在 DUE_AFTER 之前，之后一直连续。"""
    entry = fresh(key, digest, now)
    return entry is not None and now - entry[0] >= DUE_AFTER


def note(key: str, digest: str, now: float) -> None:
    """记下这一次（只在清理时）：连续的保留第一次的时间、更新最近一次，断了或换了角色就从头记。"""
    entry = fresh(key, digest, now)
    if entry is None:
        suspects[key] = [now, now, digest]
    else:
        entry[1] = now
