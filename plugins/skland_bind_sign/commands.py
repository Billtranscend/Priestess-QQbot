"""/skl绑定、/skl添加账号 和 /skl解绑。

扫码和解绑的流程改自 nonebot-plugin-skland 的 commands/bind.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import sys
import time
from typing import Literal

from nonebot import logger, on_command, on_message
from nonebot.adapters.onebot.v11 import Bot, Message, MessageEvent
from nonebot_plugin_alconna import UniMessage
from nonebot_plugin_orm import async_scoped_session, get_session
from plugins.skland.db_handler import get_account_characters, get_accounts
from plugins.skland.errors import (
    AccountOperationInProgress, BindingStateChangedError, RequestException, SklandException,
)
from plugins.skland.model import SkUser
from plugins.skland.schemas.account import BANNED, DELETED, BindingAccountSnapshot, BoundRoleCardAccount, BoundRolesCard
from nonebot_plugin_user import UserSession
from nonebot_plugin_waiter.unimsg import prompt_until

from plugins import skland_ark_gacha as ark_gacha
from plugins import skland_auto_gacha as auto_gacha
from plugins.shared import blocked_skland
from plugins.skland.api import SklandLoginAPI
from plugins.skland.replies import BUSY, NOT_BOUND, drawn, reason
from plugins.skland.services.accounts import managing, nothing_usable, roles_card
from plugins.skland.services.binding import Login, login_by_scan, rows_of, save_login, unbind
from plugins.strict_command import alone

from . import reports
from .chat import Chat
from .followups import after_binding
from .qrcode_card import fetch_user_avatar, render_qrcode_card

Kind = Literal["first", "renew", "add"]  # 第一个账号，自己已有的账号重新扫码，再加一个账号

SCAN_SECONDS, SCAN_EVERY = 100, 2  # 二维码约两分钟过期，平台也只让撤两分钟内的消息
SCAN_LATE = "二维码超时，请重新获取并扫码"
BIND_FAILED = "绑定失败，错误信息：{}"
ALREADY_BOUND = "你已经绑定过森空岛了，不用再扫码。角色有变化发 /skl角色更新；想再绑定一个森空岛账号发 /skl添加账号；想解绑发 /skl解绑"
BIND_FIRST = "你还没有绑定过森空岛账号，请先发 /skl绑定 绑定第一个账号；/skl添加账号 是已经绑定之后再加一个账号用的"
BOUND_ELSEWHERE = "这个森空岛账号已经绑定在另一个 QQ 上，没有为你绑定。二维码只能由发指令的本人用自己的森空岛扫；如果那是你的另一个 QQ，请先在那个 QQ 上发 /skl解绑"
OTHER_ACCOUNT = "扫码的森空岛账号和你已绑定的不是同一个，绑定没有改动。续期请用原来的账号扫码；想再绑定一个账号请发 /skl添加账号"
NO_ROLES = "这个森空岛账号下没有可绑定的明日方舟或终末地角色，没有保存"
INCOMPLETE_ROLES = "森空岛这次没有返回完整的角色列表，我没有改动，请稍后再试"
NO_USABLE_ROLE = "这个森空岛账号下的角色都已{}，绑定没有成功"
BLOCKED_ACCOUNT = "这个森空岛账号的通关记录和练度对不上，已被停用，不能再使用我的功能"
CHANGED = "绑定数据在这期间发生了变化，没有保存，请重新发送指令"

CONFIRM_ADDING = "请核对角色列表，回复「确认」保存账号，回复「取消」放弃（60 秒）"
CONFIRM_ONLY = "仅接受「确认」或「取消」，请重新回复"
CONFIRM_LATE = "确认超时，未保存账号"
CONFIRM_USED_UP = "确认次数已用尽，未保存账号"
ADDING_CANCELLED = "已取消绑定，未保存账号"
ADDING_NOT_DRAWN = "角色列表渲染失败，未保存账号"

BOUND = {
    "first": "绑定成功\n正在为你签到明日方舟和终末地、更新卫戍榜成绩（仅首次绑定，之后每天自动进行）",
    "add": "绑定成功\n已添加为你的另一个森空岛账号，正在为新账号签到、更新卫戍榜成绩。发 /skl角色 查看全部角色和序号，"
           "发 /skl切换终末地角色 序号 或 /skl切换方舟角色 序号 更换默认角色",
    "renew": "绑定成功\n登录凭证已更新，之前保存的抽卡记录都还在",
}
RENEWED_DROPPED = "绑定成功\n登录凭证已更新。已删除或封禁的角色和它们的记录已清除，其余抽卡记录都还在"
SYNC_NOTICE = "\n正在拉取你的终末地和明日方舟抽卡记录，完成后会在这里通知你；收到通知前请先不要查看或更新抽卡记录"

CHOOSE_ACCOUNT = "请回复账号序号，或回复「全部」「取消」（60 秒）"
NO_SUCH_ACCOUNT = "账号序号无效，请回复卡片中的账号序号、「全部」或「取消」"
CHOICE_LATE = "解绑选择超时，未做任何更改"
CHOICE_USED_UP = "账号序号输入次数已用尽，未做任何更改"
CONFIRM_UNBINDING = "确认解绑将删除所选账号的角色和抽卡记录，回复「确认」继续（30 秒）"
CONFIRM_UNBINDING_ALL = "确认解绑全部账号将删除所有角色和抽卡记录，回复「确认」继续（30 秒）"
UNBINDING_LATE = "解绑确认超时，未做任何更改"
UNBINDING_CANCELLED = "已取消解绑操作"
UNBINDING_NOT_DRAWN = "角色列表渲染失败，未做任何更改"
UNBOUND = "解绑成功"
ALL_UNBOUND = "解绑成功，已清除全部绑定数据"

bind_command = on_command("skl绑定", aliases={"森空岛绑定", "skd绑定", "skl扫码", "森空岛扫码", "skd扫码", "扫码绑定"},
                          rule=alone, priority=5, block=True)
add_command = on_command("skl添加账号", aliases={"森空岛添加账号", "skd添加账号"}, rule=alone, priority=5, block=True)
unbind_command = on_command("skl解绑", aliases={"森空岛解绑", "skd解绑"}, rule=alone, priority=5, block=True)


# ── 用凭据绑定：已关闭 ────────────────────────────────────────────

# 贴到聊天里的凭据等于完整的登录，只能扫码绑定。这些写法完全不回应。
TOKEN_COMMAND = re.compile(r"^\s*/\s*(?:(?:森空岛|skl|skd)\s*token\s*绑定|(?:skland|sk)\s+(?:-b|--bind|bind)(?=\s|$))", re.I)


async def _is_token_command(event: MessageEvent) -> bool:
    return TOKEN_COMMAND.match(event.get_plaintext()) is not None


token_binding = on_message(rule=_is_token_command, priority=0, block=True)


@token_binding.handle()
async def _() -> None:
    logger.info("Skland binding by token is closed; the message was ignored")


# ── 要不要发二维码 ────────────────────────────────────────────────

async def _gacha_login_expired(user: SkUser) -> bool:
    """查抽卡记录用的登录已失效。凡是不能确定的都算没过期。"""
    if not user.access_token:
        return False
    try:
        await SklandLoginAPI.get_grant_code(user.access_token, 1)
    except RequestException as e:
        return "过期" in str(e)
    except Exception as e:
        logger.info(f"Skland binding: gacha login check inconclusive ({type(e).__name__})")
    return False


async def _login_alive(user: SkUser) -> bool:
    """保存的登录是否仍然有效（森空岛要求时会续期）。未知算作有效：不会凭猜测发二维码。"""
    from plugins import skland_health  # 在本插件之后加载

    try:
        return (await skland_health.login(user))[0] not in (skland_health.EXPIRED, skland_health.DOUBTFUL)
    except Exception as e:
        logger.info(f"Skland binding: login check inconclusive ({type(e).__name__})")
        return True


async def _needs_renewal(owner_id: int) -> bool:
    """成员的哪个账号要重新扫码。"""
    due = False
    async with get_session() as session:
        for account in await get_accounts(owner_id, session):
            if not await _login_alive(account) or await _gacha_login_expired(account):
                due = True
        await session.commit()  # 保存续期后的凭证
    return due


@bind_command.handle()
async def _(bot: Bot, event: MessageEvent, user_session: UserSession, session: async_scoped_session) -> None:
    """第一个账号，或者登录过期了：扫码之后直接保存，不用确认。登录都还有效时不发二维码。"""
    owner_id = user_session.user_id
    bound = bool(await get_accounts(owner_id, session))
    if bound and not await _needs_renewal(owner_id):
        await bind_command.finish(ALREADY_BOUND, at_sender=True)
    await _bind(bot, event, user_session, session, adding=False)


@add_command.handle()
async def _(bot: Bot, event: MessageEvent, user_session: UserSession, session: async_scoped_session) -> None:
    """再加一个账号：保存之前角色列表必须先确认。还没绑定过的引导到 /skl绑定，免得搞混。"""
    if not await get_accounts(user_session.user_id, session):
        await add_command.finish(BIND_FIRST, at_sender=True)
    await _bind(bot, event, user_session, session, adding=True)


# ── 扫码 ───────────────────────────────────────────────────────

async def _bind(
    bot: Bot, event: MessageEvent, user_session: UserSession, session: async_scoped_session, *, adding: bool,
) -> None:
    owner_id, avatar = user_session.user_id, user_session.platform_user.avatar
    await session.rollback()  # 等扫码和回复期间不占数据库连接
    chat = Chat(bot, event, owner_id, adding=adding)
    try:
        with managing(owner_id):
            if (scan_code := await _scanned(chat, avatar)) is None:
                await chat.say(SCAN_LATE)
                return
            login, snapshot = await login_by_scan(scan_code)
            await _keep(chat, login, snapshot)
    except AccountOperationInProgress:
        await chat.say(BUSY)
    except SklandException as e:
        await chat.say(BIND_FAILED.format(reason(str(e))))


async def _scanned(chat: Chat, avatar: str | None) -> str | None:
    """发二维码，等到扫了为止；扫了或者过期了就撤回。没等到是 None。"""
    scan_id = await SklandLoginAPI.get_scan()
    picture = await fetch_user_avatar(avatar)
    image = await asyncio.to_thread(render_qrcode_card, f"hypergryph://scan_login?scanId={scan_id}", picture)
    message_id = await chat.send_qr(image)
    try:
        return await _wait_for_scan(scan_id)
    finally:
        await chat.recall(message_id)


async def _wait_for_scan(scan_id: str) -> str | None:
    end = time.monotonic() + SCAN_SECONDS
    while time.monotonic() < end:
        with contextlib.suppress(RequestException):  # 还没扫
            return await SklandLoginAPI.get_scan_status(scan_id)
        await asyncio.sleep(SCAN_EVERY)
    return None


# ── 能不能存，存了之后 ─────────────────────────────────────────────

def _no_usable_role(snapshot: BindingAccountSnapshot) -> str | None:
    """扫到的账号下一个可用的角色都没有时，回复成员的话（按森空岛给的原因）；有可用角色时是 None。"""
    if any(role.is_available for role in snapshot.roles):
        return None
    why = {role.unavailable_reason for role in snapshot.roles}
    if not why:
        return NO_ROLES
    return NO_USABLE_ROLE.format("被封禁" if why == {BANNED} else "删除" if why == {DELETED} else "被封禁或删除")


async def _judge(
    owner_id: int, login: Login, snapshot: BindingAccountSnapshot, adding: bool,
) -> tuple[Kind, str | None]:
    """（这次算哪一种，不能存的理由）。

    二维码可能发在群里，森空岛分不出是谁扫的：一个森空岛账号只能属于一个 QQ；为续期发的二维码只能由原来的账号扫。
    """
    async with get_session() as session:
        bound = bool(await get_accounts(owner_id, session))
        account = await session.scalar(rows_of(SkUser, login, owner_id))
        own = account is not None and account.owner_id == owner_id
        incomplete = own and nothing_usable(await get_account_characters(account.id, session), snapshot)
    kind: Kind = "renew" if own else "add" if bound else "first"
    if incomplete:
        return kind, INCOMPLETE_ROLES
    if (refusal := _no_usable_role(snapshot)) is not None:
        return kind, refusal
    if account is not None and not own:
        return kind, BOUND_ELSEWHERE
    return kind, OTHER_ACCOUNT if kind == "add" and not adding else None


def _is_blocked(login: Login) -> bool:
    try:
        return login.skland_user_id in blocked_skland()
    except Exception as e:  # 名单坏了不能拦下所有人的绑定；封禁的号还有桥接那份名单挡着
        logger.error(f"Skland binding: blocked Skland accounts unreadable ({type(e).__name__}); not checked")
        return False


async def _refuse_blocked(chat: Chat) -> None:
    """被封的森空岛账号：不保存，回一句，再把发指令的这个号也封上（之后机器人不再理他）。"""
    if (bridge := sys.modules.get("plugins.official_bridge")) is not None:
        with contextlib.suppress(OSError, ValueError, TypeError):  # 名单读不了、写不了：封不上他，该说的照说
            bridge.block_user(chat.event.get_user_id())
    logger.info("Skland binding: a blocked Skland account was refused")
    with contextlib.suppress(Exception):
        await chat.say(BLOCKED_ACCOUNT)


async def _keep(chat: Chat, login: Login, snapshot: BindingAccountSnapshot) -> None:
    kind, refusal = await _judge(chat.owner_id, login, snapshot, chat.adding)
    if refusal is not None:
        logger.info(f"Skland binding refused ({kind}): {refusal[:20]}")
        await chat.say(refusal)
    elif _is_blocked(login):
        await _refuse_blocked(chat)
    elif kind != "add" or await _confirmed(chat, snapshot):
        await _save(chat, login, snapshot, kind)


async def _confirmed(chat: Chat, snapshot: BindingAccountSnapshot) -> bool:
    card = await _card(chat.owner_id, mode="bind_confirmation", adding=snapshot)
    if (image := await drawn(card)) is None:
        await chat.say(ADDING_NOT_DRAWN)
        return False
    answer = await prompt_until(
        _with_card(chat.event, image, CONFIRM_ADDING), lambda message: _said(message) in ("确认", "取消"),
        timeout=60, retry=2, retry_prompt=CONFIRM_ONLY, timeout_prompt=CONFIRM_LATE, limited_prompt=CONFIRM_USED_UP)
    if answer is not None and _said(answer) == "取消":
        await chat.say(ADDING_CANCELLED)
    return answer is not None and _said(answer) == "确认"


async def _save(chat: Chat, login: Login, snapshot: BindingAccountSnapshot, kind: Kind) -> None:
    owner_id, event = chat.owner_id, chat.event
    _arm_report(chat, kind)  # 在排同步之前记下，才不会错过结果
    try:
        dropped = await save_login(owner_id, login, snapshot)
    except BaseException as e:
        with contextlib.suppress(OSError):
            reports.forget_chat(owner_id)  # 没有排同步，所以不会有任何报告
        if isinstance(e, BindingStateChangedError):
            await chat.say(CHANGED)
            return
        raise
    if dropped:
        await _restore_defaults(owner_id)
    games = [game for game, queue in (("ef", auto_gacha), ("ark", ark_gacha)) if _queued(queue, owner_id)]
    try:
        reports.expect(owner_id, games)
    except OSError as e:
        logger.warning(f"Skland binding: sync notice not armed ({type(e).__name__})")
    if kind != "renew":
        after_binding(owner_id, event.get_user_id())
    await chat.say((RENEWED_DROPPED if dropped else BOUND[kind]) + (SYNC_NOTICE if games else ""))


def _arm_report(chat: Chat, kind: Kind) -> None:
    try:
        reports.remember_chat(chat.owner_id, chat.event, private=chat.private, kind=kind)
    except OSError as e:
        logger.warning(f"Skland binding: sync notice not armed ({type(e).__name__})")


async def _restore_defaults(owner_id: int) -> None:
    """默认角色跟着被封禁、删除的角色或解绑的账号一起没了：马上从剩下的角色里补上，不等周一体检。
    该存的、该删的都已经存好，补不了也不能说成失败。"""
    from plugins import skland_health  # 在本插件之后加载

    try:
        async with get_session() as session:
            await skland_health.ensure_defaults(session, [owner_id])
            await session.commit()
    except Exception as e:
        logger.warning(f"Skland binding: default roles not checked ({type(e).__name__})")


def _queued(queue, owner_id: int) -> bool:
    """排一次抽卡同步（queue 是 skland_auto_gacha 或 skland_ark_gacha），排上了返回 True。"""
    try:
        return queue.queue_after_binding(owner_id)
    except Exception as e:  # 绑定已经存好，绝不能把它误报成绑定失败
        logger.error(f"Skland binding: gacha sync not queued ({queue.__name__}): {type(e).__name__}")
        return False


# ── 解绑 ───────────────────────────────────────────────────────

async def _card(owner_id: int, **options) -> BoundRolesCard:
    async with get_session() as session:
        return await roles_card(owner_id, session, **options)


def _with_card(event: MessageEvent, image: bytes, text: str) -> UniMessage:
    message = UniMessage() if event.message_type == "private" else UniMessage.at(event.get_user_id()).text("\n")
    return message.image(raw=image).text(f"\n{text}")


def _said(message: Message | UniMessage) -> str:
    return message.extract_plain_text().strip()


def _chosen(text: str, accounts: list[BoundRoleCardAccount]) -> set[int]:
    """回复选中的账号，看不懂时是空的。卡片上的序号写成 01、02：带前导零的、全角的数字都认。"""
    if text == "全部":
        return {account.account_id for account in accounts}
    number = int(text) if text.isdecimal() and len(text) <= 4 else 0
    return {account.account_id for account in accounts if account.index == number}


@unbind_command.handle()
async def _(event: MessageEvent, user_session: UserSession, session: async_scoped_session) -> None:
    owner_id = user_session.user_id
    await session.rollback()  # 等回复期间不占数据库连接
    try:
        with managing(owner_id):
            await _unbind(event, owner_id)
    except AccountOperationInProgress:
        await unbind_command.finish(BUSY, at_sender=True)


async def _unbind(event: MessageEvent, owner_id: int) -> None:
    card = await _card(owner_id, mode="unbind_selection")
    if not card.accounts:
        await unbind_command.finish(NOT_BOUND, at_sender=True)
    if (image := await drawn(card)) is None:
        await unbind_command.finish(UNBINDING_NOT_DRAWN, at_sender=True)
    answer = await prompt_until(
        _with_card(event, image, CHOOSE_ACCOUNT),
        lambda message: _said(message) == "取消" or bool(_chosen(_said(message), card.accounts)),
        timeout=60, retry=2, retry_prompt=NO_SUCH_ACCOUNT, timeout_prompt=CHOICE_LATE, limited_prompt=CHOICE_USED_UP)
    if answer is None:
        return
    if _said(answer) == "取消":
        await unbind_command.finish(UNBINDING_CANCELLED, at_sender=True)

    chosen = _chosen(_said(answer), card.accounts)
    if (image := await drawn(await _card(owner_id, mode="unbind_confirmation", unbinding=chosen))) is None:
        await unbind_command.finish(UNBINDING_NOT_DRAWN, at_sender=True)
    warning = CONFIRM_UNBINDING_ALL if _said(answer) == "全部" else CONFIRM_UNBINDING
    answer = await prompt_until(
        _with_card(event, image, warning), lambda _: True, timeout=30, retry=0, timeout_prompt=UNBINDING_LATE)
    if answer is None:
        return
    if _said(answer) != "确认":
        await unbind_command.finish(UNBINDING_CANCELLED, at_sender=True)

    await unbind(owner_id, chosen)
    await _restore_defaults(owner_id)
    left = await _card(owner_id)
    if not left.accounts:
        await unbind_command.finish(ALL_UNBOUND, at_sender=True)
    if (image := await drawn(left)) is None:
        await unbind_command.finish(UNBOUND, at_sender=True)
    await _with_card(event, image, UNBOUND).send(reply_to=True)
