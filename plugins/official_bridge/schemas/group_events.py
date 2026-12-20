"""平台群设置事件和状态查询只校验桥接要用的字段，避免把字符串当成开关。"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator


class BotState(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    allow_proactive_msg: bool


class GroupChange(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)


class ProactiveChange(GroupChange):
    group_openid: str = Field(min_length=1, repr=False)
    allow_proactive_msg: bool


class ScopeChange(GroupChange):
    group_openid: str = Field(min_length=1, repr=False)
    recv_msg_setting: str
    previous_recv_msg_setting: str = "unknown"

    @field_validator("recv_msg_setting", "previous_recv_msg_setting")
    @classmethod
    def safe_scope(cls, value: str) -> str:
        """范围会写入日志，只保留平台枚举值的字符集和长度。"""
        return value if re.fullmatch(r"[a-z_]{1,30}", value) else "unknown"


class RoleChange(GroupChange):
    pass


class PermissionChange(GroupChange):
    pass


GROUP_CHANGES: dict[str, type[GroupChange]] = {
    "GROUP_BOT_PROACTIVE_MSG_CHANGE": ProactiveChange,
    "GROUP_BOT_RECV_SCOPE_CHANGE": ScopeChange,
    "GROUP_MEMBER_ROLE_CHANGE": RoleChange,
    "GROUP_BOT_PERMISSION_CHANGE": PermissionChange,
}
