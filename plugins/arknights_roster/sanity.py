"""一位干员的养成材料折合多少理智：练到现在的，和离练满还差的。价钱在 plugins/arknights_wiki/costs.py。

是材料按刷常驻关卡算的价钱，不是真花掉的理智：基建产的、活动送的也在内，名片上看不出来。
数据增补条和增补仪没有哪一关给，没有价钱，只数还差几个。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass

from plugins.skland.schemas.ark_card import Character

KINDS = ("专精", "模组", "等级", "精英化", "技能")
MASTERY, MODULE, LEVEL, ELITE, SKILL = KINDS
SUPPLEMENTS = {"mod_update_token_1": "数据增补条", "mod_update_token_2": "数据增补仪"}  # 旧索引没有材料名


def total(steps: Iterable[Mapping[str, int]]) -> Counter[str]:
    counts = Counter()
    for step in steps:
        counts.update(step)
    return +counts


@dataclass(frozen=True, slots=True)
class Block:
    """一级级练的同一个技能、模组或共用项目，保留没选中的供单人页列出。"""

    kind: str
    key: str
    now: int
    steps: tuple[tuple[int, dict[str, int]], ...]
    counted: bool

    def cumulative(self) -> Iterator[tuple[int, Counter[str], Counter[str]]]:
        """展示单步用量，判断够不够却要连前面的步骤一起算。"""
        upto = Counter()
        for number, counts in self.steps:
            upto.update(counts)
            yield number, Counter(counts), upto.copy()

    @property
    def needed(self) -> Counter[str]:
        return total(step for _, step in self.steps)


@dataclass(frozen=True, slots=True)
class Worth:
    """各样折合多少理智，照 KINDS 的先后。

    升变的形态和本人共用等级、精英化和技能等级，只在本人那里算；alone 是只看他一位时一共还差多少，共用的也算上。
    supplements 是离练满还差的几个增补条、增补仪。
    """

    spent: tuple[float, ...]
    left: tuple[float, ...]
    alone: float
    supplements: tuple[int, ...]
    blocks: tuple[Block, ...] = ()
    shared_elsewhere: bool = False

    def needed(self, *, alone: bool = False) -> Counter[str]:
        return total(block.needed for block in self.blocks if block.counted
                     and (alone or not self.shared_elsewhere or block.kind in (MASTERY, MODULE)))

    def of(self, kind: str) -> list[Block]:
        return [block for block in self.blocks if block.kind == kind]


def _at(steps: Sequence[float], done: int) -> float:
    """走完前 done 步一共多少；没有这一样的是 0，比表里更多的当作走完了。"""
    return steps[min(max(done, 0), len(steps) - 1)] if steps else 0.0


def _levels(costs: dict, caps: Sequence[int], phase: int, level: int) -> float:
    """练到精英 phase、level 级一共多少：前面几个阶段都是满级才升上来的。"""
    before = sum(_at(costs["level"][n], caps[n] - 1) for n in range(phase))
    return before + _at(costs["level"][phase], level - 1)


def _closest(tracks: Mapping[str, Sequence[float]], done: Mapping[str, int], count: int) -> dict[str, float]:
    """要练满其中 count 条时挑哪几条，各还差多少：练得最高的先算，一样高的挑最省的。"""
    left = {name: steps[-1] - _at(steps, done.get(name, 0)) for name, steps in tracks.items()}
    return dict(sorted(left.items(), key=lambda one: (-done.get(one[0], 0), one[1]))[:count])


def _blocks(
    char: Character, caps: Sequence[int], table: dict,
    masteries: dict[str, int], raised: dict[str, int], modules: Collection[str],
    skills: Collection[str], chosen: Collection[str],
) -> tuple[Block, ...]:
    """明细和累计理智复用同一次挑选，已解锁的技能和模组按编号对照。"""
    entry = table["operators"][char.charId]
    shared = table["operators"][entry["base"]] if entry["base"] else entry
    steps = table["steps"]

    def track(kind: str, key: str, now: int, line: list[int], counted: bool = True) -> Block:
        initial = 1 if kind == SKILL else 0
        start = max(now - initial, 0)
        rows = tuple((n, steps[i]) for n, i in enumerate(line[start:], start + initial + 1))
        return Block(kind, key, now, rows, counted)

    blocks = [track(MASTERY, k, masteries.get(k, 0), line, k in skills) for k, line in entry["mastery"].items()]
    blocks.extend(track(MODULE, k, raised.get(k, 0), table["modules"][k], k in chosen) for k in modules)
    phase = char.evolvePhase
    for block in (track(ELITE, "", phase, shared["elite"]), track(SKILL, "", char.mainSkillLvl, shared["skill"])):
        if block.steps:
            blocks.append(block)
    # 每次精英化后从一级开始，经验合并以后才能折成整张作战记录。
    levels = Counter()
    for p in range(phase, len(caps)):
        start = max(char.level - 1, 0) if p == phase else 0
        for i in table["level"][p][start:caps[p] - 1]:
            levels.update(steps[i])
    if levels:
        blocks.append(Block(LEVEL, "", char.level, ((caps[-1], dict(levels)),), True))
    return tuple(blocks)


def worth(
    char: Character, stars: int, modules: Collection[str], mastered: int, costs: dict, *,
    count_form: bool = False, special: Collection[str] = (),
) -> Worth | None:
    """modules 是他的普通模组，练满要其中一个三级；mastered 是练满要几个技能专三。

    不用材料练的（电弧、机械师）和资料库还没收录的新干员是 None。
    """
    if (entry := costs.get("operators", {}).get(char.charId)) is None or stars > len(costs["caps"]):
        return None
    shared = costs["operators"][entry["base"]] if entry["base"] else entry
    caps, phase = costs["caps"][stars - 1], char.evolvePhase
    top = len(caps) - 1
    if phase > top:
        return None
    masteries = {skill.id: skill.specializeLevel for skill in char.skills}
    raised = {equip.id: equip.level for equip in char.equip if not equip.locked}
    listed = {module: costs["modules"][module] for module in modules if module in costs["modules"]}
    left_masteries = _closest(entry["mastery"], masteries, mastered)
    left_module = _closest({module: one["cost"] for module, one in listed.items()}, raised, 1)
    needed = [step for module in left_module for step in listed[module]["supplements"][raised.get(module, 0):]]
    kinds = costs.get("supplements", SUPPLEMENTS)
    counts = {key: sum(step[n] for step in needed) for n, key in enumerate(kinds)}
    progress = {"skill": char.mainSkillLvl - 1, "elite": phase}
    for key, step, item, count in shared.get("extra", ()):
        if key in progress and step > progress[key]:
            counts[item] += count
    for key, step, item, count in entry.get("extra", ()):
        if key in left_masteries and step > masteries.get(key, 0):
            counts[item] += count
    body = (_levels(costs, caps, phase, char.level), _at(shared["elite"], phase), _at(shared["skill"], char.mainSkillLvl - 1))
    full = (_levels(costs, caps, top, caps[top]), _at(shared["elite"], top), _at(shared["skill"], len(shared["skill"])))
    spent = (
        sum(_at(entry["mastery"].get(name, ()), done) for name, done in masteries.items()),
        sum(_at(costs["modules"][module]["cost"], done) for module, done in raised.items() if module in costs["modules"]),
        *body,
    )
    left = (sum(left_masteries.values()), sum(left_module.values()), *(max(most - done, 0.0) for done, most in zip(body, full, strict=True)))
    shared_elsewhere = bool(entry["base"]) and not count_form
    own = (1, 1, 0, 0, 0) if shared_elsewhere else (1,) * len(KINDS)
    blocks = ()
    if table := costs.get("materials"):
        # 特限模组只列明细，不能参加普通模组的挑选。
        tracks = [*listed, *(k for k in special if k in table["modules"])]
        blocks = _blocks(char, caps, table, masteries, raised, tracks, left_masteries, left_module)
    return Worth(
        tuple(value * once for value, once in zip(spent, own, strict=True)), tuple(value * once for value, once in zip(left, own, strict=True)),
        alone=sum(left), supplements=tuple(counts.values()), blocks=blocks, shared_elsewhere=shared_elsewhere,
    )
