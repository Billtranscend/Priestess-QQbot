"""终末地抽卡记录和卡池页接口的回答。

改自 nonebot-plugin-skland 的 schemas/endfield/gacha（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, Field, model_validator


# 抽卡记录按卡池的种类分开给：卡池页的 pool_type -> 请求里的写法。以后新出的由 plugins/skland_ef_pools/official_page.py 从官方网页读到
RECORD_KINDS = {
    "normal": "E_CharacterGachaPoolType_Standard",
    "special": "E_CharacterGachaPoolType_Special",
    "newbie": "E_CharacterGachaPoolType_Beginner",
    "extra": "E_CharacterGachaPoolType_Joint",
    "rerun": "E_CharacterGachaPoolType_Rerun",
}
WEAPON_POOLS = ""  # 武器池是另一个接口，不用写种类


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


class Movement(BaseModel):
    """一笔货币收支。"""

    after: int  # 这一笔之后还剩多少


class Ledger(BaseModel):
    """一种货币近 90 天的收支，最新的在前；一笔都没有时可能是空的，也可能没有这一项。"""

    movements: list[Movement] | None = Field(default=None, alias="list")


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


class EfPoolRule(BaseModel, frozen=True):
    """一种卡池的规则，资料库从游戏的表里读出来（plugins/endfield_wiki/data.py 的 _pool_rule）；默认值是表里读不到时用的。"""

    name: str = ""  # 游戏里的叫法：特许寻访、重构寻访……武器池没有
    limit: int = 80  # 最多抽这么多，必出一个六星
    sure: int = 120  # 同一个卡池里抽满这么多，必得一次 UP；0 是没有这一条
    shared: bool = False  # 没出六星的抽数带到同一种的下一期
    most: int = 0  # 一共只能抽这么多；0 是不限
    chance: float = 0.008  # 每抽出六星的概率
    soft: int = 65  # 垫满这么多抽以后，每多一抽概率再加 step
    step: float = 0.05
    earned: tuple[int, int, int] = (20, 200, 2000)  # 角色池：抽到一个四、五、六星各送多少武库配额
    cost: int = 1980  # 武器池：一次十连花多少武库配额


class EfGachaContentPool(BaseModel):
    """一个卡池：名称、UP 和阵容。卡池表（plugins/skland_pools.py）里的也是这个样子。"""

    pool_gacha_type: str = ""  # char 或 weapon
    pool_name: str = ""
    pool_type: str = ""
    up6_name: str = ""
    up_ids: list[str] = Field(default_factory=list)  # 全部的 UP；只有卡池表里有，卡池页的回答没有
    rule: EfPoolRule | None = None  # 也只有卡池表里有
    up6_image: str = ""  # 横幅图；没有时用 rotate_image
    rotate_image: str = ""
    up6_banner: str = ""  # 武器池的武器自身的图
    mail_banner: str = ""  # 游戏邮件里这一期的横幅；只有卡池表里的角色池有
    all: list[EfGachaContentChar] = Field(default_factory=list)

    @property
    def up_six_char_ids(self) -> list[str]:
        """UP 的六星。没有 up_ids 时按名字对；辉光庆典（extra）有几个 UP，卡池页只写了一个名字，先把每个六星都算上。"""
        sixes = {char.id: char.name for char in self.all if char.rarity == 6}
        if self.up_ids:
            return [char_id for char_id in self.up_ids if char_id in sixes]
        return [char_id for char_id, name in sixes.items() if self.pool_type == "extra" or name and name == self.up6_name]


class EfGachaContentResponse(BaseModel):
    pool: EfGachaContentPool
