"""明日方舟角色卡里只有 /mrfz2026 才读的字段。

单独一套，不写进 ark_card.py：这里的写法变了，只有那张图出不来，开盒照常。
"""

from __future__ import annotations

from pydantic import BaseModel

from .ark_card import ArkCard


class Skin(BaseModel):
    """买来、送来的一套时装。干员自带的不在里面。"""

    id: str
    ts: int  # 到手的时间


class SkinInfo(BaseModel):
    name: str = ""


class Zone(BaseModel):
    clearedStage: int = 0
    totalStage: int = 0


class Activity(BaseModel):
    """一个活动通关到哪了。开过的都在，没打过的也在。"""

    actId: str
    zones: list[Zone] = []

    @property
    def done(self) -> float:
        total = sum(zone.totalStage for zone in self.zones)
        return sum(zone.clearedStage for zone in self.zones) / total if total else 0.0


class ActivityInfo(BaseModel):
    name: str = ""
    startTime: int = 0


class RogueTheme(BaseModel):
    """集成战略的一个主题。"""

    rogueId: str
    clearTime: int = 0  # 通关几次


class Rogue(BaseModel):
    records: list[RogueTheme] = []


class YearCard(ArkCard):
    skins: list[Skin] = []
    skinInfoMap: dict[str, SkinInfo] = {}
    activity: list[Activity] = []
    activityInfoMap: dict[str, ActivityInfo] = {}
    rogue: Rogue = Rogue()
