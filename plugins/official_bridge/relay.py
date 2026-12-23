"""让其他 OneBot v11 程序也能用上官方机器人。

为 OneBot v11 编写的独立程序（这里是跑在自己容器里的 nonebot-bison）等着某个 OneBot 实现
通过反向 WebSocket 连上它。本模块就是桥接这一侧的连接：以桥接机器人的号码连接配置的地址，
转发桥接机器人处理的事件，并像执行桥接机器人自身插件的调用那样（bridge.py）执行对方发回的 API 调用。
对方程序按连一个普通的 OneBot 实现来配置（地址、access token）。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, Callable

from nonebot import logger
from nonebot.adapters.onebot.v11 import Message, MessageEvent, MessageSegment
from nonebot.adapters.onebot.v11.exception import ActionFailed
from nonebot.adapters.qq.exception import ActionFailed as QQActionFailed
from nonebot.exception import MatcherException
from nonebot.matcher import current_event

from . import bison_steps
from .bridge import (
    BOT_STATE_ASKED, UNPROMPTED_REFUSED, Bridge, CardBuildError, as_message, from_relay, lone_pictures,
    markdown_escaped,
)

MORE_PICTURES = "这条动态共 {n} 张图，我只发了第 1 张，其余的请看上面的详情链接"


def first_picture_only(action: str, params: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """对方发来每页只有一张图的合并转发卡片（Bison 推送动态时，正文之后的那些图）：改成只发第一张，附上一共几张。

    官方一侧没有合并转发卡片，原样照发就是一张图一条消息，在群里刷屏。其他调用原样返回。
    """
    pictures = lone_pictures(params.get("messages")) if action.endswith("_forward_msg") else None
    if pictures is None:
        return action, params
    message = [plain(pictures[0]), {"type": "text", "data": {"text": MORE_PICTURES.format(n=len(pictures))}}]
    rest = {key: value for key, value in params.items() if key != "messages"}
    return action.removesuffix("_forward_msg") + "_msg", {**rest, "message": message}


def plain(value: Any) -> Any:
    if isinstance(value, Message):
        return [{"type": seg.type, "data": dict(seg.data)} for seg in value]
    if isinstance(value, MessageSegment):
        return {"type": value.type, "data": dict(value.data)}
    return str(value)


def wire(event: Any) -> dict[str, Any]:
    """按 OneBot 实现的发送格式给出该事件（在处理函数去掉 @ 之前取）。"""
    if isinstance(event, MessageEvent):
        message = event.original_message
        out: dict[str, Any] = dict(
            time=event.time, self_id=event.self_id, post_type="message", message_type=event.message_type,
            sub_type=event.sub_type, message_id=event.message_id, user_id=event.user_id, message=plain(message),
            raw_message=event.raw_message, font=0, sender=event.sender.model_dump(exclude_none=True),
        )
        if getattr(event, "group_id", None) is not None:
            out["group_id"] = event.group_id
        return out
    return {k: v for k, v in event.dict().items() if v is not None and k != "to_me"}


def _frame(payload: dict[str, Any]) -> str | None:
    """转发失败不能妨碍本机插件处理同一事件。"""
    try:
        return json.dumps(payload, ensure_ascii=False, default=plain)
    except MatcherException:
        raise
    except Exception as e:
        logger.debug(f"official bridge relay: frame not encoded ({type(e).__name__})")
        return None


def _possible_step(value: Any) -> bool:
    """先排除非文字段和无关的单段回复，多段文字可能刚好切开了提示词。"""
    if isinstance(value, list):
        if len(value) != 1:
            return all(not isinstance(seg, dict) or seg.get("type") == "text" for seg in value)
        value = value[0]
    if isinstance(value, dict):
        if value.get("type") != "text":
            return False
        data = value.get("data")
        if isinstance(data, dict):
            value = data.get("text")
    # 账号提示可能在第二行。字符串中的 CQ 文字段仍需按 OneBot 的规则解码。
    return (not isinstance(value, str) or value.startswith(bison_steps.STEP_PREFIXES)
            or bison_steps.ACCOUNT_PROMPT in value or "[CQ:text" in value)


ANSWER_WINDOW = 30  # 秒：对方在成员消息之后这么久之内发到同一个群的，当作回答那条消息
NOT_FORWARDED = ("/echo",)  # Bison 自带的 echo：@机器人 发 /echo 加任意文字或图片，官方号就照着发出去


def not_forwarded(event: Any) -> bool:
    return isinstance(event, MessageEvent) and event.original_message.extract_plain_text().lstrip().startswith(NOT_FORWARDED)


def adds_subscription(event: Any) -> bool:
    """群里开始添加订阅的那一条。私聊的推送不受群开关影响。"""
    if not isinstance(event, MessageEvent) or not getattr(event, "group_id", None):
        return False
    return re.match(r"/?添加订阅(\s|$)", event.original_message.extract_plain_text().lstrip()) is not None


async def _card(bridge: Bridge, **params: Any) -> dict | None:
    """只有确定卡片未送达时才允许调用方改发一次文字。"""
    try:
        return await bridge.api_send_card(**params)
    except MatcherException:
        raise
    except (CardBuildError, QQActionFailed, ActionFailed) as e:
        # 直接调用 api_send_card 时，1200 是本地参数检查失败；其他 OneBot 异常不能证明未送达。
        if isinstance(e, ActionFailed) and e.info.get("retcode") != 1200:
            raise
        if getattr(e, "code", None) == UNPROMPTED_REFUSED:
            raise ActionFailed(status="failed", retcode=UNPROMPTED_REFUSED) from e
        logger.warning(f"official bridge relay: subscription card not sent ({type(e).__name__}), using text")
        return None
    except Exception as e:
        logger.warning(f"official bridge relay: subscription card delivery unknown ({type(e).__name__})")
        raise ActionFailed(status="failed", retcode=1, msg=type(e).__name__) from e


async def _send_step(bridge: Bridge, step: bison_steps.Step, group_id: Any, user_id: Any) -> dict | None:
    """直接走桥接的卡片接口，保留消息，不登记为待撤回菜单。"""
    allowed = None
    if group_id and step.check_delivery:
        try:
            allowed = await bridge.takes_unprompted(bridge._group(group_id))
        except MatcherException:
            raise
        except Exception as e:
            logger.warning(f"official bridge relay: subscription state unavailable ({type(e).__name__})")
    width = bison_steps.PER_ROW
    rows = [step.choices[i : i + width] for i in range(0, len(step.choices), width)]
    if step.cancel:
        rows.append([bison_steps.CANCEL])
    text = step.text_for(allowed)
    if step.plain:
        text = markdown_escaped(text)
    return await _card(bridge, group_id=group_id, user_id=user_id, text=text, rows=rows)


def _chat(action: str, params: dict[str, Any]) -> int | None:
    """对方这次往哪个群里发；私聊是 None。"""
    private = "private" in action or params.get("message_type") == "private"
    return None if private else int(params.get("group_id") or 0) or None


class Relay:
    """本机的插件可以接手对方的一部分活：taken_over(群号) 为真的聊天（None 是私聊），成员的消息不再转给对方，
    对方往那里发的也不送达、只当发出去了。listeners 里的函数在对方每次往群里发消息时先得知：(群号, 消息)。"""

    taken_over: Callable[[int | None], bool] = staticmethod(lambda group_id: False)

    def __init__(self, clients: list[dict[str, Any]], bridge: Callable[[], Bridge | None]) -> None:
        self.listeners: list[Callable[[int, Any], None]] = []
        self.clients = [c for c in clients if c.get("url")]
        self._bridge = bridge
        self._tasks: list[asyncio.Task] = []
        self._sockets: dict[str, Any] = {}
        self._pending: set[asyncio.Task] = set()
        self._asked: dict[int, tuple[float, MessageEvent]] = {}  # 群 -> 最近转给对方的一条成员消息（及时间）
        self._private_platform: dict[int, tuple[float, str]] = {}

    @property
    def active(self) -> bool:
        return bool(self._tasks)

    @property
    def connected(self) -> list[str]:
        return sorted(self._sockets)

    def start(self) -> None:
        if not self._tasks and self.clients:
            self._tasks = [asyncio.create_task(self._run(conf)) for conf in self.clients]

    def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        self._tasks = []

    def forward(self, payload: dict[str, Any], event: Any = None) -> None:
        if not_forwarded(event):
            logger.info("official bridge relay: an /echo not forwarded")
            return
        if isinstance(event, MessageEvent) and self._is_taken_over(getattr(event, "group_id", None)):
            return
        if adds_subscription(event):
            self._spawn(self._forward_if_pushable(payload, event))
            return
        self._forward(payload, event)

    async def _forward_if_pushable(self, payload: dict[str, Any], event: MessageEvent) -> None:
        """没开主动发言的群先不让添加：成员填完四步才发现一条推送也收不到。查不到开关时照常转发。"""
        bridge, allowed = self._bridge(), None
        if bridge is not None:
            try:
                allowed = await bridge.takes_unprompted(bridge._group(event.group_id), BOT_STATE_ASKED)
            except MatcherException:
                raise
            except Exception as e:
                logger.warning(f"official bridge relay: subscription state unavailable ({type(e).__name__})")
        if allowed is not False:
            self._forward(payload, event)
            return
        logger.info("official bridge relay: unprompted messages disabled, subscription not started")
        token = current_event.set(event)  # 挂在成员这条消息上回复，没开开关的群也收得到
        try:
            card = await _card(
                bridge, group_id=event.group_id, text=bison_steps.SWITCH_OFF_CARD, rows=[[bison_steps.SWITCHED_ON]],
            )
            if card is None:
                await bridge.adapter._call_api(
                    bridge.bot, "send_group_msg", group_id=event.group_id, message=bison_steps.SWITCH_OFF_TEXT,
                )
        except MatcherException:
            raise
        except Exception as e:
            logger.warning(f"official bridge relay: switch hint not confirmed ({type(e).__name__})")
        finally:
            current_event.reset(token)

    def _forward(self, payload: dict[str, Any], event: Any = None) -> None:
        if isinstance(event, MessageEvent) and getattr(event, "group_id", None):  # 对方很可能就是在回答这条
            self._asked[int(event.group_id)] = (time.monotonic(), event)
            while len(self._asked) > 200:
                self._asked.pop(next(iter(self._asked)))
        elif isinstance(event, MessageEvent) and event.message_type == "private":
            # 私聊没有群回复上下文，只需记住会改变下一步提示的平台，不保存私聊原文。
            self._private_platform.pop(event.user_id, None)
            platform = event.original_message.extract_plain_text().strip()
            if platform in bison_steps.UID_PLATFORMS:
                self._private_platform[event.user_id] = (time.monotonic(), platform)
                if len(self._private_platform) > 200:
                    self._private_platform.pop(next(iter(self._private_platform)))
        if self._sockets:
            frame = _frame(bison_steps.bare_uid(payload))
            for socket in self._sockets.values():
                self._spawn(self._send(socket, frame))

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    @staticmethod
    async def _send(socket: Any, frame: str | None) -> None:
        if frame is None:
            return
        try:
            await socket.send(frame)
        except MatcherException:
            raise
        except Exception as e:
            logger.debug(f"official bridge relay: frame not sent ({type(e).__name__})")

    async def _subscription(
        self, bridge: Bridge, action: str, params: dict[str, Any], question: MessageEvent | None
    ) -> dict | None:
        """只替换纯文字订阅回复，确定卡片未送达时才交回原调用。"""
        if action not in ("send_msg", "send_group_msg", "send_private_msg"):
            return None
        group_id, user_id = params.get("group_id"), params.get("user_id")
        if action == "send_private_msg" or (action == "send_msg" and params.get("message_type") == "private"):
            group_id = None
        elif not group_id and (action == "send_group_msg" or params.get("message_type") is not None):
            return None
        if group_id and question is None:  # 没有最近转发的成员消息时，同样的文字可能是推送。
            return None
        value = params.get("message")
        if value is None or not _possible_step(value):
            return None
        try:
            message = as_message(value)
        except (TypeError, ValueError):
            return None
        params["message"] = message  # 普通发送和卡片回退都能直接使用这次转换的结果。
        if any(seg.type != "text" or not isinstance(seg.data.get("text"), str) for seg in message):
            return None
        text = message.extract_plain_text()
        previous = ""
        if bison_steps.ACCOUNT_PROMPT in text:  # 只有账号提示需要上一步的平台选择。
            if group_id and question is not None:
                previous = question.original_message.extract_plain_text()
            elif str(user_id).isdecimal():
                choice = self._private_platform.get(int(user_id))
                if choice and time.monotonic() - choice[0] < ANSWER_WINDOW:
                    previous = choice[1]
        step = bison_steps.step_for(text, previous)
        if step is None:
            return None
        return await _send_step(bridge, step, group_id, user_id)

    def _is_taken_over(self, group_id: int | None) -> bool:
        """插件答不上来就当没接手：成员的每一条消息都要先过这里，不能因为它出错，谁都收不到。"""
        try:
            return self.taken_over(group_id)
        except Exception as e:
            logger.warning(f"official bridge relay: whether a chat is taken over is unknown ({type(e).__name__})")
            return False

    def _tell_listeners(self, group_id: int, message: Any) -> None:
        for listener in self.listeners:
            try:
                listener(group_id, message)
            except Exception as e:  # 只是旁听，不能妨碍这一条照常发出去
                logger.warning(f"official bridge relay: a listener failed ({type(e).__name__})")

    async def _answer(self, socket: Any, frame: dict[str, Any]) -> None:
        bridge = self._bridge()
        action, echo = str(frame.get("action") or ""), frame.get("echo")
        action = action.removesuffix("_async").removesuffix("_rate_limited")
        try:
            if bridge is None:
                raise ActionFailed(status="failed", retcode=1400, msg="the official bot is not connected", wording="官方机器人未连接")
            params = frame.get("params") or {}
            if action.startswith("send_"):
                if group_id := _chat(action, params):
                    self._tell_listeners(group_id, params.get("message"))
                if self._is_taken_over(group_id):
                    taken = {"status": "ok", "retcode": 0, "data": {"message_id": 0}, "echo": echo}
                    await self._send(socket, _frame(taken))
                    return
            asked_for = action
            action, params = first_picture_only(action, params)
            if action != asked_for:
                logger.info(f"official bridge relay: {asked_for} of pictures only, sent as its first picture")
            # 对方（例如 Bison）回答群里成员的指令时，机器人这边没有“正在处理的消息”，只能主动发：
            # 不让主动发言的群就收不到。刚转过去的那条成员消息还新鲜，就当作在回答它（挂在它上面回复），
            # 但不点名他：同一时间到的也可能是和他无关的推送（from_relay）。
            asked = self._asked.get(int(params.get("group_id") or 0)) if action.startswith("send_") else None
            question = asked[1] if asked and time.monotonic() - asked[0] < ANSWER_WINDOW else None
            token = current_event.set(question) if question is not None else None
            relayed = from_relay.set(True)
            try:
                data = await self._subscription(bridge, action, params, question)
                if data is None:
                    data = await bridge.adapter._call_api(bridge.bot, action, **params)
            finally:
                from_relay.reset(relayed)
                if token is not None:
                    current_event.reset(token)
            reply = {"status": "ok", "retcode": 0, "data": data, "echo": echo}
        except ActionFailed as e:
            reply = {"status": "failed", "retcode": e.info.get("retcode") or 1, "data": None, "msg": e.info.get("msg"), "wording": e.info.get("wording"), "echo": echo}
        await self._send(socket, _frame(reply))

    async def _run(self, conf: dict[str, Any]) -> None:
        import websockets

        url, wait = str(conf["url"]), 5.0
        while True:
            bridge = self._bridge()
            if bridge is None:
                await asyncio.sleep(5)
                continue
            headers = {"X-Self-ID": bridge.bot.self_id, "X-Client-Role": "Universal", "User-Agent": "OneBot/11 official-bridge"}
            if conf.get("access_token"):
                headers["Authorization"] = f"Bearer {conf['access_token']}"
            try:
                async with websockets.connect(url, additional_headers=headers, max_size=64 * 1024 * 1024, open_timeout=20) as socket:
                    self._sockets[url] = socket
                    wait = 5.0
                    logger.info(f"official bridge relay: connected to {url} as {bridge.bot.self_id}")
                    hello = dict(time=int(time.time()), self_id=int(bridge.bot.self_id), post_type="meta_event",
                                 meta_event_type="lifecycle", sub_type="connect")
                    await self._send(socket, _frame(hello))
                    async for raw in socket:
                        try:
                            frame = json.loads(raw)
                        except ValueError:
                            continue
                        if isinstance(frame, dict) and frame.get("action"):
                            self._spawn(self._answer(socket, frame))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.info(f"official bridge relay: {url} not connected ({type(e).__name__}), trying again in {int(wait)} s")
            finally:
                self._sockets.pop(url, None)
            await asyncio.sleep(wait)
            wait = min(wait * 2, 60.0)
