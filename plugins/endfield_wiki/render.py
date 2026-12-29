"""终末地干员、武器和装备套装的 HTML 卡片，使用共用的 ef_theme 样式。"""

from __future__ import annotations

from collections import Counter
from html import escape

from plugins import ef_theme

from . import data
from .facts import Limits, limits, skill_columns, words

WIDTH = 860  # 手机上铺满屏宽时正文约 8pt；再宽，小字就看不清了
ESSENCE_NOTE = "挑战一次消耗 {stamina} 理智。"
ESSENCE_KICKER = "Arknights: Endfield · Essence"
ESSENCE_LABELS = ("基础属性", "附加属性", "技能属性")  # 照武器技能的先后；叫法见 facts.WORDS
ESSENCE_TERMS = "基质词条"
ESSENCE_POINTS = "该武器基质可在以下淤积点刷取（{count} 个）"
ESSENCE_OTHER = "其他"
ESSENCE_MULTI = "武器基质对照"
ESSENCE_LOCATION = "重度能量淤积点"
ESSENCE_HIT = "能刷"
ESSENCE_COMMON = "能同时刷这 {count} 把的：{names}"
ESSENCE_SEPARATE = "没有哪个点能同时刷这 {count} 把，下面按能刷的把数排"
SOON = "前瞻"  # 还没实装的，游戏的「培养总览」也这样标
ESSENCE_FOOT = "数据来源 AKEData · 基质<br>数据版本 {version}"

# 技能图标照游戏里的画：四种技能的底图不一样，颜色是技能的伤害属性（data.icon_colour）；读不到颜色时是灰的
SKILL_GREY = "#888888"
_FAN = '<path d="M64 64 115.5 86A56 56 0 0 1 12.5 86Z"/>'
_RING = '<circle cx="64" cy="64" r="{}" fill="none" stroke="#fff" stroke-width="{}" stroke-opacity="{}"/>'
SKILL_MARKS = {  # 技能的种类（data.SKILL_TYPES）→ 底图
    0: _FAN,
    1: _RING.format(57.5, 3, .5) + _RING.format(51, 4, 1) + _FAN,
    3: _RING.format(53, 4, 1) + _FAN,
    2: '<circle cx="64" cy="64" r="56"/>',
}

