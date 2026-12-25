"""/skl帮助：先给可点的分类，按钮被拒时改发帮助图或纯文字。

回复时最慢的是上传图片（要几秒），所以收到不带参数的 /skl帮助 时，回复自动运行的功能，并为页面的
每个分类放一个按钮；点开分类就是该分类指令的文字说明，点「完整帮助图」则发送图片。/skl帮助 <分类>
用文字回答，/skl帮助 完整帮助图 发图片。按钮被拒时，分类和使用须知改发纯文字，总览改发帮助图。
文字内容从 help.html 读取（guide.py）。

带按钮的消息在有人从中做出选择后撤回（由 priestess/buttons.py 统一处理）：选了分类或图片就撤回菜单，点返回就撤回分类。

图片按本部署的情况从 help.html 生成（render.py：机器人的名字，本机的插件自己的几行），
存在 data/skl_help/。自上次以来 help.html 或设置有变化时，启动时渲染一次，否则直接从磁盘读取，
这样重复发送用的是同一个文件，QQ 可以复用上传。启动时渲染失败的话（例如浏览器还没装好），
至少五分钟后的 /skl帮助 会再试；这期间如果有旧图就发旧图。
deploy/render_skl_help.py 可以不重启手动渲染。
"""

from __future__ import annotations

import asyncio
import time
from functools import lru_cache

from priestess import Asked, answer, command, logger, send_buttons
from priestess.app import in_background, on_start
from priestess.buttons import pages_of, rows_fit

from . import guide as help_guide
from . import render as help_render

STARTUP_DELAY = 20  # 秒：等启动时的其他工作先做完
NO_PICTURE = "帮助图暂时不可用，请联系管理员"
RETRY_AFTER = 300  # 渲染失败后隔多少秒再试（每次尝试都要启动一个浏览器）

_lock = asyncio.Lock()
_failed_at: float | None = None  # 上次渲染失败时的 time.monotonic()


class RenderPaused(Exception):
    """上次渲染刚失败不久：暂不重试。"""


async def help_image() -> bytes:
    """本部署用的帮助图；没有或过期时先渲染。"""
    global _failed_at
    html = help_render.page(**help_render.settings())
    async with _lock:
        if not help_render.is_current(html):
            if _failed_at is not None and time.monotonic() - _failed_at < RETRY_AFTER:
                raise RenderPaused("the last render failed less than five minutes ago")
            try:
                await asyncio.to_thread(help_render.render, html)
            except Exception:
                _failed_at = time.monotonic()
                raise
            _failed_at = None
            logger.info("Skland help image rendered for this deployment")
    return help_render.IMAGE.read_bytes()


async def _render_at_startup() -> None:
    await asyncio.sleep(STARTUP_DELAY)
    try:
        await help_image()
    except Exception as e:
        logger.warning(f"Skland help image not rendered at startup, the next /skl帮助 tries again: {type(e).__name__}: {e}")


@on_start
async def _schedule_render() -> None:
    in_background(_render_at_startup(), "Skland help: the picture after startup")


@lru_cache(maxsize=1)
def _guide(page: str) -> help_guide.Guide:
    return help_guide.parse(page)


def in_words(asked: str) -> tuple[str, list[tuple[str, str]]] | None:
    """代替图片要说的文字，以及挂在下面的按钮；该发图片（或页面读不了）时返回 None。"""
    if asked.strip() in help_guide.PICTURE_WORDS:
        return None
    try:
        page = help_render.page(**help_render.settings())
        return help_guide.answer(_guide(page), asked)
    except Exception as e:  # 还有图片可以发
        logger.warning(f"Skland help in words not built, the image is sent: {type(e).__name__}: {e}")
        return None


@command("skl帮助", "skd帮助", "森空岛帮助", "帮助", "help")
async def show_help(asked: Asked) -> None:
    if (said := in_words(asked.text)) is not None:
        text, buttons = said
        back = buttons[-len(help_guide.BACK):] == help_guide.BACK
        rows = rows_fit(buttons[: -len(help_guide.BACK)]) + [list(help_guide.BACK)] if back else rows_fit(buttons)  # 返回和图片单独一行，放在最后
        pages = pages_of(rows)
        if back:  # 分类或说明：没有按钮，文字照样能用
            await send_buttons(help_guide.words_by_page(text, pages) if pages else text, rows, fallback=help_guide.plain(text))
            return
        # 无文字兜底：总览只有挂着按钮才有意义，发不出就改发下面的帮助图
        if await send_buttons(text, rows):
            return
    try:
        image = await help_image()
    except Exception as e:
        if not isinstance(e, RenderPaused):
            logger.warning(f"Skland help image could not be rendered: {type(e).__name__}: {e}")
        try:
            image = help_render.IMAGE.read_bytes()  # 有旧图总比没有强
        except OSError:
            image = NO_PICTURE
    await answer(image)
