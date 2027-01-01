"""明日方舟养成统计用的背包。"""

from __future__ import annotations

from collections import Counter

from pydantic import BaseModel, Field, NonNegativeInt


class BagItem(BaseModel):
    id: str = Field(min_length=1)
    count: NonNegativeInt  # 森空岛用文字写数量


class ArkBackpack(BaseModel):
    """缺少 items 是接口异常，只有空列表才是空背包。"""

    items: list[BagItem]

    def counts(self) -> Counter[str]:
        held = Counter()
        for item in self.items:
            held[item.id] += item.count
        return held
