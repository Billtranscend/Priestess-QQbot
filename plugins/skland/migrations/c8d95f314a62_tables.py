"""森空岛的四张表。

编号是 nonebot-plugin-skland 0.7.4 最后一个迁移的编号：用它建过表的数据库已经是这个样子，照样能认，什么都不用改；
新部署的从这里直接建好。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from alembic.util import CommandError

PACKAGE_REVISIONS = (  # 旧包在这之前的迁移，按先后
    "997049a57a3a", "02e0764f579e", "220f4e0d01fd", "8e37a3c71942", "a689da19471b", "6f2c3a9b8d71",
)
TOO_OLD = """\
数据库里已经有森空岛的表，但迁移的版本不到 nonebot-plugin-skland 0.7.4，没有改动它。先用 0.7.4 升级数据库，再启动机器人：
  .venv/bin/pip install nonebot-plugin-skland==0.7.4
  .venv/bin/python -c "import nonebot; nonebot.init(driver='~none', localstore_use_cwd=True); \
nonebot.require('nonebot_plugin_skland'); from nonebot_plugin_orm.__main__ import main; main(['upgrade'])\""""
NO_WAY_BACK = "森空岛的表没有更早的样子可以退回：退这一步就是删掉所有成员的账号、角色和抽卡记录，这里不做。"

revision = "c8d95f314a62"
down_revision = None
branch_labels = ("skland",)
depends_on = None


def upgrade(name: str = "") -> None:
    if name:
        return
    db = op.get_bind()
    if sa.inspect(db).has_table("skland_user"):
        if db.scalar(sa.text("SELECT count(*) FROM skland_user")):
            raise CommandError(TOO_OLD)
        # 旧包建的表，一个账号都没有：换成新的
        for table in ("skland_gacha_record", "skland_character_default", "skland_characters", "skland_user"):
            op.drop_table(table, if_exists=True)
    op.create_table(
        "skland_user",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("access_token", sa.Text(), nullable=True),
        sa.Column("cred", sa.Text(), nullable=False),
        sa.Column("cred_token", sa.Text(), nullable=False),
        sa.Column("skland_user_id", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skland_user")),
        sa.UniqueConstraint("owner_id", "skland_user_id", name="uq_skland_user_owner_account"),
    )
    op.create_index(op.f("ix_skland_user_owner_id"), "skland_user", ["owner_id"])
    op.create_table(
        "skland_characters",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("uid", sa.Text(), nullable=False),
        sa.Column("role_id", sa.VARCHAR(), nullable=False, comment="Game role ID"),
        sa.Column("app_code", sa.Text(), nullable=False),
        sa.Column("channel_master_id", sa.Text(), nullable=False),
        sa.Column("server_name", sa.Text(), nullable=False),
        sa.Column("nickname", sa.Text(), nullable=False),
        sa.Column("level", sa.Integer(), nullable=True),
        sa.Column("is_skland_default", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["skland_user.id"], ondelete="CASCADE",
                                name=op.f("fk_skland_characters_account_id_skland_user")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skland_characters")),
        sa.UniqueConstraint("account_id", "app_code", "channel_master_id", "role_id",
                            name="uq_skland_character_account_game_role_server"),
    )
    op.create_index(op.f("ix_skland_characters_account_id"), "skland_characters", ["account_id"])
    op.create_table(
        "skland_character_default",
        sa.Column("owner_id", sa.Integer(), nullable=False),
        sa.Column("app_code", sa.Text(), nullable=False),
        sa.Column("character_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["character_id"], ["skland_characters.id"], ondelete="CASCADE",
                                name=op.f("fk_skland_character_default_character_id_skland_characters")),
        sa.PrimaryKeyConstraint("owner_id", "app_code", name=op.f("pk_skland_character_default")),
        sa.UniqueConstraint("character_id", name=op.f("uq_skland_character_default_character_id")),
    )
    op.create_table(
        "skland_gacha_record",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("character_id", sa.Integer(), nullable=False),
        sa.Column("pool_id", sa.Text(), nullable=False),
        sa.Column("pool_name", sa.Text(), nullable=False),
        sa.Column("item_type", sa.Text(), server_default="char", nullable=False),
        sa.Column("char_id", sa.Text(), nullable=False),
        sa.Column("char_name", sa.Text(), nullable=False),
        sa.Column("rarity", sa.Integer(), nullable=False),
        sa.Column("is_new", sa.Boolean(), nullable=False),
        sa.Column("is_free", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("gacha_ts", sa.BigInteger(), nullable=False, comment="Gacha timestamp"),
        sa.Column("pos", sa.Integer(), nullable=False),
        sa.Column("pool_version", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["character_id"], ["skland_characters.id"], ondelete="CASCADE",
                                name=op.f("fk_skland_gacha_record_character_id_skland_characters")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_skland_gacha_record")),
        sa.UniqueConstraint("character_id", "gacha_ts", "pos", name="uq_skland_gacha_character_ts_pos"),
    )
    op.create_index(op.f("ix_skland_gacha_record_character_id"), "skland_gacha_record", ["character_id"])
    op.create_index(op.f("ix_skland_gacha_record_pool_id"), "skland_gacha_record", ["pool_id"])


def downgrade(name: str = "") -> None:
    if name:
        return
    raise CommandError(NO_WAY_BACK)
