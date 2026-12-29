"""下个版本的干员和武器：游戏在「培养总览」里提前放出来的，标着「前瞻」。

每次收录都从头算：正式的资料齐了，这里就没有他了，之后只有正式的卡。正式的表里只有个名字、技能说明还空着的，先不换，
不然原来能查到的材料没了，换来一张空卡。游戏的前瞻表在实装以后还会留好几周，所以不能看他还在不在那张表里。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from itertools import zip_longest
from typing import Any

from .costs import MASTERY

OPERATORS, WEAPONS, WISHES, GOALS = (
    "ForesightCharGrowthTable", "ForesightWeaponTable", "ForesightWeaponGemwishlistTable", "ForesightGrowthStageTable")
TABLES = (OPERATORS, WEAPONS, WISHES, GOALS)
UP, SKILL = "突破", "专精"
USES = {UP: ("upCol", "upPre"), SKILL: ("skCol", "skPreMat")}  # 各人不一样的材料都在这几栏里
OWN = (MASTERY, "item_plant_")
NEW_ITEM = "新材料"  # 下个版本才有的，物品表里还没有它

Look = Callable[[str], dict]
Text = Callable[[Any], str]


def described(one: Mapping[str, Any]) -> bool:
    """正式的资料齐了没有：干员的技能、武器的词条都有说明。"""
    skills = one.get("skills") or []
    return bool(skills) and all(skill.get("desc") or skill.get("forms") or any(skill.get("levels") or ()) for skill in skills)


def _needs(stage: Mapping[str, Any], items: Mapping[str, dict], text: Text) -> list[dict[str, Any]]:
    """练满要的材料里各人不一样、得专门去攒的；每个人都要的不列。count 是 0 的，游戏还没说要多少。"""
    found = []
    for use, columns in USES.items():
        for item, count in (pair for column in columns for pair in zip_longest(stage.get(f"{column}Ids") or [], stage.get(f"{column}Cnt") or [], fillvalue=0)):
            row = items.get(item) or {}
            if str(item).startswith(OWN) and (not row or row["rarity"] >= 5):
                found.append({"name": text(row.get("name")) or NEW_ITEM, "icon": row.get("iconId", ""), "rarity": row.get("rarity", 5), "count": count, "use": use})
    return found


def build(look: Look, text: Text, maps: Mapping[str, Any], known: Mapping[str, dict], armoury: Mapping[str, dict], terms: Mapping[str, dict]) -> dict[str, Any]:
    """known、armoury 是正式的干员和武器，terms 是基质词条。"""
    items, tags = look("ItemTable"), {row.get("tagId"): tid for tid, row in look("GemTable").items() if tid in terms}
    full = max(look(GOALS), key=int, default="")  # 培养期望里最高的一档：练满

    def needs(row: Mapping[str, Any]) -> list[dict[str, Any]]:
        return _needs((row.get("stageMaterials") or {}).get(full) or {}, items, text)

    weapons, operators = {}, {}
    for wid, row in {**look(WISHES), **look(WEAPONS)}.items():
        if (name := text(row.get("name"))) and not described(armoury.get(wid, {})):
            own = [tags[tag] for tag in row.get("gemTagIds") or [] if tag in tags]
            weapons[wid] = {
                "id": wid, "name": name, "rarity": row["rarity"], "icon": row.get("iconId") or wid, "coming": True,
                "type": maps["weapon_id_map"].get(str(row.get("wpnType")), ""), "terms": own, "needs": needs(row),
            }
    for cid, row in look(OPERATORS).items():
        if (name := text(row.get("name"))) and not described(known.get(cid, {})):
            operators[cid] = {
                "id": cid, "name": name, "rarity": row["rarity"], "weapons": row.get("weaponIds") or [], "needs": needs(row),
                "element": maps["char_type_map"].get(row.get("charTypeId", ""), ""),
                "profession": maps["profession_id_map"].get(str(row.get("profession")), ""),
            }
    return {"operators": operators, "weapons": weapons}
