"""一位干员的养成材料折合多少理智：练到现在的，和离练满还差的。价钱在 plugins/endfield_wiki/costs.py。

是材料按刷本算的价钱，不是真花掉的理智：白送的也在内，名片上看不出来。基质看蚀刻到几级，按平均要喂几个算，
掉下来就带着的等级也照价算。装备和刷不到的存续的痕迹没有价钱，不算。
"""

from __future__ import annotations

from collections.abc import Container, Iterable, Sequence
from dataclasses import dataclass

from plugins.skland.schemas.ef_training import TrainedOperator

KINDS = ("技能", "武器", "基质", "等级", "突破", "天赋")


@dataclass(frozen=True, slots=True)
class Worth:
    """各样折合多少理智，照 KINDS 的先后。"""

    spent: tuple[float, ...]
    left: tuple[float, ...]


def _at(steps: Sequence[float], level: int) -> float:
    """练到这一级一共多少；没练的是 0 级，比表里更高的当作练满。"""
    return steps[min(max(level, 1), len(steps)) - 1]


def _talents(nodes: Iterable[str], costs: dict[str, float]) -> float:
    """点亮这些天赋一共多少。编号去掉末尾的级数是同一条线，价钱是累计的，一条线只看最贵的那个。"""
    lines: dict[str, float] = {}
    for node in nodes:
        line = node.rsplit("_", 1)[0]
        lines[line] = max(lines.get(line, 0.0), costs.get(node, 0.0))
    return sum(lines.values())


def _lines(costs: list[list[float]], count: int) -> list[list[float]]:
    """武器用得上的那几个词条；两个技能的低星武器没有中间那个。"""
    return [costs[0], costs[-1]] if count == 2 else costs


def worth(char: TrainedOperator, costs: dict, etched: Sequence[int], highest: tuple[int, int], flawless: Container[str]) -> Worth:
    """etched 是基质对得上武器的几个词条各几级，对不上的是 0；highest 是干员和这把武器的满级，flawless 是能蚀刻的基质的编号。"""
    data, talent, weapon = char.charData, char.talent, char.weapon
    etching = _lines(costs["etching"], len(etched))
    etchable = weapon.gem is not None and weapon.gem.gemData.templateId in flawless  # 别的掉下来是几级就是几级
    spent = (
        sum(_at(costs["skill"], skill.level) for skill in char.userSkills.values()),
        _at(costs["weapon"], weapon.level) + _at(costs["weapon_break"], weapon.breakthroughLevel + 1),
        sum(map(_at, etching, etched)) if etchable else 0.0,
        _at(costs["level"], char.level),
        costs["break"].get(talent.latestBreakNode, 0.0),
        _talents((*talent.attrNodes, *talent.latestPassiveSkillNodes), costs["talents"]),
    )
    full = (
        len(data.skills) * costs["skill"][-1],
        _at(costs["weapon"], highest[1]) + costs["weapon_break"][-1],
        sum(steps[-1] for steps in etching),
        _at(costs["level"], highest[0]),
        max(costs["break"].values()),
        _talents((node.id for node in (*data.abilityTalents, *data.combatTalents)), costs["talents"]),
    )
    return Worth(spent, tuple(max(most - done, 0.0) for done, most in zip(spent, full, strict=True)))
