"""Skland 插件渲染的每张图都以 WebP 发送。

上游把模板截图成 PNG（一张卡片好几 MB）。上传到 QQ 可能很慢，所以图片大小决定了
成员要等多久。截图先按 PNG 截，再重新编码一次成 WebP；同样清晰度下，体积远不到 JPEG 的一半。
压缩目标（TARGETS）只剩终末地抽卡记录（ef_gacha.html.jinja2）：每次只发一页，单页仍可能很长，
超过一定高度后会再缩小一点。

截图要等页面上的每张图片加载完；外部图床慢的时候，页面 30 秒后超时，成员就什么回复都收不到。
所以超时的渲染会再试一次，再超时就先告诉成员（每条指令只说一次），然后结束。
截图不等网络静默：调用方没指定时按 readiness="resources"，省下 networkidle 每页空等的 500 毫秒；
等的是 ef_theme.wait_ready（字体和图片加载完，不调 image.decode()，与 networkidle 截出的逐像素相同）。
上游自己指定 resources 的几张图照旧用它那段脚本。这类页面经 nonebot_plugin_skland.compact 开页，
render_image_cache 把那里也换成了带缓存的版本（启动时核对，没换上只记警告：缺了缓存只是出图慢些）。

渲染先等到 RENDER_SLOTS 中的一个空位，避免多条指令同时截图耗尽 CPU 而超时。
/方舟干员、/mrfz开盒 和肉鸽战绩直接用 ef_theme.render_page 出图，不经过这里。
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import functools
import hashlib
import inspect
import weakref
from pathlib import Path

from nonebot import get_driver, logger, require
from nonebot.matcher import current_matcher
from playwright.async_api import TimeoutError as PageTimeout

require("nonebot_plugin_skland")
from nonebot_plugin_skland import compact, image_cache, render
from plugins.ef_theme import to_webp, wait_ready

TARGETS = frozenset({"ef_gacha.html.jinja2"})  # 终末地抽卡记录的单页可能很长
QUALITY = 60
TALL_HEIGHT = 9000  # 按 1.5 倍设备缩放后的像素；更高的页面按 TALL_SCALE 缩小
TALL_SCALE = 0.8
RENDER_TRIES = 2  # 超时的渲染（外部图床慢）再试一次
TIMEOUT_TEXT = "生成图片超时（图片素材加载太慢），请稍后再试"
RENDER_SLOTS = 3  # 所有指令合计同时渲染的页面数；其余的排队等候
_expected = "28713b0c8026e16f8c6b44ee305b443175296b3701e4334cf8cb9de4ee3b32a0"  # 0.7.4 版 render.py 的哈希值
if hashlib.sha256(Path(render.__file__).read_bytes()).hexdigest() != _expected:
    raise RuntimeError("Skland compact images requires re-audit of renderer")
_expected_wait = "62cee207ed7e148fd74733f5308e99d21c086f92ba3fcf2f71176ad1454d3206"  # 0.7.4 版 image_cache.py 的哈希值
if hashlib.sha256(Path(image_cache.__file__).read_bytes()).hexdigest() != _expected_wait:
    raise RuntimeError("Skland compact images requires re-audit of page readiness")
_original = render.template_to_pic
_signature = inspect.signature(_original)
if getattr(_original, "_compact_images", False):
    raise RuntimeError("Skland compact images already installed")
_slots = asyncio.Semaphore(RENDER_SLOTS)
_told = weakref.WeakSet()  # 已经给成员发过 TIMEOUT_TEXT 的 matcher
_settled = contextvars.ContextVar("skland_settled_wait", default=False)  # 这次渲染的 resources 是本钩子补上的
_upstream_wait = image_cache.wait_for_page_resources


@functools.wraps(_original)
async def compact_template_to_pic(*args, **kwargs):
    bound = _signature.bind(*args, **kwargs)
    bound.arguments["type"] = "png"
    bound.arguments["quality"] = None
    settled = "readiness" not in bound.arguments
    bound.arguments.setdefault("readiness", "resources")
    for attempt in range(RENDER_TRIES):
        try:
            async with _slots:  # 在这里等待不计入页面超时
                data = await _draw(bound, settled)
            break
        except (PageTimeout, TimeoutError) as e:  # TimeoutError：等字体和图片（resources）超时
            if attempt < RENDER_TRIES - 1:
                logger.info("Skland picture render timed out, trying once more")
                continue
            logger.warning(f"Skland picture render timed out {RENDER_TRIES} times")
            await _tell_timeout()
            if isinstance(e, PageTimeout):
                raise
            raise PageTimeout("page resources not ready") from e  # 调用方见到 PageTimeout 就知道已经告诉过成员
    return await asyncio.to_thread(_to_webp, data, bound.arguments.get("template_name") in TARGETS)


async def _draw(bound: inspect.BoundArguments, settled: bool) -> bytes:
    """渲染一次；settled 时页面按 ef_theme.wait_ready 等（见 _wait_for_page）。"""
    token = _settled.set(settled)
    try:
        return await _original(*bound.args, **bound.kwargs)
    finally:
        _settled.reset(token)


async def _wait_for_page(page, timeout: float | None) -> None:
    """上游 resources 页面等字体和图片：本钩子补上的用 ef_theme.wait_ready，上游自己指定的照旧。"""
    await (wait_ready(page, timeout) if _settled.get() else _upstream_wait(page, timeout))


async def _tell_timeout() -> None:
    """在指令里说明为什么没有图（指令仍以出错结束）；每条指令只说一次。"""
    matcher = current_matcher.get(None)
    if matcher is None or matcher in _told:
        return
    _told.add(matcher)
    from nonebot_plugin_alconna import UniMessage

    with contextlib.suppress(Exception):
        await UniMessage.text(TIMEOUT_TEXT).send(reply_to=True)


def _to_webp(data: bytes, long_page: bool) -> bytes:
    """转成 WebP（长页面超过 TALL_HEIGHT 再缩小）；转不了就照发 PNG：大一点，但成员仍能收到图。"""
    try:
        return to_webp(data, QUALITY, tall_height=TALL_HEIGHT, tall_scale=TALL_SCALE if long_page else 1)
    except Exception as e:
        logger.warning(f"Skland picture kept as PNG: {type(e).__name__}")
        return data


compact_template_to_pic._compact_images = True
render.template_to_pic = compact_template_to_pic
image_cache.wait_for_page_resources = _wait_for_page


@get_driver().on_startup
async def verify_compact_images():
    hook = render.template_to_pic
    while hook is not compact_template_to_pic and getattr(hook, "_ef_theme", False):  # skland_ef_theme 会包住这个钩子
        hook = hook.__wrapped__
    if hook is not compact_template_to_pic:
        raise RuntimeError("Skland compact image hook replaced")
    if not getattr(compact.get_new_page, "_image_cache", False):  # resources 页面的图片每次都要现下，出图慢些
        logger.warning("Skland pages would skip the render image cache")
    logger.info(f"Skland compact images ready: WebP quality={QUALITY}, Endfield pages taller than {TALL_HEIGHT}px scaled x{TALL_SCALE}")
