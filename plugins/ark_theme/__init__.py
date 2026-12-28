"""明日方舟各图片共用的样式（不是插件，只是一个模块）。

/mrfz开盒、肉鸽战绩、/mrfz抽卡记录、/卫、/卫戍榜 和 /mrfz欧非榜 在用。
/mrfz活动 等日历图用的是 game_calendar/themes.py 里另一套明日方舟主题。
相当于 ef_theme 的明日方舟版：用游戏的终端风格，和终末地那套分得开。深石墨色面板、白字、
细线、罗德岛蓝作强调色、游戏的稀有度配色。中文用思源黑体，字母和数字用窄体的 Oswald，和方舟官网一样。版面部件与 ef_theme 对应（标题板、
分区面板、标签、页脚），让 /mrfz 的图放在 /zmd 的图旁边也不显得突兀。WebP 渲染沿用 ef_theme。

用法：把 `ark_theme.css()` 放在页面 <style> 最前面，后面接页面自己的规则，使用下面的 --ak-* 变量和
.ak-* 组件；用 `ef_theme.render_page` 渲染。
"""

from __future__ import annotations

from pathlib import Path

RARITY_COLOR = {6: "#ff8a1f", 5: "#ffd21f", 4: "#c7a4ff", 3: "#3fb2ff", 2: "#dbe64a", 1: "#b5b5b5"}


def rarity_color(stars: int) -> str:
    """新星级还没有配色时沿用最高档。"""
    return RARITY_COLOR.get(stars, RARITY_COLOR[max(RARITY_COLOR)])


# 思源黑体要自己装（Google 的 Noto Sans SC 或者系统包 fonts-noto-cjk），没装就用 --ak-cjk 里后面的字体。
# 上下留白换成量出来的，字在标签、进度条这些矮框里才在正中；它的间隔号和弯引号占一整个字宽，留给后面的字体。
_LETTERS = "U+0-B6, U+B8-2017, U+201E-10FFFF"
_FONTS = "".join(
    f'@font-face {{ font-family: "AK Text"; font-weight: {weight}; unicode-range: {_LETTERS}; '
    f'src: local("Noto Sans SC {name}"), local("Noto Sans CJK SC {name}"), local("Noto Sans CJK SC{" Bold" if name != "Regular" else ""}"); '
    "ascent-override: 98%; descent-override: 23%; line-gap-override: 0%; }\n"
    for weight, name in (("400", "Regular"), ("500", "Medium"), ("600", "SemiBold"), ("700 900", "Bold"))
) + (
    f'@font-face {{ font-family: "AK Num"; font-weight: 200 700; unicode-range: {_LETTERS}; '
    f'src: url("{Path(__file__).with_name("fonts").joinpath("Oswald.ttf").as_uri()}"); '
    "ascent-override: 100%; descent-override: 19%; line-gap-override: 0%; }\n"
)

