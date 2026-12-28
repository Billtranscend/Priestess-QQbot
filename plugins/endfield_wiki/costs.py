"""养成的材料折合多少理智：每样都按刷它最划算的那个本换算。/zmd开盒 养成统计 用。

每一级要的经验、钱和材料，每个本花多少理智、给多少，商店怎么标价，都取自数据表，没有手写的数。
游戏自己的兑换商店也差不多照这个比例卖这些材料，所以平时白拿的（经验、折金票）同样照价算。
基质的蚀刻看运气，按平均要喂几个算。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import accumulate
from operator import itemgetter
from typing import Any, TypeVar

GOLD = "item_gold"
MASTERY = "item_char_skill_specialize_"  # 六种专精材料，编号都这样开头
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


@dataclass(slots=True)
class Prices:
    """一个单位的材料（或经验）折合多少理智。"""

    each: dict[str, float]
    unknown: set[str] = field(default_factory=set)  # 要用到、却没有本给的：不计价，由 changes.problems 说出来

    def cost(self, items: Iterable[dict] | None, gold: float = 0) -> float:
        total = gold * self.each[GOLD]
        for item in items or ():
            kind = _kind(item["id"])
            if item["count"] and kind not in self.each and not kind.startswith(UNSOLD):
                self.unknown.add(kind)
            total += item["count"] * self.each.get(kind, 0)
        return total


def _total(steps: Iterable[float]) -> list[float]:
    """第 n 个是走完前 n 步一共多少。"""
    return [round(value, 1) for value in accumulate(steps, initial=0.0)]


def _same(variants: Iterable[T], what: str) -> T:
    """现在每位干员、每把武器要的都一样，只存一份；哪天不一样了，这里报错。"""
    first, *others = variants
    if any(other != first for other in others):
        raise ValueError(f"{what} no longer costs the same for everybody")
    return first


def _kind(item: str) -> str:
    return MASTERY if item.startswith(MASTERY) else item


def _bundle(load: Load, reward: str) -> list[dict]:
    return (load("RewardTable").get(reward) or {}).get("itemBundles") or []


def _prices(load: Load) -> Prices:
    exp = {item: (EXP.format(row["expType"]), row["expGain"]) for item, row in load("ExpItemDataMap").items()}
    exp |= {row["expItemId"]: (WEAPON_EXP, row["itemExp"]) for row in load("WeaponExpItemTable").values() if row["expItemId"]}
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


def _line(prices: Prices, nodes: Iterable[tuple[Any, dict]]) -> dict[str, float]:
    """一条线上的节点，各带着自己的先后 → 编号对上点到它（连同前面的）一共多少。"""
    placed = [node for _, node in sorted(nodes, key=itemgetter(0))]
    spent = _total(prices.cost(node["requiredItem"]) for node in placed)
    return {node["nodeId"]: cost for node, cost in zip(placed, spent[1:], strict=True)}


def _promotions(prices: Prices, row: dict) -> dict[str, float]:
    """突破和装备适配在一条线上：突破一次，点一次适配，再突破下一次。"""
    return _line(prices, (((node["breakStage"], node["nodeType"]), node) for node in row["charBreakCostMap"].values()))


def _talents(prices: Prices, row: dict) -> dict[str, float]:
    """能力值是一条线，每个战斗天赋各一条。"""
    lines: dict[Any, list[tuple[int, dict]]] = {}
    for node in row["talentNodeMap"].values():
        if node["nodeType"] == ATTRIBUTE:
            lines.setdefault("attributes", []).append((node["attributeNodeInfo"]["breakStage"], node))
        elif node["nodeType"] == PASSIVE:
            talent = node["passiveSkillNodeInfo"]
            lines.setdefault(talent["index"], []).append((talent["level"], node))
    return {node: cost for line in lines.values() for node, cost in _line(prices, line).items()}


def _skills(prices: Prices, row: dict) -> Iterable[list[float]]:
    groups: dict[str, dict[int, float]] = {}
    for step in row["skillLevelUp"]:
        groups.setdefault(step["skillGroupId"], {})[step["level"]] = prices.cost(step["itemBundle"], step["goldCost"])
    return [_total(steps[level] for level in sorted(steps)) for steps in groups.values()]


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

    return [_total(map(step, sorted(lines[line]["list"], key=itemgetter("termCost")))) for line in sorted(lines)]


def _levels(prices: Prices, load: Load) -> list[float]:
    """干员的等级。每一级吃哪种经验，照它那一档突破写着的。"""
    levels, stages = load("CharLevelUpTable"), sorted(load("CharBreakTable").values(), key=itemgetter("maxLevel"))

    def step(level: int) -> float:
        stage = next((stage for stage in stages if level < stage["maxLevel"]), stages[-1])
        row = levels[str(level)]
        return row["exp"] * prices.each[EXP.format(stage["expType"])] + row["gold"] * prices.each[GOLD]

    return _total(map(step, range(1, len(levels))))


def _other_stages(load: Load) -> list[str]:
    """要花理智、却不是上面那两类的本：可能是一类更划算的新本，没有算进价钱。"""
    kinds = {row["dungeonCategory"] for row in load("DungeonTable").values() if row["costStamina"]}
    kinds |= {row["gameCategory"] for row in load("GameMechanicTable").values() if row["costStamina"]}
    return sorted(kinds - {STAGES, ENERGY_POINTS})


def build_costs(load: Load) -> dict[str, Any]:
    """各样练到哪里一共折合多少理智。

    level、skill、weapon 从 1 级数起，weapon_break 从没突破数起，最后一个是练满要的；break、talents 按节点编号；
    etching 是基质的几个词条，各从 1 级数起。
    unpriced 是没有本给、没计价的材料，other_stages 是没算进来的本：平时都是空的，有了就要人看一眼。
    """
    prices, growth, weapons = _prices(load), load("CharGrowthTable").values(), load("WeaponBasicTable").values()
    curves, breaks = load("WeaponUpgradeTemplateTable"), load("WeaponBreakThroughTemplateTable")
    costs = {
        "level": _levels(prices, load),
        "break": _same((_promotions(prices, row) for row in growth), "a promotion"),
        "skill": _same((steps for row in growth for steps in _skills(prices, row)), "a skill"),
        "talents": {node: cost for row in growth for node, cost in _talents(prices, row).items()},
        "weapon": _same((_total(
            step["lvUpExp"] * prices.each[WEAPON_EXP] + step["lvUpGold"] * prices.each[GOLD]
            for step in curves[weapon["levelTemplateId"]]["list"][:-1]) for weapon in weapons), "a weapon level"),
        "weapon_break": _same((_total(
            prices.cost(step["breakItemList"], step["breakthroughGold"])
            for step in breaks[weapon["breakthroughTemplateId"]]["list"][1:]) for weapon in weapons), "a weapon breakthrough"),
        "etching": _etching(load),
        "other_stages": _other_stages(load),
    }
    return costs | {"unpriced": sorted(prices.unknown)}  # 上面都算完了才知道有哪些
