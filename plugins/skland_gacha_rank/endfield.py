"""终末地欧非榜：限定角色池和武器池两个榜，终末地的图样式（ef_theme）。

卡池的归类、什么算 UP、平均怎么算，都和 /zmd抽卡记录 用同一份（plugins/skland/services/gacha.py），所以数字一致。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from plugins import ef_theme
from plugins.skland.services.gacha import Pull, group_ef_gacha_records, mark_ups
from plugins.skland_pools import ef_gacha_pool_data

from .pictures import Look
from .ranking import MIN_UP, Board, Shown

WIDTH = 860
SNAPSHOT_VERSION = 4  # 计算方法或 Stat 的字段变了就加一，这样之前保存的数字都不会再用
BASIS = f"数据来自已保存的抽卡记录（00:05–00:40 自动更新，不常玩的人隔几天；不含免费十连和当前垫抽），至少出过 {MIN_UP} 个 UP 才参与排名"


@dataclass
class Stat:
    """一个成员的数字，来自其默认终末地角色保存的记录。"""

    up_avg: float
    up_count: int
    weapon_avg: float
    weapon_up: int


@dataclass
class Entry(Shown, Stat):
    """榜上的一个人。"""


CHARACTERS = Board(
    pool="角色池",
    target="一个 UP 干员",
    measure="个",
    avg=lambda e: e.up_avg,
    count=lambda e: e.up_count,
)
WEAPONS = Board(
    pool="武器池",
    target="一把 UP 武器",
    measure="把",
    avg=lambda e: e.weapon_avg,
    count=lambda e: e.weapon_up,
)


def pools_key() -> str:
    """卡池表所认定的 UP、保底带不带到下一期的指纹；还没加载时为空。"""
    tables = ef_gacha_pool_data.pool_table
    if not tables:
        return ""
    said = sorted(
        (pool_id, str(table.pool_type), str(table.up6_name or ""), sorted(table.up_six_char_ids), bool(table.rule and table.rule.shared))
        for pool_id, table in tables.items())
    return hashlib.sha256(json.dumps(said, ensure_ascii=False).encode()).hexdigest()[:16]


def stat_of(pulls: list[Pull]) -> Stat:
    record = group_ef_gacha_records(pulls)
    mark_ups(record)  # 卡池表里还没有的卡池，记录页会去问游戏它的 UP；这里一次算所有人，不问
    return Stat(
        up_avg=record.limited_up_average or 0.0,  # 没有付费 UP 时不上榜（付费 UP 少于 MIN_UP）
        up_count=record.limited_ups,
        weapon_avg=record.weapon_up_average or 0.0,
        weapon_up=record.weapon_ups,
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
tr:first-child td { border-top: 0; }
td.rk { width: 42px; padding-right: 0; }
td.rk span { display: inline-block; width: 28px; height: 28px; line-height: 27px; text-align: center; font-family: var(--ef-num); font-weight: 700;
  font-size: 18px; background: var(--ef-panel-2); border: 1px solid var(--ef-line); }
tr:nth-child(1) td.rk span { background: var(--ef-yellow); border-color: var(--ef-edge); color: var(--ef-on); }
tr:nth-child(2) td.rk span { background: var(--ef-silver); color: var(--ef-on); border-color: var(--ef-edge); } tr:nth-child(3) td.rk span { background: var(--ef-copper); color: #fff; border-color: var(--ef-edge); }
td.nm div { display: flex; align-items: center; min-width: 0; }
td.nm em { font-style: normal; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
td.nm s { text-decoration: none; flex: none; margin-left: 5px; padding: 0 3px; font-size: 14px; font-weight: 400; line-height: 19px;
  color: var(--ef-ink); background: var(--ef-panel); border: 1px solid var(--ef-edge); vertical-align: 2px; }
td.val { width: 98px; padding-inline: 0; text-align: right; font-family: var(--ef-num); font-weight: 700; font-size: 24px; line-height: 1; }
td.val small { font-family: var(--ef-cjk); font-size: 15px; color: var(--ef-sub); font-weight: 400; margin-left: 2px; }
tr:nth-child(1) td.val b { font-weight: 700; background: var(--ef-yellow); padding: 0 4px; color: var(--ef-on); }
td.val b { font-weight: 700; }
td.cnt { width: 98px; text-align: right; font-size: 15px; color: var(--ef-sub); line-height: 1.25; }
td.cnt small { display: block; font-size: 14px; }
td.cnt b { font-family: var(--ef-num); font-weight: 600; font-size: 18px; color: var(--ef-ink); margin-right: 2px; }
tr.me td { background: rgba(255, 225, 0, .13); }
tr.me td.nm { font-weight: 700; }
tr.me td:first-child { box-shadow: inset 4px 0 0 var(--ef-edge); }
.how { margin-top: 16px; padding-bottom: 14px; }
.how .eq { padding: 8px 14px 0; font-size: 21px; }
.how math[display="block"] { display: block; text-align: left; margin: 0; }
.how mtext, .how mo, .how mn { font-family: var(--ef-cjk); }
.how p { margin: 12px 14px 0; font-size: 17px; line-height: 1.7; color: var(--ef-sub); }
.how .nums { margin: 10px 14px 0; display: flex; justify-content: space-between; gap: 12px; font-size: 17px; }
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
