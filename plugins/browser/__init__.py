"""机器人的浏览器：所有的图和要打开的网页（小黑盒）共用一个 Chromium，随机器人启动，停机时关掉。

    new_page(**options)   开一页，用完就关；options 是 Playwright 的 browser.new_page 的参数
    draw(html, …)         画自己拼好的一页，返回整页的图；插件画图用 ef_theme.render_page，由它来调

页面上的外站游戏图片（一页几十张图标和头像）先从磁盘取，没有才下载，见 cache.py；图片的字节完全相同，出图不会变。
每页记一行用了多久、有几张图片来自磁盘，以便看出缓存的效果。

浏览器自己退出、卡死，或者它的驱动没了，都在这里发现：下一页另开一个，旧的在后台关。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import re
import time
from collections.abc import AsyncIterator, Coroutine, Iterator
from dataclasses import dataclass
from typing import Any

from loguru import logger
from playwright._impl.out_of_process import PlaywrightClient
from playwright.async_api import Browser, CDPSession
from playwright.async_api import Error as PageError
from playwright.async_api import Page, Playwright, PlaywrightContextManager
from playwright.async_api import TimeoutError as PageTimeout
from playwright.async_api import ViewportSize

from plugins.ef_theme import WEBP_MAX_SIDE
from plugins.shared import find_browsers
from priestess.app import on_start, on_stop
from priestess.paths import cache_dir

from .cache import URL_RE, ImageCache, PageStats

START_LIMIT = 60  # 秒：启动浏览器的上限
LAUNCH_LIMIT = 45  # 秒：其中 Chromium 自己起来的上限。到点由驱动结束它：卡住的 Chromium 握着驱动的管道，只停驱动停不下来
PAGE_LIMIT = 300  # 秒：一页最多开这么久。最久的正常用法是等人扫码登录小黑盒，将近 4 分钟
CHECK_EVERY = 30  # 秒：页面开着时隔多久问一次浏览器；平时的页面用不到这么久
ANSWER_LIMIT = 15  # 秒：浏览器答一句话的上限；机器忙的时候也远用不了
CLOSE_LIMIT = 10  # 秒：关浏览器时每一步的上限
REPLY_LIMIT = 2  # 秒：要页面自己的进程答话时最多等这么久；它死了、卡住了、脚本停不下来，都只是不再用这一页
KEEP_USES, KEEP_SECONDS = 50, 600  # 留着重复用的那一页：最多用多少次，空闲多少秒就关掉
SLOTS = 3  # 最多同时画几张图，其余的排队：一起画并不更快，都占着 CPU 反而全超时，内存还一页多一百来 MB

_cache = ImageCache(cache_dir("render_image_cache") / "pictures")  # 换个文件夹名，几千张图就要重下一遍
_background: set[asyncio.Task[Any]] = set()
_slots = {outside: asyncio.Semaphore(SLOTS) for outside in (False, True)}  # 要等外站图片的另排一队：图床慢的时候，别的图照画


def _start(call: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
    """留住后台任务的引用；没人等它了，它的错误也要取走，免得 asyncio 报没人处理。"""
    def finished(task: asyncio.Task[Any]) -> None:
        _background.discard(task)
        _ = task.cancelled() or task.exception()

    task = asyncio.create_task(call)
    _background.add(task)
    task.add_done_callback(finished)
    return task


async def _within(seconds: float, task: asyncio.Task[Any]) -> bool:
    """限时内顺利做完返回 True；到点就不等了，留它在后台。

    不用 asyncio.timeout：Playwright 的调用被取消时还要等驱动回话，驱动卡住就停不下来。
    """
    done, _ = await asyncio.wait({task}, timeout=seconds)
    return bool(done) and task.exception() is None


# ── 浏览器 ─────────────────────────────────────────────────────


class _Playwright(PlaywrightContextManager):
    """Playwright 自己的要等驱动应了第一声才记下它的进程，那之前卡住就停不掉它：这里一开始就记下。"""

    async def __aenter__(self) -> Playwright:
        self._client = PlaywrightClient()
        return Playwright(await self._client._playwright)


async def _launch() -> Chromium:
    global _current
    find_browsers()
    playwright = _Playwright()

    async def launch() -> Browser:
        # 默认按电脑屏幕的红绿蓝小格描字边，图放大后边上发彩；关掉就是干净的灰边
        return await (await playwright.start()).chromium.launch(timeout=LAUNCH_LIMIT * 1000, args=["--disable-lcd-text"])

    launching = _start(launch())
    if not await _within(START_LIMIT, launching):
        error = (launching.done() and launching.exception()) or TimeoutError("the browser did not start in time")
        with contextlib.suppress(AttributeError):  # 驱动的进程都没起来，没有可停的
            await _stop_driver(playwright)
        launching.cancel()  # 驱动还没应过一声就卡住的话，停了它，这一步也不会自己结束
        raise error
    _current = chromium = Chromium(playwright, launching.result())
    # 浏览器自己没了的时候，正在截图的那一步不会报错结束，要停了驱动才会：所以马上就换，不等下一页来。
    # 只记 INFO：systemd 停机器人时也让浏览器一起停，每次停机都会走到这里
    chromium.browser.on("disconnected", lambda _: _replace(chromium, "has quit", "INFO"))
    logger.info(f"Render browser started: Chromium {chromium.browser.version}")
    return chromium


def _driver(playwright: PlaywrightContextManager) -> asyncio.subprocess.Process:
    """驱动的进程。Playwright 没有公开的办法看它还在不在，也没有办法结束它。"""
    return playwright._client._transport._proc


async def _stop_driver(playwright: PlaywrightContextManager) -> None:
    """驱动停的时候会直接结束没关掉的浏览器，还等着的调用这时才报错结束，所以要等到它停。"""
    stopping = _start(playwright.__aexit__())
    if not await _within(CLOSE_LIMIT, stopping):
        _driver(playwright).kill()  # 驱动自己也卡住了；它一没，浏览器也跟着退出
        await _within(CLOSE_LIMIT, stopping)  # 浏览器也卡着、退不出去的话，这一步永远做不完，不能一直等


class Chromium:
    """开着的浏览器，连同它的驱动（一个 Node 进程）和留着重复用的那一页：要换就一起换。"""

    def __init__(self, playwright: PlaywrightContextManager, browser: Browser) -> None:
        self.playwright, self.browser, self.kept = playwright, browser, KeptPage(browser)

    @property
    def alive(self) -> bool:
        """驱动还在。它没了，浏览器照样说自己连着，只能看进程；浏览器自己没了有事件，卡死了要问（answers）才知道。"""
        return _driver(self.playwright).returncode is None

    async def answers(self) -> bool:
        async def ask() -> None:
            session = await self.browser.new_browser_cdp_session()
            await session.send("Browser.getVersion")
            await session.detach()

        return await _within(ANSWER_LIMIT, _start(ask()))

    async def close(self) -> None:
        """卡死的浏览器不会自己退出：先请它关，再停驱动。"""
        self.kept.stop_waiting()
        await _within(CLOSE_LIMIT, _start(self.browser.close()))
        await _stop_driver(self.playwright)


_current: Chromium | None = None
_starting: asyncio.Task[Chromium] | None = None


async def _chromium() -> Chromium:
    """正在用的浏览器；还没有，或者它没了，就另开一个。几页同时来要，等的是同一次启动。"""
    global _starting
    if _current is not None and not _current.alive:
        _replace(_current, "has lost its driver")
    if _current is not None:
        return _current
    if _starting is None or _starting.done():
        _starting = _start(_launch())
    return await asyncio.shield(_starting)  # 要图的人不等了，也不能把启动停在半路：别的页面还等着它


def _replace(old: Chromium, why: str, level: str = "WARNING") -> None:
    """不再用它，下一页会另开一个；在后台关，不让人等。"""
    global _current
    if _current is old:  # 别的页面可能已经换过了
        logger.log(level, f"Render browser {why}, replacing it")
        _current = None
        _start(old.close())


async def _replace_dead() -> bool:
    """现在的浏览器不答话就换掉，返回 True。"""
    asked = _current
    if asked is None or await asked.answers():
        return False
    _replace(asked, "does not answer")
    return True


@contextlib.asynccontextmanager
async def _guard() -> AsyncIterator[None]:
    """页面不会没完没了地开着；浏览器卡死时换掉它，这一页按超时结束。

    只看页面开了多久分不出是谁慢：外站图片、等人扫码都可能要几分钟。所以直接问浏览器，
    答得上来就是页面自己慢，让它按自己的上限结束，浏览器和别的页面都不动。
    """
    async with asyncio.timeout(PAGE_LIMIT) as limit:
        async def watch() -> None:
            while not limit.expired():
                await asyncio.sleep(CHECK_EVERY)
                if await _replace_dead() and not limit.expired():
                    limit.reschedule(0)
                    return

        watcher = asyncio.create_task(watch())
        try:
            yield
        except Exception:
            await _replace_dead()
            raise
        finally:
            watcher.cancel()


# ── 页面 ───────────────────────────────────────────────────────


@contextlib.contextmanager
def _counted(stats: PageStats) -> Iterator[None]:
    """页面用完时记一行，没有外站图片的页面不记；它用到的旧图片这时才换：早了，页面正要读的文件可能刚好没了。"""
    try:
        yield
    finally:
        if stats.old:
            _start(_cache.renew(stats.old))
        if stats.hits or stats.misses or stats.failed:
            logger.info(f"render page {time.monotonic() - stats.started:.1f}s, pictures: {stats.hits} from disk, "
                        f"{stats.misses} downloaded, {stats.passed} passed, {stats.failed} failed")


@contextlib.asynccontextmanager
async def _cached_pictures(page: Page, stats: PageStats) -> AsyncIterator[None]:
    """这一页要的游戏图片由缓存来答。"""
    await page.route(URL_RE, _cache.handler(stats))
    try:
        yield
    finally:
        # 这一页不等图片就关掉时，还在取的图之后会出错；Playwright 把它算到下一次调用头上，不相干的那张图就画不出来
        await _within(REPLY_LIMIT, _start(page.unroute_all(behavior="ignoreErrors")))


@contextlib.asynccontextmanager
async def new_page(**options: Any) -> AsyncIterator[Page]:
    """开一页，用完就关；页面上的游戏图片先从磁盘取。options 是 Playwright 的 browser.new_page 的参数。"""
    stats = PageStats()
    async with _guard(), await (await _chromium()).browser.new_page(**options) as page:
        with _counted(stats):
            async with _cached_pictures(page, stats):
                yield page


# ── 画图 ───────────────────────────────────────────────────────

# 页面里有外站的地址。SVG 的 xmlns 不算：它只是格式的名字，不会去下载
_OUTSIDE = re.compile(r"""(?<!xmlns=['"])https?://""", re.I)

# 图里从来不用嵌别的页面。file:// 的页面嵌得进本机的任何文件，哪天有一处外来的字没转义，也不能把文件画到图上
_NO_FRAMES = "<meta http-equiv=\"Content-Security-Policy\" content=\"frame-src 'none'; object-src 'none'\">"

# 等字体和每张图片，返回是不是没有坏图。不调 image.decode()：调了它，个别图片截出的像素会变。
_READY = """async () => {
  await document.fonts.ready;
  await Promise.all(Array.from(document.images, image => image.complete || new Promise(resolve => {
    image.addEventListener("load", resolve, { once: true });
    image.addEventListener("error", resolve, { once: true });
  })));
  return !Array.from(document.images).some(image => image.complete && image.naturalWidth === 0);
}"""

# Playwright 截整页时用这六个尺寸的最大值，溢出的容器会让它和 CDP 给的 cssContentSize 不同。
_SIZE = """() => {
  const size = side => Math.max(...[document.body, document.documentElement].flatMap(
      node => [node['scroll' + side], node['offset' + side], node['client' + side]]));
  return {width: size('Width'), height: size('Height')};
}"""


def _said(error: Exception) -> str:
    """日志里怎么写这个错。Playwright 自己的写上第一行（后面是一长串调用经过）；别的错里可能带着页面的内容，只写名字。"""
    name = type(error).__name__
    return f"{name}: {error.message.partition(chr(10))[0][:200]}" if isinstance(error, PageError) else name


@dataclass
class Sheet:
    """画图用的一页。"""

    page: Page
    scale: float
    session: CDPSession | None = None  # 截图用的会话，跟随页面关闭。提前 detach 会把 Chromium 的设备比例重置为 1
    base: str = ""  # 现在停在哪个地址：同一个就不用再打开
    uses: int = 0
    failed: bool = False  # 截图出过错，不再留着用

    async def draw(self, html: str, base: str, timeout: float, quality: int | None = None) -> tuple[bytes, bool]:
        if self.base != base:
            await self.page.goto(base)
            self.base = base
        await self.page.set_content(html, wait_until="load")
        complete = await asyncio.wait_for(self.page.evaluate(_READY), timeout / 1000)
        return await self.screenshot(timeout, quality), complete

    async def screenshot(self, timeout: float, quality: int | None = None) -> bytes:
        """整页的图：用浏览器的快速模式截，出了错才用 Playwright 自己的，慢一点，只出 PNG。"""
        try:
            async with asyncio.timeout(timeout / 1000):
                try:
                    return await self._capture(quality)
                except (PageTimeout, TimeoutError):
                    raise
                except Exception as e:
                    self.failed = True
                    logger.warning(f"Render browser: CDP screenshot failed: {_said(e)}")
                    return await self.page.screenshot(full_page=True, type="png", timeout=timeout)
        except TimeoutError as e:
            raise PageTimeout("Full page screenshot timed out") from e

    async def _capture(self, quality: int | None) -> bytes:
        size = await self.page.evaluate(_SIZE)
        picture: dict[str, Any] = {"format": "png"}
        if quality is not None and max(size.values()) * self.scale <= WEBP_MAX_SIDE:
            picture = {"format": "webp", "quality": quality}
        if self.session is None:
            self.session = await self.page.context.new_cdp_session(self.page)
        # 仅放大 clip 会使部分字体偏移。与 Playwright 一样在会话中模拟设备，避免二次放大。
        await self._emulate()
        viewport = self.page.viewport_size
        result = await self.session.send("Page.captureScreenshot", {
            **picture, "optimizeForSpeed": True,
            "captureBeyondViewport": size["width"] > viewport["width"] or size["height"] > viewport["height"],
            "clip": {"x": 0, "y": 0, **size, "scale": 1},
        })
        return base64.b64decode(result["data"], validate=True)

    async def _emulate(self) -> None:
        """让截图会话模拟的窗口和页面的一致。会话记着自己上次的尺寸，页面跳到别的目录时 Chromium 会照它重排。"""
        await self.session.send("Emulation.setDeviceMetricsOverride", {
            **self.page.viewport_size, "mobile": False, "deviceScaleFactor": self.scale,
        })

    async def resize(self, viewport: ViewportSize) -> None:
        await self.page.set_viewport_size(viewport)
        if self.session is not None:
            await self._emulate()

    async def clear(self) -> None:
        await self.page.set_content("")
        await self.page.evaluate("window.scrollTo(0, 0)")


class KeptPage:
    """画完不关、留给下一张图的一页。只画没有外链的本地页，免得路由、外站资源和登录状态带到别的图上。"""

    def __init__(self, browser: Browser) -> None:
        self.browser = browser
        self.sheet: Sheet | None = None
        self.busy = False
        self._idle: asyncio.Task[None] | None = None

    async def close(self) -> None:
        sheet, self.sheet = self.sheet, None
        if sheet is not None:
            await sheet.page.close()

    def stop_waiting(self) -> None:
        if self._idle is not None:
            self._idle.cancel()
            self._idle = None

    async def _expire(self) -> None:
        await asyncio.sleep(KEEP_SECONDS)
        self._idle = None  # 开始关了，这以后借用的人不能再取消它
        await self.close()

    async def _ready(self, scale: float, viewport: ViewportSize) -> Sheet:
        """留着的那一页，换成要的尺寸；没有、缩放不同或者它不答话，就另开一页。"""
        # 先问一句：空闲时它的进程可能卡住，内存不够时系统也先结束这种进程，is_closed 看不出来
        if (self.sheet is not None and (
                self.sheet.scale != scale or not await _within(REPLY_LIMIT, _start(self.sheet.page.evaluate("1"))))):
            await self.close()
        if self.sheet is None:
            self.sheet = Sheet(await self.browser.new_page(device_scale_factor=scale, viewport=viewport), scale)
        elif self.sheet.page.viewport_size != viewport:
            await self.sheet.resize(viewport)
        return self.sheet

    @contextlib.asynccontextmanager
    async def borrow(self, scale: float, viewport: ViewportSize) -> AsyncIterator[Sheet]:
        self.busy = True
        self.stop_waiting()
        try:
            sheet = await self._ready(scale, viewport)
            sheet.uses += 1
            yield sheet
            # 图已经截好了：收拾不了就不留这一页，不能连图一起丢掉
            if sheet.uses < KEEP_USES and not sheet.failed and await _within(REPLY_LIMIT, _start(sheet.clear())):
                self._idle = _start(self._expire())
        finally:
            try:
                if self._idle is None:
                    await self.close()
            finally:
                self.busy = False


@contextlib.asynccontextmanager
async def _sheet(scale: float, viewport: ViewportSize, *, reuse: bool) -> AsyncIterator[Sheet]:
    chromium = await _chromium()
    if reuse and not chromium.kept.busy:
        async with chromium.kept.borrow(scale, viewport) as sheet:
            yield sheet
    else:
        async with await chromium.browser.new_page(device_scale_factor=scale, viewport=viewport) as page:
            yield Sheet(page, scale)


async def draw(
    html: str, viewport: ViewportSize, scale: float, base: str, timeout: float, *, scripted: bool = False,
    quality: int | None = None,
) -> tuple[bytes, bool]:
    """画自己拼好的一页，返回整页的图，和图片是不是都加载成功了。

    没写 quality 时是 PNG。写了由浏览器直接压成 WebP，长页省下三分之一的时间；放不进 WebP 的长页、快速模式出了错时仍是 PNG。

    base 是页面打开的地址，相对路径从它算起，file:// 的页面才能用本地的字体和图片。timeout 是毫秒：等字体和图片、
    截图各自的上限；页面本身 30 秒没加载完（外站图片一直不来）也算超时。scripted：页面里有脚本。脚本写的全局变量
    set_content 清不掉，所以这样的页不和别的图共用一页。

    页面的进程、浏览器或者驱动中途没了，另开一页再画一次；超时的不再画，多半还是超时。
    要图的人中途走了也画完：丢在半路的页面没人关，一直占着内存。
    """
    return await asyncio.shield(_start(_draw(html, viewport, scale, base, timeout, scripted, quality)))


async def _draw(
    html: str, viewport: ViewportSize, scale: float, base: str, timeout: float, scripted: bool, quality: int | None,
) -> tuple[bytes, bool]:
    stats = PageStats()
    html = html.replace("<head>", "<head>" + _NO_FRAMES, 1)
    local = base.startswith("file://") and not scripted
    if local:
        html = _cache.localize(html, stats)
    # 注册路由会禁用浏览器缓存，即使没有一个请求实际走路由。
    outside = not local or _OUTSIDE.search(html) is not None

    async def once(reuse: bool) -> tuple[bytes, bool]:
        async with _guard(), _sheet(scale, viewport, reuse=reuse) as sheet:
            with _counted(stats):
                async with _cached_pictures(sheet.page, stats) if outside else contextlib.nullcontext():
                    return await sheet.draw(html, base, timeout, quality)

    async with _slots[outside]:  # 排队的时间不算在 timeout 里，也不算画了多久
        stats.started = time.monotonic()
        try:
            return await once(reuse=not outside)
        except (TimeoutError, PageTimeout):
            raise
        except Exception as e:
            logger.warning(f"Render browser: a picture was lost, drawing it again: {_said(e)}")
            return await once(reuse=False)


# ── 启动和停机 ─────────────────────────────────────────────────


@on_start
async def _open() -> None:
    """浏览器在后台先开好，第一张图不用等它，启动也不用等它：启动时每多等一刻，成员那时发的话就多丢几条。"""
    removed = _cache.prune()
    logger.info(f"render image cache ready: {len(_cache.index)} pictures on disk, {removed} old ones removed")
    _start(_open_ahead())


async def _open_ahead() -> None:
    """开不了只记下来：文字的指令照常用，要画图时再试。"""
    try:
        await _chromium()
    except Exception as e:
        logger.error(f"Render browser not started, the next picture tries again: {type(e).__name__}: {e}")


@on_stop
async def _close() -> None:
    global _current
    chromium, _current = _current, None
    if chromium is not None:
        await chromium.close()
