"""orchestration governance: llm usage ledger, pending idempotency, request traces

- llm_calls 允许无会话/消息的独立调用，增加 user_id / route / request_id，扩展 phase
- pending_actions 增加 idempotency_key + 活跃提案部分唯一索引 + started_at
- tool_calls 增加 request_id

Revision ID: f3b8c1d9e4a2
Revises: a1c4e6f8b2d3
"""
from alembic import op
import sqlalchemy as sa

revision = "f3b8c1d9e4a2"
down_revision = "a1c4e6f8b2d3"
branch_labels = None
depends_on = None

NEW_PHASES = (
    "tool", "answer", "summary", "fast_path",
    "postmortem", "weekly", "monthly", "conflict", "embedding",
)


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("user_id", sa.Integer(), nullable=True))
    op.add_column("llm_calls", sa.Column("route", sa.String(length=30), nullable=True))
    op.add_column("llm_calls", sa.Column("request_id", sa.String(length=64), nullable=True))
    op.alter_column("llm_calls", "conversation_id", existing_type=sa.Integer(), nullable=True)
    op.alter_column("llm_calls", "message_id", existing_type=sa.Integer(), nullable=True)
    op.create_foreign_key(
        "fk_llm_calls_user_id", "llm_calls", "users", ["user_id"], ["id"], ondelete="CASCADE"
    )
    op.create_index(op.f("ix_llm_calls_user_id"), "llm_calls", ["user_id"])
    op.create_index("ix_llm_calls_user_created", "llm_calls", ["user_id", "created_at"])
    op.execute(
        "UPDATE llm_calls SET user_id = conversations.user_id "
        "FROM conversations WHERE llm_calls.conversation_id = conversations.id "
        "AND llm_calls.user_id IS NULL"
    )
    op.drop_constraint("ck_llm_call_phase", "llm_calls", type_="check")
    phases = ", ".join(f"'{p}'" for p in NEW_PHASES)
    op.create_check_constraint("ck_llm_call_phase", "llm_calls", f"phase IN ({phases})")

    op.add_column("tool_calls", sa.Column("request_id", sa.String(length=64), nullable=True))

    op.add_column("pending_actions", sa.Column("idempotency_key", sa.String(length=64), nullable=True))
    op.add_column("pending_actions", sa.Column("started_at", sa.DateTime(), nullable=True))
    op.create_index(
        "ux_pending_actions_idempotency_active",
        "pending_actions",
        ["user_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text(
            "idempotency_key IS NOT NULL AND status IN ('pending','executing')"
        ),
    )


def downgrade() -> None:
    op.drop_index("ux_pending_actions_idempotency_active", table_name="pending_actions")
    op.drop_column("pending_actions", "started_at")
    op.drop_column("pending_actions", "idempotency_key")
    op.drop_column("tool_calls", "request_id")
    op.drop_constraint("ck_llm_call_phase", "llm_calls", type_="check")
    op.create_check_constraint(
        "ck_llm_call_phase", "llm_calls", "phase IN ('tool', 'answer', 'summary')"
    )
    op.drop_index("ix_llm_calls_user_created", table_name="llm_calls")
    op.drop_index(op.f("ix_llm_calls_user_id"), table_name="llm_calls")
    op.drop_constraint("fk_llm_calls_user_id", "llm_calls", type_="foreignkey")
    op.alter_column("llm_calls", "message_id", existing_type=sa.Integer(), nullable=False)
    op.alter_column("llm_calls", "conversation_id", existing_type=sa.Integer(), nullable=False)
    op.drop_column("llm_calls", "request_id")
    op.drop_column("llm_calls", "route")
    op.drop_column("llm_calls", "user_id")
