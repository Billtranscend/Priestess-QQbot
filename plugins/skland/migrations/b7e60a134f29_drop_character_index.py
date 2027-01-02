"""按角色查抽卡记录可用以 character_id 开头的唯一索引。"""

from __future__ import annotations

from alembic import op

revision = "b7e60a134f29"
down_revision = "c8d95f314a62"
branch_labels = None
depends_on = None

INDEX = "ix_skland_gacha_record_character_id"


def upgrade() -> None:
    op.drop_index(op.f(INDEX), table_name="skland_gacha_record", if_exists=True)


def downgrade() -> None:
    op.create_index(op.f(INDEX), "skland_gacha_record", ["character_id"], if_not_exists=True)
