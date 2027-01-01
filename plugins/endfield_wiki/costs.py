"""养成的材料折合多少理智：每样都按刷它最划算的那个本换算。/zmd开盒 养成统计 用。

每一级要的经验、钱和材料，每个本花多少理智、给多少，商店怎么标价，都取自数据表，没有手写的数。
游戏自己的兑换商店也差不多照这个比例卖这些材料，所以平时白拿的（经验、折金票）同样照价算。
基质的蚀刻看运气，按平均要喂几个算。
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import accumulate
from operator import itemgetter
from typing import Any, TypeVar

GOLD = "item_gold"
MASTERY = "item_char_skill_specialize_"  # 专精材料的编号都这样开头
CHESTS = "item_case_bp_selfselect_skillsp_"  # 高阶培养自选箱的编号都这样开头
CARRIER = "item_expcard_stage2_high"  # 高级认知载体
UNSOLD = ("item_plant_", "item_char_skill_crown")  # 没有本给，不折理智：种的和采的，存续的痕迹
EXP, WEAPON_EXP = "exp{}", "weapon_exp"  # 干员的经验分几种（作战记录、认知载体），用 expType 填；武器的只有一种
STAGES = "dungeon_resource"  # 常驻的资源本；活动本翻倍的那几周不能算数
SHOPS = "shop_pay_"  # 常驻的兑换商店；活动商店的标价不能算数
ENERGY_POINTS = "world_energy_point"  # 能量淤积点：给基质的本，关卡表里没有
FLAWLESS = "item_gem_gold_"  # 本给的无瑕基质，编号都这样开头；蚀刻只能喂它
ATTRIBUTE, PASSIVE = 3, 4  # 天赋节点的 nodeType；工业天赋（5）不算练度，这里也不算

T = TypeVar("T")
Load = Callable[[str], Any]


def skland_number(key: str) -> str:
    """森空岛用游戏编号的 MD5 标识物品、干员和技能组。"""
    return hashlib.md5(key.encode(), usedforsecurity=False).hexdigest()


def _counts(items: Iterable[dict] | None, gold: int = 0) -> Counter[str]:
    counts = Counter({GOLD: gold}) if gold else Counter()
    for item in items or ():
        if item["count"]:
            counts[item["id"]] += item["count"]
    return counts


@dataclass(slots=True)
class Prices:
    """材料数量相同的步骤只存一份，理智和背包都照这份算。"""

    each: dict[str, float]
    unknown: set[str] = field(default_factory=set)
    steps: list[dict[str, int]] = field(default_factory=list)
    numbers: dict[tuple[tuple[str, int], ...], int] = field(default_factory=dict)
    values: list[float] = field(default_factory=list)

    def step(self, counts: dict[str, int]) -> int:
        key = tuple(sorted(counts.items()))
        if key not in self.numbers:
            self.numbers[key] = len(self.steps)
            self.steps.append(dict(counts))
            self.unknown.update(k for k in counts if _kind(k) not in self.each and not k.startswith(UNSOLD))
            self.values.append(sum(n * self.each.get(_kind(k), 0) for k, n in counts.items()))
        return self.numbers[key]

    def level(self, kind: str, experience: int, gold: int) -> int:
        # 经验和钱是每一级的基础价格，缺价时整条曲线都不能用。
        if kind not in self.each or GOLD not in self.each:
            raise ValueError("missing price for experience or money")
        return self.step({kind: experience, GOLD: gold})

    def curve(self, steps: list[int]) -> list[float]:
        # 全队合计时，一位小数的舍入误差会累积到几理智。
        return [round(value, 5) for value in accumulate(map(self.values.__getitem__, steps), initial=0.0)]

    def nodes(self, steps: dict[str, int]) -> dict[str, float]:
        return {node: round(self.values[step], 5) for node, step in steps.items()}


def _same(variants: Iterable[T], what: str) -> T:
    """共用一条曲线前先核对，不能把一位的价格套给别的干员。"""
    first, *others = variants
    if any(other != first for other in others):
        raise ValueError(f"{what} no longer costs the same for everybody")
    return first


def _kind(item: str) -> str:
    return MASTERY if item.startswith(MASTERY) else item


def _bundle(load: Load, reward: str) -> list[dict]:
    return (load("RewardTable").get(reward) or {}).get("itemBundles") or []


def _experience(load: Load) -> dict[str, tuple[str, int]]:
    exp = {item: (EXP.format(row["expType"]), row["expGain"]) for item, row in load("ExpItemDataMap").items()}
    return exp | {
        row["expItemId"]: (WEAPON_EXP, row["itemExp"])
        for row in load("WeaponExpItemTable").values() if row["expItemId"]
    }


def _prices(load: Load, exp: dict[str, tuple[str, int]]) -> Prices:
    best: dict[str, float] = {}
    for stage in load("DungeonTable").values():
        if stage["dungeonCategory"] != STAGES or not stage["costStamina"]:
            continue
        for reward in (stage["rewardId"], stage["customRewardId"]):  # 有两种奖励的本，一次只能领一种
            given: Counter = Counter()
            for item in _bundle(load, reward):
                kind, worth = exp.get(item["id"], (item["id"], 1))
                given[kind] += item["count"] * worth
            for kind, amount in given.items():
                best[kind] = max(best.get(kind, 0), amount / stage["costStamina"])
    prices = {kind: 1 / amount for kind, amount in best.items() if amount}
    kind, points = exp[CARRIER]
    return Prices(prices | {MASTERY: prices[kind] * points * _mastery_in_carriers(load)})


def _mastery_in_carriers(load: Load) -> float:
    """一个专精材料抵几个高级认知载体。

    关卡表里专精材料没写一次给几个，所以看兑换商店怎么标价：不限购也不打折的，两样各要几个币。
    """
    asked: dict[str, dict[str, float]] = {}
    for good in load("ShopGoodsTable").values():
        bundle = _bundle(load, good["rewardId"])
        if not good["shopId"].startswith(SHOPS) or good["limitCount"] or good["cnDiscount"] != 1 or len(bundle) != 1:
            continue
        shop, kind, each = asked.setdefault(good["shopId"], {}), _kind(bundle[0]["id"]), good["price"] / bundle[0]["count"]
        shop[kind] = min(shop.get(kind, each), each)
    ratios = [shop[MASTERY] / shop[CARRIER] for shop in asked.values() if MASTERY in shop and CARRIER in shop]
    if not ratios:
        raise ValueError("no shop sells mastery materials next to the high experience item")
    return min(ratios)


def _line(prices: Prices, nodes: Iterable[tuple[Any, dict]]) -> dict[str, int]:
    """名片只给最后点亮的节点，所以每个节点要连同前面的一起存。"""
    spent, line = Counter(), {}
    for _, node in sorted(nodes, key=itemgetter(0)):
        spent.update(_counts(node["requiredItem"]))
        line[node["nodeId"]] = prices.step(spent)
    return line


def _promotions(prices: Prices, row: dict) -> dict[str, int]:
    """突破和装备适配在一条线上，突破一次，点一次适配，再突破下一次。"""
    nodes = row["charBreakCostMap"].values()
    return _line(prices, (((node["breakStage"], node["nodeType"]), node) for node in nodes))


def _talents(prices: Prices, row: dict) -> dict[str, int]:
    """能力值是一条线，每个战斗天赋各一条。"""
    lines: dict[Any, list[tuple[int, dict]]] = {}
    for node in row["talentNodeMap"].values():
        if node["nodeType"] == ATTRIBUTE:
            lines.setdefault("attributes", []).append((node["attributeNodeInfo"]["breakStage"], node))
        elif node["nodeType"] == PASSIVE:
            talent = node["passiveSkillNodeInfo"]
            lines.setdefault(talent["index"], []).append((talent["level"], node))
    return {node: cost for line in lines.values() for node, cost in _line(prices, line).items()}


def _skills(prices: Prices, row: dict) -> dict[str, list[int]]:
    groups: dict[str, dict[int, int]] = {}
    for step in row["skillLevelUp"]:
        counts = _counts(step["itemBundle"], step["goldCost"])
        groups.setdefault(step["skillGroupId"], {})[step["level"]] = prices.step(counts)
    return {skland_number(key): [steps[level] for level in sorted(steps)] for key, steps in groups.items()}


def _fed_essence(load: Load) -> float:
    """喂掉的一个无瑕基质折合多少理智：能量淤积点一次给几个是固定的。"""
    given = [sum(item["count"] for item in _bundle(load, point["rewardId"]) if item["id"].startswith(FLAWLESS)) / point["costStamina"]
             for point in load("GameMechanicTable").values() if point["gameCategory"] == ENERGY_POINTS and point["costStamina"]]
    if not (best := max(given, default=0)):
        raise ValueError("no energy point gives flawless essences")
    return 1 / best


def _etching(load: Load) -> list[list[float]]:
    """基质的每个词条照先后，从 1 级蚀刻到第几级一共折合多少理智。

    喂一个基质，成功升一级，失败返还一点冷却脂；冷却脂攒够了这一级必定成功。一个基质平均抵得上的冷却脂每一级都差不多，
    所以只要冷却脂都用上，怎么喂平均都一样：这一级要的冷却脂除以它，就是要喂几个。
    """
    essence, returned = _fed_essence(load), load("GemConst")["gemEnhancementItemRefundNum"]
    lines = load("GemEnhanceTable")

    def step(row: dict) -> float:
        chance, coolant = row["successProbality"] / 1000, row["costEnhancementItem"]
        return coolant / (chance * coolant + (1 - chance) * returned) * essence

    result = []
    for line in sorted(lines):
        steps = map(step, sorted(lines[line]["list"], key=itemgetter("termCost")))
        result.append([round(value, 1) for value in accumulate(steps, initial=0.0)])
    return result


def _levels(prices: Prices, load: Load) -> list[int]:
    """干员每一级吃哪种经验，照那一档突破写着的。"""
    levels = load("CharLevelUpTable")
    stages = sorted(load("CharBreakTable").values(), key=itemgetter("maxLevel"))
    steps = []
    for level in range(1, len(levels)):
        stage = next((stage for stage in stages if level < stage["maxLevel"]), stages[-1])
        row = levels[str(level)]
        steps.append(prices.level(EXP.format(stage["expType"]), row["exp"], row["gold"]))
    return steps


def _weapons(prices: Prices, load: Load) -> tuple[list[int], dict[str, list[int]]]:
    curves, breaks = load("WeaponUpgradeTemplateTable"), load("WeaponBreakThroughTemplateTable")
    levels, promotions = {}, {}
    for key, weapon in load("WeaponBasicTable").items():
        template = weapon["levelTemplateId"]
        if template not in levels:
            levels[template] = [
                prices.level(WEAPON_EXP, step["lvUpExp"], step["lvUpGold"])
                for step in curves[template]["list"][:-1]
            ]
        promotions[skland_number(key)] = [
            prices.step(_counts(step["breakItemList"], step["breakthroughGold"]))
            for step in breaks[weapon["breakthroughTemplateId"]]["list"][1:]
        ]
    return _same(levels.values(), "a weapon level"), promotions


def _chests(load: Load) -> dict[str, dict[str, int]]:
    """只算背包报数的高阶培养自选箱。缺表时其余材料照计。"""
    try:
        chests = load("UsableItemChestTable")
    except (FileNotFoundError, KeyError):
        return {}
    choices = {}
    for key, row in chests.items():
        if not key.startswith(CHESTS):
            continue
        rewards = row.get("rewardIdList") or []
        given = {item["id"]: item["count"] for reward in rewards for item in _bundle(load, reward)}
        if given and min(given.values()) > 0 and len(set(given.values())) == 1:
            choices[key] = given
    return choices


def _items(
    load: Load, text: Callable[[Any], str], prices: Prices, exp: dict[str, tuple[str, int]],
) -> dict:
    """同类经验按点计价，展示时才折成能给最多经验的那一种。"""
    chests, table = _chests(load), load("ItemTable")
    used = {key for step in prices.steps for key in step} | set(chests)
    used.update(key for choices in chests.values() for key in choices)
    biggest, numbers = {}, {}
    for key, (kind, gain) in exp.items():
        numbers[skland_number(key)] = (kind, gain)
        if kind not in biggest or gain > biggest[kind][1]:
            biggest[kind] = (key, gain)
    items = {}
    for kind in sorted(used):
        key, unit = biggest.get(kind, (kind, 1))
        row = table.get(key) or {}
        if kind not in biggest:
            numbers[skland_number(key)] = (kind, 1)
        items[kind] = {
            "name": text(row.get("name")) or key, "icon": row.get("iconId") or key,
            "price": prices.each.get(_kind(kind), 0), "unit": unit,
        }
    return {"items": items, "numbers": numbers, "chests": chests}


def _other_stages(load: Load) -> list[str]:
    """要花理智、却不是上面那两类的本：可能是一类更划算的新本，没有算进价钱。"""
    kinds = {row["dungeonCategory"] for row in load("DungeonTable").values() if row["costStamina"]}
    kinds |= {row["gameCategory"] for row in load("GameMechanicTable").values() if row["costStamina"]}
    return sorted(kinds - {STAGES, ENERGY_POINTS})


def build_costs(load: Load, text: Callable[[Any], str] = str) -> dict[str, Any]:
    """各样练到哪里一共折合多少理智，和每一步的材料。

    理智按等级累计，等级和技能从 1 级数起，武器突破从 0 数起。
    材料的数字是 steps 中的下标，只有干员突破和天赋节点的用量是累计的。
    专精材料同价不同种，按名片上的技能组编号分别查。
    """
    exp, growth = _experience(load), load("CharGrowthTable")
    prices = _prices(load, exp)
    level = _levels(prices, load)
    promotions = {skland_number(key): _promotions(prices, row) for key, row in growth.items()}
    skills = {key: line for row in growth.values() for key, line in _skills(prices, row).items()}
    talents = {node: step for row in growth.values() for node, step in _talents(prices, row).items()}
    weapon, breaks = _weapons(prices, load)
    return {
        "level": prices.curve(level),
        "break": _same(map(prices.nodes, promotions.values()), "a promotion"),
        "skill": _same(map(prices.curve, skills.values()), "a skill"),
        "talents": prices.nodes(talents),
        "weapon": prices.curve(weapon),
        "weapon_break": _same(map(prices.curve, breaks.values()), "a weapon breakthrough"),
        "etching": _etching(load),
        "other_stages": _other_stages(load),
        "unpriced": sorted(prices.unknown),
        "materials": {
            **_items(load, text, prices, exp), "steps": prices.steps,
            "level": level, "break": promotions, "skill": skills, "talents": talents,
            "weapon": weapon, "weapon_break": breaks,
        },
    }
