"""memories 增加 importance/access_count/archived_at/ref_* 与 reflection 类别。

- importance：基础重要性，类别决定；访问强化在排序时按对数计算，不回写本列。
- access_count：被语义召回并注入 prompt 的次数。
- archived_at：软归档时间；非空则不参与召回与冲突替换。
- ref_trade_id / ref_period：reflection 关联的交易或周期。
- category 枚举扩一个 reflection（复盘结论轻量层）。

Revision ID: a3d8e5f1c2b9
Revises: e1f4a6b8c3d7
Create Date: 2026-12-07
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "a3d8e5f1c2b9"
down_revision = "e1f4a6b8c3d7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "memories",
        sa.Column(
            "importance",
            sa.SmallInteger(),
            nullable=False,
            server_default="50",
            comment="基础重要性 0-100：类别决定，访问强化在排序时计算，不改写它",
        ),
    )
    op.add_column(
        "memories",
        sa.Column(
            "access_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
            comment="被语义召回并注入 prompt 的次数",
        ),
    )
    op.add_column(
        "memories",
        sa.Column(
            "archived_at",
            sa.DateTime(),
            nullable=True,
            comment="软归档时间：非空则不参与召回，也不参与冲突替换",
        ),
    )
    op.add_column(
        "memories",
        sa.Column(
            "ref_trade_id",
            sa.Integer(),
            nullable=True,
            comment="reflection 关联的 trade_logs.id（可空）",
        ),
    )
    op.add_column(
        "memories",
        sa.Column(
            "ref_period",
            sa.String(32),
            nullable=True,
            comment="reflection 关联周期，如 2026-W49（可空）",
        ),
    )

    # 旧数据按类别回填基础重要性（与 services/memory_rank.IMPORTANCE_BY_CATEGORY 一致）
    op.execute(
        """
        UPDATE memories SET importance = CASE category
            WHEN 'preference' THEN 70
            WHEN 'goal'      THEN 80
            WHEN 'fact'      THEN 50
            ELSE 50 END
        """
    )

    op.create_check_constraint(
        "ck_memory_importance", "memories", "importance >= 0 AND importance <= 100"
    )
    op.create_check_constraint(
        "ck_memory_access_count", "memories", "access_count >= 0"
    )
    # category 的 CHECK 约束扩一个 reflection
    op.drop_constraint("ck_memory_category", "memories", type_="check")
    op.create_check_constraint(
        "ck_memory_category",
        "memories",
        "category IN ('preference', 'fact', 'goal', 'other', 'reflection')",
    )


def downgrade() -> None:
    # 注意：若已写入 reflection 行，恢复旧 CHECK 会失败；降级前先处理这些行
    op.drop_constraint("ck_memory_category", "memories", type_="check")
    op.create_check_constraint(
        "ck_memory_category",
        "memories",
        "category IN ('preference', 'fact', 'goal', 'other')",
    )
    op.drop_constraint("ck_memory_access_count", "memories", type_="check")
    op.drop_constraint("ck_memory_importance", "memories", type_="check")
    op.drop_column("memories", "ref_period")
    op.drop_column("memories", "ref_trade_id")
    op.drop_column("memories", "archived_at")
    op.drop_column("memories", "access_count")
    op.drop_column("memories", "importance")