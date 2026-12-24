"""桥接本体：官方机器人的事件进来，OneBot v11 事件出去；API 调用则反过来。

`BridgeBot` 是一个真正的 `onebot.v11.Bot`，所以为 OneBot 机器人写的处理函数、权限和辅助函数都照常
工作。它的适配器并不和 OneBot 实现通信：每个 OneBot API 都通过官方 HTTP API（经由已连接的
`nonebot.adapters.qq` 机器人）和编号映射表来应答。
"""

from __future__ import annotations

import asyncio
import contextvars
import sqlite3
import time
from collections import OrderedDict, deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from nonebot import logger
from nonebot.adapters import Adapter as BaseAdapter
from nonebot.adapters.onebot.v11 import Bot as OneBot
from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.adapters.onebot.v11.event import (
    FriendAddNoticeEvent,
    GroupDecreaseNoticeEvent,
    GroupIncreaseNoticeEvent,
    GroupMessageEvent,
    PrivateMessageEvent,
)
from nonebot.adapters.onebot.v11.exception import ActionFailed
from nonebot.adapters.qq import Bot as QQBot
from nonebot.adapters.qq import Message as QQMessage
from nonebot.adapters.qq import event as qe
from nonebot.adapters.qq.exception import ActionFailed as QQActionFailed
from nonebot.adapters.qq.exception import RateLimitException as QQRateLimited
from nonebot.drivers import Driver, Request
from nonebot.exception import MatcherException
from pydantic import BaseModel, ConfigDict

from priestess import answers, bot, commands
from priestess.qq import events
from priestess.qq.api import Chat, Platform
from priestess.qq.events import Befriended, Invited
from priestess.qq.events import Message as Said
from priestess.qq.gateway import Happened
from priestess.qq.outbox import NO_UNPROMPTED, NotSent, Outbox, Sent
from priestess.qq.switch import Switch

from . import sending
from .idmap import GROUP_BASE, SELF, USER_BASE, IdMap

GROUP, C2C = "group", "c2c"
GONE_AT_ONCE = 5  # 一次检查里不见的群多于这么多、又超过所查群数的四分之一：不当真
UNANSWERED_IN_A_ROW = 3  # 问开关接连这么多次问不到，多半是问得太快：今天不再问，平台对反复被拒的会罚
MEMBERS_NOT_GRANTED = 11253  # 成员名单权限是逐个机器人单独开通的
MEMBER_PAGES = 400  # 平台成员名单最多读这么多页（每页 30 人）；到了上限还没读完的，不算读完
MEMBER_PAGE_PACE = 1.1  # 读成员名单时任意两次请求（不分哪个群）至少隔这么多秒（文档写这个接口 60 QPM）
MEMBERS_REFRESH_EVERY = 6 * 3600  # 一个群的平台成员名单最多隔这么多秒读一次
MEMBERS_RETRY_AFTER = 30 * 60  # 读失败（不是没有权限）的群，隔这么久就可以再读，不必等满 MEMBERS_REFRESH_EVERY
MEMBERS_BACKOFF = 60.0  # 平台说请求太频繁（429）时，全机器人暂停读名单的秒数；连续再遇到就翻倍
MEMBERS_BACKOFF_MAX = 600.0
MEMBERS_DAILY_AFTER = 15 * 3600  # 距上次读完这么久的群，每小时那一轮就再读：留出轮询和一次失败后等 6 小时，一天至少一次
MEMBER_IDS_SEEN = "member_ids_seen"  # meta：平台名单上出现过在那个群发过言的人（名单和事件用的是同一套编号）
GROUP_GONE = 11255  # 平台：请求的资源不存在（用户/群已注销）
NOT_A_FRIEND = 40_184_001  # 平台：用户与机器人无好友关系
GROUP_INFO_PACE = 0.1  # 秒：获取群基本信息按 AppID 每秒最多 30 次，按每秒 10 次留出余量


