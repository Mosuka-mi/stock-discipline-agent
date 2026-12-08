"""trade_logs 增加 rule_audit：保存全部规则的命中/通过留痕。

命中项带 actual/limit，未命中项只记 pass；用于事后统计「离违规多近」，
不改变 score / verdict / hits 的任何语义。

Revision ID: c9e2f4a7b1d6
Revises: a3d8e5f1c2b9
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "c9e2f4a7b1d6"
down_revision = "a3d8e5f1c2b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "trade_logs",
        sa.Column(
            "rule_audit",
            postgresql.JSONB(),
            nullable=True,
            comment="全部规则的命中/通过留痕：命中项带 actual/limit，用于『离违规多近』分析",
        ),
    )


def downgrade() -> None:
    op.drop_column("trade_logs", "rule_audit")