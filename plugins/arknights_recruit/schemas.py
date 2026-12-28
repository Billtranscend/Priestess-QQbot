"""只校验游戏表中公招需要的字段。"""

from __future__ import annotations

from functools import cached_property

from pydantic import BaseModel, Field


class GachaTag(BaseModel):
    id: int = Field(alias="tagId")
    name: str = Field(alias="tagName", pattern=r"^\S+$")


class Rarity(BaseModel):
    rarityStart: int
    rarityEnd: int


class Constants(BaseModel):
    maxRecruitTime: int
    tagPriceList: dict[int, int]


class RecruitPool(BaseModel):
    recruitConstants: Constants


class RecruitTable(BaseModel):
    detail: str = Field(alias="recruitDetail")
    tags: list[GachaTag] = Field(alias="gachaTags", min_length=1)
    recruitPool: RecruitPool
    recruitRarityTable: dict[int, Rarity]
    specialTagRarityTable: dict[int, list[int]]

    @cached_property
    def names(self) -> dict[int, str]:
        return {tag.id: tag.name for tag in self.tags}

    @cached_property
    def special(self) -> dict[str, set[int]]:
        """普通干员的星级从 1 算起，游戏表从 0 算起。"""
        return {self.names[key]: {star + 1 for star in stars} for key, stars in self.specialTagRarityTable.items()}

    @property
    def duration(self) -> int:
        return self.recruitPool.recruitConstants.maxRecruitTime

    @property
    def limit(self) -> int:
        return max(self.recruitPool.recruitConstants.tagPriceList)

    @cached_property
    def normal(self) -> range:
        row = self.recruitRarityTable[self.duration]
        return range(row.rarityStart + 1, row.rarityEnd + 2)

    @property
    def robot_time(self) -> int:
        return max(t for t, row in self.recruitRarityTable.items() if not row.rarityStart)
