"""日历和开放通知的页面样式：每个游戏的图片都仿照该游戏自己的界面。

终末地在共用的 ef_theme 基础上加了 ENDFIELD 水印和英文小标题。
明日方舟按游戏菜单做成深色：近黑面板、白字、带角标的细线框、蓝色强调色、英文标签用窄体大写。
两套主题生成同样的部件（标题、分区卡片、标签、页脚），render.py 只需选一个主题。

每个活动放上它自己的横幅，像官方版本日历那样，一眼就能认出是什么。
终末地的横幅是游戏里的页签图（288 x 124，本身已向左渐隐）；明日方舟的是公告横幅（约 3:1），
在这里做渐隐。
"""

from __future__ import annotations

from html import escape

from plugins import ark_theme, ef_theme

ENDFIELD_TAGS = {"赛季": "d", "区域": "d", "丰碑": "d", "更新": "y"}

CAPTIONS = {"即将开启": "UPCOMING", "同时进行中": "IN PROGRESS"}  # 分区卡片的英文小标题

PAGE = """
body { width: %dpx; padding: 20px; }
.ak-foot, .ef-foot { display: flow-root; font-size: 15px; }
.mark { float: right; }
"""

# 时间线的结构，两款共用。--hi 是唯一的亮色，只给实心的。--row 是一块活动的高，左边的字和菱形对着它居中。
LINE = """
i { font-style: normal; }
.sum { display: flex; margin-top: 12px; background: var(--pnl); border-top: 3px solid var(--chip); }
.sum > div { flex: 1 1 0; min-width: 0; padding: 9px 18px 11px; }
.sum > div + div { box-shadow: -1px 0 var(--rule); }
.sum p { display: flex; align-items: center; gap: 11px; font-size: 17px; line-height: 22px; color: var(--sub); }
.sum i { flex: none; width: 13px; height: 13px; margin-left: 3px; border: 3px solid var(--mark); transform: rotate(45deg); }
.sum b { display: block; margin-top: 1px; font-family: var(--num); font-weight: 700; font-size: 31px; line-height: 38px; }
.sum small { display: flex; gap: 6px; font-size: 17px; line-height: 23px; color: var(--sub); white-space: nowrap; }
.sum small span { overflow: hidden; text-overflow: ellipsis; }
.sum .hot b { color: var(--red); }

.solid { --mark: var(--hi); --fill: var(--hi); } .hollow { --mark: var(--hollow); --fill: var(--pnl); } .hot { --mark: var(--red); } .solid.hot { --fill: var(--red); }
.sum i { background: var(--fill); }
.chip { display: inline-block; padding: 0 6px; font-size: 16px; font-weight: 700; line-height: 21px; box-shadow: inset 0 0 0 1px var(--mark); background: var(--fill); color: var(--ink); }
.solid .chip { color: var(--on); }

.line { margin-top: 12px; padding: 4px 0 8px; background: var(--pnl); border-top: 3px solid var(--chip); }
.st { display: flex; position: relative; }
.at { flex: none; width: 132px; min-height: calc(var(--row) + 12px); display: flex; flex-direction: column; justify-content: center; align-self: flex-start;
  text-align: right; white-space: nowrap; }
.at b { font-family: var(--num); font-weight: 700; }
.day { font-size: 16px; line-height: 27px; color: var(--sub); } .day b { margin-right: 6px; font-size: 24px; color: var(--ink); }
.day.far b { margin: 0; font-size: 20px; }
.clock { font-size: 16px; line-height: 24px; } .clock b { margin-right: 6px; font-size: 19px; }
.at small { font-size: 15px; line-height: 20px; color: var(--sub); }
.hot .at small { color: var(--red); font-weight: 700; }

.ax { flex: none; position: relative; width: 46px; }
.ax:before { content: ""; position: absolute; left: 21px; top: 0; bottom: 0; width: 3px; background: var(--off); }
.ax i { position: absolute; left: 14px; top: calc(var(--row) / 2 - 3px); width: 17px; height: 17px; border: 3px solid var(--mark);
  background: var(--fill); box-shadow: 0 0 0 4px var(--pnl); transform: rotate(45deg); }
.line > :last-child .ax:before { bottom: auto; height: calc(var(--row) / 2); }

.bd { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: var(--gap); padding: 6px 14px 6px 0; }
.st:not(.same):not(.now) .bd { border-top: 1px solid var(--rule); }
.bd h3 { padding: 0 14px; font-size: 21px; font-weight: 900; line-height: 38px; background: var(--lit); display: flex; justify-content: space-between; }
.bd h3 small { font-size: 17px; font-weight: 400; color: var(--sub); }

.now .at { min-height: 44px; } .count { font-size: 17px; line-height: 32px; color: var(--sub); }
.count b { font-family: var(--num); font-size: 21px; color: var(--ink); }
.now .ax:before { top: 22px; } .now:last-child .ax:before { content: none; }
.now .ax i { left: 16px; top: 15px; width: 13px; height: 13px; border: 0; border-radius: 50%; background: var(--ink); }

.blk { position: relative; display: flex; align-items: center; min-height: var(--row); padding: 3px 13px; overflow: hidden; background: var(--blk); }
.blk.pool { min-height: var(--tall); }
.tx { position: relative; width: calc(100% - var(--art)); text-shadow: 0 0 5px var(--blk), 0 0 5px var(--blk), 0 1px 3px var(--blk); }
.pool .tx { width: calc(100% - var(--wide)); } .bare .tx { width: 100%; }
.tx h4, .pl span > b { font-size: 20px; font-weight: 900; line-height: 27px; overflow-wrap: anywhere; text-wrap: balance; }
.tx h4.q { text-indent: -.42em; }  /* 开头的引号左半边是空的 */
.tx small { display: block; font-size: 17px; line-height: 23px; color: var(--sub); text-wrap: balance; }
.tx small span { display: inline-block; }
/* 两件事之间是一个撑宽了的空格，点画在它里面：后一件换到下一行时，行尾的空格没有宽，点也就没了。 */
.tx small i { position: relative; word-spacing: var(--dot); }
.tx small i:before { content: "·"; position: absolute; left: 0; width: 100%; overflow: hidden; text-align: center; }
.tx small b { font-weight: 700; color: var(--ink); white-space: nowrap; }
.pl { display: flex; align-items: center; gap: 9px; }
.pl i { flex: none; padding: 0 7px; font-size: 15px; font-weight: 700; line-height: 22px; background: var(--plate); color: var(--on-plate); text-shadow: none; }
.pl span { display: flex; flex-wrap: wrap; align-items: center; column-gap: 9px; }
.pl small { line-height: 30px; }
.blk .art { position: absolute; right: 0; top: 0; bottom: 0; width: var(--art); background-repeat: no-repeat; }
.blk.pool .art { width: var(--wide); }

.rough .ax i { border: 2px dashed var(--mark); }
.rough .chip { box-shadow: none; outline: 1px dashed var(--mark); outline-offset: -1px; }
.rough .day b { font-size: 21px; }
"""

