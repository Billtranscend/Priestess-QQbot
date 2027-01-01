"""明日方舟欧非榜：只有限定寻访一个榜，近期榜是最近开的那一期限定寻访，明日方舟的图样式（ark_theme，和 /卫戍榜 一样）。

计入哪些卡池：只算说明里写明是限定寻访的卡池，UP 名单取自卡池详情。
其余卡池都不算：标准寻访（存下来的记录太少，凑够 4 个 UP 的没几个人）、中坚寻访、联动寻访、联合行动、常驻、
跨年欢庆、定向甄选、归航寻访、新人特惠寻访。
算进来的卡池里，不在这个卡池 UP 名单里的 6★ 都算歪，所以五倍权重的往期限定也是歪。

平均每个 UP 的抽数，和终末地一样（plugins/skland/services/gacha.py 的 EfRecord）：
限定寻访的抽数，减去最后一个 UP 之后的抽数（当前垫抽，还没出 UP），除以 UP 个数。没出 UP 就结束的旧卡池，
抽数照算（已经花掉了）。限定寻访每期单独保底、不继承，和终末地的武器池一样，只扣所有限定寻访里最后一个 UP
之后的抽（这些抽若落在已经结束的一期，其实已经作废，也一并不算）。
免费的抽不算：只能去掉标了 is_free 的行，而森空岛的明日方舟记录不标免费寻访（限定寻访每天的免费单抽
和普通的抽分不开）。小黑盒导入的行（pos < 0；3、4 星是占位行）是真实的抽，照算。

卡池表或卡池详情没加载时什么都不算（NotReady）。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import astuple, dataclass, replace

from plugins import ark_theme
from plugins.ark_tables import LIMITED as LIMITED_GROUP, gacha_table_data
from plugins.skland.services.gacha import ARK_SIX, Pull, ark_ups

from .pictures import Look
from .ranking import MIN_UP, Board, Recent, RecentPool, Shown, average_of

WIDTH = 860
SCALE, QUALITY = 1.5, 80  # 和 /卫戍榜 一样：深色底上的小字，1.25x q65 发虚
SNAPSHOT_VERSION = 4  # 计算方法或 Stat 的字段变了就加一，这样之前保存的数字都不会再用
BASIS = (
    f"数据来自已保存的抽卡记录（00:05–00:40 自动更新，不常玩的人隔几天）；实际平均 = 抽数 ÷ UP 数，没出 UP 就结束的卡池抽数照算，"
    f"最后一个 UP 之后的当前垫抽不算；至少出过 {MIN_UP} 个 UP 才参与排名<br>"
    "大多数人的记录是官方接口给的最近几个月，加上绑定后我保存的；导入过小黑盒的人才有更早的记录"
)
RECENT_BASIS = (
    "数据来自已保存的抽卡记录（00:05–00:40 自动更新，不常玩的人隔几天）；平均抽数 = 抽数 ÷ UP 数，最后一个 UP 之后的抽不算；"
    "在这一期里出过 UP 就参与排名"
)
SCOPE = "只算最近一期限定寻访里的抽数"


@dataclass
class Stat:
    """一个成员的数字，来自其默认明日方舟角色保存的记录。"""

    limited_avg: float
    limited_up: int
    recent_avg: float = 0.0
    recent_up: int = 0


@dataclass
class Entry(Shown, Stat):
    """榜上的一个人。"""


LIMITED = Board(
    pool="限定寻访",
    target="一个 UP 干员",
    measure="个",
    avg=lambda e: e.limited_avg,
    count=lambda e: e.limited_up,
    unranked=f"UP 不足 {MIN_UP} 个，暂未上榜",
)
RECENT_LIMITED = replace(LIMITED, avg=lambda e: e.recent_avg, count=lambda e: e.recent_up, least=1, unranked="最近一期里没有出 UP，暂未上榜",
                         by_average=True)


def role_name(nickname: str) -> str:
    """游戏里的名字去掉 # 后面的编号：带着编号，榜上一格放不下几个字。"""
    return re.sub(r"#\d+$", "", nickname.strip())


# ---------------------------------------------------------------- 计入的卡池


