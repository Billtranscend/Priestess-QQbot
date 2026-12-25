"""/mrfz开盒 养成统计 的数字：一位干员练到哪了，整个账号练了多少。

一位干员看四样，每样是 0 到 1：等级（精英化以前的也算在内）、技能等级、专精、模组。没有专精、没有模组的干员，那一样不算。
专精看练得最好的两个技能，模组看练得最好的一个：群友练好的六星大多这样，三个技能都专三的不到三成。
一样都没有的（一二星没有技能，三星没有专精和模组）不算那一样，不当成没练。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from plugins.radar import average

from .roster import OperatorCard

LEVELS = {1: (30,), 2: (30,), 3: (40, 55), 4: (45, 60, 70), 5: (50, 70, 80), 6: (50, 80, 90)}  # 星级 → 每个精英阶段的等级上限
ELITE = 2
MAX_SKILL = 7
MASTERY = 3
MODULE = 3
TRUST = 200
POTENTIAL = 5  # 从 0 算起
MAIN = 12  # 一队
MASTERED_SKILLS = 2  # 专精看练得最好的几个技能
CLOSEST = 12  # 列出几位还没练满的
WORTH = 0.4  # 练到这么多才列出还差什么：刚开始练的样样都差，说不出重点


@dataclass(frozen=True, slots=True)
class Training:
    card: OperatorCard
    stars: int
    level: float
    skill: float | None
    mastery: float | None
    module: float | None
    trust: float
    mastered: int  # 专精三的技能有几个
    masterable: int  # 能专精的技能有几个
    raised: int  # 三级的模组有几个
    modules: int  # 一共有几个模组
    missing: tuple[str, ...]  # 离练满还差什么

    @property
    def total(self) -> float:
        return average((self.level, self.skill, self.mastery, self.module))

    @property
    def elite(self) -> bool:
        return self.card.character.evolvePhase == ELITE

    @property
    def promotable(self) -> bool:
        """三星和以下的没有精英二。"""
        return len(LEVELS[self.stars]) > ELITE


def _ordinary(type_icon: str) -> bool:
    """普通的模组，图标是 xxx-x、-y、-d。干员证章和只在集成战略这类模式里起作用的特限证章不算。"""
    return type_icon.casefold().endswith(("-x", "-y", "-d"))


def _train(card: OperatorCard) -> Training:
    character, stars = card.character, card.entry.rarity + 1
    caps, phase = LEVELS[stars], character.evolvePhase
    masteries = sorted(card.masteries, reverse=True) if stars >= 4 else []
    best = masteries[:MASTERED_SKILLS]
    raised = [module.level for module in card.modules if _ordinary(module.type_icon)]
    modules = max(len(raised), sum(_ordinary(module.type_icon) for module in card.entry.modules))
    module = max(raised, default=0)
    level = (sum(caps[:phase]) + character.level) / sum(caps)
    skill = character.mainSkillLvl / MAX_SKILL if character.skills else None
    missing = (
        f"精英{phase} {character.level}/{caps[phase]}" if level < 1 else "",
        f"技能 {character.mainSkillLvl}/{MAX_SKILL}" if skill is not None and skill < 1 else "",
        f"专三 {best.count(MASTERY)}/{len(best)}" if best and min(best) < MASTERY else "",
        f"模组 {module}/{MODULE}" if modules and module < MODULE else "",
    )
    return Training(
        card, stars, level=level, skill=skill,
        mastery=sum(best) / (MASTERY * len(best)) if best else None,
        module=module / MODULE if modules else None,
        trust=min(character.favorPercent / TRUST, 1.0), mastered=masteries.count(MASTERY), masterable=len(masteries),
        raised=raised.count(MODULE), modules=modules, missing=tuple(filter(None, missing)),
    )


def rank(cards: Iterable[OperatorCard]) -> list[Training]:
    """成员拥有的干员，六星在前，练得好的在前。"""
    trained = (_train(card) for card in cards if card.character)
    return sorted(trained, key=lambda one: (one.stars == 6, one.total, one.mastered, one.trust), reverse=True)


def main_team(trained: list[Training]) -> list[Training]:
    """一队：精英化高的先来，一样的照 rank 的先后。三星和以下的没有专精和模组，早早就满了，不算进来。"""
    team = [one for one in trained if one.promotable]
    return sorted(team, key=lambda one: one.card.character.evolvePhase, reverse=True)[:MAIN]


def closest(trained: list[Training]) -> list[Training]:
    """最接近练满、还没练满的几位六星。"""
    return [one for one in trained if one.stars == 6 and one.total >= WORTH and one.missing][:CLOSEST]


def _counted(trained: list[Training]) -> list[tuple[str, int, int]]:
    """这些干员里各样练成了几个、最多几个。"""
    return [
        ("精英二", sum(one.elite for one in trained), sum(one.promotable for one in trained)),
        ("满级", sum(one.level >= 1 for one in trained), len(trained)),
        ("专三技能", sum(one.mastered for one in trained), sum(one.masterable for one in trained)),
        ("三级模组", sum(one.raised for one in trained), sum(one.modules for one in trained)),
    ]


def tally(trained: list[Training]) -> list[tuple[str, int, int]]:
    """图上的总数：名字、有几个、最多几个。"""
    six, skilled = [one for one in trained if one.stars == 6], [one for one in trained if one.masterable]
    potentials = [one.card.character.potentialRank for one in trained if one.card.entry.has_potential]
    return [
        *_counted(trained),
        ("技能全专三", sum(one.mastered == one.masterable for one in skilled), len(skilled)),
        ("满信赖", sum(one.trust >= 1 for one in trained), len(trained)),
        ("满潜能", sum(rank >= POTENTIAL for rank in potentials), len(potentials)),
        ("练满的六星", sum(not one.missing for one in six), len(six)),
    ]


def table(trained: list[Training]) -> dict[int, list[tuple[str, int, int]]]:
    """六星到四星各一行，每一列和总数里的一样：名字、有几个、最多几个。"""
    return {stars: _counted([one for one in trained if one.stars == stars]) for stars in (6, 5, 4)}
