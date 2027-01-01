"""所有渲染图片共用的明日方舟：终末地样式（不是插件，只是一个模块）。

照终末地官网深色的几栏：近黑底、白字、细线，标题前一块带箭头的浅灰小牌，标签是深灰底、数值是浅灰底。黄、青、品红的
细条只在页头和干员牌上，用官网的原色；成片的黄（进度条、六边形、满潜的星）用柔一些的 --ef-yellow，原色大片放在深底上刺眼。
中文、字母和数字都用 HarmonyOS Sans SC；没装这套字体时，中文用 WenQuanYi Zen Hei，数字和标签用窄体拉丁字体。

用法：把 `ef_theme.css()` 放在页面 <style> 最前面，后面接页面自己的规则，使用下面的
--ef-* 变量和 .ef-* 组件。放在黄底、浅底上的字用 --ef-on。
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from collections import OrderedDict
from pathlib import Path

FONT_DIR = Path(__file__).with_name("fonts")
RARITY_COLOR = {6: "#fe5a00", 5: "#ffbb03", 4: "#9451f9", 3: "#26bafb"}  # 官网、游戏里的星级颜色


_FONTS = "".join(
    f'@font-face {{ font-family: "EF Num"; font-weight: {weight}; src: url("{(FONT_DIR / f"BarlowCondensed-{name}.ttf").as_uri()}"); }}\n'
    for weight, name in ((500, "Medium"), (600, "SemiBold"), (700, "Bold"))
)

# HarmonyOS Sans SC 的许可不让单独分发，仓库里没有，要自己装；没装就用 --ef-cjk、--ef-num 里后面的字体。
# 它的字在一行里偏高，放进标签、进度条这些矮框里看得出来：上下留白换成量出来的，字就在正中。
_TEXT = "".join(
    f'@font-face {{ font-family: "EF Text"; font-weight: {weight}; src: local("HarmonyOS Sans SC{name}"); '
    "ascent-override: 98%; descent-override: 23%; line-gap-override: 0%; }\n"
    for weight, name in (("400", ""), ("500", " Medium"), ("600", " Semibold"), ("700 900", " Bold"))
)

_BASE = """
:root {
  --ef-bg: #121212; --ef-panel: #1c1c1c; --ef-panel-2: #282828; --ef-lit: #2e2e2e; --ef-chip: #3a3a3a; --ef-off: #4a4a4a;
  --ef-line: #383838; --ef-line-2: #2b2b2b; --ef-edge: #565656;
  --ef-ink: #f6f6f6; --ef-sub: #a3a3a3; --ef-faint: #7d7d7d;
  --ef-plate: #e6e6e6; --ef-on: #191919;
  /* 头像、武器和装备图垫的底，后一个给二十来像素的小图：黑的武器在上面也要看得清，所以不能再深 */
  --ef-well: linear-gradient(#808080, #444); --ef-well-small: linear-gradient(#858585, #606060);
  --ef-yellow: #e4dc5c; --ef-silver: #b7bcc3; --ef-copper: #c2662c; --ef-red: #ff6b50; --ef-green: #4fc784;
  --ef-strip: linear-gradient(90deg, #fffa00 34%, #29e6a5 34% 67%, #f31cf3 67%);
  --ef-arrow: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 10'%3E%3Cpath d='M1 1 8.5 8.5M8.5 2.5V8.5H2.5' fill='none' stroke='%23191919' stroke-width='1.7'/%3E%3C/svg%3E") right 5px center / 10px 10px no-repeat #d9d9d9;
  --ef-cjk: "EF Text", "WenQuanYi Zen Hei", sans-serif;
  --ef-num: "EF Text", "EF Num", "WenQuanYi Zen Hei", sans-serif;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body.ef { font-family: var(--ef-cjk); color: var(--ef-ink); background: var(--ef-bg); }
.ef-num { font-family: var(--ef-num); font-variant-numeric: tabular-nums; letter-spacing: .2px; }

/* 英文小字，前面一块带箭头的浅灰小牌 */
.ef-kick, .ef-head .k { font-family: var(--ef-num); font-weight: 600; font-size: 16px; line-height: 20px; letter-spacing: 2px; color: #e9e9e9; text-transform: uppercase; }
.ef-kick:before, .ef-head .k:before { content: ""; display: inline-block; width: 48px; height: 15px; margin-right: 8px; vertical-align: -2px; background: var(--ef-arrow); }

/* 页头：下面一条细线，开头一截三色 */
.ef-head { position: relative; padding: 6px 4px 19px; border-bottom: 1px solid #4d4d4d; }
.ef-head:after { content: ""; position: absolute; left: 0; bottom: -2px; width: 168px; height: 4px; background: var(--ef-strip); }
.ef-head h1 { font-size: 40px; font-weight: 900; margin-top: 5px; letter-spacing: 1px; }
.ef-head h1 em { font-style: normal; }
.ef-head p { margin-top: 6px; font-size: 17px; color: var(--ef-sub); }
.ef-head .code { position: absolute; right: 4px; top: 6px; text-align: right; font-family: var(--ef-num); font-weight: 600;
  font-size: 14px; letter-spacing: 2px; color: var(--ef-faint); line-height: 1.5; }
.ef-head .code b { display: block; font-size: 30px; color: var(--ef-ink); letter-spacing: 1px; }

/* section panel */
.ef-sec { display: flow-root; margin-top: 14px; background: var(--ef-panel); border-top: 3px solid var(--ef-chip); }
.ef-sec > h3 { display: flex; align-items: center; gap: 10px; padding: 10px 16px; font-size: 21px; font-weight: 900;
  border-bottom: 1px solid var(--ef-line); }
.ef-sec > h3:before { content: ""; width: 30px; height: 15px; background: var(--ef-arrow); }
.ef-sec > h3 small { margin-left: auto; font-family: var(--ef-num); font-weight: 600; font-size: 14px; letter-spacing: 1px; color: var(--ef-sub); }
.ef-sec > h3 small.cjk { font-family: var(--ef-cjk); font-weight: 400; letter-spacing: 0; }

/* small parts */
.ef-tag { display: inline-block; font-size: 13px; padding: 1px 8px; border: 1px solid var(--ef-edge); background: var(--ef-panel); }
.ef-tag.y { background: var(--ef-yellow); border-color: var(--ef-yellow); color: var(--ef-on); } .ef-tag.d { background: var(--ef-chip); }
.ef-rank { display: inline-block; width: 26px; height: 26px; line-height: 26px; text-align: center; font-family: var(--ef-num);
  font-weight: 700; font-size: 17px; background: var(--ef-panel-2); border: 1px solid var(--ef-line); }
.ef-rank.r1 { background: var(--ef-yellow); border-color: var(--ef-yellow); color: var(--ef-on); }
.ef-rank.r2 { background: var(--ef-silver); border-color: var(--ef-silver); color: var(--ef-on); } .ef-rank.r3 { background: var(--ef-copper); border-color: var(--ef-copper); color: #fff; }
.ef-empty { padding: 14px 16px; color: var(--ef-faint); font-size: 16px; }
.ef-foot { margin-top: 14px; display: flex; justify-content: space-between; align-items: center; gap: 16px; font-size: 13px; color: var(--ef-faint); line-height: 1.6; }
.ef-foot .mark { font-family: var(--ef-num); font-weight: 600; letter-spacing: 2px; color: #bdbdbd; white-space: nowrap; }
.ef-foot .mark:before { content: "// "; }
.ef-tail { position: relative; margin-top: 16px; min-height: 250px; padding: 20px 26px 24px; overflow: hidden; background: var(--ef-panel); border-top: 3px solid var(--ef-chip); color: var(--ef-sub); }
.ef-tail[hidden] { display: none; }
.ef-tail .t { margin: 4px 0 10px; font-size: 22px; font-weight: 900; color: var(--ef-ink); }
.ef-tail .ln { position: relative; padding-left: 16px; font-size: 15px; line-height: 1.95; }
.ef-tail .ln:before { content: ""; position: absolute; left: 0; top: 12px; width: 6px; height: 6px; background: var(--ef-edge); }
.ef-tail .ln b { font-weight: 700; color: var(--ef-ink); }
.ef-tail .wm { position: absolute; right: 18px; bottom: -26px; font-family: var(--ef-num); font-weight: 700; font-size: 132px; line-height: 1;
  letter-spacing: 6px; color: rgba(255,255,255,.045); white-space: nowrap; }
"""


PAGE_SCALE = 1.25  # 通过 render_page 渲染的页面的设备缩放比例
PAGE_QUALITY = 65
SHOT_TIMEOUT = 30_000  # 毫秒：等图片和截图各自的上限
WEBP_MAX_SIDE = 16383  # 格式上限


def to_webp(data: bytes, quality: int = 55) -> bytes:
    """把截出来的图变成要发的 WebP：同样清晰度下大小约为 JPEG 的 40%。

    浏览器已经压成 WebP 的，只去掉它附带的 sRGB 说明，剩下的和在这里压的一个字节不差。
    PNG 在这里压，超出格式上限的长页面会缩小到能放下。
    """
    if data.startswith(b"RIFF"):
        picture = data[data.index(b"VP8 "):]
        return b"RIFF" + (len(picture) + 4).to_bytes(4, "little") + b"WEBP" + picture

    from io import BytesIO

    from PIL import Image

    with Image.open(BytesIO(data)) as image:
        image = image.convert("RGB")
        scale = WEBP_MAX_SIDE / max(image.size)
        if scale < 1:
            image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))), Image.LANCZOS)
        out = BytesIO()
        image.save(out, "WEBP", quality=quality, method=2)  # 3、4 要慢一倍多，图只小 4%，看不出差别
    return out.getvalue()


async def screenshot(
    html: str, width: int, *, height: int = 800, scale: float = PAGE_SCALE, template_path: str | None = None,
    timeout: float = SHOT_TIMEOUT, quality: int | None = None,
) -> bytes:
    """等字体和图片就绪后整页截图，省去 networkidle 的半秒空等。写了 quality 时，截出来的图要再交给 to_webp。

    timeout 是毫秒，等字体和图片、截图各自的上限。页面本身 30 秒没加载完（外站图片一直不来）也算超时；
    页面超时抛 Playwright 的 TimeoutError，等字体和图片超时抛内置的 TimeoutError。
    """
    image, _ = await _screenshot(html, width, height, scale, template_path, quality, timeout)
    return image


async def _screenshot(
    html: str, width: int, height: int, scale: float, template_path: str | None, quality: int | None,
    timeout: float = SHOT_TIMEOUT,
) -> tuple[bytes, bool]:
    """截图时一并带回图片是否加载成功，缺图时仍发送本次截图。"""
    from plugins import browser  # 用到时再取：没有机器人的脚本也导入这个模块

    # 自带的这两段只操作本次文档，不算。
    plain = html.replace(_TAIL_SWITCH, "").replace(HIDE_BROKEN, "")
    scripted = re.search(r"<script\b|\son\w+\s*=", plain, re.I) is not None
    viewport = {"width": width, "height": height}
    return await browser.draw(
        html, viewport, scale, template_path or Path.cwd().as_uri(), timeout, scripted=scripted, quality=quality)


_CACHE_BYTES = 200 * 1024 * 1024
_CACHE_TTL = 6 * 3600
_pages: OrderedDict[bytes, tuple[float, bytes]] = OrderedDict()


def _remember(key: bytes, webp: bytes) -> None:
    if len(webp) > _CACHE_BYTES:
        return
    now = time.monotonic()
    # 同时渲染相同页面时，后完成的覆盖同一个键，容量只算一次。
    _pages[key] = (now + _CACHE_TTL, webp)
    _pages.move_to_end(key)
    used = 0
    for k, (expires, data) in list(_pages.items()):
        if expires <= now:
            del _pages[k]
        else:
            used += len(data)
    while used > _CACHE_BYTES:
        _, (_, oldest) = _pages.popitem(last=False)
        used -= len(oldest)


async def render_page(
    html: str, width: int, *, height: int = 800, scale: float = PAGE_SCALE, quality: int = PAGE_QUALITY,
    template_path: str | None = None, cache: bool = False,
) -> bytes:
    """截图页面，返回 WebP。只有不含个人信息的公共页面才可开启成品缓存。"""
    if cache:
        digest = hashlib.sha256(html.encode())
        digest.update(repr((width, height, scale, quality, template_path)).encode())
        key = digest.digest()
        entry = _pages.get(key)
        if entry and entry[0] > time.monotonic():
            from loguru import logger

            _pages.move_to_end(key)
            logger.info("EF theme WebP cache hit")
            return entry[1]

    image, complete = await _screenshot(html, width, height, scale, template_path, quality)
    webp = await asyncio.to_thread(to_webp, image, quality)
    if cache and complete:
        _remember(key, webp)
    return webp


def css() -> str:
    """字体 + 变量 + 共用组件；放在各页面自己的 CSS 前面。"""
    return _FONTS + _TEXT + _BASE


def head(kicker: str, title: str, subtitle: str = "", code: str = "") -> str:
    """页头。`title`、`subtitle` 和 `code` 可以用 HTML。"""
    code_html = f'<div class="code">{code}</div>' if code else ""
    sub = f"<p>{subtitle}</p>" if subtitle else ""
    return f'<div class="ef-head">{code_html}<div class="k">{kicker}</div><h1>{title}</h1>{sub}</div>'


HIDE_BROKEN = ''' onerror="this.style.visibility='hidden'"'''  # 接在 <img 的属性后面：取不到的图不画，位置留着
TAIL_RATIO = 1.75  # 页面高度超过宽度的这么多倍时，在 QQ 看图器里会占满手机屏幕
_TAIL_SWITCH = (
    "<script>(function(){var t=document.querySelector('.ef-tail');"
    f"if(t&&document.documentElement.scrollHeight>window.innerWidth*{TAIL_RATIO})t.hidden=false;}})();</script>"
)
TAIL_NOTES = (
    "指令必须以 <b>/</b> 开头，全部指令发 <b>/skl帮助</b> 查看",
    "数据随游戏版本自动更新，仅供参考，请以游戏内为准",
    "手机上点开长图时，这一块会被「查看原图」等按钮挡住，所以不放重要内容",
)


def foot(text: str, notes: tuple[str, ...] | list[str] | None = None, tail: bool = True, title: str = "读图说明") -> str:
    """页脚行。长页面会在它上方加一块说明板（`notes`，可以用 HTML）。

    QQ 手机端看图时，占满屏幕的图片底部会被「查看原图」/保存/转发按钮盖住。说明板占住这个位置，
    让最后几行内容不被挡；它在页面里才打开，因为那里才知道最终高度。
    """
    line = f'<div class="ef-foot"><span>{text}</span><span class="mark">PRIESTESS SYSTEM</span></div>'
    if not tail:
        return line
    lines = "".join(f'<div class="ln">{note}</div>' for note in (notes or TAIL_NOTES))
    plate = f'<div class="ef-tail" hidden><div class="ef-kick">Notes</div><div class="t">{title}</div>{lines}<span class="wm">ENDFIELD</span></div>'
    return plate + line + _TAIL_SWITCH
