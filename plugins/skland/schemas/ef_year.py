"""终末地角色卡里只有 /zmd2026 才读的字段。

单独一套，不写进 ef_card.py：这里的写法变了，只有那张图出不来，开盒照常。
"""

from __future__ import annotations

from pydantic import BaseModel, field_validator

from .ef_card import Domain, _none_yet
from .ef_training import TalentedData, TrainedOperator, TrainingCard


class PaintedData(TalentedData):
    illustrationUrl: str = ""

    _art = field_validator("illustrationUrl", mode="before")(_none_yet)


class JoinedOperator(TrainedOperator):
    charData: PaintedData = PaintedData()
    ownTs: int = 0  # 第一次得到的时间，以后再抽到也不变


class Found(BaseModel):
    count: int = 0
    total: int = 0

    _counts = field_validator("count", "total", mode="before")(_none_yet)


class Level(BaseModel):
    """地区里的一张地图。"""

    trchestCount: Found = Found()

    _chests = field_validator("trchestCount", mode="before")(_none_yet)


class ExploredDomain(Domain):
    levels: list[Level] = []

    _maps = field_validator("levels", mode="before")(_none_yet)


class Stage(BaseModel):
    isPass: bool = False


class MonumentStage(BaseModel):
    """影拓丰碑的一关。分级的丰碑写在 dungeons 里，从低到高；别的只有普通、苦难两档。"""

    hardDungeon: Stage | None = None
    dungeons: list[Stage] | None = None

    @property
    def topped(self) -> bool:
        """最高难度通关了。"""
        top = self.dungeons[-1] if self.dungeons else self.hardDungeon
        return top is not None and top.isPass


class Monument(BaseModel):
    name: str = ""
    dungeonGroups: list[MonumentStage] = []


class Monuments(BaseModel):
    indieHardGroups: list[Monument] = []


class YearCard(TrainingCard):
    chars: list[JoinedOperator] = []
    domain: list[ExploredDomain] = []
    indieHard: Monuments = Monuments()
