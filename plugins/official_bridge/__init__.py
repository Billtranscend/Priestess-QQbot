"""不改写现有插件，让机器人跑在 QQ 官方机器人平台上。

官方机器人（`nonebot.adapters.qq`，AppID + AppSecret，不用登录 QQ 客户端，也就不会被风控）用的是
另一套 API，看到的是 OpenID 而不是 QQ 号和群号。本插件给它套上一层 OneBot v11 外壳：每个官方事件
都转成对应的 OneBot 事件交给现有的处理函数，它们发出的每个 OneBot API 调用都通过官方 HTTP API 执行
（见 bridge.py）。编号来自编号映射表（idmap.py）。

bot.py 总是加载本插件。各文件分工：

- 本文件：接收官方事件，把桥接机器人登记进 `get_bots()`，定时读成员名单，`/群检查`（群名、清除已解散的群）
- bridge.py：OneBot v11 外壳本身，一头转事件，一头转 API 调用
- idmap.py：OpenID 与编号的对应、群的关联、保存的成员名单
- relay.py：通过官方机器人为其他 OneBot v11 程序（nonebot-bison）服务
- connection.py：发往平台接口的请求复用连接
- identity.py：官方机器人认识谁
- state.py：以上各文件共用的东西

运行方式：

- 官方机器人连上后，桥接机器人登记进 `get_bots()`：定时推送由它发出。其他 OneBot v11 程序（nonebot-bison）
  由桥接去连接（OFFICIAL_BRIDGE_ONEBOT_CLIENTS），见 relay.py。
- 要最新完整名单（no_cache）时这样回答：群列表不计还没见过任何成员的占位群；成员名单在占位群号的群里是
  见过的成员，在真实群号的群里是见过的成员加上名单表里该群的名单（没有就只是见过的成员）。每周森空岛检查不读
  这些名单，改问 present_numbers() 和 last_present()（见下）。
- 名单表（`roster`）里是一些群早先保存的完整成员名单，不再更新：这些群的成员名单（排行榜、周报）是见过的成员
  加上这份名单。名单上的人在 present_numbers() 里算在场，除非已认出、并在那个群有退群标记。
- 合并转发卡片（多页的回复）没有对应物：各页依次发送，每条消息最多带一张图。设置了
  OFFICIAL_BRIDGE_FORWARD_STITCH_HEIGHT 时，只含图片的卡片改为拼成不超过该像素高度的长图
  （默认关闭）。
- 占位编号不会重复分配：映射表用过之后不见了或是空的，机器人不启动，要先从备份恢复（见 idmap.py）。
- 回复只挂在被回复成员自己的消息上（作为“被动”消息）；平台不会替插件 @ 这位成员，
  插件写的 @ 照样发。推送不挂在任何消息上。

配置（.env）：QQ_BOTS 供适配器使用，另有可选的 OFFICIAL_BRIDGE_SELF_ID（默认为 AppID）、
OFFICIAL_BRIDGE_MENTION_MARKUP、OFFICIAL_BRIDGE_MEMBERS_AUTHORITATIVE、
OFFICIAL_BRIDGE_ONEBOT_CLIENTS（[{"url": "ws://...", "access_token": "..."}]）、
OFFICIAL_BRIDGE_FORWARD_STITCH_HEIGHT。
"""

from __future__ import annotations

import asyncio
import calendar
import time
from collections import deque

from nonebot import get_bots, logger, on_command
from nonebot.adapters import Bot as AnyBot
from nonebot.adapters.qq import Adapter as QQAdapter
from nonebot.adapters.qq import Bot as QQBot
from nonebot.adapters.qq import event as qe
from nonebot.adapters.qq.models import Dispatch, InvalidSession, Payload, ShardUrlGetReturn
from nonebot.drivers import WebSocket
from nonebot.exception import MatcherException, WebSocketClosed
from nonebot.permission import SUPERUSER
from nonebot.plugin import PluginMetadata
from pydantic import ValidationError

