"""成员和号码两张表。

编号是 nonebot-plugin-user 0.6.1 最后一个迁移的编号：用它建过表的数据库已经是这个样子，照样能认，什么都不用改；
新部署的从这里直接建好。
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from alembic import op
from alembic.util import CommandError

PACKAGE_REVISIONS = ("ac57f7074e58", "9492159f98f7", "d6e05e49f79f")  # 旧包在这之前的迁移，按先后
TOO_OLD = """\
数据库里已经有成员的表，但迁移的版本不到 nonebot-plugin-user 0.6.1，没有改动它。先用旧包升级数据库，再启动机器人：
  .venv/bin/pip install nonebot-plugin-skland==0.7.4 nonebot-plugin-user==0.6.1
  .venv/bin/python -c "import nonebot; nonebot.init(driver='~none', localstore_use_cwd=True); \
nonebot.require('nonebot_plugin_skland'); from nonebot_plugin_orm.__main__ import main; main(['upgrade'])\""""
NO_WAY_BACK = "成员的表没有更早的样子可以退回：退这一步就是忘掉谁是谁，绑过的账号都找不到主人，这里不做。"

revision = "fc352174a592"
# 旧包的脚本在旁边时（数据目录里存着它跑过的，或者换回了旧包），接在它们最后一个的后面：不然那一个就成了另一个终点，
# 机器人不肯启动。同样的事见 plugins/skland/migrations 里的那一个
_BESIDE = Path(__file__).parents[1] / "nonebot_plugin_user"
down_revision = next((old for old in reversed(PACKAGE_REVISIONS) if any(_BESIDE.glob(f"{old}_*.py"))), None)
branch_labels = ("members",)
depends_on = None


def upgrade(name: str = "") -> None:
    if name:
        return
    if down_revision == PACKAGE_REVISIONS[-1]:  # 旧脚本已经建好了表，只差这一列
        op.add_column("nonebot_plugin_user_user", sa.Column("email", sa.String(length=255), nullable=True))
        return
    db = op.get_bind()
    if sa.inspect(db).has_table("nonebot_plugin_user_user"):
        if db.scalar(sa.text("SELECT count(*) FROM nonebot_plugin_user_user")):
            raise CommandError(TOO_OLD)
        # 一个成员都没有：旧脚本在空库里刚建的，换成新的
        for table in ("nonebot_plugin_user_bind", "nonebot_plugin_user_user"):
            op.drop_table(table, if_exists=True)
    op.create_table(
        "nonebot_plugin_user_user",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_nonebot_plugin_user_user")),
        sa.UniqueConstraint("name", name=op.f("uq_nonebot_plugin_user_user_name")),
    )
    op.create_table(
        "nonebot_plugin_user_bind",
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("platform_id", sa.String(length=64), nullable=False),
        sa.Column("bind_id", sa.Integer(), nullable=False),
        sa.Column("original_id", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("platform", "platform_id", name=op.f("pk_nonebot_plugin_user_bind")),
    )


def downgrade(name: str = "") -> None:
    if name:
        return
    raise CommandError(NO_WAY_BACK)
