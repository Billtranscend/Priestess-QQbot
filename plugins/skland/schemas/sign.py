"""签到：森空岛的回答，和存下来的每轮结果。

改自 nonebot-plugin-skland 的 schemas/sign.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from pydantic import BaseModel

SignGame = Literal["arknights", "endfield"]


# ── 森空岛的回答 ────────────────────────────────────────────────

class Resource(BaseModel):
    name: str


class Award(BaseModel):
    resource: Resource
    count: int


class ArkSignResponse(BaseModel):
    awards: list[Award]


class AwardId(BaseModel):
    id: str


class AwardInfo(BaseModel):
    name: str
    count: int


class EndfieldSignResponse(BaseModel):
    """awardIds 是这次得到的，名字和数量按 id 到 resourceInfoMap 里查。"""

    awardIds: list[AwardId]
    resourceInfoMap: dict[str, AwardInfo]


# ── 存下来的结果 ────────────────────────────────────────────────

class SignCacheEntry(TypedDict):
    owner_id: int
    character_id: int
    nickname: str
    role_id: str
    server_id: str
    server_name: str
    result: dict[str, Any] | str  # 签上了是上面的回答，没签上是原因


class SignCache(TypedDict):
    timestamp: str
    data: list[SignCacheEntry]
