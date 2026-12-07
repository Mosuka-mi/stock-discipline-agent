"""add trade_postmortems

Revision ID: d5a72c9f4e10
Revises: 9c4e2f81b6d3
Create Date: 2026-12-02

LLM 事后评价单独存一张表，和冻结的评分分开：
评分只由规则写；评价可以重跑、多版本，但永远不许回写 score / verdict。
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "d5a72c9f4e10"
down_revision = "9c4e2f81b6d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trade_postmortems",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("trade_log_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("evaluation", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("raw", sa.Text(), nullable=True),
        sa.Column("model", sa.String(length=100), nullable=True),
        sa.Column("prompt_hash", sa.String(length=64), nullable=True),
        sa.Column("data_as_of", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["trade_log_id"], ["trade_logs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("trade_log_id", name="uq_trade_postmortem_log"),
    )
    op.create_index("ix_trade_postmortems_user_id", "trade_postmortems", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_trade_postmortems_user_id", table_name="trade_postmortems")
    op.drop_table("trade_postmortems")
