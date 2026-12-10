"""trade_logs 增加审计链：audit_seq / prev_hash / record_hash。

冻结字段的哈希链：record_hash = SHA256(prev_hash + SHA256(payload))。
迁移只加列和唯一索引；存量行回填在 scripts/backfill_trade_audit.py
（链由冻结字段决定，回填幂等）。

Revision ID: d4f7a2c8e1b3
Revises: c9e2f4a7b1d6
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "d4f7a2c8e1b3"
down_revision = "c9e2f4a7b1d6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "trade_logs",
        sa.Column("audit_seq", sa.BigInteger(), nullable=True, comment="用户内链序号，从 1 开始"),
    )
    op.add_column(
        "trade_logs",
        sa.Column(
            "prev_hash",
            sa.String(length=64),
            nullable=True,
            comment="上一条的 record_hash；第一条为 64 个 0",
        ),
    )
    op.add_column(
        "trade_logs",
        sa.Column(
            "record_hash",
            sa.String(length=64),
            nullable=True,
            comment="SHA256(prev_hash + SHA256(payload))",
        ),
    )
    # 同一用户内序号唯一：并发写同一用户时，后到的那笔直接失败，不会静默产生两条 seq=1
    op.create_index(
        "ux_trade_logs_user_audit_seq",
        "trade_logs",
        ["user_id", "audit_seq"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ux_trade_logs_user_audit_seq", table_name="trade_logs")
    op.drop_column("trade_logs", "record_hash")
    op.drop_column("trade_logs", "prev_hash")
    op.drop_column("trade_logs", "audit_seq")