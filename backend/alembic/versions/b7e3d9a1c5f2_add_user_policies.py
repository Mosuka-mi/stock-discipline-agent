"""user_policies 表 + trade_logs 增加 policy_version / policy_hash。

密封策略：每个用户一条不可变的阈值版本链（修改 = 插入新版本）。
流水记录当次评分引用的版本与指纹，历史不随配置变化。
存量流水的 policy_hash 用 scripts/backfill_trade_policy.py 回填；
policy_version 只在阈值等于默认策略时补 0，其余保持 NULL（当时没有版本可引用）。

Revision ID: b7e3d9a1c5f2
Revises: d4f7a2c8e1b3
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "b7e3d9a1c5f2"
down_revision = "d4f7a2c8e1b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_policies",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False, comment="从 1 开始；0 保留给默认策略"),
        sa.Column(
            "thresholds",
            postgresql.JSONB(),
            nullable=False,
            comment="完整生效阈值，与 Review.thresholds 同口径（含 budget_* 扁平键）",
        ),
        sa.Column(
            "policy_hash",
            sa.String(length=64),
            nullable=False,
            comment="SHA256(canonical_json({ruleset_version, thresholds}))",
        ),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("user_id", "version", name="uq_user_policy_version"),
    )
    op.create_index("ix_user_policies_user_id", "user_policies", ["user_id"])

    op.add_column(
        "trade_logs",
        sa.Column(
            "policy_version",
            sa.Integer(),
            nullable=True,
            comment="生效的用户策略版本，0 为默认策略",
        ),
    )
    op.add_column(
        "trade_logs",
        sa.Column(
            "policy_hash",
            sa.String(length=64),
            nullable=True,
            comment="策略指纹：SHA256(规则集版本 + 阈值快照)",
        ),
    )


def downgrade() -> None:
    op.drop_column("trade_logs", "policy_hash")
    op.drop_column("trade_logs", "policy_version")
    op.drop_index("ix_user_policies_user_id", table_name="user_policies")
    op.drop_table("user_policies")