CSS = """
body { width: %dpx; padding: 20px; }
.mh { display: flex; align-items: baseline; gap: 12px; margin-top: 16px; padding: 2px 0 6px; border-bottom: 1px solid #4d4d4d; }
.mh b { font-size: 28px; font-weight: 900; }
.mh b:before { content: ""; display: inline-block; width: 8px; height: 23px; margin-right: 12px; vertical-align: -2px; background: #d9d9d9; }
.mh span { margin-left: auto; font-family: var(--ef-num); font-weight: 600; font-size: 15px; letter-spacing: 3px; color: var(--ef-sub); text-transform: uppercase; }
.ef-head .code b.stars { color: var(--ef-yellow); font-family: var(--ef-cjk); font-size: 24px; letter-spacing: 3px; margin-top: 4px; }
.ef-head .eng { font-family: var(--ef-num); font-weight: 500; letter-spacing: 1px; font-size: 20px; color: #b9b9b2; }
.ef-sec { margin-top: 10px; }
.ef-sec > h3 { padding: 6px 14px; }
.ef-sec > h3 small { font-size: 16px; }
.ef-tag { font-size: 15px; }
.ef-tail .ln { font-size: 17px; }
.ef-foot { font-size: 15px; }

/* 最上面：图在左、短信息在右，干员的满级属性再放在它们右边 */
.facts { display: grid; grid-template-columns: minmax(0, 1fr) 270px; gap: 10px; }
.facts .ef-sec { display: flex; flex-direction: column; }
.facts .tiles { flex: 1; }
.id { display: flex; flex: 1; }
.id .art { flex: none; width: 164px; margin: 12px; }
.id .say { flex: 1; min-width: 0; display: flex; flex-direction: column; border-left: 1px solid var(--ef-line-2); }
.tiles { display: grid; grid-template-columns: 1fr 1fr; gap: 1px; background: var(--ef-line-2); }
.tiles.four { grid-template-columns: repeat(4, 1fr); }
.tile { display: flex; flex-direction: column; justify-content: center; align-items: flex-start; background: var(--ef-panel); padding: 5px 14px; min-width: 0; }
.tile.wide { grid-column: span 2; }
.tile small { font-size: 15px; color: var(--ef-sub); }
.tile b { font-size: 21px; line-height: 31px; margin-top: 1px; }
.tile b.n { font-family: var(--ef-num); font-weight: 700; font-size: 27px; letter-spacing: .5px; }
.tile.hl b { line-height: 28px; margin: 3px 0 1px; background: var(--ef-lit); padding: 0 8px; box-shadow: inset 0 2px 0 var(--ef-yellow); color: var(--ef-yellow); }
.note { padding: 7px 14px; font-size: 17px; font-weight: 700; background: var(--ef-yellow); border-top: 1px solid var(--ef-edge); color: var(--ef-on); }
.art { position: relative; display: flex; justify-content: center; align-items: center; background: var(--ef-panel-2); border: 1px solid var(--ef-line); }
.art:before, .art:after { content: ""; position: absolute; width: 14px; height: 14px; border: 0 solid var(--ef-edge); }
.art:before { left: -1px; top: -1px; border-left-width: 3px; border-top-width: 3px; }
.art:after { right: -1px; bottom: -1px; border-right-width: 3px; border-bottom-width: 3px; }
.art img { display: block; width: 100%%; }
.deco { padding: 10px 14px; font-size: 17px; line-height: 1.6; color: var(--ef-sub); }

/* 一个技能：左边竖栏里是游戏的图标和它是哪一种 */
.sk { position: relative; padding-left: 104px; }
.sk:before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 104px; background: #161616; border-right: 1px solid var(--ef-line); }
.sk > h3 { padding: 9px 14px 7px; font-size: 25px; }
.sk > h3:before { display: none; }
.sk > h3 svg { position: absolute; left: 14px; top: 14px; width: 76px; height: 76px; }
.sk > h3 span { position: absolute; left: 0; top: 96px; width: 104px; text-align: center; font-size: 19px; line-height: 26px; font-weight: 700; }
.sk .in { min-height: 84px; }  /* 说明再短，竖栏里的字也放得下 */

/* skill / talent panels */
.ef-sec > h3 .ef-tag { font-weight: 400; }
.body { padding: 7px 14px 8px; }
.desc { font-size: 17px; line-height: 1.55; color: #d9dad5; }
.up { font-family: var(--ef-num); font-weight: 700; margin: 0 1px; color: var(--ef-yellow); }
.down { font-family: var(--ef-num); font-weight: 700; color: var(--ef-red); }
.key { font-weight: 700; color: var(--ef-yellow); }
.info { color: var(--ef-faint); }
.form { margin-top: 10px; padding: 8px 0 0 12px; border-left: 3px solid var(--ef-yellow); border-top: 1px solid var(--ef-line-2); }
.desc > .form:first-child { margin-top: 0; }
.form-h { margin-bottom: 2px; }
.form-h b { display: inline-block; padding: 0 8px; margin-right: 10px; background: var(--ef-chip); color: var(--ef-yellow); font-size: 16px; }
.form-h .when { font-size: 16px; color: var(--ef-sub); }
table { width: 100%%; border-collapse: collapse; }
td, th { border-top: 1px solid var(--ef-line-2); padding: 4px 14px; font-size: 17px; vertical-align: top; text-align: left; }
tr:first-child td, tr:first-child th { border-top: 0; }
th { width: 74px; padding-right: 0; line-height: 1.6; color: var(--ef-sub); font-weight: 700; white-space: nowrap; }
table.vals { border-top: 1px solid var(--ef-line); table-layout: fixed; }
table.vals th, table.vals td { padding: 2px 8px; line-height: 24px; border-top: 1px solid var(--ef-line-2); }
table.vals th { width: 40%%; padding-left: 14px; white-space: normal; font-weight: 400; color: #d9dad5; background: var(--ef-panel-2); }
table.vals td { width: 15%%; text-align: center; font-family: var(--ef-num); font-weight: 600; color: var(--ef-ink); border-left: 1px solid var(--ef-line-2); }
table.vals td.same { color: var(--ef-faint); font-weight: 400; }
table.vals td:last-child { background: var(--ef-lit); color: var(--ef-yellow); font-weight: 700; }
table.vals thead th { width: 15%%; background: var(--ef-chip); color: #fff; font-family: var(--ef-num); font-weight: 600; font-size: 16px; letter-spacing: 1px; text-align: center; border: 0; }
table.vals thead th:first-child { width: 40%%; text-align: left; font-family: inherit; letter-spacing: 0; color: var(--ef-sub); }
table.vals thead th:last-child { color: var(--ef-yellow); box-shadow: inset 0 3px 0 var(--ef-yellow); }
/* 四级都一样的数值：紧跟在名字后面，靠右会正好落在上面 Lv9 那一列下面 */
.flat { display: grid; grid-template-columns: 1fr 1fr; background: var(--ef-panel-2); }
.flat div { display: flex; align-items: center; gap: 12px; padding: 2px 14px; font-size: 17px; line-height: 24px; color: #d9dad5; border-top: 1px solid var(--ef-line-2); }
.flat div:nth-child(even) { border-left: 1px solid var(--ef-line-2); }
.flat b { font-family: var(--ef-num); font-weight: 600; color: var(--ef-ink); }
table.pots { margin: 4px 0; }
th.pt { width: 88px; }
th.pt span { display: inline-block; min-width: 24px; margin-left: 4px; text-align: center; font-family: var(--ef-num); font-weight: 700;
  background: var(--ef-chip); color: var(--ef-yellow); }
td b { color: var(--ef-ink); }
.lgs { display: grid; grid-template-columns: repeat(2, 1fr); gap: 0 14px; padding: 4px 14px 6px; }
.lg .lh { display: flex; align-items: center; gap: 10px; padding: 7px 0; border-bottom: 2px solid var(--ef-edge); }
.lg .lh img, .lg .lh .ph { width: 38px; height: 38px; flex: none; background: var(--ef-chip); }
.lg .lh b { font-size: 20px; font-weight: 900; }
.lg .lh .ef-tag { margin-left: auto; }
.lr { display: flex; gap: 8px; padding: 7px 0; border-bottom: 1px dashed var(--ef-line-2); }
.lr:last-child { border-bottom: 0; }
.lr .px { flex: none; width: 30px; height: 30px; line-height: 30px; text-align: center; font-size: 18px; font-weight: 700; background: var(--ef-chip); color: var(--ef-yellow); }
.lr .desc { font-size: 16px; line-height: 1.5; }
.lr small { display: block; font-size: 15px; color: var(--ef-sub); }

/* 武器：数值词条两栏，被动占满一行 */
.wpn .id .art { width: 190px; }
.stats { display: grid; grid-template-columns: 1fr 1fr; gap: 0 10px; }
.stats .ef-sec:last-child:nth-child(odd) { grid-column: span 2; }
table.lvs td { padding: 2px 8px 2px 6px; font-size: 16.2px; }  /* 再大一点，不少武器的「加。」两个字要另起一行，九级就多九行 */
table.lvs tr:not(:last-child) br { display: none; }  /* 九级是同一段话，只有满级一句一行；前面八级接着写，不然图太长 */
table.lvs th { width: 48px; padding: 2px 0 2px 14px; vertical-align: middle; font-family: var(--ef-num); font-weight: 600; color: var(--ef-ink); }
table.lvs tr:last-child th, table.lvs tr:last-child td { background: var(--ef-panel-2); }

/* 基质 */
.essence table th { width: 96px; }
.essence .id table { flex: 1; }
.essence .id td, .essence .id th { vertical-align: middle; font-size: 19px; }
.essence .spots { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; padding: 2px 0 10px; }
.essence .spot { display: flex; align-items: center; gap: 12px; padding: 6px 10px; background: var(--ef-panel-2); border: 1px solid var(--ef-line); }
.essence .spot img, .essence .spot .ph { flex: none; width: 56px; height: 56px; object-fit: contain; border-bottom: 3px solid var(--ef-yellow); }
.essence .spot b { font-size: 20px; }
.essence-cards { display: flex; gap: 14px; }
.essence-cards .ef-sec { flex: 1; min-width: 0; display: flex; gap: 12px; padding: 12px; align-items: center; }
.essence-cards img, .essence-cards .ph { width: 72px; height: 72px; object-fit: contain; flex: none; }
.essence-cards b { font-size: 21px; display: block; margin-bottom: 6px; }
.essence-cards b i { margin-left: 8px; padding: 1px 8px; vertical-align: 2px; font-style: normal; font-size: 15px; background: var(--ef-yellow); color: var(--ef-on); }
.essence-cards .ef-tag { margin: 2px 4px 2px 0; white-space: nowrap; }
table.gems { table-layout: fixed; }
.gems th, .gems td { width: auto; text-align: center; padding: 6px 3px; vertical-align: middle;
  border: 1px solid var(--ef-line); white-space: normal; font-size: 18px; color: var(--ef-ink); }
.gems thead tr:first-child th { background: var(--ef-chip); color: var(--ef-yellow); }
.gems tbody th { padding: 8px 14px; text-align: left; background: var(--ef-panel-2); }
.gems th small { float: right; font-size: 15px; font-weight: 400; color: var(--ef-sub); line-height: 29px; }
.dot { display: inline-block; width: 18px; height: 18px; border-radius: 50%%; vertical-align: -2px; background: var(--ef-yellow); }
.ef-sec > h3 small .dot { width: 14px; height: 14px; margin-right: 7px; vertical-align: -1px; }
.gems tr.hit > * { background: rgba(255,225,0,.13); }

/* equipment sets and build statistics */
.use { padding: 6px 14px 2px; }
.use.two { columns: 2; column-gap: 30px; }
.use .row { display: flex; align-items: center; gap: 10px; padding: 4px 0; font-size: 17px; break-inside: avoid; }
.use .row b { flex: none; width: 116px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.use .bar { flex: 1; height: 16px; background: var(--ef-panel-2); border: 1px solid var(--ef-line); }
.use .bar u { display: block; height: 100%%; background: var(--ef-yellow); border-right: 1px solid var(--ef-edge); }
.use .row span { flex: none; width: 112px; text-align: right; font-family: var(--ef-num); font-weight: 700; font-size: 18px; }
.use .row span i, .typ .grp span i, .lineup span i { font-style: normal; font-family: var(--ef-cjk); font-weight: 400; font-size: 15px; color: var(--ef-sub); margin-left: 4px; }
/* 推荐武器：三把并排 */
.arms { display: grid; grid-template-columns: repeat(3, 1fr); gap: 1px; background: var(--ef-line-2); }
.arm { position: relative; display: flex; align-items: center; gap: 12px; min-width: 0; padding: 12px 14px; background: var(--ef-panel); }
.arm img, .arm .ph { flex: none; width: 96px; height: 96px; object-fit: contain; background: var(--ef-well); border: 1px solid var(--ef-line); border-bottom: 4px solid var(--c); }
.arm > div:last-child { flex: 1; min-width: 0; }
.arm b { display: block; font-size: 20px; line-height: 27px; }
.arm .ef-tag { position: absolute; left: 14px; top: 12px; }  /* 武器都是斜着放的，图的左上角空着 */
.arm p { font-family: var(--ef-num); font-weight: 700; font-size: 25px; line-height: 32px; margin-top: 2px; }
.arm p i { font-style: normal; font-family: var(--ef-cjk); font-weight: 400; font-size: 15px; color: var(--ef-sub); margin-left: 6px; }
/* 组队：左边队友，右边完整阵容 */
.team { display: grid; grid-template-columns: 1fr 1fr; }
.mate:only-child { grid-column: span 2; columns: 2; column-gap: 30px; }
.mate .row b { display: flex; align-items: center; gap: 8px; width: 132px; }
.mate .row b img, .mate .row b .ph { width: 36px; height: 36px; flex: none; object-fit: cover; background: var(--ef-well); border: 1px solid var(--ef-line); }
.lineups { padding: 8px 14px 2px; border-left: 1px solid var(--ef-line-2); }
.lineups .tt { font-size: 16px; color: var(--ef-sub); }
.lineup { display: flex; align-items: center; gap: 6px; padding: 6px 0; border-top: 1px dashed var(--ef-line-2); }
.tt + .lineup { border-top: 0; }
.lineup img, .lineup .ph { width: 58px; height: 58px; flex: none; object-fit: cover; background: var(--ef-well); border: 1px solid var(--ef-line); border-bottom: 3px solid var(--ef-yellow); }
.lineup img.self { border-bottom-color: var(--ef-edge); }
.lineup span { margin-left: auto; font-family: var(--ef-num); font-weight: 700; font-size: 18px; }
/* 一套配装：上面一行是谁在用，下面四件两件一行 */
.typ { margin: 0 14px; padding: 8px 0 4px; border-top: 2px solid var(--ef-line); font-size: 17px; }
h3 + .typ { border-top: 0; }
.build { display: grid; grid-template-columns: 1fr 1fr; gap: 0 20px; align-items: center; }
.build .use { padding: 0; }
.build .use:first-child, .build .lo { grid-column: span 2; }
.typ .grp { display: flex; align-items: baseline; gap: 8px; padding: 2px 0 6px; }
.typ .grp b { font-size: 18px; font-weight: 900; padding: 0 6px; background: var(--ef-chip); color: #f4f4f0; }
.typ .grp span { font-family: var(--ef-num); font-weight: 700; font-size: 18px; }
.typ .few { padding: 2px 0 8px; font-size: 16px; color: var(--ef-sub); }
.typ .lo { padding: 2px 0; font-size: 16px; color: var(--ef-sub); }
.typ .lo b { font-family: var(--ef-num); font-size: 18px; color: var(--ef-ink); }
.typ .pc { display: flex; gap: 10px; align-items: center; align-self: stretch; padding: 5px 0; border-top: 1px dashed var(--ef-line-2); }
.typ .pc img, .typ .pc .ph { flex: none; width: 52px; height: 52px; object-fit: contain; background: var(--ef-well); border: 1px solid var(--ef-line); border-bottom: 3px solid var(--ef-yellow); }
.typ .pc > div { flex: 1; min-width: 0; }
.typ .pc b { font-size: 18px; }
.typ .pc small { margin-left: 8px; font-size: 15px; color: var(--ef-sub); }
.typ .rf { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
.typ .rf span { font-size: 15px; line-height: 23px; padding: 0 4px; border: 1px solid var(--ef-line); background: var(--ef-panel); white-space: nowrap; }
.typ .rf span em { font-style: normal; font-family: var(--ef-num); font-weight: 700; font-size: 16px; margin-left: 4px; }
.typ .rf span.hot { background: var(--ef-lit); border-color: var(--ef-lit); box-shadow: inset 0 2px 0 var(--ef-yellow); font-weight: 700; color: var(--ef-yellow); }
.hint { padding: 6px 14px 10px; font-size: 15px; line-height: 1.6; color: var(--ef-sub); }
table.eq td { padding: 3px 10px; vertical-align: middle; }
table.eq td.ic { width: 60px; padding-right: 0; }
table.eq td.ic img { display: block; width: 50px; height: 50px; object-fit: contain; background: var(--ef-well); border: 1px solid var(--ef-line); border-bottom: 3px solid var(--ef-yellow); }
table.eq td.nm { width: 232px; }
table.eq td.nm b { display: block; font-size: 18px; }
table.eq td.nm small { font-size: 15px; color: var(--ef-sub); white-space: nowrap; }
table.eq tr.hit td { background: rgba(255,225,0,.13); }
table.eq .at { display: flex; flex-wrap: wrap; gap: 2px 16px; font-size: 17px; }
table.eq .at span { white-space: nowrap; }
table.eq .at em { font-style: normal; font-family: var(--ef-num); font-weight: 700; font-size: 18px; margin-left: 5px; }
table.eq .at i { font-style: normal; color: var(--ef-faint); margin: 0 3px; }
/* 前瞻：下个版本的干员和武器 */
.ef-head h1 .soon { display: inline-block; margin-left: 16px; padding: 2px 12px; vertical-align: 7px; font-size: 20px; line-height: 28px; font-weight: 700; letter-spacing: 0; background: var(--ef-yellow); color: var(--ef-on); }
.tiles.one { flex: 1; grid-template-columns: repeat(3, 1fr); }
.arms.wide { grid-template-columns: 1fr; }
.arm .tm { display: inline-block; margin-left: 8px; padding: 0 7px; font-size: 16px; line-height: 23px; font-weight: 400; border: 1px solid var(--ef-line); background: var(--ef-panel-2); white-space: nowrap; }
.arm .tm:first-child { margin-left: 14px; }
.arm .ln { margin-top: 5px; font-size: 17px; line-height: 25px; color: #d9dad5; }
.arm .ln em { font-style: normal; font-family: var(--ef-num); font-weight: 700; }
.own { display: grid; grid-template-columns: repeat(3, 1fr); gap: 1px; background: var(--ef-line-2); }
.own .mat:last-child:nth-child(3n+2) { grid-column: span 2; }
.own .mat:last-child:nth-child(3n+1) { grid-column: span 3; }
.mat { display: flex; align-items: center; gap: 12px; padding: 10px 14px; background: var(--ef-panel); min-width: 0; }
.mat img, .mat .ph { flex: none; width: 72px; height: 72px; object-fit: contain; background: var(--ef-well); border: 1px solid var(--ef-line); border-bottom: 4px solid var(--c); }
.mat b { display: block; font-size: 19px; line-height: 26px; }
.mat p { font-family: var(--ef-num); font-weight: 700; font-size: 25px; line-height: 32px; }
.mat p i { font-style: normal; font-family: var(--ef-cjk); font-weight: 400; font-size: 15px; color: var(--ef-sub); margin-left: 8px; }
""" % WIDTH