def counted() -> dict[str, tuple[str, ...]]:
    """与记录页共用修正后的组名；同一批表只整理一次名单。"""
    rules = gacha_table_data.rules
    if rules.counted is None:
        ups = ark_ups()
        rules.counted = {
            pool.gachaPoolId: tuple(ups[pool.gachaPoolId]) for pool in rules.pools
            if ups.get(pool.gachaPoolId) and rules.get(pool.gachaPoolId, pool.gachaRuleType).group == LIMITED_GROUP
        }
    return rules.counted


def pools_key() -> str:
    """计入的卡池、UP、六星概率和保底的指纹；卡池表还没加载时为空。"""
    pools = counted()
    if not pools:
        return ""
    rules = gacha_table_data.rules
    said = {}
    for pool in rules.pools:
        pool_id = pool.gachaPoolId
        if pool_id in pools:
            rule = rules.get(pool_id, pool.gachaRuleType)
            said[pool_id] = sorted(pools[pool_id]), rule.shared, astuple(rule.odds)
    # 概率表与保底说明不一致时，解析出的规则会退回默认值，仍要认出概率表的变化。
    rates = {}
    for detail in rules.details:
        pool_id = detail.gachaPoolId
        if pool_id in pools and (available := detail.gachaPoolDetail.detailInfo.availCharInfo):
            rates[pool_id] = [row.totalPercent for row in available.perAvailList if row.rarityRank == ARK_SIX]
    return hashlib.sha256(json.dumps((said, rates), sort_keys=True).encode()).hexdigest()[:16]


def recent_pools() -> Recent:
    """最近开的那一期：限定寻访三个月左右才有一期，再往前的算不上近期。"""
    pools, now = counted(), time.time()
    opened = [pool for pool in gacha_table_data.rules.pools if pool.gachaPoolId in pools and pool.openTime <= now]
    newest = max(opened, key=lambda pool: pool.openTime, default=None)
    if newest is None:
        return {}
    known = gacha_table_data.operator_catalog.by_id
    names = "、".join(known[char_id].name for char_id in pools[newest.gachaPoolId] if char_id in known)
    return {LIMITED.pool: [RecentPool(newest.gachaPoolId, newest.gachaPoolName + (f"（{names}）" if names else ""), newest.openTime)]}


# ---------------------------------------------------------------- 一个成员的数字


def stat_of(pulls: list[Pull], recent: Recent) -> Stat:
    """所有限定寻访连着数，算到最后一个 UP 为止；近期榜只数选中的那一期。没有 UP 时平均是 0。"""
    pools = counted()
    limited = sorted(pull for pull in pulls if pull.pool_id in pools and not pull.is_free)
    up = [pull.rarity == ARK_SIX and pull.item_id in pools[pull.pool_id] for pull in limited]
    chosen = {pool.id for pool in recent.get(LIMITED.pool, [])}
    return Stat(*average_of([up]), *average_of([[hit for pull, hit in zip(limited, up) if pull.pool_id in chosen]]))


# ---------------------------------------------------------------- 图的样式：/卫戍榜 的部件，同样的排版


def head(code: str, title: str, subtitle: str, date: str) -> str:
    return (
        '<div class="ak-head"><span class="ak-corner tl"></span><span class="ak-corner br"></span>'
        f'<div class="code">DATE<b>{date}</b></div><div class="k">{code}</div><h1>{title}</h1><p>{subtitle}</p></div>'
    )