from .bridge import BOT_STATE_ASKED, Bridge, remember_author
from .connection import keep_connections
from .relay import wire
from .schemas.group_events import GROUP_CHANGES, GroupChange, ProactiveChange, ScopeChange
from .state import background, bridges, online, config, driver, idmap, relay, strict
from .state import block_user, blocked_users  # noqa: F401  （plugins/skland_bind_sign、skland_health 会用）
from .identity import recognised  # noqa: F401  （plugins/skland_away 会用）

__plugin_meta__ = PluginMetadata(
    name="Official bot bridge",
    description="不改写现有插件，让机器人跑在 QQ 官方机器人平台上。",
    usage="/群检查",
)

GROUP_CHECK_START = "开始检查 {count} 个群。"


def present_numbers() -> set[str]:
    """还能证明在场的人现在的编号（字符串）：各活跃群里见过、没标退群的成员，名单表上没按认出的身份标退群的号，
    机器人的好友（见 idmap.present_numbers）。plugins/skland_health 按它判断谁可能已经离开。不联网、不写库。"""
    return idmap.present_numbers()


def last_present(numbers: list[str]) -> dict[str, float]:
    """这些编号最后一次能证明在场的时间（见 idmap.last_present）：plugins/skland_away 计时和删之前复查用。"""
    return idmap.last_present(numbers)


def namesakes(numbers: list[str]) -> dict[str, set[str]]:
    """每个编号 -> 它用过的昵称和群名片：plugins/skland_health 的 /封禁 按名字找号时用。"""
    return {number: idmap.names_of(int(number)) for number in numbers if number.isdigit()}


def numbers_named(name: str) -> set[str]:
    """昵称或群名片正好是 name 的编号（字符串）。"""
    return {str(uid) for uid in idmap.numbers_named(name.strip())}


def unprompted_groups() -> set[int]:
    """没拒收过主动消息的活跃群的群号（开着主动发言，或还没主动发过言）：发公告时只发这些群。不联网、不写库。"""
    return {row["gid"] for row in idmap.groups() if not row["muted_at"]}


async def takes_unprompted(group_id: int, fresh: float = BOT_STATE_ASKED) -> bool | None:
    """这个群现在让不让机器人主动发言，查不到是 None。给插件用的：成员发指令时看一眼开关。

    同一个群 fresh 秒内只问一次平台；默认很短，群主刚打开，再发一次指令就认得出来。
    """
    bridge = next((b for qq_id, b in bridges.items() if qq_id in online), None)
    if bridge is None:
        return None
    try:
        return await bridge.takes_unprompted(bridge._group(group_id), fresh)
    except MatcherException:
        raise
    except Exception as e:
        logger.warning(f"official bridge: whether a group takes unprompted messages is unknown ({type(e).__name__})")
        return None


def bridge_for(bot: QQBot) -> Bridge:
    bridge = bridges.get(bot.self_id)
    if bridge is None:
        bridge = bridges[bot.self_id] = Bridge(
            driver, idmap, bot, config.official_bridge_self_id or bot.self_id,
            mention_markup=config.official_bridge_mention_markup,
            members_authoritative=config.official_bridge_members_authoritative,
        )
    bridge.qq = bot
    bridge.stitch_height = config.official_bridge_forward_stitch_height
    return bridge

@driver.on_bot_connect
async def _official_connected(bot: AnyBot) -> None:
    if not isinstance(bot, QQBot):
        return
    await keep_connections(bot.adapter)
    bridge = bridge_for(bot)
    logger.info(f"official bridge: {bot.self_id} connected, serving as OneBot {bridge.bot.self_id}")
    # 这里没有任何代码是针对官方适配器的 bot 写的，取“那个”机器人的代码（get_bot()、不限类型的
    # 连接钩子）也不能拿到它：只登记桥接机器人。
    if driver._bots.get(bot.self_id) is bot:
        del driver._bots[bot.self_id]
    online.add(bot.self_id)
    if bridge.bot.self_id not in get_bots():
        bridge.adapter.bot_connect(bridge.bot)  # 登记进 get_bots()：定时推送经它发出
    _start_relay()


