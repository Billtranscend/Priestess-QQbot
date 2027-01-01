"""一位干员的养成材料折合多少理智：练到现在的，和离练满还差的。价钱在 plugins/endfield_wiki/costs.py。

是材料按刷本算的价钱，不是真花掉的理智：白送的也在内，名片上看不出来。基质看蚀刻到几级，按平均要喂几个算，
掉下来就带着的等级也照价算。装备和刷不到的存续的痕迹没有价钱，不算。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Container, Iterable, Sequence
from dataclasses import dataclass

from plugins.endfield_wiki.facts import Limits
from plugins.skland.schemas.ef_training import Backpack, NamedSkill, TrainedOperator

KINDS = ("技能", "武器", "基质", "等级", "突破", "天赋")
LEVEL = "干员等级"
PROMOTION = "突破"
TALENTS = "天赋"
WEAPON = "武器等级"


@dataclass(frozen=True, slots=True)
class SkillCost:
    skill: NamedSkill
    level: int | None
    steps: dict[int, Counter[str]]  # 目标等级 → 材料，普通升级合到专精前一级
    needed: Counter[str]
    cost: float


@dataclass(frozen=True, slots=True)
class Upgrade:
    name: str
    progress: tuple[int, int]
    needed: Counter[str]
    cost: float


@dataclass(frozen=True, slots=True)
class Worth:
    """各样折合多少理智，照 KINDS 的先后。"""

    spent: tuple[float, ...]
    left: tuple[float, ...]
    needed: Counter[str] | None  # 经验按点数；旧索引没有明细，新干员、新武器还查不到
    skills: tuple[SkillCost, ...] = ()
    other: tuple[Upgrade, ...] = ()


def _at(steps: Sequence[float], level: int) -> float:
    """练到这一级一共多少；没练的是 0 级，比表里更高的当作练满。"""
    return steps[min(max(level, 1), len(steps)) - 1]


def _talents(nodes: Iterable[str], costs: dict[str, float]) -> list[str]:
    """节点的花费是累计的，同一条线只算最后一个。"""
    lines: dict[str, str] = {}
    for node in nodes:
        line = node.rsplit("_", 1)[0]
        if node in costs and (line not in lines or costs[node] > costs[lines[line]]):
            lines[line] = node
    return list(lines.values())


def _cost(table: dict, counts: Counter[str]) -> float:
    return sum(table["items"][key]["price"] * number for key, number in counts.items())


def _upgrade(table: dict, name: str, progress: tuple[int, int], counts: Counter[str]) -> Upgrade:
    needed = +counts
    return Upgrade(name, progress, needed, _cost(table, needed))


def _skill_cost(char: TrainedOperator, skill: NamedSkill, table: dict, most: Limits) -> SkillCost:
    held = char.userSkills.get(skill.id)
    level = held.level if held and held.level > 0 else None
    # 名片没给等级时保留未知标记，用量从第一个可升级的步骤算起。
    start = level or 1
    line = table["skill"].get(skill.id, [])
    steps: dict[int, Counter[str]] = {}
    for target, step in enumerate(line[start - 1:most.skill - 1], start + 1):
        group = max(target, most.mastery_from - 1)
        steps.setdefault(group, Counter()).update(table["steps"][step])
    needed = sum(steps.values(), Counter())
    return SkillCost(skill, level, steps, needed, _cost(table, needed))


def _promotion(char: TrainedOperator, table: dict) -> Upgrade:
    # 索引按突破、装备适配交替的顺序写入。名片只给这条线最后点亮的节点，材料是累计值。
    nodes = table["break"].get(char.charData.id, {})
    latest = char.talent.latestBreakNode
    done = list(nodes).index(latest) + 1 if latest in nodes else 0
    needed = Counter()
    if nodes:
        needed.update(table["steps"][next(reversed(nodes.values()))])
        if done:
            needed.subtract(table["steps"][nodes[latest]])
    return _upgrade(table, PROMOTION, (done, len(nodes)), needed)


def _needed(
    char: TrainedOperator, table: dict, highest: tuple[int, int], lit: list[str], talents: list[str],
    talent_progress: tuple[int, int], most: Limits,
) -> tuple[Counter[str], tuple[SkillCost, ...], tuple[Upgrade, ...]]:
    """按名片里的编号查分项，总量只加这些分项，经验保留点数。"""
    weapon, steps = char.weapon, table["steps"]

    def levels(line: list[int], current: int, top: int) -> Counter[str]:
        counts = Counter()
        for step in line[max(current - 1, 0):top - 1]:
            counts.update(steps[step])
        return counts

    level = levels(table["level"], char.level, highest[0])
    gear = levels(table["weapon"], weapon.level, highest[1])
    for step in table["weapon_break"].get(weapon.weaponData.id, [])[weapon.breakthroughLevel:]:
        gear.update(steps[step])
    remaining = Counter()
    for node in talents:
        remaining.update(steps[table["talents"][node]])
    for node in lit:
        remaining.subtract(steps[table["talents"][node]])
    skills = tuple(_skill_cost(char, skill, table, most) for skill in char.charData.skills)
    other = (
        _upgrade(table, LEVEL, (char.level, highest[0]), level), _promotion(char, table),
        _upgrade(table, TALENTS, talent_progress, remaining),
        _upgrade(table, WEAPON, (weapon.level, highest[1]), gear),
    )
    total = sum((part.needed for part in (*skills, *other)), Counter())
    return total, skills, other


def _listed(char: TrainedOperator, table: dict) -> bool:
    """名片比资料库先认识新干员和新武器；有一样查不到用量，就不能把它当作不用材料。"""
    return (char.charData.id in table["break"] and char.weapon.weaponData.id in table["weapon_break"]
            and all(skill.id in table["skill"] for skill in char.charData.skills))


def _lines(costs: list[list[float]], count: int) -> list[list[float]]:
    """武器用得上的那几个词条；两个技能的低星武器没有中间那个。"""
    return [costs[0], costs[-1]] if count == 2 else costs


def worth(
    char: TrainedOperator, costs: dict, etched: Sequence[int], highest: tuple[int, int], flawless: Container[str],
    talent_progress: tuple[int, int], most: Limits,
) -> Worth:
    """etched 是基质对得上武器的几个词条各几级，对不上的是 0；highest 是干员和这把武器的满级，flawless 是能蚀刻的基质的编号。"""
    data, talent, weapon = char.charData, char.talent, char.weapon
    etching = _lines(costs["etching"], len(etched))
    etchable = weapon.gem is not None and weapon.gem.gemData.templateId in flawless  # 别的掉下来是几级就是几级
    lit = _talents((*talent.attrNodes, *talent.latestPassiveSkillNodes), costs["talents"])
    talents = _talents((node.id for node in (*data.abilityTalents, *data.combatTalents)), costs["talents"])
    spent = (
        sum(_at(costs["skill"], held.level) for skill in data.skills if (held := char.userSkills.get(skill.id))),
        _at(costs["weapon"], weapon.level) + _at(costs["weapon_break"], weapon.breakthroughLevel + 1),
        sum(map(_at, etching, etched)) if etchable else 0.0,
        _at(costs["level"], char.level),
        costs["break"].get(talent.latestBreakNode, 0.0),
        sum(costs["talents"][node] for node in lit),
    )
    essence = sum(steps[-1] for steps in etching)
    if (table := costs.get("materials")) and _listed(char, table):
        needed, skills, other = _needed(char, table, highest, lit, talents, talent_progress, most)
        level, promotion, talent_cost, weapon_cost = other
        left = (
            sum(skill.cost for skill in skills), weapon_cost.cost, max(essence - spent[2], 0.0),
            level.cost, promotion.cost, talent_cost.cost,
        )
        return Worth(spent, left, needed, skills, other)

    full = (
        len(data.skills) * costs["skill"][-1],
        _at(costs["weapon"], highest[1]) + costs["weapon_break"][-1],
        essence,
        _at(costs["level"], highest[0]),
        max(costs["break"].values()),
        sum(costs["talents"][node] for node in talents),
    )
    left = tuple(max(top - done, 0.0) for done, top in zip(spent, full, strict=True))
    return Worth(spent, left, None)


@dataclass(frozen=True, slots=True)
class Material:
    key: str
    name: str
    icon: str
    price: float
    unit: int
    need: int
    have: int

    @property
    def short(self) -> int:
        return max(self.need - self.have, 0)

    def pieces(self, number: int) -> int:
        """不足一份的经验也要再拿一份，折理智和判断够不够仍按点数。"""
        return -(-number // self.unit)

    @property
    def held(self) -> int:
        """背包里有几份。零散的经验凑够了，不能写得比需要的份数少。"""
        return max(self.have // self.unit, 0 if self.short else self.pieces(self.need))


@dataclass(frozen=True, slots=True)
class Chest:
    name: str
    icon: str
    count: int
    each: int
    icons: list[str]
    worth: float


@dataclass(frozen=True, slots=True)
class Supplies:
    with_bag: bool
    items: list[Material]  # 按每件的单价排，单人用
    missing: list[Material]  # 按缺口的总价排，全队用
    chests: list[Chest]
    covered: float
    boxed: float

    @property
    def saved(self) -> float:
        return self.covered + self.boxed


def _stock(numbers: dict[str, tuple[str, int]], bag: Backpack) -> Counter[str]:
    held = Counter()
    for number, count in bag.itemCount.items():
        if number in numbers:
            kind, gain = numbers[number]
            held[kind] += count * gain
    return held


def _open(choices: dict[str, int], count: int, short: dict[str, int], items: dict) -> float:
    """每箱只能选一种。先补整箱，再补零头，不能把同一箱分给两种材料。"""
    worth = 0.0
    for partial in (False, True):
        for key in sorted(choices, key=lambda key: -short.get(key, 0)):
            left, each = short.get(key, 0), choices[key]
            if not left or not count:
                continue
            used = min(count, 1 if partial else left // each)
            given = min(left, used * each)
            short[key] = left - given
            count -= used
            worth += given * items[key]["price"]
    return worth


def _chests(table: dict, held: Counter[str], missing: list[Material]) -> list[Chest]:
    """先用可选种类少的箱子，选得到的都不缺就不列。只在估价时扣，材料栏和单人用量都不扣。"""
    items, chests = table["items"], []
    short = {item.key: item.short for item in missing}
    for key, choices in sorted(table["chests"].items(), key=lambda pair: len(pair[1])):
        if held[key] and short.keys() & choices:
            icons = [items[k]["icon"] for k in choices]
            worth = _open(choices, held[key], short, items)
            each = next(iter(choices.values()))
            chests.append(Chest(items[key]["name"], items[key]["icon"], held[key], each, icons, worth))
    return chests


def supplies(worths: Iterable[Worth], table: dict, bag: Backpack | None) -> Supplies:
    """只合计本次列出的干员。背包里的同一件材料在全队只能抵一次。"""
    need = Counter()
    for worth in worths:
        if worth.needed:
            need.update(worth.needed)
    held = _stock(table["numbers"], bag) if bag else Counter()
    items = [Material(key, **table["items"][key], need=count, have=held[key]) for key, count in need.items()]
    items.sort(key=lambda item: (-item.price * item.unit, item.key))
    missing = [item for item in items if item.short] if bag else []
    missing.sort(key=lambda item: (-item.price * item.short, -item.short, item.key))
    chests = _chests(table, held, missing)
    covered = sum(min(item.need, item.have) * item.price for item in items)
    return Supplies(bag is not None, items, missing, chests, covered, sum(chest.worth for chest in chests))
