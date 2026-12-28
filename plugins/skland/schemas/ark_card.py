"""明日方舟角色卡（森空岛 player/info 的回答）。

只列出用到的字段：没列的那些以后改了、没了，都不影响查询。
改自 nonebot-plugin-skland 的 schemas/arknights/card.py 和 models/（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import math
import time
from typing import Any

from pydantic import BaseModel


def ap_seconds() -> float:
    """资料库还没同步时用默认的理智恢复时间。"""
    from plugins.arknights_wiki import services  # 用到时再取：不依赖插件的加载顺序

    return (services.index() or {}).get("ap_seconds") or 360


class Progress(BaseModel):
    current: int
    total: int


class Avatar(BaseModel):
    id: str
    url: str


class Secretary(BaseModel):
    """助理干员。"""

    charId: str
    skinId: str


class AP(BaseModel):
    """理智。current 是上次同步时的数，之后自然恢复的要自己算。"""

    current: int
    max: int
    completeRecoveryTime: int

    @property
    def ap_now(self) -> int:
        """现在的理智。吃药、领奖励超过上限的部分不会自己少掉，照原样。"""
        if self.current >= self.max:
            return self.current
        recovered = self.max - math.ceil((self.completeRecoveryTime - time.time()) / ap_seconds())
        return min(max(recovered, self.current), self.max)


class Status(BaseModel):
    uid: str
    name: str
    level: int
    avatar: Avatar
    registerTs: int
    mainStageProgress: str  # 当前推到的主线关卡；全部通关后是空的
    secretary: Secretary | None = None
    ap: AP
    charCnt: int
    furnitureCnt: int
    skinCnt: int


class AssistEquip(BaseModel):
    """助战干员带着的模组。"""

    id: str
    level: int


class AssistChar(BaseModel):
    """助战干员。"""

    charId: str
    skinId: str
    level: int
    evolvePhase: int
    potentialRank: int
    skillId: str
    mainSkillLvl: int
    specializeLevel: int
    equip: AssistEquip | None = None


class Skill(BaseModel):
    id: str
    specializeLevel: int


class Equip(BaseModel):
    """干员的模组，没解锁的也在列表里。"""

    id: str
    level: int
    locked: bool


class Character(BaseModel):
    """成员拥有的一位干员。潜能从 0 数起，显示时要加 1。"""

    charId: str
    skinId: str
    level: int
    evolvePhase: int
    potentialRank: int
    mainSkillLvl: int
    skills: list[Skill]
    equip: list[Equip]
    favorPercent: int
    gainTime: int
    defaultEquipId: str


class Equipment(BaseModel):
    """模组的资料。typeIcon 是 original 的是干员证章，不算模组。"""

    typeIcon: str


class CharInfo(BaseModel):
    """干员的资料。刚实装、图鉴还没收录的干员只有这里有。"""

    name: str
    rarity: int = 5  # 从 0 算起
    profession: str = ""  # 英文的，比如 WARRIOR


class Room(BaseModel):
    """基建的一间设施。"""

    level: int


class Trading(BaseModel):
    """贸易站。"""

    completeWorkTime: int
    stock: list[Any]  # 等着交付的订单，只数有几份
    stockLimit: int


class Labor(BaseModel):
    """无人机。value 是上次同步时的数，remainSecs 是从那时起到全部恢复还要几秒。"""

    maxValue: int
    value: int
    lastUpdateTime: int
    remainSecs: int

    @property
    def labor_now(self) -> int:
        if self.maxValue == self.value or self.remainSecs <= 0:
            return self.maxValue
        recovered = (time.time() - self.lastUpdateTime) / (self.remainSecs / (self.maxValue - self.value))
        return min(int(recovered + self.value), self.maxValue)


class Furniture(BaseModel):
    total: int


class Clue(BaseModel):
    board: list[Any]  # 摆出来的线索，只数有几条


class Meeting(BaseModel):
    """会客室。"""

    clue: Clue


class Hire(BaseModel):
    """办公室。"""

    refreshCount: int


class Trainee(BaseModel):
    charId: str


class Training(BaseModel):
    """训练室。"""

    trainee: Trainee | None = None


class Building(BaseModel):
    """基建。还没建造的会客室、办公室、训练室是空的。"""

    tiredChars: list[Any]  # 疲劳的干员，只数有几位
    powers: list[Room]
    manufactures: list[Room]
    tradings: list[Trading]
    dormitories: list[Room]
    meeting: Meeting | None = None
    hire: Hire | None = None
    training: Training | None = None
    labor: Labor
    furniture: Furniture
    control: Room

    @property
    def trading_stock(self) -> int:
        """贸易站的订单一共几份。手上正在做、还没做完的那份也算。"""
        now = time.time()
        return sum(len(trading.stock) + (trading.completeWorkTime >= now) for trading in self.tradings)


class Medal(BaseModel):
    """蚀刻章。"""

    total: int


class Recruit(BaseModel):
    """公开招募的一个栏位。state：1 没在招募，2 在招募（到了时间还没去收也是 2）；finishTs 没在招募时是 -1。"""

    finishTs: int
    state: int


class Campaign(BaseModel):
    """剿灭作战。"""

    reward: Progress


class TowerReward(BaseModel):
    higherItem: Progress
    termTs: int


class Tower(BaseModel):
    """保全派驻。"""

    reward: TowerReward


class Routine(BaseModel):
    """日常和周常任务。"""

    daily: Progress
    weekly: Progress


class StageInfo(BaseModel):
    code: str | None = None


class ArkCard(BaseModel):
    stageInfoMap: dict[str, StageInfo | None] | None = None
    status: Status
    medal: Medal
    assistChars: list[AssistChar]
    chars: list[Character]
    recruit: list[Recruit]
    campaign: Campaign
    tower: Tower
    routine: Routine
    building: Building
    equipmentInfoMap: dict[str, Equipment]
    charInfoMap: dict[str, CharInfo]

    def name_of(self, char_id: str) -> str:
        """干员的名字，回答里没写就用编号。刚实装的干员图鉴还没收录，名字只有这里有。"""
        info = self.charInfoMap.get(char_id)
        return info.name if info else char_id