def _stars(rarity: int) -> str:
    return f'RARITY<b class="stars">{"★" * rarity}</b>'


def _icon(src: str) -> str:
    return f'<img src="{escape(src)}">' if src else '<div class="ph"></div>'


def _img(src: str) -> str:
    return f'<div class="art"><img src="{escape(src)}"></div>' if src else ""


def _sec(title: str, body: str, note: str = "") -> str:
    small = f'<small class="cjk">{note}</small>' if note else ""
    return f'<div class="ef-sec"><h3>{title}{small}</h3>{body}</div>'


RICH_CSS = ""  # 游戏的文字颜色和术语图标，由插件根据索引设置（rich_css）


def rich_css(styles: dict[str, dict[str, str]], icons: dict[str, str], terms: dict[str, dict[str, str]] | None = None) -> str:
    """游戏战斗文本样式的颜色及其术语图标（本地文件），写成对应 rich_to_html 各 class 的 CSS 规则。"""
    rules = [
        ".rt { font-weight: 700; }",
        ".s-term { color: #33c2ff; }",
        ".ti { display: inline-block; width: 1.25em; height: 1.05em; margin: 0 2px 0 1px; vertical-align: -0.15em;"
        " background: center / contain no-repeat; }",
    ]
    for tag, style in sorted(styles.items()):
        cls = data.rich_class(tag)
        if style.get("color"):
            rules.append(f".{cls} {{ color: {style['color']}; }}")
        if style.get("icon") and icons.get(style["icon"]):
            rules.append(f".ti-{style['icon']} {{ background-image: url('{icons[style['icon']]}'); }}")
    done = {s.get("icon") for s in styles.values()}
    for term, style in sorted((terms or {}).items()):
        if style.get("color"):
            rules.append(f".{data.term_class(term)} {{ color: {style['color']}; }}")
        if style.get("icon") and style["icon"] not in done and icons.get(style["icon"]):
            done.add(style["icon"])
            rules.append(f".ti-{style['icon']} {{ background-image: url('{icons[style['icon']]}'); }}")
    return "\n".join(rules)