# 开放通知的活动行和大板，两款共用。横幅和文字各占一栏，长标题换行也不会压到图上。
NOTICE = """
.row { display: flex; align-items: center; gap: 10px; padding: 12px 16px; }
.row + .row { border-top: 1px solid var(--line); }
.row.tint { border-left: 6px solid var(--c); padding-left: 10px; }
.nm { flex: 1; min-width: 0; display: flex; align-items: center; gap: 6px 8px; flex-wrap: wrap; overflow-wrap: anywhere; }
.nm b { font-size: 20px; font-weight: 900; text-wrap: balance; }
.dl { flex: none; width: 214px; text-align: right; }
.dl b { display: block; font-size: 19px; font-weight: 700; }
.dl b.perm { font-size: 17px; color: var(--sub); font-weight: 400; }
.dl span { display: inline-block; margin-top: 3px; font-size: 17px; line-height: 21px; color: var(--sub); }
.dl span.hot { background: var(--red); padding: 0 7px; font-weight: 700; }
.row.pic { padding-block: 0; min-height: 94px; }
.pic .nm, .pic .dl { padding-block: 7px; }
.row .art { flex: none; align-self: stretch; width: 288px; }

.hero { display: grid; grid-template-columns: minmax(0, 1fr) auto; position: relative; overflow: hidden;
  margin-top: 16px; padding: 16px 20px; }
.hero .art { grid-column: 2; grid-row: 1 / 3; margin-left: 14px; align-self: center; }
.hero.pic:after { content: none; }
.hero:after { content: "EVENT"; position: absolute; right: 12px; top: -24px; font: 700 108px var(--num);
  letter-spacing: 6px; color: rgba(255,255,255,.05); }
.hero .hk, .hero h2 { grid-column: 1; }
.hero .hk { display: flex; align-items: center; gap: 10px; }
.hero .hk i { font-style: normal; font-weight: 900; line-height: 24px; padding: 0 10px; letter-spacing: 2px; }
.hero h2 { margin-top: 8px; font-size: 36px; font-weight: 900; line-height: 1.25;
  overflow-wrap: anywhere; text-wrap: balance; }
.hero .end { grid-column: 1 / -1; margin-top: 14px; display: flex; }
.hero .end span, .hero .end em { flex: none; display: flex; align-items: center; padding: 0 14px; }
.hero .end span { font-size: 19px; font-weight: 900; letter-spacing: 4px; }
.hero .end b { flex: 1; padding: 8px 14px; font: 700 32px/1.2 var(--num); letter-spacing: 1px; }
.hero .end em { font-style: normal; font-size: 18px; font-weight: 700; }
.hero .from { grid-column: 1 / -1; margin-top: 10px; font-size: 17px; color: var(--sub); }
"""


