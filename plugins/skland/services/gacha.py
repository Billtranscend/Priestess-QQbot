"""抽卡记录按卡池归类，算出各项统计。两款游戏的记录页和欧非榜读记录、认卡池都从这里来。

改自 nonebot-plugin-skland 的 services/gacha.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from functools import lru_cache
from itertools import pairwise
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.selectable import ScalarSelect

from plugins.ark_tables import gacha_table_data
from plugins.skland_pools import ef_gacha_pool_data

from ..model import GachaRecord
from ..schemas.ef_gacha import EfPoolRule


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
    period: int | None = None  # 终末地重构寻访、重构申领的第几期；别的卡池、存得早的和导入的记录没有


PULL_COLUMNS = (
    GachaRecord.gacha_ts, GachaRecord.pos, GachaRecord.pool_id, GachaRecord.pool_name, GachaRecord.item_type,
    GachaRecord.char_id, GachaRecord.char_name, GachaRecord.rarity, GachaRecord.is_new, GachaRecord.is_free,
    GachaRecord.pool_version,
)


async def read_pulls(character_id: int | ScalarSelect[int], session: AsyncSession) -> list[Pull]:
    """一个角色的全部记录，按存下的先后。跨事务时可用子查询核对归属。"""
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
    opened: int  # 开放、结束的时间和规则类型取自卡池表；表里没有的卡池（刚开的）都是 0
    closed: int
    rule: int
    up_six: list[str]  # UP 的六星；没有 UP 的卡池是空的
    pulls: list[Pull]


def ark_ups() -> dict[str, list[str]]:
    """卡池 id → UP 的六星。联合行动、甄选这些卡池没有 upCharInfo，只列出抽得到的干员：那不是 UP。"""
    return {
        detail.gachaPoolId: [
            char_id for group in up.perCharList if group.rarityRank == ARK_SIX for char_id in group.charIdList]
        for detail in gacha_table_data.gacha_details if (up := detail.gachaPoolDetail.detailInfo.upCharInfo)
    }


def group_gacha_records(pulls: Iterable[Pull]) -> list[ArkPool]:
    """明日方舟的记录按卡池分开，最先存下的卡池在前。"""
    known, ups, pools = {table.gachaPoolId: table for table in gacha_table_data.gacha_table}, ark_ups(), []
    for pool_id, own in _by_pool(pulls).items():
        table = known.get(pool_id)
        opened, closed, rule = (table.openTime, table.endTime, table.gachaRuleType) if table else (0, 0, 0)
        pools.append(ArkPool(pool_id, own[0].pool_name, opened, closed, rule, ups.get(pool_id, []), own))
    return pools


# ── 终末地 ─────────────────────────────────────────────────────

EF_SIX = 6
WEAPON = "weapon"
# 角色池 id 的开头 -> 种类（和卡池页的 pool_type 同名）。只在卡池表里还没有这个池、或者读不到种类时用
KIND_STARTS = {"special": "special", "rerun": "rerun", "joint": "extra", "standard": "normal", "beginner": "newbie"}
PLACES = {WEAPON: "weapon", "normal": "standard", "newbie": "beginner"}  # 种类 -> 放在 EfRecord 的哪里；别的都是限定池
RULES = {  # 卡池表里没有的（资料库还没建好、游戏的表换了写法）用这些
    "special": EfPoolRule(shared=True), "rerun": EfPoolRule(name="重构寻访", shared=True),
    "newbie": EfPoolRule(limit=40, most=40), WEAPON: EfPoolRule(limit=40),
}


def kind_of(pool_id: str, item_type: str) -> str:
    """卡池的种类：special、rerun 这些，武器池都是 weapon。先看卡池表，表里没有的看 id 开头，都认不出时是空的。"""
    name, table = pool_id.lower(), ef_gacha_pool_data.get_pool(pool_id)
    if item_type == WEAPON or name.startswith(("weapon", "wepon", "rerun_wpn_")):  # 有一部分武器池的 id 拼成 wepon
        return WEAPON
    if table and table.pool_type:
        return table.pool_type
    return next((kind for start, kind in KIND_STARTS.items() if name.startswith(start)), "")


def rule_of(kind: str, pool_id: str = "") -> EfPoolRule:
    """卡池的规则。表里还没有的卡池，照表里同一种的别的卡池；规则里缺的几项用 RULES 里的。"""
    table, usual = ef_gacha_pool_data.get_pool(pool_id), RULES.get(kind, EfPoolRule())
    same = (other.rule for other in ef_gacha_pool_data.pool_table.values()
            if (WEAPON if other.pool_gacha_type == WEAPON else other.pool_type) == kind)
    listed = table and table.rule or next(filter(None, same), None)
    return usual.model_copy(update=listed.model_dump(exclude_unset=True)) if listed else usual


@lru_cache(maxsize=4096)
def ef_pulls_to_up(pity: int, sure: int, rule: EfPoolRule, up_rate: float) -> float:
    """角色池里垫了 pity 抽，平均还要几抽拿到 UP；最多再抽 sure 次必得，出六星时有 up_rate 的可能是 UP。

    和存着的记录对过：八百多次 UP，差不到百分之二。
    """
    waiting, left, average = {pity: 1.0}, 1.0, 0.0  # 垫了几抽、还没拿到 UP 的各有多大可能
    for _ in range(sure):
        average += left
        after = {0: 0.0}
        for missed, share in waiting.items():
            six = 1.0 if missed + 1 >= rule.limit else rule.chance + rule.step * max(0, missed + 1 - rule.soft)
            after[0] += share * six * (1 - up_rate)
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
    kind: str  # 见 kind_of
    rule: EfPoolRule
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
    def restarts(self) -> set[Pull]:
        """武器池的保底只在一期里有效：重构申领再开一期，从这些抽重新数起。角色池一直连着数，没有这样的抽。"""
        dated = [pull for pull in self.pulls if pull.period] if self.kind == WEAPON else []
        return {pull for before, pull in pairwise(dated) if pull.period != before.period}

    @property
    def pity(self) -> int:
        """只看这个卡池，已经垫了多少抽。"""
        start = max(self.restarts, default=())
        return _missed([replace(self, pulls=[pull for pull in self.pulls if pull >= start])])

    @property
    def quota(self) -> int:
        """角色池送了多少武库配额，免费十连的也算。"""
        each = dict(zip((4, 5, EF_SIX), self.rule.earned))
        return sum(each.get(pull.rarity, 0) for pull in self.pulls)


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


class Carried(NamedTuple):
    """保底在各期之间继承的一种限定池：同一种的连着数，两种之间互不影响。"""

    kind: str
    rule: EfPoolRule
    pools: list[EfPool]  # 最近抽过的在前；没抽过这一种时是空的

    @property
    def pity(self) -> int:
        return _missed(self.pools)


@dataclass(slots=True)
class EfRecord:
    """一个角色的终末地记录，每一类里最近抽过的在前。

    存下的记录里，特许寻访和重构寻访各自连着数都没有超过 80 抽不出六星的，两种连起来数就有。
    """

    limited: list[EfPool] = field(default_factory=list)  # 能出限定干员的：特许寻访、重构寻访、辉光庆典，还有认不出种类的
    weapon: list[EfPool] = field(default_factory=list)  # 武器申领，含复刻的
    standard: list[EfPool] = field(default_factory=list)  # 基础寻访，就是常驻
    beginner: list[EfPool] = field(default_factory=list)  # 启程寻访，就是新手池，抽满就没有了

    @property
    def carried(self) -> list[Carried]:
        """保底在各期之间继承的每一种限定池。特许寻访总在第一个，没抽过也在。"""
        kinds: dict[str, list[EfPool]] = {"special": []}
        for pool in self.limited:
            if pool.rule.shared:
                kinds.setdefault(pool.kind, []).append(pool)
        return [Carried(kind, pools[0].rule if pools else rule_of(kind), pools) for kind, pools in kinds.items()]

    @property
    def chains(self) -> list[list[EfPool]]:
        """限定池按保底连成的各条：继承的一种一条，不继承的一个卡池一条。"""
        return [*(line.pools for line in self.carried), *([pool] for pool in self.limited if not pool.rule.shared)]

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
        return _up_average(self.limited_ups, self.chains)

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
        return sum(pool.quota for pool in self.chars)

    @property
    def quota_spent(self) -> int:
        return sum(pool.rule.cost * _tens(pool) for pool in self.weapon)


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


def group_ef_gacha_records(pulls: Iterable[Pull]) -> EfRecord:
    """终末地的记录按卡池分开。UP 要再用 mark_ups 填，和 UP 有关的数在那之前都不对。"""
    places: dict[str, list[EfPool]] = defaultdict(list)
    for pool_id, own in _by_pool(pulls).items():
        kind = kind_of(pool_id, own[0].item_type)
        pool = EfPool(pool_id, own[0].pool_name, sorted(own), kind, rule_of(kind, pool_id))
        places[PLACES.get(kind, "limited")].append(pool)
    return EfRecord(**{place: _newest_first(pools) for place, pools in places.items()})


def up_pools(record: EfRecord, item_id: str) -> list[EfPool]:
    """当期 UP 是它的卡池，最近抽过的在前。复刻池阵容里带着的别的限定干员不算：那不是他们的池。"""
    def current(pool: EfPool) -> list[str]:
        table = ef_gacha_pool_data.get_pool(pool.pool_id)
        return table.up_six_char_ids if table else pool.up_six

    return [pool for pool in (*record.limited, *record.weapon) if item_id in current(pool)]


def limited_ups() -> set[str]:
    """当过限定 UP 的干员和武器，照卡池表。常设武器池的也在里面：常驻干员的专武只在那里出。"""
    weapons = (table.up_six_char_ids for table in ef_gacha_pool_data.pool_table.values() if table.pool_gacha_type == WEAPON)
    return set().union(*_listed_ups(), *weapons)


def _listed_ups() -> list[list[str]]:
    """表里各个角色池的 UP。不知道 UP 编号的辉光庆典不算：它的 up_six 里也有常驻的。"""
    return [
        table.up_six_char_ids for table in ef_gacha_pool_data.pool_table.values()
        if table.pool_gacha_type == "char" and (table.up_ids or table.pool_type != "extra")
    ]


def mark_ups(record: EfRecord) -> None:
    """填好各卡池的 UP 六星。卡池表里还没有的卡池，用已经填在 up_six 里的（记录页会先去问游戏的卡池页）。

    特许寻访、武器申领和新出的种类只有当期的 UP 算 UP，特许寻访阵容里更早的限定干员算歪。辉光庆典和重构寻访里，
    抽到的每个限定干员都算 UP：在辉光庆典里抽到洁尔佩塔算，抽到常驻的艾尔黛拉不算。
    """
    for pool in (*record.limited, *record.weapon):
        if table := ef_gacha_pool_data.get_pool(pool.pool_id):
            pool.up_six = table.up_six_char_ids
    limited = _limited_operators(record)
    for pool in (pool for pool in record.limited if pool.kind in ("rerun", "extra")):
        table = ef_gacha_pool_data.get_pool(pool.pool_id)
        lineup = [char.id for char in table.all if char.rarity == EF_SIX] if table else []
        pulled = sorted((pull for pull in pool.pulls if pull.rarity == EF_SIX), key=lambda pull: (pull.ts, -pull.pos))
        # 图上 UP 头像照这个先后：当期 UP，阵容，表里还没有阵容时是抽到过的（同一次十连里后出的在前）
        found = dict.fromkeys([*pool.up_six, *lineup, *(pull.item_id for pull in pulled)])
        pool.up_six = [item for item in found if item in limited]


def _limited_operators(record: EfRecord) -> set[str]:
    """限定干员：各个角色池的 UP。这个角色抽过的卡池也算上，它可能还没进卡池表。"""
    return set().union(*_listed_ups(), *(pool.up_six for pool in record.limited if pool.kind != "extra"))
