"""/zmd开盒 的图：给手机看的窄页，按屏幕宽度显示时不放大也读得清。

首页是账号概况和练度最高的一页干员；翻页、筛选时只有干员；未拥有的下面还有武器。
"""

from __future__ import annotations

import re
import time
from collections import Counter
from datetime import datetime
from html import escape
from pathlib import Path

from plugins import ef_theme
from plugins import endfield_wiki as wiki
from plugins.endfield_wiki.data import element_icon_url, item_icon_url, profession_icon_url
from plugins.endfield_wiki.facts import WORDS, Limits, limits, words
from plugins.open_box import COUNT, PAGE, UNOWNED
from plugins.skland.schemas.ef_card import Domain, EndfieldCard, Equip, Operator, PlayerBase, Weapon

from .missing import Missing, MissingOperator, MissingWeapon
from .money import KINDS, Held
from .query import ELEMENTS, PROFESSIONS, OperatorQuery, rarity_of, skill_levels

WIDTH = 1000
HIDDEN = "***"
QUALITY = 55  # 晚上往 QQ 上传慢，等待时间取决于大小
PER_PAGE = 20  # 按屏幕宽度看，首页约一屏多一点，后面的页不到一屏
WEAPONS_PER_PAGE = 32  # 未拥有的武器，八排：大多数人缺的一页放得下
SUITS = 2  # 装备旁边只有两行的位置
LONG_NAME = 5  # 名字比这么多个字还长就小一号，不碰到右边的潜能
LONG_SUIT = 4  # 套装名比这么多个汉字还长就小一号，不伸出格子

NO_WEAPON = "未装备武器"
NO_GEAR = "未穿装备"
NO_SUIT = "未成套"
ORDER = "练度高的在前"
LACK_OPERATORS = "还差 {} 位"
LACK_WEAPONS = "{}还差 {} 把"
LACK_BOTH = "差 {} 位干员、{} 把武器"
WEAPONS_UNREAD = "这次没读到，请稍后再试"
FULL = "已回满"
FULL_IN = "{}小时{}分后回满"
CONTROL_CENTER = 0  # 总控中枢在 spaceShip 里的房间类型
UNKNOWN_REGION = "未知据点"
SLOTS = ("bodyEquip", "armEquip", "firstAccessory", "secondAccessory")

PLAIN_COLOR = "#7d7d7d"  # 认不出稀有度时
ICONS = Path(__file__).with_name("icons")
ELEMENT_ICON = dict(zip(ELEMENTS, ("fire", "cryst", "pulse", "natural", "physical")))
PROFESSION_ICON = dict(zip(PROFESSIONS, ("striker", "guard", "defender", "vanguard", "caster", "supporter")))
MODEL = re.compile(r"·(.型)$")  # 几件装备用同一张图，名字只差这个型号

# 游戏里的潜能标：同一条边转五次拼成五角星，每一潜点亮一条，按这个先后；边画在以星星正中为原点、半径 100 的圆里
STAR_EDGE = "-57,17.5 63,17.5 97,36.5 -23,36.5"
STAR_TURNS = (-144, 144, 72, 0, -72)

