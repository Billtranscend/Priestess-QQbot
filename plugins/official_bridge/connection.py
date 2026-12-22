"""发往 QQ 平台接口的请求复用连接。

NoneBot 的 httpx 驱动每个请求都新开一个客户端，用完就关。服务器离平台远时，建一条连接要半秒以上，一张带按钮的图要三个请求。
这里让发往接口域名的请求走同一个会话；不为留住连接多发任何请求，下载图片等发往其他地址的照旧。
"""

from __future__ import annotations

import httpx
from nonebot.adapters.qq import Adapter
from nonebot.drivers import Request, Response
from nonebot.drivers.httpx import Session

# 平台在连接空闲 60 到 75 秒之间关掉它。到这个时间就不再用旧连接，请求才不会写进对方正在关的连接。
IDLE_SECONDS = 45


class _KeptSession(Session):
    """驱动自己的会话，只是空闲的连接留得比 httpx 默认的 5 秒久。"""

    async def setup(self) -> None:
        limits = httpx.Limits(max_keepalive_connections=10, keepalive_expiry=IDLE_SECONDS)
        self._client = httpx.AsyncClient(follow_redirects=True, limits=limits)

    @property
    def closed(self) -> bool:
        return self._client is None


async def keep_connections(adapter: Adapter) -> None:
    """让这个适配器发往接口域名的请求复用连接；机器人重连时会再调用，不重复包。"""
    if "request" in vars(adapter):
        return
    plain, session = adapter.request, _KeptSession()
    await session.setup()

    async def request(setup: Request) -> Response:
        # 关机时会话先关，之后撤回菜单等请求照原来的方式发。
        if session.closed or setup.proxy is not None or setup.url.host != adapter.get_api_base().host:
            return await plain(setup)
        return await session.request(setup)

    adapter.request = request
    adapter.driver.on_shutdown(session.close)