def _page(head: str, body: str, foot: str) -> str:
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{ef_theme.css()}{CSS}{RICH_CSS}</style></head>'
        f'<body class="ef">{head}{body}{foot}</body></html>'
    )


def _essence_foot(version: str) -> str:
    return ef_theme.foot(ESSENCE_FOOT.format(version=escape(version)))


def _spot(row: dict) -> str:
    return f'<div class="spot">{_icon(row.get("icon_src", ""))}<b>{escape(row["point"]["name"])}</b></div>'


def essence_weapon_html(
    weapon: dict, icon_src: str, terms: dict, rows: list[dict], version: str, note: str = "", said: dict[str, str] | None = None,
) -> str:
    """单把武器：按刻写券分组，只列三条词条都能刷到的点。said 是 facts.words：游戏现在怎么叫。"""
    head = ef_theme.head(
        ESSENCE_KICKER, escape(weapon["name"]), f'<span class="eng">{escape(weapon.get("eng", ""))}</span>',
        _stars(weapon["rarity"]),
    )
    wanted = weapon["terms"]
    stats = "".join(
        f'<tr><th>{escape((said or {}).get(label, label))}</th><td><span class="up">{escape(terms[tid]["name"])}</span></td></tr>'
        for label, tid in zip(ESSENCE_LABELS, wanted)
    )
    caption = f'<div class="note">{escape(note)}</div>' if note else ""
    needed = _sec(ESSENCE_TERMS, f'{caption}<div class="id">{_img(icon_src)}<table>{stats}</table></div>')
    hits = [row for row in rows if row["hits"][0]]
    groups: dict[str, list[str]] = {}
    for row in hits:
        ticket = row["point"]["ticket"] or ESSENCE_OTHER
        groups.setdefault(ticket, []).append(_spot(row))
    locations = "".join(
        f'<div class="typ"><div class="grp"><b>{escape(ticket)}</b></div><div class="spots">{"".join(spots)}</div></div>'
        for ticket, spots in groups.items()
    )
    costs = {row["point"]["stamina"] for row in hits}
    hint = f'<div class="hint">{ESSENCE_NOTE.format(stamina=costs.pop())}</div>' if len(costs) == 1 else ""
    points = _sec(ESSENCE_POINTS.format(count=len(hits)), locations + hint)
    return _page(head, f'<div class="essence">{needed}{points}</div>', _essence_foot(version))


