"""游戏自己的上限和叫法：建索引时从数据表里读出来，资料卡和两张练度页都照它，游戏改了不用改代码。

代码里写着的只在还没有索引、或者那张表读不懂的时候用；读不懂时 changes.problems 会告诉超级用户。
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, Field

from .costs import MASTERY

Look = Callable[[str], dict]  # 表名 → 表；没有下到的是空的
WEAPON_TYPE = "LUA_WEAPON_TYPE_"  # 文字表里武器类型的名字，后面是它的编号


class Limits(BaseModel, frozen=True):
    """各样最高到多少。武器的满级不在这里：每把看它自己的 max_lv。"""

    level: int = Field(90, description="干员等级")
    stars: int = Field(6, description="干员星级")
    skill: int = Field(12, description="技能等级")
    mastery_from: int = Field(10, description="从几级起算专精")
    potential: int = Field(5, description="潜能")
    etching: tuple[int, ...] = Field((6, 6, 3), description="基质的三个词条各蚀刻几级")  # 照武器技能的先后
    refine: int = Field(3, description="一个词条精锻几次")
    gear_level: int = Field(70, description="最高档装备的穿戴等级")
    slots: tuple[int, ...] = Field((1, 0, 2, 2), description="每个装备位置穿哪种部位")  # data.EQUIP_PARTS 的编号


def _steps(look: Look) -> list[dict]:
    return [step for row in look("CharGrowthTable").values() for step in row["skillLevelUp"]]


READERS: dict[str, Callable[[Look], Any]] = {
    "level": lambda look: look("CharacterConst")["maxLevel"],
    "stars": lambda look: max(row["rarity"] for row in look("CharacterTable").values()),
    "skill": lambda look: max(step["level"] for step in _steps(look)),
    "mastery_from": lambda look: min(
        step["level"] for step in _steps(look) if any(item["count"] and item["id"].startswith(MASTERY) for item in step["itemBundle"])),
    "potential": lambda look: look("CharacterConst")["maxPotential"],
    "etching": lambda look: [max(step["termCost"] for step in line["list"]) for _, line in sorted(look("GemEnhanceTable").items())],
    "refine": lambda look: max(len(mod["enhancedAttrValues"] or ()) for row in look("EquipTable").values() for mod in row["displayAttrModifiers"] or ()),
    "gear_level": lambda look: max(row["minWearLv"] for row in look("EquipTable").values() if row.get("suitID")),  # 散件不算
    "slots": lambda look: look("GlobalConst")["charEquipSlotPartTypes"],
}


def build_limits(look: Look) -> dict[str, Any]:
    """照数据表读出的上限。读不懂的那一项不写，limits 用代码里的补上。"""
    found = {}
    for name, read in READERS.items():
        with contextlib.suppress(LookupError, TypeError, ValueError, AttributeError):
            if value := read(look):
                Limits.model_validate({name: value})
                found[name] = value
    return found


def limits(index: dict | None) -> Limits:
    return Limits.model_validate((index or {}).get("limits") or {})


def skill_columns(top: Limits) -> list[str]:
    """数值表列哪几级：专精前的最后一级，和专精的每一级。"""
    return [f"Lv{top.mastery_from - 1}", *(f"M{n}" for n in range(1, top.skill - top.mastery_from + 2))]


# 图上写着的游戏叫法 → 它在哪张表的哪一行。游戏改了叫法，图上跟着改；代码里一律用这里写着的去查
WORDS = {
    "权限等阶": ("TextTable", "ui_friend_card_adv_level"),
    "探索等级": ("TextTable", "ui_friend_card_world_level"),
    "通行证": ("TextTable", "ui_common_watch_battle_pass"),
    "醚质": ("TextTable", "ui_mappanel_collection_coin"),
    "储藏箱": ("TextTable", "ui_mappanel_collection_trchest"),
    "光荣之路": ("TextTable", "ui_achv_title"),
    "苏醒日": ("TextTable", "ui_friend_card_firstday"),
    "总控中枢": ("SpaceshipRoomTypeTable", "0"),
    "帝江号": ("TextTable", "ui_common_inventory_dijiang"),
    "理智": ("ItemTable", "item_ap"),
    "嵌晶玉": ("ItemTable", "item_diamond"),
    "衍质源石": ("ItemTable", "item_originium_recharge"),
    "武库配额": ("ItemTable", "item_gachabyproducts_weapongold"),
    "存续的痕迹": ("ItemTable", "item_char_skill_crown"),
    "普通攻击": ("TextTable", "LUA_CHAR_INFO_NORMAL_ATTACK_NAME"),
    "战技": ("TextTable", "LUA_CHAR_INFO_NORMAL_SKILL_NAME"),
    "连携技": ("TextTable", "LUA_CHAR_INFO_COMBO_SKILL_NAME"),
    "终结技": ("TextTable", "LUA_CHAR_INFO_ULTIMATE_SKILL_NAME"),
    "技力消耗": ("TextTable", "LUA_CHAR_INFO_SKILL_COST_ATB"),
    "所需终结技能量": ("TextTable", "LUA_CHAR_INFO_SKILL_COST_SP"),
    "冷却时间": ("TextTable", "LUA_CHAR_INFO_SKILL_DURATION"),
    "护甲": ("TextTable", "LUA_CHAR_EQUIP_LIST_NAME_1"),
    "护手": ("TextTable", "LUA_CHAR_EQUIP_LIST_NAME_2"),
    "配件": ("TextTable", "LUA_CHAR_EQUIP_LIST_NAME_3"),
    "基础属性": ("TextTable", "ui_dung_energyp_first_attr"),
    "附加属性": ("TextTable", "ui_dung_energyp_second_attr"),
    "技能属性": ("TextTable", "ui_dung_energyp_skill_attr"),
    "力量": ("AttributeShowConfigTable", "39"),
    "敏捷": ("AttributeShowConfigTable", "40"),
    "智识": ("AttributeShowConfigTable", "41"),
    "意志": ("AttributeShowConfigTable", "42"),
}


def build_words(look: Look, text: Callable[[Any], str]) -> dict[str, str]:
    """WORDS 里的每一个，游戏现在怎么叫；表里没有了的不写。"""
    found = {}
    for said, (table, key) in WORDS.items():
        row = look(table).get(key) or {}
        if now := text(row if table == "TextTable" else row.get("name") or (row.get("list") or [{}])[0].get("name")):
            found[said] = now
    return found


def words(index: dict | None) -> dict[str, str]:
    return {said: said for said in WORDS} | ((index or {}).get("words") or {})


def with_game_names(maps: dict, look: Look, text: Callable[[Any], str]) -> dict:
    """编号 → 名字的几张对照表照游戏的表来；maps 是 AKEData 站长手写的，慢一拍，游戏的表里没有的才用它。

    多出来的一张 shown 是装备词条：(属性编号或复合词条, 修正类型) → (叫法, 数值的写法)，写法是 {value}、{1-value:0.0%} 这样的。
    """
    rows = {
        "profession_id_map": {key: row.get("name") for key, row in look("CharProfessionTable").items()},
        "char_type_map": {key: row.get("name") for key, row in look("CharTypeTable").items()},
        "room_type_map": {key: row.get("name") for key, row in look("SpaceshipRoomTypeTable").items()},
        "DOMAIN_MAP": {key: row.get("domainName") for key, row in look("DomainDataTable").items()},
        "weapon_id_map": {key.removeprefix(WEAPON_TYPE): row for key, row in look("TextTable").items() if key.startswith(WEAPON_TYPE)},
    }
    named = {kind: (maps.get(kind) or {}) | {key: name for key, row in found.items() if (name := text(row))} for kind, found in rows.items()}
    shown = {
        (key, row["attributeModifier"]): (text(row.get("name")), row.get("valueFormat") or "")
        for table in ("AttributeShowConfigTable", "CompositeAttributeShowConfigTable")
        for key, entry in look(table).items() for row in entry.get("list") or []
    }
    return maps | named | {"shown": shown}