CSS = """
body { width: %dpx; padding: 0 24px 24px; }
img { display: block; object-fit: contain; }
i, s, u, em { font-style: normal; text-decoration: none; }
.ph { background: var(--ef-chip); }
.strip { display: block; height: 4px; background: var(--ef-strip); }

/* 页头：UID 单独放大，别人要照着它核对、加好友 */
.hero { position: relative; display: flex; gap: 22px; padding: 28px 0 20px 18px; }
.hero:before { content: ""; position: absolute; right: -24px; top: 0; width: 420px; height: 330px;  /* 官网背景上的大圆 */
  background: radial-gradient(circle at 266px 118px, transparent 236px, rgba(255, 255, 255, .10) 237px 238px, transparent 239px 262px,
    rgba(255, 255, 255, .05) 263px 270px, transparent 271px); -webkit-mask-image: linear-gradient(#000 40%%, transparent 96%%); }
.hero > * { position: relative; }
.hero .me { flex: none; align-self: flex-start; width: 122px; background: #fff; }
.hero .me img, .hero .me .ph { width: 122px; height: 122px; }
.hero .me .strip { height: 6px; }
.hero section { flex: 1; min-width: 0; }
.hero h1 { margin-top: 4px; font-size: 42px; line-height: 52px; font-weight: 900; overflow-wrap: anywhere; }
.uid, .kv div { display: inline-flex; background: var(--ef-plate); color: var(--ef-on); white-space: nowrap; }
.uid i, .kv i { flex: none; background: var(--ef-chip); color: var(--ef-ink); }
.uid { margin-top: 8px; font: 700 28px/34px var(--ef-num); letter-spacing: 1px; }
.uid i { padding: 0 10px; font-weight: 600; font-size: 21px; }
.uid b { padding: 0 12px; }
.hero .ef-tag { margin-left: 6px; padding: 0 10px; vertical-align: 2px; font-size: 19px; line-height: 32px; }
.hero .facts { flex: none; text-align: right; font-size: 18px; line-height: 26px; color: var(--ef-sub); }
.facts strong { display: block; font: 600 27px/32px var(--ef-num); letter-spacing: 1px; color: var(--ef-ink); }
.kv { display: grid; grid-template-columns: repeat(2, 206px); gap: 8px; margin-bottom: 4px; }
.kv i { padding: 0 9px; font-size: 18px; line-height: 34px; }
.kv b { flex: 1; text-align: center; font: 700 24px/34px var(--ef-num); }
.kv s { font-size: .8em; color: #7c7c7c; }
.kv div:first-child i { background: var(--ef-yellow); color: var(--ef-on); }

/* 三种货币 */
.money { position: relative; display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin: 0 0 16px 18px; }
.money div { display: flex; align-items: center; gap: 9px; height: 52px; padding: 0 14px 0 9px; background: var(--ef-panel); border-top: 2px solid var(--ef-chip); font-size: 19px; color: var(--ef-sub); white-space: nowrap; }
.money img, .money .ph { width: 40px; height: 40px; }
.money b { margin-left: auto; font: 700 27px/50px var(--ef-num); color: var(--ef-ink); }
.money b.hid { padding-top: 9px; }  /* 星号在字的上半截 */
.money b.no { font: 400 19px/50px var(--ef-cjk); color: var(--ef-faint); }

/* 攒下的数字 */
.saved { position: relative; display: grid; grid-template-columns: repeat(6, 1fr); margin-left: 18px; border-top: 1px solid #4d4d4d; }
.saved div { padding: 9px 0 12px 14px; border-left: 1px solid var(--ef-line-2); }
.saved div:first-child { padding-left: 0; border-left: 0; }
.saved b { display: block; font: 600 42px/44px var(--ef-num); letter-spacing: .5px; }
.saved small { font-size: 18px; color: var(--ef-sub); }

/* 据点：一个地区一块，白线是库存 */
.areas { position: relative; display: grid; grid-template-columns: repeat(auto-fit, minmax(400px, 1fr)); gap: 12px; margin: 4px 0 0 18px; }
.area { padding: 10px 15px 14px; background: var(--ef-panel); border-top: 3px solid var(--ef-chip); white-space: nowrap; }
.area h4 { display: flex; align-items: baseline; font-size: 24px; line-height: 32px; font-weight: 900; }
.area h4 i { margin-left: 10px; font: 600 21px var(--ef-num); color: #c4c4c4; }
.area h4 span { margin-left: auto; font-size: 17px; font-weight: 400; color: var(--ef-sub); }
/* 单出来的那个地区占一整行，据点横着排 */
.area:last-child:nth-child(odd):not(:first-child) { grid-column: 1 / -1; display: grid; grid-template-columns: repeat(3, 1fr); column-gap: 30px; }
.area:last-child:nth-child(odd):not(:first-child) h4 { grid-column: 1 / -1; }
.area .sum { font: 600 21px/24px var(--ef-num); color: var(--ef-ink); }
.area .sum s { font-size: .76em; }
.town { display: grid; grid-template-columns: 1fr auto; margin-top: 4px; font-size: 18px; line-height: 24px; color: #dcdcdc; }
.town u { grid-column: span 2; height: 3px; margin-top: 1px; background: linear-gradient(90deg, #f0f0f0 var(--held), var(--ef-chip) var(--held)); }

.title { display: flex; align-items: flex-end; margin: 23px 0 13px 18px; }
.title h3 { margin-top: 3px; font-size: 32px; line-height: 38px; font-weight: 900; }
.title p { margin-left: auto; font-size: 19px; color: var(--ef-sub); }
.title p b { margin-left: 10px; font: 600 26px var(--ef-num); color: var(--ef-ink); }

/* 干员：左边照官网的干员牌，下面一条是稀有度 */
.wall { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 11px; }
.hero + .wall { margin-top: 2px; }
.op { position: relative; height: 206px; padding: 7px 11px 0 165px; background: var(--ef-panel); border-radius: 3px; overflow: hidden; white-space: nowrap; }
.card { position: absolute; left: 0; top: 0; width: 152px; height: 206px; background: #fff; border-bottom: 6px solid var(--c); }
.pic { height: 160px; overflow: hidden; background: linear-gradient(90deg, transparent 60%%, #f0f0f0 60%%),
  repeating-linear-gradient(-45deg, rgba(0, 0, 0, .055) 0 1px, transparent 1px 5px), #fafafa; }
.pic img, .pic .ph { width: 152px; height: 172px; object-fit: cover; object-position: top; }
.card .strip { width: 78px; }
.card p { display: flex; align-items: center; height: 36px; padding: 0 7px 0 8px; font-size: 18px; color: var(--ef-on); }
.card p > b { flex: 1; font: 700 34px/36px var(--ef-num); }
.card p > b i { margin-right: 3px; font-size: .5em; }
.card p img { width: 27px; height: 27px; background: #2a2a2a; }
.nm { display: flex; align-items: center; height: 40px; font-size: 31px; font-weight: 900; }
.nm.long { font-size: 24px; }
.nm .pot, .wp .pot { margin-left: auto; }
.pot { display: inline-flex; align-items: center; font: 700 26px/34px var(--ef-num); }
.pot svg { width: 35px; height: 35px; margin-right: 4px; }
.pot polygon { fill: var(--ef-off); stroke: var(--ef-panel); stroke-width: 4; }
.pot .on { fill: var(--ef-ink); }
.pot.full { color: var(--ef-yellow); }
.pot.full .on { fill: var(--ef-yellow); }
.wp { display: flex; align-items: center; height: 46px; margin-top: 2px; padding-right: 8px; background: var(--ef-lit); border-left: 4px solid var(--c); }
.wp > img, .wp > .ph { flex: none; width: 62px; height: 42px; margin: 0 8px 0 6px; }
.wp em { display: block; font-size: 20px; line-height: 23px; }
.wp small { font: 600 18px/19px var(--ef-num); color: #b0b0b0; }
.wp small i { margin-right: 3px; font-size: .8em; }
.wp .pot { font-size: 23px; }
.wp .pot svg { width: 31px; height: 31px; }
.wp .pot polygon { stroke: var(--ef-lit); }
.sks { display: flex; justify-content: space-between; height: 35px; margin-top: 7px; }
.sk { display: flex; align-items: center; width: 71px; }
.sk img, .sk .ph { flex: none; width: 35px; height: 35px; padding: 3px; background: #333; }
.sk svg { width: 29px; height: 31px; margin-left: 4px; }
.sk polygon { fill: var(--ef-off); }
.sk .on { fill: var(--ef-yellow); }
.sk b { margin-left: 9px; font: 700 26px/35px var(--ef-num); color: #c9c9c9; }
.gear { display: flex; align-items: center; gap: 4px; height: 53px; margin-top: 8px; }
.eq { position: relative; width: 45px; height: 53px; background: repeating-linear-gradient(-45deg, rgba(0, 0, 0, .055) 0 1px, transparent 1px 5px), #f1f1f1;
  border-bottom: 4px solid var(--c); }
.eq img { width: 41px; height: 36px; margin: 6px 2px 0; }
.eq.empty { background: none; border: 1px dashed var(--ef-edge); }
/* 型号另占一条，不压着图 */
.eq.kind img { margin-top: 0; }
.eq u { position: absolute; left: 0; right: 0; bottom: 0; height: 14px; text-align: center; font-size: 13px; line-height: 15.6px; font-weight: 700;
  background: #d9d9d9; color: var(--ef-on); }
.su { margin-left: 4px; font-size: 17px; line-height: 23px; color: #c2c2c2; }
.su b { font: 600 18px/23px var(--ef-num); }
.su .long { font-size: 14px; }
.none { font-size: 19px; color: var(--ef-faint); }
.wp.none { padding-left: 12px; border: 0; }

/* 未拥有：头像灰掉，内容少，一排放三位 */
.wall.rest { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.rest .op { height: 126px; padding: 14px 8px 0 134px; }
.rest .card { width: 120px; height: 126px; background: var(--ef-chip); }
.rest .card img, .rest .card .ph { width: 120px; height: 120px; object-fit: cover; filter: grayscale(1); opacity: .5; }
.rest .nm { font-size: 27px; }
.rest .nm.long { font-size: 21px; }
.kd { display: flex; align-items: center; margin-top: 8px; font-size: 18px; color: var(--ef-sub); }
.kd img { width: 27px; height: 27px; background: #2a2a2a; }
.kd .ef-tag { margin-left: 9px; font-size: 18px; line-height: 23px; color: var(--ef-sub); }
/* 未拥有的武器：一排四把，图是彩色的，好认 */
.arms { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.arm { display: flex; align-items: center; gap: 12px; height: 100px; padding: 0 8px 0 12px; background: var(--ef-panel); border-left: 5px solid var(--c); }
.arm > img, .arm > .ph { flex: none; width: 84px; height: 84px; }
.arm > div:last-child { min-width: 0; white-space: nowrap; }
.arm em { display: block; font-size: 28px; line-height: 34px; font-weight: 700; }
.arm em.long { font-size: 22px; }
.arm em.longer { font-size: 18px; overflow: hidden; text-overflow: ellipsis; }
.arm small { display: block; margin-top: 5px; font-size: 19px; line-height: 23px; color: var(--ef-sub); }

.ef-foot { margin-top: 14px; font-size: 18px; }
.ef-foot .mark { font-size: 19px; }
""" % WIDTH


