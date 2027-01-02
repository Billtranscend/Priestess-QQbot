"""终末地角色卡（森空岛 endfield/card/detail 的回答）：/zmd开盒、/理智和抽卡记录读的字段。

改自 nonebot-plugin-skland 的 schemas/endfield/card.py（MIT，见 THIRD_PARTY_NOTICES）。

回答里还有很多别的内容，不写在这里：写了就要校验，那一处变了整张卡都读不出来。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, field_validator
from pydantic_core import PydanticUseDefault


def _none_yet(value: Any) -> Any:
    """新地区或换装图片还没有数据时可能给 null，只在这些字段上按缺省值读。"""
    if value is None:
        raise PydanticUseDefault()
    return value


class Key(BaseModel):
    """枚举值里只用编号的，如 rarity_6。"""

    key: str = ""


class Label(BaseModel):
    """枚举值里只用中文名的，如 近卫。"""

    value: str = ""


class PlayerBase(BaseModel):
    serverName: str = ""
    roleId: str = ""  # 游戏里看到的 UID
    name: str = ""
    createTime: str = ""  # 建号时间（秒）
    level: int = 0
    worldLevel: int = 0
    avatarUrl: str = ""
    charNum: int = 0
    weaponNum: int = 0


class Skill(BaseModel):
    id: str = ""
    iconUrl: str = ""


class OperatorData(BaseModel):
    id: str = ""
    name: str = ""
    avatarSqUrl: str = ""
    avatarRtUrl: str = ""  # 半身像，底是透明的
    rarity: Key = Key()
    profession: Label = Label()
    property: Label = Label()
    weaponType: Label = Label()
    skills: list[Skill] = []

    _portraits = field_validator("avatarSqUrl", "avatarRtUrl", mode="before")(_none_yet)


class SkillLevel(BaseModel):
    level: int = 0


class Suit(BaseModel):
    name: str = ""


class EquipData(BaseModel):
    name: str = ""
    iconUrl: str = ""
    rarity: Key = Key()
    suit: Suit | None = None


class Equip(BaseModel):
    equipData: EquipData = EquipData()


class WeaponData(BaseModel):
    name: str = ""
    iconUrl: str = ""
    rarity: Key = Key()

    _picture = field_validator("iconUrl", mode="before")(_none_yet)


class Weapon(BaseModel):
    weaponData: WeaponData = WeaponData()
    level: int = 0
    refineLevel: int = 0


class Operator(BaseModel):
    charData: OperatorData = OperatorData()
    level: int = 0
    userSkills: dict[str, SkillLevel] = {}  # 技能 id → 等级
    bodyEquip: Equip | None = None
    armEquip: Equip | None = None
    firstAccessory: Equip | None = None
    secondAccessory: Equip | None = None
    potentialLevel: int = 0
    weapon: Weapon = Weapon()


class Achieve(BaseModel):
    count: int = 0


class Room(BaseModel):
    type: int = 0
    level: int = 0


class SpaceShip(BaseModel):
    rooms: list[Room] = []


class Settlement(BaseModel):
    remainMoney: str = "0"
    moneyMax: str = "0"
    name: str = ""

    _stock = field_validator("remainMoney", "moneyMax", "name", mode="before")(_none_yet)


class Collection(BaseModel):
    puzzleCount: int = 0
    trchestCount: int = 0

    _counts = field_validator("puzzleCount", "trchestCount", mode="before")(_none_yet)


class MoneyMgr(BaseModel):
    """地区的调度券。"""

    total: str = ""
    count: str = ""

    _bills = field_validator("total", "count", mode="before")(_none_yet)


class Domain(BaseModel):
    """地区。"""

    domainId: str = ""
    level: int = 0
    settlements: list[Settlement] = []
    moneyMgr: MoneyMgr | None = None
    collections: list[Collection] = []
    name: str = ""

    _region = field_validator("level", "name", "settlements", "collections", mode="before")(_none_yet)


class Dungeon(BaseModel):
    """理智。"""

    curStamina: str = ""
    maxTs: str = ""  # 回满的时间（秒）
    maxStamina: str = ""


class BpSystem(BaseModel):
    """通行证。"""

    curLevel: int = 0
    maxLevel: int = 0


class DailyMission(BaseModel):
    dailyActivation: int = 0
    maxDailyActivation: int = 0


class WeeklyMission(BaseModel):
    score: int = 0
    total: int = 0


class EndfieldCard(BaseModel):
    base: PlayerBase = PlayerBase()
    chars: list[Operator] = []
    achieve: Achieve = Achieve()
    spaceShip: SpaceShip = SpaceShip()
    domain: list[Domain] = []
    dungeon: Dungeon = Dungeon()
    bpSystem: BpSystem = BpSystem()
    dailyMission: DailyMission = DailyMission()
    weeklyMission: WeeklyMission = WeeklyMission()
    currentTs: str = ""
