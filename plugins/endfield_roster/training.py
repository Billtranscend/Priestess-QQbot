"""/zmd开盒 养成统计 的数字：一位干员练到哪了，整个账号练了多少。只数名片上有的，不估算；折合的理智见 sanity.py。

一位干员看六样，每样是 0 到 1，练度是六样的平均：
    本体    等级、技能（到 9 级）、专精（10 到 12 级）、天赋
    配装    武器等级、基质
潜能加的都不算：基质只看它自己蚀刻了几级，最高 6、6、3。
精锻不算进练度，单独给：装备能换着穿，锻好的一套常常几位轮着用，名片上只看得到现在穿在谁身上。
只统计六星的，材料贵，低星的大多不锻。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import astuple, dataclass, fields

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
REFINED_STARS = 6  # 精锻只统计这个星级的干员
ATTRIBUTES = {"equip_attr_str": "力量", "equip_attr_agi": "敏捷", "equip_attr_wisd": "智识", "equip_attr_will": "意志"}
ALL_ATTRIBUTES = {"黎风"}  # 天赋让四项能力都加攻击力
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
class Training:
    char: TrainedOperator
    parts: Parts
    mastered: int  # 专精三的技能有几个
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
        skills=sum(min(level, BEFORE_MASTERY) for _, level in skills) / (BEFORE_MASTERY * SKILLS),
        mastery=sum(min(max(level, BEFORE_MASTERY), MAX_SKILL) - BEFORE_MASTERY for _, level in skills) / ((MAX_SKILL - BEFORE_MASTERY) * SKILLS),
        talents=lit / talents if talents else 1.0,
        weapon=min(weapon.level / MAX_LEVEL, 1.0),
        essence=sum(map(min, etched, etchable)) / sum(etchable),
    )
    missing = (
        f"等级 {char.level}/{MAX_LEVEL}" if parts.level < 1 else "",
        _unmastered(skills),
        f"天赋 {lit}/{talents}" if parts.talents < 1 else "",
        f"武器 {weapon.level}/{MAX_LEVEL}" if parts.weapon < 1 else "",
        "" if parts.essence >= 1 else f"基质 {_digits(etched)}/{_digits(etchable)}" if weapon.gem else "没装基质",
    )
    apart = (
        f"金装 {len(gear)}/{len(SLOTS)}" if refining and len(gear) < len(SLOTS) else "",
        f"精锻 {done}/{possible}" if refining and done < possible else "",
    )
    return Training(
        char, parts, mastered=sum(level >= MAX_SKILL for _, level in skills), refining=refining, refinable=len(gear),
        refined=sum(times >= most for times, most in gear), missing=tuple(filter(None, missing)),
        apart=tuple(filter(None, apart)), worth=worth(char, costs, etched) if costs else None, avatar=_avatar(char, ids),
    )


def rank(chars: Iterable[TrainedOperator]) -> list[Training]:
    """练得好的在前。"""
    index = wiki._index() or {}
    own, costs = _own_attributes(index), index.get("training_costs") or {}
    if "etching" not in costs:  # 资料库还没照新写法重建的那一会儿，先不写理智
        costs = None
    ids = {entry["name"]: char_id for char_id, entry in (index.get("operators") or {}).items()}
    trained = [_train(char, own.get(char.charData.name, frozenset()), costs, ids) for char in chars]
    return sorted(trained, key=lambda one: one.grade, reverse=True)


def mean_parts(trained: list[Training]) -> Parts:
    """六样各自的平均。"""
    return Parts(**{field.name: average(getattr(one.parts, field.name) for one in trained) for field in fields(Parts)})


def tally(trained: list[Training]) -> list[tuple[str, int, int]]:
    """图上的总数：名字、有几个、最多几个。"""
    count, refining = len(trained), [one for one in trained if one.refining]
    return [
        ("满级干员", sum(one.parts.level >= 1 for one in trained), count),
        ("专三技能", sum(one.mastered for one in trained), count * SKILLS),
        ("点满天赋", sum(one.parts.talents >= 1 for one in trained), count),
        ("本体练满", sum(one.body for one in trained), count),
        ("满级武器", sum(one.parts.weapon >= 1 for one in trained), count),
        ("满蚀刻基质", sum(one.parts.essence >= 1 for one in trained), count),
        ("六星满精锻装备", sum(one.refined for one in refining), sum(one.refinable for one in refining)),
        ("全部练满", sum(one.full for one in trained), count),
    ]
