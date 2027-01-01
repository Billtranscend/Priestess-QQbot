"""终末地欧非榜：限定角色池和武器池两个榜，总榜和近期榜各一份，终末地的图样式（ef_theme）。

卡池的归类、什么算 UP、平均怎么算，都和 /zmd抽卡记录 用同一份（plugins/skland/services/gacha.py），所以数字一致。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import NamedTuple
from zoneinfo import ZoneInfo

from plugins import ef_theme, endfield_wiki
from plugins.endfield_wiki.data import opens_at
from plugins.skland.services.gacha import EF_SIX, EfPool, Pull, group_ef_gacha_records, mark_ups
from plugins.skland_pools import ef_gacha_pool_data, record_page

from .pictures import Look
from .ranking import MIN_UP, Board, Recent, RecentPool, Shown, average_of

WIDTH = 860
SNAPSHOT_VERSION = 5  # 计算方法或 Stat 的字段变了就加一，这样之前保存的数字都不会再用
SOURCE = "数据来自已保存的抽卡记录（00:05–00:40 自动更新，不常玩的人隔几天；不含免费十连和当前垫抽），"
BASIS = f"{SOURCE}至少出过 {MIN_UP} 个 UP 才参与排名"
RECENT_BASIS = f"{SOURCE}在这些池里出过 UP 就参与排名"
SCOPE = "只算最近的 UP 池里的抽数，之前垫的不算"
UNRANKED = "最近的 UP 池里没有出 UP，暂未上榜"


@dataclass
class Stat:
    """一个成员的数字，来自其默认终末地角色保存的记录。"""

    up_avg: float
    up_count: int
    weapon_avg: float
    weapon_up: int
    recent_avg: float = 0.0
    recent_up: int = 0
    recent_weapon_avg: float = 0.0
    recent_weapon_up: int = 0


@dataclass
class Entry(Shown, Stat):
    """榜上的一个人。"""


CHARACTERS = Board(
    pool="角色池",
    target="一个 UP 干员",
    measure="个",
    avg=lambda e: e.up_avg,
    count=lambda e: e.up_count,
    unranked=f"UP 不足 {MIN_UP} 个，暂未上榜",
)
WEAPONS = Board(
    pool="武器池",
    target="一把 UP 武器",
    measure="把",
    avg=lambda e: e.weapon_avg,
    count=lambda e: e.weapon_up,
    unranked=f"UP 不足 {MIN_UP} 把，暂未上榜",
)
RECENT_CHARACTERS = replace(CHARACTERS, avg=lambda e: e.recent_avg, count=lambda e: e.recent_up, least=1, unranked=UNRANKED, by_average=True)
RECENT_WEAPONS = replace(WEAPONS, avg=lambda e: e.recent_weapon_avg, count=lambda e: e.recent_weapon_up, least=1, unranked=UNRANKED, by_average=True)


def pools_key() -> str:
    """卡池、UP、概率和保底的指纹；卡池表还没加载时为空。"""
    tables = ef_gacha_pool_data.pool_table
    if not tables:
        return ""
    # 缺省项会按池种补齐，显式提供的同名字段可能覆盖不同的保底次数。
    said = {
        pool_id: (
            table.pool_gacha_type, table.pool_type, table.up6_name, sorted(table.up_six_char_ids), bool(table.up_ids),
            table.rule.model_dump(exclude_unset=True, exclude={"name"}) if table.rule else None,
        )
        for pool_id, table in tables.items()
    }
    data = json.dumps((said, record_page().numbers), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()[:16]


# ---------------------------------------------------------------- 近期榜算哪些池


class _Opened(NamedTuple):
    """开过的一个 UP 池。"""

    at: datetime
    close: str
    pool: RecentPool
    rerun: bool


def recent_pools() -> Recent:
    """日期和 UP 取自资料库索引的卡池日历，名字和种类取自卡池表；两样都随游戏更新。"""
    now, calendar = datetime.now(ZoneInfo("Asia/Shanghai")), (endfield_wiki._index() or {}).get("calendar") or {}
    dated = sorted(((at, row) for row in calendar.get("pools") or [] if (at := opens_at(row)) and at <= now),
                   key=lambda one: (one[0], one[1]["id"]))
    return {board.pool: _of_this_version(_opened([one for one in dated if one[1]["kind"] == kind]), calendar.get("versions") or [])
            for board, kind in ((CHARACTERS, "char"), (WEAPONS, "weapon"))}


def _opened(dated: list[tuple[datetime, dict]]) -> list[_Opened]:
    """有 UP 的池，最早开的在前。UP 全都在更早的池里当过 UP 的也是复刻：辉光庆典和它的武器池，表里没写成复刻。"""
    found, before = [], set()
    for at, row in dated:
        table, ups = ef_gacha_pool_data.get_pool(row["id"]), row.get("up") or []
        if not table or not ups:
            continue
        # 复刻再开一期用的是同一个编号，只算这一期的抽；维护提前结束时开得比日历早，往前留一天
        since = int((at - timedelta(days=1)).timestamp()) if table.pool_type == "rerun" else 0
        pool = RecentPool(row["id"], f"{table.pool_name}（{'、'.join(ups)}）", since)
        found.append(_Opened(at, row.get("close") or "", pool, table.pool_type == "rerun" or before.issuperset(ups)))
        before.update(ups)
    return found


def _of_this_version(opened: list[_Opened], versions: list[dict]) -> list[RecentPool]:
    """最新的那个新 UP 池，加上同一个版本的另一个：上半只有一个，下半开了才有两个。

    整个版本只有一个新 UP 时，下半开的是复刻，用它补。有没有第二个新 UP，表里要到它开放那天才写，只能从复刻的结束时间看：
    和版本一起结束的占着下半，别的（和上半一起开的，或者开在两个新 UP 中间的）不算。
    """
    latest = opened[::-1]
    newest = next((one for one in latest if not one.rerun), None)
    if newest is None:
        return []
    version = max((row for row in versions if (at := opens_at(row)) and at <= newest.at), key=opens_at, default=None)
    if version is None or _over(version, newest.at):  # 新版本的起止还没收录
        return [newest.pool]
    others = [one for one in latest if one is not newest and one.at >= opens_at(version)]
    second = next((one for one in others if not one.rerun), None) or next(
        (one for one in others if one.at > newest.at and one.close == version.get("close")), None)
    return [one.pool for one in (newest, second) if one]


def _over(version: dict, at: datetime) -> bool:
    try:
        return datetime.strptime(version["close"], "%Y/%m/%d %H:%M:%S") <= at.replace(tzinfo=None)
    except (KeyError, TypeError, ValueError):  # 还没定什么时候结束
        return False


def _in_recent(pools: list[EfPool], chosen: list[RecentPool]) -> tuple[float, int]:
    since = {pool.id: pool.since for pool in chosen}
    return average_of(
        [pull.rarity == EF_SIX and pull.item_id in pool.up_six for pull in pool.pulls if not pull.is_free and pull.ts >= since[pool.pool_id]]
        for pool in pools if pool.pool_id in since)


# ---------------------------------------------------------------- 一个成员的数字


def stat_of(pulls: list[Pull], recent: Recent) -> Stat:
    record = group_ef_gacha_records(pulls)
    mark_ups(record)  # 卡池表里还没有的卡池，记录页会去问游戏它的 UP；这里一次算所有人，不问
    recent_avg, recent_up = _in_recent(record.limited, recent.get(CHARACTERS.pool, []))
    recent_weapon_avg, recent_weapon_up = _in_recent(record.weapon, recent.get(WEAPONS.pool, []))
    return Stat(
        up_avg=record.limited_up_average or 0.0,  # 没有付费 UP 时不上榜（付费 UP 少于 MIN_UP）
        up_count=record.limited_ups,
        weapon_avg=record.weapon_up_average or 0.0,
        weapon_up=record.weapon_ups,
        recent_avg=recent_avg,
        recent_up=recent_up,
        recent_weapon_avg=recent_weapon_avg,
        recent_weapon_up=recent_weapon_up,
    )


# ---------------------------------------------------------------- 图的样式

CSS = """
body { width: %dpx; padding: 20px; }
.ef-sec > h3 { padding: 6px 12px; }
.ef-sec > h3 small, .ef-foot { font-size: 15px; }
.ef-tail .ln { font-size: 17px; }
.ef-head p { word-break: keep-all; text-wrap: balance; }
.mine div { text-wrap: balance; }
.mine span { white-space: nowrap; }
.scope { margin-top: 12px; padding: 9px 14px; background: var(--ef-panel-2); border: 1px solid var(--ef-line); font-size: 17px; line-height: 27px; color: var(--ef-sub); }
.scope em { font-style: normal; font-weight: 700; color: var(--ef-ink); }
.summary { display: flex; gap: 10px; margin-top: 16px; }
.summary div { flex: 1; padding: 8px 12px 10px; background: var(--ef-panel); border: 1px solid var(--ef-line); border-top: 3px solid var(--ef-chip);
  font-size: 17px; white-space: nowrap; color: var(--ef-sub); }