@driver.on_bot_disconnect
async def _official_disconnected(bot: AnyBot) -> None:
    if not isinstance(bot, QQBot):
        return
    online.discard(bot.self_id)
    bridge = bridges.get(bot.self_id)
    if bridge is not None:
        _unlist(bridge)


def _unlist(bridge: Bridge) -> None:
    if bridge.bot.self_id not in bridge.adapter.bots:
        return
    # 桥接机器人以 AppID 为号时，它登记的键正是驱动器为官方机器人清除的那个键；无论哪种情况，
    # 都把它从列表中移除并运行它的断开连接钩子。
    bridge.adapter.bots.pop(bridge.bot.self_id, None)
    if get_bots().get(bridge.bot.self_id) not in (None, bridge.bot):
        return
    driver._bot_disconnect(bridge.bot)


def _start_relay() -> None:
    """其他 OneBot 程序（Bison）由已登记的桥接机器人服务。"""
    listed = any(get_bots().get(b.bot.self_id) is b.bot for b in bridges.values())
    if listed and relay.clients and not relay.active:
        logger.info("official bridge relay: connecting the other OneBot programs to the official bot")
        relay.start()


@driver.on_shutdown
async def _close() -> None:
    relay.stop()
    idmap.close()

# ---------------------------------------------------------------- 接收官方事件


async def _on_official_event(bot: QQBot, event: qe.Event) -> None:
    bridge = bridge_for(bot)
    if isinstance(event, qe.QQMessageEvent) and not bridge.first_sight(event.id):
        return
    if isinstance(event, qe.GroupAddRobotEvent):
        background.add(task := asyncio.create_task(_name_new_group(bridge, event.group_openid)))
        task.add_done_callback(background.discard)
    if isinstance(event, qe.FriendAddEvent):
        background.add(task := asyncio.create_task(_name_new_friend(bridge, event.openid)))
        task.add_done_callback(background.discard)
    converted = bridge.convert(event)
    if converted is None:
        logger.debug(f"official bridge: {type(event).__name__} has no OneBot counterpart")
        return
    ob_event, inbound = converted
    if str(getattr(ob_event, "user_id", "")) in blocked_users():
        return  # 封禁的成员：消息、按钮、通知都不交给插件
    if relay.connected:
        relay.forward(wire(ob_event), ob_event)
    bridge.dispatch(ob_event, inbound)


GROUP_CHECK_UTC = (16, 0)  # 每天北京时间 0:00 检查各群，赶在夜里的签到之前
GROUP_CHECK_EVERY = 20 * 3600  # 启动时上次检查已过去这么久、且离例行检查还远时，先补查一次
GROUP_CHECK_SOON = 6 * 3600  # 离下一次例行检查不到这么久时不补查，等那一次


async def _name_new_group(bridge: Bridge, group_openid: str) -> None:
    """新进的群马上取一次群名（Bison 等列出的群就有名字），不等每天的检查。"""
    await asyncio.sleep(5)
    try:
        await bridge.check_group(group_openid)
    except Exception as e:
        logger.info(f"official bridge: new group's name not read ({type(e).__name__})")


async def _name_new_friend(bridge: Bridge, openid: str) -> None:
    """加好友事件没有昵称，后台补查以免耽误欢迎消息。"""
    try:
        await bridge.name_friend(openid)
    except Exception as e:
        logger.info(f"official bridge: new friend's name not read ({type(e).__name__})")


def _until_group_check() -> float:
    """距下一次例行检查（每天 GROUP_CHECK_UTC）的秒数。"""
    now = time.gmtime()
    wait = calendar.timegm((now.tm_year, now.tm_mon, now.tm_mday, *GROUP_CHECK_UTC, 0)) - time.time()
    return wait if wait > 0 else wait + 24 * 3600


