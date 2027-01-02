"""到平台网关的长连接：鉴权、心跳，断了接着连；收到的事件原样交出去。

平台每天能开的会话有限，所以断线后先拿旧会话恢复（断线期间的事件会补发），恢复不了才重新鉴权：头一次没成的马上再试
一次，再往后平均 IDENTIFY_GAP 秒一次。连接看着还开着、其实已经断了的，靠 SILENCE_SECONDS 认出来。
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

from .api import ONCE_MORE, Platform, PlatformError

DISPATCH, HEARTBEAT, IDENTIFY, RESUME, RECONNECT, INVALID_SESSION, HELLO = 0, 1, 2, 6, 7, 9, 10

RECONNECT_SECONDS = 3.0
IDENTIFY_GAP = 30.0  # 问网关地址至少隔这么久，重新鉴权平均隔这么久
SILENCE_SECONDS = 180.0  # 心跳约 41 秒一次，每次都有应答；这么久什么都没收到，连接其实已经断了
RESUMES = 5  # 旧会话接连这么多次接不上，就不要它了
RESUMED_SECONDS = 120.0  # 拿旧会话接上了，这么久却只有心跳的应答：其实没有接上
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


class _Lost(Exception):
    """这条连接用不了了，从头再连。"""


class Gateway:
    """一条长连接。on_event 逐个收到事件（不能阻塞，也不能抛异常）；on_state 在连上和断开时收到真、假。"""

    def __init__(self, platform: Platform, intents: int, on_event: Callable[[Happened], None],
                 on_state: Callable[[bool], None] = lambda online: None) -> None:
        self.platform, self.intents = platform, intents
        self.on_event, self.on_state = on_event, on_state
        self.name = ""  # 机器人的昵称，鉴权时平台说的
        self._session, self._seq = "", 0
        self._resumes, self._resumed_by = 0, 0.0  # 拿旧会话试了几次，还一件事都没来；最晚等到什么时候
        self._online = False
        self._url, self._asked_at = "", float("-inf")
        self._reset_at: float | None = None  # 额度用完后，等到这时再问；恢复旧会话不占额度
        self._finding: asyncio.Task[None] | None = None
        self._waiting = 0
        self._logins = deque([float("-inf")] * 2, maxlen=2)  # 最近两次鉴权的时刻
        self._early: deque[Happened] = deque(maxlen=EARLY_EVENTS)

    # ── 连接 ────────────────────────────────────────────────

    async def run(self) -> None:
        """一直连着，直到被取消。"""
        opened = False
        while True:
            if self._resumes >= RESUMES:
                logger.warning(f"Gateway: the session did not come back in {RESUMES} tries")
                self._forget_session()
            if not self._session:
                await asyncio.sleep(max(0.0, self._logins[0] + 2 * IDENTIFY_GAP - time.monotonic()))
            if not (self._session and opened):
                await self.find_address()
            opened, pause, began = False, RECONNECT_SECONDS, time.monotonic()
            try:
                async with connect(self._url, open_timeout=OPEN_SECONDS, close_timeout=RECONNECT_SECONDS,
                                   max_size=PAYLOAD_MAX) as socket:
                    opened = True
                    await self._serve(socket)
                    pause = max(0.0, began + RECONNECT_SECONDS - time.monotonic())  # 平台叫我换一条线：马上换。刚连上又叫换的，隔开
            except ConnectionClosed as e:
                self._closed(e.rcvd.code if e.rcvd else None)
            except PlatformError as e:  # 没有 token：会话留着，隔久一点再要
                logger.warning(f"Gateway: {e}")
                pause = IDENTIFY_GAP
            except Exception as e:  # 异常的文字里可能有会话编号
                logger.warning(f"Gateway: connection failed ({type(e).__name__})")
            finally:
                self._gone()
            await asyncio.sleep(pause)

    async def find_address(self) -> None:
        """问网关地址，刚问过的不再问。问不到就用上次的；从来没问到过、或者要重新鉴权而今天的次数用完了，等到行了为止。

        启动时的预取和 run 可能重叠，连同重试和等待额度一起共用。"""
        if self._finding is None:
            if self._url and self._reset_at is None and time.monotonic() - self._asked_at < IDENTIFY_GAP:
                return
            self._finding = asyncio.create_task(self._ask_address())
        self._waiting += 1
        try:
            await asyncio.shield(self._finding)
        finally:
            self._waiting -= 1
            if not self._waiting:
                task, self._finding = self._finding, None
                if not task.done():  # 最后一个等地址的也被取消了，不能留下一个一直重试的任务
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task

    async def _ask_address(self) -> None:
        soon = True
        while True:
            if self._reset_at is not None and (wait := self._reset_at - time.monotonic()) > 0:
                if self._session and self._url:
                    return
                await asyncio.sleep(wait)
            self._asked_at = time.monotonic()
            try:
                found = await self.platform.gateway()
            except Exception as e:
                why = e if isinstance(e, PlatformError) else type(e).__name__
                if self._url and (self._session or self._reset_at is None):
                    logger.warning(f"Gateway: address not read ({why}); the last one is used")
                    return
                pause = IDENTIFY_GAP
                if soon and isinstance(e, PlatformError) and e.code in ONCE_MORE:  # 平台的入口自己没查成，再问一次多半就好
                    soon, pause = False, RECONNECT_SECONDS
                logger.error(f"Gateway: address not read ({why}); next try in {pause:.0f} s")
                await asyncio.sleep(pause)
                continue
            self._url = found.url
            if found.remaining > 0:
                self._reset_at = None
                return
            self._reset_at = time.monotonic() + max(IDENTIFY_GAP, found.reset_after)
            if self._session:
                return
            logger.error(f"Gateway: no session starts left today; next try in {found.reset_after:.0f} s")

    def _closed(self, code: int | None) -> None:
        logger.warning(f"Gateway: closed by the platform (code {code})" if code else "Gateway: connection lost")
        if code is not None and code >= 4000 and code not in RESUMABLE:
            self._forget_session()

    def _forget_session(self) -> None:
        self._session, self._seq, self._resumes = "", 0, 0

    def _set_online(self, online: bool) -> None:
        if online != self._online:
            self._online = online
            self.on_state(online)

    def _gone(self) -> None:
        try:
            self._set_online(False)
        except Exception as e:
            logger.opt(exception=e).error("Gateway: whoever wants to know about the connection failed")

    # ── 一条连接从头到尾 ───────────────────────────────────────

    async def _serve(self, socket: ClientConnection) -> None:
        hello = await self._next(socket)
        if hello.get("op") != HELLO:
            raise _Lost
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
        """下一条。只有事件的编号算数：恢复时平台从它后面补发。"""
        async with asyncio.timeout(SILENCE_SECONDS):
            payload = json.loads(await socket.recv())
        if payload.get("op") == DISPATCH:
            self._resumes, self._seq = 0, payload.get("s") or self._seq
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
        elif self._resumes and time.monotonic() > self._resumed_by:
            logger.warning("Gateway: only heartbeats are answered since resuming, the session is given up")
            self._forget_session()
            return False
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
        """有旧会话就接着用（补发的事件随后就到，都补完了再说一声 RESUMED），没有就重新鉴权。"""
        if not self._session:
            self._logins.append(time.monotonic())
        token = f"QQBot {await self.platform.token()}"
        if self._session:
            self._resumes, self._resumed_by = self._resumes + 1, time.monotonic() + RESUMED_SECONDS
            await self._send(socket, RESUME, {"token": token, "session_id": self._session, "seq": self._seq})
            return
        await self._send(socket, IDENTIFY, {
            "token": token, "intents": self.intents, "shard": [0, 1],
            "properties": {"$os": sys.platform, "$language": "python", "$sdk": "priestess"},
        })
        while True:  # 群消息可能赶在 READY 前面到：先留着，不能当成鉴权失败
            payload = await self._next(socket)
            if payload.get("op") in (INVALID_SESSION, RECONNECT):
                raise _Lost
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
