"""/zmd开盒 养成统计 的数字：一位干员练到哪了，整个账号练了多少。只数名片上有的，不估算；折合的理智见 sanity.py。

一位干员看六样，每样是 0 到 1，练度是六样的平均：
    本体    等级、技能（到专精之前）、专精、天赋
    配装    武器等级、基质
各样最高到多少照资料库（endfield_wiki/facts.py）。
潜能加的都不算：基质只看它自己蚀刻了几级。
精锻不算进练度，单独给：装备能换着穿，锻好的一套常常几位轮着用，名片上只看得到现在穿在谁身上。
只统计六星的，材料贵，低星的大多不锻。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import astuple, dataclass, fields

from plugins import endfield_wiki as wiki
from plugins.endfield_wiki.data import ENDMIN, ENDMIN_BY_GENDER, FLAWLESS_GEM, char_icon_url
from plugins.endfield_wiki.facts import Limits, limits, words
from plugins.open_box import average
from plugins.skland.schemas.ef_training import EtchedWeapon, RefinableEquip, TrainedOperator

from .query import rarity_of
from .sanity import Worth, worth

SLOTS = ("bodyEquip", "armEquip", "firstAccessory", "secondAccessory")
NUMERALS = "零一二三四五六七八九"
SKILL_NAMES = {"普通攻击": "普攻", "连携技": "连携", "终结技": "终结"}  # 其余照游戏里的叫法
REFINED_STARS = 6  # 精锻只统计这个星级的干员
ATTRIBUTES = {"equip_attr_str": "力量", "equip_attr_agi": "敏捷", "equip_attr_wisd": "智识", "equip_attr_will": "意志"}  # facts.WORDS 里的
ENDMIN_IDS = (ENDMIN, *ENDMIN_BY_GENDER)


@dataclass(frozen=True, slots=True)
class Parts:
    """六样各练了多少。图上的六个角照这里的先后。"""

    level: float
    skills: float
    mastery: float
    talents: float
    weapon: float
    essence: float


@dataclass(frozen=True, slots=True)
class Library:
    """资料库里算练度要用的。还没建好、或者没有哪一位、哪一把时，查不到的照 most 算。"""

    most: Limits
    said: dict[str, str]  # 能力的叫法
    useful: dict[str, frozenset[str]]  # 干员名 → 给他加攻击力的能力
    weapons: dict[str, int]  # 武器名 → 满级
    faces: dict[str, str]  # 干员名 → 编号
    costs: dict | None  # 材料折合的理智
    flawless: frozenset[str]  # 能蚀刻的基质

    @classmethod
    def load(cls) -> Library:
        index = wiki._index() or {}
        operators, weapons = (index.get("operators") or {}).items(), (index.get("weapons") or {}).values()
        costs = index.get("training_costs") or {}
        return cls(
            limits(index), words(index), {entry["name"]: _useful(entry) for _, entry in operators},
            {weapon["name"]: weapon.get("max_lv", 0) for weapon in weapons}, {entry["name"]: char_id for char_id, entry in operators},
            costs if "etching" in costs else None,  # 资料库还没照新写法重建的那一会儿，先不写理智
            frozenset(index.get("flawless_gems") or (FLAWLESS_GEM,)),
        )


def _useful(entry: dict) -> frozenset[str]:
    return frozenset(filter(None, entry.get("useful_attrs") or (entry.get("main_attr"), entry.get("sub_attr"))))


@dataclass(frozen=True, slots=True)
class Training:
    char: TrainedOperator
    parts: Parts
    mastered: int  # 专精到头的技能有几个
    refining: bool  # 精锻统计不统计
    refinable: int  # 穿着几件能精锻的装备
    refined: int  # 其中几件的有效词条都锻满了
    missing: tuple[str, ...]  # 离练满还差什么，本体的在前
    apart: tuple[str, ...]  # 单独说的装备：六星还没满时穿着几件金装、精锻了几次
    worth: Worth | None  # 材料折合多少理智；资料库里没有价钱时是 None
    avatar: str  # 头像的地址

    @property
    def total(self) -> float:
        return sum(astuple(self.parts)) / len(fields(self.parts))

    @property
    def grade(self) -> tuple[float, int, int]:
        """比谁练得好；一样好的看锻满了几件装备。"""
        return self.total, self.refined, self.char.level

    @property
    def body(self) -> bool:
        """本体练满了。"""
        return min(self.parts.level, self.parts.skills, self.parts.mastery, self.parts.talents) >= 1

    @property
    def full(self) -> bool:
        """六样都满了。"""
        return min(astuple(self.parts)) >= 1


def _talents(char: TrainedOperator) -> tuple[int, int]:
    """点亮了几个天赋、一共几个：能力值和战斗天赋。基建的不算。"""
    levels = [node.rsplit("_", 1)[-1] for node in char.talent.latestPassiveSkillNodes]
    lit = len(char.talent.attrNodes) + sum(int(level) for level in levels if level.isdecimal())
    return lit, len(char.charData.abilityTalents) + len(char.charData.combatTalents)


def _etched(weapon: EtchedWeapon, most: tuple[int, ...]) -> tuple[list[int], tuple[int, ...]]:
    """基质给这把武器的每个技能蚀刻了几级、最多几级；对不上的词条是 0。两个技能的低星武器没有中间那个。"""
    levels = {term.id: term.cost for term in weapon.gem.terms} if weapon.gem else {}
    return [levels.get(skill.gemTermId, 0) for skill in weapon.skills], most if len(weapon.skills) > 2 else (most[0], most[-1])


def digits(levels: Iterable[int]) -> str:
    """6、6、3 写成 663，群友都这么叫。"""
    return "".join(map(str, levels))


def _refining(equip: RefinableEquip, name: str, library: Library) -> tuple[int, int]:
    """有效词条精锻了几次、最多几次。不给这位干员加攻击力的能力不算；资料库里没有这位时都算。"""
    own = library.useful.get(name)
    useful = [
        str(n) for n, kind in enumerate(equip.equipData.properties, 1)
        if kind and not (own and kind in ATTRIBUTES and library.said[ATTRIBUTES[kind]] not in own)
    ]
    return sum(equip.enhance.get(n, 0) for n in useful), library.most.refine * len(useful)


def _avatar(char: TrainedOperator, ids: dict[str, str]) -> str:
    """资料库的头像：每位的脸取得一样大，森空岛的有的贴得很近。管理员分男女；资料库还没有的用森空岛的。"""
    data = char.charData
    char_id = ids.get(data.name, "")
    if char_id in ENDMIN_IDS:
        char_id = ENDMIN_BY_GENDER["FEMALE" in char.gender]
    return char_icon_url(char_id) if char_id else data.avatarSqUrl


def mastery(level: int, most: Limits) -> str:
    """专一、专二、专三。"""
    return f"专{NUMERALS[level - most.mastery_from + 1]}"


def _unmastered(skills: list[tuple[str, int]], count: int, most: Limits) -> str:
    """哪几个技能没专到头。只差一两个时写明练到哪了，正好没开始专精的不用写。count 是一共几个技能。"""
    left = [(SKILL_NAMES.get(name, name), level) for name, level in skills if level < most.skill]
    highest = mastery(most.skill, most)
    if len(left) >= count:
        return f"技能都没{highest}"
    said = [
        name if len(left) > 2 or level == most.mastery_from - 1
        else f"{name}（{mastery(level, most) if level >= most.mastery_from else f'{level} 级'}）"
        for name, level in left
    ]
    return f"{'、'.join(said)}没{highest}" if said else ""


def _train(char: TrainedOperator, library: Library) -> Training:
    data, weapon, most, costs = char.charData, char.weapon, library.most, library.costs
    (lit, talents), (etched, etchable) = _talents(char), _etched(weapon, most.etching)
    held, count, usual = char.userSkills, max(len(data.skills), 1), most.mastery_from - 1
    skills = [(skill.type.value, held[skill.id].level) for skill in data.skills if skill.id in held]
    worn = [equip for slot in SLOTS if (equip := getattr(char, slot))]
    gear = [_refining(equip, data.name, library) for equip in worn if equip.equipData.canEnhance]
    refining = rarity_of(data.rarity.key) == REFINED_STARS
    done, possible = sum(times for times, _ in gear), sum(times for _, times in gear)
    highest = most.level, library.weapons.get(weapon.weaponData.name) or most.level
    parts = Parts(
        level=min(char.level / highest[0], 1.0),  # 游戏提高了上限、资料库还没跟上的时候，多的不能补别处缺的
        skills=sum(min(level, usual) for _, level in skills) / (usual * count),
        mastery=sum(min(max(level, usual), most.skill) - usual for _, level in skills) / ((most.skill - usual) * count),
        talents=lit / talents if talents else 1.0,
        weapon=min(weapon.level / highest[1], 1.0),
        essence=sum(map(min, etched, etchable)) / sum(etchable),
    )
    missing = (
        f"等级 {char.level}/{highest[0]}" if parts.level < 1 else "",
        _unmastered(skills, count, most),
        f"天赋 {lit}/{talents}" if parts.talents < 1 else "",
        f"武器 {weapon.level}/{highest[1]}" if parts.weapon < 1 else "",
        "" if parts.essence >= 1 else f"基质 {digits(etched)}/{digits(etchable)}" if weapon.gem else "没装基质",
    )
    apart = (
        f"金装 {len(gear)}/{len(SLOTS)}" if refining and len(gear) < len(SLOTS) else "",
        f"精锻 {done}/{possible}" if refining and done < possible else "",
    )
    return Training(
        char, parts, mastered=sum(level >= most.skill for _, level in skills), refining=refining, refinable=len(gear),
        refined=sum(times >= all_of_it for times, all_of_it in gear), missing=tuple(filter(None, missing)),
        apart=tuple(filter(None, apart)), worth=worth(char, costs, etched, highest, library.flawless) if costs else None,
        avatar=_avatar(char, library.faces),
    )


def rank(chars: Iterable[TrainedOperator]) -> list[Training]:
    """练得好的在前。"""
    library = Library.load()
    return sorted((_train(char, library) for char in chars), key=lambda one: one.grade, reverse=True)


def mean_parts(trained: list[Training], unowned: int) -> Parts:
    """六样各自的平均。游戏里有、他还没有的 unowned 位按 0 算：新抽到一位还没练的，不会把平均拉低。"""
    nobody = [0.0] * unowned if trained else []
    return Parts(**{field.name: average([getattr(one.parts, field.name) for one in trained] + nobody) for field in fields(Parts)})


def tally(trained: list[Training], most: Limits = Limits()) -> list[tuple[str, int, int]]:
    """图上的总数：名字、有几个、最多几个。"""
    count, refining = len(trained), [one for one in trained if one.refining]
    return [
        ("满级干员", sum(one.parts.level >= 1 for one in trained), count),
        (f"{mastery(most.skill, most)}技能", sum(one.mastered for one in trained), sum(len(one.char.charData.skills) for one in trained)),
        ("点满天赋", sum(one.parts.talents >= 1 for one in trained), count),
        ("本体练满", sum(one.body for one in trained), count),
        ("满级武器", sum(one.parts.weapon >= 1 for one in trained), count),
        ("满蚀刻基质", sum(one.parts.essence >= 1 for one in trained), count),
        ("六星满精锻装备", sum(one.refined for one in refining), sum(one.refinable for one in refining)),
        ("全部练满", sum(one.full for one in trained), count),
    ]
