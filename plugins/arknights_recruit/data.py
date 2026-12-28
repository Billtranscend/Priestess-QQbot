"""从本地的卡池表提取公招名单，按名字从图鉴里找到这些干员。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from loguru import logger

from plugins.ark_tables import POOL_TABLE, OperatorCatalogEntry, gacha_table_data
from plugins.skland.config import GACHA_DATA_PATH

from .schemas import RecruitTable
from .services import Operator

MARKER = "※全部可能出现的干员※"


@dataclass(frozen=True)
class RecruitData:
    table: RecruitTable
    pool: tuple[Operator, ...]


def recruit_names(detail: str) -> dict[int, tuple[str, ...]]:
    """只读名单里每个星级和紧随其后的名字行，避免把说明里的干员也算进来。"""
    body = detail.partition(MARKER)[2]
    # 游戏表里星级和名字之间是反斜杠加 n 两个字符，不是换行。
    text = re.sub(r"<[^>]+>", "", body).replace("\\n", "\n")
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line and not re.fullmatch(r"[-—─]+", line)]
    # 名单前面还有一行说明，从第一个星级行读起。
    first = next((i for i, line in enumerate(lines) if re.fullmatch(r"★+", line)), len(lines))
    lines = lines[first:]
    sections: dict[int, tuple[str, ...]] = {}
    for heading, row in zip(lines[::2], lines[1::2], strict=True):
        stars = len(heading)
        if not re.fullmatch(r"★{1,6}", heading) or stars in sections:
            raise ValueError
        names = tuple(name.strip() for name in row.split("/"))
        if not all(names) or "★" in row:
            raise ValueError
        sections[stars] = names
    # 残缺的低星名单会把保底算高。
    if sections.keys() != set(range(1, 7)):
        raise ValueError
    return sections


def validate_recruitment(table: RecruitTable) -> dict[int, tuple[str, ...]]:
    """连同计算和出图才会用到的跨表引用一起检查，避免换表后才发现读不了。"""
    if not table.normal or not table.special or table.limit <= 0 or table.robot_time <= 0:
        raise ValueError
    return recruit_names(table.detail)


@lru_cache(maxsize=1)
def _read_table(path: Path, mtime_ns: int) -> tuple[RecruitTable, dict[int, tuple[str, ...]]]:
    table = RecruitTable.model_validate_json(path.read_bytes())
    return table, validate_recruitment(table)


def operator(entry: OperatorCatalogEntry, table: RecruitTable) -> Operator:
    stars = entry.rarity + 1
    tags = {entry.profession + "干员", entry.position}
    if entry.gender in ("男", "女"):
        tags.add(entry.gender + "性干员")
    if missing := tags.difference(table.names.values()):
        logger.warning(f"Arknights recruit unmatched catalog tags: {len(missing)}")
    tags.update(entry.tags)
    tags.update(name for name, levels in table.special.items() if stars in levels)
    return Operator(entry.name, stars, frozenset(tags))


def _pool(sections: dict[int, tuple[str, ...]], table: RecruitTable) -> tuple[Operator, ...]:
    # 性别这类资料会单独更新，不能跟着公招表的修改时间一起缓存。
    catalog = gacha_table_data.operator_catalog
    if not catalog.entries:
        catalog = gacha_table_data.load_operator_catalog()
    by_name = {entry.name: entry for entry in catalog.entries}
    pool: list[Operator] = []
    missing = 0
    for stars, names in sections.items():
        for name in names:
            entry = by_name.get(name)
            if entry is None:
                missing += 1
                continue
            if entry.rarity + 1 != stars:
                raise ValueError
            pool.append(operator(entry, table))
    if missing:
        logger.warning(f"Arknights recruit unmatched operators: {missing}")
    if not pool:
        raise ValueError
    return tuple(pool)


def load_data() -> RecruitData | None:
    try:
        path = GACHA_DATA_PATH / POOL_TABLE
        table, sections = _read_table(path, path.stat().st_mtime_ns)
        return RecruitData(table, _pool(sections, table))
    except Exception as e:
        logger.warning(f"Arknights recruit data unavailable: {type(e).__name__}")
        return None