def _first_group_check_in() -> float:
    """启动后第一次查群前等的秒数：上次检查太久以前、离例行检查又还远的，2 分钟后先补查一次。"""
    until = _until_group_check()
    overdue = time.time() - float(idmap.meta("groups_checked_at") or 0) > GROUP_CHECK_EVERY
    return 120 if overdue and until > GROUP_CHECK_SOON else until


async def _check_groups_daily() -> None:
    """每天更新群名、清除已解散的群，再补查缺少的好友昵称。"""
    await asyncio.sleep(_first_group_check_in())
    while True:
        for bridge in list(bridges.values()):
            try:
                await bridge.check_groups()
            except Exception:
                logger.opt(exception=True).warning("official bridge: daily group check failed")
            try:
                await bridge.name_friends()
            except Exception as e:
                logger.warning(f"official bridge: daily friend name check failed ({type(e).__name__})")
        await asyncio.sleep(_until_group_check())


@driver.on_startup
async def _check_configured() -> None:
    if not getattr(driver.config, "qq_bots", None):  # 适配器这时什么都不说
        logger.warning("official bridge: QQ_BOTS is not set, there is no bot to connect")


@driver.on_startup
async def _start_group_checks() -> None:
    background.add(task := asyncio.create_task(_check_groups_daily()))
    task.add_done_callback(background.discard)


MEMBER_LISTS_FIRST = 300.0  # 启动后多久看第一轮该读的成员名单
MEMBER_LISTS_EVERY = 3600.0  # 之后每隔多久看一轮（没权限时不查表、不发请求）


async def _read_member_lists() -> None:
    """平台开放成员名单以后，每个活跃群一天至少完整读一次（见 Bridge.read_due_lists）。"""
    wait = MEMBER_LISTS_FIRST
    while True:
        await asyncio.sleep(wait)
        wait = MEMBER_LISTS_EVERY
        for qq_id, bridge in list(bridges.items()):
            if qq_id not in online:
                continue
            try:
                await bridge.read_due_lists()
            except Exception as e:  # 不带调用栈：变量里有 OpenID
                logger.warning(f"official bridge: member lists not read this round ({type(e).__name__})")


@driver.on_startup
async def _start_member_lists() -> None:
    background.add(task := asyncio.create_task(_read_member_lists()))
    task.add_done_callback(background.discard)


def _group_changed(bot: QQBot, event: GroupChange) -> None:
    if not isinstance(event, (ProactiveChange, ScopeChange)):
        logger.debug(f"official bridge: {type(event).__name__} ignored")
        return
    bridge = bridge_for(bot)
    # group_id 会分配编号，迟到的设置事件不能把已清理的群加回来。
    row = bridge.idmap.group_by_openid(event.group_openid)
    if row is None:
        logger.debug(f"official bridge: {type(event).__name__} for an unknown group ignored")
        return
    if isinstance(event, ProactiveChange):
        bridge.proactive_changed(row, event.allow_proactive_msg)
    else:
        gid = row["gid"]
        old, new = event.previous_recv_msg_setting, event.recv_msg_setting
        logger.info(f"official bridge: group {gid} receive scope {old} -> {new} (event)")


async def _handle_event(self: QQBot, event: qe.Event | GroupChange | None) -> None:
    if event is None:
        return  # 适配器无条件派发解析结果，包括校验未通过的事件
    try:
        if isinstance(event, GroupChange):
            _group_changed(self, event)
        else:
            await _on_official_event(self, event)
    except Exception as e:
        # 调用栈和异常文字都可能带有 OpenID。
        logger.error(f"official bridge: {type(event).__name__} not handled ({type(e).__name__})")


# 这里没有插件是针对官方适配器写的：它的所有事件都经过桥接。
QQBot.handle_event = _handle_event  # type: ignore[method-assign]

