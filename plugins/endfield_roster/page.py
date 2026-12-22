"""/zmd开盒 的图：给手机看的窄页，按屏幕宽度显示时不放大也读得清。

首页是账号概况和练度最高的一页干员；翻页、筛选时只有干员。
"""

from __future__ import annotations

import time
from collections import Counter
from datetime import datetime
from html import escape
from pathlib import Path

from plugins import ef_theme
from plugins.open_box import COUNT, PAGE, UNOWNED
from plugins.skland.schemas.ef_card import Domain, EndfieldCard, Equip, Operator, PlayerBase, Weapon

from .missing import MissingOperator
from .query import ELEMENTS, rarity_of, skill_levels

WIDTH = 1000
QUALITY = 55  # 晚上往 QQ 上传慢，等待时间取决于大小
PER_PAGE = 20  # 按屏幕宽度看，首页约一屏多一点，后面的页不到一屏

NO_WEAPON = "未装备武器"
NO_GEAR = "未穿装备"
NO_SUIT = "未成套"
ORDER = "练度高的在前"
FULL = "已回满"
FULL_IN = "{}小时{}分后回满"
NOTES = ("全部指令发 <b>/skl帮助</b> 查看，数据以游戏内为准",)
CONTROL_CENTER = 0  # 总控中枢在 spaceShip 里的房间类型
REGIONS = {"domain_1": "四号谷地", "domain_2": "武陵"}  # 回答里没写地区名时按编号认
UNKNOWN_REGION = "未知据点"
SLOTS = ("bodyEquip", "armEquip", "firstAccessory", "secondAccessory")
MASTERY_FROM = 10  # 技能 10-12 级是专精；游戏里显示为三个依次点亮的六边形
MAX_POTENTIAL = 5

RARITY_COLOR = {6: "#FF7101", 5: "#FFCC00", 4: "#A85FD6", 3: "#00B0FF"}
PLAIN_COLOR = "#5a6478"  # 认不出稀有度时
ICONS = Path(__file__).with_name("icons") / "property"
ELEMENT_ICON = dict(zip(ELEMENTS, ("fire", "cryst", "pulse", "natural", "physical")))