def _point_heading(point: dict) -> str:
    return f'<th>{escape(point["name"])}<small>{escape(point["ticket"])}</small></th>'


def _essence_table(header: str, rows: str) -> str:
    return (
        '<table class="gems"><colgroup><col style="width:280px"></colgroup>'
        f'<thead>{header}</thead><tbody>{rows}</tbody></table>'
    )


def essence_multi_html(
    weapons: list[dict], icons: dict[str, str], terms: dict, rows: list[dict], version: str,
) -> str:
    """对照各把武器的刷取地点，优先标出所有武器都能刷的点；一把都刷不了的点不列。"""
    head = ef_theme.head(ESSENCE_KICKER, ESSENCE_MULTI)
    cards = ""
    for weapon in weapons:
        tags = "".join(f'<span class="ef-tag y">{escape(terms[tid]["name"])}</span>' for tid in weapon["terms"])
        cards += (
            f'<div class="ef-sec">{_icon(icons.get(weapon["id"], ""))}'
            f'<div><b>{escape(weapon["name"])}{f"<i>{SOON}</i>" if weapon.get("coming") else ""}</b>{tags}</div></div>'
        )
    common = [escape(row["point"]["name"]) for row in rows if all(row["hits"])]
    summary = (ESSENCE_COMMON if common else ESSENCE_SEPARATE).format(count=len(weapons), names="、".join(common))
    names = "".join(f'<th>{escape(w["name"])}</th>' for w in weapons)
    header = f'<tr><th>{ESSENCE_LOCATION}</th>{names}</tr>'
    lines = ""
    for row in rows:
        if not any(row["hits"]):
            continue
        cells = "".join(
            '<td><i class="dot"></i></td>' if hit else "<td></td>" for hit in row["hits"]
        )
        start = '<tr class="hit">' if all(row["hits"]) else "<tr>"
        lines += f'{start}{_point_heading(row["point"])}{cells}</tr>'
    body = f'<div class="essence-cards">{cards}</div>' + _sec(summary, _essence_table(header, lines), f'<i class="dot"></i>{ESSENCE_HIT}')
    return _page(head, body, _essence_foot(version))


def _levels(skill: dict) -> str:
    return '<table class="lvs">' + "".join(
        f'<tr><th class="lv">Lv{i}</th><td class="desc">{lv}</td></tr>' for i, lv in enumerate(skill["levels"], 1)
    ) + "</table>"


def weapon_html(weapon: dict, icon_src: str, version: str, note: str = "") -> str:
    stat_boxes = "".join(_sec(escape(s["name"]), _levels(s)) for s in weapon["skills"] if not s.get("own"))
    passive_box = "".join(_sec(f'{escape(s["name"])}<span class="ef-tag y">被动</span>', _levels(s)) for s in weapon["skills"] if s.get("own"))
    owner = escape(weapon["owner"]) if weapon["owner"] else "—"
    head = ef_theme.head(
        "Arknights: Endfield · Weapon",
        escape(weapon["name"]),
        f'<span class="eng">{escape(weapon["eng"])}</span>',
        _stars(weapon["rarity"]),
    )
    body = f"""
<div class="ef-sec wpn">
  <h3>武器信息</h3>
  <div class="id">
    {_img(icon_src)}
    <div class="say">
      <div class="tiles">
        <div class="tile"><small>类型</small><b>{escape(weapon["type"])}</b></div>
        <div class="tile{" hl" if weapon["owner"] else ""}"><small>专属干员</small><b>{owner}</b></div>
        <div class="tile"><small>满级攻击（Lv{weapon["max_lv"]}）</small><b class="n">{weapon["max_atk"]}</b></div>
        <div class="tile"><small>稀有度</small><b><span class="ef-num" style="font-weight:700;font-size:27px">{weapon["rarity"]}</span> 星</b></div>
      </div>
      {f'<div class="note">{escape(note)}</div>' if note else ""}
      <div class="deco">{escape(weapon["deco"])}</div>
    </div>
  </div>
</div>
<div class="mh"><b>武器数据详表</b><span>Weapon Data</span></div>
<div class="stats">{stat_boxes}</div>
{passive_box}"""
    foot = ef_theme.foot(f'数据来源 AKEData · 武器/{escape(weapon["name"])}<br>数据版本 {escape(version)}')
    return _page(head, body, foot)


def _usage_rows(rows: list[tuple[str, int, int]]) -> str:
    """为 (标签, 数量, 总数) 画条形图。"""
    return "".join(
        f'<div class="row"><b>{escape(label)}</b><div class="bar"><u style="width:{round(count / max(total, 1) * 100)}%"></u></div>'
        f"<span>{round(count / max(total, 1) * 100)}%<i>{count} 人</i></span></div>"
        for label, count, total in rows
    )


# 这几节统计的是所有已绑定的用户，不只是发指令的这个群
WEAPONS_TITLE = "推荐武器"
BUILDS_TITLE = "配装统计"
TEAM_TITLE = "组队统计"
WEARERS_TITLE = "穿戴统计"
REFINE_MARGIN = 0.1  # 与该装备精锻最多的词条相差不超过这个值的词条，都标为用户主练的词条


def _piece_rows(build: dict, pieces: dict[str, dict]) -> tuple[str, bool]:
    """一套配装的各件装备及其精锻标记；返回 (html, 是否画了任何标记)。"""
    html, refined = "", False
    for piece in build["pieces"]:
        info = pieces.get(piece["name"], {})
        icon = f'<img src="{escape(info["src"])}">' if info.get("src") else '<div class="ph"></div>'
        chips = ""
        if piece.get("refine") and info.get("attrs"):  # 散件有两个词条，套装件有三个
            refined = True
            levels = piece["refine"][: len(info["attrs"])]
            chips = '<div class="rf">' + "".join(
                f'<span{" class=hot" if level >= 1 and level >= max(levels) - REFINE_MARGIN else ""}>{escape(attr)}<em>{level:.1f}</em></span>'
                for attr, level in zip(info["attrs"], levels)
            ) + "</div>"
        html += f'<div class="pc">{icon}<div><b>{escape(piece["name"])}</b><small>{escape(piece["slot"])}</small>{chips}</div></div>'
    return html, refined


def _share(count: int, total: int) -> str:
    return f"{round(count / total * 100)}%" if count * 200 >= total else "&lt;1%"


