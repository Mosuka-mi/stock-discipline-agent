"""add position_pct_after to trade_logs

Revision ID: 9c4e2f81b6d3
Revises: 7d1a4c9e5b02
Create Date: 2026-12-02

历史分位需要「当时这笔占总仓位多少」。之前只在评估时用过，没落库，
导致事后无法回答「30% 在你历史里算不算重仓」。
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "9c4e2f81b6d3"
down_revision = "7d1a4c9e5b02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "trade_logs",
        sa.Column(
            "position_pct_after",
            sa.Numeric(precision=6, scale=2),
            nullable=True,
            comment="该票成交后占总仓位 %：历史分位要用",
        ),
    )


def downgrade() -> None:
    op.drop_column("trade_logs", "position_pct_after")
