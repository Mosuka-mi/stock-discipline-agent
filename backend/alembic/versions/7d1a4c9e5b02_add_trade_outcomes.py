"""add trade_outcomes

Revision ID: 7d1a4c9e5b02
Revises: 3b7c1f90a2e4
Create Date: 2026-12-02

后验收益表：与 trade_logs 分离，因为评分冻结、后验数据每天可能重算。
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "7d1a4c9e5b02"
down_revision = "3b7c1f90a2e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trade_outcomes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("trade_log_id", sa.Integer(), nullable=False, comment="一笔流水一行；重算时原地覆盖"),
        sa.Column("user_id", sa.Integer(), nullable=False, comment="冗余一份用户 id：周报按用户扫，省一次 join"),
        sa.Column("bars_after", sa.Integer(), nullable=False, comment="成交日之后还有多少根日K（决定哪些窗口可算）"),
        sa.Column("ret_t1", sa.Numeric(precision=6, scale=2), nullable=True, comment="成交价 → T+1 收盘 %"),
        sa.Column("ret_t3", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("ret_t5", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("ret_t20", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("max_dd_5", sa.Numeric(precision=6, scale=2), nullable=True,
                  comment="前 5 个交易日最低价相对成交价的最差表现 %"),
        sa.Column("bench_ret_t5", sa.Numeric(precision=6, scale=2), nullable=True,
                  comment="同期沪深300 涨跌 %"),
        sa.Column("excess_t5", sa.Numeric(precision=6, scale=2), nullable=True, comment="ret_t5 - bench_ret_t5"),
        sa.Column("window_complete", sa.Boolean(), server_default="false", nullable=False,
                  comment="是否已满 20 个交易日：为 false 时周报不应拿它做对比"),
        sa.Column("last_bar_date", sa.String(length=10), nullable=True, comment="已算到哪一天（YYYY-MM-DD）"),
        sa.Column("computed_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["trade_log_id"], ["trade_logs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("trade_log_id", name="uq_trade_outcome_log"),
    )
    op.create_index("ix_trade_outcomes_user_id", "trade_outcomes", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_trade_outcomes_user_id", table_name="trade_outcomes")
    op.drop_table("trade_outcomes")
