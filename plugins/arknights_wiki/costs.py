"""养成的材料折合多少理智：每样都按常驻关卡刷它要多少理智换算。/mrfz开盒 养成统计 用。

每一级要的经验、龙门币和材料，加工站的公式和资源关的理智消耗，都取自资料库同步时下载的数据表。

蓝材料按企鹅物流国服的常驻主线掉率（CC BY-NC 4.0）估价。扣掉通关龙门币和其他掉落的价值后，
取每件净消耗最低的关。其他掉落也会用到蓝材料的价格，所以反复计算到单价稳定。
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import accumulate
from statistics import median, mode
from typing import Any

from pydantic import TypeAdapter

from plugins.ark_tables import BLUE, CATALYST, EXP, GOLD, MODULE_BLOCK

from .schemas import DropMatrix, DropStage

# 表里只有掉落物，没有数量。出现更高档时继续用已核对的关卡，避免把旧的产量套在新关上。
DEFAULT_EXP = "wk_kc_6", 10_000
DEFAULT_BOOKS = "wk_fly_5", {"3301": 1.5, "3302": 1.5, "3303": 2.0}
VOUCHERS = "wk_toxic_5", 21
PENGUIN = "https://penguin-stats.io/PenguinStats/api/v2/"
STAGES = PENGUIN + "stages"
MATRIX = PENGUIN + "result/matrix?server=CN"
STORE = "https://prts.wiki/index.php?title=采购中心%2F凭证交易所&action=raw"
DROPS = TypeAdapter(list[DropStage])
ASKED = {CATALYST: 90, MODULE_BLOCK: 120}  # 采购凭证区的标价


MIN_SAMPLES = 300
MAX_CHANGE = 0.20
# 全新安装且没有掉率时的估价尺度。只用一项估值（权重 30 的材料约需 30 理智），有实测后改用中位数。
DEFAULT_SCALE = 900.0
PURPLE = BLUE + 1
PASSES = 12  # 绿的和白的互为副产物，来回算这么多遍就不再变

Load = Callable[[str], Any]
Prices = dict[str, float]
Formulas = dict[str, dict]  # 产物 → 加工站的公式


def _only(row: dict, *names: str) -> dict:
    return {name: row[name] for name in names}


def _highest(stages: dict, prefix: str) -> str:
    keys = (key for key in stages if re.fullmatch(rf"{prefix}_\d+", key))
    return max(keys, key=lambda key: int(key.rsplit("_", 1)[1]))


def resources(table: dict) -> dict:
    """只留下常驻资源关和普通主线的龙门币比例。"""
    stages = table["stages"]
    result = {key: row["apCost"] for key, row in stages.items() if key.startswith("wk_")}
    result["latest"] = {key: _highest(stages, key) for key in ("wk_kc", "wk_fly", "wk_toxic")}
    for key in ("wk_kc", "wk_fly"):
        stage = stages[result["latest"][key]]
        drops = stage["stageDropInfo"]["displayRewards"]
        result[key] = {r["id"] for r in drops if r["type"] in {"CARD_EXP", "MATERIAL"}}
    gold = stages[_highest(stages, "wk_melee")]
    result["gold"] = gold["apCost"], gold["goldGain"]
    result["rate"] = mode(row["goldGain"] / row["apCost"] for key, row in stages.items()
                          if key.startswith("main_") and row["apCost"] and row["goldGain"])
    result["main"] = {
        key: (row["apCost"], row["goldGain"], row.get("displayMainItem"))
        for key, row in stages.items() if key.startswith("main_") and row["apCost"] > 0 and not row.get("isStoryOnly")
    }
    result["chips"] = {
        reward["id"]: row["apCost"] for key, row in stages.items() if re.fullmatch(r"pro_\w+_\d+", key)
        for reward in row["stageDropInfo"]["displayRewards"] if reward["type"] == "MATERIAL"
    }
    return result


def _items(table: dict) -> dict:
    items = {key: _only(row, "name", "rarity") | {"icon": row.get("iconId") or key}
             for key, row in table["items"].items()}
    for key, row in table.get("expItems", {}).items():
        items.setdefault(key, {})["gain"] = row["gainExp"]
    return items


PARTS: dict[str, Callable[[dict], dict]] = {  # 每张表里折算要用的几项：整表用完就扔，只有这些留到最后
    "character_table": lambda table: {
        key: _only(row, "name", "rarity", "phases", "skills", "allSkillLvlup", "isNotObtainable", "spTargetId")
        for key, row in table.items() if key.startswith("char_")},
    "char_patch_table": lambda table: table,
    "uniequip_table": lambda table: {key: row["itemCost"] for key, row in table["equipDict"].items()},
    "building_data": lambda table: _only(table, "workshopFormulas", "manufactFormulas"),
    "gamedata_const": lambda table: _only(table, "maxLevel", "characterExpMap", "characterUpgradeCostMap",
                                           "evolveGoldCost", "completeGainBonus"),
    "stage_table": resources,
    "item_table": _items,
}


# ── 价钱 ───────────────────────────────────────────────────────

def experience(raw: bytes, stages: dict, exp_items: dict) -> int:
    """掉落表还有各类物品的总数，只认经验本里逐件列出的作战记录。"""
    key = stages["latest"]["wk_kc"]
    row = next((row for row in DROPS.validate_json(raw) if row.stageId == key), None)
    if not row or not row.dropInfos:
        raise ValueError
    counts = {d.itemId: d.bounds.lower for d in row.dropInfos
              if d.itemId in stages["wk_kc"] and d.bounds and d.bounds.lower == d.bounds.upper}
    if not counts or counts.keys() != stages["wk_kc"]:
        raise ValueError
    return sum(count * exp_items[item]["gainExp"] for item, count in counts.items())


def book_yields(matrix: DropMatrix, stages: dict) -> Prices:
    """只用目标关卡的实测平均数，保留千分位，避免末位波动影响折算。"""
    averages = {r.itemId: round(r.quantity / r.times, 3) for r in matrix.matrix
                if not r.end and r.stageId == stages["latest"]["wk_fly"] and r.times and r.itemId in stages["wk_fly"]}
    if not averages or averages.keys() != stages["wk_fly"] or min(averages.values()) <= 0:
        raise ValueError
    return averages


def shop_prices(raw: bytes, items: dict) -> dict[str, int]:
    """只读当前凭证区这一个列表，下面的历史记录里也有同名商品。"""
    section = raw.decode().partition("===采购凭证区===")[2].split("\n===", 1)[0]
    block, end, _ = section.partition("\n当前=")[2].partition("\n|-|")
    if not end:
        raise ValueError
    found = {}
    for key in ASKED:
        name = re.escape(items[key]["name"])
        match = re.search(rf"\{{\{{道具图标\|{name}\|[^\n]*?;;[^;\n]+;;(\d+);;", block)
        if not match or not int(match[1]):
            raise ValueError
        found[key] = int(match[1])
    return found


def _workshop(building: dict, kind: str) -> Formulas:
    """加工站的公式：F_EVOLVE 是精英材料，F_SKILL 是技巧概要。"""
    return {row["itemId"]: row for row in building["workshopFormulas"].values() if row["formulaType"] == kind}


def _weights(formulas: Formulas, tiers: dict[str, int]) -> Prices:
    return {row["itemId"]: row["weight"] for item, formula in formulas.items()
            if tiers[item] == PURPLE for row in formula["extraOutcomeGroup"]}


def _estimated(weights: Prices, measured: Prices) -> Prices:
    """新材料还没有足够的样本时，按其他材料的单价和加工站权重估价。"""
    values = [price * weights[key] for key, price in measured.items() if key in weights]
    scale = median(values) if values else DEFAULT_SCALE
    return {key: measured.get(key, scale / weight) for key, weight in weights.items()}


def _byproducts(formula: dict, prices: Prices) -> float:
    """合成一次，副产物平均值多少。"""
    group = formula["extraOutcomeGroup"]
    worth = sum(row["weight"] * row["itemCount"] * prices.get(row["itemId"], 0.0) for row in group)
    return formula["extraOutcomeRate"] * worth / sum(row["weight"] for row in group)


def _follow(formulas: Formulas, prices: Prices, tiers: dict[str, int]) -> None:
    """蓝色的定了，绿的白的按能省下多少算，紫的金的按合成要多少算。"""
    for level in (BLUE, 2, PURPLE, 5):
        for item, formula in formulas.items():
            if tiers[item] != level:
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


def _fixed_prices(building: dict, stages: dict, bonus: float) -> Prices:
    """双芯片按制造站配方计价，芯片和芯片组各按掉落关卡的理智计价。"""
    sanity, gold = stages["gold"]
    given = gold * bonus
    # CE-6 的表值乘奖励只有 9990，实际通关给 10000。
    prices: Prices = {GOLD: sanity / (10_000 if given == 9990 else given)}
    net = 1 - stages["rate"] * bonus * prices[GOLD]
    exp, given = stages.get("exp", DEFAULT_EXP)
    books, amounts = stages.get("books", DEFAULT_BOOKS)
    prices[EXP] = stages[exp] * net / given
    voucher_price = stages[VOUCHERS[0]] * net / VOUCHERS[1]
    prices |= {item: count * voucher_price for item, count in stages.get("shop", ASKED).items()}
    prices |= _books(_workshop(building, "F_SKILL"), stages[books] * net, amounts)
    prices |= {item: cost * net for item, cost in stages["chips"].items()}
    for formula in building["manufactFormulas"].values():  # 制造站的双芯片：两个芯片组加一个助剂
        if any(row["id"] == CATALYST for row in formula["costs"]):
            prices[formula["itemId"]] = sum(row["count"] * prices[row["id"]] for row in formula["costs"]) / formula["count"]
    return prices


def _main_drops(matrix: DropMatrix, stages: dict) -> dict[str, Prices]:
    """按关卡整理常驻掉落。活动期间额外掉的物品不能抵扣常驻关的消耗。"""
    drops = defaultdict(dict)
    for row in matrix.matrix:
        if row.stageId in stages["main"] and not row.end and row.times >= MIN_SAMPLES and row.quantity > 0:
            drops[row.stageId][row.itemId] = row.quantity / row.times
    return drops


def _best(drops: dict[str, Prices], stages: dict, bonus: float, prices: Prices) -> Prices:
    """只用主掉落给对应物品估价，不能把小概率副产物当刷本目标。"""
    best = {}
    for key, rates in drops.items():
        ap, gold, item = stages["main"][key]
        if item not in rates or item not in prices or item == GOLD:
            continue
        other = sum(rate * prices.get(k, 0) for k, rate in rates.items() if k != item)
        unit = (ap - gold * bonus * prices[GOLD] - other) / rates[item]
        best[item] = min(best.get(item, math.inf), unit)
    return best


def _blue_prices(kept: dict, exp_items: dict, matrix: DropMatrix) -> Prices:
    """按同一轮的副产物价重算每种蓝材料，绿材料能合成时也比较合成路线。"""
    stages, building = kept["stage_table"], kept["building_data"]
    bonus = kept["gamedata_const"]["completeGainBonus"]
    drops = _main_drops(matrix, stages)
    formulas = _workshop(building, "F_EVOLVE")
    tiers = {item: _stars(kept["item_table"][item]) for item in formulas}
    weights = _weights(formulas, tiers)
    prices = _fixed_prices(building, stages, bonus)
    prices.update({key: row["gainExp"] * prices[EXP] for key, row in exp_items.items()})
    # 从零或已核价的上一份出发。冷启动时权重的量纲不应左右能直接量出的单价。
    blue = {key: stages.get("blue", {}).get(key, 0.0) for key in weights}
    for _ in range(100):
        prices.update(blue)
        for _ in range(PASSES):
            _follow(formulas, prices, tiers)
        best = _best(drops, stages, bonus, prices)
        for item in weights.keys() & formulas.keys():
            formula = formulas[item]
            if len(formula["costs"]) != 1:
                continue
            part = formula["costs"][0]
            if part["id"] in best:
                made = best[part["id"]] * part["count"] + formula["goldCost"] * prices[GOLD]
                best[item] = min(best.get(item, math.inf), made - _byproducts(formula, prices))
        measured = {k: best[k] for k in weights if k in best}
        if not measured or not all(math.isfinite(v) and v > 0 for v in measured.values()):
            raise ValueError("invalid material prices")
        updated = _estimated(weights, measured)
        if max(abs(v - blue[k]) for k, v in updated.items()) < 0.0001:
            return measured
        # 紫材料的合成价又取决于蓝材料，平分新旧估值避免两个方向来回振荡。
        blue = {k: (blue[k] + v) / 2 for k, v in updated.items()}
    raise ValueError("material prices did not converge")


def checked_blue(kept: dict, exp_items: dict, matrix: DropMatrix) -> Prices:
    """价格变化只比较上一份有实测的同一批材料，新材料不抬高对照总价。"""
    previous = kept["stage_table"].get("blue", {})
    measured = _blue_prices(kept, exp_items, matrix)
    if previous.keys() - measured.keys():
        raise ValueError("missing material rates")
    # 对照总价的十九种不包括晶体元件和化合切削液；两者照常按主线掉率计价。
    reference = sorted(previous.keys() - {"31033", "31053"})[:19]
    before = sum(previous[key] for key in reference)
    after = sum(measured[key] for key in reference)
    if before and abs(after - before) > MAX_CHANGE * before:
        raise ValueError("material price change exceeds limit")
    return measured


def _prices(building: dict, stages: dict, bonus: float, items: dict) -> Prices:
    """一个材料、一点经验、一枚龙门币各折合多少理智。"""
    formulas = _workshop(building, "F_EVOLVE")
    tiers = {item: _stars(items[item]) for item in formulas}
    prices = _fixed_prices(building, stages, bonus) | _estimated(_weights(formulas, tiers), stages.get("blue", {}))
    for _ in range(PASSES):
        _follow(formulas, prices, tiers)
    return prices


# ── 每一步要多少 ───────────────────────────────────────────────

def _stars(row: dict) -> int:
    rarity = row["rarity"]
    return rarity + 1 if isinstance(rarity, int) else int(rarity.rsplit("_", 1)[-1])


def _counts(items: Iterable[dict] | None, gold: int = 0) -> dict[str, int]:
    counts = Counter({GOLD: gold}) if gold else Counter()
    for row in items or ():
        counts[row["id"]] += row["count"]
    return dict(+counts)


@dataclass(slots=True)
class Steps:
    """同一份用量只存一次，累计价钱也从这份用量算。"""

    prices: Prices
    steps: list[dict[str, int]] = field(default_factory=list)
    numbers: dict[tuple[tuple[str, int], ...], int] = field(default_factory=dict)
    values: list[float] = field(default_factory=list)

    def add(self, counts: dict[str, int]) -> int:
        key = tuple(sorted(counts.items()))
        if key not in self.numbers:
            self.numbers[key] = len(self.steps)
            self.steps.append(counts)
            self.values.append(sum(n * self.prices.get(item, 0) for item, n in counts.items()))
        return self.numbers[key]

    def curve(self, line: list[int]) -> list[float]:
        # 累计理智保留一位小数，背包和分步明细用未舍入的单价。
        return [round(v, 1) for v in accumulate(map(self.values.__getitem__, line), initial=0.0)]


def _operator(row: dict, gold: list[int], steps: Steps, base: str) -> dict:
    """升变形态单独练专精，精英化和技能等级按本人的编号查。"""
    return {
        "base": base,
        "elite": [] if base else [steps.add(_counts(p["evolveCost"], gold[n]))
                                   for n, p in enumerate(row["phases"][1:])],
        "skill": [] if base else [steps.add(_counts(s["lvlUpCost"])) for s in row["allSkillLvlup"]],
        "mastery": {
            skill["skillId"]: [steps.add(_counts(s["levelUpCost"])) for s in skill["levelUpCostCond"]]
            for skill in row["skills"] if skill["levelUpCostCond"]
        },
    }


def _curves(op: dict, steps: Steps) -> dict:
    result = {
        "base": op["base"],
        "elite": [] if op["base"] else steps.curve(op["elite"]),
        "skill": [] if op["base"] else steps.curve(op["skill"]),
        "mastery": {key: steps.curve(line) for key, line in op["mastery"].items()},
    }
    tracks = {"elite": op["elite"], "skill": op["skill"], **op["mastery"]}
    extra = [[key, n, item, count] for key, line in tracks.items() for n, step in enumerate(line, 1)
             for item, count in steps.steps[step].items() if item not in steps.prices]
    if extra:
        result["extra"] = extra
    return result


def _recipes(building: dict) -> dict:
    """只留下养成用的加工站公式和制造站的双芯片，不把概率副产物算进背包。"""
    recipes = {}
    for row in building["workshopFormulas"].values():
        if row["formulaType"] in ("F_EVOLVE", "F_SKILL", "F_ASC"):
            recipes[row["itemId"]] = {
                "parts": _counts(row["costs"]), "gold": row["goldCost"], "makes": row["count"],
                "kind": row["formulaType"],
            }
    for row in building["manufactFormulas"].values():
        parts = _counts(row["costs"])
        if CATALYST in parts:
            recipes[row["itemId"]] = {"parts": parts, "gold": 0, "makes": row["count"], "kind": "CHIP"}
    return recipes


def _materials(steps: Steps, items: dict, building: dict) -> dict:
    """保留公式用到的低级材料，哪怕没有干员直接要。新材料没价钱也要列出来。"""
    gains = {key: row["gain"] for key, row in items.items() if row.get("gain")}
    recipes = _recipes(building)
    used = {key for step in steps.steps for key in step} | set(gains) | set(recipes)
    used.update(key for r in recipes.values() for key in r["parts"])
    listed = {}
    for key in sorted(used):
        row = items.get(key, {})
        listed[key] = {
            "name": row.get("name") or key, "icon": row.get("icon") or key,
            "tier": _stars(row) if "rarity" in row else 0,
            "price": steps.prices.get(key, gains.get(key, 0) * steps.prices[EXP]),
        }
    return {"steps": steps.steps, "items": listed, "recipes": recipes, "gains": gains}


def build_costs(load: Load) -> dict[str, Any]:
    """各样练到哪里一共折合多少理智，和每一步的材料。

    level 每个精英阶段一条，从 1 级数起。materials 里各条线的数字是 steps 下标，技能从 1 级数起，
    精英化、专精、模组从 0 数起。靠集成战略里的任务练的干员不用材料，只收名字。
    """
    const, patch, items = load("gamedata_const"), load("char_patch_table"), load("item_table")
    building = load("building_data")
    steps = Steps(_prices(building, load("stage_table"), const["completeGainBonus"], items))
    levels = [[steps.add({EXP: exp, GOLD: gold}) for exp, gold in zip(*line) if exp > 0]
              for line in zip(const["characterExpMap"], const["characterUpgradeCostMap"])]
    forms = {form: info["default"] for info in patch["infos"].values()
             for form in info["tmplIds"] if form != info["default"]}
    rows = {key: row for key, row in load("character_table").items()
            if key.startswith("char_") and not row["isNotObtainable"]}
    operators = {
        key: _operator(row, const["evolveGoldCost"][_stars(row) - 1], steps, forms.get(key, ""))
        for key, row in (rows | patch["patchChars"]).items() if not row.get("spTargetId")
    }
    modules = {key: [steps.add(_counts(cost[n])) for n in sorted(cost, key=int)]
               for key, cost in load("uniequip_table").items() if cost}
    extras = sorted({key for step in steps.steps for key in step} - steps.prices.keys())
    materials = _materials(steps, items, building)
    return {
        "caps": const["maxLevel"],
        "free": [row["name"] for row in rows.values() if row["spTargetId"]],
        "supplements": {key: materials["items"][key]["name"] for key in extras},
        "level": [steps.curve(line) for line in levels],
        "operators": {key: _curves(op, steps) for key, op in operators.items()},
        "modules": {key: {
            "cost": steps.curve(line),
            "supplements": [[steps.steps[n].get(item, 0) for item in extras] for n in line],
        } for key, line in modules.items()},
        "materials": materials | {"level": levels, "operators": operators, "modules": modules},
    }
