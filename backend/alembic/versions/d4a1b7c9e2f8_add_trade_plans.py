"""add trade_plans: pre-trade discipline preflight plans

Revision ID: d4a1b7c9e2f8
Revises: f3b8c1d9e4a2
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "d4a1b7c9e2f8"
down_revision = "f3b8c1d9e4a2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trade_plans",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(length=6), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("side", sa.String(length=4), nullable=False),
        sa.Column("price", sa.Numeric(10, 2), nullable=False),
        sa.Column("qty", sa.Integer(), nullable=False),
        sa.Column("ts", sa.DateTime(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("position_pct_after", sa.Numeric(6, 2), nullable=True),
        sa.Column("position_auto", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("snapshot_date", sa.String(length=10), nullable=True),
        sa.Column("snapshot_stale", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("day_change", sa.Numeric(6, 2), nullable=True),
        sa.Column("ma20_dev", sa.Numeric(6, 2), nullable=True),
        sa.Column("ma250_dev", sa.Numeric(6, 2), nullable=True),
        sa.Column("day_high", sa.Numeric(10, 2), nullable=True),
        sa.Column("day_low", sa.Numeric(10, 2), nullable=True),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("verdict", sa.String(length=12), nullable=True),
        sa.Column("hits", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("rule_audit", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("near_misses", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("notes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("ruleset_version", sa.String(length=16), nullable=True),
        sa.Column("thresholds", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("policy_version", sa.Integer(), nullable=True),
        sa.Column("policy_hash", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="planned"),
        sa.Column(
            "pending_action_id", sa.Integer(),
            sa.ForeignKey("pending_actions.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.Column(
            "trade_log_id", sa.Integer(),
            sa.ForeignKey("trade_logs.id", ondelete="SET NULL"), nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("executed_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("side IN ('buy', 'sell')", name="ck_trade_plan_side"),
        sa.CheckConstraint(
            "status IN ('planned', 'executed', 'cancelled')", name="ck_trade_plan_status"
        ),
    )
    op.create_index(op.f("ix_trade_plans_user_id"), "trade_plans", ["user_id"])
    op.create_index("ix_trade_plans_user_created", "trade_plans", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_trade_plans_user_created", table_name="trade_plans")
    op.drop_index(op.f("ix_trade_plans_user_id"), table_name="trade_plans")
    op.drop_table("trade_plans")
