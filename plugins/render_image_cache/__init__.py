"""渲染页面用到的外部游戏图片从磁盘缓存读取，不用每次都下载。

htmlrender 默认每页都开一个新的浏览器上下文，所以 /zmd开盒 卡片或抽卡页面上的图标和头像
（几十张，来自 hycdn / endfieldtools.dev）每次指令都要重新下载。详见 cache.py；提供的图片字节完全相同，
所以出图不会变。每页都会记录有多少张图片来自磁盘、整页花了多久，以便看出缓存的效果。
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import re
import sys
import time
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from typing import Any

from nonebot import get_driver, logger, require
from nonebot.exception import MatcherException
from playwright.async_api import Page, TimeoutError as PageTimeout

require("nonebot_plugin_htmlrender")
require("nonebot_plugin_localstore")
import nonebot_plugin_localstore as store  # noqa: E402
import nonebot_plugin_htmlrender  # noqa: E402
from nonebot_plugin_htmlrender import browser, data_source  # noqa: E402

from .cache import URL_RE, ImageCache, PageStats  # noqa: E402

_cache = ImageCache(store.get_plugin_cache_dir() / "pictures")
_original = data_source.get_new_page
if getattr(_original, "_image_cache", False):
    raise RuntimeError("render image cache already installed")


# 带输入光标的页面交回 Playwright 隐藏和恢复光标。动画、背景保持默认。
# Playwright 用这六个尺寸的最大值，溢出容器可能使它和 cssContentSize 不同。
_PREPARE = """async () => {
    await document.fonts.ready;
    if (!document.body || document.querySelector('input,textarea,[contenteditable],iframe,frame'))
        return null;
    const size = side => Math.max(...[document.body, document.documentElement].flatMap(
        node => [node['scroll' + side], node['offset' + side], node['client' + side]]));
    return {width: size('Width'), height: size('Height')};
}"""


async def _emulate(page: Page, scale: float) -> None:
    """让截图会话模拟的窗口和页面的一致。会话记着自己上次的尺寸，页面跳到别的目录时 Chromium 会照它重排。"""
    session = getattr(page, "_screenshot_session", None)
    if session is not None and page.viewport_size:
        await session.send("Emulation.setDeviceMetricsOverride", {
            **page.viewport_size, "mobile": False, "deviceScaleFactor": scale,
        })


async def _capture(page: Page, scale: float) -> bytes | None:
    size = await page.evaluate(_PREPARE)
    if not size:
        return None
    # 会话跟随页面关闭。提前 detach 会把 Chromium 的设备比例重置为 1。
    session = getattr(page, "_screenshot_session", None)
    if session is None:
        session = page._screenshot_session = await page.context.new_cdp_session(page)
    viewport = page.viewport_size
    # 仅放大 clip 会使部分字体偏移。与 Playwright 一样在会话中模拟设备，避免二次放大。
    await _emulate(page, scale)
    metrics = await session.send("Page.getLayoutMetrics")
    content = metrics["cssContentSize"]
    if content["width"] != size["width"] or content["height"] != size["height"]:
        content = size
    beyond = not viewport or size["width"] > viewport["width"] or size["height"] > viewport["height"]
    result = await session.send("Page.captureScreenshot", {
        "format": "png", "optimizeForSpeed": True, "captureBeyondViewport": beyond,
        "clip": {"x": 0, "y": 0, "width": content["width"], "height": content["height"],
                 "scale": 1 if viewport else scale},
    })
    return base64.b64decode(result["data"], validate=True)


def _install_screenshot(page: Page, scale: float) -> None:
    original = page.screenshot

    async def screenshot(**kwargs: Any) -> bytes:
        # 上游即使截 PNG 也传 quality=None；其余特殊选项保留原生行为。
        if (kwargs.get("full_page") is not True or kwargs.get("type") not in (None, "png")
                or any(v is not None and k not in ("full_page", "type", "timeout") for k, v in kwargs.items())):
            return await original(**kwargs)
        timeout = kwargs.get("timeout")
        if timeout is None:
            # Playwright 没有公开的默认超时读取接口。
            settings = getattr(getattr(page, "_impl_obj", None), "_timeout_settings", None)
            timeout = settings.timeout() if settings else 30_000
        try:
            async with asyncio.timeout(timeout / 1000 if timeout else None):
                try:
                    png = await _capture(page, scale)
                except (MatcherException, PageTimeout, TimeoutError):
                    raise
                except Exception as e:
                    page._render_failed = True
                    logger.warning(f"Render image cache CDP screenshot failed: {type(e).__name__}")
                    png = None
                return png if png is not None else await original(**kwargs)
        except TimeoutError as e:
            raise PageTimeout("Full page screenshot timed out") from e

    page.screenshot = screenshot


class _LocalPage:
    """只复用无外链的本地页，避免跨请求沿用路由、远端资源或登录状态。"""

    def __init__(self) -> None:
        self.stack = AsyncExitStack()
        self.page: Page | None = None
        self.timer: asyncio.TimerHandle | None = None
        self.busy = False
        self.uses = 0
        self.scale = 0.0

    async def close(self) -> None:
        if self.timer:
            self.timer.cancel()
            self.timer = None
        self.page = None
        self.uses = 0
        await self.stack.pop_all().aclose()

    async def _expire(self, timer: asyncio.TimerHandle) -> None:
        # 定时器触发到协程实际运行之间，页面可能又被借走。
        if timer is self.timer:
            await self.close()

    @contextlib.asynccontextmanager
    async def borrow(self, scale: float, viewport: dict[str, int]) -> AsyncIterator[Page]:
        self.busy = True
        if self.timer:
            self.timer.cancel()
            self.timer = None
        try:
            if self.page and (self.page.is_closed() or scale != self.scale):
                await self.close()
            if self.page is None:
                self.page = await self.stack.enter_async_context(_original(scale, viewport=viewport))
                self.scale = scale
                _install_screenshot(self.page, scale)
            elif self.page.viewport_size != viewport:
                await self.page.set_viewport_size(viewport)
                await _emulate(self.page, scale)
            page = self.page
            self.uses += 1
            yield page
            if self.uses < 50 and not getattr(page, "_render_failed", False) and self.page is page:
                await page.set_content("")
                await page.evaluate("window.scrollTo(0, 0)")
                loop = asyncio.get_running_loop()
                timer = loop.call_later(600, lambda: loop.create_task(self._expire(timer)))
                self.timer = timer
        finally:
            try:
                if self.timer is None:
                    await self.close()
            finally:
                self.busy = False


_local = _LocalPage()


@get_driver().on_shutdown
async def _shutdown() -> None:
    await _local.close()


@contextlib.asynccontextmanager
async def cached_new_page(
    device_scale_factor: float = 2, *, _ef_html: str | None = None, **kwargs: Any,
) -> AsyncIterator[Page]:
    stats = PageStats()
    if _ef_html is not None:
        _ef_html = _cache.localize(_ef_html, stats)
    # 注册路由会禁用浏览器缓存，即使没有一个请求实际走路由。
    routed = _ef_html is None or re.search(r"https?://", _ef_html, re.I) is not None
    reuse = not routed and not _local.busy
    opener = _local.borrow if reuse else _original
    async with opener(device_scale_factor, **kwargs) as page:
        if not reuse:
            _install_screenshot(page, device_scale_factor)
        if routed:
            try:
                await page.route(URL_RE, _cache.handler(stats))
            except MatcherException:
                raise
            except Exception as e:
                logger.warning(f"Render image cache not attached: {type(e).__name__}")
        page._render_html = _ef_html
        try:
            yield page
        finally:
            page._render_html = None
            if stats.hits or stats.misses or stats.failed:
                logger.info(f"render page {time.monotonic() - stats.started:.1f}s, pictures: {stats.hits} from disk, "
                            f"{stats.misses} downloaded, {stats.passed} passed, {stats.failed} failed")


cached_new_page._image_cache = True
data_source.get_new_page = cached_new_page
browser.get_new_page = cached_new_page
if getattr(nonebot_plugin_htmlrender, "get_new_page", None) is _original:
    nonebot_plugin_htmlrender.get_new_page = cached_new_page
_skland = sys.modules.get("nonebot_plugin_skland.compact")  # 它导入时存下了 get_new_page，上游 resources 页面经它开页
if _skland is not None and getattr(_skland, "get_new_page", None) is _original:
    _skland.get_new_page = cached_new_page


@get_driver().on_startup
async def _prune() -> None:
    removed = _cache.prune()
    logger.info(f"render image cache ready: {len(_cache.index)} pictures on disk, {removed} old ones removed")
