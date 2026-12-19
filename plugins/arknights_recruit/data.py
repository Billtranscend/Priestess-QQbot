"""从本地游戏表提取公招名单，按名称关联上游干员目录。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from nonebot import logger
from nonebot.exception import MatcherException
from nonebot_plugin_skland.config import GACHA_DATA_PATH
from nonebot_plugin_skland.data_source import gacha_table_data

from .schemas import GachaTable
from .services import SENIOR, TOP, Operator

if TYPE_CHECKING:
    from nonebot_plugin_skland.schemas.arknights.game_data import OperatorCatalogEntry

MARKER = "※全部可能出现的干员※"


@dataclass(frozen=True)
class RecruitData:
    tags: frozenset[str]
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


@lru_cache(maxsize=1)
def _read_table(path: Path, mtime_ns: int) -> tuple[frozenset[str], dict[int, tuple[str, ...]]]:
    table = GachaTable.model_validate_json(path.read_bytes())
    return frozenset(tag.name for tag in table.tags), recruit_names(table.detail)


def operator(entry: OperatorCatalogEntry) -> Operator:
    stars = entry.rarity + 1
    tags = {*entry.tags, entry.profession + "干员", entry.position}
    if stars == 6:
        tags.add(TOP)
    elif stars == 5:
        tags.add(SENIOR)
    if entry.gender in ("男", "女"):
        tags.add(entry.gender + "性干员")
    return Operator(entry.name, stars, frozenset(tags))


def _pool(sections: dict[int, tuple[str, ...]]) -> tuple[Operator, ...]:
    # 上游可单独刷新性别等资料，目录不能跟着公招表的修改时间一起缓存。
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
            pool.append(operator(entry))
    if missing:
        logger.warning(f"Arknights recruit unmatched operators: {missing}")
    if not pool:
        raise ValueError
    return tuple(pool)


def load_data() -> RecruitData | None:
    try:
        path = GACHA_DATA_PATH / "gacha_table.json"
        tags, sections = _read_table(path, path.stat().st_mtime_ns)
        return RecruitData(tags, _pool(sections))
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"Arknights recruit data unavailable: {type(e).__name__}")
        return None