class _UserInfo(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    username: str | None = None


# priestess 直接读平台的原话（适配器的模型里留不全）：转换之前先读好，按消息或事件的编号暂存，转事件时取走。回答都挂在它上面。
_read: OrderedDict[str, Said | Invited | Befriended] = OrderedDict()


def read_first(kind: str, data: Any, event_id: str) -> None:
    try:
        event = events.read(Happened(kind, data, event_id))
    except events.Unreadable:
        return
    if isinstance(event, (Said, Invited, Befriended)):
        _read[event.ticket.id] = event
        while len(_read) > 2000:
            _read.popitem(last=False)


# 适配器的模型会丢掉的发送者字段（成员的群名片、头像地址），在原始数据和转换结果之间
# 按消息 id 暂存。
AUTHOR_EXTRAS: OrderedDict[str, dict[str, Any]] = OrderedDict()


def remember_author(message_id: str, data: Mapping[str, Any]) -> None:
    author = data.get("author") or {}
    AUTHOR_EXTRAS[message_id] = {
        "member_nickname": author.get("member_nickname"),
        "mentions": [m for m in data.get("mentions") or [] if isinstance(m, Mapping)],
    }
    while len(AUTHOR_EXTRAS) > 2000:
        AUTHOR_EXTRAS.popitem(last=False)


def without_trailing_space(message: Message) -> Message:
    """去掉最后一个词后面空白的消息。

    按钮发出的指令后面，平台会带一个空格。在这里统一去掉，插件收到的就是指令本身，不用各自处理。
    """
    if message and message[-1].type == "text":
        text = str(message[-1].data.get("text", "")).rstrip()
        if text or len(message) == 1:
            message[-1] = MessageSegment.text(text)
        else:
            message.pop()
    return message


class BridgeBot(OneBot):
    """另一端是官方 API 的 OneBot v11 机器人。"""


@dataclass
class Record:
    kind: str
    openid: str
    official_ids: list[str]
    ref_idx: str | None = None
    event: dict[str, Any] | None = None


def _inline(segment: MessageSegment) -> bool:
    """消息段里直接带着文件内容（base64:// 或字节），而不是一个网址或路径。"""
    file = segment.data.get("file")
    return segment.type in ("image", "record", "video", "file") and (isinstance(file, bytes) or str(file or "").startswith("base64://"))


def _carries_data(summary: dict[str, Any] | None) -> bool:
    message = (summary or {}).get("message")
    return isinstance(message, Message) and any(_inline(seg) for seg in message)


def _lighten(record: "Record | None") -> None:
    """只留文字：内嵌的文件换成“[图片]”之类的说明（被引用时仍看得出那里原来有什么）。"""
    if record is None or not _carries_data(record.event):
        return
    words = {"image": "[图片]", "record": "[语音]", "video": "[视频]", "file": "[文件]"}
    light = Message(MessageSegment.text(words[seg.type]) if _inline(seg) else seg for seg in record.event["message"])
    record.event["message"], record.event["raw_message"] = light, str(light)


@dataclass
class Ledger:
    """OneBot 的消息 id 是整数，官方的是长字符串：两个方向都记下来。"""

    size: int = 20000
    heavy: int = 50  # 带着图片原始数据的记录最多留这么多条（一张图几 MB）；更早的只留文字
    _next: int = field(default_factory=lambda: int(time.time() * 10) % 10**9)
    _by_id: OrderedDict[int, Record] = field(default_factory=OrderedDict)
    _by_ref: dict[str, int] = field(default_factory=dict)
    _heavy: deque[int] = field(default_factory=deque)

    def add(self, record: Record) -> int:
        self._next = self._next % (2**31 - 2) + 1
        mid = self._next
        self._by_id[mid] = record
        if record.ref_idx:
            self._by_ref[record.ref_idx] = mid
        while len(self._by_id) > self.size:
            _, old = self._by_id.popitem(last=False)
            if old.ref_idx:
                self._by_ref.pop(old.ref_idx, None)
        if _carries_data(record.event):
            self._heavy.append(mid)
            while len(self._heavy) > self.heavy:
                _lighten(self._by_id.get(self._heavy.popleft()))
        return mid

    def by_ref(self, ref_idx: str | None) -> int | None:
        return self._by_ref.get(ref_idx) if ref_idx else None

    def get(self, mid: int) -> Record | None:
        return self._by_id.get(int(mid))



class BridgeAdapter(BaseAdapter):
    """顶替 OneBot 适配器的位置：名字相同，插件据此走 OneBot 的代码路径。"""

    def __init__(self, driver: Driver, bridge: "Bridge") -> None:
        super().__init__(driver)
        self.bridge = bridge

    @classmethod
    def get_name(cls) -> str:
        return "OneBot V11"

    async def _call_api(self, _: OneBot, api: str, **data: Any) -> Any:
        handler = getattr(self.bridge, f"api_{api}", None)
        if handler is None:
            raise ActionFailed(status="failed", retcode=1404, msg=f"{api} is not available on the official bot", wording="官方机器人不支持该操作")
        try:
            return await handler(**data)
        except ActionFailed:
            raise
        except NotSent as e:
            # 群关着主动发言的，开关一变就记过一行了；名额用完了的，等到有了会再来
            if e.code != NO_UNPROMPTED and not e.no_room:
                logger.warning(f"official bridge: {api} failed ({e})")
            raise sending.failed(e) from e
        except Exception as e:  # 官方 API 出错或这里有 bug：插件期待的是 OneBot 的异常
            code = getattr(e, "code", None)
            text = getattr(e, "message", None) or f"{type(e).__name__}: {e}"
            logger.opt(exception=code is None).warning(f"official bridge: {api} failed ({code}): {text}")
            raise ActionFailed(status="failed", retcode=code or 1, msg=str(text), wording=str(text)) from e


def platform_for(qq: QQBot) -> Platform:
    """和适配器用同一个机器人、同一个地址。token 各换各的：没到期时平台给的是同一个。"""
    return Platform(qq.bot_info.id, qq.bot_info.secret, base=str(qq.adapter.get_api_base()))


class Bridge:
    def __init__(self, driver: Driver, idmap: IdMap, qq_bot: QQBot, self_id: str, *, members_authoritative: bool = False) -> None:
        self.idmap = idmap
        self.qq = qq_bot
        self.adapter = BridgeAdapter(driver, self)
        self.bot = BridgeBot(self.adapter, self_id)
        self.self_id = int(self_id)
        self.members_authoritative = members_authoritative
        self.ledger = Ledger()
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._members_denied_until = 0.0
        self._members_read_at: dict[str, float] = {}  # 群 OpenID -> 上次排上读它的成员名单的时间
        self._members_lock = asyncio.Lock()  # 一次只读一个群的成员名单
        self._members_next_at = 0.0  # time.monotonic() 到这个时刻之前不发成员名单相关的请求（全机器人共用）
        self._members_backoff = 0.0  # 上一次 429 之后的暂停秒数；成功一次就归零
        self._member_tasks: dict[str, asyncio.Task] = {}  # 群 OpenID -> 正在排队或在读的那一次（每群最多一个）
        self._info_next_at = 0.0  # 群和用户的基本信息请求共用同一个时间间隔
        # 正在读成员名单的群 -> 每次读一组（读期间发言、进群的人，读期间发言、进群、退群的人，读期间进群、退群的人）
        self._reading: dict[str, list[tuple[set[str], set[str], set[str]]]] = {}
        self._speak_through_priestess()

    def _speak_through_priestess(self) -> None:
        """发消息、认人都归 priestess：搬过去的插件直接用它，没搬的经过 sending.py。"""
        config = self.adapter.driver.config
        bot.platform, bot.people = platform_for(self.qq), self.idmap.people
        bot.switch = Switch(bot.platform, bot.people)
        bot.outbox = Outbox(bot.platform, bot.switch)
        bot.names = {*map(str, config.nickname), self.own_name()} - {""}
        owners = (self.idmap.user_openid(int(number)) for number in config.superusers if number.isdigit())
        bot.owners = frozenset(filter(None, owners))

    # ------------------------------------------------------------------ 接收

    def first_sight(self, official_id: str) -> bool:
        """重复投递的事件返回 False（一条 @ 消息可能同时作为两种群事件到达）。"""
        if official_id in self._seen:
            return False
        self._seen[official_id] = None
        while len(self._seen) > 5000:
            self._seen.popitem(last=False)
        return True

    def _convert_message(self, event: qe.QQMessageEvent, at_me: bool) -> Message:
        own = {m.id for m in (event.mentions or []) if getattr(m, "is_you", False) and getattr(m, "id", None)}
        own.add(self.qq.self_id)
        # get_message() 会在正文没有 @ 时用列表里的 id 自动补人，无法再分清哪些人只在列表里。
        group_at = isinstance(event, qe.GroupAtMessageCreateEvent)
        segments = QQMessage(event.content.lstrip()) if group_at and event.mentions else event.get_message()
        in_content: set[str] = set()
        out = Message()
        if at_me:
            out.append(MessageSegment.at(self.self_id))
        for seg in segments:
            kind = seg.type
            if kind == "text":
                out.append(MessageSegment.text(seg.data.get("text", "")))
            elif kind == "mention_user":
                target = str(seg.data.get("user_id", ""))
                in_content.add(target)
                if target and target not in own:
                    out.append(MessageSegment.at(self.idmap.user_id(target)))
            elif kind == "mention_everyone":
                out.append(MessageSegment.at("all"))
            elif kind == "emoji":
                out.append(MessageSegment.face(int(seg.data.get("id", 0) or 0)))
        if group_at:
            self._append_mentions(out, event, in_content)
        out.extend(self._attachments(event.attachments))
        return without_trailing_space(out)

    def _append_mentions(self, out: Message, event: qe.QQMessageEvent, in_content: set[str]) -> None:
        """按成员去重，保留列表里第一次出现的顺序。"""
        members: dict[str, bool] = {}
        for mention in event.mentions or []:
            if mention.is_you or getattr(mention, "bot", False) or mention.scope == "all":
                continue
            if openid := getattr(mention, "member_openid", None):
                # 正文里的标记可能使用列表的 id，也可能直接使用 member_openid。
                present = openid in in_content or getattr(mention, "id", None) in in_content
                members[openid] = present or members.get(openid, False)
        if not members:
            return
        added = 0
        for openid, present in members.items():
            if not present:
                out.append(MessageSegment.at(self.idmap.user_id(openid)))
                added += 1
        logger.info(
            f"official bridge: an @ message lists {len(members)} other member(s), {added} of them only in the list"
        )

    @staticmethod
    def _attachments(attachments: Any) -> list[MessageSegment]:
        """图片、语音、视频和群文件，带上适配器自己的消息会丢掉的文件名和大小。"""
        out: list[MessageSegment] = []
        for item in attachments or []:
            url = getattr(item, "url", None)
            if not url:
                continue
            kind = str(getattr(item, "content_type", "") or "").split("/", 1)[0]
            name, size = str(getattr(item, "filename", "") or ""), str(getattr(item, "size", "") or "")
            if kind == "image":
                out.append(MessageSegment("image", {"file": url, "url": url, "file_size": size}))
            elif kind in ("voice", "audio"):
                out.append(MessageSegment("record", {"file": url, "url": url}))
            elif kind == "video":
                out.append(MessageSegment("video", {"file": url, "url": url}))
            else:  # 群文件；大图片也会以群文件的形式到达，靠文件名区分
                out.append(MessageSegment("file", {"file": name or url, "name": name, "file_id": url, "file_size": size, "url": url}))
        return out

    def _quoted(self, event: qe.QQMessageEvent, kind: str, openid: str) -> MessageSegment | None:
        """引用另一条消息的消息所对应的回复消息段。

        在见过的消息里查找被引用的消息；查不到的（比本次运行更早，或索引方式不同）就用事件里带的
        副本重建，这样无论哪种情况 `event.reply` 都有文字和图片。
        每条引用记一行 INFO（不记文字和编号）：按索引找没找到、副本怎么用的、记录上被引用的是谁。
        """
        scene = getattr(event, "message_scene", None)
        ref = next((item[len("ref_msg_idx=") :] for item in getattr(scene, "ext", None) or [] if item.startswith("ref_msg_idx=")), None)
        elements = getattr(event, "msg_elements", None) or []
        if not ref and not elements:
            return None
        mid = self.ledger.by_ref(ref)
        if ours := self._sent_without_links(mid, elements):  # 用事件里带的副本
            mid = None
        kinds = [str(getattr(a, "content_type", "")) for e in elements for a in (getattr(e, "attachments", None) or [])]
        found = "found" if mid is not None else "not found" if ref else "none given"
        copy = "not used" if elements else "none"
        if mid is None and elements:
            element = elements[0]
            mid = None if ours else self.ledger.by_ref(getattr(element, "msg_idx", None))
            copy = "found by its own index"
            if mid is None:
                author = getattr(element, "author", None)
                author_openid = getattr(author, "member_openid", None) or getattr(author, "user_openid", None) or getattr(author, "id", None)
                copy = (f"rebuilt (bot flag {'yes' if getattr(author, 'bot', False) else 'no'}, author openid {'present' if author_openid else 'missing'}, "
                        f"its index {'is' if ref and getattr(element, 'msg_idx', None) == ref else 'is not'} the quoted one)")
                if ours or getattr(author, "bot", False):
                    uid = self.self_id
                else:
                    uid = self._named(author_openid, getattr(author, "username", None)) if author_openid else 0
                message = Message()
                if getattr(element, "content", ""):
                    message.append(MessageSegment.text(element.content))
                message.extend(self._attachments(getattr(element, "attachments", None)))
                summary: dict[str, Any] = dict(
                    time=int(time.time()), message_type="group" if kind == GROUP else "private",
                    sender=dict(user_id=uid, nickname=getattr(author, "username", None) or str(uid)), message=message, raw_message=str(message),
                )
                mid = self.ledger.add(Record(kind, openid, [], getattr(element, "msg_idx", None) or ref, summary))
                summary.update(message_id=mid, real_id=mid)
        record = self.ledger.get(mid) if mid is not None else None
        author_id = ((record.event or {}).get("sender") or {}).get("user_id") if record is not None else None
        who = "nothing" if record is None else "the bot" if str(author_id) == str(self.self_id) else "a member" if author_id else "nobody known"
        logger.debug(f"official bridge: a message quotes another (by ref: {found}; event copy: {copy}; on record as {who}; "
                     f"{len(elements)} quoted part(s), attachments {kinds})")
        return MessageSegment.reply(mid) if mid is not None else None

    def _sent_without_links(self, mid: int | None, elements: list[Any]) -> bool:
        """机器人自己发的图，记录里只有原始数据（久了只剩“[图片]”），没有下载链接；事件里带的副本有。"""
        record = self.ledger.get(mid) if mid is not None else None
        sent = (record.event or {}) if record is not None else {}
        return (
            str((sent.get("sender") or {}).get("user_id")) == str(self.self_id)
            and any(getattr(element, "attachments", None) for element in elements)
            and not any(str(seg.data.get("url") or "").startswith("http") for seg in sent.get("message") or [])
        )

    @staticmethod
    def _timestamp(value: Any) -> int:
        try:
            if isinstance(value, datetime):
                return int(value.timestamp())
            return int(datetime.fromisoformat(str(value)).timestamp())
        except Exception:
            return int(time.time())

    @staticmethod
    def _ref_idx(event: qe.QQMessageEvent) -> str | None:
        scene = getattr(event, "message_scene", None)
        for item in getattr(scene, "ext", None) or []:
            if item.startswith("msg_idx="):
                return item[len("msg_idx=") :]
        return None

    def _message_event(self, chat: Chat, msg_id: str, message: Message, fields: dict[str, Any],
                       ref_idx: str | None) -> tuple[GroupMessageEvent | PrivateMessageEvent, Said | None]:
        """群聊和私聊共用一次原文编码，账本独立于插件拿到的两个消息对象。"""
        mid = self.ledger.add(Record(chat.kind, chat.id, [msg_id], ref_idx, fields))
        raw = str(message)
        # OneBot 的校验器会深拷贝 message 生成 original_message。接收侧各段的值都是标量，
        # 账本只需独立的段和数据字典，插件修改消息或读回的记录时互不影响。
        saved = Message(MessageSegment(seg.type, seg.data.copy()) for seg in message)
        event_type = GroupMessageEvent if chat.kind == GROUP else PrivateMessageEvent
        event = event_type(**fields, message_id=mid, message=message, raw_message=raw)
        fields.update(message_id=mid, real_id=mid, message=saved, raw_message=raw)
        said = _read.pop(msg_id, None)
        if said is not None:
            commands.tidy(said)
            sending.hear(mid, said)
            bot.outbox.tickets.note(said.sender.id, said.ticket)
        return event, said

    def convert(self, event: qe.Event) -> tuple[Any, Said | Invited | Befriended | None] | None:
        """官方事件对应的 OneBot 事件（和它是什么，能回复的才有），或 None。"""
        if isinstance(event, qe.GroupMessageCreateEvent):
            author = event.author
            group_openid = event.group_openid
            self._present(group_openid, author.member_openid)  # 先于任何写库：正在读这个群的名单时，他算在名单上
            gid = self.idmap.group_id(group_openid)
            extras = AUTHOR_EXTRAS.pop(event.id, {})
            card = str(extras.get("member_nickname") or "")
            failed = [False]  # 这条消息里写库失败过一次，就不再逐个去写（每次都可能要等锁）
            uid = self._named(author.member_openid, author.username, failed)
            # 先记发言人：他刚说了话，不能因为记被 @ 的人失败而留着退群标记
            timestamp = self._timestamp(event.timestamp)
            if self._note_member(gid, group_openid, author.member_openid, author.member_role, card or author.username,
                                 seen=True, at=timestamp, failed=failed):
                logger.info(f"official bridge: a member on record as gone from group {gid} spoke there: counted as a member again")
            for mention in extras.get("mentions") or []:  # 成员身份和名字唯一会出现的另一个地方
                mentioned = mention.get("member_openid")
                if mention.get("is_you"):
                    self._note_member(gid, group_openid, SELF, mention.get("member_role"), failed=failed)
                elif mentioned and not mention.get("bot"):
                    self._named(mentioned, mention.get("username"), failed)
                    self._note_member(gid, group_openid, mentioned, mention.get("member_role"), mention.get("member_nickname") or mention.get("username"), failed=failed)
            at_me = isinstance(event, qe.GroupAtMessageCreateEvent) or any(getattr(m, "is_you", False) and getattr(m, "scope", "") == "single" for m in event.mentions or [])
            message = self._convert_message(event, at_me)
            if (quoted := self._quoted(event, GROUP, group_openid)) is not None:
                message.insert(0, quoted)
            fields = dict(
                time=timestamp, self_id=self.self_id, post_type="message", sub_type="normal",
                user_id=uid, message_type="group", group_id=gid, font=0, to_me=False,
            )
            fields["sender"] = dict(user_id=uid, nickname=author.username or card or str(uid), card=card,
                                    role=author.member_role, bot=bool(getattr(author, "bot", False)))
            return self._message_event(Chat("group", group_openid), event.id, message, fields, self._ref_idx(event))

        if isinstance(event, qe.C2CMessageCreateEvent):
            openid = event.author.user_openid
            uid = self._named(openid, event.author.username, friend=True)
            message = self._convert_message(event, False)
            if (quoted := self._quoted(event, C2C, openid)) is not None:
                message.insert(0, quoted)
            name = event.author.username or (self.idmap.user(uid) or {"nickname": ""})["nickname"] or str(uid)
            fields = dict(
                time=self._timestamp(event.timestamp), self_id=self.self_id, post_type="message", sub_type="friend",
                user_id=uid, message_type="private", font=0, to_me=True,
            )
            fields["sender"] = dict(user_id=uid, nickname=name)
            return self._message_event(Chat("private", openid), event.id, message, fields, self._ref_idx(event))

        if isinstance(event, (qe.GroupAddRobotEvent, qe.GroupDelRobotEvent)):
            gid = self.idmap.group_id(event.group_openid)
            operator = self.idmap.user_id(event.op_member_openid)
            common = dict(time=self._timestamp(event.timestamp), self_id=self.self_id, post_type="notice", user_id=self.self_id, group_id=gid, operator_id=operator)
            if isinstance(event, qe.GroupAddRobotEvent):
                self.idmap.set_group_active(event.group_openid, True)
                if event.op_member_openid:  # 拉机器人进群的人此刻一定在群里：记成成员，去掉更早的退群标记；身份不知道，不覆盖已有的
                    self._present(event.group_openid, event.op_member_openid)
                    self._note_member(gid, event.group_openid, event.op_member_openid, None, None, listed=True, at=self._timestamp(event.timestamp))
                # 和成员添加机器人一样，这个事件也可以回复：进群时说的话因此不算主动消息，
                # 而群主允许之前，群里是不许主动消息的。
                joined = GroupIncreaseNoticeEvent(**common, notice_type="group_increase", sub_type="invite")
                return joined, _read.pop(event.event_id or "", None)
            self._forget_group(event.group_openid)  # 不在的群一律清掉，不留记录
            return GroupDecreaseNoticeEvent(**common, notice_type="group_decrease", sub_type="kick_me"), None

        if isinstance(event, (qe.GroupMemberAddEvent, qe.GroupMemberRemoveEvent)):
            # 群成员进群、退群（intent GROUP_MEMBER_EVENT）：只维护编号映射表里的成员和退群记录，不生成 OneBot 通知。
            # 日志只写群号。
            removed = isinstance(event, qe.GroupMemberRemoveEvent)
            # 先于任何写库。没写是谁的也记一笔：正在读的名单变了
            self._present(event.group_openid, event.member_openid, left=removed, moved=True)
            row = self.idmap.group_by_openid(event.group_openid)
            if row is None:  # 不在记录里的群（比如机器人刚被移出、记录已清掉）：不为它新建记录
                logger.info(f"official bridge: a member {'left' if removed else 'joined'} a group not on record")
                return None
            gid = row["gid"]
            if not event.member_openid:
                logger.info(f"official bridge: a member {'left' if removed else 'joined'} group {gid}, but the event names nobody")
                return None
            at = self._timestamp(event.timestamp)
            if not removed:
                back = self.idmap.joined(event.group_openid, event.member_openid, at)
                logger.info(f"official bridge: a member joined group {gid}" + (" (was on record as gone)" if back else ""))
            elif self.idmap.left(event.group_openid, event.member_openid, at):
                listed = event.member_openid in self.idmap.known_in(event.group_openid)  # 见过的，或名单表里认出的
                logger.info(f"official bridge: a member left group {gid}" + ("" if listed else " (matched no one on its member list)"))
            else:
                logger.info(f"official bridge: a departure from group {gid} older than that member's joining: not noted")
            return None

        if isinstance(event, qe.FriendAddEvent):
            uid = self.idmap.user_id(event.openid, friend=True)
            # 平台允许像回复消息一样回复这个事件：欢迎新成员的话因此不算主动消息。
            notice = FriendAddNoticeEvent(time=self._timestamp(event.timestamp), self_id=self.self_id, post_type="notice",
                                          notice_type="friend_add", user_id=uid)
            return notice, _read.pop(event.event_id or "", None)

        if isinstance(event, qe.FriendDelEvent):
            # OneBot 没有对应的事件；只记下来，好友列表（get_friend_list）从此不再有这个人。
            self.idmap.unfriend(event.openid)
            return None
        return None

    def _named(self, openid: str, name: str | None, failed: list[bool] | None = None, friend: bool = False) -> int:
        """此人的编号，顺带记下新名字。名字写不进库时只记一行，这条消息照常处理；还没有编号的人发不出号，只能抛出。
        `failed` 同 _note_member。"""
        try:
            return self.idmap.user_id(openid, None if failed and failed[0] else name, friend=friend)
        except sqlite3.Error as e:
            if (row := self.idmap.user_by_openid(openid)) is None:
                raise
            if failed is not None:
                failed[0] = True
            logger.warning(f"official bridge: a member's name not written to the id map ({type(e).__name__})")
            return row["uid"]

    def _note_member(self, gid: int, *args: Any, failed: list[bool] | None = None, **kwargs: Any) -> bool:
        """记下群里的一个成员（idmap.touch_member）。这只是记录：写库失败只记一行，这条消息照常处理。
        `failed` 在一条消息里共用：失败过一次，后面的就不写了。"""
        if failed is not None and failed[0]:
            return False
        try:
            return self.idmap.touch_member(*args, **kwargs)
        except sqlite3.Error as e:
            if failed is not None:
                failed[0] = True
            logger.warning(f"official bridge: a member of group {gid} not written to the id map ({type(e).__name__}: {e})")
            return False

    def _present(self, group_openid: str, openid: str, left: bool = False, moved: bool = False) -> None:
        """正在读这个群的平台成员名单时，此人发了言、进了群（读完时算他在名单上）或退了群。
        这些人的身份、昵称和退群标记以事件为准：旧的一页里再出现，只算"在名单上"，不写他。
        `moved`：是进群或退群（没写是谁时是空串），这一次读取因此不确认任何人退群。"""
        for present, changed, moves in self._reading.get(group_openid, ()):
            changed.add(openid)
            if not left:
                present.add(openid)
            if moved:
                moves.add(openid)

    def dispatch(self, ob_event: Any, about: Said | Invited | Befriended | None) -> asyncio.Task:
        """为转换后的事件运行 OneBot 处理函数；它们说的话就是在回答 about。"""
        context = contextvars.copy_context()
        if about is not None:
            context.run(answers.current.set, about)
        return asyncio.create_task(self.bot.handle_event(ob_event), context=context)

    # ------------------------------------------------------------------ OneBot API：发送

    def _chat(self, group_id: Any = None, user_id: Any = None) -> Chat:
        openid = self.idmap.group_openid(int(group_id)) if group_id else self.idmap.user_openid(int(user_id))
        if openid is None:
            who = "group" if group_id else "user"
            raise ActionFailed(status="failed", retcode=1200, msg=f"this {who} is unknown to the official bot",
                               wording="机器人不在该群" if group_id else "该用户尚未使用过官方机器人")
        return Chat("group" if group_id else "private", openid)

    def _noted(self, sent: Sent, message: Any) -> dict:
        """记下发出去的消息，成员引用它时认得出来；返回它的编号。"""
        message = message if isinstance(message, Message) else Message(message)
        summary: dict[str, Any] = dict(
            time=int(time.time()), message_type=sent.chat.kind, sender=dict(user_id=self.self_id, nickname=""),
            message=message, raw_message=str(message))
        ref = next((posted.ref for posted in sent.posted if posted.ref), None)
        mid = self.ledger.add(Record(sent.chat.kind, sent.chat.id, [posted.id for posted in sent.posted if posted.id], ref, summary))
        summary.update(message_id=mid, real_id=mid)
        return {"message_id": mid}

    async def api_send_msg(self, message: Any = None, message_type: str | None = None, group_id: Any = None, user_id: Any = None, **_: Any) -> dict:
        if message_type == "private" or (message_type is None and not group_id):
            return await self.api_send_private_msg(user_id=user_id, message=message)
        return await self.api_send_group_msg(group_id=group_id, message=message)

    async def api_send_group_msg(self, group_id: Any, message: Any, wait: bool = True, **_: Any) -> dict:
        return self._noted(await sending.send(self.idmap, self._chat(group_id=group_id), message, wait), message)

    async def api_send_private_msg(self, user_id: Any, message: Any, **_: Any) -> dict:
        return self._noted(await sending.send(self.idmap, self._chat(user_id=user_id), message), message)

    async def api_send_card(self, text: Any = "", rows: Any = None, group_id: Any = None, user_id: Any = None, mention: Any = None, **_: Any) -> dict:
        """不是 OneBot 调用：一段 markdown，下面带几排指令按钮。插件通过 plugins/quick_buttons.py 请求。

        rows：按钮为 [按钮上的字, 指令, 是否直接发送]，省略第三项时直接发送。mention：在群里开头 @ 这位成员（编号）。
        """
        buttons = [[(str(label), str(command), *send) for label, command, *send in row] for row in rows or [] if row]
        if not buttons:
            raise ActionFailed(status="failed", retcode=1200, msg="no buttons to send", wording="没有按钮")
        words = str(text or "").strip() or "请选择"
        asker = int(mention) if str(mention or "").isdigit() else None
        sent = await sending.send_card(self.idmap, self._chat(group_id, user_id), words, buttons, asker)
        return self._noted(sent, words)

    async def api_send_hints(self, text: Any = "", commands: Any = None, user_id: Any = None, group_id: Any = None, **_: Any) -> dict:
        """不是 OneBot 调用：一条下面带指令、点一下即发送的私聊消息。插件通过 plugins/quick_buttons.py 请求。"""
        wanted = [str(command).strip() for command in commands or [] if str(command).strip()]
        if group_id or user_id is None or not wanted:
            raise ActionFailed(status="failed", retcode=1200, msg="suggested commands need a private chat and a command", wording="没有可发送的指令")
        words = str(text or "").strip() or "可以直接点下面的指令"
        return self._noted(await sending.send_hints(self._chat(user_id=user_id), words, wanted), words)

    async def api_delete_msg(self, message_id: Any, **_: Any) -> None:
        record = self.ledger.get(int(message_id))
        if record is None:
            raise ActionFailed(status="failed", retcode=1200, msg="message not found", wording="消息不存在")
        for official_id in record.official_ids:
            await bot.platform.recall(Chat("group" if record.kind == GROUP else "private", record.openid), official_id)

    async def api_get_group_at_all_remain(self, group_id: Any, **_: Any) -> dict:
        """今天在该群是否还能 @全体成员：每个群每天一次。身份不在这里查：不是管理员时平台会拒绝，那时不带 @全体 发出。"""
        left = 0 if bot.outbox.everyone_used(self._chat(group_id=group_id)) else 1
        return {"can_at_all": True, "remain_at_all_count_for_group": left, "remain_at_all_count_for_uin": left}

    # ------------------------------------------------------------------ OneBot API：查询

    async def api_get_msg(self, message_id: Any, **_: Any) -> dict:
        record = self.ledger.get(int(message_id))
        if record is None or record.event is None:
            raise ActionFailed(status="failed", retcode=1200, msg="message not found", wording="消息不存在")
        return record.event

    async def api_get_image(self, file: Any = None, **_: Any) -> dict:
        """图片到达时自带地址；没有什么需要查的。"""
        address = str(file or "")
        if not address.startswith(("http://", "https://")):
            raise ActionFailed(status="failed", retcode=1200, msg="picture not found", wording="图片不存在")
        return {"file": address, "url": address}

    async def api_get_group_file_url(self, file_id: Any = None, **_: Any) -> dict:
        address = str(file_id or "")
        if not address.startswith(("http://", "https://")):
            raise ActionFailed(status="failed", retcode=1200, msg="file not found", wording="文件不存在")
        return {"url": address}

    def own_name(self) -> str:
        """我在平台上的昵称；还没连上时是空的。"""
        try:
            return self.qq.self_info.username or ""
        except Exception:
            return ""

    async def api_get_login_info(self, **_: Any) -> dict:
        name = self.own_name() or next(iter(self.bot.config.nickname), "") or str(self.self_id)
        return {"user_id": self.self_id, "nickname": name}

    async def api_get_friend_list(self, **_: Any) -> list[dict]:
        return [{"user_id": row["uid"], "nickname": row["nickname"] or str(row["uid"]), "remark": ""} for row in self.idmap.friends()]

    def _group_info(self, row: Any) -> dict:
        return {
            "group_id": row["gid"],
            "group_name": row["name"] or f"群{row['gid']}",
            "member_count": self.idmap.count_known(row["openid"], row["gid"], self.self_id),
            "max_member_count": 0,
        }

    async def api_get_group_list(self, no_cache: bool = False, **_: Any) -> list[dict]:
        groups = [self._group_info(row) for row in self.idmap.groups()]
        if no_cache:
            # 要求重新查询时，这份列表是用来判断谁还在机器人的任何一个群里的（见 api_get_group_member_list）：
            # 占位群号、还没见过任何成员的群不计入，对它什么也说不了。
            groups = [group for group in groups if group["group_id"] < GROUP_BASE or group["member_count"]]
        return groups

    async def api_get_group_info(self, group_id: Any, **_: Any) -> dict:
        row = self.idmap.group(int(group_id))
        if row is None:
            raise ActionFailed(status="failed", retcode=1200, msg=f"group {group_id} is unknown", wording="机器人不在该群")
        return self._group_info(row)

    def _member_info(self, gid: int, row: Any) -> dict:
        uid = self.idmap.user_id(row["openid"])
        nickname = self.idmap.name_of(row["openid"])
        if not nickname and uid < USER_BASE:  # 名字还不知道（比如只收到过他的进群事件）：占位号不是 QQ 号，不拿它充当名字
            nickname = str(uid)
        return {
            "group_id": gid, "user_id": uid, "nickname": nickname, "card": row["nickname"] or "", "sex": "unknown", "age": 0, "area": "",
            "join_time": int(row["joined_at"] or 0), "last_sent_time": int(row["last_seen"] or 0), "level": "0",
            "role": row["role"] or "member", "unfriendly": False, "title": "", "title_expire_time": 0, "card_changeable": False,
        }

    def _roster_info(self, gid: int, row: Any) -> dict:
        uid = row["uid"]
        return {
            "group_id": gid, "user_id": uid, "nickname": row["nickname"] or self.idmap.name_of(self.idmap.user_openid(uid) or "") or str(uid), "card": row["card"] or "", "sex": "unknown", "age": 0, "area": "",
            "join_time": int(row["joined_at"] or 0), "last_sent_time": 0, "level": "0",
            "role": row["role"] or "member", "unfriendly": False, "title": "", "title_expire_time": 0, "card_changeable": False,
        }

    def _members_known(self, gid: int, group_openid: str) -> list[dict]:
        """见过的成员，后面再接上名单表里该群那份名单上的其他人。

        那份名单不再更新：之后退群的人仍在上面，之后进群的人要等他露面才有。
        """
        seen = [self._member_info(gid, row) for row in self.idmap.members(group_openid)]
        have = {member["user_id"] for member in seen} | {self.self_id}
        return seen + [self._roster_info(gid, row) for row in self.idmap.roster(gid) if row["uid"] not in have]

    async def api_get_group_member_info(self, group_id: Any, user_id: Any, **_: Any) -> dict:
        gid, uid = int(group_id), int(user_id)
        if uid == self.self_id:
            # 问“机器人是不是这里的管理员”是为了知道它在群里能做什么
            info = await self.api_get_login_info()
            openid = self.idmap.group_openid(gid)
            own = self.idmap.member(openid, SELF) if openid else None
            role = own["role"] if own else ("member" if openid else None)
            if role is None:
                raise ActionFailed(status="failed", retcode=1200, msg=f"group {gid} is unknown", wording="机器人不在该群")
            return {"group_id": gid, "user_id": uid, "nickname": info["nickname"], "card": "", "role": role, "sex": "unknown", "age": 0, "join_time": 0, "last_sent_time": 0, "level": "0", "title": ""}
        group_openid = self._chat(group_id=gid).id
        openid = self.idmap.user_openid(uid)
        if openid and self.idmap.has_departed(group_openid, openid):  # 平台说他已退群
            raise ActionFailed(status="failed", retcode=1200, msg="member not found", wording="群成员不存在")
        row = self.idmap.member(group_openid, openid) if openid else None
        if row is None:
            kept = self.idmap.roster_member(gid, uid)
            if kept is None:
                raise ActionFailed(status="failed", retcode=1200, msg="member not found", wording="群成员不存在")
            return self._roster_info(gid, kept)
        return self._member_info(gid, row)

    async def _refresh_members(self, group_openid: str) -> bool:
        """从平台读取成员名单存进编号映射表；返回是否完整读完。

        GET /v2/groups/{group_openid}/members，每页 30 个。这个权限是逐个机器人单独开通的（未开通时
        返回 11253），所以调用方用的一直是见过的成员；这里读到的只是补充。平时由 _member_task 安排。
        不删任何成员行：某人退了 A 群、在 B 群潜水没被见过，A 读成功删了他、B 这次又读失败，他就成了不在任何群。
        隔开的两次完整读取都没有、第二次还核对得上的人，才记成已退群（见 _read_members）。这个标记影响普通名单、成员信息和
        present_numbers / last_present（周检据此判断谁可能已经离开）；no_cache 名单和人数不看它。
        """
        async with self._members_lock:  # 一次只读一个群：频率限制是整个机器人共用的
            return await self._read_members(group_openid)

    async def _paced(self, url: Any, params: dict | None = None) -> Any:
        """读成员名单的一次请求。全机器人共用一个节奏：任意两次之间至少隔 MEMBER_PAGE_PACE 秒（不分哪个群，
        失败了也算一次）。平台说太频繁（429）时，之后 MEMBERS_BACKOFF 秒谁都不发，连续再遇到就翻倍，
        最多 MEMBERS_BACKOFF_MAX 秒；成功一次就恢复。"""
        wait = self._members_next_at - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            answer = await self.qq._request(Request("GET", url, params=params) if params is not None else Request("GET", url))
        except QQActionFailed as e:
            if isinstance(e, QQRateLimited) or getattr(e, "status_code", None) == 429:
                self._members_backoff = min(MEMBERS_BACKOFF_MAX, self._members_backoff * 2 or MEMBERS_BACKOFF)
                self._members_next_at = time.monotonic() + self._members_backoff
                logger.info(f"official bridge: member lists are read too often for the platform: pausing for {int(self._members_backoff)} s")
            else:
                self._members_next_at = time.monotonic() + MEMBER_PAGE_PACE
            raise
        except BaseException:
            self._members_next_at = time.monotonic() + MEMBER_PAGE_PACE
            raise
        self._members_backoff = 0.0
        self._members_next_at = time.monotonic() + MEMBER_PAGE_PACE
        return answer

    async def _read_members(self, group_openid: str) -> bool:
        """_refresh_members 的本体，调用方已拿着 _members_lock。返回是否完整读完。

        开读时间和"读的过程中出现过的人"都从真正开读算起（拿到锁之后）。
        next_cursor 是空串才算读到头（文档："空串表示已到末页"）。下面任一情况都算没读完，谁也不记：
        一页不是 dict，members 不是列表，next_cursor 不是字符串，或者带着非 0 的 code；一页是空的却还有下一页；
        members 里有不是对象、或没有 member_openid 的项；cursor 回到读过的一页（含 A-B-A）；到了 MEMBER_PAGES 页还没完；
        名单里一个真人都没有。
        读完了，名单上没有也不一定就是退了群（名单一边读一边在变，平台也会答错），所以第一次只记一笔、照样算在场。
        下一次读完（_member_task 保证隔着 MEMBERS_REFRESH_EVERY 以上）还没有他、中间也没露过面，并且这一次下面几样都成立，
        才记成退群：读的过程中没人进群、退群；读前、读后各问一次的群人数一样，而且正好是名单里不重复的人和机器人的个数；
        名单上见到过在那个群发过言的人（编号是同一套，见过一次即可）。人数和名单各算不算机器人、算不算本机器人，没有实物可查：
        只认相等，差一个也不确认（错的方向是晚确认）；开通以后按日志里那行的几个数再调。
        每一页回来先确认机器人还在这个群里：读的过程中被移出的群，不能再往记录里写。
        """
        row = self.idmap.group_by_openid(group_openid)
        if row is None:
            return False
        gid = row["gid"]
        base = self.qq.adapter.get_api_base().joinpath("v2", "groups", group_openid)
        listed: set[str] = set()
        humans: set[str] = set()
        present: set[str] = set()  # 读的过程中在这个群发言、进群的人：他那一页可能在他进群之前就读过了
        changed: set[str] = set()  # 读的过程中发言、进群、退群的人：以事件为准，旧的一页里再出现不写他
        moved: set[str] = set()  # 读的过程中进群、退群的人（没写是谁的是空串）：有的话这一次谁也不确认退群
        waiting: set[str] = set()  # 早先一次就不在名单上、这次又没有的人
        counted = recounted = None  # 有人可能要记成退群时，读之前、读之后各问一次群人数
        entry = (present, changed, moved)
        self._reading.setdefault(group_openid, []).append(entry)
        started = int(time.time())  # 取整到秒：平台事件的时间是整秒，同一秒里收到的退群不算在开读之前
        complete = False
        try:
            known = self.idmap.known_in(group_openid)  # 只有开读之前就在记录里的人，才可能因为名单上没有而记成退群
            doubted = self.idmap.unlisted_in(group_openid) & known
            if doubted:
                counted = await self._member_count(group_openid, gid)
            cursor, seen = "", {""}
            for _ in range(MEMBER_PAGES):
                page = await self._paced(base.joinpath("members"), {"cursor": cursor})
                still = self.idmap.group_by_openid(group_openid)
                if still is None or still["gid"] != gid:
                    logger.info(f"official bridge: the bot left group {gid} while reading its member list: reading stopped")
                    return False
                if (not isinstance(page, dict) or not isinstance(page.get("members"), list) or not isinstance(page.get("next_cursor"), str)
                        or page.get("code") not in (None, 0) or (page["next_cursor"] and not page["members"])):
                    logger.info(f"official bridge: the member list of group {gid} stopped at an answer that is not a page: nobody noted as gone")
                    return False
                if any(not isinstance(member, dict) or not member.get("member_openid") for member in page["members"]):
                    logger.info(f"official bridge: the member list of group {gid} has an entry that is not a member: nobody noted as gone")
                    return False
                with self.idmap.transaction():  # 一页一次写盘：人多的群第一次读时，不必每人等一次硬盘
                    for member in page["members"]:
                        openid = member["member_openid"]
                        listed.add(openid)
                        if member.get("bot"):
                            self.idmap.clear_departed(group_openid, openid, started)  # 别的机器人也会在记录里：列出来就是还在
                            continue
                        humans.add(openid)
                        if openid in changed:
                            continue
                        try:
                            joined = datetime.fromisoformat(str(member.get("joined_at"))).timestamp()
                        except ValueError:
                            joined = 0
                        self.idmap.user_id(openid, member.get("username"))
                        # 只去掉开读之前记下的退群标记：读的过程中才退群的人，旧的一页里还会有他
                        self.idmap.touch_member(group_openid, openid, member.get("member_role"), None, joined, listed=True, at=started)
                cursor = page["next_cursor"]
                if not cursor:
                    complete = True
                    break
                if cursor in seen:
                    logger.info(f"official bridge: the member list of group {gid} came back to a page already read: nobody noted as gone")
                    return False
                seen.add(cursor)
            if complete and humans:
                waiting = doubted - listed - present
                if waiting and counted and not moved:
                    recounted = await self._member_count(group_openid, gid)  # 还算在读：这期间的事件照样记着
        finally:
            readers = [r for r in self._reading.get(group_openid, []) if r is not entry]
            if readers:
                self._reading[group_openid] = readers
            else:
                self._reading.pop(group_openid, None)
        if not complete:
            logger.info(f"official bridge: the member list of group {gid} has more than {MEMBER_PAGES} pages: nobody noted as gone")
            return False
        if not humans:
            logger.info(f"official bridge: the member list of group {gid} names nobody but bots: nobody noted as gone")
            return False
        still = self.idmap.group_by_openid(group_openid)
        if still is None or still["gid"] != gid:
            return False
        self.idmap.set_meta(f"members_read:{group_openid}", str(time.time()))
        same_ids = self.idmap.meta(MEMBER_IDS_SEEN) is not None
        # 只认名单上发过言的人：只在名单上见过的证明不了什么，答错的名单也会把他们写进来
        if not same_ids and any(row["last_seen"] and row["openid"] in humans for row in self.idmap.members(group_openid)):
            self.idmap.set_meta(MEMBER_IDS_SEEN, "1")
            same_ids = True
        waiting -= present
        if waiting:
            if moved or not same_ids or not counted or recounted != counted or counted != len(listed):
                logger.info(f"official bridge: the member list of group {gid} does not prove anyone gone ({len(listed)} entries, {len(humans)} of them people, count {counted} then {recounted}, "
                            f"{len(moved)} came or went meanwhile, ids seen speaking: {same_ids})")
                waiting = set()  # 这次不确认；新缺席的照样记下第一次，早先记下的时间不动
        noted = self.idmap.mark_absent(group_openid, listed | present, started, known, waiting)
        if noted:
            logger.info(f"official bridge: the member list of group {gid} was read in full: {noted} members on record are not on it, noted as gone")
        return True

    async def _member_count(self, group_openid: str, gid: int) -> int | None:
        """平台现在说这个群有多少人（核对名单用）；问不到时为 None。"""
        try:
            return int((await self.group_info(group_openid) or {}).get("group_member_num") or 0) or None
        except Exception as e:
            logger.info(f"official bridge: the member count of group {gid} not read ({type(e).__name__})")
            return None

    def _list_read_at(self, group_openid: str) -> float:
        """上次完整读完这个群的平台名单是什么时候（存在表里，重启不丢）；没读完过时为 0。"""
        return float(self.idmap.meta(f"members_read:{group_openid}") or 0)

    async def read_due_lists(self) -> int:
        """把该读的活跃群的平台名单读一轮（__init__ 每小时叫一次），返回读完了几个群。

        present_numbers 只看表：只潜水的人要靠名单才会被记成在场，漏了退群事件的人也要靠它才会被记成退群。
        一次只排一个群，别人现要的名单插得进来。最久没读的先读；上次没读成的（报错、没读完、没权限）6 小时内不再试，
        而且排在读成过的后面：一个总是失败的群挡不住别的群，重启也一样。没权限的那几个小时里不查表、不发请求。
        """
        now = time.time()
        for group in [k for k, at in self._members_read_at.items()
                      if now - at >= MEMBERS_REFRESH_EVERY and k not in self._member_tasks]:
            del self._members_read_at[group]
        if now < self._members_denied_until:
            return 0
        due = []
        for row in self.idmap.groups():
            openid = row["openid"]
            read, tried = self._list_read_at(openid), float(self.idmap.meta(f"members_tried:{openid}") or 0)
            if now - read >= MEMBERS_DAILY_AFTER and now - tried >= MEMBERS_REFRESH_EVERY:
                due.append((tried > read, max(read, tried), openid))
        done = 0
        for *_, openid in sorted(due):
            if (task := self._member_task(openid)) is not None and await asyncio.shield(task):
                done += 1
        if done:
            logger.info(f"official bridge: member lists read in full: {done} of {len(due)} groups that were due")
        return done

    def _member_task(self, group_openid: str) -> asyncio.Task | None:
        """这个群正在排队或在读的那一次成员名单读取；到期了就排上一次，在后台跑。每群最多一个。
        没开权限时（11253）6 小时内哪个群都不排。从上次排上、上次读完（存在表里）两者里晚的算起，MEMBERS_REFRESH_EVERY
        秒内不再读：两次"名单上没有他"因此总隔着这么久，重启也一样。读失败或没读完的 MEMBERS_RETRY_AFTER 秒后可以再排。"""
        task = self._member_tasks.get(group_openid)
        if task is not None and not task.done():
            return task
        now = time.time()
        if now < self._members_denied_until:
            return None
        if now - max(self._members_read_at.get(group_openid, 0), self._list_read_at(group_openid)) < MEMBERS_REFRESH_EVERY:
            return None
        self._members_read_at[group_openid] = now
        task = asyncio.create_task(self._refresh_quietly(group_openid))
        self._member_tasks[group_openid] = task
        task.add_done_callback(lambda done, key=group_openid: self._member_tasks.pop(key, None) if self._member_tasks.get(key) is done else None)
        return task

    async def _refresh_quietly(self, group_openid: str) -> bool:
        """排上的那一次：拿到锁之后再看一次有没有权限（排队期间别的群可能已经问出没有）。失败只记一行。"""
        try:
            async with self._members_lock:
                if time.time() < self._members_denied_until:
                    return False
                complete = await self._read_members(group_openid)
        except MatcherException:
            raise
        except Exception as e:
            if getattr(e, "code", None) == MEMBERS_NOT_GRANTED:
                self._members_denied_until = time.time() + 6 * 3600
            code = getattr(e, "code", None) or type(e).__name__
            if code == MEMBERS_NOT_GRANTED:
                logger.debug(f"official bridge: member list not refreshed ({code}), using members seen so far")
            else:
                try:
                    row = self.idmap.group_by_openid(group_openid)
                except sqlite3.Error:  # 查不了群号，也得把这一次了结
                    row = None
                logger.info(f"official bridge: the member list of group {row['gid'] if row else '?'} not read ({code}), using members seen so far")
            self._note_not_read(group_openid, retry=code != MEMBERS_NOT_GRANTED)
            return False
        if not complete:
            self._note_not_read(group_openid)
        return complete

    def _note_not_read(self, group_openid: str, *, retry: bool = True) -> None:
        """记下这个群这次没读成（重启不丢）：每小时那一轮 6 小时内不再试它。"""
        if group_openid not in self._members_read_at:  # 在途时已清群，不能再写回旧的重试时间。
            return
        if retry:
            self._members_read_at[group_openid] = time.time() - MEMBERS_REFRESH_EVERY + MEMBERS_RETRY_AFTER
        try:
            if self.idmap.group_by_openid(group_openid) is not None:  # 已经不在的群不留记录
                self.idmap.set_meta(f"members_tried:{group_openid}", str(time.time()))
        except sqlite3.Error as e:
            logger.warning(f"official bridge: a failed member list read not written to the id map ({type(e).__name__})")

    async def _basic_info(self, resource: str, openid: str, missing_code: int) -> dict | None:
        """群和用户的基本信息共用一个节奏，两次请求至少隔 GROUP_INFO_PACE 秒。"""
        url = self.qq.adapter.get_api_base().joinpath("v2", resource, openid, "info")
        now = time.monotonic()
        wait = self._info_next_at - now
        self._info_next_at = max(now, self._info_next_at) + GROUP_INFO_PACE  # 先占下这一格：同时来问的各等各的
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            return await self.qq._request(Request("GET", url)) or {}
        except QQActionFailed as e:
            if e.code == missing_code:
                return None
            raise

    async def group_info(self, group_openid: str) -> dict | None:
        """读取群名、人数等，群已解散或机器人已不在群里时返回 None。"""
        return await self._basic_info("groups", group_openid, GROUP_GONE)

    async def user_info(self, openid: str) -> dict | None:
        """读取用户基本信息，平台报告无好友关系时返回 None。"""
        return await self._basic_info("users", openid, NOT_A_FRIEND)

    async def name_friend(self, openid: str) -> str:
        """只补昵称，好友关系由加删好友事件维护。"""
        info = await self.user_info(openid)
        if info is None:
            return "not a friend"
        username = (_UserInfo.model_validate(info).username or "").strip()
        if not username:
            return "no name"
        self.idmap.user_id(openid, username)
        return "named"

    async def name_friends(self) -> dict[str, int]:
        """逐个补查还没有昵称的好友。"""
        tally: dict[str, int] = {}
        for row in self.idmap.friends():
            if row["nickname"]:
                continue
            try:
                outcome = await self.name_friend(row["openid"])
            except Exception as e:
                outcome = "failed"
                logger.info(f"official bridge: friend name not read ({type(e).__name__})")
            tally[outcome] = tally.get(outcome, 0) + 1
        if tally:
            logger.info(f"official bridge: friend names checked: {tally}")
        return tally

    async def check_group(self, openid: str, clear: bool = True) -> str:
        """记录群名并返回 "named"，平台报告群不存在时立即清理并通知各插件，返回 "gone"，查询失败时抛出异常。
        `clear` 为 False 时只报告，不清理。"""
        info = await self.group_info(openid)
        if info is None:
            if clear:
                self.leave_group(openid)
            return "gone"
        if name := str(info.get("group_name") or "").strip():
            self.idmap.note_group(openid, name=name)
        return "named"

    def _forget_group(self, openid: str) -> int | None:
        """重进群时不沿用旧查询和回复上下文，在途的旧许可也不能解除新群的拒收标记。"""
        bot.outbox.tickets.forget(Chat("group", openid))
        self._members_read_at.pop(openid, None)
        return self.idmap.forget_group(openid)

    def leave_group(self, openid: str) -> None:
        """机器人已不在这个群：删掉它的记录，并像被移出时一样告诉各插件（它们各自清掉该群的数据）。"""
        gid = self._forget_group(openid)
        if gid is None:
            return
        logger.info(f"official bridge: group {gid} is gone: its records were removed")
        notice = GroupDecreaseNoticeEvent(time=int(time.time()), self_id=self.self_id, post_type="notice", notice_type="group_decrease",
                                          sub_type="kick_me", user_id=self.self_id, group_id=gid, operator_id=self.self_id)
        self.dispatch(notice, None)

    async def check_groups(self) -> dict[str, int]:
        """逐个查询各群：更新群名（群改名后跟着变），清掉已解散的群。节奏由 group_info 按平台的频率限制控制。
        清掉就找不回来，所以全部查完再清：一下子不见一大片多半是平台答错了，这时一个都不清，算查询失败。

        记着关了主动发言的群顺便再问一次：群主打开时我们可能正在重启，没收到那个事件。"""
        tally: dict[str, int] = {}
        asked, gone, unanswered = 0, [], 0
        for row in self.idmap.groups(active_only=False):
            if not row["active"]:  # 标成停用、还没清掉的群
                self.leave_group(row["openid"])
                tally["gone"] = tally.get("gone", 0) + 1
                continue
            asked += 1
            try:
                outcome = await self.check_group(row["openid"], clear=False)
            except Exception as e:
                outcome = "failed"
                logger.info(f"official bridge: group {row['gid']} info not read ({type(e).__name__})")
            if outcome == "gone":
                gone.append(row["openid"])
                continue
            tally[outcome] = tally.get(outcome, 0) + 1
            if unanswered < UNANSWERED_IN_A_ROW and not bot.switch.allows(chat := Chat("group", row["openid"])):
                unanswered = 0 if await bot.switch.ask(chat) is not None else unanswered + 1
        if doubtful := len(gone) > GONE_AT_ONCE and len(gone) * 4 > asked:
            logger.error(f"official bridge: {len(gone)} of {asked} groups reported as gone at once: "
                         "none removed, asked again at the next check")
        else:
            for openid in gone:
                self.leave_group(openid)
        if gone:
            outcome = "failed" if doubtful else "gone"
            tally[outcome] = tally.get(outcome, 0) + len(gone)
        self.idmap.set_meta("groups_checked_at", str(time.time()))
        logger.info(f"official bridge: groups checked: {tally}")
        return tally

    async def api_get_group_member_list(self, group_id: Any, no_cache: bool = False, **_: Any) -> list[dict]:
        gid = int(group_id)
        group_openid = self._chat(group_id=gid).id
        task = self._member_task(group_openid)  # 平台成员名单（开了权限才有）在后台读
        complete = False
        if no_cache and task is not None:
            # 要最新完整名单的调用方等这个群在排或在读的那一次：读到的人会补进记录。等的人被取消也不打断它；
            # 读失败就照旧用已经记下的。普通名单不等，这次用已经记下的。
            try:
                complete = await asyncio.shield(task)
            except Exception:
                complete = False
        if no_cache and self.members_authoritative and not (complete or time.time() - self._list_read_at(group_openid) < MEMBERS_REFRESH_EVERY):
            # 把名单当作权威的部署：最近没有一次完整读完这个群，就不回答（见过的人不等于群里的人）
            raise ActionFailed(status="failed", retcode=1403, msg="member list not read in full lately", wording="官方机器人的成员列表不完整")
        # 要最新完整名单（no_cache）的调用方拿它当谁已退群的证据（周检不读它，改问 present_numbers）：占位群号的群是见过的成员，
        # 真实群号的群是见过的成员加上名单表里该群的名单（没有名单就只是见过的成员）
        if no_cache and gid >= GROUP_BASE:
            return [self._member_info(gid, row) for row in self.idmap.members(group_openid)]
        if no_cache:
            return self._members_known(gid, group_openid)
        # 平台说已退群的人不再列出（榜单的“本群”、谁能上榜都按这份名单）。要最新完整名单的（no_cache）和群人数
        # 照旧算他们，两者口径一致。
        gone = self.idmap.departed_uids(group_openid)
        return [member for member in self._members_known(gid, group_openid) if member["user_id"] not in gone]
