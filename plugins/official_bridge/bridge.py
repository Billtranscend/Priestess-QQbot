"""桥接本体：入口（priestess/qq/inbox.py）交来的事换成 OneBot v11 的事件，交给还没搬到 priestess 的插件；它们调用的 OneBot 接口则反过来。

`BridgeBot` 是一个真正的 `onebot.v11.Bot`，所以为 OneBot 机器人写的处理函数、权限和辅助函数都照常
工作。它的适配器并不和 OneBot 实现通信：每个 OneBot API 都由 priestess 向平台办理，或查编号映射表来应答。
"""

from __future__ import annotations

import asyncio
import contextvars
import sqlite3
import time
from collections import OrderedDict
from datetime import datetime
from typing import Any

from nonebot import logger
from nonebot.adapters import Adapter as BaseAdapter
from nonebot.adapters.onebot.v11 import Bot as OneBot
from nonebot.adapters.onebot.v11 import Message, MessageEvent, MessageSegment
from nonebot.adapters.onebot.v11.event import (
    FriendAddNoticeEvent,
    GroupDecreaseNoticeEvent,
    GroupIncreaseNoticeEvent,
    GroupMessageEvent,
    PrivateMessageEvent,
    Reply,
    Sender,
)
from nonebot.adapters.onebot.v11.exception import ActionFailed
from nonebot.drivers import Driver
from nonebot.exception import MatcherException

from priestess import answers, bot, commands
from priestess.qq.api import Chat, Refused
from priestess.qq.events import Befriended, Event, File, Invited, MemberMoved, Person, Removed
from priestess.qq.events import Message as Said
from priestess.qq.outbox import NO_UNPROMPTED, NotSent, Sent

from . import sending
from .idmap import GROUP_BASE, SELF, USER_BASE, IdMap

MEMBERS_NOT_GRANTED = 11253  # 成员名单权限是逐个机器人单独开通的
MEMBER_PAGES = 400  # 平台成员名单最多读这么多页（每页 30 人）；到了上限还没读完的，不算读完
MEMBER_PAGE_PACE = 1.1  # 读成员名单时任意两次请求（不分哪个群）至少隔这么多秒（文档写这个接口 60 QPM）
MEMBERS_REFRESH_EVERY = 6 * 3600  # 一个群的平台成员名单最多隔这么多秒读一次
MEMBERS_RETRY_AFTER = 30 * 60  # 读失败（不是没有权限）的群，隔这么久就可以再读，不必等满 MEMBERS_REFRESH_EVERY
MEMBERS_BACKOFF = 60.0  # 平台说请求太频繁（429）时，全机器人暂停读名单的秒数；连续再遇到就翻倍
MEMBERS_BACKOFF_MAX = 600.0
MEMBERS_DAILY_AFTER = 15 * 3600  # 距上次读完这么久的群，每小时那一轮就再读：留出轮询和一次失败后等 6 小时，一天至少一次
MEMBER_IDS_SEEN = "member_ids_seen"  # meta：平台名单上出现过在那个群发过言的人（名单和事件用的是同一套编号）
KINDS = {"picture": "image", "voice": "record", "video": "video", "file": "file"}  # 我们的叫法 → OneBot 的消息段


class BridgeBot(OneBot):
    """另一端是官方 API 的 OneBot v11 机器人。"""


class Ledger:
    """OneBot 的消息编号是整数：收到的、发出的各发一个。发出的记着平台那边是哪几条，撤回时用。"""

    kept = 20000

    def __init__(self) -> None:
        self._last = int(time.time() * 10) % 10**9  # 重启以后不从头数：手里还拿着旧编号的，不会指到新消息上
        self._sent: OrderedDict[int, tuple[Chat, list[str]]] = OrderedDict()

    def number(self) -> int:
        self._last = self._last % (2**31 - 2) + 1
        return self._last

    def sent(self, chat: Chat, ids: list[str]) -> int:
        self._sent[number := self.number()] = chat, ids
        if len(self._sent) > self.kept:
            self._sent.popitem(last=False)
        return number

    def of(self, number: int) -> tuple[Chat, list[str]] | None:
        return self._sent.get(number)


