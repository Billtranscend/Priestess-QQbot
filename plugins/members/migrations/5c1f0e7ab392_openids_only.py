"""绑定表只留 openid：按号码认人的行删掉，连同只有号码、名下什么也没有的成员。

绑着账号却没有 openid 的成员，号码一删就谁也找不到他的账号了；还按号码记着的文件，也再换不成成员编号。有这样的就停下，什么都不改。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from alembic.util import CommandError

from plugins.members import last_numbers
from priestess.paths import data_dir
from priestess.qq.events import OPENID_LENGTH

NUMBERS, OPENID = "QQClient", "qq"  # bind.platform：platform_id 是号码，还是 openid
OWNING = ("skland_user", "skland_character_default")  # 名下有东西的都在这两张表的 owner_id 里：角色和抽卡记录挂在账号下面
UNREACHABLE = "{} 个绑着账号的成员没有 openid（with-numbers 启动过了还有的，见 docs/operation.md 的「从旧版本更新」）"
DONE = "成员的号码删掉了 {} 行；{} 个成员只有号码、名下什么也没有，一起删掉了；{} 个留着的成员，名字里的号码去掉了。"
NO_WAY_BACK = "号码删掉就回不来了，绑定表照原样留着，里面只有 openid。with-numbers 标签那一版用它没有问题，更早的版本用不了。"

revision = "5c1f0e7ab392"
down_revision = "fc352174a592"
branch_labels = None
depends_on = None

user = sa.table("nonebot_plugin_user_user", sa.column("id", sa.Integer), sa.column("name", sa.String))
bind = sa.table("nonebot_plugin_user_bind", sa.column("platform", sa.String), sa.column("platform_id", sa.String),
                sa.column("bind_id", sa.Integer), sa.column("original_id", sa.Integer))


def _owners(db: sa.Connection) -> set[int]:
    """名下有账号或者默认角色的成员。新部署的，这时可能还没有森空岛的表。"""
    there = sa.inspect(db).has_table
    return {owner for table in OWNING if there(table) for owner in db.scalars(sa.text(f"SELECT owner_id FROM {table}"))}


def _members(rows: list[sa.Row]) -> set[int]:
    return {member for row in rows for member in (row.bind_id, row.original_id)}


def upgrade() -> None:
    db = op.get_bind()
    rows = db.execute(sa.select(bind)).all()
    numbers = [row for row in rows if row.platform == NUMBERS]
    others = [row for row in rows if row.platform != NUMBERS]
    lost = _owners(db) - {row.bind_id for row in others if row.platform == OPENID}
    what = [UNREACHABLE.format(len(lost))] if lost else []
    if what := what + last_numbers.untranslated(data_dir(), {row.platform_id for row in numbers}):
        raise CommandError(last_numbers.GO_BACK.format(what="\n".join(what)))

    # 编号最大的留着：SQLite 给下一个人的是最大的编号加一，删了它，新来的人就会分到别人用过的
    gone = _members(numbers) - _members(others) - {db.scalar(sa.select(sa.func.max(user.c.id)))}
    db.execute(sa.delete(bind).where(bind.c.platform == NUMBERS))
    db.execute(sa.delete(user).where(user.c.id.in_(gone)))
    # 名字没有哪里用到，只是不能重。旧包很早的时候管 QQ 号也叫 qq，比 openid 短
    short = user.c.name.startswith(f"{OPENID}-") & (sa.func.length(user.c.name) < len(OPENID) + 1 + OPENID_LENGTH)
    named = sa.update(user).where(user.c.name.startswith(f"{NUMBERS}-") | short)
    renamed = db.execute(named.values(name=sa.literal("member-") + sa.cast(user.c.id, sa.String))).rowcount
    if numbers or renamed:
        print(DONE.format(len(numbers), len(gone), renamed))


def downgrade() -> None:
    print(NO_WAY_BACK)
