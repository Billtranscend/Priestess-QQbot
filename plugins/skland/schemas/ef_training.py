"""终末地角色卡里只有 /zmd开盒 养成统计 才读的字段。

单独一套，不写进 ef_card.py：这些地方的写法变了，只有养成统计出不了图，开盒照常。
"""

from __future__ import annotations

from pydantic import BaseModel

from .ef_card import EndfieldCard, Equip, EquipData, Label, Operator, OperatorData, Skill, Weapon


class NamedSkill(Skill):
    type: Label = Label()  # 普通攻击、战技、连携技、终结技


class Node(BaseModel):
    """干员的一个天赋。"""

    id: str = ""


class TalentedData(OperatorData):
    skills: list[NamedSkill] = []
    abilityTalents: list[Node] = []  # 能力值，要信赖才能点
    combatTalents: list[Node] = []  # 战斗天赋，每一级各算一个


class Talent(BaseModel):
    """点亮了的天赋。"""

    attrNodes: list[str] = []
    latestPassiveSkillNodes: list[str] = []  # 每个战斗天赋最高的一级，编号以 _级数 结尾；没点的以字母结尾
    latestBreakNode: str = ""  # 最近一次突破或装备适配


class RefinableData(EquipData):
    properties: list[str] = []  # 三个词条，没有的是空的
    canEnhance: bool = False


class RefinableEquip(Equip):
    equipData: RefinableData = RefinableData()
    enhance: dict[str, int] = {}  # 词条（从 1 数起）→ 精锻了几次


class WeaponSkill(BaseModel):
    gemTermId: str = ""  # 哪条基质词条能加它


class Term(BaseModel):
    id: str = ""
    cost: int = 0  # 蚀刻了几级


class GemData(BaseModel):
    templateId: str = ""


class Gem(BaseModel):
    """基质。"""

    gemData: GemData = GemData()
    terms: list[Term] = []

    @property
    def flawless(self) -> bool:
        """无瑕基质，只有它能蚀刻；别的掉下来是几级就是几级。"""
        return self.gemData.templateId == "item_gem_rarity_5"


class EtchedWeapon(Weapon):
    breakthroughLevel: int = 0
    skills: list[WeaponSkill] = []
    gem: Gem | None = None


class TrainedOperator(Operator):
    gender: str = ""  # CHAR_GENDER_FEMALE、CHAR_GENDER_MALE
    charData: TalentedData = TalentedData()
    talent: Talent = Talent()
    weapon: EtchedWeapon = EtchedWeapon()
    bodyEquip: RefinableEquip | None = None
    armEquip: RefinableEquip | None = None
    firstAccessory: RefinableEquip | None = None
    secondAccessory: RefinableEquip | None = None


class TrainingCard(EndfieldCard):
    chars: list[TrainedOperator] = []