def _weapons_box(weapons: list[dict], carriers: int, min_sample: int, most: Limits = Limits()) -> str:
    """推荐武器：群友给这个干员装备最多的几把，weapons 每把是 {"name", "rarity", "count", "own": 是不是专武, "src": 图}。
    carriers 是一共统计了几个人，0 是人还太少，列的是游戏自己推荐的。"""
    if not weapons:
        return ""
    cells = "".join(
        f'<div class="arm" style="--c:{ef_theme.RARITY_COLOR.get(w["rarity"], "")}">{_icon(w["src"])}'
        + ('<span class="ef-tag y">专武</span>' if w["own"] else "") + f'<div><b>{escape(w["name"])}</b>'
        + (f'<p>{_share(w["count"], carriers)}<i>{w["count"]} 人</i></p>' if carriers else "") + "</div></div>"
        for w in weapons
    )
    how = (f"统计自已绑定用户 Lv{most.gear_level} 以上的该干员装备着的武器，每天更新；不是官方推荐。" if carriers
           else f"装备武器的用户不足 {min_sample} 人，暂时列出游戏推荐的武器。")
    return _sec(WEAPONS_TITLE, f'<div class="arms">{cells}</div><div class="hint">{how}</div>', f"{carriers} 人已装备" if carriers else "")


def _builds_box(builds: dict | None, min_sample: int, pieces: dict[str, dict], by_potential: bool = False, most: Limits = Limits()) -> str:
    """已绑定用户给这个干员用的配装；游戏数据里没有官方推荐。

    by_potential（6 星干员）：每个潜能分组（endfield_guide.builds.POTENTIAL_GROUPS）一块，展示该组
    最常用的套装；不足 `min_sample` 人的组会注明。否则展示最常用的几个套装，第一个总带上配装，
    后面的只有在至少 `min_sample` 位用户用这个套装时才带配装。
    每套配装都是该套装下穿的人最多的整套组合。
    `pieces` 把列出的装备名映射到 {"src": 图标, "attrs": [词条名]}。
    """
    blocks_of = (builds or {}).get("by_potential" if by_potential else "builds") or []
    total = sum(block["n"] for block in blocks_of) if by_potential else (builds or {}).get("n", 0)
    if total < min_sample:
        body = f'<div class="hint">已成套的用户不足 {min_sample} 人，暂无统计。</div>'
        return _sec(BUILDS_TITLE, body)
    blocks, refined = "", False
    for rank, build in enumerate(blocks_of):
        head = f'<div class="grp"><b>{escape(build["group"])}</b><span>{build["n"]}<i>人</i></span></div>' if by_potential else ""
        if by_potential and (build["n"] < min_sample or not build.get("set")):
            blocks += f'<div class="typ build">{head}<div class="few">不足 {min_sample} 人，暂无统计</div></div>'
            continue
        share = _usage_rows([(build["set"], build["set_count"], build["n"])])
        detail = ""
        if by_potential or rank == 0 or build["set_count"] >= min_sample:
            rows, chips = _piece_rows(build, pieces)
            refined = refined or chips
            detail = f'<div class="lo">这套完整配装 <b>{build["count"]}</b> 人在穿</div>{rows}'
        blocks += f'<div class="typ build">{head}<div class="use">{share}</div>{detail}</div>'
    refine_hint = f"词条后的数字是这样穿的用户对该词条的平均精锻次数（满 {most.refine} 次），黄字是这件装备上用户精锻最多的词条。" if refined else ""
    how = ("按干员潜能分两组，每组是用得最多的套装，以及该套装下最多用户穿的完整配装（{0} 件一起算）。" if by_potential
           else "每个套装下面是穿这套的用户里最多人穿的完整配装（{0} 件一起算）。").format(len(most.slots))
    body = (
        f"{blocks}"
        f'<div class="hint">{how}{refine_hint}统计自已绑定用户 Lv{most.gear_level} 以上、已凑齐 3 件套的该干员，每天更新；不是官方推荐。发送 /套装名 查看套装详情。</div>'
    )
    return _sec(BUILDS_TITLE, body, f"{total} 人已成套")


TEAM_MIN = 3  # 人数；少于这个就没有参考意义


def _partners_box(team: dict | None, mates: dict[str, dict], self_id: str, self_src: str) -> str:
    """已绑定用户在战争回响 / 影拓丰碑通关中让这个干员和谁组队，以及最常见的完整阵容。"""
    if not team or team["n"] < TEAM_MIN:
        return _sec(TEAM_TITLE, f'<div class="hint">用这名干员通关过高难关卡的用户不足 {TEAM_MIN} 人，暂无统计。</div>')

    def face(cid: str, cls: str = "") -> str:
        src = self_src if cid == self_id else mates.get(cid, {}).get("src", "")
        return f'<img class="{cls}" src="{escape(src)}">' if src else '<div class="ph"></div>'

    rows = "".join(
        f'<div class="row"><b>{face(cid)}{escape(mates.get(cid, {}).get("name", cid))}</b><div class="bar"><u style="width:{round(count / team["n"] * 100)}%"></u></div>'
        f'<span>{round(count / team["n"] * 100)}%<i>{count} 人</i></span></div>'
        for cid, count in team["mates"]
    )
    lineups = "".join(
        f'<div class="lineup">{"".join(face(c, "self" if c == self_id else "") for c in sorted(ids, key=lambda c: c != self_id))}<span>{count}<i>人</i></span></div>'
        for ids, count in team["teams"] if count >= 2
    )
    lineups = f'<div class="lineups"><div class="tt">常见完整阵容</div>{lineups}</div>' if lineups else ""
    body = f'<div class="team"><div class="use mate">{rows}</div>{lineups}</div><div class="hint">统计自已绑定用户的战争回响、影拓丰碑通关阵容，百分比为带过这名干员的用户中与该干员同队过的比例；每人每种组合只计一次，每天更新。</div>'
    return _sec(TEAM_TITLE, body, f'{team["n"]} 人带过')


def _wearing(most: Limits, said: dict[str, str]) -> str:
    """每样部位能穿几件：1 护甲、1 护手、2 配件。"""
    worn = Counter(most.slots)
    return "、".join(f"{worn[part]} {said[name]}" for part, name in data.EQUIP_PARTS.items() if worn[part])