def _file_segment(file: File) -> MessageSegment:
    """大图片也会以群文件的样子到达，插件靠文件名区分。"""
    known = {"file": file.url, "url": file.url, "file_size": str(file.size or "")}
    if file.kind == "file":
        known |= {"file": file.name or file.url, "name": file.name, "file_id": file.url}
    return MessageSegment(KINDS[file.kind], known)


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


class Bridge:
    def __init__(self, driver: Driver, idmap: IdMap, self_id: str, *, members_authoritative: bool = False) -> None:
        self.idmap = idmap
        self.adapter = BridgeAdapter(driver, self)
        self.bot = BridgeBot(self.adapter, self_id)
        self.self_id = int(self_id)
        self.members_authoritative = members_authoritative
        self.ledger = Ledger()
        self._members_denied_until = 0.0
        self._members_read_at: dict[str, float] = {}  # 群 OpenID -> 上次排上读它的成员名单的时间
        self._members_lock = asyncio.Lock()  # 一次只读一个群的成员名单
        self._members_next_at = 0.0  # time.monotonic() 到这个时刻之前不发成员名单相关的请求（全机器人共用）
        self._members_backoff = 0.0  # 上一次 429 之后的暂停秒数；成功一次就归零
        self._member_tasks: dict[str, asyncio.Task] = {}  # 群 OpenID -> 正在排队或在读的那一次（每群最多一个）
        # 正在读成员名单的群 -> 每次读一组（读期间发言、进群的人，读期间发言、进群、退群的人，读期间进群、退群的人）
        self._reading: dict[str, list[tuple[set[str], set[str], set[str]]]] = {}

    # ------------------------------------------------------------------ 接收

    def hand_on(self, event: Event) -> asyncio.Task[None] | None:
        """入口交来的一件事：换成 OneBot 的样子，交给还没搬的插件；搬过去的登记在 priestess，返回它们在办的任务。"""
        self._tell_list_readers(event)
        if isinstance(event, Said) and answers.takes(event):
            return None  # 正等着他回答的那句话
        converted, moved = self.convert(event), None
        if isinstance(event, Said):
            commands.tidy(event)  # 由 NoneBot 的主循环去问归谁（priestess/under_nonebot.py）
        else:
            moved = commands.dispatch(event)
        if converted is not None:
            self.dispatch(converted, event)
        return moved

    def convert(self, event: Event) -> Any:
        """这件事在 OneBot 里的样子；它没有的是 None。"""
        common = {"time": int(time.time()), "self_id": self.self_id, "post_type": "notice"}
        match event:
            case Said():
                return self._message_event(event)
            case Invited(ticket, by):
                return GroupIncreaseNoticeEvent(
                    **common, notice_type="group_increase", sub_type="invite", user_id=self.self_id,
                    group_id=self.idmap.group_id(ticket.chat.id), operator_id=self.idmap.user_id(by) if by else 0)
            case Removed(chat):
                return GroupDecreaseNoticeEvent(
                    **common, notice_type="group_decrease", sub_type="kick_me", user_id=self.self_id,
                    group_id=self.idmap.group_id(chat.id), operator_id=self.self_id)
            case Befriended(ticket):
                return FriendAddNoticeEvent(**common, notice_type="friend_add", user_id=self.idmap.user_id(ticket.chat.id))
        return None

    def _message_event(self, said: Said) -> MessageEvent:
        who, uid, number = said.sender, self.idmap.user_id(said.sender.id), self.ledger.number()
        sending.hear(number, said)
        message = self._message(said)
        fields: dict[str, Any] = {
            "time": said.sent_at, "self_id": self.self_id, "post_type": "message", "user_id": uid, "message_id": number,
            "message": message, "raw_message": str(message), "font": 0, "reply": self._reply(said),
        }
        if said.in_group:
            sender = {"user_id": uid, "nickname": who.name or who.card or str(uid), "card": who.card, "role": who.role, "bot": who.bot}
            event = GroupMessageEvent(**fields, message_type="group", sub_type="normal", sender=sender,
                                      group_id=self.idmap.group_id(said.chat.id))
            if said.quoted is not None and said.quoted.author is not None:  # 引用时最前面那个 @：直播间的插件要看他在回复谁
                event.original_message.insert(0, MessageSegment.at(self.idmap.user_id(said.quoted.author.id)))
            return event
        name = who.name or self.idmap.name_of(who.id) or str(uid)
        return PrivateMessageEvent(**fields, message_type="private", sub_type="friend", sender={"user_id": uid, "nickname": name})

    def _message(self, said: Said) -> Message:
        """正文和文件。按钮填进去的指令后面平台会带一个空格，在这里去掉，插件收到的就是指令本身。"""
        out = Message([MessageSegment.at(self.self_id)] if said.called else [])  # NoneBot 见到它才知道是在叫我
        out += [MessageSegment.at(self.idmap.user_id(part.id)) if isinstance(part, Person) else MessageSegment.text(part)
                for part in said.parts]
        if out and out[-1].type == "text":
            out[-1].data["text"] = out[-1].data["text"].rstrip()
        return out + [_file_segment(file) for file in said.files]

    def _reply(self, said: Said) -> Reply | None:
        """他引用的那条里的图和文件：平台没有给别的。"""
        if said.quoted is None:
            return None
        return Reply(time=said.sent_at, message_type="group" if said.in_group else "private", message_id=0, real_id=0,
                     sender=Sender(), message=Message(_file_segment(file) for file in said.quoted.files))

    def _tell_list_readers(self, event: Event) -> None:
        match event:
            case Said() if event.in_group:
                self._present(event.chat.id, event.sender.id)
            case Invited(ticket, by) if by:
                self._present(ticket.chat.id, by)
            case MemberMoved(chat, member, joined):
                self._present(chat.id, member, left=not joined, moved=True)
            case Removed(chat):
                self._members_read_at.pop(chat.id, None)  # 再被拉进来时是一个全新的群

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

    def dispatch(self, ob_event: Any, about: Event) -> asyncio.Task:
        """为转换后的事件运行 OneBot 处理函数；它们说的话就是在回答 about（能回复的才是）。"""
        context = contextvars.copy_context()
        if isinstance(about, (Said, Invited, Befriended)):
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

    def _noted(self, sent: Sent) -> dict:
        """发出去的消息在 OneBot 那边的编号，撤回时用。"""
        return {"message_id": self.ledger.sent(sent.chat, [posted.id for posted in sent.posted if posted.id])}

    async def api_send_msg(self, message: Any = None, message_type: str | None = None, group_id: Any = None, user_id: Any = None, **_: Any) -> dict:
        if message_type == "private" or (message_type is None and not group_id):
            return await self.api_send_private_msg(user_id=user_id, message=message)
        return await self.api_send_group_msg(group_id=group_id, message=message)

    async def api_send_group_msg(self, group_id: Any, message: Any, wait: bool = True, **_: Any) -> dict:
        return self._noted(await sending.send(self.idmap, self._chat(group_id=group_id), message, wait))

    async def api_send_private_msg(self, user_id: Any, message: Any, **_: Any) -> dict:
        return self._noted(await sending.send(self.idmap, self._chat(user_id=user_id), message))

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
        return self._noted(sent)

    async def api_send_hints(self, text: Any = "", commands: Any = None, user_id: Any = None, group_id: Any = None, **_: Any) -> dict:
        """不是 OneBot 调用：一条下面带指令、点一下即发送的私聊消息。插件通过 plugins/quick_buttons.py 请求。"""
        wanted = [str(command).strip() for command in commands or [] if str(command).strip()]
        if group_id or user_id is None or not wanted:
            raise ActionFailed(status="failed", retcode=1200, msg="suggested commands need a private chat and a command", wording="没有可发送的指令")
        words = str(text or "").strip() or "可以直接点下面的指令"
        return self._noted(await sending.send_hints(self._chat(user_id=user_id), words, wanted))

    async def api_delete_msg(self, message_id: Any, **_: Any) -> None:
        if (sent := self.ledger.of(int(message_id))) is None:
            raise ActionFailed(status="failed", retcode=1200, msg="message not found", wording="消息不存在")
        chat, ids = sent
        for one in ids:
            await bot.platform.recall(chat, one)

    async def api_get_group_at_all_remain(self, group_id: Any, **_: Any) -> dict:
        """今天在该群是否还能 @全体成员：每个群每天一次。身份不在这里查：不是管理员时平台会拒绝，那时不带 @全体 发出。"""
        left = 0 if bot.outbox.everyone_used(self._chat(group_id=group_id)) else 1
        return {"can_at_all": True, "remain_at_all_count_for_group": left, "remain_at_all_count_for_uin": left}

    # ------------------------------------------------------------------ OneBot API：查询

    async def api_get_login_info(self, **_: Any) -> dict:
        name = bot.gateway.name or next(iter(self.bot.config.nickname), "") or str(self.self_id)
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
        谁还在场（People.present 和 last_present，周检据此判断谁可能已经离开）；no_cache 名单和人数不看它。
        """
        async with self._members_lock:  # 一次只读一个群：频率限制是整个机器人共用的
            return await self._read_members(group_openid)

    async def _paced(self, path: str, params: dict | None = None) -> Any:
        """读成员名单的一次请求。全机器人共用一个节奏：任意两次之间至少隔 MEMBER_PAGE_PACE 秒（不分哪个群，
        失败了也算一次）。平台说太频繁（429）时，之后 MEMBERS_BACKOFF 秒谁都不发，连续再遇到就翻倍，
        最多 MEMBERS_BACKOFF_MAX 秒；成功一次就恢复。"""
        wait = self._members_next_at - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            answer = await bot.platform.call("GET", path, params=params)
        except Refused as e:
            if e.status == 429:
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
                page = await self._paced(f"/v2/groups/{group_openid}/members", {"cursor": cursor})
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
            return int((await bot.platform.info(Chat("group", group_openid))).get("group_member_num") or 0) or None
        except Exception as e:
            logger.info(f"official bridge: the member count of group {gid} not read ({type(e).__name__})")
            return None

    def _list_read_at(self, group_openid: str) -> float:
        """上次完整读完这个群的平台名单是什么时候（存在表里，重启不丢）；没读完过时为 0。"""
        return float(self.idmap.meta(f"members_read:{group_openid}") or 0)

    async def read_due_lists(self) -> int:
        """把该读的群的平台名单读一轮（__init__ 每小时叫一次），返回读完了几个群。

        谁还在场只看表：只潜水的人要靠名单才会被记成在场，漏了退群事件的人也要靠它才会被记成退群。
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
        # 要最新完整名单（no_cache）的调用方拿它当谁已退群的证据（周检不读它，问 People.present）：占位群号的群是见过的成员，
        # 真实群号的群是见过的成员加上名单表里该群的名单（没有名单就只是见过的成员）
        if no_cache and gid >= GROUP_BASE:
            return [self._member_info(gid, row) for row in self.idmap.members(group_openid)]
        if no_cache:
            return self._members_known(gid, group_openid)
        # 平台说已退群的人不再列出（榜单的“本群”、谁能上榜都按这份名单）。要最新完整名单的（no_cache）和群人数
        # 照旧算他们，两者口径一致。
        gone = self.idmap.departed_uids(group_openid)
        return [member for member in self._members_known(gid, group_openid) if member["user_id"] not in gone]