# 金额和建号时间在回答里是文字：读不懂的那一处留空，不为它丢掉整张卡。


def _number(text: str) -> int | None:
    try:
        return int(float(text))
    except (ValueError, OverflowError):
        return None


def _day(timestamp: str) -> str:
    try:
        return datetime.fromtimestamp(float(timestamp)).strftime("%Y-%m-%d")
    except (ValueError, OverflowError, OSError):
        return ""


def _amount(number: int | None) -> str:
    """一万起只写到万。"""
    if number is None:
        return ""
    return f"{number // 10000}<s>万</s>" if number >= 10000 else str(number)


def _sum(held: int | None, limit: int | None) -> str:
    """两边各写各的单位：只在后面写一个万的话，548 / 8万 会看成五百多万。"""
    return f'<b class="sum">{_amount(held)} / {_amount(limit)}</b>'


def _img(url: str) -> str:
    return f'<img src="{escape(url)}">' if url else '<div class="ph"></div>'


# ── 账号 ─────────────────────────────────────────────────────────

def hero(base: PlayerBase, facts: str, *tags: str) -> str:
    """页头：谁的卡，右边是 facts；tags 写在 UID 后面。"""
    chosen = "".join(f' <span class="ef-tag y">{escape(tag)}</span>' for tag in tags if tag)
    return (
        f'<div class="hero"><div class="me">{_img(base.avatarUrl)}<i class="strip"></i></div>'
        f'<section><div class="ef-kick">Endministrator</div><h1>{escape(base.name)}</h1>'
        f'<div class="uid"><i>UID</i><b>{escape(base.roleId)}</b></div>{chosen}</section><div class="facts">{facts}</div></div>'
    )


