"""终末地抽卡记录和卡池页接口的回答。

改自 nonebot-plugin-skland 的 schemas/endfield/gacha（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from enum import Enum
from typing import Any, ClassVar

from pydantic import BaseModel, Field, model_validator


class EndfieldPoolType(Enum):
    """抽卡记录按这几种卡池分开给，值就是请求里的写法。武器池是另一个接口，不用写。"""

    STANDARD = "E_CharacterGachaPoolType_Standard"
    SPECIAL = "E_CharacterGachaPoolType_Special"
    BEGINNER = "E_CharacterGachaPoolType_Beginner"
    JOINT = "E_CharacterGachaPoolType_Joint"
    RERUN = "E_CharacterGachaPoolType_Rerun"
    WEAPON = ""


# ── 抽卡记录 ───────────────────────────────────────────────────


class _Pull(BaseModel):
    """一抽。"""

    poolId: str
    poolName: str
    poolVersion: int | None = None  # 重构寻访是第几期；别的卡池没有
    rarity: int
    isNew: bool
    gachaTs: str  # 毫秒
    seqId: str

    @property
    def gacha_ts_sec(self) -> int:
        return int(self.gachaTs) // 1000

    @property
    def seq_id_int(self) -> int:
        return int(self.seqId)


class EfCharGachaInfo(_Pull):
    """角色池的一抽。"""

    item_type: ClassVar[str] = "char"
    item_id: str = Field(alias="charId")
    item_name: str = Field(alias="charName")
    is_free_pull: bool = Field(alias="isFree")


class EfWeaponGachaInfo(_Pull):
    """武器池的一抽。"""

    item_type: ClassVar[str] = "weapon"
    item_id: str = Field(alias="weaponId")
    item_name: str = Field(alias="weaponName")
    is_free_pull: ClassVar[bool] = False


class _PullPage[T: _Pull](BaseModel):
    """一页记录，最新的在前。原样的一页里夹着不是抽卡的条目（寻访情报书、保底赠送的武器），kind 不是 draw，读的时候就去掉。"""

    KIND: ClassVar[str | None] = None  # 条目没写 kind 时当成什么

    gacha_list: list[T] = Field(default=[], alias="list")
    hasMore: bool
    raw_next_seq: str = ""  # 去掉之前的最后一条

    @model_validator(mode="before")
    @classmethod
    def only_draws(cls, values: Any) -> Any:
        rows = values.get("list") if isinstance(values, dict) else None
        if not isinstance(rows, list):
            return values
        last = rows[-1] if rows else None
        return {
            **values,
            "raw_next_seq": str(last.get("seqId", "")) if isinstance(last, dict) else "",
            "list": [row for row in rows if not isinstance(row, dict) or row.get("kind", cls.KIND) == "draw"],
        }

    @property
    def next_seq(self) -> str:
        """下一页从哪条往下读。一整页都不是抽卡时也有，后面还有记录要翻。"""
        return self.raw_next_seq or (self.gacha_list[-1].seqId if self.gacha_list else "")


class EfCharGachaResponse(_PullPage[EfCharGachaInfo]):
    """角色池的一页。"""


class EfWeaponGachaResponse(_PullPage[EfWeaponGachaInfo]):
    """武器池的一页。这个接口的条目可以不写 kind，那就是抽卡。"""

    KIND: ClassVar[str | None] = "draw"


# ── 卡池页 ─────────────────────────────────────────────────────


class EfGachaContentChar(BaseModel):
    """卡池阵容里的一名干员或一把武器。"""

    id: str
    name: str
    rarity: int


class EfGachaContentPool(BaseModel):
    """一个卡池：名称、UP 和阵容。卡池表（plugins/skland_pools.py）里的也是这个样子。"""

    pool_gacha_type: str = ""  # char 或 weapon
    pool_name: str = ""
    pool_type: str = ""
    up6_name: str = ""
    up6_image: str = ""  # 横幅图；没有时用 rotate_image
    rotate_image: str = ""
    up6_banner: str = ""  # 武器池的武器自身的图
    all: list[EfGachaContentChar] = Field(default_factory=list)

    @property
    def up_six_char_ids(self) -> list[str]:
        """UP 的六星。辉光庆典（extra）里每个六星都是。"""
        sixes = [char for char in self.all if char.rarity == 6]
        if self.pool_type != "extra":
            sixes = [char for char in sixes if self.up6_name and char.name == self.up6_name]
        return [char.id for char in sixes]


class EfGachaContentResponse(BaseModel):
    pool: EfGachaContentPool
