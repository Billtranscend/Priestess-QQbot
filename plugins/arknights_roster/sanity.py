"""一位干员的养成材料折合多少理智：练到现在的，和离练满还差的。价钱在 plugins/arknights_wiki/costs.py。

是材料按刷常驻关卡算的价钱，不是真花掉的理智：基建产的、活动送的也在内，名片上看不出来。
数据增补条和增补仪没有哪一关给，没有价钱，只数还差几个。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from plugins.skland.schemas.ark_card import Character

KINDS = ("专精", "模组", "等级", "精英化", "技能")
SUPPLEMENTS = {"mod_update_token_1": "数据增补条", "mod_update_token_2": "数据增补仪"}  # 旧索引没有材料名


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


def worth(char: Character, stars: int, modules: Collection[str], mastered: int, costs: dict) -> Worth | None:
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
    own = (1, 1, 0, 0, 0) if entry["base"] else (1,) * len(KINDS)
    return Worth(
        tuple(value * once for value, once in zip(spent, own, strict=True)), tuple(value * once for value, once in zip(left, own, strict=True)),
        alone=sum(left), supplements=tuple(counts.values()),
    )