.summary b { display: block; margin-top: 2px; font-family: var(--ef-num); font-weight: 700; font-size: 36px; line-height: 1.05; color: var(--ef-ink); }
.summary div.hl b { display: inline-block; padding: 0 8px; background: var(--ef-yellow); border: 1px solid var(--ef-edge); color: var(--ef-on); }
.mine { position: relative; margin-top: 12px; padding: 11px 10px 11px 18px; background: var(--ef-panel); font-size: 17px; line-height: 27px; }
.mine:before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 4px; background: var(--ef-yellow); }
.mine b { font-family: var(--ef-num); font-weight: 700; font-size: 21px; color: var(--ef-yellow); }
.mine i { font-style: normal; font-family: var(--ef-num); font-weight: 600; font-size: 19px; }
.mine div + div { margin-top: 5px; }
.mine em { font-style: normal; color: var(--ef-sub); }
.pair { display: flex; gap: 10px; align-items: flex-start; }
.pair .ef-sec { flex: 1; min-width: 0; }
table { width: 100%%; border-collapse: collapse; table-layout: fixed; }
td { padding: 7px 8px; border-top: 1px solid var(--ef-line-2); font-size: 18px; white-space: nowrap; }
td.rk { width: 42px; padding-right: 0; }
td.rk span { display: inline-block; width: 28px; height: 28px; line-height: 27px; text-align: center; font-family: var(--ef-num); font-weight: 700;
  font-size: 18px; background: var(--ef-panel-2); border: 1px solid var(--ef-line); }
