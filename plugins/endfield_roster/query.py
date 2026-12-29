"""/zmd开盒 列出哪些干员、按什么顺序：筛选词（未拥有、星级、职业、属性、武器类型、名字）和练度。"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from dataclasses import dataclass

from plugins import endfield_wiki as wiki
from plugins.endfield_wiki.facts import limits
from plugins.open_box import (
    RARITY, SEPARATORS, SHOWN_NAME, SHOWN_RARITY, TWO_NAMES, UNOWNED, UNOWNED_WORDS, high_first, parse_levels,
    rarity_text, unknown,
)
from plugins.skland.schemas.ef_card import Operator

# 图上和按钮的先后；游戏新出的排在后面
PROFESSIONS = ("突击", "近卫", "重装", "先锋", "术师", "辅助")
ELEMENTS = ("灼热", "寒冷", "电磁", "自然", "物理")


def rarity_of(key: str) -> int:
    """rarity_6 → 6；读不懂是 0。"""
    stars = key.rsplit("_", 1)[-1]
    return int(stars) if stars.isdecimal() else 0


def skill_levels(char: Operator) -> list[tuple[str, int | None]]:
    """前四个技能的图标和等级，图上只有四个位置；回答里没有等级时是 None。"""
    levels = ((skill.iconUrl, char.userSkills.get(skill.id)) for skill in char.charData.skills[:4])
    return [(icon, held.level if held else None) for icon, held in levels]


def _kinds(char: Operator) -> dict[str, str]:
    """按词筛选的几样，键是 OperatorQuery 的字段名。"""
    data = char.charData
    return {
        "professions": data.profession.value, "elements": data.property.value, "weapon_types": data.weaponType.value,
    }


def entry_kinds(entry: Mapping[str, str]) -> dict[str, str]:
    """资料库里的一位干员的这几样。"""
    return {
        "professions": entry.get("profession", ""), "elements": entry.get("element", ""),
        "weapon_types": entry.get("weapon_type", ""),
    }


@dataclass(frozen=True, slots=True)
class OperatorQuery:
    """空的条件不限制。各个条件要同时满足，一个条件里的几个值满足一个就行。"""

    unowned: bool = False
    stars: frozenset[int] = frozenset()
    professions: frozenset[str] = frozenset()
    elements: frozenset[str] = frozenset()
    weapon_types: frozenset[str] = frozenset()
    name: str = ""

    def allows(self, stars: int, name: str, kinds: Mapping[str, str]) -> bool:
        """kinds 是这位干员的职业、属性、武器类型，键是上面的字段名。"""
        return (not self.stars or stars in self.stars) and self.name in name and all(
            not (chosen := getattr(self, condition)) or value in chosen for condition, value in kinds.items())

    @property
    def about_operators(self) -> bool:
        """写了只有干员才有的条件：职业、属性或名字。"""
        return bool(self.professions or self.elements or self.name)

    @property
    def summary(self) -> str:
        """写在页头的查询条件。"""
        parts = [UNOWNED] if self.unowned else []
        if self.stars:
            parts.append(SHOWN_RARITY.format(high_first(self.stars)))
        parts += ["/".join(sorted(chosen)) for chosen in (self.professions, self.elements, self.weapon_types) if chosen]
        if self.name:
            parts.append(SHOWN_NAME.format(self.name))
        return " · ".join(parts)


def _condition_words(chars: list[Operator]) -> dict[str, str]:
    """认得的词 → 属于哪个条件。卡上和资料库里出现的也算：游戏新出的属性、武器类型当天就能筛。"""
    words = {word: condition for condition, listed in (("professions", PROFESSIONS), ("elements", ELEMENTS)) for word in listed}
    listed_by_wiki = ((wiki._index() or {}).get("operators") or {}).values()
    for kinds in (*map(entry_kinds, listed_by_wiki), *map(_kinds, chars)):
        words |= {value: condition for condition, value in kinds.items() if value}
    return words


def filter_words() -> tuple[str, ...]:
    """按钮上的筛选词：各种职业，和最高的星级。"""
    index = wiki._index() or {}
    listed = (entry.get("profession") for entry in (index.get("operators") or {}).values())
    return (*dict.fromkeys((*PROFESSIONS, *filter(None, listed))), f"{limits(index).stars}星")


def _operator_name(token: str, chars: list[Operator]) -> str:
    """筛选用的名字。卡上有的写一部分就行；外号、打错的字和还没有的干员按资料库认，认不出是空的。"""
    if any(token in char.charData.name for char in chars):
        return token
    with contextlib.suppress(Exception):  # 索引是旧结构时解析器建不起来，那就只认卡上的名字
        if (found := wiki.resolve_query(token, operators_only=True)) and found[0].kind != "coming":  # 还没实装的谁都没有
            return found[1]
    return ""


def read_query(words: tuple[str, ...], chars: list[Operator]) -> OperatorQuery:
    """把筛选词读成查询。读不懂、前后矛盾时抛 ValueError，文字直接回给成员。"""
    known = _condition_words(chars)
    unowned = False
    stars: set[int] = set()
    chosen: dict[str, set[str]] = {condition: set() for condition in known.values()}
    name = ""
    for token in filter(None, SEPARATORS.split(" ".join(words))):
        if token.casefold() in UNOWNED_WORDS:
            unowned = True
        elif (levels := rarity_text(token)) and (any(map(str.isdigit, levels)) or not _operator_name(token, chars)):
            stars |= parse_levels(levels, RARITY, limits(wiki._index()).stars)
        elif condition := known.get(token):
            chosen[condition].add(token)
        elif found := _operator_name(token, chars):
            if name and name != found:
                raise ValueError(TWO_NAMES)
            name = found
        else:
            raise unknown(token, {word: word for word in (UNOWNED, *known)})
    conditions = {condition: frozenset(values) for condition, values in chosen.items()}
    return OperatorQuery(unowned=unowned, stars=frozenset(stars), name=name, **conditions)


def _training(char: Operator) -> tuple[int | str, ...]:
    """等级、星级、技能等级之和（专精是 10-12 级）、武器等级、潜能都是高的在前，再相同时按干员编号。"""
    skills = sum(level or 0 for _, level in skill_levels(char))
    data = char.charData
    return -char.level, -rarity_of(data.rarity.key), -skills, -char.weapon.level, -char.potentialLevel, data.id


def list_operators(chars: list[Operator], query: OperatorQuery) -> list[Operator]:
    """卡上符合条件的干员，练度高的在前。"""
    return sorted((
        char for char in chars if query.allows(rarity_of(char.charData.rarity.key), char.charData.name, _kinds(char))
    ), key=_training)
