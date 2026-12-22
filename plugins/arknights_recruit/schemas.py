"""只校验游戏表中公招需要的字段。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class GachaTag(BaseModel):
    name: str = Field(alias="tagName", pattern=r"^\S+$")


class RecruitTable(BaseModel):
    detail: str = Field(alias="recruitDetail")
    tags: list[GachaTag] = Field(alias="gachaTags", min_length=1)