_BASE = """
:root {
  --ak-bg: #19191b; --ak-panel: #242427; --ak-panel-2: #2d2d31; --ak-line: #3a3a3f; --ak-line-2: #4a4a50;
  --ak-ink: #eeeeee; --ak-sub: #a6a6ac; --ak-faint: #707077;
  --ak-blue: #1ca7e6; --ak-blue-2: #0b6f9e; --ak-yellow: #ffd21f; --ak-red: #e5533d; --ak-green: #56c271;
  --ak-cjk: "AK Text", "WenQuanYi Zen Hei", sans-serif;
  --ak-num: "AK Num", "AK Text", "WenQuanYi Zen Hei", sans-serif;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body.ak { font-family: var(--ak-cjk); color: var(--ak-ink); background-color: var(--ak-bg);
  background-image: repeating-linear-gradient(135deg, rgba(255,255,255,.018) 0 2px, transparent 2px 9px); }

/* head plate: black terminal panel, blue spine, corner brackets, hairline footer */
.ak-head { position: relative; background: #101012; border: 1px solid var(--ak-line); padding: 20px 26px 26px 34px; overflow: hidden; }
.ak-head:before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 8px; background: var(--ak-blue); }
.ak-head:after { content: ""; position: absolute; left: 34px; right: 26px; bottom: 12px; height: 1px;
  background: linear-gradient(90deg, var(--ak-blue) 0 120px, var(--ak-line-2) 120px); }
.ak-head .k { font-family: var(--ak-num); font-weight: 600; font-size: 14px; letter-spacing: 4px; color: var(--ak-blue); text-transform: uppercase; }
.ak-head h1 { font-size: 38px; font-weight: 900; margin-top: 6px; letter-spacing: 1px; color: #fff; }
.ak-head h1 em { font-style: normal; color: var(--ak-blue); }
.ak-head p { margin-top: 6px; font-size: 16px; color: var(--ak-sub); }
.ak-head .code { position: absolute; right: 26px; top: 18px; text-align: right; font-family: var(--ak-num); font-weight: 600;
  font-size: 13px; letter-spacing: 3px; color: var(--ak-faint); line-height: 1.5; }
.ak-head .code b { display: block; font-size: 30px; color: #fff; letter-spacing: 1px; }
.ak-corner { position: absolute; width: 14px; height: 14px; border-color: var(--ak-sub); border-style: solid; }
.ak-corner.tl { left: 16px; top: 8px; border-width: 1px 0 0 1px; } .ak-corner.br { right: 8px; bottom: 20px; border-width: 0 1px 1px 0; }

/* section panel */
.ak-sec { margin-top: 16px; background: var(--ak-panel); border: 1px solid var(--ak-line); }
.ak-sec > h3 { display: flex; align-items: center; gap: 10px; padding: 10px 16px; font-size: 20px; font-weight: 900; color: #fff;
  border-bottom: 1px solid var(--ak-line-2); background: linear-gradient(90deg, #2c2c30, var(--ak-panel) 60%); }
.ak-sec > h3:before { content: ""; width: 4px; height: 20px; background: var(--ak-blue); }
.ak-sec > h3 small { margin-left: auto; font-family: var(--ak-num); font-weight: 600; font-size: 13px; letter-spacing: 2px; color: var(--ak-faint); text-transform: uppercase; }
.ak-sec > h3 small.cjk { font-family: var(--ak-cjk); font-weight: 400; letter-spacing: 0; text-transform: none; color: var(--ak-sub); }

/* small parts */
.ak-tag { display: inline-block; font-size: 12px; line-height: 18px; padding: 0 7px; border: 1px solid var(--ak-line-2); color: var(--ak-sub); background: var(--ak-panel-2); }
.ak-tag.b { border-color: var(--ak-blue); color: #fff; background: var(--ak-blue-2); }
.ak-empty { padding: 14px 16px; color: var(--ak-faint); font-size: 15px; }
.ak-foot { margin-top: 14px; display: flex; justify-content: space-between; align-items: center; gap: 16px; font-size: 13px; color: var(--ak-faint); line-height: 1.6; }
.ak-foot .mark { font-family: var(--ak-num); font-weight: 600; letter-spacing: 3px; color: var(--ak-sub); white-space: nowrap; }
.ak-foot .mark:before { content: ""; display: inline-block; width: 18px; height: 8px; margin-right: 8px; vertical-align: 1px;
  background: repeating-linear-gradient(-45deg, var(--ak-blue) 0 4px, transparent 4px 8px); border: 1px solid var(--ak-blue); }
"""


def fonts_css() -> str:
    """只有 @font-face 规则，给 game_calendar 的那套明日方舟样式用。"""
    return _FONTS


def css() -> str:
    """字体 + 变量 + 共用组件；放在各页面自己的 CSS 前面。"""
    return _FONTS + _BASE


def foot(text: str) -> str:
    return f'<div class="ak-foot"><span>{text}</span><span class="mark">PRIESTESS SYSTEM</span></div>'
