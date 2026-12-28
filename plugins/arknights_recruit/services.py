"""公招标签识别和最长时限保底计算。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import combinations

from .schemas import RecruitTable

NARROW_MAX = 10
ALIASES = {
    "近战": 9, "远程": 10, "高资": 11, "高级资深": 11, "资深": 14,
    "男": 1012, "男性": 1012, "女": 1013, "女性": 1013, "机械": 28, "小车": 28,
    "回费": 18, "费用": 18, "快活": 25, "复活": 25,
}


@dataclass(frozen=True)
class Operator:
    name: str
    stars: int
    tags: frozenset[str]


@dataclass(frozen=True)
class Combination:
    tags: tuple[str, ...]
    stars: int
    candidates: tuple[Operator, ...]


def parse_tags(text: str, table: RecruitTable) -> tuple[tuple[str, ...], str]:
    """按首次出现的顺序去重，遇到不认识的片段就返回该片段。"""
    names = table.names
    words = {name: name for name in names.values()}
    words.update((name[:-2], name) for name in names.values() if name.endswith("干员") and len(name) > 2)
    words.update((alias, names[key]) for alias, key in ALIASES.items() if key in names)
    # 正则的分支按顺序尝试，长词优先才能同时识别“支援机械”和“支援”。
    pattern = re.compile("|".join(map(re.escape, sorted(words, key=len, reverse=True))))
    tags: dict[str, None] = {}
    for part in re.split(r"[\s,，、]+", text):
        start = 0
        for match in pattern.finditer(part):
            if start < match.start():
                return tuple(tags), part[start:match.start()]
            tags[words[match.group()]] = None
            start = match.end()
        if start < len(part):
            return tuple(tags), part[start:]
    return tuple(tags), ""


def calculate(tags: tuple[str, ...], pool: tuple[Operator, ...], table: RecruitTable) -> list[Combination]:
    """列出比所有非空真子集都能提高保底的组合；带资深标签的，能把候选缩到 NARROW_MAX 人以内的也列出。"""
    results: list[Combination] = []
    for size in range(1, min(table.limit, len(tags)) + 1):
        for choice in combinations(tags, size):
            selected = frozenset(choice)
            special = selected & table.special.keys()
            candidates = tuple(
                op for op in pool
                if (special or op.stars in table.normal) and selected <= op.tags
            )
            if not candidates:
                continue
            stars = min(op.stars for op in candidates)
            if stars < 4:
                continue
            # 按长度枚举，已略去的子集也必有一个更小的组合替它留在结果里。
            smaller = [row for row in results if selected.issuperset(row.tags)]
            if special:
                # 星级已经定了，多选标签是为了挑人：候选没变少，或者还剩一大串，都不值得占一行。
                redundant = any(row.candidates == candidates for row in smaller) or (
                    size > 1 and len(candidates) > NARROW_MAX
                )
            else:
                redundant = any(row.stars >= stars for row in smaller)
            if not redundant:
                results.append(Combination(choice, stars, candidates))
    # 同样长度的组合按输入顺序生成，稳定排序保留最后一层顺序。
    return sorted(results, key=lambda row: (-row.stars, len(row.tags), len(row.candidates)))
