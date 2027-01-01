"""/mrfz开盒 后面的筛选词：职业、星级、势力、排序……读成一份查询。

改自 nonebot-plugin-skland 的 schemas/arknights/operator_query.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, replace
from enum import Enum

from plugins.ark_tables import OperatorCatalog, OperatorCatalogEntry
from plugins.open_box import (
    RARITY, SEPARATORS, SHOWN_NAME, SHOWN_RARITY, TWO_NAMES, UNOWNED, UNOWNED_WORDS, high_first, parse_levels,
    rarity_text, unknown,
)
from plugins.skland.schemas.ark_card import Character


class OperatorOwnership(Enum):
    """值是显示给成员的文字。"""

    OWNED = "已拥有"
    UNOWNED = UNOWNED
    ALL = "全部干员"


class OperatorSort(Enum):
    """值是显示给成员的文字。"""

    RELEASE = "实装顺序"
    ACQUIRED = "获取顺序"
    TRAINING = "练度顺序"


POTENTIAL = "潜能"
SHOWN_POTENTIAL = "潜能 {}"
ALL_RARITIES = "全部星级"

EMPTY_NAME = "名称筛选不能为空"
TWO_OWNERSHIPS = "持有状态不能同时为“{}”和“{}”"
TWO_SORTS = "排序方式不能同时为“{}”和“{}”"
UNOWNED_POTENTIAL = "未拥有干员没有潜能数据，不能同时筛选未拥有和潜能"
UNOWNED_SORT = {
    OperatorSort.ACQUIRED: "未拥有干员没有获取时间，不能按获取顺序排序",
    OperatorSort.TRAINING: "未拥有干员没有练度数据，不能按练度排序",
}

# 以下各表的写法都用小写：比较之前先把成员写的词转成小写
OWNERSHIP_WORDS = {
    "owned": OperatorOwnership.OWNED, "持有": OperatorOwnership.OWNED, "已拥有": OperatorOwnership.OWNED,
    **dict.fromkeys(UNOWNED_WORDS, OperatorOwnership.UNOWNED),
    "all": OperatorOwnership.ALL, "全部": OperatorOwnership.ALL, "全部干员": OperatorOwnership.ALL,
    "图鉴": OperatorOwnership.ALL,
}
SORT_WORDS = {
    "release": OperatorSort.RELEASE, "实装": OperatorSort.RELEASE, "实装顺序": OperatorSort.RELEASE,
    "acquired": OperatorSort.ACQUIRED, "gain": OperatorSort.ACQUIRED, "获取": OperatorSort.ACQUIRED,
    "获取顺序": OperatorSort.ACQUIRED, "最近": OperatorSort.ACQUIRED, "最近获得": OperatorSort.ACQUIRED,
    "training": OperatorSort.TRAINING, "练度": OperatorSort.TRAINING, "练度排序": OperatorSort.TRAINING,
    "练度顺序": OperatorSort.TRAINING,
}
PROFESSION_WORDS = {
    "先锋": "先锋", "pioneer": "先锋", "vanguard": "先锋",
    "近卫": "近卫", "warrior": "近卫", "guard": "近卫",
    "重装": "重装", "tank": "重装", "defender": "重装",
    "狙击": "狙击", "sniper": "狙击",
    "术师": "术师", "术士": "术师", "caster": "术师",
    "医疗": "医疗", "medic": "医疗",
    "辅助": "辅助", "support": "辅助", "supporter": "辅助",
    "特种": "特种", "special": "特种", "specialist": "特种",
}
POSITION_WORDS = {
    "近战": "近战位", "近战位": "近战位", "melee": "近战位",
    "远程": "远程位", "远程位": "远程位", "ranged": "远程位",
}
GENDER_WORDS = {
    "男": "男", "男性": "男", "male": "男",
    "女": "女", "女性": "女", "女士": "女", "female": "女",
    "其他": "其他", "未知": "其他", "other": "其他",
}
RACE_WORDS = {"不明": "未知", "不公开": "未公开"}
NAME_WORDS = {"名字", "名称", "name"}
ANY_LEVEL = {"all", "*", "a", "全部"}

POTENTIAL_WORD = re.compile(r"(?:潜能|潜)(.+)|(.+)潜")


@dataclass(frozen=True, slots=True)
class OperatorQuery:
    """空的条件不限制。各个条件要同时满足，一个条件里的几个值满足一个就行。"""

    ownership: OperatorOwnership = OperatorOwnership.OWNED
    sort: OperatorSort = OperatorSort.TRAINING
    stars: frozenset[int] = frozenset()
    professions: frozenset[str] = frozenset()
    branches: frozenset[str] = frozenset()
    positions: frozenset[str] = frozenset()
    genders: frozenset[str] = frozenset()
    factions: frozenset[str] = frozenset()
    races: frozenset[str] = frozenset()
    potentials: frozenset[int] = frozenset()
    full_potential: int = 0  # 页头显示的潜能，是否已满要逐个看上限
    name: str = ""
    nicknamed: frozenset[str] = frozenset()  # name 是外号时，说的是这几位

    def for_training(self, catalog: OperatorCatalog) -> OperatorQuery:
        """写全名时只查本人，哪怕成员只拥有名字里带着他的另一位。"""
        if not self.name or self.nicknamed or self.ownership is OperatorOwnership.UNOWNED:
            return self
        exact = frozenset(name for name in catalog.names if name.casefold() == self.name.casefold())
        return replace(self, nicknamed=exact) if exact else self

    def matches(self, entry: OperatorCatalogEntry, character: Character | None) -> bool:
        if self.ownership is (OperatorOwnership.OWNED if character is None else OperatorOwnership.UNOWNED):
            return False
        if self.potentials or self.full_potential:
            if character is None:
                return False
            full = self.full_potential and entry.max_potential > 0 and character.potentialRank >= entry.max_potential
            if not full and character.potentialRank + 1 not in self.potentials:
                return False
        if self.nicknamed:
            if self.nicknamed.isdisjoint({entry.name, f"{entry.name}({entry.profession})"}):  # 资料库里的升变形态带着职业
                return False
        elif self.name and not _named(entry, self.name.casefold()):
            return False
        return all(not wanted or wanted & has for wanted, has in (
            (self.stars, {entry.rarity + 1}),
            (self.professions, {entry.profession}),
            (self.branches, {entry.sub_profession_name}),
            (self.positions, {entry.position}),
            (self.genders, {entry.gender}),
            (self.factions, entry.powers | entry.power_ids),
            (self.races, entry.races),
        ))

    @property
    def summary(self) -> str:
        """写在页头的查询条件。"""
        parts = [self.ownership.value, self.sort.value]
        parts.append(SHOWN_RARITY.format(high_first(self.stars)) if self.stars else ALL_RARITIES)
        parts += ["/".join(sorted(chosen)) for chosen in (
            self.professions, self.branches, self.positions, self.genders, self.factions, self.races,
        ) if chosen]
        if self.potentials or self.full_potential:
            shown = self.potentials | {self.full_potential} if self.full_potential else self.potentials
            parts.append(SHOWN_POTENTIAL.format(high_first(shown)))
        if self.name:
            parts.append(SHOWN_NAME.format("/".join(sorted(self.nicknamed)) or self.name))
        return " · ".join(parts)


def _named(entry: OperatorCatalogEntry, word: str) -> bool:
    """中文名、外文名、编号里有没有这个（小写的）词。只有一个字母时只看中文名，不然找 W 会列出几十位。"""
    names = (entry.name,) if len(word) == 1 else (entry.name, entry.appellation, entry.char_id)
    return any(word in name.casefold() for name in names)


def _catalog_words(catalog: OperatorCatalog) -> dict[str, dict[str, str]]:
    """各个条件（OperatorQuery 的字段名）认得的词。同一个词几处都有时，算排在前面的那个条件。

    分支和势力既可以写名字，也可以写编号。
    """
    entries = catalog.entries
    branches = [(entry.sub_profession_name, entry.sub_profession_name) for entry in entries]
    branches += [(entry.sub_profession_id, entry.sub_profession_name) for entry in entries]
    factions = [(power, power) for entry in entries for power in entry.powers]
    factions += [(power_id, power_id) for entry in entries for power_id in entry.power_ids]
    races = [(race, race) for entry in entries for race in entry.races]
    words = {"branches": branches, "factions": factions, "races": [*races, *RACE_WORDS.items()]}
    return {
        "professions": {e.profession.casefold(): e.profession for e in entries if e.profession} | PROFESSION_WORDS,
        "positions": {e.position.casefold(): e.position for e in entries if e.position} | POSITION_WORDS,
        "genders": GENDER_WORDS,
        **{condition: {word.casefold(): value for word, value in pairs if word and value}
           for condition, pairs in words.items()},
    }


def _nicknamed(word: str) -> frozenset[str]:
    """外号说的是哪几位干员，没有这个外号时是空的。"""
    with contextlib.suppress(Exception):  # 资料库还没准备好时就只认名字
        # 用到时再取：不依赖插件的加载顺序
        from plugins.arknights_wiki import services

        if resolver := services.resolver():
            return frozenset(choice.name for choice in resolver.resolve(word).choices)
    return frozenset()


class _Reader:
    """一个词一个词地读。读不懂、前后矛盾时抛 ValueError，文字直接回给成员。"""

    def __init__(self, catalog: OperatorCatalog, training: bool) -> None:
        self.catalog, self.training = catalog, training
        self.words = _catalog_words(catalog)
        self.chosen: dict[str, set[str]] = {condition: set() for condition in self.words}
        self.levels: dict[str, set[int] | None] = {RARITY: set(), POTENTIAL: set()}  # None：写过“全部”，不再限制
        self.full_potential = 0
        self.ownership: OperatorOwnership | None = None
        self.sort: OperatorSort | None = None
        self.name = ""
        self.nicknamed: frozenset[str] = frozenset()

    def read(self, token: str) -> None:
        word = token.casefold()
        if not (self._explicit_name(token) or self._option(word) or self._level(word) or self._condition(word)
                or self._operator(token)):
            raise unknown(token, {known: value for words in self.words.values() for known, value in words.items()})

    def _set_name(self, name: str) -> None:
        if self.name and self.name.casefold() != name.casefold():
            raise ValueError(TWO_NAMES)
        self.name = name

    def _explicit_name(self, token: str) -> bool:
        """写明了是名字的，比如 "名字:阿米娅"。"""
        label, colon, name = token.replace("：", ":").partition(":")
        if not colon or label.casefold() not in NAME_WORDS:
            return False
        if not name:
            raise ValueError(EMPTY_NAME)
        self._set_name(name)
        return True

    def _operator(self, token: str) -> bool:
        """直接写的干员名字，写一部分也算；外号照资料库认，几位干员共用的都算。"""
        nicknamed = frozenset() if (named := self._names_somebody(token.casefold())) else _nicknamed(token)
        if not (named or nicknamed):
            return False
        self._set_name(token)
        self.nicknamed = nicknamed
        return True

    def _names_somebody(self, word: str) -> bool:
        return any(_named(entry, word) for entry in self.catalog.entries)

    def _option(self, word: str) -> bool:
        """持有状态和排序方式只能各选一个，同样的意思写两遍没关系。"""
        if ownership := OWNERSHIP_WORDS.get(word):
            if self.ownership and self.ownership is not ownership:
                raise ValueError(TWO_OWNERSHIPS.format(self.ownership.value, ownership.value))
            self.ownership = ownership
            return True
        if sort := SORT_WORDS.get(word):
            if self.sort and self.sort is not sort:
                raise ValueError(TWO_SORTS.format(self.sort.value, sort.value))
            self.sort = sort
            return True
        return False

    def _level(self, word: str) -> bool:
        """星级和潜能，几个可以一起写。"""
        if word == "满潜":
            if self.levels[POTENTIAL] is not None:
                self.full_potential = max((e.max_potential for e in self.catalog.entries), default=5) + 1
            return True
        elif match := POTENTIAL_WORD.fullmatch(word):
            label, text = POTENTIAL, match[1] or match[2]
        elif (stars := rarity_text(word)) and not self._names_somebody(word):  # 流星、陨星是干员
            label, text = RARITY, stars
        else:
            return False
        levels = self.levels[label]
        if text in ANY_LEVEL:
            self.levels[label] = None
            if label == POTENTIAL:
                self.full_potential = 0
        elif levels is not None:
            highest = 6 if label == POTENTIAL else self.catalog.top_stars
            levels.update(parse_levels(text, label, highest))
        return True

    def _condition(self, word: str) -> bool:
        if self.training and any(word == name.casefold() for name in self.catalog.names):
            return False  # 杜林是干员，也是种族：养成里写的是干员
        for condition, words in self.words.items():
            if value := words.get(word):
                self.chosen[condition].add(value)
                return True
        return False

    def query(self) -> OperatorQuery:
        """没写排序方式时练度高的在前；未拥有的干员没有练度，按实装顺序。"""
        ownership = self.ownership or OperatorOwnership.OWNED
        unowned = ownership is OperatorOwnership.UNOWNED
        if unowned and (self.levels[POTENTIAL] or self.full_potential):
            raise ValueError(UNOWNED_POTENTIAL)
        if unowned and self.sort in UNOWNED_SORT:
            raise ValueError(UNOWNED_SORT[self.sort])
        return OperatorQuery(
            ownership=ownership,
            sort=self.sort or (OperatorSort.RELEASE if unowned else OperatorSort.TRAINING),
            stars=frozenset(self.levels[RARITY] or ()),
            potentials=frozenset(self.levels[POTENTIAL] or ()),
            full_potential=self.full_potential, name=self.name, nicknamed=self.nicknamed,
            **{condition: frozenset(values) for condition, values in self.chosen.items()},
        )


def read_query(catalog: OperatorCatalog, words: tuple[str, ...], training: bool = False) -> OperatorQuery:
    """把筛选词读成查询，training 是给养成统计用的。读不懂、前后矛盾时抛 ValueError，文字直接回给成员。"""
    reader = _Reader(catalog, training)
    for token in SEPARATORS.split(" ".join(words)):
        if token:
            reader.read(token)
    query = reader.query()
    return query.for_training(catalog) if training else query
