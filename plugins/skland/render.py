"""用 Jinja 模板画的图：角色列表（这里），终末地抽卡记录（plugins/skland_ef_theme）。

截成 PNG 再编码一次成 WebP：上传到 QQ 可能很慢，图越小成员等得越短；同样清晰度下，体积远不到 JPEG 的一半。

外站图片慢的时候页面会超时：再画一次，还不行就先告诉成员（每条指令只说一次），再抛 PageTimeout。
同时画的页面有上限，其余的排队：几条指令一起截图会耗尽 CPU，大家都超时。
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import weakref
from collections.abc import Callable
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader
from nonebot import logger
from nonebot.matcher import current_matcher
from nonebot_plugin_alconna import UniMessage
from playwright.async_api import TimeoutError as PageTimeout

from plugins import ef_theme

from .schemas.account import BoundRolesCard

TEMPLATES = Path(__file__).with_name("templates")
QUALITY = 60
TALL_HEIGHT, TALL_SCALE = 9000, 0.8  # 长页面超过这么多像素（按设备缩放后算）就再缩小一点
TRIES = 2
SLOTS = 3
TIMEOUT = 180_000  # 毫秒：等图片和截图各自的上限
TIMEOUT_TEXT = "生成图片超时（图片素材加载太慢），请稍后再试"

Filters = dict[str, Callable[..., Any]]

_slots = asyncio.Semaphore(SLOTS)
_told: weakref.WeakSet[Any] = weakref.WeakSet()  # 已经给成员发过 TIMEOUT_TEXT 的 matcher


@functools.lru_cache(maxsize=8)
def _environment(folder: Path, filters: frozenset[tuple[str, Callable[..., Any]]]) -> Environment:
    """留着重复用：每次都重新编译模板的话，机器人要为一张图停下几十毫秒。模板文件改了会自己重新读。

    过滤器也算在内：引入的宏在第一次用时就记住了它们，之后再换不起作用。
    """
    environment = Environment(loader=FileSystemLoader(folder))
    environment.filters.update(filters)
    return environment


def fill(folder: Path, name: str, filters: Filters | None = None, /, **values: Any) -> str:
    """填好 folder 里的一个模板，返回 HTML。"""
    return _environment(folder, frozenset((filters or {}).items())).get_template(name).render(**values)


async def template_to_pic(
    folder: Path, name: str, /, *, width: int, scale: float, filters: Filters | None = None, long_page: bool = False,
    **values: Any,
) -> bytes:
    """画 folder 里的一个模板，返回 WebP。long_page：可能很长的页面，太长时再缩小一点。"""
    html = fill(folder, name, filters, **values)
    for attempt in range(1, TRIES + 1):
        try:
            async with _slots:  # 在这里等待不计入页面超时
                image = await ef_theme.screenshot(
                    html, width, height=1, scale=scale, template_path=folder.as_uri(), timeout=TIMEOUT)
            break
        except (PageTimeout, TimeoutError) as e:
            if attempt < TRIES:
                logger.info("Skland picture render timed out, trying once more")
                continue
            logger.warning(f"Skland picture render timed out {TRIES} times")
            await _tell_timeout()
            raise PageTimeout("page not ready") from e  # 调用方见到 PageTimeout 就知道已经告诉过成员
    return await asyncio.to_thread(_to_webp, image, long_page)


async def _tell_timeout() -> None:
    """在指令里说明为什么没有图；每条指令只说一次。"""
    matcher = current_matcher.get(None)
    if matcher is None or matcher in _told:
        return
    _told.add(matcher)
    with contextlib.suppress(Exception):
        await UniMessage.text(TIMEOUT_TEXT).send(reply_to=True)


def _to_webp(image: bytes, long_page: bool) -> bytes:
    """转不了就照发 PNG：大一点，但成员仍能收到图。"""
    try:
        return ef_theme.to_webp(image, QUALITY, tall_height=TALL_HEIGHT, tall_scale=TALL_SCALE if long_page else 1)
    except Exception as e:
        logger.warning(f"Skland picture kept as PNG: {type(e).__name__}")
        return image


async def render_bound_roles_card(card: BoundRolesCard) -> bytes:
    return await template_to_pic(TEMPLATES, "bound_roles.html.jinja2", width=706, scale=1.5, props=card)
