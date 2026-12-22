"""森空岛的指令共用的几句回答：没绑定、接口报错、选哪个角色、角色列表。

改自 nonebot-plugin-skland 的 commands/selection.py 和 utils/message.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

import re

from nonebot import logger
from nonebot_plugin_alconna import UniMessage
from nonebot_plugin_orm import async_scoped_session
from nonebot_plugin_user import UserSession

from .api import BAD_ANSWER
from .db_handler import get_character_by_index, get_default_character, get_user_characters
from .errors import SklandException, says_expired
from .model import Character, SkUser
from .render import render_bound_roles_card
from .schemas.account import BoundRolesCard
from .services.accounts import roles_card

NOT_BOUND = "你还没有绑定森空岛账号"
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


async def drawn(card: BoundRolesCard) -> bytes | None:
    try:
        return await render_bound_roles_card(card)
    except Exception as e:
        logger.warning(f"Skland role list not drawn: {type(e).__name__}")
        return None


async def send_roles(owner_id: int, session: async_scoped_session, text: str = "") -> bool:
    """发角色列表的图，text 写在下面。没绑定、画不出来时只发文字，返回 False。"""
    try:
        card = await roles_card(owner_id, session)
    finally:
        await session.rollback()  # 画图时不占数据库连接
    if not card.accounts:
        await UniMessage.text(NOT_BOUND).send(at_sender=True)
        return False
    if (image := await drawn(card)) is None:
        await UniMessage.text(text or LIST_NOT_DRAWN).send(at_sender=True)
        return False
    message = UniMessage.image(raw=image)
    if text:
        message += f"\n{text}"
    await message.send(reply_to=True, at_sender=True)
    return True


async def check_user_character(
    owner_id: int, user_session: UserSession, session: async_scoped_session, *,
    app_code: str, role_index: int | None = None,
) -> tuple[SkUser, Character] | None:
    """这条指令要用的账号和角色：给了序号就用那个，否则用默认角色。没有时把原因告诉成员，返回 None。"""
    own, game = owner_id == user_session.user_id, SHORT_NAMES[app_code]
    if role_index is None:
        role = await get_default_character(owner_id, app_code, session)
    else:
        role = await get_character_by_index(owner_id, app_code, role_index, session) if own else None
    if role is not None:
        return role.account, role
    if not own:
        await session.rollback()
        why = OTHER_NO_ROLE.format(game) if role_index is None else OTHER_BY_NUMBER
        await UniMessage.text(why).send(at_sender=True)
        return None
    if role_index is not None:
        why = NO_SUCH_ROLE
    elif await get_user_characters(owner_id, app_code, session):
        why = NO_DEFAULT.format(game, SWITCHES[app_code])
    else:
        why = NO_ROLE.format(game=game)
    await send_roles(owner_id, session, why)
    return None