CSS = """
body { width: %dpx; padding: 20px; }
.ak-sec > h3 small, .ak-foot { font-size: 15px; }
.ak-head { padding-right: 150px; }
.ak-head p { font-size: 17px; }
.ak-head p { word-break: keep-all; text-wrap: balance; }
.mine div { text-wrap: balance; }
.mine span { white-space: nowrap; }
.ak-head .code { font-size: 15px; }
.scope { margin-top: 12px; padding: 9px 14px; background: var(--ak-panel-2); border: 1px solid var(--ak-line); font-size: 17px; line-height: 27px; color: var(--ak-sub); }
.scope em { font-style: normal; font-weight: 700; color: #fff; }
.summary { display: flex; gap: 10px; margin-top: 16px; }
.summary div { flex: 1; position: relative; background: var(--ak-panel); border: 1px solid var(--ak-line); padding: 9px 12px 10px;
  font-size: 17px; white-space: nowrap; font-weight: 700; color: var(--ak-sub); }
.summary div:before { content: ""; position: absolute; left: -1px; top: -1px; width: 26px; height: 3px; background: var(--ak-blue); }
.summary b { display: block; margin-top: 2px; font-family: var(--ak-num); font-size: 34px; line-height: 1.1; color: #fff; }
.summary div.hl b { color: var(--ak-yellow); }
.mine { position: relative; margin-top: 12px; padding: 11px 10px 11px 18px; background: #101012; border: 1px solid var(--ak-line); font-size: 17px; line-height: 27px; color: var(--ak-ink); }
.mine:before { content: ""; position: absolute; left: -1px; top: -1px; bottom: -1px; width: 6px; background: var(--ak-blue); }
.mine b { font-family: var(--ak-num); font-weight: 700; font-size: 23px; color: var(--ak-yellow); padding: 0 2px; }
.mine i { font-style: normal; font-family: var(--ak-num); font-weight: 600; font-size: 21px; color: #fff; }
.mine div + div { margin-top: 5px; }
.mine em { font-style: normal; color: var(--ak-sub); }
.pair { display: flex; gap: 10px; align-items: flex-start; }
.pair .ak-sec { flex: 1; min-width: 0; }
.unlucky > h3:before { background: var(--ak-red); }
table { width: 100%%; border-collapse: collapse; table-layout: fixed; }
td { padding: 7px 8px; border-top: 1px solid var(--ak-line); font-size: 18px; white-space: nowrap; }
td.rk { width: 44px; padding-right: 0; }
td.rk span { display: inline-block; width: 30px; height: 28px; line-height: 27px; text-align: center; font-family: var(--ak-num); font-weight: 700;
  font-size: 18px; color: var(--ak-sub); background: var(--ak-panel-2); border: 1px solid var(--ak-line-2); }
tr.p1 td.rk span { background: var(--ak-yellow); color: #111; border-color: var(--ak-yellow); }
tr.p2 td.rk span { background: #c9ced6; color: #111; border-color: #c9ced6; }
tr.p3 td.rk span { background: #c8794a; color: #fff; border-color: #c8794a; }
td.nm { color: #fff; font-weight: 700; }
td.nm div { display: flex; align-items: center; min-width: 0; }
td.nm em { font-style: normal; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
td.nm s { text-decoration: none; flex: none; margin-left: 5px; padding: 0 3px; font-size: 14px; font-weight: 400; line-height: 19px;
  color: #fff; background: var(--ak-blue-2); border: 1px solid var(--ak-blue); vertical-align: 2px; }
td.val, td.avg, td.cnt { padding-inline: 0; text-align: right; font-family: var(--ak-num); }
td.val { width: 78px; color: #fff; }
.plain td.val { width: 128px; }
td.val b { font-weight: 700; font-size: 24px; line-height: 1; }
tr.p1 td.val b { color: var(--ak-yellow); }
td.cnt { width: 62px; padding-right: 12px; font-weight: 600; font-size: 19px; color: var(--ak-ink); }
td.avg { width: 72px; font-size: 18px; color: var(--ak-sub); }
tr.heads td { padding-block: 7px 5px; border-top: 0; font-family: var(--ak-cjk); font-size: 15px; font-weight: 400; line-height: 1.2; color: var(--ak-sub); }
tr.me td { background: rgba(28, 167, 230, .16); }
tr.me td:first-child { box-shadow: inset 4px 0 0 var(--ak-blue); }
.how { margin-top: 16px; padding-bottom: 14px; }
.how .eq { padding: 8px 14px 0; font-size: 21px; color: #fff; }
.how math[display="block"] { display: block; text-align: left; margin: 0; }
.how mtext, .how mo, .how mn { font-family: var(--ak-cjk); }
.how p { margin: 12px 14px 0; font-size: 17px; line-height: 1.7; color: var(--ak-sub); }
.how .nums { margin: 10px 14px 0; font-size: 17px; line-height: 1.6; color: var(--ak-sub); }
.how .nums b { font-family: var(--ak-num); font-size: 20px; color: var(--ak-yellow); }
"""

LOOK = Look(
    css=ark_theme.css() + CSS % WIDTH,
    body="ak",
    sec="ak-sec",
    head=head,
    foot=ark_theme.foot,
    width=WIDTH,
    scale=SCALE,
    quality=QUALITY,
)
