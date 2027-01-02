"""本部署的 /skl帮助 图片，由 help.html 生成。

help.html 里有两处在这里填：

    BOT_NAME          机器人的名字（HELP_BOT_NAME，默认“机器人”）
    <!--own_rows-->   本机的插件给的几行指令（own_rows），它们不属于本项目；没有就什么都不加

只要生成的页面与上次渲染时的不同，就会重新渲染图片，所以改 help.html 或换机器人都不需要手动操作。

deploy/render_skl_help.py 只另存不含本机插件指令的预览图。
"""

from __future__ import annotations

import hashlib
import html as markup
import os
import stat
from functools import lru_cache
from pathlib import Path

from plugins import ef_theme
from priestess.settings import read

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).with_name("help.html")
OUT_DIR = ROOT / "data" / "skl_help"
IMAGE = OUT_DIR / "help.webp"
STAMP = OUT_DIR / "help.sha256"
VERSION = "2"  # 渲染方式改变时加一，让每个部署都重新渲染

own_rows = ""  # 本机的插件可以换掉它：它的指令，写成「其他」那张表里的几行


def settings() -> dict[str, str]:
    """决定页面内容的：.env 里写的机器人的名字，加上本机的插件给的几行。"""
    return {"name": _name(), "rows": own_rows}


@lru_cache(maxsize=1)
def _name() -> str:
    """只读一次：运行中把 .env 改坏了，帮助照样发得出。"""
    return read().help_bot_name.strip()


def page(*, name: str, rows: str = "") -> str:
    """填好机器人名字、本机的几行和共用样式的 help.html。"""
    return _page(SOURCE, SOURCE.stat().st_mtime_ns, name, rows)


@lru_cache(maxsize=1)
def _page(source: Path, changed: int, name: str, rows: str) -> str:
    html = source.read_text("utf-8").replace("<!--own_rows-->", rows)
    # 字体 URL 是本检出目录下的 file:// 路径，所以在这里填入，而不是写死在文件里
    return html.replace("BOT_NAME", markup.escape(name)).replace("/*EF_CSS*/", ef_theme.css())


def fingerprint(html: str) -> str:
    """页面、出图设置（缩放、画质）和字体文件一起算：换了任何一样，启动时都会重新生成帮助图。"""
    fonts = sorted((f.name, f.stat().st_size, int(f.stat().st_mtime)) for f in ef_theme.FONT_DIR.glob("*") if f.is_file())
    return hashlib.sha256(f"{VERSION}\n{ef_theme.PAGE_SCALE}\n{ef_theme.PAGE_QUALITY}\n{fonts}\n{html}".encode()).hexdigest()


def is_current(html: str) -> bool:
    try:
        info = IMAGE.stat()
        return (stat.S_ISREG(info.st_mode) and info.st_size > 0
                and STAMP.read_text("utf-8").strip() == fingerprint(html))
    except (OSError, UnicodeDecodeError):
        return False


async def render(html: str, output: Path | None = None) -> Path:
    """用共用浏览器画帮助图，只有 /skl帮助 发送的正式图才记指纹。"""
    image = await ef_theme.render_page(html, 1080)
    if not image:
        raise ValueError("empty help image")
    target = output or IMAGE
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    partial = target.with_name(f".{target.name}.{os.getpid()}.part")
    try:
        partial.write_bytes(image)
        partial.chmod(0o600)
        if output is None:
            STAMP.unlink(missing_ok=True)  # 换图后写指纹失败或进程退出，旧指纹不能再认领新图
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    if output is None:
        STAMP.write_text(fingerprint(html) + "\n", "utf-8")
        STAMP.chmod(0o600)
    return target
