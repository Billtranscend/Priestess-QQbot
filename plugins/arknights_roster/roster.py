"""干员列表：图鉴里的干员配上成员的练度，按查询筛选、排序。

改自 nonebot-plugin-skland 的 schemas/arknights/operators.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from plugins.ark_tables import (
    BADGE, PROFESSION_NAMES, OperatorCatalog, OperatorCatalogEntry, gacha_table_data, module_type,
)
from plugins.skland.schemas.ark_card import ArkCard, Character, CharInfo, Equipment

from .query import OperatorQuery, OperatorSort
from .training import Limits, limits


@dataclass(slots=True)
class OperatorModule:
    type_icon: str
    level: int
    selected: bool
    special: bool = False


@dataclass(slots=True)
class OperatorCard:
    """列表里的一位干员。成员没有这位干员时 character 是空的。"""

    entry: OperatorCatalogEntry
    character: Character | None = None
    masteries: list[int] = field(default_factory=list)  # 各个技能的专精，按游戏里技能的先后
    modules: list[OperatorModule] = field(default_factory=list)  # 解锁了的模组

    @classmethod
    def of(
        cls, entry: OperatorCatalogEntry, character: Character | None, equipment: dict[str, Equipment],
    ) -> OperatorCard:
        if character is None:
            return cls(entry)
        return cls(entry, character, _masteries(entry, character), _modules(entry, character, equipment))


def _masteries(entry: OperatorCatalogEntry, character: Character) -> list[int]:
    owned = {skill.id: skill.specializeLevel for skill in character.skills if skill.id}
    return [owned.get(skill_id, 0) for skill_id in entry.skill_ids or owned]


def module_types() -> tuple[tuple[str, bool], ...]:
    """图鉴暂不可用时，仍能识别森空岛返回的已知特限型号。"""
    return gacha_table_data.operator_catalog.module_types or (
        ("X", False), ("Y", False), ("Δ", False), ("α", True), ("β", True),
    )


def _modules(
    entry: OperatorCatalogEntry, character: Character, equipment: dict[str, Equipment],
) -> list[OperatorModule]:
    """按图鉴的先后，尚未收录的模组按森空岛给的顺序排在后面。"""
    owned = {equip.id: equip for equip in character.equip}
    listed = {module.id: module for module in entry.modules}
    modules = []
    for key in listed | owned:
        equip = owned.get(key)
        module = listed.get(key)
        type_icon = module.type_icon if module else BADGE
        if equip is None or equip.locked:
            continue
        if (info := equipment.get(equip.id)) and info.typeIcon:
            type_icon = info.typeIcon
        if type_icon and type_icon.casefold() != BADGE:
            if module:
                special = module.special
            else:
                letter = module_type(type_icon).rpartition("-")[2]
                special = dict(module_types()).get(letter, False)
            modules.append(OperatorModule(type_icon, equip.level, equip.id == character.defaultEquipId, special))
    return modules


def _newcomer(char_id: str, info: CharInfo) -> OperatorCatalogEntry:
    """图鉴还没收录的新干员，照森空岛给的写。"""
    return OperatorCatalogEntry(
        char_id=char_id, name=info.name, appellation="", profession=PROFESSION_NAMES.get(info.profession, ""),
        profession_id=info.profession, rarity=info.rarity, sort_id=-1,
    )


def list_operators(catalog: OperatorCatalog, card: ArkCard, query: OperatorQuery) -> list[OperatorCard]:
    """符合查询的干员，已经排好顺序。图鉴还没收录的新干员也列出来。"""
    owned = {character.charId: character for character in card.chars}
    newcomers = [
        _newcomer(char_id, card.charInfoMap.get(char_id) or CharInfo(name=char_id))
        for char_id in owned if char_id not in catalog.by_id
    ]
    return _sorted([
        OperatorCard.of(entry, character, card.equipmentInfoMap)
        for entry in (*catalog.entries, *newcomers) if query.matches(entry, character := owned.get(entry.char_id))
    ], query.sort)


def _sorted(cards: list[OperatorCard], sort: OperatorSort) -> list[OperatorCard]:
    """获取时间、练度一样的按实装顺序，新的在前；未拥有的没有这两样，排在最后。"""
    cards.sort(key=lambda card: (-card.entry.sort_id, card.entry.char_id))
    if sort is OperatorSort.RELEASE:
        return cards
    owned = [card for card in cards if card.character]
    if sort is OperatorSort.ACQUIRED:
        owned.sort(key=_gained, reverse=True)
    else:
        caps = limits()
        owned.sort(key=lambda card: _training(card, caps), reverse=True)
    return owned + [card for card in cards if card.character is None]


def _gained(card: OperatorCard) -> int:
    return card.character.gainTime


def _training(card: OperatorCard, caps: Limits) -> tuple[int, ...]:
    """先比精英化和等级，再比专精、模组、技能等级、信赖。"""
    character = card.character
    masteries = [skill.specializeLevel for skill in character.skills]
    modules = [module.level for module in card.modules]
    return (
        character.evolvePhase, character.level, sum(masteries), caps.mastered(character),
        max(modules, default=0), sum(modules), character.mainSkillLvl, character.favorPercent,
    )