def equip_set_html(
    equip_set: dict, icons: dict[str, str], version: str, usage: dict | None, min_sample: int, asked: str = "", index: dict | None = None,
) -> str:
    """index 是资料库的索引，上限和叫法从里面读；operator_html 也一样。"""
    most = limits(index)
    parts: dict[str, list[dict]] = {}
    for piece in equip_set["pieces"]:
        parts.setdefault(piece["part"], []).append(piece)
    tables = ""
    for part, pieces in parts.items():
        rows = ""
        for piece in pieces:
            attrs = "".join(
                f'<span>{escape(a["name"])}<em>{a["base"]}</em>' + (f'<i>→</i><em>{a["max"]}</em>' if a["max"] else "") + "</span>"
                for a in piece["attrs"]
            )
            icon = f'<img src="{escape(icons[piece["id"]])}">' if icons.get(piece["id"]) else ""
            rows += (
                f'<tr{" class=hit" if piece["name"] == asked else ""}><td class="ic">{icon}</td>'
                f'<td class="nm"><b>{escape(piece["name"])}</b><small>{"★" * piece["rarity"]} · Lv{piece["level"]} · {escape(piece.get("main_attr") or "防御力")} {piece["defense"]}</small></td>'
                f'<td><div class="at">{attrs}</div></td></tr>'
            )
        tables += _sec(escape(part), f'<table class="eq">{rows}</table>', f"{len(pieces)} 件可选")
    loose = bool(equip_set.get("loose"))
    if usage and usage["n"] >= min_sample:
        share = (f"百分比为该干员（Lv{most.gear_level} 以上）的用户中至少穿了这个系列一件的比例" if loose else "百分比为该干员已成套的用户中使用本套装的比例")
        use_body = (
            f'<div class="use two">{_usage_rows(usage["operators"])}</div>'
            f'<div class="hint">{share}；统计自已绑定用户 Lv{most.gear_level} 以上的干员，每天更新。</div>'
        )
        use_box = _sec(WEARERS_TITLE, use_body, f'{usage["n"]} 人在穿' if loose else f'{usage["n"]} 套')
    else:
        use_box = _sec(WEARERS_TITLE, f'<div class="hint">穿{"这个系列" if loose else "这套"}的用户不足 {min_sample} 人，暂无统计。</div>')
    head = ef_theme.head(
        "Arknights: Endfield · " + ("Loose Equipment" if loose else "Equipment Set"),
        escape(equip_set["name"]),
        f'<span class="eng">{"散件（不属于任何套装）" if loose else "装备套装"} · {escape(equip_set["domain"])}</span>',
        _stars(equip_set["rarity"]),
    )
    count_tile = (
        '<div class="tile"><small>套装效果</small><b>无</b></div>' if loose
        else f'<div class="tile"><small>生效件数</small><b><span class="ef-num" style="font-weight:700;font-size:27px">{equip_set["count"]}</span> 件</b></div>'
    )
    effect_box = (
        _sec("套装效果", '<div class="body desc">散件不属于任何套装，没有套装效果。</div>') if loose
        else _sec(f'套装效果<span class="ef-tag y">{equip_set["count"]} 件</span>', f'<div class="body desc">{equip_set["effect"]}</div>')
    )
    wear_note = f"每个干员可穿 {escape(_wearing(most, words(index)))}" + ("。" if loose else f'，任意 {equip_set["count"]} 件同套装即生效。')
    body = f"""
<div class="ef-sec">
  <h3>{"系列信息" if loose else "套装信息"}</h3>
  <div class="tiles four">
    <div class="tile"><small>产地</small><b>{escape(equip_set["domain"]) or "—"}</b></div>
    <div class="tile"><small>穿戴等级</small><b class="n">Lv{equip_set["level"]}</b></div>
    {count_tile}
    <div class="tile"><small>可选装备</small><b><span class="ef-num" style="font-weight:700;font-size:27px">{len(equip_set["pieces"])}</span> 件</b></div>
  </div>
  {f'<div class="note">查询的装备：{escape(asked)}</div>' if asked else ""}
</div>
{effect_box}
{use_box}
<div class="mh"><b>装备列表</b><span>Equipment</span></div>
{tables}
<div class="hint" style="padding-left:0">属性为 未精锻 → 精锻满级 的数值；{wear_note}</div>"""
    foot = ef_theme.foot(f'数据来源 AKEData · {"装备" if loose else "装备套装"}/{escape(equip_set["name"])}<br>数据版本 {escape(version)}')
    return _page(head, body, foot)


def _skill_table(rows: list[dict], columns: list[str]) -> str:
    """技能专精前后各级的数值，最高等级那一列突出显示；每级都一样的排在表下面，两项一行。"""
    fixed = [row for row in rows if len(set(row["values"])) == 1]
    rows = [row for row in rows if row not in fixed]
    flat = "".join(f'<div>{escape(row["label"])}<b>{escape(row["values"][0])}</b></div>' for row in fixed)
    flat = f'<div class="flat">{flat}</div>' if fixed else ""
    if not rows:
        return flat
    head = "".join(f"<th>{escape(level)}</th>" for level in columns)
    body = "".join(
        f'<tr><th>{escape(row["label"])}</th>'
        + "".join(f'<td{" class=\"same\"" if i and value == row["values"][i - 1] else ""}>{escape(value)}</td>' for i, value in enumerate(row["values"]))
        + "</tr>"
        for row in rows
    )
    return f'<table class="vals"><thead><tr><th>技能等级</th>{head}</tr></thead><tbody>{body}</tbody></table>{flat}'


def _skill_mark(skill: dict, icons: dict[str, str]) -> str:
    src = icons.get(skill["icon"], "")
    icon = f'<image href="{escape(src)}" x="1" y="1" width="126" height="126"/>' if src else ""
    return f'<svg viewBox="0 0 128 128" fill="{escape(skill.get("colour") or SKILL_GREY)}">{SKILL_MARKS.get(skill.get("kind"), _FAN)}{icon}</svg>'


def _skill_form(form: dict) -> str:
    """技能在干员两种形态之一下的效果。"""
    when = f'<span class="when">{form["when"]}</span>' if form.get("when") else ""
    return f'<div class="form"><div class="form-h"><b>{escape(form["name"])}</b>{when}</div>{form["desc"]}</div>'


