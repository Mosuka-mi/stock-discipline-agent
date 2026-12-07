"""add trade_logs

Revision ID: 3b7c1f90a2e4
Revises: ad07192e8d79
Create Date: 2026-12-02

交易流水表：每笔交易连同当时的纪律评分一起冻结。
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "3b7c1f90a2e4"
down_revision = "ad07192e8d79"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trade_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=6), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("side", sa.String(length=4), nullable=False, comment="buy/sell"),
        sa.Column("price", sa.Numeric(precision=10, scale=2), nullable=False, comment="成交价"),
        sa.Column("qty", sa.Integer(), nullable=False, comment="成交数量（股）"),
        sa.Column("ts", sa.DateTime(), nullable=False, comment="成交时间（本地时间 Asia/Shanghai，不带时区）"),
        sa.Column("reason", sa.Text(), nullable=True, comment="用户原话，不润色"),
        sa.Column("day_change", sa.Numeric(precision=6, scale=2), nullable=True, comment="当日涨跌幅 %"),
        sa.Column("ma20_dev", sa.Numeric(precision=6, scale=2), nullable=True, comment="距 MA20 偏离 %"),
        sa.Column("ma250_dev", sa.Numeric(precision=6, scale=2), nullable=True, comment="距年线偏离 %"),
        sa.Column("day_high", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("day_low", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("verdict", sa.String(length=12), nullable=True, comment="ok/risky/violation"),
        sa.Column("hits", postgresql.JSONB(astext_type=sa.Text()), nullable=True,
                  comment="规则命中明细，周报按 rule 字段聚合违规分布"),
        sa.Column("ruleset_version", sa.String(length=16), nullable=True),
        sa.Column("thresholds", postgresql.JSONB(astext_type=sa.Text()), nullable=True,
                  comment="本次生效的阈值：事后能解释『当时为什么是这个分』"),
        sa.Column("pnl_pct", sa.Numeric(precision=6, scale=2), nullable=True,
                  comment="相对持仓成本价的盈亏 %"),
        sa.Column("hold_days", sa.Integer(), nullable=True,
                  comment="持有天数：由同代码最早买入流水推算，无流水时为 NULL"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("side IN ('buy', 'sell')", name="ck_trade_log_side"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_trade_logs_user_id", "trade_logs", ["user_id"], unique=False)
    op.create_index("ix_trade_logs_user_ts", "trade_logs", ["user_id", "ts"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_trade_logs_user_ts", table_name="trade_logs")
    op.drop_index("ix_trade_logs_user_id", table_name="trade_logs")
    op.drop_table("trade_logs")
