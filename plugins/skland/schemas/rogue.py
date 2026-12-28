"""集成战略战绩（森空岛 game/arknights/rogue 的回答）。

改自 nonebot-plugin-skland 的 schemas/arknights/rogue（MIT，见 THIRD_PARTY_NOTICES）。
带默认值的可以缺，图上只是少画那一块；其余的缺了，整份回答就当作读不了。
"""

from __future__ import annotations

from pydantic import BaseModel

TOPICS = {  # 六条总览指令的简称，包括全名里没有的“萨米”；完整名单看回答里的 topics
    "傀影": "rogue_1", "水月": "rogue_2", "萨米": "rogue_3", "萨卡兹": "rogue_4", "界园": "rogue_5", "黑流树海": "rogue_6",
}


class Char(BaseModel):
    id: str
    name: str
    rarity: int
    profession: str
    evolvePhase: int
    level: int
    type: str = ""
    isCandle: bool = False


class Tag(BaseModel):
    name: str


class Band(BaseModel):
    id: str
    name: str


class Totem(BaseModel):
    id: str
    count: int


class Record(BaseModel):
    success: int
    mode: str
    modeGrade: int
    score: int
    band: Band
    lastStage: str = ""
    endTs: str
    endingText: str = ""
    tagList: list[Tag] = []
    lastChars: list[Char] = []
    initChars: list[Char] = []
    troopChars: list[Char] = []
    gainRelicList: list = []
    totemList: list[Totem]
    cntCrossedZone: int
    cntArrivedNode: int
    cntBattleNormal: int
    cntBattleElite: int
    cntBattleBoss: int
    cntGainRelicItem: int
    cntRecruitUpgrade: int


class RogueHistory(BaseModel):
    mode: str
    modeGrade: int
    score: int
    bpLevel: int
    chars: list[Char] = []
    records: list[Record]
    favourRecords: list[Record]


class GameUserInfo(BaseModel):
    name: str
    isOfficial: bool


class ItemInfo(BaseModel):
    name: str


class Topic(BaseModel):
    id: str
    name: str
    isSelected: bool


class RogueData(BaseModel):
    topics: list[Topic]
    history: RogueHistory
    gameUserInfo: GameUserInfo
    itemInfo: dict[str, ItemInfo] = {}