class EndfieldTheme:
    body_class = "ef"
    css_head = """
body { --line: var(--ef-line-2); --sub: var(--ef-sub); --red: var(--ef-red); --num: var(--ef-num); }
.ef-head .wm { position: absolute; right: 20px; bottom: 14px; font: 700 84px/.78 var(--ef-num);
  letter-spacing: 8px; color: rgba(255,255,255,.07); white-space: nowrap; }
.ef-head .k, .ef-head h1, .ef-head p, .ef-head .code { z-index: 1; }
.ef-head .k, .ef-head h1, .ef-head p { position: relative; }
"""
    css_line = """
body { --hi: var(--ef-yellow); --on: var(--ef-on); --pnl: var(--ef-panel); --blk: #262626; --lit: var(--ef-chip); --chip: var(--ef-chip); --off: var(--ef-off);
  --hollow: #8a8a8a; --rule: var(--ef-line-2); --ink: var(--ef-ink); --plate: var(--ef-plate); --on-plate: var(--ef-on);
  --row: 58px; --tall: 76px; --art: 190px; --wide: 290px; --gap: 5px; --dot: 14px; }
/* 游戏的页签图自己带渐隐，四角是圆的：放大一点，把圆角裁掉。 */
.blk .art.tab, .blk .art.borrowed { background-size: 106% auto; background-position: right -6px top 24%; }
.blk .art.borrowed { background-position: right -6px top 92%; }
.blk .art.cut { background-size: cover; background-position: center; -webkit-mask-image: linear-gradient(90deg, transparent, #000 40%); }
.blk .art.pool, .blk .art.duo { background-size: auto 100%; background-position: right center; -webkit-mask-image: linear-gradient(90deg, transparent, #000 30%); }
/* 下个版本的卡池图，没有渐隐。 */
.blk .art.poster { background-size: cover; background-position: center 30%; -webkit-mask-image: linear-gradient(90deg, transparent, #000 30%); }
.blk .wpn { position: absolute; right: 4px; top: 2px; bottom: 2px; width: 96px; background: center / contain no-repeat; filter: drop-shadow(0 3px 5px rgba(0,0,0,.4)); }
"""
    css_notice = """
.ef-sec > h3 i { font: 600 15px var(--ef-num); letter-spacing: 4px; color: var(--ef-sub); }
.ef-sec > h3 small { font-size: 16px; }
.ef-tag { font-size: 15px; line-height: 20px; white-space: nowrap; }
.dl span.hot { color: var(--ef-on); }
.row .art { width: 246px; background: right center / cover no-repeat; }
/* 赛季借用的页签图主体在底部。 */
.row .art.borrowed { background-position: right bottom; }
.hero { background: var(--ef-panel); border: 2px solid var(--ef-edge); border-left: 10px solid var(--ef-yellow); }
.hero .art { width: 238px; height: 102px; background: right center / cover no-repeat; }
.hero .hk i, .hero .end span { background: var(--ef-chip); color: var(--ef-yellow); }
.hero .end { border: 2px solid var(--ef-edge); }
.hero .end b { background: var(--ef-lit); color: var(--ef-yellow); }
.hero .end em { background: var(--ef-panel-2); border-left: 2px solid var(--ef-edge); }
"""

    def calendar_css(self, width: int) -> str:
        return ef_theme.css() + PAGE % width + self.css_head + LINE + self.css_line

    def notice_css(self, width: int) -> str:
        return ef_theme.css() + PAGE % width + self.css_head + NOTICE + self.css_notice

    def head(self, kicker: str, title: str, subtitle: str, code: str = "") -> str:
        code_html = f'<div class="code">{code}</div>' if code else ""
        return f'<div class="ef-head"><span class="wm">ENDFIELD</span>{code_html}<div class="k">{kicker}</div><h1>{title}</h1><p>{subtitle}</p></div>'

    def foot(self, text: str) -> str:
        return ef_theme.foot(text, tail=False)

    def card(self, title: str, body: str, note: str) -> str:
        return f'<div class="ef-sec"><h3>{title}<i>{CAPTIONS[title]}</i><small class="cjk">{note}</small></h3>{body}</div>'

    def tag(self, text: str) -> str:
        style = ENDFIELD_TAGS.get(text, "")
        return f'<span class="ef-tag{(" " + style) if style else ""}">{escape(text)}</span>' if text else ""


