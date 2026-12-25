"""/zmd开盒 养成统计 的数字：一位干员练到哪了，整个账号练了多少。只数名片上有的，不估算；折合的理智见 sanity.py。

一位干员看六样，每样是 0 到 1：
    本体    等级、技能、天赋
    配装    武器等级、基质、装备精锻
潜能加的都不算：基质只看它自己蚀刻了几级，最高 6、6、3。
精锻的材料贵，低星的大多不锻：算练度、平均和总数时只看六星的，每位干员自己的六样照实给。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, fields

from plugins import endfield_wiki as wiki
from plugins.endfield_wiki.data import ENDMIN, ENDMIN_BY_GENDER, char_icon_url
from plugins.endfield_wiki.data import STAT_LEVEL as MAX_LEVEL
from plugins.open_box import average
from plugins.skland.schemas.ef_training import EtchedWeapon, RefinableEquip, TrainedOperator

from .query import rarity_of
from .sanity import Worth, worth

SLOTS = ("bodyEquip", "armEquip", "firstAccessory", "secondAccessory")
MAX_SKILL = 12  # 10-12 级是专精一到三
MASTERIES = {10: "专一", 11: "专二"}
BEFORE_MASTERY = 9
SKILLS = 4
SKILL_NAMES = {"普通攻击": "普攻", "连携技": "连携", "终结技": "终结"}  # 其余照游戏里的叫法
ETCHED = (6, 6, 3)  # 基质的词条最多蚀刻几级，照武器技能的先后；两个技能的低星武器没有中间那个
REFINED = 3  # 一个词条最多精锻三次
REFINED_STARS = 6  # 这个星级的干员，精锻才算进练度
ATTRIBUTES = {"equip_attr_str": "力量", "equip_attr_agi": "敏捷", "equip_attr_wisd": "智识", "equip_attr_will": "意志"}
ALL_ATTRIBUTES = {"黎风"}  # 天赋让四项能力都加攻击力
ENDMIN_IDS = (ENDMIN, *ENDMIN_BY_GENDER)


@dataclass(frozen=True, slots=True)
class Parts:
    """六样各练了多少。图上的六个角照这里的先后。"""

    level: float
    skills: float
    talents: float
    weapon: float
    essence: float
    gear: float | None  # 几位的平均里没有六星时是 None


@dataclass(frozen=True, slots=True)
class Training:
    char: TrainedOperator
    parts: Parts
    mastered: int  # 专精三的技能有几个
    refining: bool  # 精锻算不算进练度
    refinable: int  # 穿着几件能精锻的装备
    refined: int  # 其中几件的有效词条都锻满了
    missing: tuple[str, ...]  # 离练满还差什么，本体的在前：要材料的，折合得出理智
    besides: tuple[str, ...]  # 另外还差的基质和装备，折合不出理智；精锻不算的不提精锻
    worth: Worth | None  # 材料折合多少理智；资料库里没有价钱时是 None
    avatar: str  # 头像的地址

    @property
    def body(self) -> float:
        return (self.parts.level + self.parts.skills + self.parts.talents) / 3

    @property
    def worn(self) -> float:
        return average((self.parts.weapon, self.parts.essence, self.parts.gear if self.refining else None))

    @property
    def total(self) -> float:
        return (self.body + self.worn) / 2

    @property
    def full(self) -> bool:
        """六样都满了，精锻也是，不管几星。"""
        return self.body >= 1 and min(self.parts.weapon, self.parts.essence, self.parts.gear) >= 1

    @property
    def done(self) -> bool:
        """算进练度的都满了。"""
        return not self.missing and not self.besides


def _talents(char: TrainedOperator) -> tuple[int, int]:
    """点亮了几个天赋、一共几个：能力值和战斗天赋。基建的不算。"""
    levels = [node.rsplit("_", 1)[-1] for node in char.talent.latestPassiveSkillNodes]
    lit = len(char.talent.attrNodes) + sum(int(level) for level in levels if level.isdecimal())
    return lit, len(char.charData.abilityTalents) + len(char.charData.combatTalents)


def _etched(weapon: EtchedWeapon) -> tuple[list[int], tuple[int, ...]]:
    """基质给这把武器的每个技能蚀刻了几级、最多几级；对不上的词条是 0。"""
    levels = {term.id: term.cost for term in weapon.gem.terms} if weapon.gem else {}
    most = ETCHED if len(weapon.skills) > 2 else (ETCHED[0], ETCHED[-1])
    return [levels.get(skill.gemTermId, 0) for skill in weapon.skills], most


def _digits(levels: Iterable[int]) -> str:
    """6、6、3 写成 663，群友都这么叫。"""
    return "".join(map(str, levels))


def _refining(equip: RefinableEquip, own: frozenset[str]) -> tuple[int, int]:
    """有效词条精锻了几次、最多几次。主、副能力以外的另外两项能力不加攻击力，不算；own 是空的时候都算。"""
    useful = [
        str(n) for n, name in enumerate(equip.equipData.properties, 1)
        if name and not (own and name in ATTRIBUTES and ATTRIBUTES[name] not in own)
    ]
    return sum(equip.enhance.get(n, 0) for n in useful), REFINED * len(useful)


def _own_attributes(index: dict) -> dict[str, frozenset[str]]:
    """干员名 → 主、副能力。资料库还没准备好、或者没有这位干员时查不到，那就四项都算。"""
    listed = (index.get("operators") or {}).values()
    return {
        entry["name"]: frozenset(filter(None, (entry.get("main_attr"), entry.get("sub_attr"))))
        for entry in listed if entry["name"] not in ALL_ATTRIBUTES
    }


def _avatar(char: TrainedOperator, ids: dict[str, str]) -> str:
    """资料库的头像：每位的脸取得一样大，森空岛的有的贴得很近。管理员分男女；资料库还没有的用森空岛的。"""
    data = char.charData
    char_id = ids.get(data.name, "")
    if char_id in ENDMIN_IDS:
        char_id = ENDMIN_BY_GENDER["FEMALE" in char.gender]
    return char_icon_url(char_id) if char_id else data.avatarSqUrl


def _unmastered(skills: list[tuple[str, int]]) -> str:
    """哪几个技能没专三。只差一两个时写明练到哪了，正好没开始专精的不用写。"""
    left = [(SKILL_NAMES.get(name, name), level) for name, level in skills if level < MAX_SKILL]
    if len(left) >= SKILLS:
        return "技能都没专三"
    said = [
        name if len(left) > 2 or level == BEFORE_MASTERY else f"{name}（{MASTERIES.get(level, f'{level} 级')}）"
        for name, level in left
    ]
    return f"{'、'.join(said)}没专三" if said else ""


def _train(char: TrainedOperator, own: frozenset[str], costs: dict | None, ids: dict[str, str]) -> Training:
    weapon, (lit, talents), (etched, etchable) = char.weapon, _talents(char), _etched(char.weapon)
    held = char.userSkills
    skills = [(skill.type.value, held[skill.id].level) for skill in char.charData.skills if skill.id in held]
    worn = [equip for slot in SLOTS if (equip := getattr(char, slot))]
    gear = [_refining(equip, own) for equip in worn if equip.equipData.canEnhance]
    refining = rarity_of(char.charData.rarity.key) == REFINED_STARS
    done, possible = sum(times for times, _ in gear), sum(most for _, most in gear)
    parts = Parts(
        level=min(char.level / MAX_LEVEL, 1.0),  # 游戏提高了上限、这里还没改的时候，多的不能补别处缺的
        skills=sum(min(level, MAX_SKILL) for _, level in skills) / (MAX_SKILL * SKILLS),
        talents=lit / talents if talents else 1.0,
        weapon=min(weapon.level / MAX_LEVEL, 1.0),
        essence=sum(map(min, etched, etchable)) / sum(etchable),
        gear=done / possible * len(gear) / len(SLOTS) if possible else 0.0,
    )
    missing = (
        f"等级 {char.level}/{MAX_LEVEL}" if parts.level < 1 else "",
        _unmastered(skills),
        f"天赋 {lit}/{talents}" if parts.talents < 1 else "",
        f"武器 {weapon.level}/{MAX_LEVEL}" if parts.weapon < 1 else "",
    )
    besides = (
        "" if parts.essence >= 1 else f"基质 {_digits(etched)}/{_digits(etchable)}" if weapon.gem else "基质",
        f"金装 {len(gear)}/{len(SLOTS)}" if refining and len(gear) < len(SLOTS) else "",
        f"精锻 {done}/{possible}" if refining and done < possible else "",
    )
    return Training(
        char, parts, mastered=sum(level >= MAX_SKILL for _, level in skills), refining=refining, refinable=len(gear),
        refined=sum(times >= most for times, most in gear), missing=tuple(filter(None, missing)),
        besides=tuple(filter(None, besides)), worth=worth(char, costs) if costs else None, avatar=_avatar(char, ids),
    )


def rank(chars: Iterable[TrainedOperator]) -> list[Training]:
    """练得好的在前。"""
    index = wiki._index() or {}
    own, costs = _own_attributes(index), index.get("training_costs")
    ids = {entry["name"]: char_id for char_id, entry in (index.get("operators") or {}).items()}
    trained = [_train(char, own.get(char.charData.name, frozenset()), costs, ids) for char in chars]
    return sorted(trained, key=lambda one: (one.total, one.char.level), reverse=True)


def mean_parts(trained: list[Training]) -> Parts:
    """六样各自的平均；精锻只看算进练度的。"""
    means = {field.name: average(getattr(one.parts, field.name) for one in trained) for field in fields(Parts)}
    return Parts(**means | {"gear": average(one.parts.gear for one in trained if one.refining)})


def tally(trained: list[Training]) -> list[tuple[str, int, int]]:
    """图上的总数：名字、有几个、最多几个。"""
    count, refining = len(trained), [one for one in trained if one.refining]
    return [
        ("满级干员", sum(one.parts.level >= 1 for one in trained), count),
        ("专三技能", sum(one.mastered for one in trained), count * SKILLS),
        ("点满天赋", sum(one.parts.talents >= 1 for one in trained), count),
        ("本体练满", sum(one.body >= 1 for one in trained), count),
        ("满级武器", sum(one.parts.weapon >= 1 for one in trained), count),
        ("满蚀刻基质", sum(one.parts.essence >= 1 for one in trained), count),
        ("六星满精锻装备", sum(one.refined for one in refining), sum(one.refinable for one in refining)),
        ("全部练满", sum(one.done for one in trained), count),
    ]
