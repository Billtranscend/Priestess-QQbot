"""森空岛账号：登录凭证、绑定列表，以及角色列表那张图上的内容。

改自 nonebot-plugin-skland 的 schemas/binding.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, Discriminator, Tag

GameCode = Literal["arknights", "endfield"]
DELETED, BANNED = "角色已删除", "角色已封禁"


@dataclass(slots=True, repr=False)  # 默认表示里有凭证
class CRED:
    cred: str
    token: str  # 请求要用它签名
    userId: str | None = None  # 森空岛的用户编号


# ── 一个账号下的角色 ─────────────────────────────────────────────

class BindingRoleSnapshot(BaseModel):
    app_code: GameCode
    nickname: str
    binding_uid: str  # 绑定列表里的 uid
    game_role_id: str  # 游戏里看到的 UID；明日方舟的和 binding_uid 是同一个
    server_id: str
    server_name: str
    level: int | None  # 明日方舟的列表不给等级
    is_skland_default: bool
    unavailable_reason: str | None  # 删了或封了，不能用；能用的是 None

    @property
    def is_available(self) -> bool:
        return self.unavailable_reason is None


class BindingAccountSnapshot(BaseModel):
    """没存下森空岛用户编号的账号读不成快照（skland_user_id 不收 None）：更新和体检就都不按列表动它的角色。"""

    skland_user_id: str
    roles: list[BindingRoleSnapshot]

    @classmethod
    def from_apps(cls, skland_user_id: str, apps: Iterable[BindingApp]) -> BindingAccountSnapshot:
        return cls(skland_user_id=skland_user_id, roles=[role for app in apps for role in app.roles()])


# ── 森空岛的绑定列表 ─────────────────────────────────────────────

# 同步按它删角色，删角色会连抽卡记录一起删：要读的字段缺一个，整个列表就不收，不能当成“没有角色”。

class ArkRole(BaseModel):
    """明日方舟的一个 uid 就是一个角色。"""

    uid: str
    nickName: str
    channelMasterId: str
    channelName: str
    isDefault: bool
    isDelete: bool


class ArkApp(BaseModel):
    appCode: Literal["arknights"]
    bindingList: list[ArkRole]
    defaultUid: str | None = None

    def roles(self) -> Iterator[BindingRoleSnapshot]:
        for role in self.bindingList:
            yield BindingRoleSnapshot(
                app_code="arknights", nickname=role.nickName, binding_uid=role.uid, game_role_id=role.uid,
                server_id=role.channelMasterId, server_name=role.channelName, level=None,
                is_skland_default=role.isDefault or role.uid == self.defaultUid,
                unavailable_reason=DELETED if role.isDelete else None,
            )


class EndfieldRole(BaseModel):
    serverId: str
    serverName: str
    roleId: str
    nickname: str
    level: int
    isDefault: bool
    isBanned: bool


class EndfieldUser(BaseModel):
    """终末地的一个 uid，在每个服务器各有一个角色。"""

    uid: str
    isDelete: bool
    roles: list[EndfieldRole]


class EndfieldApp(BaseModel):
    appCode: Literal["endfield"]
    bindingList: list[EndfieldUser]
    defaultUid: str | None = None

    def roles(self) -> Iterator[BindingRoleSnapshot]:
        for user in self.bindingList:
            is_default_uid = user.uid == self.defaultUid and len(user.roles) == 1  # 有好几个角色时分不清是哪一个
            for role in user.roles:
                yield BindingRoleSnapshot(
                    app_code="endfield", nickname=role.nickname, binding_uid=user.uid, game_role_id=role.roleId,
                    server_id=role.serverId, server_name=role.serverName, level=role.level,
                    is_skland_default=role.isDefault or is_default_uid,
                    unavailable_reason=DELETED if user.isDelete else BANNED if role.isBanned else None,
                )


class OtherApp(BaseModel):
    """别的游戏：角色用不到，里面写成什么样都不能让整个列表读不了。"""

    appCode: str

    def roles(self) -> Iterator[BindingRoleSnapshot]:
        return iter(())


def _game(app: Any) -> str:
    """由 appCode 定用哪个模型，不挨个试：这两款游戏写坏了，不能退成“别的游戏”。"""
    code = app.get("appCode") if isinstance(app, dict) else getattr(app, "appCode", None)
    return code if code in get_args(GameCode) else "other"


BindingApp = Annotated[
    Annotated[ArkApp, Tag("arknights")] | Annotated[EndfieldApp, Tag("endfield")] | Annotated[OtherApp, Tag("other")],
    Discriminator(_game),
]


# ── 角色列表那张图 ───────────────────────────────────────────────

BindingCardMode = Literal["overview", "bind_confirmation", "unbind_selection", "unbind_confirmation"]
BindingAccountState = Literal["bound", "pending_bind", "pending_unbind"]


ARK_SERVERS = {"1": "官服", "2": "bilibili服"}
SHORT_B = "B服"


def ark_server(channel: str, server_name: str, *, short: bool = False) -> str:
    return SHORT_B if short and channel == "2" else ARK_SERVERS.get(channel, server_name)


class BoundRoleCardItem(BindingRoleSnapshot):
    index: int | None  # 在这款游戏里排第几；不能用的角色没有
    is_local_default: bool

    @property
    def player_uid(self) -> str:
        return self.binding_uid if self.app_code == "arknights" else self.game_role_id

    @property
    def server_label(self) -> str:
        if self.app_code == "arknights":
            return ark_server(self.server_id, self.server_name)
        return "国服" if self.server_name == "China" else self.server_name


class BoundRoleCardAccount(BaseModel):
    account_id: int | None  # 正要添加的账号还没有
    index: int
    state: BindingAccountState
    roles: list[BoundRoleCardItem]


class BoundRolesCard(BaseModel):
    mode: BindingCardMode
    accounts: list[BoundRoleCardAccount]
