"""明日方舟养成材料的缺口、背包抵扣和单独练一位时能合出的数量。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from math import ceil

from plugins.ark_tables import BLUE, CATALYST, EXP, GOLD, MODULE_BLOCK
from plugins.skland.schemas.ark_training import ArkBackpack

BOOKS = ("3301", "3302", "3303")
STRIP, DEVICE = "mod_update_token_1", "mod_update_token_2"
NEAR_ITEMS = 8


def chip(key: str) -> bool:
    return key.startswith("32")


def elite(key: str) -> bool:
    return key.startswith(("30", "31")) and len(key) == 5


@dataclass(frozen=True, slots=True)
class Balance:
    """还缺的整件数量和各自分到的原价，经验只在显示时取整。"""

    short: Counter[str]
    worth: dict[str, float]

    @property
    def left(self) -> float:
        return sum(self.worth.values())

    def ordered(self) -> list[str]:
        return sorted(self.short, key=lambda k: (-self.worth.get(k, 0), k))


class Workshop:
    """一张图共用的公式、物价和库存，合计和每位干员各从同一份库存开始扣。"""

    def __init__(self, table: dict, bag: ArkBackpack | None) -> None:
        self.items = table["items"]
        # 芯片三换二是同级互换，正反两条会成环。
        self.recipes = {k: r for k, r in table["recipes"].items() if r["kind"] != "F_ASC" and r["makes"] > 0}
        gains = table["gains"]
        self.record = max(gains, key=gains.get) if gains else EXP
        self.unit = gains.get(self.record, 1)
        self.common = (GOLD, self.record, MODULE_BLOCK)
        self.fixed = (*self.common, BOOKS[-1], STRIP, DEVICE)
        self.with_bag = bag is not None
        counts = bag.counts() if bag else Counter()
        self.stock = Counter({k: n for k, n in counts.items() if k in self.items and k not in gains})
        self.stock[EXP] = sum(counts[k] * gain for k, gain in gains.items())
        # 助剂和钱也可能是配方的成本，等所有成品拆完才扣。
        self.order = sorted(self.items, key=lambda k: (k in (CATALYST, GOLD), -self.tier(k)))

    def tier(self, key: str) -> int:
        return self.items[key]["tier"]

    def price(self, key: str) -> float:
        return self.items[key]["price"]

    def pieces(self, raw: Mapping[str, int]) -> Counter[str]:
        counts = Counter(raw)
        if exp := counts.pop(EXP, 0):
            counts[self.record] += -(-exp // self.unit)
        return +counts

    def _expand(self, key: str) -> dict | None:
        row = self.recipes.get(key)
        if row and (row["kind"] in ("CHIP", "F_SKILL") or self.tier(key) > BLUE):
            return row
        return None

    def deduct(self, raw: Mapping[str, int], *, empty: bool = False) -> Balance:
        """从高到低先扣成品，再把缺的拆给下一层；原价跟着分摊，避免把副产物的估价差当成缺口。"""
        have = Counter() if empty else self.stock.copy()
        need, short = Counter(raw), Counter()
        worth = {k: n * self.price(k) for k, n in raw.items()}
        for key in self.order:
            count = need[key]
            if not count:
                continue
            used = min(count, have[key])
            have[key] -= used
            left = count - used
            value = worth.pop(key, 0) * left / count
            if not left:
                continue
            if not (recipe := self._expand(key)):
                short[key], worth[key] = left, value
                continue
            batches = -(-left // recipe["makes"])
            parts = {k: n * batches for k, n in recipe["parts"].items()}
            if recipe["gold"]:
                parts[GOLD] = recipe["gold"] * batches
            need.update(parts)
            cost = sum(n * self.price(k) for k, n in parts.items())
            if cost:
                for k, n in parts.items():
                    worth[k] = worth.get(k, 0) + value * n * self.price(k) / cost
        self._blue(short, have, worth)
        self._books(short, worth)
        if EXP in worth:
            worth[self.record] = worth.pop(EXP)
        return Balance(self.pieces(short), {k: v for k, v in worth.items() if v})

    def _blue(self, short: Counter[str], have: Counter[str], worth: dict[str, float]) -> None:
        """先用白料补直接缺的绿料，剩下的绿白只抵能合出的整份蓝料，缺的零头合并向上取整。"""
        for blue, recipe in self.recipes.items():
            if recipe["kind"] != "F_EVOLVE" or self.tier(blue) != BLUE or len(recipe["parts"]) != 1:
                continue
            (green, per), = recipe["parts"].items()
            lower = self.recipes.get(green)
            if not lower or len(lower["parts"]) != 1:
                continue
            (white, ratio), = lower["parts"].items()
            direct, high = short.pop(green, 0), short[blue]
            made = min(direct, have[white] // ratio)
            have[white] -= made * ratio
            up = min(high, (have[green] + have[white] // ratio) // per)
            # 上面那一遍只收了紫、金的合成费，绿、白往上合的在这里收。
            fee = up * recipe["gold"] + (made + max(up * per - have[green], 0)) * lower["gold"]
            owed, have[GOLD] = max(fee - have[GOLD], 0), max(have[GOLD] - fee, 0)
            short[GOLD] += owed
            worth[GOLD] = worth.get(GOLD, 0) + owed * self.price(GOLD)
            rest = (direct - made) * ratio + short.pop(white, 0)
            short[blue] = high - up + ceil(rest / (per * ratio))
            worth[blue] = (worth.get(blue, 0) * (high - up) / max(high, 1)
                           + worth.pop(green, 0) * (direct - made) / max(direct, 1) + worth.pop(white, 0))

    def _books(self, short: Counter[str], worth: dict[str, float]) -> None:
        """各卷先逐级抵扣，余量合并为最高卷，只取整一次。"""
        units = {BOOKS[0]: 1}
        for low, high in zip(BOOKS, BOOKS[1:]):
            recipe = self.recipes.get(high)
            if not recipe or low not in recipe["parts"]:
                return
            units[high] = units[low] * recipe["parts"][low] / recipe["makes"]
        count = sum(short.pop(k, 0) * unit for k, unit in units.items())
        if count:
            short[BOOKS[-1]] = ceil(count / units[BOOKS[-1]])
            worth[BOOKS[-1]] = sum(worth.pop(k, 0) for k in BOOKS)

    def _make(self, key: str, spare: Counter[str]) -> bool:
        """试合一批，失败时由调用者丢弃这次试算，避免占掉别的配方能用的材料。"""
        if not (recipe := self.recipes.get(key)):
            return False
        for part, n in recipe["parts"].items():
            if spare[part] < n and (part not in self.recipes or self.tier(part) >= self.tier(key)):
                return False
            while spare[part] < n:
                if not self._make(part, spare):
                    return False
            spare[part] -= n
        spare[key] += recipe["makes"]
        return True

    def split(self, items: Counter[str]) -> dict[str, tuple[int, int]]:
        """直接要的优先留出，余料先合高阶、同阶先合总价高的；合成费单独列在缺口。"""
        have = self.stock.copy()
        have[self.record] = have.pop(EXP, 0) // self.unit
        spare = have - items
        result = {}
        for key in sorted(items, key=lambda k: (-self.tier(k), -self.price(k) * items[k], k)):
            missing = max(items[key] - have[key], 0)
            while spare[key] < missing and self._make(key, trial := spare.copy()):
                spare = trial
            made = min(missing, spare[key])
            spare[key] -= made
            result[key] = have[key], made
        return result


@dataclass(frozen=True)
class Need:
    """一份需求，原始用量用于计价，展示数量和抵扣结果按需计算。"""

    raw: Counter[str]
    shop: Workshop

    @cached_property
    def items(self) -> Counter[str]:
        return self.shop.pieces(self.raw)

    @cached_property
    def sanity(self) -> float:
        return sum(n * self.shop.price(k) for k, n in self.raw.items())

    @cached_property
    def balance(self) -> Balance:
        return self.shop.deduct(self.raw)

    @cached_property
    def have(self) -> dict[str, tuple[int, int]]:
        have, record = self.shop.split(self.items), self.shop.record
        if self.raw[EXP] and not self.balance.short[record]:  # 要的份数往上取整，有的往下，经验够了也会少写一份
            have[record] = max(have[record][0], self.items[record]), 0
        return have

    def ready(self, key: str) -> bool:
        return self.shop.with_bag and sum(self.have[key]) >= self.items[key]

    @cached_property
    def only_fee(self) -> bool:
        """材料样样都够，只差合成要的龙门币。"""
        return bool(self.balance.short) and all(map(self.ready, self.items))

    def doubled(self) -> bool:
        return any(map(chip, self.balance.short)) and any(
            self.shop.recipes.get(k, {}).get("kind") == "CHIP" for k in self.items)

    def _value(self, key: str) -> float:
        if key == self.shop.record:
            return self.shop.price(EXP) * self.raw[EXP]
        return self.shop.price(key) * self.items[key]

    def ordered(self) -> list[str]:
        def order(key: str) -> tuple[int, float, str]:
            return -self.shop.tier(key), -self._value(key), key

        main = sorted((k for k in self.items if elite(k) and self.shop.tier(k) >= BLUE), key=order)
        last = (MODULE_BLOCK, STRIP, DEVICE, BOOKS[-1], self.shop.record, GOLD)
        shown = main + [k for k in last if k in self.items]
        rest = self.items.keys() - set(shown)
        return shown + sorted(rest, key=lambda k: (not chip(k), k not in BOOKS, order(k)))

    def brief(self) -> list[str]:
        """整页只列最贵的几样，增补条、增补仪没有单价也保留。"""
        order = self.ordered()
        if len(order) <= NEAR_ITEMS:
            return order
        kept = sorted(order, key=lambda k: (k not in (STRIP, DEVICE), -self._value(k)))[:NEAR_ITEMS - 1]
        return [k for k in order if k in kept]
