"""两款游戏共用的欧非榜部分：怎么排名、谁上榜，以及在指令之间保存的数字。

排名：总榜按欧气排（Luck），近期榜每人只有几个 UP，直接按平均几抽一个 UP 排；UP 少于 Board.least 个的人不参与排名。
谁上榜、用什么名字：entries_of。

近期榜只看最近开的 UP 池（每款游戏的 recent_pools），每个池从头数起：之前垫的不算，成员能和自己的抽卡记录对上。

统计所有人意味着要读每一条保存的记录（成员多时有上百万行），一条指令根本吃不消。所以每个成员的
数字会保存下来（插件数据目录里每款游戏一个文件，以及内存里），连同算出它们所依据的东西：角色、
记录条数、最新一条记录。一条指令只向数据库要每个成员的这三项，只重算有变化的人。什么算 UP 取决于
卡池表，而卡池表随游戏更新变化：保存的数字带着卡池表的指纹，指纹不同时所有人都重算（而且每晚
无论如何重算一次）；卡池表没加载时什么都不算。近期榜算哪几个池也在指纹里，新池一开就换。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Collection, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from loguru import logger
from sqlalchemy import exists, func, select

from plugins.shared import write_json
from plugins.skland.model import CharacterDefault, GachaRecord
from plugins.skland.services.gacha import PULL_COLUMNS, Pull
from priestess.database import get_session

if TYPE_CHECKING:
    from .pictures import Look

MIN_UP = 4  # 总榜：UP 少于这个数，样本太小，不参与排名（设成 2 时会让一对特别欧或特别非的人登顶）
NAMELESS = "未命名"  # 不知道名字的游戏角色
REFRESH_AFTER = 600  # 保存的数字用多少秒后，再去核对一次保存的记录
LATE_ROWS = 20_000  # 先领了编号的事务可能后提交：找新记录时往回多看这么多行
CHUNK = 4  # 一次读取并计算记录的成员数；中间机器人可以回应别人，设大了每次就占用得久

Signature = tuple[int, int, int]  # 成员的数字是依据什么算的：默认角色、记录条数、最新一条记录
Kept = dict[int, tuple[Signature, Any]]  # 成员（机器人自己的用户 id）-> 数字所依据的东西，以及数字


class RecentPool(NamedTuple):
    """近期榜算的一个卡池。"""

    id: str
    label: str  # 图上写的：卡池名和 UP
    since: int  # 从这一秒起的抽才算：同一个编号可能再开一期


Recent = dict[str, list[RecentPool]]  # Board.pool -> 近期榜算的卡池，最新的在前


def average_of(pools: Iterable[list[bool]]) -> tuple[float, int]:
    """（平均多少抽出一个 UP，UP 几个）。pools：每个池里按先后的付费抽，是不是 UP；各池最后一个 UP 之后的抽不算。"""
    spent = ups = 0
    for pulls in pools:
        if hits := [n for n, up in enumerate(pulls, 1) if up]:
            spent, ups = spent + hits[-1], ups + len(hits)
    return (spent / ups if ups else 0.0), ups


@dataclass
class Shown:
    """榜上的一个人除了数字以外的部分；每款游戏的 Entry 是它和该游戏 Stat 的组合。"""

    owner: int = 0  # 哪个成员
    name: str = NAMELESS
    local: bool = False  # 是显示榜单的这个群的成员


@dataclass(frozen=True)
class Board:
    pool: str  # 角色池 / 武器池 / 限定寻访
    target: str  # 一个 UP 指什么，带量词
    measure: str
    avg: Callable[[Any], float]
    count: Callable[[Any], int]
    least: int = MIN_UP  # UP 不少于这么多个才参与排名
    unranked: str = ""  # 有记录、没上榜的人看到的原因
    by_average: bool = False  # 不算欧气，按平均抽数排

    def luck(self, entries: list) -> Luck:
        """上榜所有人的平均和波动，欧气的两个基准。"""
        eligible = [e for e in entries if self.count(e) >= self.least]
        ups = sum(self.count(e) for e in eligible)
        if not ups:
            return Luck(0.0, 1.0)
        mean = sum(self.avg(e) * self.count(e) for e in eligible) / ups
        spread = (sum(self.count(e) * (self.avg(e) - mean) ** 2 for e in eligible) / len(eligible)) ** 0.5
        return Luck(mean, spread or 1.0)

    def ranked(self, entries: list) -> list:
        """最欧的在前，一样时 UP 多的在前；UP 少于 least 的不参与排名。"""
        luck = self.luck(entries)
        return sorted((e for e in entries if self.count(e) >= self.least), key=lambda e: (-self.score(e, luck), -self.count(e)))

    def score(self, entry: Any, luck: Luck) -> float:
        """排名的依据，越大越欧。"""
        return -self.avg(entry) if self.by_average else luck.of(self.avg(entry), self.count(entry))


@dataclass(frozen=True)
class Luck:
    """欧气 =（全服平均 − 他的平均）× √UP 数 ÷ 正常波动。

    只按平均数排，两端全是 UP 刚够 MIN_UP 的人：UP 少，平均数本来就忽高忽低。乘上 √UP 数，二十个 UP
    一直比平均少用二十多抽，和四个 UP 平均少用六十抽一样难得；再除以正常波动，0 是平均水平，
    +2 以上已经很少见，+3 以上极少见，负数同理是非（抽卡有保底，两头并不对称，所以只说“很少见”，
    不说几里挑一）。同一个 UP 数时，顺序和按平均数排一样。
    """

    mean: float  # 上榜所有人合起来，平均多少抽出一个 UP
    spread: float  # 出一个 UP 要多少抽，平时上下差多少（由上榜所有人的数字估出）

    def of(self, avg: float, count: int) -> float:
        return (self.mean - avg) * count**0.5 / self.spread


def luck_text(value: float) -> str:
    """欧气写出来的样子：+2.4、−1.3（用真正的减号，和加号一样宽）；四舍五入后是零的写 0.0，不带正负号。"""
    text = f"{value:+.1f}"
    return "0.0" if text in ("+0.0", "-0.0") else text.replace("-", "−")


def entries_of(stats: dict[int, Any], here: dict[int, str], roles: dict[int, str], left: Collection[int], entry: type) -> list:
    """要排名的成员：有数字、现在还绑着这款游戏的角色、且没有选择退出的所有人。

    here：本群的成员 -> 他在群里的名字，私聊里没有；roles：现在有默认角色的成员 -> 角色名，解绑、被封禁的人马上就不在里面，
    保存的数字要过一会儿才没有；left：退出了的成员；entry：这款游戏的 Entry。
    """
    return [entry(**asdict(stat), owner=owner, name=here.get(owner) or roles[owner].strip() or NAMELESS,
                  local=owner in here)
            for owner, stat in stats.items() if owner in roles and owner not in left]


# ---------------------------------------------------------------- 所有人的数字，在指令之间保存


class NotReady(Exception):
    """卡池表还没加载：判断不了什么算 UP，所以什么都不算。"""


def load_snapshot(path: Path, version: int, stat: type) -> tuple[str, Kept]:
    """磁盘上保存的数字，以及计算时所依据的卡池表指纹；没有保存、或是按别的规则算的，就什么都不返回。"""
    try:
        saved = json.loads(path.read_text("utf-8"))
        if saved.get("version") != version:
            return "", {}
        return str(saved["pools"]), {int(owner): ((role, count, newest), stat(*numbers)) for owner, (role, count, newest, *numbers) in saved["members"].items()}
    except FileNotFoundError:
        return "", {}
    except Exception as e:  # 宁可重算也不信它
        logger.warning(f"Gacha leaderboard: the kept numbers in {path.name} could not be read ({type(e).__name__}); everyone is counted again")
        return "", {}


def save_snapshot(kept: Kept, pools: str, path: Path, version: int) -> None:
    members = {str(owner): [*signature, *asdict(stat).values()] for owner, (signature, stat) in kept.items()}
    write_json(path, {"version": version, "pools": pools, "members": members})


def stale(roles: dict[int, int], latest: dict[int, int], kept: Kept) -> list[int]:
    """需要（重新）计算数字的成员：新成员，换了角色的，有新记录的。roles：成员 -> 角色；latest：近来有新记录的角色 -> 最新一条。"""
    return [owner for owner, role in roles.items()
            if owner not in kept or kept[owner][0][0] != role or latest.get(role, 0) > kept[owner][0][2]]


@dataclass(eq=False)
class Game:
    """一款游戏的欧非榜：从记录算数字的规则、它的榜、保存数字和退出名单的文件、图的样式和文字，
    以及保存的数字本身（kept 等，在指令之间留在内存里）。"""

    app_code: str  # 默认角色表（skland_character_default）里的游戏
    name: str  # 终末地 / 明日方舟
    code: str  # 图上的英文名
    command: str  # 也用来退出和加入
    boards: tuple[Board, ...]  # 第一个是主榜：上面一个人都没有时不出图
    recent_boards: tuple[Board, ...]  # 近期榜，同上
    stat: type  # 一个成员的数字
    entry: type  # 数字加上显示用的部分（Shown）
    count: Callable[[list[Pull], Recent], Any]  # 一个成员保存的记录，和近期榜算的卡池 -> 他的数字
    pools_key: Callable[[], str]  # 卡池表所认定的 UP 的指纹；还没加载时为空
    recent_pools: Callable[[], Recent]  # 现在近期榜算哪几个池
    snapshot: Path
    version: int  # 计算方法或 Stat 的字段变了就加一，这样之前保存的数字都不会再用
    optout: Path  # 退出了这款游戏欧非榜的成员
    look: Look
    basis: str  # 图的页脚第一段：数据从哪来、怎么算
    recent_basis: str  # 近期榜的
    scope: str  # 近期榜的副标题：算的是哪些抽
    empty: str  # 主榜上还没有人时说的话
    log: str  # 日志里的名字
    role_name: Callable[[str], str]  # 游戏角色名在榜上显示的样子
    kept_pools: str = field(default="", init=False)  # 数字计算时所依据的卡池表指纹
    kept: Kept = field(default_factory=dict, init=False)
    recent: Recent = field(default_factory=dict, init=False)  # 保存的数字里，近期榜算的是哪几个池；核对过一次才有
    checked_at: float | None = field(default=None, init=False)  # 上次拿保存的数字核对记录时的 time.monotonic()
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

    def __post_init__(self) -> None:
        self.kept_pools, self.kept = load_snapshot(self.snapshot, self.version, self.stat)

    def _of_default_roles(self, *columns):
        """对每个成员默认角色保存的记录做的查询。"""
        return (
            select(*columns)
            .join(GachaRecord, GachaRecord.character_id == CharacterDefault.character_id)
            .where(CharacterDefault.app_code == self.app_code)
        )

    async def refresh(self, everyone: bool = False) -> None:
        """让保存的数字跟上保存的记录；`everyone` 为真时所有成员都重算。调用时须持有 lock。"""
        pools = self.pools_key()
        if not pools:
            raise NotReady
        recent = self.recent_pools()
        pools = " ".join([pools, *(f"{pool.id}@{pool.since}" for chosen in recent.values() for pool in chosen)])
        everyone = everyone or pools != self.kept_pools
        async with get_session() as session:
            roles = dict((await session.execute(
                select(CharacterDefault.owner_id, CharacterDefault.character_id)
                .where(CharacterDefault.app_code == self.app_code, exists().where(GachaRecord.character_id == CharacterDefault.character_id))
            )).all())
            since = max((newest for (_, _, newest), _ in self.kept.values()), default=0) - LATE_ROWS
            latest = {} if everyone else dict((await session.execute(
                select(GachaRecord.character_id, func.max(GachaRecord.id)).where(GachaRecord.id > since).group_by(GachaRecord.character_id)
            )).all())
        todo = [*roles] if everyone else stale(roles, latest, self.kept)
        gone = [owner for owner in self.kept if owner not in roles]
        for owner in gone:
            del self.kept[owner]
        started, self.checked_at = time.monotonic(), None  # 数到一半出错的话，下一条指令得重新核对
        for at in range(0, len(todo), CHUNK):
            chunk = todo[at : at + CHUNK]
            query = self._of_default_roles(CharacterDefault.owner_id, GachaRecord.id, *PULL_COLUMNS)
            async with get_session() as session:
                found = (await session.execute(query.where(CharacterDefault.owner_id.in_(chunk)))).all()
            pulls: dict[int, list[Pull]] = {}
            newest: dict[int, int] = {}
            for owner, number, *pull in found:
                pulls.setdefault(owner, []).append(Pull(*pull))
                newest[owner] = max(number, newest.get(owner, 0))
            for owner, theirs in pulls.items():
                self.kept[owner] = ((roles[owner], len(theirs), newest[owner]), self.count(theirs, recent))
            await asyncio.sleep(0)  # 长时间的计算不能让机器人没法回应
        self.checked_at, self.recent = time.monotonic(), recent
        if todo or gone or pools != self.kept_pools:
            save_snapshot(self.kept, pools, self.snapshot, self.version)
        self.kept_pools = pools
        if len(todo) > CHUNK:
            logger.info(f"{self.log}: counted {len(todo)} of {len(roles)} members in {time.monotonic() - started:.0f}s")

    async def stats(self, asker: int | None = None) -> dict[int, Any]:
        """每个成员的数字；保存的超过 REFRESH_AFTER 秒、或者查询的人（所有者 id）自己的记录或默认角色变了时，先核对一次。

        只看查询的人：别人的变化照旧最多晚 REFRESH_AFTER 秒，他自己刚同步、导入或换了角色，马上就能看到。"""
        async with self.lock:
            if changed := await self._changed(asker):
                if asker in self.kept:  # 只少了几条的（导入重建过）没有新记录，refresh 看不出来
                    self.kept[asker] = (0, 0, 0), self.kept[asker][1]
            if changed or self.checked_at is None or time.monotonic() - self.checked_at > REFRESH_AFTER:
                await self.refresh()
            return {owner: stat for owner, (_, stat) in self.kept.items()}

    async def _changed(self, owner: int | None) -> bool:
        """这个成员现在的默认角色和记录，和保存数字时的还一样吗（只查他一个人，很快）。"""
        if owner is None:
            return False
        async with get_session() as session:
            row = (
                await session.execute(
                    self._of_default_roles(CharacterDefault.character_id, func.count(GachaRecord.id), func.max(GachaRecord.id))
                    .where(CharacterDefault.owner_id == owner)
                    .group_by(CharacterDefault.character_id)
                )
            ).first()
        kept = self.kept.get(owner)
        return (tuple(row) if row is not None else None) != (tuple(kept[0]) if kept is not None else None)
