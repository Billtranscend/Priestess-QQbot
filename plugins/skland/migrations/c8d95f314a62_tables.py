"""森空岛的四张表。

编号是 nonebot-plugin-skland 0.7.4 最后一个迁移的编号：用它建过表的数据库已经是这个样子，照样能认，什么都不用改；
新部署的从这里直接建好。
"""

from __future__ import annotations

from pathlib import Path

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
# 跑过的迁移脚本都存在数据目录里。nonebot-plugin-orm 把它们和各插件自带的一起复制到临时文件夹里读，每个插件一个子文件夹。
# 旧包的脚本在旁边时（从旧包换过来的部署；或者换回旧包，数据目录里留着这一个），这里接在它们最后一个的后面（同号的不算）：
# 不然那一个就成了另一个终点，机器人以为数据库还没升级到它，不肯启动。
_BESIDE = Path(__file__).parents[1] / "nonebot_plugin_skland"
down_revision = next((old for old in reversed(PACKAGE_REVISIONS) if any(_BESIDE.glob(f"{old}_*.py"))), None)
branch_labels = ("skland",)  # orm_cli.py revision --branch-label skland 靠它把新迁移接在这一个后面，没有它就另起一个开头
depends_on = None


def upgrade(name: str = "") -> None:
    if name:
        return
    if down_revision == PACKAGE_REVISIONS[-1]:  # 旧脚本已经建好了表，只差这一列
        op.add_column("skland_gacha_record", sa.Column("pool_version", sa.Integer(), nullable=True))
        return
    db = op.get_bind()
    if sa.inspect(db).has_table("skland_user"):
        if db.scalar(sa.text("SELECT count(*) FROM skland_user")):
            raise CommandError(TOO_OLD)
        # 一个账号都没有：旧脚本在空库里刚建的，换成新的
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