tr.p1 td.rk span { background: var(--ef-yellow); border-color: var(--ef-edge); color: var(--ef-on); }
tr.p2 td.rk span { background: var(--ef-silver); color: var(--ef-on); border-color: var(--ef-edge); } tr.p3 td.rk span { background: var(--ef-copper); color: #fff; border-color: var(--ef-edge); }
td.nm div { display: flex; align-items: center; min-width: 0; }
td.nm em { font-style: normal; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
td.nm s { text-decoration: none; flex: none; margin-left: 5px; padding: 0 3px; font-size: 14px; font-weight: 400; line-height: 19px;
  color: var(--ef-ink); background: var(--ef-panel); border: 1px solid var(--ef-edge); vertical-align: 2px; }
td.val, td.avg, td.cnt { padding-inline: 0; text-align: right; font-family: var(--ef-num); }
td.val { width: 78px; }
.plain td.val { width: 128px; }
td.val b { font-weight: 700; font-size: 24px; line-height: 1; }
tr.p1 td.val b { background: var(--ef-yellow); padding: 0 4px; color: var(--ef-on); }
td.cnt { width: 62px; padding-right: 12px; font-weight: 600; font-size: 19px; }
td.avg { width: 72px; font-size: 18px; color: var(--ef-sub); }
tr.heads td { padding-block: 7px 5px; border-top: 0; font-family: var(--ef-cjk); font-size: 15px; font-weight: 400; line-height: 1.2; color: var(--ef-sub); }
tr.me td { background: rgba(255, 225, 0, .13); }
tr.me td.nm { font-weight: 700; }
tr.me td:first-child { box-shadow: inset 4px 0 0 var(--ef-edge); }
.how { margin-top: 16px; padding-bottom: 14px; }
.how .eq { padding: 8px 14px 0; font-size: 21px; }
.how math[display="block"] { display: block; text-align: left; margin: 0; }
.how mtext, .how mo, .how mn { font-family: var(--ef-cjk); }
.how p { margin: 12px 14px 0; font-size: 17px; line-height: 1.7; color: var(--ef-sub); }
.how .nums { margin: 10px 14px 0; font-size: 17px; line-height: 1.6; }
.how .nums b { font-family: var(--ef-num); font-size: 20px; }
"""

LOOK = Look(
    css=ef_theme.css() + CSS % WIDTH,
    body="ef",
    sec="ef-sec",
    head=lambda code, title, subtitle, date: ef_theme.head(code, title, subtitle, f"DATE<b>{date}</b>"),
    foot=ef_theme.foot,
    width=WIDTH,
    scale=ef_theme.PAGE_SCALE,
    quality=ef_theme.PAGE_QUALITY,
)
