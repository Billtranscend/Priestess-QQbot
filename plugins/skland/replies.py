"""森空岛的指令共用的几句回答：没绑定、接口报错、选哪个角色、角色列表。

改自 nonebot-plugin-skland 的 commands/selection.py 和 utils/message.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import asyncio
import re

from priestess import AsyncSession, answer, logger
from priestess.qq.outbox import NotSent

from .api import BAD_ANSWER
from .db_handler import character_by_index, get_accounts, get_default_character, get_user_characters
from .errors import SklandException, role_refused, says_expired
from .model import Character, SkUser
from .render import render_bound_roles_card
from .schemas.account import BoundRolesCard
from .services.accounts import games_left, roles_card
from .services.auth import CredentialState

NOT_BOUND = "你还没有绑定森空岛账号"
LOGIN_ENDED = "你的森空岛登录过期了，已经自动解绑。重新扫码绑定，抽卡记录会自动补回来"
BUSY = "已有账号管理操作进行中"
RESCAN = "森空岛登录已失效，请发送 /skl绑定 重新扫码"
OTHER_RESCAN = "对方的森空岛登录已失效，需要对方发送 /skl绑定 重新扫码"  # 查别人时：发指令的人扫码没有用
REQUEST_FAILED = "接口请求失败，{}"
LIST_NOT_DRAWN = "角色列表渲染失败"
SWITCHES = {"arknights": "/skl切换方舟角色", "endfield": "/skl切换终末地角色"}
SHORT_NAMES = {"arknights": "明日方舟", "endfield": "终末地"}
NO_SUCH_ROLE = "角色序号无效，请以 /skl角色 的最新卡片为准"
NO_DEFAULT = "还没有设置{}默认角色，请发送 {} 序号"
NO_ROLE = ("你绑定的森空岛账号里没有{game}角色。刚在游戏里建了角色的话，请发送 /skl角色更新；"
           "{game}在另一个森空岛账号上的话，请发送 /skl添加账号 绑定那个账号")
OTHER_NO_ROLE = "对方还没有绑定{}角色"
OTHER_BY_NUMBER = "不能为其他用户指定角色"
SCAN_FAILED = "扫码登录没有成功，请重新发送 /skl绑定"
ROLE_CHANGED = "你的{}角色有变化，请发送 /skl角色更新"
OTHER_ROLE_CHANGED = "对方的{}角色有变化，需要对方发送 /skl角色更新"
CANCELLED = "如果是注销了账号，不用管，我一周内会自动移除"
NEW_ROLE = "重新建了角色的话，请发送 /skl角色更新"
GAME_GONE = f"你现在用的{{}}角色在森空岛里已经没有了。{CANCELLED}；{NEW_ROLE}"
DROPPED = "已删除或封禁的角色和它们的记录已清除，其余抽卡记录都还在"

_LOGIN_STEP = re.compile(r"^(?:刷新token|使用token获得认证代码|获取role token|获得cred)失败：")


def reason(said: str) -> str:
    """接口报错里成员用得上的部分：登录失效就叫他扫码，换凭证的是哪一步、token 是什么都不提。"""
    if BAD_ANSWER in said:
        return BAD_ANSWER
    if says_expired(said) and (_LOGIN_STEP.match(said) or said.startswith("cred失效")):
        return RESCAN
    if said.startswith("获取token失败"):
        return SCAN_FAILED
    return _LOGIN_STEP.sub("", said)


def request_failed(e: SklandException) -> str:
    said = reason(str(e))
    return said if said in (BAD_ANSWER, RESCAN) else REQUEST_FAILED.format(said)


def rescan_text(e: Exception, *, own: bool = True) -> str | None:
    """森空岛说登录不能用了时该回的话（own 为假：过期的是被查的人的登录）；别的错误是 None。"""
    if not isinstance(e, SklandException) or not says_expired(str(e)):
        return None
    return RESCAN if own else OTHER_RESCAN


async def not_bound(owner_id: int | None, otherwise: str = NOT_BOUND) -> str:
    """一个森空岛账号都没绑的成员该看到的话。登录过期、被体检解绑了的，说清楚怎么把记录拿回来；别的都是 otherwise。"""
    from plugins.skland_health.returning import login_ended  # 用到时才导入：体检建在这一层上面

    return LOGIN_ENDED if await asyncio.to_thread(login_ended, owner_id) else otherwise


async def gone_text(login: SkUser | CredentialState, role: Character, *, own: bool = True) -> str | None:
    """森空岛里已经没有这个角色（注销了游戏账号、换了角色、在森空岛里解绑了）时该回的话；角色还在、或者问不清是 None。"""
    if (left := await games_left(login, role)) is None:
        return None
    game = SHORT_NAMES[role.app_code]
    if role.app_code in left:
        return (ROLE_CHANGED if own else OTHER_ROLE_CHANGED).format(game)
    return GAME_GONE.format(game) if own else OTHER_NO_ROLE.format(game)


async def refused(
    e: Exception, login: SkUser | CredentialState, role: Character, *, own: bool = True,
) -> str | None:
    """查一个角色没查成时该回的话：登录过期，或者角色没了；别的错误是 None，由指令自己说。

    对没了的角色，森空岛说的是“操作失败，请稍后重试”之类，看不出来，所以再问一次绑定列表。
    """
    if text := rescan_text(e, own=own):
        return text
    return await gone_text(login, role, own=own) if role_refused(e) else None


async def drawn(card: BoundRolesCard) -> bytes | None:
    try:
        return await render_bound_roles_card(card)
    except Exception as e:
        logger.warning(f"Skland role list not drawn: {type(e).__name__}")
        return None


async def send_roles(owner_id: int, session: AsyncSession, text: str = "") -> BoundRolesCard | None:
    """返回成功发出的角色卡，便于按钮沿用图上的序号。只发文字时返回 None。"""
    try:
        card = await roles_card(owner_id, session)
    finally:
        await session.rollback()  # 画图时不占数据库连接
    if not card.accounts:
        await answer(await not_bound(owner_id), at_sender=True)
        return None
    if (image := await drawn(card)) is None:
        await answer(text or LIST_NOT_DRAWN, at_sender=True)
        return None
    try:
        await answer([image, f"\n{text}"] if text else image, at_sender=True, reply_to=True)
    except NotSent as e:
        if not (text and e.picture):
            raise
        await answer(text, at_sender=True)  # 要办的已经办好了，只是图平台没收
        return None
    return card


async def no_role(owner_id: int, app_code: str, session: AsyncSession) -> str:
    """成员在这款游戏里一个角色都没有时该说的话。不配角色列表的图：图上没有他能选的。"""
    accounts = await get_accounts(owner_id, session)
    await session.rollback()
    return NO_ROLE.format(game=SHORT_NAMES[app_code]) if accounts else await not_bound(owner_id)


async def check_user_character(
    owner_id: int, asker: int, session: AsyncSession, *, app_code: str, role_index: int | None = None,
) -> tuple[SkUser, Character] | None:
    """这条指令要用的 owner_id 的账号和角色：给了序号就用那个，否则用默认角色。没有时把原因告诉发指令的人（asker），返回 None。"""
    own, game = owner_id == asker, SHORT_NAMES[app_code]
    roles = None
    if role_index is None:
        role = await get_default_character(owner_id, app_code, session)
    elif own:
        roles = await get_user_characters(owner_id, app_code, session)
        # 每款游戏各数各的：只有一个时，写的可能是账号序号。
        role = roles[0] if len(roles) == 1 else character_by_index(roles, role_index)
    else:
        role = None
    if role is not None:
        return role.account, role
    if not own:
        await session.rollback()
        why = OTHER_NO_ROLE.format(game) if role_index is None else OTHER_BY_NUMBER
        await answer(why, at_sender=True)
        return None
    if roles is None:
        roles = await get_user_characters(owner_id, app_code, session)
    if not roles:
        await answer(await no_role(owner_id, app_code, session), at_sender=True)
        return None
    await send_roles(owner_id, session, NO_DEFAULT.format(game, SWITCHES[app_code]) if role_index is None else NO_SUCH_ROLE)
    return None