CSS = """
body { width: %dpx; padding: 18px; }
img { display: block; object-fit: contain; }
.ph { background: var(--ef-panel-2); }

/* 页头：UID 单独放大，别人要照着它核对、加好友 */
.ef-head { display: flex; align-items: center; gap: 17px; padding: 13px 20px 21px 29px; }
.ef-head .me { flex: none; width: 89px; height: 89px; border: 1px solid #6a6a64; background: var(--ef-dark-2); }
.ef-head .me img, .ef-head .me .ph { width: 87px; height: 87px; background: var(--ef-dark-2); }
.ef-head .who { flex: 1; min-width: 0; }
.ef-head h1 { margin: 0; font-size: 37px; line-height: 44px; overflow-wrap: anywhere; }
.ef-head p { display: flex; flex-wrap: wrap; column-gap: 18px; margin-top: 4px;
  font-size: 21px; line-height: 30px; color: #c9c9c2; }
.ef-head p b { font: 600 27px var(--ef-num); color: #f4f4f0; }
.ef-head p em { padding: 0 9px; font-style: normal; background: var(--ef-yellow); color: var(--ef-ink); }
.ef-head .side { flex: none; text-align: right; }
.ef-head .side small { display: block; font: 600 21px/26px var(--ef-num); letter-spacing: 3px;
  color: var(--ef-yellow); }
.ef-head .side b { font: 700 42px/44px var(--ef-num); letter-spacing: 1.5px; }
.ef-head .side span { font-size: 21px; line-height: 26px; color: #c9c9c2; }

/* 账号的数字：上排每天在变，下排是攒下的 */
.nums { display: grid; grid-template-columns: repeat(30, minmax(0, 1fr)); gap: 1px; margin-top: 10px;
  background: var(--ef-line); border: 1px solid var(--ef-line); border-top: 3px solid var(--ef-ink); }
.nums div { grid-column: span 5; padding: 6px 11px 7px; background: var(--ef-panel); white-space: nowrap; }
.nums div:first-child { grid-column: span 10; }
.nums div:nth-child(n+6) { grid-column: span 6; display: flex; align-items: center; justify-content: space-between;
  padding: 3px 11px 4px; }
.nums small { display: block; font-size: 20px; line-height: 26px; color: var(--ef-sub); }
.nums b { font: 700 36px/37px var(--ef-num); }
.nums b i { font-style: normal; font-weight: 600; font-size: 26px; color: var(--ef-sub); }
.nums em { margin-left: 10px; font-style: normal; font-size: 20px; }

/* 据点：一个地区一排，每格底边的黄条是库存 */
.areas { display: grid; gap: 1px; margin-top: 10px; background: var(--ef-line); border: 1px solid var(--ef-line); }
.area { display: grid; grid-template-columns: 238px minmax(0, 1fr); gap: 1px; }
.region { padding: 6px 11px 7px; background: var(--ef-dark-2); color: #f4f4f0; white-space: nowrap; }
.region b { font-size: 24px; line-height: 30px; }
.region i { margin-left: 9px; padding: 0 7px; background: var(--ef-yellow); color: var(--ef-ink);
  font: 700 21px var(--ef-num); }
.region p { font-size: 19px; line-height: 28px; color: #c9c9c2; }
.towns { display: grid; grid-template-columns: repeat(auto-fit, minmax(236px, 1fr)); gap: 1px; }
.town { position: relative; display: flex; align-items: center; gap: 9px; padding: 6px 9px 10px;
  background: var(--ef-panel); white-space: nowrap; }
.town img, .town .ph { flex: none; width: 47px; height: 47px; border: 1px solid var(--ef-line); }
.town small { display: block; font-size: 20px; line-height: 26px; }
.town i { margin-right: 9px; font: 600 21px var(--ef-num); color: var(--ef-sub); }
.town u { position: absolute; left: 0; right: 0; bottom: 0; height: 6px; background: rgba(20,20,20,.09); }
.town u:before { content: ""; display: block; width: var(--held); height: 100%%; background: var(--ef-yellow); }
.areas .sum { font: 700 26px/27px var(--ef-num); } .areas .sum s { font-size: .72em; text-decoration: none; }

h3 { display: flex; align-items: center; gap: 11px; margin: 11px 0 8px; font-size: 28px; line-height: 32px; }
h3:before { content: ""; width: 8px; height: 24px; background: var(--ef-yellow); box-shadow: 0 0 0 1px var(--ef-ink); }
h3 small { margin-left: auto; font-size: 21px; font-weight: 400; color: var(--ef-sub); }
h3 small b { margin-left: 11px; font: 700 27px var(--ef-num); letter-spacing: .5px; color: var(--ef-ink); }

/* 干员：头像下面是星星，脸上什么都不压 */
.wall { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 9px; }
.ef-head + .wall { margin-top: 11px; }
.op { padding: 7px; background: var(--ef-panel); border: 1px solid var(--ef-line); border-left: 6px solid var(--c); }
.up { display: grid; grid-template-columns: 100px minmax(0, 1fr); gap: 11px; align-items: center; }
.av { background: var(--ef-panel-2); border: 1px solid var(--ef-ink); }
.av img, .av .ph { width: 98px; height: 98px; object-fit: cover; }
.av p { height: 19px; background: var(--ef-dark); color: var(--c);
  font-size: 15px; line-height: 18px; letter-spacing: -.5px; text-align: center; }
.nm { display: flex; align-items: center; gap: 7px; min-height: 40px;
  font-size: 35px; font-weight: 900; line-height: 38px; }
.nm > * { flex: none; }
.nm > :first-child { flex: 0 1 auto; min-width: 0; overflow-wrap: anywhere; }
.lv { font: 700 30px/1 var(--ef-num); }
.lv i { margin-right: 1px; font-style: normal; font-weight: 600; font-size: .62em; }
.kd { display: flex; align-items: center; gap: 3px; margin-left: auto;
  font-size: 20px; font-weight: 400; color: var(--ef-sub); }
.kd img { width: 27px; height: 27px; }
.hold { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 2px; }
.wp { font-size: 26px; line-height: 38px; }
.wp span { white-space: nowrap; }
.wp .lv { margin: 0 8px 0 7px; font-size: 29px; }
.pot { display: inline-flex; background: var(--ef-panel); border: 1px solid var(--ef-ink);
  font-size: 18px; font-weight: 400; line-height: 26px; }
.pot i { padding: 0 3px; font-style: normal; background: var(--ef-ink); color: #f4f4f0; }
.pot b { min-width: 22px; font: 700 25px/26px var(--ef-num); text-align: center; }
.pot.full b { background: var(--ef-yellow); }
.wp .pot, .wp .pot b { line-height: 24px; } .wp .pot { vertical-align: 3px; }
.su { font-size: 23px; line-height: 34px; }
.su span { margin-right: 8px; white-space: nowrap; }
.su b { font: 700 26px/1 var(--ef-num); }
.none { color: var(--ef-faint); }
.low { display: flex; justify-content: space-between; margin-top: 7px; }
.low div { display: flex; }
.low > div { gap: 4px; }
.sk { align-items: center; width: 62px; height: 47px; background: var(--ef-dark-2); border: 1px solid var(--ef-ink); }
.sk img, .sk .ph { flex: none; width: 31px; height: 31px; margin-left: 1px; }
.sk .ph { background: #3a3b3f; }
.sk b { flex: 1; font: 700 33px var(--ef-num); text-align: center; color: #fff; }
.sk svg { width: 27px; height: 29px; margin: 0 auto; }
.sk polygon { fill: #5c5d62; }
.sk polygon.on { fill: var(--ef-yellow); }
.eq { display: flex; align-items: center; justify-content: center; width: 44px; height: 47px;
  background: #fbfbf9; border: 1px solid var(--ef-line); border-bottom: 3px solid var(--c); }
.eq img { width: 40px; height: 40px; }
.eq.empty { background: none; border: 1px dashed var(--ef-line); }
.hold .eq { flex: none; width: 72px; height: 74px; }
.hold .eq img { width: 68px; height: 68px; }

/* 未拥有：头像灰掉，内容少，一排放三位 */
.wall.rest { grid-template-columns: repeat(3, minmax(0, 1fr)); }
.rest .op { display: grid; grid-template-columns: 100px minmax(0, 1fr); gap: 11px; align-items: center;
  border-left-color: var(--ef-faint); }
.rest .av img { filter: grayscale(1); opacity: .55; }
.rest .nm { font-size: 32px; }
.rest .kd { margin: 0; font-size: 22px; line-height: 30px; }
.rest .ef-tag { margin-top: 5px; font-size: 18px; line-height: 24px;
  color: var(--ef-sub); border-color: var(--ef-faint); }

/* 页尾说明只留一行，正好给看图时盖在底部的按钮让位 */
.ef-tail { min-height: 0; margin-top: 12px; padding: 20px 24px 17px 33px; }
.ef-tail .t { display: none; }
.ef-tail .ln { font-size: 21px; }
.ef-tail .wm { bottom: -20px; font-size: 107px; }
.ef-foot { margin-top: 10px; font-size: 19px; }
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

def _home_head(base: PlayerBase) -> str:
    facts = [
        escape(base.serverName), f"权限等级 <b>{base.level}</b>", f"探索等级 <b>{base.worldLevel}</b>",
        f"苏醒日 <b>{day}</b>" if (day := _day(base.createTime)) else "",
        f"主线「{escape(base.mainMission.description)}」" if base.mainMission.description else "",
    ]
    shown = "".join(f"<span>{fact}</span>" for fact in facts if fact)
    return (
        f'<div class="ef-head"><div class="me">{_img(base.avatarUrl)}</div>'
        f'<div class="who"><h1>{escape(base.name)}</h1><p>{shown}</p></div>'
        f'<div class="side"><small>UID</small><b>{escape(base.roleId)}</b></div></div>'
    )


def _list_head(base: PlayerBase, summary: str, count: int, number: int, total: int) -> str:
    chosen = f"<em>{escape(summary)}</em>" if summary else ""
    return (
        f'<div class="ef-head"><div class="who"><h1>{escape(base.name)}</h1>'
        f"<p><span>UID <b>{escape(base.roleId)}</b></span>{chosen}</p></div>"
        f'<div class="side"><small>{PAGE.format(number, total)}</small><span>{COUNT.format(count)}</span></div></div>'
    )


def _of(held: int, limit: int) -> str:
    return f"{held}<i> / {limit}</i>"


def _numbers(card: EndfieldCard, now: float) -> str:
    dungeon = card.dungeon
    held, limit = int(dungeon.curStamina or 0), int(dungeon.maxStamina or 0)
    left = max(0.0, float(dungeon.maxTs) - now) if dungeon.maxTs else 0.0
    note = FULL if held >= limit or left <= 0 else FULL_IN.format(int(left // 3600), int(left % 3600 // 60))
    collections = [collection for domain in card.domain for collection in domain.collections]
    control = next((room.level for room in card.spaceShip.rooms if room.type == CONTROL_CENTER), 0)
    cells = [
        ("日常活跃", _of(card.dailyMission.dailyActivation, card.dailyMission.maxDailyActivation)),
        ("周常分数", _of(card.weeklyMission.score, card.weeklyMission.total)),
        ("通行证", _of(card.bpSystem.curLevel, card.bpSystem.maxLevel)),
        ("总控中枢", f"<i>Lv.</i>{control}"),
        ("干员", card.base.charNum or len(card.chars)),
        ("武器", card.base.weaponNum),
        ("醚质", sum(collection.puzzleCount for collection in collections)),
        ("储藏箱", sum(collection.trchestCount for collection in collections)),
        ("光荣之路", card.achieve.count),
    ]
    first = f"<div><small>理智</small><b>{_of(held, limit)}</b><em>{note}</em></div>"
    return f'<div class="nums">{first}{"".join(f"<div><small>{a}</small><b>{b}</b></div>" for a, b in cells)}</div>'


def _area(domain: Domain) -> str:
    """一个地区的调度券，和下属聚落的库存。"""
    held = domain.moneyMgr
    money = f"<p>调度券 {_sum(_number(held.count), _number(held.total))}</p>" if held else ""
    towns = []
    for town in domain.settlements:
        left, limit = _number(town.remainMoney), _number(town.moneyMax)
        share = min(round(left / limit * 100), 100) if left and limit and limit > 0 else 0
        towns.append(
            f'<div class="town">{_img(town.officerCharAvatar)}<div><small>{escape(town.name)}</small>'
            f'<i>Lv.{town.level}</i>{_sum(left, limit)}</div><u style="--held:{share}%"></u></div>'
        )
    name = domain.name or REGIONS.get(domain.domainId, UNKNOWN_REGION)
    return (
        f'<div class="area"><div class="region"><b>{escape(name)}</b><i>Lv.{domain.level}</i>{money}</div>'
        f'<div class="towns">{"".join(towns)}</div></div>'
    )


# ── 干员 ─────────────────────────────────────────────────────────

def _color(stars: int) -> str:
    return f"--c:{RARITY_COLOR.get(stars, PLAIN_COLOR)}"


def _potential(level: int) -> str:
    return f'<span class="pot{" full" if level >= MAX_POTENTIAL else ""}"><i>潜</i><b>{level}</b></span>'


def _level(level: int) -> str:
    return f'<b class="lv"><i>Lv.</i>{level}</b>'


def _hexagon(cx: float, cy: float, r: float = 5.6) -> str:
    corners = ((1, 0), (0.5, 0.866), (-0.5, 0.866), (-1, 0), (-0.5, -0.866), (0.5, -0.866))
    return " ".join(f"{cx + r * x:.2f},{cy + r * y:.2f}" for x, y in corners)


def _mastery(level: int) -> str:
    lit = level - MASTERY_FROM + 1
    hexagons = "".join(
        f'<polygon points="{_hexagon(x, y)}" class="{"on" if n < lit else ""}"/>'
        for n, (x, y) in enumerate(((10.0, 16.5), (19.5, 11.0), (19.5, 22.0)))
    )
    return f'<svg viewBox="3 4 23 25">{hexagons}</svg>'


def _skill(icon: str, level: int | None) -> str:
    shown = _mastery(level) if level and level >= MASTERY_FROM else f"<b>{'?' if level is None else level}</b>"
    return f'<div class="sk">{_img(icon)}{shown}</div>'


def _thing(icon: str, rarity: str) -> str:
    return f'<div class="eq" style="{_color(rarity_of(rarity))}">{_img(icon)}</div>'


def _gear(worn: list[Equip | None]) -> str:
    """四个位置的装备，没穿的是空格子；一件都没穿就什么都不画。"""
    if not any(worn):
        return ""
    return "".join(
        _thing(equip.equipData.iconUrl, equip.equipData.rarity.key) if equip and equip.equipData.iconUrl
        else '<div class="eq empty"></div>' for equip in worn
    )


def _suits(worn: list[Equip | None]) -> str:
    """各套装穿了几件，多的在前。"""
    if not any(worn):
        return f'<div class="su none">{NO_GEAR}</div>'
    suits = [equip.equipData.suit for equip in worn if equip]
    pieces = Counter(suit.name for suit in suits if suit and suit.name).most_common()
    if not pieces:
        return f'<div class="su none">{NO_SUIT}</div>'
    return f'<div class="su">{"".join(f"<span>{escape(name)}<b>×{n}</b></span>" for name, n in pieces)}</div>'


def _held(weapon: Weapon) -> tuple[str, str]:
    """武器的一行字和它的图。"""
    data = weapon.weaponData
    if not data.name:
        return f'<div class="wp none">{NO_WEAPON}</div>', ""
    trained = f"<span>{_level(weapon.level)}{_potential(weapon.refineLevel)}</span>"
    return f'<div class="wp">{escape(data.name)}{trained}</div>', _thing(data.iconUrl, data.rarity.key)


def _kind(element: str, profession: str) -> str:
    """属性图标和职业；认不出的属性写名字。"""
    icon = ELEMENT_ICON.get(element)
    return (_img((ICONS / f"{icon}.png").as_uri()) if icon else escape(element)) + escape(profession)


def _avatar(picture: str, stars: int) -> str:
    return f'<div class="av">{_img(picture)}<p>{"★" * min(stars, 6)}</p></div>'


def _tile(char: Operator) -> str:
    data, stars = char.charData, rarity_of(char.charData.rarity.key)
    worn = [getattr(char, slot) for slot in SLOTS]
    weapon, picture = _held(char.weapon)
    skills = "".join(_skill(*skill) for skill in skill_levels(char))
    return (
        f'<div class="op" style="{_color(stars)}"><div class="up">{_avatar(data.avatarSqUrl, stars)}<div>'
        f'<div class="nm"><span>{escape(data.name)}</span>{_level(char.level)}{_potential(char.potentialLevel)}'
        f'<span class="kd">{_kind(data.property.value, data.profession.value)}</span></div>'
        f'<div class="hold"><div>{weapon}{_suits(worn)}</div>{picture}</div></div></div>'
        f'<div class="low"><div>{skills}</div><div>{_gear(worn)}</div></div></div>'
    )


def _missing_tile(operator: MissingOperator, picture: str) -> str:
    return (
        f'<div class="op" style="{_color(operator.stars)}">{_avatar(picture, operator.stars)}'
        f'<div><div class="nm"><span>{escape(operator.name)}</span></div>'
        f'<div class="kd">{_kind(operator.element, operator.profession)}</div>'
        f'<span class="ef-tag">{UNOWNED}</span></div></div>'
    )


def wall(chars: list[Operator]) -> str:
    return f'<div class="wall">{"".join(map(_tile, chars))}</div>'


def missing_wall(operators: list[MissingOperator], pictures: list[str]) -> str:
    return f'<div class="wall rest">{"".join(map(_missing_tile, operators, pictures))}</div>'


# ── 整页 ─────────────────────────────────────────────────────────

def _page(top: str, tiles: str, now: float) -> str:
    made = time.strftime("%Y-%m-%d %H:%M", time.localtime(now))
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ef_theme.css()}{CSS}</style></head><body class="ef">'
        f"{top}{tiles}"
        f'{ef_theme.foot(f"数据来源 森空岛 · {made}", notes=NOTES)}</body></html>'
    )


def _taken_at(card: EndfieldCard) -> float:
    return float(card.currentTs) if card.currentTs else time.time()


def home_html(card: EndfieldCard, chars: list[Operator], total: int) -> str:
    """首页：chars 是练度最高的一页，一共 total 页。"""
    now = _taken_at(card)
    areas = f'<div class="areas">{"".join(map(_area, card.domain))}</div>' if card.domain else ""
    place = f"<b>{PAGE.format(1, total)}</b>" if total > 1 else ""
    title = f"<h3>干员<small>{ORDER}{place}</small></h3>"
    return _page(f"{_home_head(card.base)}{_numbers(card, now)}{areas}{title}", wall(chars), now)


def list_html(card: EndfieldCard, summary: str, tiles: str, *, count: int, number: int, total: int) -> str:
    """只有干员的一页：tiles 是 wall 或 missing_wall，count 是一共几位，这是 total 页里的第 number 页。"""
    return _page(_list_head(card.base, summary, count, number, total), tiles, _taken_at(card))
