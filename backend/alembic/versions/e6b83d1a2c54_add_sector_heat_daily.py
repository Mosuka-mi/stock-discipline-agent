"""add sector_heat_daily

Revision ID: e6b83d1a2c54
Revises: d5a72c9f4e10
Create Date: 2026-12-03

外部接口不稳定，热度数据落库做备用；读的时候数据库优先、快照文件兜底。
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "e6b83d1a2c54"
down_revision = "d5a72c9f4e10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sector_heat_daily",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=6), nullable=False),
        sa.Column("as_of", sa.Date(), nullable=False),
        sa.Column("sector", sa.String(length=50), nullable=False),
        sa.Column("source", sa.String(length=30), nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code", "as_of", name="uq_sector_heat_code_date"),
    )
    op.create_index("ix_sector_heat_daily_asof", "sector_heat_daily", ["as_of"])


def downgrade() -> None:
    op.drop_index("ix_sector_heat_daily_asof", table_name="sector_heat_daily")
    op.drop_table("sector_heat_daily")