def _of(held: int, limit: int) -> str:
    return f"{held}<s> / {limit}</s>"


def _home_head(card: EndfieldCard, now: float, said: dict[str, str]) -> str:
    base, dungeon = card.base, card.dungeon
    held, limit = int(dungeon.curStamina or 0), int(dungeon.maxStamina or 0)
    left = max(0.0, float(dungeon.maxTs) - now) if dungeon.maxTs else 0.0
    note = FULL if held >= limit or left <= 0 else FULL_IN.format(int(left // 3600), int(left % 3600 // 60))
    day = _day(base.createTime)
    numbers = "".join(f"<div><i>{escape(name)}</i><b>{value}</b></div>" for name, value in (
        (said["理智"], _of(held, limit)),
        (said["权限等阶"], base.level),
        ("日常活跃", _of(card.dailyMission.dailyActivation, card.dailyMission.maxDailyActivation)),
        (said["探索等级"], base.worldLevel),
        ("周常分数", _of(card.weeklyMission.score, card.weeklyMission.total)),
        (said["通行证"], _of(card.bpSystem.curLevel, card.bpSystem.maxLevel)),
    ))
    more = " · ".join(filter(None, (f"{escape(said['理智'])} {note}", escape(base.serverName), day and f"{escape(said['苏醒日'])} {day}")))
    return hero(base, f'<div class="kv">{numbers}</div>{more}')


def _money(held: Held | None, said: dict[str, str]) -> str:
    """held 为 None 时看的是别人的，数字遮住。"""
    def amount(name: str) -> str:
        if held is None:
            return f'<b class="hid">{HIDDEN}</b>'
        return '<b class="no">没读到</b>' if (left := held[name]) is None else f"<b>{left:,}</b>"

    cells = "".join(f"<div>{_img(item_icon_url(WORDS[name][1]))}{escape(said[name])}{amount(name)}</div>" for name in KINDS)
    return f'<div class="money">{cells}</div>'


def _saved(card: EndfieldCard, said: dict[str, str]) -> str:
    collections = [collection for domain in card.domain for collection in domain.collections]
    cells = "".join(f"<div><b>{value}</b><small>{escape(name)}</small></div>" for name, value in (
        ("干员", card.base.charNum or len(card.chars)),
        ("武器", card.base.weaponNum),
        (said["醚质"], sum(collection.puzzleCount for collection in collections)),
        (said["储藏箱"], sum(collection.trchestCount for collection in collections)),
        (said["光荣之路"], card.achieve.count),
        (said["总控中枢"], next((room.level for room in card.spaceShip.rooms if room.type == CONTROL_CENTER), 0)),
    ))
    return f'<div class="saved">{cells}</div>'


def _area(domain: Domain, regions: dict[str, str]) -> str:
    """一个地区的调度券，和下属聚落的库存。回答里没写地区名时按编号在 regions 里找。"""
    held = domain.moneyMgr
    money = f"<span>调度券 {_sum(_number(held.count), _number(held.total))}</span>" if held else ""
    towns = []
    for town in domain.settlements:
        left, limit = _number(town.remainMoney), _number(town.moneyMax)
        share = min(round(left / limit * 100), 100) if left and limit and limit > 0 else 0
        towns.append(f'<div class="town">{escape(town.name)}{_sum(left, limit)}<u style="--held:{share}%"></u></div>')
    name = domain.name or regions.get(domain.domainId, UNKNOWN_REGION)
    return f'<div class="area"><h4>{escape(name)}<i>LV {domain.level}</i>{money}</h4>{"".join(towns)}</div>'


# ── 干员 ─────────────────────────────────────────────────────────

def _color(stars: int) -> str:
    return f"--c:{ef_theme.RARITY_COLOR.get(stars, PLAIN_COLOR)}"


def _potential(level: int, highest: int) -> str:
    """潜能标太小，数不清亮了几条，旁边写上数字。"""
    edges = "".join(
        f'<polygon points="{STAR_EDGE}" transform="rotate({turn})"{" class=\"on\"" if n < level else ""}/>'
        for n, turn in enumerate(STAR_TURNS)
    )
    full = " full" if level >= highest else ""
    return f'<span class="pot{full}"><svg viewBox="-100 -100 200 200">{edges}</svg>{level}</span>'


def _hexagon(cx: float, cy: float) -> str:
    corners = ((1, 0), (0.5, 0.866), (-0.5, 0.866), (-1, 0), (-0.5, -0.866), (0.5, -0.866))
    return " ".join(f"{cx + 5.6 * x:.2f},{cy + 5.6 * y:.2f}" for x, y in corners)


def _mastery(lit: int) -> str:
    """游戏里专精是三个依次点亮的六边形。"""
    hexagons = "".join(
        f'<polygon points="{_hexagon(x, y)}" class="{"on" if n < lit else ""}"/>'
        for n, (x, y) in enumerate(((10.0, 16.5), (19.5, 11.0), (19.5, 22.0)))
    )
    return f'<svg viewBox="3 4 23 25">{hexagons}</svg>'


def skill_mark(level: int | None, most: Limits, *, training: bool = True) -> str:
    usual = most.mastery_from - 1
    if level is None:
        return "<b>?</b>"
    if level >= most.mastery_from or training and level == usual:
        return _mastery(level - usual)
    return f"<b>{level}<i>/{usual}</i></b>" if training else f"<b>{level}</b>"


def _skill(icon: str, level: int | None, most: Limits, training: bool) -> str:
    shown = skill_mark(level, most, training=training)
    done = " done" if training and level is not None and level >= most.skill else ""
    return f'<div class="sk{done}">{_img(icon)}{shown}</div>'


def skills(char: Operator, most: Limits, *, training: bool = False) -> str:
    """练度卡和养成统计共用四个技能，养成统计调暗已练满的。"""
    cells = "".join(_skill(icon, level, most, training) for icon, level in skill_levels(char))
    return f'<div class="sks">{cells}</div>'


def _piece(equip: Equip | None) -> str:
    """一件装备；名字带型号的写上型号，没穿的是空格子。"""
    if not equip or not equip.equipData.iconUrl:
        return '<div class="eq empty"></div>'
    data = equip.equipData
    model = MODEL.search(data.name)
    css, said = (" kind", f"<u>{escape(model[1])}</u>") if model else ("", "")
    return f'<div class="eq{css}" style="{_color(rarity_of(data.rarity.key))}">{_img(data.iconUrl)}{said}</div>'


def _suit(name: str, count: int) -> str:
    small = " class=\"long\"" if sum(letter > "\xff" for letter in name) > LONG_SUIT else ""
    return f"<span{small}>{escape(name)}</span><b>×{count}</b>"


def _suits(worn: list[Equip | None]) -> str:
    """穿得最多的两套各穿了几件。"""
    suits = [equip.equipData.suit for equip in worn if equip]
    pieces = Counter(suit.name for suit in suits if suit and suit.name).most_common(SUITS)
    if not pieces:
        return f'<div class="su none">{NO_SUIT}</div>'
    return f'<div class="su">{"<br>".join(_suit(*piece) for piece in pieces)}</div>'


def _gear(worn: list[Equip | None]) -> str:
    """四个位置的装备和套装；一件都没穿就只说一句。"""
    if not any(worn):
        return f'<div class="gear su none">{NO_GEAR}</div>'
    return f'<div class="gear">{"".join(map(_piece, worn))}{_suits(worn)}</div>'


def _held(weapon: Weapon, highest: int) -> str:
    data = weapon.weaponData
    if not data.name:
        return f'<div class="wp none">{NO_WEAPON}</div>'
    return (
        f'<div class="wp" style="{_color(rarity_of(data.rarity.key))}">{_img(data.iconUrl)}'
        f"<div><em>{escape(data.name)}</em><small><i>LV</i>{weapon.level}</small></div>{_potential(weapon.refineLevel, highest)}</div>"
    )


def element_icon(name: str, index: dict) -> str:
    """属性的图标；游戏新出的用资料库的，也没有时是空的。"""
    if name in ELEMENT_ICON:
        return _img((ICONS / "property" / f"{ELEMENT_ICON[name]}.png").as_uri())
    icon = ((index.get("elements") or {}).get(name) or {}).get("icon")
    return _img(element_icon_url(icon)) if icon else ""


def _profession_icon(name: str, index: dict) -> str:
    if name in PROFESSION_ICON:
        return _img((ICONS / "profession" / f"{PROFESSION_ICON[name]}.png").as_uri())
    icon = (index.get("professions") or {}).get(name)
    return _img(profession_icon_url(icon)) if icon else ""


def _icons(element: str, profession: str) -> str:
    """职业和属性；没有图标的写名字。"""
    index = wiki._index() or {}
    return (_profession_icon(profession, index) or escape(profession)) + (element_icon(element, index) or escape(element))


def _name(name: str, after: str = "") -> str:
    return f'<div class="nm{" long" if len(name) > LONG_NAME else ""}">{escape(name)}{after}</div>'


def _tile(char: Operator, most: Limits) -> str:
    data = char.charData
    worn = [getattr(char, slot) for slot in SLOTS]
    return (
        f'<div class="op" style="{_color(rarity_of(data.rarity.key))}">'
        f'<div class="card"><div class="pic">{_img(data.avatarRtUrl or data.avatarSqUrl)}</div><i class="strip"></i>'
        f"<p><b><i>LV</i>{char.level}</b>{_icons(data.property.value, data.profession.value)}</p></div>"
        f'{_name(data.name, _potential(char.potentialLevel, most.potential))}{_held(char.weapon, most.potential)}'
        f'{skills(char, most)}{_gear(worn)}</div>'
    )


def _missing_tile(operator: MissingOperator, picture: str) -> str:
    return (
        f'<div class="op" style="{_color(operator.stars)}"><div class="card">{_img(picture)}</div>{_name(operator.name)}'
        f'<div class="kd">{_icons(operator.element, operator.profession)}<span class="ef-tag">{UNOWNED}</span></div></div>'
    )


def wall(chars: list[Operator]) -> str:
    most = limits(wiki._index())
    return f'<div class="wall">{"".join(_tile(char, most) for char in chars)}</div>'


def missing_wall(operators: list[MissingOperator], pictures: list[str]) -> str:
    return f'<div class="wall rest">{"".join(map(_missing_tile, operators, pictures))}</div>'


def _weapon(weapon: MissingWeapon, picture: str) -> str:
    wide = sum(1 if letter > "⺀" else 0.6 for letter in weapon.name)  # 有几个汉字宽
    size = "longer" if wide > 5 else "long" if wide > 4 else ""
    return (
        f'<div class="arm" style="{_color(weapon.stars)}">{_img(picture)}'
        f'<div><em class="{size}">{escape(weapon.name)}</em><small>{escape(weapon.type)}</small></div></div>'
    )


def missing_html(
    card: EndfieldCard, query: OperatorQuery, lacking: Missing, faces: list[str], icons: list[str], *, number: int, total: int,
) -> str:
    """未拥有的一页；faces、icons 是这一页的头像和武器图。只看干员时没有分节的标题。"""
    operators, weapons = lacking.pages(PER_PAGE, WEAPONS_PER_PAGE)[number - 1]
    count = COUNT.format(len(lacking.operators))
    if not lacking.with_weapons:
        return list_html(card, query.summary, missing_wall(operators, faces), count=count, number=number, total=total)
    tiles = ""
    if operators:
        tiles += title("Operators", "干员", LACK_OPERATORS.format(len(lacking.operators))) + missing_wall(operators, faces)
    if weapons:
        note = LACK_WEAPONS.format(f"{lacking.usual}，" if lacking.usual else "", len(lacking.weapons))
        tiles += title("Weapons", "武器", note) + f'<div class="arms">{"".join(map(_weapon, weapons, icons))}</div>'
    if lacking.unread:
        tiles += title("Weapons", "武器", WEAPONS_UNREAD) if number == total else ""
    else:
        count = LACK_BOTH.format(len(lacking.operators), len(lacking.weapons))
    return list_html(card, query.summary, tiles, count=count, number=number, total=total)


# ── 整页 ─────────────────────────────────────────────────────────

def page_html(top: str, tiles: str, now: float) -> str:
    made = time.strftime("%Y-%m-%d %H:%M", time.localtime(now))
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ef_theme.css()}{CSS}</style></head><body class="ef">'
        f'{top}{tiles}{ef_theme.foot(f"数据来源 森空岛 · {made}", tail=False)}</body></html>'
    )


