"""/zmd开盒 养成统计 的数字：一位干员练到哪了，整个账号练了多少。只数名片上有的，不估算。

一位干员看六样，每样是 0 到 1：
    本体    等级、技能、天赋
    配装    武器等级、基质、装备精锻
精锻的材料贵，低星的大多不锻：算练度、平均和总数时只看六星的，每位干员自己的六样照实给。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, fields

from plugins import endfield_wiki as wiki
from plugins.skland.schemas.ef_training import EtchedWeapon, RefinableEquip, TrainedOperator

from .query import rarity_of

SLOTS = ("bodyEquip", "armEquip", "firstAccessory", "secondAccessory")
MAX_LEVEL = 90
MAX_SKILL = 12  # 10-12 级是专精一到三
SKILLS = 4
SKILL_NAMES = {"普通攻击": "普攻", "连携技": "连携", "终结技": "终结"}  # 其余照游戏里的叫法
ETCHED = 15  # 一枚基质的三条词条最多蚀刻到 6、6、3
REFINED = 3  # 一个词条最多精锻三次
REFINED_STARS = 6  # 这个星级的干员，精锻才算进练度
ATTRIBUTES = {"equip_attr_str": "力量", "equip_attr_agi": "敏捷", "equip_attr_wisd": "智识", "equip_attr_will": "意志"}
ALL_ATTRIBUTES = {"黎风"}  # 天赋让四项能力都加攻击力


@dataclass(frozen=True, slots=True)
class Parts:
    """六样各练了多少。图上的六个角照这里的先后。"""

    level: float
    skills: float
    talents: float
    weapon: float
    essence: float
    gear: float


@dataclass(frozen=True, slots=True)
class Training:
    char: TrainedOperator
    parts: Parts
    mastered: int  # 专精三的技能有几个
    refining: bool  # 精锻算不算进练度
    refinable: int  # 穿着几件能精锻的装备
    refined: int  # 其中几件的有效词条都锻满了
    missing: tuple[str, ...]  # 离练满还差什么，本体的在前；精锻不算的不提精锻

    @property
    def body(self) -> float:
        return (self.parts.level + self.parts.skills + self.parts.talents) / 3

    @property
    def worn(self) -> float:
        return _mean((self.parts.weapon, self.parts.essence, *([self.parts.gear] if self.refining else [])))

    @property
    def total(self) -> float:
        return (self.body + self.worn) / 2

    @property
    def full(self) -> bool:
        """六样都满了，精锻也是，不管几星。"""
        return self.body >= 1 and min(self.parts.weapon, self.parts.essence, self.parts.gear) >= 1


def _mean(values: Iterable[float]) -> float:
    listed = list(values)
    return sum(listed) / len(listed) if listed else 0.0


def _talents(char: TrainedOperator) -> tuple[int, int]:
    """点亮了几个天赋、一共几个：能力值和战斗天赋。基建的不算。"""
    levels = [node.rsplit("_", 1)[-1] for node in char.talent.latestPassiveSkillNodes]
    lit = len(char.talent.attrNodes) + sum(int(level) for level in levels if level.isdecimal())
    return lit, len(char.charData.abilityTalents) + len(char.charData.combatTalents)


def _etched(weapon: EtchedWeapon) -> int:
    """基质上对得上这把武器的词条，一共蚀刻了几级。"""
    wanted = {skill.gemTermId for skill in weapon.skills if skill.gemTermId}
    return sum(term.cost for term in weapon.gem.terms if term.id in wanted) if weapon.gem else 0


def _refining(equip: RefinableEquip, own: frozenset[str]) -> tuple[int, int]:
    """有效词条精锻了几次、最多几次。主、副能力以外的另外两项能力不加攻击力，不算；own 是空的时候都算。"""
    useful = [
        str(n) for n, name in enumerate(equip.equipData.properties, 1)
        if name and not (own and name in ATTRIBUTES and ATTRIBUTES[name] not in own)
    ]
    return sum(equip.enhance.get(n, 0) for n in useful), REFINED * len(useful)


def _own_attributes() -> dict[str, frozenset[str]]:
    """干员名 → 主、副能力。资料库还没准备好、或者没有这位干员时查不到，那就四项都算。"""
    listed = ((wiki._index() or {}).get("operators") or {}).values()
    return {
        entry["name"]: frozenset(filter(None, (entry.get("main_attr"), entry.get("sub_attr"))))
        for entry in listed if entry["name"] not in ALL_ATTRIBUTES
    }


def _train(char: TrainedOperator, own: frozenset[str]) -> Training:
    weapon, (lit, talents) = char.weapon, _talents(char)
    skills = [(skill.type.value, char.userSkills[skill.id].level) for skill in char.charData.skills if skill.id in char.userSkills]
    left = [SKILL_NAMES.get(name, name) for name, level in skills if level < MAX_SKILL]
    gear = [_refining(equip, own) for slot in SLOTS if (equip := getattr(char, slot)) and equip.equipData.canEnhance]
    refining = rarity_of(char.charData.rarity.key) == REFINED_STARS
    done, possible = sum(times for times, _ in gear), sum(most for _, most in gear)
    parts = Parts(
        level=char.level / MAX_LEVEL,
        skills=sum(level for _, level in skills) / (MAX_SKILL * SKILLS),
        talents=lit / talents if talents else 1.0,
        weapon=weapon.level / MAX_LEVEL,
        essence=_etched(weapon) / ETCHED,
        gear=done / possible * len(gear) / len(SLOTS) if possible else 0.0,
    )
    missing = (
        f"等级 {char.level}/{MAX_LEVEL}" if parts.level < 1 else "",
        "" if not left else f"{'、'.join(left)}没专三" if len(left) < SKILLS else "技能都没专三",
        f"天赋 {lit}/{talents}" if parts.talents < 1 else "",
        f"武器 {weapon.level}/{MAX_LEVEL}" if parts.weapon < 1 else "",
        f"基质 {_etched(weapon)}/{ETCHED}" if parts.essence < 1 else "",
        f"金装 {len(gear)}/{len(SLOTS)}" if refining and len(gear) < len(SLOTS) else "",
        f"精锻 {done}/{possible}" if refining and done < possible else "",
    )
    return Training(
        char, parts, mastered=sum(level >= MAX_SKILL for _, level in skills), refining=refining, refinable=len(gear),
        refined=sum(times >= most for times, most in gear), missing=tuple(filter(None, missing)),
    )


def rank(chars: Iterable[TrainedOperator]) -> list[Training]:
    """练得好的在前。"""
    own = _own_attributes()
    trained = [_train(char, own.get(char.charData.name, frozenset())) for char in chars]
    return sorted(trained, key=lambda one: (one.total, one.char.level), reverse=True)


def average(trained: Iterable[Training], of: Callable[[Training], float]) -> float:
    return _mean(map(of, trained))


def mean_parts(trained: list[Training]) -> Parts:
    """六样各自的平均；精锻只看算进练度的。"""
    means = {field.name: average(trained, lambda one, name=field.name: getattr(one.parts, name)) for field in fields(Parts)}
    return Parts(**means | {"gear": average((one for one in trained if one.refining), lambda one: one.parts.gear)})


def tally(trained: list[Training]) -> list[tuple[str, int, int]]:
    """图上的总数：名字、有几个、最多几个。"""
    count = len(trained)
    return [
        ("满级干员", sum(one.parts.level >= 1 for one in trained), count),
        ("专三技能", sum(one.mastered for one in trained), count * SKILLS),
        ("点满天赋", sum(one.parts.talents >= 1 for one in trained), count),
        ("本体练满", sum(one.body >= 1 for one in trained), count),
        ("满级武器", sum(one.parts.weapon >= 1 for one in trained), count),
        ("满蚀刻基质", sum(one.parts.essence >= 1 for one in trained), count),
        ("六星满精锻装备", sum(one.refined for one in trained if one.refining), sum(one.refinable for one in trained if one.refining)),
        ("全部练满", sum(one.full for one in trained), count),
    ]
