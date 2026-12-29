"""日历图的页面样式：每个游戏的图片都仿照该游戏自己的界面。

终末地在共用的 ef_theme 基础上加了 ENDFIELD 水印和英文小标题。
明日方舟按游戏菜单做成深色：近黑面板、白字、带角标的细线框、蓝色强调色、英文标签用窄体大写。
两套主题生成同样的部件（标题、分区卡片、标签、行、开放通知板），日历代码只需选一个主题。

活动行可以在名称和截止时间之间放上活动自己的横幅，像官方版本日历那样，一眼就能认出是什么。
终末地的横幅是游戏里的页签图（288 x 124，本身已向左渐隐）；明日方舟的是公告横幅（约 3:1），
在这里做渐隐。
"""

from __future__ import annotations

from html import escape

from plugins import ark_theme, ef_theme

ENDFIELD_TAGS = {"赛季": "d", "区域": "d", "丰碑": "d", "更新": "y"}

CAPTIONS = {"正在开放": "OPEN NOW", "即将开启": "UPCOMING", "卡池": "HEADHUNTING", "同时进行中": "IN PROGRESS", "下个版本": "NEXT VERSION", "接下来": "COMING NEXT"}  # 分区卡片的英文小标题


# 两款游戏共用活动行和通知的结构，横幅和文字各占一栏，长标题换行也不会压到图上。
LAYOUT = """
body { width: %dpx; padding: 20px; }
.row { display: flex; align-items: center; gap: 10px; padding: 12px 16px; }
.row + .row { border-top: 1px solid var(--line); }
.row.tint { border-left: 6px solid var(--c); padding-left: 10px; }
.nm { flex: 1; min-width: 0; display: flex; align-items: center; gap: 6px 8px; flex-wrap: wrap; overflow-wrap: anywhere; }
.nm b { font-size: 20px; font-weight: 900; text-wrap: balance; }
.nm small { flex-basis: 100%%; font-size: 17px; color: var(--sub); text-wrap: balance; }
.dl { flex: none; width: 214px; text-align: right; }
.dl b { display: block; font-size: 19px; font-weight: 700; }
.dl b.perm { font-size: 17px; color: var(--sub); font-weight: 400; }
.dl span { display: inline-block; margin-top: 3px; font-size: 17px; line-height: 21px; color: var(--sub); }
.dl span.hot { background: var(--red); padding: 0 7px; font-weight: 700; }
.row.pic { padding-block: 0; min-height: 94px; }
.pic .nm, .pic .dl { padding-block: 7px; }
.row .art, .row .duo { flex: none; align-self: stretch; width: 288px; }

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
.ak-foot, .ef-foot { display: flow-root; font-size: 15px; }
.mark { float: right; }
"""


class EndfieldTheme:
    body_class = "ef"
    css_rows = """
body { --line: var(--ef-line-2); --sub: var(--ef-sub); --red: var(--ef-red); --num: var(--ef-num); }
.ef-head .wm { position: absolute; right: 20px; bottom: 14px; font: 700 84px/.78 var(--ef-num);
  letter-spacing: 8px; color: rgba(255,255,255,.07); white-space: nowrap; }
.ef-head .k, .ef-head h1, .ef-head p, .ef-head .code { z-index: 1; }
.ef-head .k, .ef-head h1, .ef-head p { position: relative; }
.ef-sec > h3 i { font: 600 15px var(--ef-num); letter-spacing: 4px; color: var(--ef-sub); }
.ef-sec > h3 small { font-size: 16px; }
.ef-tag { font-size: 15px; line-height: 20px; white-space: nowrap; }
.dl span.hot { color: var(--ef-on); }
.row .art { width: 246px; background: right center / cover no-repeat; }
/* 赛季借用的页签图主体在底部。 */
.row .art.borrowed { background-position: right bottom; }
.row .art.pool { width: 288px; -webkit-mask-image: linear-gradient(90deg, transparent, #000 34%); }
/* 官方导览页的小图没有渐隐。 */
.row .art.cut { -webkit-mask-image: linear-gradient(90deg, transparent, #000 34%); }
/* 复刻池的武器放在角色横幅渐隐的一端。 */
.row .duo { position: relative; display: flex; }
.row .duo .art { background-position: right -54px center; }
.row .duo .wpn { position: absolute; left: 0; top: 0; bottom: 0; width: 132px; background: center / contain no-repeat;
  filter: drop-shadow(0 3px 5px rgba(0,0,0,.35)); }
.hero { background: var(--ef-panel); border: 2px solid var(--ef-edge); border-left: 10px solid var(--ef-yellow); }
.hero .art { width: 238px; height: 102px; background: right center / cover no-repeat; }
.hero .hk i, .hero .end span { background: var(--ef-chip); color: var(--ef-yellow); }
.hero .end { border: 2px solid var(--ef-edge); }
.hero .end b { background: var(--ef-lit); color: var(--ef-yellow); }
.hero .end em { background: var(--ef-panel-2); border-left: 2px solid var(--ef-edge); }
"""

    def css(self, width: int) -> str:
        return ef_theme.css() + LAYOUT % width + self.css_rows

    def head(self, kicker: str, title: str, subtitle: str, code: str) -> str:
        code_html = f'<div class="code">{code}</div>' if code else ""
        return f'<div class="ef-head"><span class="wm">ENDFIELD</span>{code_html}<div class="k">{kicker}</div><h1>{title}</h1><p>{subtitle}</p></div>'

    def foot(self, text: str) -> str:
        return ef_theme.foot(text, tail=False)

    def card(self, title: str, body: str, note: str = "") -> str:
        caption = f"<i>{CAPTIONS[title]}</i>" if title in CAPTIONS else ""
        small = f'<small class="cjk">{note}</small>' if note else ""
        return f'<div class="ef-sec"><h3>{title}{caption}{small}</h3>{body}</div>'

    def tag(self, text: str, strong: bool = False) -> str:
        style = ENDFIELD_TAGS.get(text, "y" if strong else "")
        return f'<span class="ef-tag{(" " + style) if style else ""}">{escape(text)}</span>' if text else ""

    def empty(self, text: str) -> str:
        return f'<div class="ef-empty">{text}</div>'


