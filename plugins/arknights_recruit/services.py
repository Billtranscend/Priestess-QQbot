"""公招标签识别和九小时保底计算。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import combinations

TOP = "高级资深干员"
SENIOR = "资深干员"
ROBOT = "支援机械"
NARROW_MAX = 10
PROFESSIONS = ("先锋", "近卫", "重装", "狙击", "术师", "医疗", "辅助", "特种")
ALIASES = {
    **{name: name + "干员" for name in PROFESSIONS},
    "近战": "近战位", "远程": "远程位",
    "高资": TOP, "高级资深": TOP, "资深": SENIOR,
    "男": "男性干员", "男性": "男性干员", "女": "女性干员", "女性": "女性干员",
    "机械": ROBOT, "小车": ROBOT,
    "回费": "费用回复", "费用": "费用回复", "快活": "快速复活", "复活": "快速复活",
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


def parse_tags(text: str, names: frozenset[str]) -> tuple[tuple[str, ...], str]:
    """按首次出现的顺序去重，遇到不认识的片段就返回该片段。"""
    words = {name: name for name in names}
    words.update((alias, name) for alias, name in ALIASES.items() if name in names)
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


def calculate(tags: tuple[str, ...], pool: tuple[Operator, ...]) -> list[Combination]:
    """列出比所有非空真子集都能提高保底的组合；带资深标签的，能把候选缩到 NARROW_MAX 人以内的也列出。"""
    results: list[Combination] = []
    for size in range(1, 4):
        for choice in combinations(tags, size):
            selected = frozenset(choice)
            candidates = tuple(
                op for op in pool
                if op.stars >= 3 and (op.stars != 6 or TOP in selected) and selected <= op.tags
            )
            if not candidates:
                continue
            stars = min(op.stars for op in candidates)
            if stars < 4:
                continue
            # 按长度枚举，已略去的子集也必有一个更小的组合替它留在结果里。
            smaller = [row for row in results if selected.issuperset(row.tags)]
            if selected & {TOP, SENIOR}:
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