class ArknightsTheme:
    body_class = "ak"
    css_head = """
body { --line: var(--ak-line); --sub: var(--ak-sub); --red: var(--ak-red); --num: var(--ak-num); }
.ak-head:after { content: "RHODES ISLAND"; left: auto; right: 18px; bottom: -18px; height: auto; background: none;
  font: 700 78px var(--ak-num); letter-spacing: 6px; color: rgba(255,255,255,.05); white-space: nowrap; }
.ak-head h1, .ak-head p { position: relative; z-index: 1; }
.ak-head p { font-size: 17px; }
"""
    css_line = """
/* 官方横幅是 3.12:1，里面有字：格子照这个比例，一行都不裁掉。 */
body { --hi: var(--ak-blue); --on: var(--ak-bg); --pnl: var(--ak-panel); --blk: #303034; --lit: var(--ak-line); --chip: var(--ak-line-2); --off: #55555c;
  --hollow: #96969d; --rule: var(--ak-line); --ink: #fff; --plate: #e8e8ea; --on-plate: var(--ak-bg);
  --row: 80px; --tall: 92px; --art: 250px; --wide: 287px; --gap: 6px; --dot: 8.08px; }
/* 和这一款别的图一样：面板带白、蓝两个角。 */
.sum, .line { border: 1px solid var(--ak-line); } .line { position: relative; }
.line:before, .line:after { content: ""; position: absolute; width: 16px; height: 16px; border: 0 solid #fff; }
.line:before { left: -1px; top: -1px; border-width: 3px 0 0 3px; }
.line:after { right: -1px; bottom: -1px; border-width: 0 3px 3px 0; border-color: var(--hi); }
.ak-head .k { font-size: 15px; }
.blk .art { background-size: cover; background-position: center; -webkit-mask-image: linear-gradient(90deg, transparent, #000 20%); }
.blk .art.pool { background-position: center 12%; }
"""
    css_notice = """
.ak-head .code { font-size: 15px; color: var(--ak-sub); }
.ak-sec { position: relative; }
.ak-sec:before { content: ""; position: absolute; left: -1px; top: -1px; width: 16px; height: 16px;
  border-left: 3px solid #fff; border-top: 3px solid #fff; }
.ak-sec:after { content: ""; position: absolute; right: -1px; bottom: -1px; width: 16px; height: 16px;
  border-right: 3px solid var(--ak-blue); border-bottom: 3px solid var(--ak-blue); }
.ak-sec > h3:before { content: none; }
.ak-sec > h3 i { font: 600 15px var(--ak-num); letter-spacing: 4px; color: var(--ak-blue); }
.ak-sec > h3 small { font: 400 16px var(--ak-cjk); letter-spacing: 0; color: var(--ak-sub); }
.ak-tag { font-size: 15px; line-height: 22px; border-color: var(--ak-sub); color: var(--ak-ink); white-space: nowrap; }
.dl span.hot { color: #fff; }
.row .art { background: center / cover no-repeat;
  -webkit-mask-image: linear-gradient(90deg, transparent, #000 24%, #000 93%, transparent); }
.hero { background: #000; border: 1px solid var(--ak-line); border-left: 8px solid var(--ak-blue); }
.hero .art { width: 324px; height: 104px; background: center / cover no-repeat;
  -webkit-mask-image: linear-gradient(90deg, transparent, #000 26%); }
.hero .hk i, .hero .end span { background: #fff; color: #000; }
.hero .end { border: 2px solid #fff; }
.hero .end em { background: var(--ak-panel-2); color: var(--ak-blue); }
"""

    def calendar_css(self, width: int) -> str:
        return ark_theme.css() + PAGE % width + self.css_head + LINE + self.css_line

    def notice_css(self, width: int) -> str:
        return ark_theme.css() + PAGE % width + self.css_head + NOTICE + self.css_notice

    def head(self, kicker: str, title: str, subtitle: str, code: str = "") -> str:
        code_html = f'<div class="code">{code}</div>' if code else ""
        return f'<div class="ak-head">{code_html}<div class="k">{kicker}</div><h1>{title}</h1><p>{subtitle}</p></div>'

    def foot(self, text: str) -> str:
        return f'<div class="ak-foot"><span>{text}</span><span class="mark">PRIESTESS SYSTEM</span></div>'

    def card(self, title: str, body: str, note: str) -> str:
        return f'<div class="ak-sec"><h3>{title}<i>{CAPTIONS[title]}</i><small>{note}</small></h3>{body}</div>'

    def tag(self, text: str) -> str:
        return f'<span class="ak-tag">{escape(text)}</span>' if text else ""


ENDFIELD = EndfieldTheme()
ARKNIGHTS = ArknightsTheme()
