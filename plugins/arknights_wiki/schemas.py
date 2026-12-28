"""只校验资料卡和练度统计需要的字段。"""

from __future__ import annotations

from pydantic import BaseModel


class CharMeta(BaseModel):
    spCharGroups: dict[str, list[str]]


class Operator(BaseModel):
    name: str
    appellation: str
    displayNumber: str
    maxPotentialLevel: int
    rarity: str
    profession: str
    subProfessionId: str
    position: str
    tagList: list[str] | None
    teamId: str | None
    groupId: str | None
    nationId: str | None
    itemObtainApproach: str | None
    description: str
    trait: dict | None
    phases: list[dict]
    favorKeyFrames: list[dict]
    skills: list[dict]
    allSkillLvlup: list[dict] = []
    talents: list[dict] | None
    potentialRanks: list[dict]


class Skill(BaseModel):
    iconId: str | None
    levels: list[dict]


class Module(BaseModel):
    charId: str
    tmplId: str | None = None
    uniEquipName: str
    typeIcon: str


class Training(BaseModel):
    id: str
    specializeLevel: int


class Equipment(BaseModel):
    id: str
    level: int
    locked: bool


class Owned(BaseModel):
    charId: str
    evolvePhase: int
    level: int
    potentialRank: int
    mainSkillLvl: int
    skills: list[Training]
    defaultSkillId: str
    equip: list[Equipment]


class DropBounds(BaseModel):
    lower: int
    upper: int


class Drop(BaseModel):
    itemId: str | None = None
    bounds: DropBounds | None = None


class DropStage(BaseModel):
    stageId: str
    dropInfos: list[Drop] | None = None


class DropAverage(BaseModel):
    stageId: str
    itemId: str
    times: int
    quantity: int
    end: int | None = None


class DropMatrix(BaseModel):
    matrix: list[DropAverage]
