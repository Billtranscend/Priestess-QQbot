"""/mrfz开盒 养成统计 的数字：一位干员练到哪了，整个账号练了多少。

一位干员看四样，每样是 0 到 1：等级（精英化以前的也算在内）、技能等级、专精、模组。没有专精、没有模组的干员，那一样不算。
专精看练得最好的两个技能，模组看练得最好的一个：群友练好的六星大多这样，三个技能都专三的不到三成。
一样都没有的（一二星没有技能，三星没有专精和模组）不算那一样，不当成没练。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from plugins.ark_tables import BADGE, numeral
from plugins.open_box import average
from plugins.skland.schemas.ark_card import Character

from .sanity import Worth, worth

if TYPE_CHECKING:
    from .roster import OperatorCard

LEVELS = {1: (30,), 2: (30,), 3: (40, 55), 4: (45, 60, 70), 5: (50, 70, 80), 6: (50, 80, 90)}  # 星级 → 每个精英阶段的等级上限
ELITE_LABEL = "精英{}"
MASTERED = "专{}"
SKILLS = "专{}技能"
MODULES = "{}级模组"
LIMITED = "（特限不算）"  # 开了特限模组、普通的还没满：不写明的话像是没读到
MASTERED_SKILLS = 2  # 专精看练得最好的几个技能
CLOSEST = 12  # 列出几位还没练满的
WORTH = 0.4  # 练到这么多才列出还差什么：刚开始练的样样都差，说不出重点


@dataclass(frozen=True, slots=True)
class Limits:
    """同一页共用一次读取的上限和折算表，旧索引缺的项目用默认值。"""

    caps: dict[int, tuple[int, ...]]
    elite: int
    skill: int
    mastery: int
    module: int
    trust: int
    costs: dict
    operators: dict

    @property
    def top(self) -> int:
        return max(self.caps)

    def masteries(self, char_id: str) -> dict[str, int]:
        skills = self.operators.get(char_id, {}).get("skills", ())
        return {s["id"]: s["maxMastery"] for s in skills if "maxMastery" in s}

    def mastered(self, char: Character) -> int:
        maxima = self.masteries(char.charId)
        return sum(1 for s in char.skills if (cap := maxima.get(s.id, self.mastery)) and s.specializeLevel >= cap)


def limits() -> Limits:
    from plugins.arknights_wiki import services  # 用到时再取：不依赖插件的加载顺序

    index = services.index() or {}
    costs, values = index.get("training_costs") or {}, index.get("limits", {})
    caps = {i: tuple(row) for i, row in enumerate(costs.get("caps", ()), 1) if row}
    return Limits(caps or LEVELS, values.get("elite", 2), values.get("skill", 7), values.get("mastery") or 3,
                  values.get("module") or 3, values.get("trust") or 200, costs, index.get("operators", {}))


@dataclass(frozen=True, slots=True)
class Training:
    card: OperatorCard
    stars: int
    limits: Limits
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
        return self.card.character.evolvePhase >= self.limits.elite

    @property
    def promotable(self) -> bool:
        """三星和以下的没有精英二。"""
        return len(self.limits.caps.get(self.stars, ())) > self.limits.elite


def _train(card: OperatorCard, caps: Limits, *, count_form: bool = False) -> Training:
    character, stars = card.character, card.entry.rarity + 1
    levels, phase = caps.caps.get(stars, caps.caps[caps.top]), character.evolvePhase
    # 新阶段比资料库先开放时仍能显示其余项目，不能按接口数字分配不限长的列表。
    phase = min(phase, len(levels) - 1)
    per_skill = caps.masteries(character.charId)
    ids = card.entry.skill_ids or tuple(s.id for s in character.skills)
    default = caps.mastery if len(levels) > caps.elite else 0
    masteries = sorted(((min(done, cap), cap) for key, done in zip(ids, card.masteries)
                        if (cap := per_skill.get(key, default))), reverse=True)
    best = masteries[:MASTERED_SKILLS]
    finished = sum(done >= cap for done, cap in best)
    raised = [module.level for module in card.modules if not module.special]
    listed = [m.id for m in card.entry.modules if not m.special and m.type_icon.casefold() != BADGE]
    special = [m.id for m in card.entry.modules if m.special and m.type_icon.casefold() != BADGE]
    modules = max(len(raised), len(listed))
    module = max(raised, default=0)
    limited = "" if len(raised) == len(card.modules) else LIMITED
    level = (sum(levels[:phase]) + character.level) / sum(levels)
    skill = min(character.mainSkillLvl / caps.skill, 1.0) if character.skills else None
    begun = "、".join(MASTERED.format(numeral(done)) for done, cap in best if 0 < done < cap)
    mastery = MASTERED.format(numeral(caps.mastery))
    missing = (
        f"精英{phase} {character.level}/{levels[phase]}" if level < 1 else "",
        f"技能 {character.mainSkillLvl}/{caps.skill}" if skill is not None and skill < 1 else "",
        f"{mastery} {finished}/{len(best)}{f'（{begun}）' if begun else ''}" if finished < len(best) else "",
        f"模组 {module}/{caps.module}{limited}" if modules and module < caps.module else "",
    )
    return Training(
        card, stars, caps, level=level, skill=skill,
        mastery=sum(done for done, _ in best) / sum(cap for _, cap in best) if best else None,
        module=min(module / caps.module, 1.0) if modules else None,
        trust=min(character.favorPercent / caps.trust, 1.0),
        mastered=sum(done >= cap for done, cap in masteries), masterable=len(masteries),
        raised=sum(n >= caps.module for n in raised), modules=modules, missing=tuple(filter(None, missing)),
        worth=worth(character, stars, listed, MASTERED_SKILLS, caps.costs, count_form=count_form, special=special)
        if caps.costs else None,
    )


def rank(cards: Iterable[OperatorCard]) -> list[Training]:
    """成员拥有的干员，六星在前，练得好的在前。"""
    caps = limits()
    held = [card for card in cards if card.character]
    counted = {card.character.charId for card in held}
    operators = caps.costs.get("materials", {}).get("operators", {})
    trained = []
    for card in held:
        # 筛选后可能只剩一个或几个升变形态，共用项目仍然要计一次。
        base = operators.get(card.character.charId, {}).get("base")
        trained.append(_train(card, caps, count_form=bool(base and base not in counted)))
        if base:
            counted.add(base)
    return sorted(trained, key=lambda one: (one.stars == caps.top, one.total, one.mastered, one.trust), reverse=True)


def shown(trained: list[Training], filtered: bool) -> list[Training]:
    """图上画谁：没写筛选词时只画六星，一位六星都没有就都画。"""
    return trained if filtered else [one for one in trained if one.stars == one.limits.top] or trained


def closest(trained: list[Training], filtered: bool) -> list[Training]:
    """最接近练满、还没练满的几位。写了筛选词就是要看这几位，练得再少也列。"""
    return [one for one in trained if one.missing and (filtered or one.total >= WORTH)][:CLOSEST]


def _counted(trained: list[Training]) -> list[tuple[str, int, int]]:
    """这些干员里各样练成了几个、最多几个。"""
    caps = trained[0].limits
    return [
        (ELITE_LABEL.format(numeral(caps.elite)), sum(one.elite for one in trained),
         sum(one.promotable for one in trained)),
        ("满级", sum(one.level >= 1 for one in trained), len(trained)),
        (SKILLS.format(numeral(caps.mastery)), sum(one.mastered for one in trained),
         sum(one.masterable for one in trained)),
        (MODULES.format(numeral(caps.module)), sum(one.raised for one in trained), sum(one.modules for one in trained)),
    ]


def table(trained: list[Training]) -> dict[int, list[tuple[str, int, int]]]:
    """六星到四星各一行，一位都没有的不列；每一列是名字、有几个、最多几个。"""
    stars_shown = sorted({one.stars for one in trained if one.promotable}, reverse=True)
    rarities = {stars: [one for one in trained if one.stars == stars] for stars in stars_shown}
    return {stars: _counted(held) for stars, held in rarities.items() if held}
