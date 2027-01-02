"""QQ 官方机器人平台的 HTTP 接口：换 token、发请求、认出平台的回答。

只管把请求送到；什么时候发、被拒了怎么办，由发消息的代码（outbox.py）决定。它要知道的是请求有没有生效：

- Refused：平台明确拒绝，没有生效；
- NotReached：连都没连上，或者前一步就停了，一定没有生效；
- Unclear：没等到回答，或者在等审核：可能已经生效，再来一遍会重复。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import ssl
import time
from base64 import b64encode
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

API = "https://api.bot.qq.com"
# 平台在连接空闲 60 到 75 秒之间关掉它：到 45 秒就不再用旧连接，请求才不会写进对方正在关的连接。
# 服务器离平台远，新建一条连接要半秒以上，所以留着复用。
LIMITS = httpx.Limits(max_connections=None, max_keepalive_connections=10, keepalive_expiry=45)
TIMEOUT = httpx.Timeout(None, connect=5, read=30)  # 上传大图时写得慢，写不设上限
NOT_CONNECTED = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
TOKEN_MARGIN = 50  # 秒：token 到期前 60 秒起可以换新的，旧的到那时都还能用
TOKEN_SECONDS = 10  # 换 token 最多等这么久：到期以后大家都等着它

PICTURE = 1  # 平台的文件类型。视频、语音、文件它也收，我们不发
INLINE_MAX = 6 * 1024 * 1024  # 更大的图分片上传
PICTURE_NAME = "image.png"  # 分片上传时必填，发图用不上
FIRST_BYTES = 10_002_432  # 平台拿文件开头这么多字节的 MD5 认是不是传过
PART_NOT_STORED = 40_093_001  # 分片转存出错，平台要求重试
PART_TRIES, PART_RETRY_SECONDS = 3, 5

# 平台的入口自己没查成（token、权限），还没办到正事：文档说再来一次一般会好，最多一次。11200 它没写，跟着 HTTP 500 来
ONCE_MORE = {11_200, 11_242, 11_252, 11_263, 11_281}


class PlatformError(Exception):
    """平台没有照办。平台的原话可能带着编号，不进异常的文字，也不留着。"""

    code: int | None = None


class Refused(PlatformError):
    def __init__(self, status: int, code: int | None = None) -> None:
        super().__init__(f"status {status}, code {code}")
        self.status, self.code = status, code


class NotReached(PlatformError):
    pass


class Unclear(PlatformError):
    """超时、断线、平台出错了却没说是什么错、回答读不懂，或者消息在等审核。"""


@dataclass(frozen=True, slots=True)
class Chat:
    """一个聊天：群（id 是群的 openid），或和某人的私聊（id 是他的 openid）。"""

    kind: Literal["group", "private"]
    id: str = field(repr=False)

    def __str__(self) -> str:
        """日志里写的：看得出是不是同一个，看不出是哪一个。"""
        return f"{self.kind} {self.id[:4]}"

    @property
    def path(self) -> str:
        return f"/v2/{'groups' if self.kind == 'group' else 'users'}/{self.id}"


@dataclass(frozen=True, slots=True)
class Posted:
    """平台收下的一条消息。"""

    id: str  # 撤回时用


@dataclass(frozen=True, slots=True)
class GatewayInfo:
    url: str
    remaining: int  # 今天还能开几次会话
    reset_after: float  # 秒：多久以后重新计


def _read(answer: httpx.Response) -> Any:
    """平台的回答；不是照办了的，按有没有生效抛出两种异常之一。"""
    try:
        body = json.loads(answer.content) if answer.content else None
    except ValueError:
        body = None
        if answer.status_code < 300:
            raise Unclear("the answer is not JSON") from None
    if answer.status_code in (201, 202):  # 收下了还没办，多半在等审核
        raise Unclear("accepted, not done yet")
    if answer.status_code < 300:
        return body
    said = body if isinstance(body, dict) else {}
    code = said.get("code", said.get("err_code"))  # 平台的文档写的是 err_code，实际两个都有
    if answer.status_code >= 500 and code is None:
        raise Unclear(f"status {answer.status_code}")
    raise Refused(answer.status_code, code)


class Platform:
    def __init__(self, app_id: str, secret: str, *, base: str = API,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.app_id, self._secret = app_id, secret
        # 不跟着跳转走：307 会把换 token 的请求连同 secret 原样再发给新地址
        self._client = httpx.AsyncClient(base_url=base, timeout=TIMEOUT, limits=LIMITS, transport=transport)
        self._token, self._token_until = "", 0.0
        self._renewing: asyncio.Task[None] | None = None

    async def close(self) -> None:
        await self._client.aclose()

    # ── 请求 ────────────────────────────────────────────────

    async def token(self) -> str:
        """发请求、连网关用的 token。快到期时在后台换，换好之前用旧的；已经到期的等着换，没换成再换一次。"""
        if (left := self._token_until - time.monotonic()) < TOKEN_MARGIN:
            renewing = self._renewed()
            if left <= 0:
                try:
                    await asyncio.shield(renewing)
                except NotReached:
                    await asyncio.shield(self._renewed())
        return self._token

    def _renewed(self) -> asyncio.Task[None]:
        """同时要的都等同一次。"""
        if self._renewing is None or self._renewing.done():
            self._renewing = asyncio.create_task(self._renew())
            self._renewing.add_done_callback(lambda done: done.cancelled() or done.exception())
        return self._renewing

    async def _renew(self) -> None:
        """换不成时抛 NotReached：要办的事还没有开始。"""
        try:
            answer = await self._send("POST", "/app/getAppAccessToken", timeout=TOKEN_SECONDS,
                                      json={"appId": self.app_id, "clientSecret": self._secret})
            given = _read(answer)
        except PlatformError as e:
            raise NotReached(f"no token ({e})") from e
        if not isinstance(given, dict) or not given.get("access_token"):  # 说不行时也可能是 HTTP 200
            raise NotReached(f"no token (code {given.get('code') if isinstance(given, dict) else None})")
        self._token = str(given["access_token"])
        self._token_until = time.monotonic() + int(given.get("expires_in") or 0)

    async def _send(self, method: str, url: str, **request: Any) -> httpx.Response:
        try:
            return await self._client.request(method, url, **request)
        except (httpx.HTTPError, ssl.SSLError) as e:  # 连着的线路上 TLS 坏了，httpx 不换成自己的错误
            raise (NotReached if isinstance(e, NOT_CONNECTED) else Unclear)(type(e).__name__) from e

    async def _asked(self, method: str, path: str, token: str, **request: Any) -> httpx.Response:
        headers = {"Authorization": f"QQBot {token}", "X-Union-Appid": self.app_id}
        return await self._send(method, path, headers=headers | request.pop("headers", {}), **request)

    async def call(self, method: str, path: str, **request: Any) -> Any:
        """请求平台的一个接口，返回它回答的 JSON。"""
        token = await self.token()
        answer = await self._asked(method, path, token, **request)
        if answer.status_code == 401:  # token 被平台提前作废：换一个再来一次
            if self._token == token:
                self._token_until = 0.0
            answer = await self._asked(method, path, await self.token(), **request)
        return _read(answer)

    # ── 消息 ────────────────────────────────────────────────

    async def post(self, chat: Chat, body: dict[str, Any]) -> Posted:
        """发一条消息。body 照平台的文档写，值是 None 的不带上。"""
        body = {key: value for key, value in body.items() if value is not None} | {"timestamp": int(time.time())}
        said = await self.call("POST", f"{chat.path}/messages", json=body) or {}
        return Posted(str(said.get("id") or ""))

    async def recall(self, chat: Chat, message_id: str) -> None:
        await self.call("DELETE", f"{chat.path}/messages/{message_id}")

    # ── 文件 ────────────────────────────────────────────────

    async def upload(self, chat: Chat, *, data: bytes | None = None, url: str = "") -> str:
        """交上一张图（内容，或者让平台自己去取的网址），返回发消息时填的凭据。"""
        path = f"{chat.path}/files"
        if data is None:
            said = await self.call("POST", path, json={"file_type": PICTURE, "url": url, "srv_send_msg": False})
        elif len(data) > INLINE_MAX:
            said = await self.call("POST", path, json={
                "file_type": PICTURE, "file_name": PICTURE_NAME, "srv_send_msg": False, "upload_id": await self._in_parts(chat, data)})
        else:
            said = await self.call("POST", path, headers={"Content-Type": "application/json"},
                                   content=await asyncio.to_thread(_inline_file, data))
        if not isinstance(said, dict) or not said.get("file_info"):
            raise Unclear("the answer to an upload names no file")
        return str(said["file_info"])

    async def _in_parts(self, chat: Chat, data: bytes) -> str:
        """大图切成几片，分头传到平台给的地址；返回这次上传的编号。"""
        plan = await self.call("POST", f"{chat.path}/upload_prepare", json={
            "file_type": PICTURE, "file_name": PICTURE_NAME, "file_size": len(data),
            "md5": hashlib.md5(data).hexdigest(), "sha1": hashlib.sha1(data).hexdigest(),
            "md5_10m": hashlib.md5(data[:FIRST_BYTES]).hexdigest(),
        })
        # 先核对每一片，计划不全时还没开始上传，推送可以直接退回文字。
        try:
            upload_id, parts = plan["upload_id"], plan["parts"]
            if upload_id and parts == []:  # 平台已经有这张图，一片也不用传
                return upload_id
            size, limit = int(plan["block_size"]), plan["upload_config"]["concurrency"]
            if not upload_id or size <= 0 or not isinstance(limit, int) or limit <= 0 or not parts:
                raise ValueError
            for part in parts:
                if part["index"] is None or not part["presigned_url"]:
                    raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            raise Unclear("upload_prepare in an unknown shape") from None

        room = asyncio.Semaphore(limit)
        try:
            async with asyncio.TaskGroup() as group:
                for n, part in enumerate(parts):
                    piece = data[n * size : (n + 1) * size]
                    group.create_task(self._put_part(chat, upload_id, part, piece, room))
        except ExceptionGroup as failed:  # 一片传不上去，其余的都已取消：说第一片为什么
            raise failed.exceptions[0] from None
        return upload_id

    async def _put_part(self, chat: Chat, upload_id: str, part: dict[str, Any], piece: bytes,
                        room: asyncio.Semaphore) -> None:
        done = {"upload_id": upload_id, "part_index": part["index"], "block_size": len(piece),
                "md5": hashlib.md5(piece).hexdigest()}
        async with room:
            _read(await self._send("PUT", part["presigned_url"], content=piece))  # 不是平台自己的地址：不带 token
            for left in reversed(range(PART_TRIES)):
                try:
                    await self.call("POST", f"{chat.path}/upload_part_finish", json=done)
                    return
                except Refused as e:
                    if e.code != PART_NOT_STORED or not left:
                        raise
                await asyncio.sleep(PART_RETRY_SECONDS)

    async def download(self, url: str) -> bytes:
        """下载一张图（不是平台的地址，不带 token）。"""
        answer = await self._send("GET", url, timeout=60, follow_redirects=True)
        if answer.status_code != 200 or not answer.content:
            raise Refused(answer.status_code)
        return answer.content

    # ── 群、人、网关 ──────────────────────────────────────────

    async def info(self, chat: Chat) -> dict[str, Any]:
        """群名和人数，或者好友的昵称。"""
        return await self.call("GET", f"{chat.path}/info") or {}

    async def takes_unprompted(self, group_id: str) -> bool:
        """群里开没开「机器人主动发言」。"""
        state = await self.call("GET", f"/v2/groups/{group_id}/bot_state")
        if not isinstance(state, dict) or not isinstance(allowed := state.get("allow_proactive_msg"), bool):
            raise Unclear("bot_state in an unknown shape")
        return allowed

    async def gateway(self) -> GatewayInfo:
        said = await self.call("GET", "/gateway/bot")
        # 连上以后第一句就是 token，不能走明文。接口本身就在本机 http 上（演练）时，网关也是 ws
        if self._client.base_url.scheme == "https" and not str(said["url"]).startswith("wss://"):
            raise Unclear("the gateway address is not wss")
        limit = said["session_start_limit"]
        return GatewayInfo(str(said["url"]), int(limit["remaining"]), int(limit["reset_after"]) / 1000)


def _inline_file(data: bytes) -> bytes:
    """带着文件内容的请求。自己拼：内容是 base64，没有要转义的，不必让 JSON 编码器再过一遍几兆的字。"""
    return b'{"file_type":%d,"srv_send_msg":false,"file_data":"%s"}' % (PICTURE, b64encode(data))