class ArknightsTheme:
    body_class = "ak"
    css_rows = """
body { --line: var(--ak-line); --sub: var(--ak-sub); --red: var(--ak-red); --num: var(--ak-num); }
.ak-head:after { content: "RHODES ISLAND"; left: auto; right: 18px; bottom: -18px; height: auto; background: none;
  font: 700 78px var(--ak-num); letter-spacing: 6px; color: rgba(255,255,255,.05); white-space: nowrap; }
.ak-head h1, .ak-head p { position: relative; z-index: 1; }
.ak-head p { font-size: 17px; }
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
.ak-tag.y { background: var(--ak-blue); border-color: var(--ak-blue); color: var(--ak-bg); font-weight: 700; }
.dl span.hot { color: #fff; }
.row .art { background: center / cover no-repeat;
  -webkit-mask-image: linear-gradient(90deg, transparent, #000 24%, #000 93%, transparent); }
/* 卡池用的是竖版海报，保留干员脸部。 */
.row .art.pool { background-position: center 30%; }
.hero { background: #000; border: 1px solid var(--ak-line); border-left: 8px solid var(--ak-blue); }
.hero .art { width: 324px; height: 104px; background: center / cover no-repeat;
  -webkit-mask-image: linear-gradient(90deg, transparent, #000 26%); }
.hero .hk i, .hero .end span { background: #fff; color: #000; }
.hero .end { border: 2px solid #fff; }
.hero .end em { background: var(--ak-panel-2); color: var(--ak-blue); }
"""

    def css(self, width: int) -> str:
        return ark_theme.css() + LAYOUT % width + self.css_rows

    def head(self, kicker: str, title: str, subtitle: str, code: str) -> str:
        code_html = f'<div class="code">{code}</div>' if code else ""
        return f'<div class="ak-head">{code_html}<div class="k">{kicker}</div><h1>{title}</h1><p>{subtitle}</p></div>'

    def foot(self, text: str) -> str:
        return f'<div class="ak-foot"><span>{text}</span><span class="mark">PRIESTESS SYSTEM</span></div>'

    def card(self, title: str, body: str, note: str = "") -> str:
        caption = f"<i>{CAPTIONS[title]}</i>" if title in CAPTIONS else ""
        small = f"<small>{note}</small>" if note else ""
        return f'<div class="ak-sec"><h3>{title}{caption}{small}</h3>{body}</div>'

    def tag(self, text: str, strong: bool = False) -> str:
        return f'<span class="ak-tag{" y" if strong else ""}">{escape(text)}</span>' if text else ""

    def empty(self, text: str) -> str:
        return f'<div class="ak-empty">{text}</div>'


ENDFIELD = EndfieldTheme()
ARKNIGHTS = ArknightsTheme()
