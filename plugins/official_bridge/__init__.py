"""还没搬到 priestess 的插件照旧说 OneBot：平台来的事换成 OneBot 事件交给它们，它们调用的 OneBot 接口由 priestess 办理。

平台（QQ 官方机器人）给的是 OpenID，不是 QQ 号和群号；这些插件要的编号来自编号映射表（idmap.py）。

bot.py 总是加载本插件。各文件分工：

- 本文件：把 priestess 的收和发接起来，把桥接机器人登记进 `get_bots()`，定时读成员名单
- bridge.py：OneBot v11 外壳本身，一头转事件，一头转 API 调用
- sending.py：插件发的 OneBot 消息换成 priestess 的说法
- idmap.py：OpenID 与编号的对应、群的关联、保存的成员名单；人和群本身按 OpenID 记在 priestess/qq/people.py
- state.py：以上各文件共用的东西

运行方式：

- 和平台连上后，桥接机器人登记进 `get_bots()`：定时推送由它发出。
- 要最新完整名单（no_cache）时这样回答：群列表不计还没见过任何成员的占位群；成员名单在占位群号的群里是
  见过的成员，在真实群号的群里是见过的成员加上名单表里该群的名单（没有就只是见过的成员）。
- 名单表（`roster`）里是一些群早先保存的完整成员名单，不再更新：这些群的成员名单（排行榜）是见过的成员
  加上这份名单。谁还在场不看它，只看平台说过的（priestess/qq/people.py 的 present）。
- 占位编号不会重复分配：映射表用过之后不见了或是空的，机器人不启动，要先从备份恢复（见 idmap.py）。

配置（.env）：QQ_BOTS 里写机器人的 AppID 和 AppSecret，另有可选的 OFFICIAL_BRIDGE_SELF_ID（默认为 AppID）、
OFFICIAL_BRIDGE_MEMBERS_AUTHORITATIVE。
"""

from __future__ import annotations

import asyncio

from nonebot import logger
from nonebot.adapters import Bot as AnyBot
from nonebot.plugin import PluginMetadata

from priestess import app, blocked, buttons
from priestess import bot as own
from priestess.qq.api import Chat, Platform
from priestess.qq.gateway import Gateway
from priestess.qq.inbox import Inbox
from priestess.qq.outbox import Outbox
from priestess.qq.switch import Switch

from .state import account, config, driver, idmap, onebot

__plugin_meta__ = PluginMetadata(
    name="Official bot bridge",
    description="还没搬到 priestess 的插件照旧说 OneBot，这里替它们和平台换说法。",
    usage="无指令。",
)


def unprompted_groups() -> set[int]:
    """没拒收过主动消息的群的群号（开着主动发言，或还没主动发过言）：发公告时只发这些群。不联网、不写库。"""
    allowed = idmap.open_groups()
    return {row["gid"] for row in idmap.groups() if row["openid"] in allowed}


async def takes_unprompted(group_id: int) -> bool | None:
    """这个群现在让不让机器人主动发言，查不到是 None。给插件用的：成员发指令时问一下平台。"""
    openid = idmap.group_openid(group_id)
    return await own.switch.ask(Chat("group", openid)) if onebot.adapter.bots and openid is not None else None


# ---------------------------------------------------------------- 和平台连着

def _set_up() -> None:
    """收和发各一份，全机器人共用：搬过去的插件直接用 priestess，没搬的经过桥接。"""
    own.platform, own.people = Platform(account.id, account.secret, base=config.qq_api_base), idmap.people
    own.switch = Switch(own.platform, own.people)
    own.outbox = Outbox(own.platform, own.switch)
    own.inbox = Inbox(own.people, own.switch, own.outbox.tickets, onebot.hand_on, blocked.is_blocked)
    blocked.openid_of = idmap.user_openid
    own.owners = _owners()
    if config.qq_bots:
        own.gateway = Gateway(own.platform, account.intents, own.inbox.arrived, _connected)
    else:
        logger.warning("official bridge: QQ_BOTS is not set, there is no bot to connect")


def _owners() -> frozenset[str]:
    """SUPERUSERS 里写的是号码。"""
    numbers = [int(number) for number in driver.config.superusers if number.isdigit()]
    known = frozenset(filter(None, map(idmap.user_openid, numbers)))
    if len(known) < len(numbers):
        logger.warning(f"official bridge: {len(numbers) - len(known)} of the SUPERUSERS never spoke to this bot")
    return known


def _connected(online: bool) -> None:
    """在 get_bots() 里登记或去掉桥接机器人：定时推送经它发出。"""
    if online:
        own.names = {*map(str, driver.config.nickname), own.gateway.name} - {""}
        logger.info(f"official bridge: connected, serving as OneBot {onebot.bot.self_id}")
        onebot.adapter.bot_connect(onebot.bot)
    elif onebot.adapter.bots:
        onebot.adapter.bot_disconnect(onebot.bot)


_set_up()


@driver.on_shutdown
async def _close() -> None:
    await buttons.recall_open_menus()
    await own.platform.close()
    idmap.close()


# ---------------------------------------------------------------- 每小时

MEMBER_LISTS_FIRST = 300.0  # 启动后多久看第一轮该读的成员名单
MEMBER_LISTS_EVERY = 3600.0  # 之后每隔多久看一轮（没权限时不查表、不发请求）


async def _read_member_lists() -> None:
    """平台开放成员名单以后，每个群一天至少完整读一次（见 Bridge.read_due_lists）。"""
    wait = MEMBER_LISTS_FIRST
    while True:
        await asyncio.sleep(wait)
        wait = MEMBER_LISTS_EVERY
        if not onebot.adapter.bots:  # 没连着
            continue
        try:
            await onebot.read_due_lists()
        except Exception as e:  # 不带调用栈：变量里有 OpenID
            logger.warning(f"official bridge: member lists not read this round ({type(e).__name__})")


@app.on_start
async def _start_member_lists() -> None:
    app.in_background(_read_member_lists(), "Reading the member lists")


def avatar_url(bot: AnyBot, user_id: int) -> str | None:
    """经桥接的成员在官方平台上的头像地址；不是经桥接来的则为 None。给插件用的：成员多半只有占位编号，按 QQ 号取到的是空白头像。"""
    openid = idmap.user_openid(user_id) if bot is onebot.bot else None
    return f"https://q.qlogo.cn/qqapp/{own.platform.app_id}/{openid}/640" if openid else None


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
