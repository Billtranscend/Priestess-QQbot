"""抽卡记录按卡池归类，算出各项统计。两款游戏的记录页和欧非榜读记录、认卡池都从这里来。

改自 nonebot-plugin-skland 的 services/gacha.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from plugins.ark_tables import gacha_table_data
from plugins.skland_pools import ef_gacha_pool_data

from ..model import GachaRecord


class Pull(NamedTuple):
    """一抽。数据库只读这几列、抄成元组：比整行读快得多，会话结束以后也还能用。

    时间和位置排在最前面，所以直接比大小、排序就是抽的先后。
    """

    ts: int  # 秒
    pos: int  # 明日方舟是十连里的位置，终末地是序号；从小黑盒导入的是负数，一样越晚越大
    pool_id: str
    pool_name: str
    item_type: str  # char 或 weapon
    item_id: str
    name: str
    rarity: int  # 明日方舟从 0 数起（六星是 5），终末地就是星数
    is_new: bool
    is_free: bool


PULL_COLUMNS = (
    GachaRecord.gacha_ts, GachaRecord.pos, GachaRecord.pool_id, GachaRecord.pool_name, GachaRecord.item_type,
    GachaRecord.char_id, GachaRecord.char_name, GachaRecord.rarity, GachaRecord.is_new, GachaRecord.is_free,
)


async def read_pulls(character_id: int, session: AsyncSession) -> list[Pull]:
    """一个角色的全部记录，按存下的先后。"""
    rows = await session.execute(
        select(*PULL_COLUMNS).where(GachaRecord.character_id == character_id).order_by(GachaRecord.id))
    return [Pull(*row) for row in rows]


def _by_pool(pulls: Iterable[Pull]) -> dict[str, list[Pull]]:
    """卡池 id → 里面的抽，按存下的先后。同一个卡池前后名字不一样时，用最先存下的那个。"""
    pools: dict[str, list[Pull]] = defaultdict(list)
    for pull in pulls:
        pools[pull.pool_id].append(pull)
    return pools


# ── 明日方舟 ───────────────────────────────────────────────────

ARK_SIX = 5


@dataclass(slots=True)
class ArkPool:
    """明日方舟的一个卡池，和一个角色在里面的抽卡。"""

    pool_id: str
    name: str
    opened: int  # 开放、结束的时间和规则类型取自卡池表；表里没有的卡池（刚开的、新手寻访）都是 0
    closed: int
    rule: int
    up_six: list[str]  # UP 的六星；没有 UP 的卡池是空的
    pulls: list[Pull]


def _ark_ups() -> dict[str, list[str]]:
    """卡池 id → UP 的六星。联合行动、甄选这些卡池没有 upCharInfo，只列出抽得到的干员：那不是 UP。"""
    return {
        detail.gachaPoolId: [
            char_id for group in up.perCharList if group.rarityRank == ARK_SIX for char_id in group.charIdList]
        for detail in gacha_table_data.gacha_details if (up := detail.gachaPoolDetail.detailInfo.upCharInfo)
    }


def group_gacha_records(pulls: Iterable[Pull]) -> list[ArkPool]:
    """明日方舟的记录按卡池分开，最先存下的卡池在前。"""
    known, ups, pools = {table.gachaPoolId: table for table in gacha_table_data.gacha_table}, _ark_ups(), []
    for pool_id, own in _by_pool(pulls).items():
        table = known.get(pool_id)
        opened, closed, rule = (table.openTime, table.endTime, table.gachaRuleType) if table else (0, 0, 0)
        pools.append(ArkPool(pool_id, own[0].pool_name, opened, closed, rule, ups.get(pool_id, []), own))
    return pools


# ── 终末地 ─────────────────────────────────────────────────────

EF_SIX = 6
EF_PITY = 80  # 角色池最多抽这么多，必出一个六星
EF_CHANCE, EF_SOFT, EF_STEP, EF_UP = 0.008, 65, 0.05, 0.5  # 出六星的概率：平时，垫满这么多抽以后每抽加多少；六星有一半是 UP
EF_SURE = 120  # 同一个角色池里抽满这么多，必得一次 UP
WEAPON_PITY = 40  # 武器池的：存下的记录里，同一个池两个六星之间最多正好隔 40 抽
LIMITED_KINDS = ("special", "rerun", "joint")  # 能出限定干员的卡池；id 以种类开头
QUOTA_EARNED = {4: 20, 5: 200, 6: 2000}  # 角色池每抽到一个四、五、六星送多少武库配额，免费十连的也算
QUOTA_PER_TEN = 1980  # 武器申领一次十连花的武库配额


@lru_cache(maxsize=4096)
def ef_pulls_to_up(pity: int, sure: int = EF_SURE) -> float:
    """角色池里垫了 pity 抽，平均还要几抽拿到 UP；最多再抽 sure 次必得。和存着的记录对过：八百多次 UP，差不到百分之二。"""
    waiting, left, average = {pity: 1.0}, 1.0, 0.0  # 垫了几抽、还没拿到 UP 的各有多大可能
    for _ in range(sure):
        average += left
        after = {0: 0.0}
        for missed, share in waiting.items():
            six = 1.0 if missed + 1 >= EF_PITY else EF_CHANCE + EF_STEP * max(0, missed + 1 - EF_SOFT)
            after[0] += share * six * (1 - EF_UP)
            after[missed + 1] = share * (1 - six)
        waiting, left = after, sum(after.values())
    return average


@dataclass(slots=True)
class EfPool:
    """终末地的一个卡池，和一个角色在里面的抽卡。

    paid 是抽数：免费十连不算抽数，也不影响保底，既不推进，出了六星也不重置。六星、UP 和歪的个数含免费十连里出的。
    """

    pool_id: str
    name: str
    pulls: list[Pull]  # 从早到晚
    limit: int  # 最多抽这么多，必出一个六星
    up_six: list[str] = field(default_factory=list)  # UP 的六星，由 mark_ups 填；空的是没有 UP，或者不知道
    banner: str = ""  # 横幅图的地址，由记录页填

    @property
    def newest(self) -> int:
        return self.pulls[-1].ts

    @property
    def total(self) -> int:
        return len(self.pulls)

    @property
    def paid(self) -> int:
        return sum(1 for pull in self.pulls if not pull.is_free)

    @property
    def free(self) -> int:
        return self.total - self.paid

    @property
    def sixes(self) -> int:
        return sum(1 for pull in self.pulls if pull.rarity == EF_SIX)

    @property
    def ups(self) -> int:
        return sum(1 for pull in self.pulls if pull.rarity == EF_SIX and pull.item_id in self.up_six)

    @property
    def spooks(self) -> int:
        return self.sixes - self.ups

    @property
    def pity(self) -> int:
        """只看这个卡池，已经垫了多少抽。"""
        return _missed([self])


def _missed(pools: list[EfPool], *, up: bool = False) -> int:
    """这几个卡池合起来，最后一个付费抽出的六星（up：最后一个付费抽出的 UP）之后又付费抽了多少；没出过就是全部。"""
    last = max((
        pull for pool in pools for pull in pool.pulls
        if pull.rarity == EF_SIX and not pull.is_free and (not up or pull.item_id in pool.up_six)
    ), default=())
    return sum(1 for pool in pools for pull in pool.pulls if not pull.is_free and pull > last)


def _up_average(ups: int, chains: list[list[EfPool]]) -> float | None:
    """平均每个 UP 花了多少付费抽，没有 UP 时为 None。chains 里每组卡池最后一个 UP 之后的抽还没出 UP，不算进去。"""
    if not ups:
        return None
    return sum(sum(pool.paid for pool in pools) - _missed(pools, up=True) for pools in chains) / ups


@dataclass(slots=True)
class EfRecord:
    """一个角色的终末地记录：六种卡池，每种里最近抽过的在前。

    限定寻访的保底在各期之间继承，重构寻访的也是，但两种互不影响：存下的记录里，单看一种没有超过 80 抽不出六星的，
    两种连起来数就有。其余卡池都是自己计自己的。
    """

    special: list[EfPool] = field(default_factory=list)  # 限定寻访
    rerun: list[EfPool] = field(default_factory=list)  # 重构寻访，就是角色的复刻
    joint: list[EfPool] = field(default_factory=list)  # 辉光庆典，也叫联合寻访
    weapon: list[EfPool] = field(default_factory=list)  # 武器申领，含复刻的
    standard: list[EfPool] = field(default_factory=list)  # 常驻，还有认不出种类的
    beginner: list[EfPool] = field(default_factory=list)  # 新手，一共 40 抽

    @property
    def limited(self) -> list[EfPool]:
        """限定池：所有能出限定干员的卡池。"""
        return _newest_first([*self.special, *self.rerun, *self.joint])

    @property
    def chars(self) -> list[EfPool]:
        """角色池：除了武器申领都是。"""
        return [*self.limited, *self.standard, *self.beginner]

    @property
    def pools(self) -> list[EfPool]:
        return [*self.chars, *self.weapon]

    @property
    def paid(self) -> int:
        """总抽数：记录页的 TOTAL 和选卡池的菜单都用它。"""
        return sum(pool.paid for pool in self.pools)

    @property
    def since(self) -> int:
        """最早那一抽的时间。"""
        return min(pool.pulls[0].ts for pool in self.pools)

    @property
    def imported(self) -> int:
        """从小黑盒导入的抽数。"""
        return sum(1 for pool in self.pools for pull in pool.pulls if pull.pos < 0)

    @property
    def limited_spooks(self) -> int:
        return sum(pool.spooks for pool in self.limited if pool.up_six)  # 不知道 UP 的卡池不计歪

    @property
    def limited_ups(self) -> int:
        """付费抽出的 UP 个数。免费十连里出的没有花抽数，算平均时不能算它。"""
        return sum(
            1 for pool in self.limited for pull in pool.pulls
            if pull.rarity == EF_SIX and not pull.is_free and pull.item_id in pool.up_six
        )

    @property
    def limited_up_average(self) -> float | None:
        return _up_average(self.limited_ups, [self.special, self.rerun, *([pool] for pool in self.joint)])

    @property
    def special_pity(self) -> int:
        return _missed(self.special)

    @property
    def rerun_pity(self) -> int:
        return _missed(self.rerun)

    @property
    def weapon_ups(self) -> int:
        return sum(pool.ups for pool in self.weapon)

    @property
    def weapon_spooks(self) -> int:
        return sum(pool.spooks for pool in self.weapon)  # 不知道 UP 的卡池，每个六星都算歪

    @property
    def weapon_up_average(self) -> float | None:
        """各池的保底互不相干，这里仍把它们连起来看：旧卡池里没出 UP 的抽也是花掉了的。"""
        return _up_average(self.weapon_ups, [self.weapon])

    @property
    def weapon_pity(self) -> int:
        """最近抽过的那个武器池的。"""
        return self.weapon[0].pity if self.weapon else 0

    @property
    def standard_pity(self) -> int:
        return self.standard[0].pity if self.standard else 0

    @property
    def standard_average(self) -> float | None:
        """常驻池平均每个付费抽出的六星花了多少抽，现在垫着的不算；没有六星时为 None。"""
        sixes = sum(
            1 for pool in self.standard for pull in pool.pulls if pull.rarity == EF_SIX and not pull.is_free)
        return (sum(pool.paid for pool in self.standard) - self.standard_pity) / sixes if sixes else None

    @property
    def quota_earned(self) -> int:
        return sum(QUOTA_EARNED.get(pull.rarity, 0) for pool in self.chars for pull in pool.pulls)

    @property
    def quota_spent(self) -> int:
        return QUOTA_PER_TEN * sum(_tens(pool) for pool in self.weapon)


def _newest_first(pools: list[EfPool]) -> list[EfPool]:
    return sorted(pools, key=lambda pool: pool.newest, reverse=True)


def _tens(pool: EfPool) -> int:
    """付费十连的次数：同一秒里序号连着的是一次。"""
    tens, following = 0, None
    for pull in pool.pulls:
        if not pull.is_free:
            tens += (pull.ts, pull.pos) != following
            following = (pull.ts, pull.pos + 1)
    return tens


def _kind_of(pool_id: str, item_type: str) -> str:
    """卡池的种类，也是 EfRecord 里放它的地方。有一部分武器池的 id 拼成 wepon。"""
    name = pool_id.lower()
    if item_type == "weapon" or name.startswith(("weapon", "wepon", "rerun_wpn_")):
        return "weapon"
    if name == "beginner":
        return "beginner"
    return next((kind for kind in LIMITED_KINDS if name.startswith(kind)), "standard")


def group_ef_gacha_records(pulls: Iterable[Pull]) -> EfRecord:
    """终末地的记录按卡池分开。UP 要再用 mark_ups 填，和 UP 有关的数在那之前都不对。"""
    kinds: dict[str, list[EfPool]] = defaultdict(list)
    for pool_id, own in _by_pool(pulls).items():
        kind = _kind_of(pool_id, own[0].item_type)
        limit = WEAPON_PITY if kind == "weapon" else EF_PITY
        kinds[kind].append(EfPool(pool_id, own[0].pool_name, sorted(own), limit))
    return EfRecord(**{kind: _newest_first(pools) for kind, pools in kinds.items()})


def mark_ups(record: EfRecord) -> None:
    """填好各卡池的 UP 六星。卡池表里还没有的卡池，用已经填在 up_six 里的（记录页会先去问游戏的卡池页）。

    限定寻访和武器申领只有当期的 UP 算 UP，限定寻访阵容里更早的限定干员算歪。辉光庆典和重构寻访里，
    抽到的每个限定干员都算 UP：在辉光庆典里抽到洁尔佩塔算，抽到常驻的艾尔黛拉不算。
    """
    for pool in (*record.special, *record.rerun, *record.joint, *record.weapon):
        if table := ef_gacha_pool_data.get_pool(pool.pool_id):
            pool.up_six = table.up_six_char_ids
    limited = _limited_operators(record)
    for pool in (*record.rerun, *record.joint):
        table = ef_gacha_pool_data.get_pool(pool.pool_id)
        lineup = [char.id for char in table.all if char.rarity == EF_SIX] if table else []
        pulled = sorted((pull for pull in pool.pulls if pull.rarity == EF_SIX), key=lambda pull: (pull.ts, -pull.pos))
        # 图上 UP 头像照这个先后：当期 UP，阵容，表里还没有阵容时是抽到过的（同一次十连里后出的在前）
        found = dict.fromkeys([*pool.up_six, *lineup, *(pull.item_id for pull in pulled)])
        pool.up_six = [item for item in found if item in limited]


def _limited_operators(record: EfRecord) -> set[str]:
    """限定干员：各期限定寻访和重构寻访的 UP。这个角色抽过的卡池也算上，它可能还没进卡池表。"""
    listed = [
        table.up_six_char_ids for table in ef_gacha_pool_data.pool_table.values()
        if table.pool_gacha_type == "char" and table.pool_type in ("special", "rerun")
    ]
    return set().union(*listed, *(pool.up_six for pool in (*record.special, *record.rerun)))