def operator_html(
    op: dict, icon_src: str, version: str, signature_name: str, weapons: tuple[list[dict], int] = ([], 0), builds: dict | None = None, min_sample: int = 3, pieces: dict | None = None,
    logistics_icons: dict[str, str] | None = None, team: dict | None = None, mates: dict[str, dict] | None = None,
    skill_icons: dict[str, str] | None = None, index: dict | None = None,
) -> str:
    most, columns = limits(index), skill_columns(limits(index))
    stats = "".join(f'<div class="tile"><small>{escape(k)}</small><b class="n">{v}</b></div>' for k, v in op["stats"])
    skills = "".join(
        f'<div class="ef-sec sk"><h3>{_skill_mark(s, skill_icons or {})}{escape(s["name"])}<span>{escape(s["type"])}</span></h3><div class="in">'
        f'<div class="body desc">{s["desc"]}{"".join(_skill_form(form) for form in s.get("forms", ()))}</div>{_skill_table(s.get("table") or [], columns)}</div></div>'
        for s in op["skills"]
    )
    talents = "".join(
        _sec(f'{escape(t["name"])}<span class="ef-tag">天赋</span>', f'<div class="body desc">{t["desc"]}</div>')
        for t in op["talents"]
    )
    potentials = "".join(
        f'<tr><th class="pt">潜能<span>{p["level"]}</span></th><td class="desc"><b>{escape(p["name"])}</b>　{p["desc"]}</td></tr>'
        for p in op["potentials"]
    )
    logistics = "".join(
        f'<div class="lg"><div class="lh">{_icon((logistics_icons or {}).get(slot["icon"], ""))}<b>{escape(slot["name"])}</b>'
        f'<span class="ef-tag">{escape(slot["room"])}</span></div>'
        + "".join(f'<div class="lr"><span class="px">{escape(lv["postfix"])}</span><div><div class="desc">{lv["desc"]}</div><small>{escape(lv["unlock"])}</small></div></div>' for lv in slot["levels"])
        + "</div>"
        for slot in op.get("logistics", [])
    )
    head = ef_theme.head(
        "Arknights: Endfield · Operator",
        escape(op["name"]),
        f'<span class="eng">{escape(op["eng"])}</span>',
        _stars(op["rarity"]),
    )
    body = f"""
<div class="facts">
  <div class="ef-sec">
    <h3>干员信息</h3>
    <div class="id">
      {_img(icon_src)}
      <div class="say">
        <div class="tiles">
          <div class="tile hl"><small>属性</small><b>{escape(op["element"])}</b></div>
          <div class="tile"><small>职业</small><b>{escape(op["profession"])}</b></div>
          <div class="tile"><small>武器类型</small><b>{escape(op["weapon_type"])}</b></div>
          <div class="tile"><small>主 / 副能力</small><b>{escape(op["main_attr"])} / {escape(op["sub_attr"])}</b></div>
          {f'<div class="tile wide"><small>专武</small><b>{escape(signature_name)}</b></div>' if signature_name else ""}
        </div>
      </div>
    </div>
  </div>
  <div class="ef-sec">
    <h3>Lv{op.get("stat_level") or most.level} 基础属性</h3>
    <div class="tiles">{stats}</div>
  </div>
</div>
{_weapons_box(*weapons, min_sample, most)}
{_builds_box(builds, min_sample, pieces or {}, op.get("rarity") == 6, most)}
{_partners_box(team, mates or {}, op["id"], icon_src)}
<div class="mh"><b>干员资料</b><span>Operator Profile</span></div>
{skills}
{talents}
{_sec("潜能", f'<table class="pots">{potentials}</table>') if potentials else ""}
{_sec("后勤技能", f'<div class="lgs">{logistics}</div>', f"进驻{escape(words(index)['帝江号'])}舱室时生效") if logistics else ""}"""
    foot = ef_theme.foot(f'数据来源 AKEData · 干员/{escape(op["name"])}（技能为满级数值）<br>数据版本 {escape(version)}')
    return _page(head, body, foot)


SOON_WEAPONS, SOON_OWN = "可用武器和基质", "要专门攒的材料"
SOON_OWN_NOTE = "练满要的数量，每位干员都要的没列"
SOON_POINTS = "该武器基质可在以下淤积点刷取：{}"
SOON_NO_POINT, SOON_NO_TERM = "三条都有的地方现在还没有", "词条还没公布全，暂时算不出去哪刷"
SOON_UNKNOWN = "待公布"
PLAIN = "#8d8d8d"  # 两星和一星


def _count(need: dict) -> str:
    return str(need["count"] or SOON_UNKNOWN)


def _coming_weapon(weapon: dict, icons: dict[str, str], terms: dict) -> str:
    tags = "".join(f'<span class="tm">{escape(terms[t]["name"])}</span>' for t in weapon["terms"] if t in terms)
    points = weapon.get("points")
    where = SOON_NO_TERM if points is None else SOON_POINTS.format("、".join(map(escape, points))) if points else SOON_NO_POINT
    needs = "　".join(f'{escape(need["name"])} <em>{_count(need)}</em>' for need in weapon.get("needs", ()))
    return (
        f'<div class="arm" style="--c:{ef_theme.RARITY_COLOR.get(weapon["rarity"], PLAIN)}">{_icon(icons.get(weapon["icon"], ""))}'
        f'<div><b>{escape(weapon["name"])}{tags}</b><div class="ln">{where}</div>'
        + (f'<div class="ln">突破需求：{needs}</div>' if needs else "") + "</div></div>"
    )


def coming_operator_html(op: dict, weapons: list[dict], icons: dict[str, str], terms: dict, version: str) -> str:
    """还没实装的干员：现在就能提前准备的东西。weapons 是给他列的武器，points 是三条都能刷到的淤积点；icons 按图的编号找。"""
    head = ef_theme.head("Arknights: Endfield · Operator", f'{escape(op["name"])}<span class="soon">{SOON}</span>', "", _stars(op["rarity"]))
    arms = "".join(_coming_weapon(weapon, icons, terms) for weapon in weapons)
    tiles = "".join(
        f'<div class="mat" style="--c:{ef_theme.RARITY_COLOR.get(need["rarity"], PLAIN)}">{_icon(icons.get(need["icon"], ""))}<div><b>{escape(need["name"])}</b>'
        f'<p>{_count(need)}<i>{need["use"]}</i></p></div></div>' for need in op["needs"])
    facts = [("属性", op["element"]), ("职业", op["profession"])] + ([("武器类型", weapons[0]["type"])] if weapons else [])
    body = f"""
<div class="ef-sec">
  <h3>干员信息</h3>
  <div class="id">{_img(icons.get(op["id"], ""))}
    <div class="say"><div class="tiles one">{"".join(f'<div class="tile"><small>{k}</small><b>{escape(v)}</b></div>' for k, v in facts)}</div></div>
  </div>
</div>
{_sec(SOON_WEAPONS, f'<div class="arms wide">{arms}</div>') if arms else ""}
{_sec(SOON_OWN, f'<div class="own">{tiles}</div>', SOON_OWN_NOTE) if tiles else ""}"""
    foot = ef_theme.foot(f'数据来源 AKEData · 培养总览/{escape(op["name"])}<br>数据版本 {escape(version)}')
    return _page(head, body, foot)