GATEWAY_RETRY = 30.0  # 秒：两次问网关地址、两次重新鉴权之间至少隔这么久（每天能开的会话有限）
GATEWAY_SILENCE = 180.0  # 秒：心跳约 41 秒一次，每次都有应答；这么久什么都没收到，连接其实已经断了
SESSION_LOST = (4006, 4007)  # 平台的关闭码：旧会话不能恢复，只能重新鉴权

EARLY_EVENTS = 100  # 条：赶在 READY 前面到的事件最多留这么多

_shard_url_get = QQBot.shard_url_get
_receive_payload, _authenticate = QQAdapter.receive_payload, QQAdapter._authenticate
_identify_at: dict[str, float] = {}  # AppID -> 最近一次获准重新鉴权的时刻
_early: dict[str, deque[Dispatch]] = {}  # AppID -> 赶在 READY 前面到的事件


async def _gateway(self: QQBot) -> ShardUrlGetReturn:
    """适配器只在启动时问一次网关地址，问不到就一直离线；会话次数剩 0 时又照样去连。所以在这里等到能连为止。"""
    while True:
        wait = GATEWAY_RETRY
        try:
            found = await _shard_url_get(self)
        except Exception as e:
            logger.error(f"official bridge: gateway address not read ({type(e).__name__}); next try in {wait:.0f}s")
        else:
            limit = found.session_start_limit
            if limit.remaining > 0:
                return found
            wait = max(wait, limit.reset_after / 1000)  # 平台给的是毫秒
            logger.error(f"official bridge: no session starts left today; next try in {wait:.0f}s")
        await asyncio.sleep(wait)


async def _pace_identify(bot: QQBot) -> None:
    """马上又要重新鉴权时先等够间隔；适配器自己 3 秒就重来，会把当天的会话次数用光。隔得够久的不等。"""
    now = time.monotonic()
    at = max(now, _identify_at.get(bot.self_id, now - GATEWAY_RETRY) + GATEWAY_RETRY)
    _identify_at[bot.self_id] = at
    await asyncio.sleep(at - now)


async def _receive(self: QQAdapter, bot: QQBot, ws: WebSocket) -> Payload:
    """适配器不管的三种情形：连接还开着却再也收不到东西；旧会话已作废，它仍一直拿来恢复；
    鉴权时群消息赶在 READY 前面到，它当成鉴权失败，断开重来，那条消息也没了：这样的先留着。"""
    while True:
        try:
            payload = await asyncio.wait_for(_receive_payload(self, bot, ws), GATEWAY_SILENCE)
        except WebSocketClosed as e:
            if e.code in SESSION_LOST:
                bot.reset()
            if not bot.ready:
                await _pace_identify(bot)
            raise
        if isinstance(payload, InvalidSession):
            await _pace_identify(bot)
        if bot.ready or not isinstance(payload, Dispatch) or payload.type == "READY":
            return payload
        _early.setdefault(bot.self_id, deque(maxlen=EARLY_EVENTS)).append(payload)


async def _log_in(self: QQAdapter, bot: QQBot, ws: WebSocket, shard: tuple[int, int]) -> bool | None:
    """鉴权成功后，马上照常处理留着的那些事件；没成功就接着留到下一次。"""
    if done := await _authenticate(self, bot, ws, shard):
        for payload in _early.pop(bot.self_id, ()):
            logger.info(f"official bridge: {payload.type} came before READY, handled now")
            self.dispatch_event(bot, payload)
    return done


QQBot.shard_url_get = _gateway  # type: ignore[method-assign]
QQAdapter.receive_payload = _receive  # type: ignore[method-assign]
QQAdapter._authenticate = _log_in  # type: ignore[method-assign]

_payload_to_event = QQAdapter.payload_to_event
_dispatch_repr = Dispatch.__repr__


