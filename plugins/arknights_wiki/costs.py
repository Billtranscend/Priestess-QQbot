"""养成的材料折合多少理智：每样都按常驻关卡刷它要多少理智换算。/mrfz开盒 养成统计 用。

每一级要的经验、龙门币和材料，加工站的公式，都取自资料库同步时本来就下载的数据表，不另外联网。

蓝色材料靠概率掉，数据表里没有掉率。但加工站副产物的权重就是游戏自己的估价：越难刷的权重越小，理智乘权重差不多是同一个数；
回收站的用时、资质凭证区的标价也是这个比例。所以只量好十九种一共值多少，各值多少按权重分。和企鹅物流统计的掉率对过，
这十九种最多差 8 %，另外两种后来有了便宜两三成的关，单独写明；算到一个专三上最多差 3 %，算到整个账号差 0.6 %。
开了新主线、开了更高一档的资源关，量好的数和下面资源关给的数量要重新对一遍。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from itertools import accumulate
from typing import Any

GOLD, EXP = "4001", "exp"
CATALYST, MODULE_BLOCK = "32001", "mod_unlock_token"  # 芯片助剂，模组数据块
SUPPLEMENTS = ("mod_update_token_1", "mod_update_token_2")  # 数据增补条、数据增补仪：没有哪一关给，折不成理智

# 资源关给的是固定数量，数据表里没写给多少；每关先写要多少理智
GOLD_STAGE = 36, 10_000  # CE-6：龙门币
EXP_STAGE = 36, 10_000  # LS-6：作战记录的经验
BOOK_STAGE = 30, {"3301": 1.5, "3302": 1.5, "3303": 2.0}  # CA-5：技巧概要，平均各几本
CHIP_STAGES = {"1": 18, "2": 36}  # PR 的第 1、2 关：一个芯片、一个芯片组
VOUCHER_STAGE = 30, 21  # AP-5：采购凭证
ASKED = {CATALYST: 90, MODULE_BLOCK: 120}  # 采购凭证区的标价
GOLD_PER_SANITY = 12  # 三星通关时，每点理智附带的龙门币

# 蓝色材料一个多少理智，按企鹅物流统计的掉率量的（penguin-stats.io，CC BY-NC 4.0）
KNOWN = (
    "30013", "30023", "30033", "30043", "30053", "30063", "30073", "30083", "30093", "30103", "31013", "31023", "31043", "31063", "31073", "31083",
    "31093", "31103", "31113",
)
TOGETHER = 547.8  # KNOWN 各一个一共值多少：不只拿一种来比，哪一种的权重单独改了也只动一点
CHEAPER = {"31033": 18.8, "31053": 23.0}  # 晶体元件、化合切削液

BLUE, PURPLE = 3, 4  # 精英材料的编号末位是第几档：1 白 2 绿 3 蓝 4 紫 5 金
MASTERED_FROM = 4  # 几星起能专精
PASSES = 12  # 绿的和白的互为副产物，来回算这么多遍就不再变

Load = Callable[[str], Any]
Prices = dict[str, float]
Formulas = dict[str, dict]  # 产物 → 加工站的公式


def _only(row: dict, *names: str) -> dict:
    return {name: row[name] for name in names}


PARTS: dict[str, Callable[[dict], dict]] = {  # 每张表里折算要用的几项：整表用完就扔，只有这些留到最后
    "character_table": lambda table: {
        key: _only(row, "rarity", "phases", "skills", "allSkillLvlup", "isNotObtainable", "spTargetId") for key, row in table.items()},
    "char_patch_table": lambda table: table,
    "uniequip_table": lambda table: {key: row["itemCost"] for key, row in table["equipDict"].items()},
    "building_data": lambda table: _only(table, "workshopFormulas", "manufactFormulas"),
    "gamedata_const": lambda table: _only(table, "maxLevel", "characterExpMap", "characterUpgradeCostMap", "evolveGoldCost"),
}


# ── 价钱 ───────────────────────────────────────────────────────

def _workshop(building: dict, kind: str) -> Formulas:
    """加工站的公式：F_EVOLVE 是精英材料，F_SKILL 是技巧概要。"""
    return {row["itemId"]: row for row in building["workshopFormulas"].values() if row["formulaType"] == kind}


def _tier(item: str) -> int:
    return int(item[-1])


def _blue_prices(formulas: Formulas) -> Prices:
    weights = {row["itemId"]: row["weight"] for item, formula in formulas.items() if _tier(item) == PURPLE for row in formula["extraOutcomeGroup"]}
    scale = TOGETHER / sum(1 / weights[item] for item in KNOWN)
    return {item: scale / weight for item, weight in weights.items()} | CHEAPER


def _byproducts(formula: dict, prices: Prices) -> float:
    """合成一次，副产物平均值多少。"""
    group = formula["extraOutcomeGroup"]
    worth = sum(row["weight"] * row["itemCount"] * prices.get(row["itemId"], 0.0) for row in group)
    return formula["extraOutcomeRate"] * worth / sum(row["weight"] for row in group)


def _follow(formulas: Formulas, prices: Prices) -> None:
    """蓝色的定了，绿的白的按能省下多少算，紫的金的按合成要多少算。"""
    for level in (BLUE, 2, PURPLE, 5):
        for item, formula in formulas.items():
            if _tier(item) != level:
                continue
            parts, extra = formula["costs"], formula["goldCost"] * prices[GOLD] - _byproducts(formula, prices)
            if level > BLUE:
                prices[item] = sum(row["count"] * prices[row["id"]] for row in parts) + extra
            else:
                prices[parts[0]["id"]] = (prices[item] - extra) / parts[0]["count"]


def _books(formulas: Formulas, sanity: float, given: dict[str, float]) -> Prices:
    """三本技巧概要一起掉，按三换一互相折算。"""
    names = sorted(given)
    worth = {names[0]: 1.0}
    for lower, higher in zip(names, names[1:]):
        formula = formulas[higher]
        worth[higher] = worth[lower] * formula["costs"][0]["count"] / (formula["count"] + formula["extraOutcomeRate"])
    unit = sanity / sum(given[book] * worth[book] for book in names)
    return {book: unit * value for book, value in worth.items()}


def _fixed_prices(building: dict) -> Prices:
    """除了精英材料，别的都从给固定数量的资源关来。"""
    prices: Prices = {GOLD: GOLD_STAGE[0] / GOLD_STAGE[1]}
    net = 1 - GOLD_PER_SANITY * prices[GOLD]  # 一点理智去掉附带的龙门币，还剩多少
    prices[EXP] = EXP_STAGE[0] * net / EXP_STAGE[1]
    prices |= {item: count * VOUCHER_STAGE[0] * net / VOUCHER_STAGE[1] for item, count in ASKED.items()}
    prices |= _books(_workshop(building, "F_SKILL"), BOOK_STAGE[0] * net, BOOK_STAGE[1])
    for formula in building["manufactFormulas"].values():  # 制造站的双芯片：两个芯片组加一个助剂
        if any(row["id"] == CATALYST for row in formula["costs"]):
            pack = next(row["id"] for row in formula["costs"] if row["id"] != CATALYST)
            prices |= {pack[:-1] + level: sanity * net for level, sanity in CHIP_STAGES.items()}
            prices[formula["itemId"]] = sum(row["count"] * prices[row["id"]] for row in formula["costs"]) / formula["count"]
    return prices


def _prices(building: dict) -> Prices:
    """一个材料、一点经验、一枚龙门币各折合多少理智。"""
    formulas = _workshop(building, "F_EVOLVE")
    prices = _fixed_prices(building) | _blue_prices(formulas)
    for _ in range(PASSES):
        _follow(formulas, prices)
    return prices


# ── 每一步要多少 ───────────────────────────────────────────────

def _cost(prices: Prices, items: Iterable[dict] | None) -> float:
    total = 0.0
    for item in items or ():
        if item["id"] not in prices and item["id"] not in SUPPLEMENTS:
            raise ValueError(f"no price for {item['id']}")  # 宁可没有这个数，也不把新材料当成白送的
        total += item["count"] * prices.get(item["id"], 0.0)
    return total


def _total(steps: Iterable[float]) -> list[float]:
    """第 n 个是走完前 n 步一共多少。"""
    return [round(value, 1) for value in accumulate(steps, initial=0.0)]


def _stars(row: dict) -> int:
    rarity = row["rarity"]
    return rarity + 1 if isinstance(rarity, int) else int(rarity[-1])


def _operator(row: dict, promotion_gold: list[int], prices: Prices, base: str) -> dict[str, Any]:
    """一位干员的精英化、技能 1-7 级和每个技能的专精。升变的形态写着本人是谁，和本人共用的前两样空着，只有专精是自己的。"""
    promotions = (_cost(prices, phase["evolveCost"]) + gold * prices[GOLD] for phase, gold in zip(row["phases"][1:], promotion_gold))
    return {
        "base": base,
        "elite": [] if base else _total(promotions),
        "skill": [] if base else _total(_cost(prices, step["lvlUpCost"]) for step in row["allSkillLvlup"]),
        "mastery": {skill["skillId"]: _total(_cost(prices, step["levelUpCost"]) for step in skill["levelUpCostCond"])
                    for skill in row["skills"] if _stars(row) >= MASTERED_FROM},
    }


def _module(prices: Prices, cost: dict[str, list[dict]]) -> dict[str, Any]:
    """模组解锁和升两级一共多少，每一步各要几个数据增补条、几个数据增补仪。"""
    steps = [cost[level] for level in sorted(cost)]
    return {"cost": _total(_cost(prices, step) for step in steps),
            "supplements": [[sum(item["count"] for item in step if item["id"] == kind) for kind in SUPPLEMENTS] for step in steps]}


def build_costs(load: Load) -> dict[str, Any]:
    """各样练到哪里一共折合多少理智。load 给的是 PARTS 留下的几项。

    level 每个精英阶段一条，第 n 个是从这个阶段的 1 级练到第 n+1 级；别的第 n 个是走完前 n 步，模组从还没解锁数起。
    电弧、机械师靠集成战略里的任务练，不用材料，不收。
    """
    const, patch, prices = load("gamedata_const"), load("char_patch_table"), _prices(load("building_data"))
    forms = {form: info["default"] for info in patch["infos"].values() for form in info["tmplIds"] if form != info["default"]}
    rows = {char_id: row for char_id, row in load("character_table").items()
            if char_id.startswith("char_") and not row["isNotObtainable"] and not row["spTargetId"]}
    return {
        "caps": const["maxLevel"],
        "level": [_total(exp * prices[EXP] + gold * prices[GOLD] for exp, gold in zip(*steps) if exp > 0)
                  for steps in zip(const["characterExpMap"], const["characterUpgradeCostMap"])],
        "operators": {char_id: _operator(row, const["evolveGoldCost"][_stars(row) - 1], prices, forms.get(char_id, ""))
                      for char_id, row in (rows | patch["patchChars"]).items()},
        "modules": {module: _module(prices, cost) for module, cost in load("uniequip_table").items() if cost},
    }
