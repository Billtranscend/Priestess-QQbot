"""成员和他们的号码。改了这里就要加一个迁移（见 deploy/orm_cli.py），否则机器人不肯启动。

改自 nonebot-plugin-user 的 models.py（MIT，见 THIRD_PARTY_NOTICES）：表名和列都照它的，它建过的表一行也不用搬。
"""

from __future__ import annotations

from datetime import datetime

from nonebot_plugin_orm import Model
from sqlalchemy import String, func
from sqlalchemy.orm import Mapped, mapped_column

PLATFORM = "QQClient"


class User(Model):
    """一个成员。森空岛账号、默认角色都记在他的 id 下面。"""

    __tablename__ = "nonebot_plugin_user_user"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)  # PLATFORM 加上第一次见到他时的号码
    created_at: Mapped[datetime] = mapped_column(default=func.now())
    email: Mapped[str | None] = mapped_column(String(255))  # 没有用过；表里有这一列，模型里没有的话机器人不肯启动


class Bind(Model):
    """一个号码是哪个成员。同一个人可以有几个号码：官方平台的占位编号，后来认出的 QQ 号。"""

    __tablename__ = "nonebot_plugin_user_bind"

    platform: Mapped[str] = mapped_column(String(32), primary_key=True)
    platform_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    bind_id: Mapped[int]
    original_id: Mapped[int]  # 第一次见到这个号码时建的成员
