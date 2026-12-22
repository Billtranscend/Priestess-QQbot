"""明日方舟抽卡记录接口的回答。

改自 nonebot-plugin-skland 的 schemas/arknights/gacha（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class GachaCate(BaseModel):
    """接口按类别分开给记录，这是其中一类。"""

    id: str


class GachaInfo(BaseModel):
    """一抽。"""

    poolId: str
    poolName: str
    charId: str
    charName: str
    rarity: int  # 从 0 数起，六星是 5
    isNew: bool
    gachaTs: str  # 毫秒
    pos: int  # 十连里的位置

    @property
    def gacha_ts_sec(self) -> int:
        return int(self.gachaTs) // 1000


class GachaResponse(BaseModel):
    """一页记录，最新的在前。下一页从这一页的最后一抽往下读。"""

    gacha_list: list[GachaInfo] = Field(default=[], alias="list")
    hasMore: bool

    @property
    def next_ts(self) -> str:
        return self.gacha_list[-1].gachaTs if self.gacha_list else ""

    @property
    def next_pos(self) -> int:
        return self.gacha_list[-1].pos if self.gacha_list else 0
