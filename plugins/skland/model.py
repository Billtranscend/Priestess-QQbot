"""森空岛账号、角色、默认角色和抽卡记录的数据表。改了这里就要加一个迁移（见 deploy/orm_cli.py），否则机器人不肯启动。

改自 nonebot-plugin-skland 的 model.py（MIT，见 THIRD_PARTY_NOTICES）。
"""

from __future__ import annotations

from sqlalchemy import VARCHAR, BigInteger, ForeignKey, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from priestess.database import Model

_CHILDREN = {"cascade": "all, delete-orphan", "passive_deletes": True}  # 删父行时由数据库级联，不逐条读出来


class SkUser(Model):
    """成员绑的一个森空岛账号。同一个成员可以有好几个。"""

    __tablename__ = "skland_user"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(index=True)  # 成员编号（plugins/members）
    access_token: Mapped[str | None] = mapped_column(Text, nullable=True)  # 重新登录、查抽卡记录都要用
    cred: Mapped[str] = mapped_column(Text)
    cred_token: Mapped[str] = mapped_column(Text)  # 每小时第 20 分钟统一失效，提前用 cred 续期可能拿到同一个值
    skland_user_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    # 引号不能去掉：Model 在建类时就求值，写在后面的类这时还没有
    characters: Mapped[list["Character"]] = relationship(back_populates="account", **_CHILDREN)

    __table_args__ = (UniqueConstraint("owner_id", "skland_user_id", name="uq_skland_user_owner_account"),)


class Character(Model):
    """森空岛账号下的一个游戏角色。"""

    __tablename__ = "skland_characters"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("skland_user.id", ondelete="CASCADE"), index=True)
    uid: Mapped[str] = mapped_column(Text)  # 绑定列表里的 uid；终末地的和游戏里看到的不是同一个
    role_id: Mapped[str] = mapped_column(VARCHAR, comment="Game role ID")  # 游戏里看到的 UID
    app_code: Mapped[str] = mapped_column(Text)  # arknights 或 endfield
    channel_master_id: Mapped[str] = mapped_column(Text)
    server_name: Mapped[str] = mapped_column(Text)
    nickname: Mapped[str] = mapped_column(Text)
    level: Mapped[int | None] = mapped_column(nullable=True)  # 明日方舟的绑定列表不给等级
    is_skland_default: Mapped[bool] = mapped_column(default=False, server_default="0")  # 森空岛标的默认，挑初始默认角色时优先

    account: Mapped[SkUser] = relationship(back_populates="characters")
    gacha_records: Mapped[list["GachaRecord"]] = relationship(back_populates="character", **_CHILDREN)
    default_records: Mapped[list["CharacterDefault"]] = relationship(back_populates="character", **_CHILDREN)

    __table_args__ = (
        UniqueConstraint("account_id", "app_code", "channel_master_id", "role_id",
                         name="uq_skland_character_account_game_role_server"),
    )


class CharacterDefault(Model):
    """成员每款游戏现在用的角色。"""

    __tablename__ = "skland_character_default"

    owner_id: Mapped[int] = mapped_column(primary_key=True)
    app_code: Mapped[str] = mapped_column(Text, primary_key=True)
    character_id: Mapped[int] = mapped_column(ForeignKey("skland_characters.id", ondelete="CASCADE"), unique=True)

    character: Mapped[Character] = relationship(back_populates="default_records")


class GachaRecord(Model):
    """一次抽卡。"""

    __tablename__ = "skland_gacha_record"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(ForeignKey("skland_characters.id", ondelete="CASCADE"), index=True)
    character: Mapped[Character] = relationship(back_populates="gacha_records")
    pool_id: Mapped[str] = mapped_column(Text, index=True)
    pool_name: Mapped[str] = mapped_column(Text)
    pool_version: Mapped[int | None] = mapped_column(nullable=True)  # 终末地重构寻访的第几期；别的卡池没有，存得早的行也是空的
    item_type: Mapped[str] = mapped_column(Text, default="char", server_default="char")  # char 或 weapon
    char_id: Mapped[str] = mapped_column(Text)
    char_name: Mapped[str] = mapped_column(Text)
    rarity: Mapped[int]  # 明日方舟从 0 数起（六星是 5），终末地就是星数
    is_new: Mapped[bool]
    is_free: Mapped[bool] = mapped_column(default=False, server_default="0")
    gacha_ts: Mapped[int] = mapped_column(BigInteger, comment="Gacha timestamp")  # 秒
    pos: Mapped[int]  # 明日方舟是十连里的位置，终末地是序号；从小黑盒导入的是负数

    __table_args__ = (UniqueConstraint("character_id", "gacha_ts", "pos", name="uq_skland_gacha_character_ts_pos"),)
