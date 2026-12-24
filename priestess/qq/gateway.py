"""到平台网关的长连接：鉴权、心跳，断了接着连；收到的事件原样交出去。

平台每天能开的会话有限，所以断线后先拿旧会话恢复（断线期间的事件会补发），恢复不了才重新鉴权，而且两次
鉴权之间至少隔 IDENTIFY_GAP 秒。连接看着还开着、其实已经断了的，靠 SILENCE_SECONDS 认出来。
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from loguru import logger
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from .api import Platform, PlatformError

DISPATCH, HEARTBEAT, IDENTIFY, RESUME, RECONNECT, INVALID_SESSION, HELLO = 0, 1, 2, 6, 7, 9, 10

RECONNECT_SECONDS = 3.0
IDENTIFY_GAP = 30.0  # 两次问网关地址、两次重新鉴权之间至少隔这么久
SILENCE_SECONDS = 180.0  # 心跳约 41 秒一次，每次都有应答；这么久什么都没收到，连接其实已经断了
RESUMABLE = (4008, 4009)  # 平台的关闭码里只有这两个还能接着用旧会话，别的都要重新鉴权
EARLY_EVENTS = 100  # 赶在 READY 前面到的事件最多留这么多
OPEN_SECONDS = 30.0
PAYLOAD_MAX = 16 * 1024 * 1024  # 比 websockets 默认的 1 MB 大：一个超长的事件不能让连接断了又断


@dataclass(frozen=True, slots=True)
class Happened:
    """平台发来的一个事件，内容还没有解读。"""

    type: str
    data: dict[str, Any] = field(repr=False)
    id: str = field(default="", repr=False)


class _LoginLost(Exception):
    """这条连接用不了了，从头再连。"""


class Gateway:
    """一条长连接。on_event 逐个收到事件（不能阻塞，也不能抛异常）；on_state 在连上和断开时收到真、假。"""

    def __init__(self, platform: Platform, intents: int, on_event: Callable[[Happened], None],
                 on_state: Callable[[bool], None] = lambda online: None) -> None:
        self.platform, self.intents = platform, intents
        self.on_event, self.on_state = on_event, on_state
        self.name = ""  # 机器人的昵称，鉴权时平台说的
        self._session, self._seq = "", 0
        self._online = False
        self._url, self._login_at = "", float("-inf")
        self._early: deque[Happened] = deque(maxlen=EARLY_EVENTS)

    # ── 连接 ────────────────────────────────────────────────

    async def run(self) -> None:
        """一直连着，直到被取消。"""
        while True:
            if not self._session:
                await self._may_log_in()
            try:
                async with connect(self._url, open_timeout=OPEN_SECONDS, close_timeout=RECONNECT_SECONDS,
                                   max_size=PAYLOAD_MAX) as socket:
                    await self._serve(socket)
            except ConnectionClosed as e:
                self._closed(e.rcvd.code if e.rcvd else None)
            except Exception as e:  # 异常的文字里可能有会话编号
                logger.warning(f"Gateway: connection failed ({type(e).__name__})")
            finally:
                self._set_online(False)
            await asyncio.sleep(RECONNECT_SECONDS)

    async def _may_log_in(self) -> None:
        """重新鉴权之前：离上一次够久，问得到网关地址，今天的会话次数也还有剩；等到都行了为止。"""
        while True:
            await asyncio.sleep(max(0.0, self._login_at + IDENTIFY_GAP - time.monotonic()))
            self._login_at = time.monotonic()
            try:
                found = await self.platform.gateway()
            except Exception as e:
                why = e if isinstance(e, PlatformError) else type(e).__name__
                logger.error(f"Gateway: address not read ({why}); next try in {IDENTIFY_GAP:.0f} s")
                continue
            if found.remaining > 0:
                self._url = found.url
                return
            logger.error(f"Gateway: no session starts left today; next try in {found.reset_after:.0f} s")
            await asyncio.sleep(found.reset_after)

    def _closed(self, code: int | None) -> None:
        logger.warning(f"Gateway: closed by the platform (code {code})" if code else "Gateway: connection lost")
        if code is not None and code >= 4000 and code not in RESUMABLE:
            self._forget_session()

    def _forget_session(self) -> None:
        self._session, self._seq = "", 0

    def _set_online(self, online: bool) -> None:
        if online != self._online:
            self._online = online
            self.on_state(online)

    # ── 一条连接从头到尾 ───────────────────────────────────────

    async def _serve(self, socket: ClientConnection) -> None:
        hello = await self._next(socket)
        if hello.get("op") != HELLO:
            raise _LoginLost
        await self._log_in(socket)
        beating = asyncio.create_task(self._beat(socket, hello["d"]["heartbeat_interval"] / 1000))
        try:
            self._set_online(True)
            while self._early:
                logger.info(f"Gateway: {self._early[0].type} came before READY, handled now")
                self._hand_on(self._early.popleft())
            while await self._handle(await self._next(socket)):
                pass
        finally:
            beating.cancel()

    async def _next(self, socket: ClientConnection) -> dict[str, Any]:
        async with asyncio.timeout(SILENCE_SECONDS):
            payload = json.loads(await socket.recv())
        if payload.get("s") is not None:
            self._seq = payload["s"]
        return payload

    async def _handle(self, payload: dict[str, Any]) -> bool:
        """处理一条，返回还能不能在这条连接上接着收。"""
        op = payload.get("op")
        if op == DISPATCH:
            self._hand_on(_happened(payload))
        elif op == RECONNECT:
            logger.info("Gateway: the platform asks to reconnect")
        elif op == INVALID_SESSION:
            logger.warning("Gateway: the session is no longer valid")
            self._forget_session()
        return op not in (RECONNECT, INVALID_SESSION)

    def _hand_on(self, happened: Happened) -> None:
        """处理不了的事件只丢它一个：抛出去的话连接会断，恢复以后平台又从它后面补发。"""
        try:
            self.on_event(happened)
        except Exception as e:
            logger.error(f"Gateway: {happened.type} not handled ({type(e).__name__})")

    async def _beat(self, socket: ClientConnection, every: float) -> None:
        with suppress(ConnectionClosed):  # 断开由收的那一头处理
            while True:
                await self._send(socket, HEARTBEAT, self._seq or None)
                await asyncio.sleep(every)

    async def _send(self, socket: ClientConnection, op: int, data: Any) -> None:
        await socket.send(json.dumps({"op": op, "d": data}))

    # ── 鉴权 ────────────────────────────────────────────────

    async def _log_in(self, socket: ClientConnection) -> None:
        """有旧会话就接着用（补发的事件随后就到），没有就重新鉴权。"""
        token = f"QQBot {await self.platform.token()}"
        if self._session:
            await self._send(socket, RESUME, {"token": token, "session_id": self._session, "seq": self._seq})
            return
        await self._send(socket, IDENTIFY, {
            "token": token, "intents": self.intents, "shard": [0, 1],
            "properties": {"$os": sys.platform, "$language": "python", "$sdk": "priestess"},
        })
        while True:  # 群消息可能赶在 READY 前面到：先留着，不能当成鉴权失败
            payload = await self._next(socket)
            if payload.get("op") == INVALID_SESSION:
                raise _LoginLost
            if payload.get("op") != DISPATCH:
                continue
            if payload.get("t") != "READY":
                self._early.append(_happened(payload))
                continue
            ready = payload["d"]
            self._session, self.name = ready["session_id"], (ready.get("user") or {}).get("username") or ""
            return


def _happened(payload: dict[str, Any]) -> Happened:
    data = payload.get("d")
    return Happened(str(payload.get("t")), data if isinstance(data, dict) else {}, str(payload.get("id") or ""))