def taken_at(card: EndfieldCard) -> float:
    return float(card.currentTs) if card.currentTs else time.time()


def title(kicker: str, text: str, note: str = "") -> str:
    """一节的标题：英文小字、中文，右边一句说明。note 可以用 HTML。"""
    return f'<div class="title"><div><div class="ef-kick">{kicker}</div><h3>{text}</h3></div><p>{note}</p></div>'


def home_html(card: EndfieldCard, chars: list[Operator], total: int, held: Held | None = None) -> str:
    """首页：chars 是练度最高的一页，一共 total 页。held 是三种货币，看别人的时候不给。"""
    now, index = taken_at(card), wiki._index() or {}
    said, regions = words(index), index.get("domains") or {}
    areas = f'<div class="areas">{"".join(_area(domain, regions) for domain in card.domain)}</div>' if card.domain else ""
    place = f"<b>{PAGE.format(1, total)}</b>" if total > 1 else ""
    return page_html(f'{_home_head(card, now, said)}{_money(held, said)}{_saved(card, said)}{areas}{title("Operators", "干员", ORDER + place)}', wall(chars), now)


def list_html(card: EndfieldCard, summary: str, tiles: str, *, count: str, number: int, total: int) -> str:
    """不带账号概况的一页：count 写着一共多少，这是 total 页里的第 number 页。"""
    place = f'<strong>{PAGE.format(number, total)}</strong>{count}'
    return page_html(hero(card.base, place, summary), tiles, taken_at(card))
