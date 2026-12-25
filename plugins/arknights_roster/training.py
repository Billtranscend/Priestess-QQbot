"""/mrfz开盒 养成统计 的数字：一位干员练到哪了，整个账号练了多少。

一位干员看四样，每样是 0 到 1：等级（精英化以前的也算在内）、技能等级、专精、模组。没有专精、没有模组的干员，那一样不算。
专精看练得最好的两个技能，模组看练得最好的一个：群友练好的六星大多这样，三个技能都专三的不到三成。
一样都没有的（一二星没有技能，三星没有专精和模组）不算那一样，不当成没练。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from plugins.open_box import average

from .roster import OperatorCard
from .sanity import Worth, worth

LEVELS = {1: (30,), 2: (30,), 3: (40, 55), 4: (45, 60, 70), 5: (50, 70, 80), 6: (50, 80, 90)}  # 星级 → 每个精英阶段的等级上限
ELITE = 2
MAX_SKILL = 7
MASTERY = 3
MASTERIES = {1: "专一", 2: "专二"}
MODULE = 3
LIMITED = "（特限不算）"  # 开了特限模组、普通的还没满：不写明的话像是没读到
TRUST = 200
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
    worth: Worth | None  # 材料折合多少理智；资料库里没有价钱、他练起来不用材料时是 None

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
    """普通的模组，图标是 xxx-x、-y、-d。干员证章和只在集成战略这类模式里起作用的特限模组不算。"""
    return type_icon.casefold().endswith(("-x", "-y", "-d"))


def _train(card: OperatorCard, costs: dict | None) -> Training:
    character, stars = card.character, card.entry.rarity + 1
    caps, phase = LEVELS[stars], character.evolvePhase
    masteries = sorted(card.masteries, reverse=True) if stars >= 4 else []
    best = masteries[:MASTERED_SKILLS]
    raised = [module.level for module in card.modules if _ordinary(module.type_icon)]
    listed = [module.id for module in card.entry.modules if _ordinary(module.type_icon)]
    modules = max(len(raised), len(listed))
    module = max(raised, default=0)
    limited = "" if len(raised) == len(card.modules) else LIMITED
    level = (sum(caps[:phase]) + character.level) / sum(caps)
    skill = character.mainSkillLvl / MAX_SKILL if character.skills else None
    begun = "、".join(MASTERIES[done] for done in best if done in MASTERIES)
    missing = (
        f"精英{phase} {character.level}/{caps[phase]}" if level < 1 else "",
        f"技能 {character.mainSkillLvl}/{MAX_SKILL}" if skill is not None and skill < 1 else "",
        f"专三 {best.count(MASTERY)}/{len(best)}{f'（{begun}）' if begun else ''}" if best and min(best) < MASTERY else "",
        f"模组 {module}/{MODULE}{limited}" if modules and module < MODULE else "",
    )
    return Training(
        card, stars, level=level, skill=skill,
        mastery=sum(best) / (MASTERY * len(best)) if best else None,
        module=module / MODULE if modules else None,
        trust=min(character.favorPercent / TRUST, 1.0), mastered=masteries.count(MASTERY), masterable=len(masteries),
        raised=raised.count(MODULE), modules=modules, missing=tuple(filter(None, missing)),
        worth=worth(character, stars, listed, MASTERED_SKILLS, costs) if costs else None,
    )


def rank(cards: Iterable[OperatorCard]) -> list[Training]:
    """成员拥有的干员，六星在前，练得好的在前。"""
    from plugins.arknights_wiki import services as wiki  # 用到时再取：不依赖插件的加载顺序

    costs = (wiki.index() or {}).get("training_costs")
    trained = (_train(card, costs) for card in cards if card.character)
    return sorted(trained, key=lambda one: (one.stars == 6, one.total, one.mastered, one.trust), reverse=True)


def shown(trained: list[Training], filtered: bool) -> list[Training]:
    """图上画谁：没写筛选词时只画六星，一位六星都没有就都画。"""
    return trained if filtered else [one for one in trained if one.stars == 6] or trained


def closest(trained: list[Training], filtered: bool) -> list[Training]:
    """最接近练满、还没练满的几位。写了筛选词就是要看这几位，练得再少也列。"""
    return [one for one in trained if one.missing and (filtered or one.total >= WORTH)][:CLOSEST]


def _counted(trained: list[Training]) -> list[tuple[str, int, int]]:
    """这些干员里各样练成了几个、最多几个。"""
    return [
        ("精英二", sum(one.elite for one in trained), sum(one.promotable for one in trained)),
        ("满级", sum(one.level >= 1 for one in trained), len(trained)),
        ("专三技能", sum(one.mastered for one in trained), sum(one.masterable for one in trained)),
        ("三级模组", sum(one.raised for one in trained), sum(one.modules for one in trained)),
    ]


def table(trained: list[Training]) -> dict[int, list[tuple[str, int, int]]]:
    """六星到四星各一行，一位都没有的不列；每一列是名字、有几个、最多几个。"""
    rarities = {stars: [one for one in trained if one.stars == stars] for stars in (6, 5, 4)}
    return {stars: _counted(held) for stars, held in rarities.items() if held}