def _safe_dispatch_repr(payload: Dispatch) -> str:
    # 适配器的 WebSocket 和 Webhook 都在 payload_to_event 之前用 repr 写 TRACE。
    if payload.type in GROUP_CHANGES:
        return f"Dispatch(type={payload.type!r})"
    return _dispatch_repr(payload)


def _keep_author_extras(payload: Dispatch) -> qe.Event | GroupChange | None:
    data = getattr(payload, "data", None)
    if model := GROUP_CHANGES.get(payload.type):
        if isinstance(data, dict):
            try:
                return model.model_validate(data)
            except ValidationError:
                pass
        if model in (ProactiveChange, ScopeChange):
            logger.info(f"official bridge: {payload.type} not understood; ignored")
        return None
    if isinstance(data, dict) and isinstance(data.get("author"), dict) and data.get("id"):
        remember_author(str(data["id"]), data)
        if payload.type == "GROUP_AT_MESSAGE_CREATE" and isinstance(data.get("mentions"), list):
            # 适配器要求单人 @ 同时有 id 和 member_openid，缺一项会丢掉整条消息。
            mentions = [
                item if item.get("scope") == "all" else {"id": item["member_openid"], **item}
                for item in data["mentions"]
                if isinstance(item, dict) and (item.get("scope") == "all" or item.get("member_openid"))
            ]
            payload = payload.model_copy(update={"data": {**data, "mentions": mentions}})
    if isinstance(data, dict):
        # 适配器要求、桥接用不着的几项：平台不给时补上，否则整条消息会被丢弃。
        for part, key, blank in (
            (data.get("author"), "bot", False), (data.get("message_scene"), "source", ""),
            *((item, "content_type", "") for item in data.get("attachments") or []),
        ):
            if isinstance(part, dict) and part.get(key) is None:
                part[key] = blank
    return _payload_to_event(payload)


Dispatch.__repr__ = _safe_dispatch_repr  # type: ignore[method-assign]
QQAdapter.payload_to_event = staticmethod(_keep_author_extras)  # type: ignore[method-assign]


def avatar_url(bot: AnyBot, user_id: int) -> str | None:
    """经桥接的成员在官方平台上的头像地址；不是经桥接来的则为 None。给插件用的：成员多半只有占位编号，按 QQ 号取到的是空白头像。"""
    bridge = next((b for b in bridges.values() if b.bot is bot), None)
    openid = idmap.user_openid(user_id) if bridge is not None else None
    return f"https://q.qlogo.cn/qqapp/{bridge.qq.bot_info.id}/{openid}/640" if openid else None


# ---------------------------------------------------------------- /群检查

group_check = on_command("群检查", rule=strict, permission=SUPERUSER, priority=5, block=True)
CHECK_WORDS = {"named": "取到群名", "gone": "已解散或机器人已不在，已清除", "failed": "查询失败（下次再查）"}


def adopt_group(group_id: int) -> bool:
    """让官方机器人以该群现在使用的群号为它服务。

    给插件用的：插件从已加载的模块里找到这个函数，不直接导入桥接。
    桥接不认识该群时返回 False。
    """
    openid = idmap.group_openid(group_id)
    if openid is None:
        return False
    if not idmap.group(group_id)["linked"]:
        idmap.link_group(openid, int(group_id))
    return True


@group_check.handle()
async def _group_check() -> None:
    """立刻查一遍各群（平时每天北京时间 0:00 自动查）：更新群名，清除已解散的群。"""
    if not bridges:
        await group_check.finish("官方机器人还没连上。")
    await group_check.send(GROUP_CHECK_START.format(count=len(idmap.groups(active_only=False))))
    tally: dict[str, int] = {}
    for bridge in list(bridges.values()):
        for outcome, count in (await bridge.check_groups()).items():
            tally[outcome] = tally.get(outcome, 0) + count
    await group_check.finish("检查完成：" + "，".join(f"{CHECK_WORDS.get(k, k)} {v} 个" for k, v in tally.items()))
