"""摘要游标改按消息 id 记 + llm_calls 增加 summary 阶段与 cached_tokens。

- conversations.summary_msg_count（按条数记游标）删除：历史改由服务端从库重建后，
  条数游标对不上两种历史长度（普通发送带失败答复、重试时过滤），按消息 id 记才稳。
- 旧摘要不再换算：游标为 NULL 时按"未折叠"处理，原文都在 messages 表，下次折叠时重写。
- llm_calls.phase 增加 summary：摘要调用的成本原先漏记，配额统计不到。
- llm_calls.cached_tokens：记录 prompt 命中前缀缓存的 tokens，用数据验证"前缀缓存命中"。

Revision ID: e1f4a6b8c3d7
Revises: c4e91b7a2f68
Create Date: 2026-12-07
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "e1f4a6b8c3d7"
down_revision = "c4e91b7a2f68"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "summary_upto_message_id",
            sa.Integer(),
            nullable=True,
            comment="已折进摘要的最后一条消息 id（游标）；NULL=尚未折叠。按消息 id 记，与列表长度无关",
        ),
    )
    op.drop_column("conversations", "summary_msg_count")

    op.add_column(
        "llm_calls",
        sa.Column(
            "cached_tokens",
            sa.Integer(),
            nullable=True,
            comment="prompt 命中前缀缓存的 tokens（服务端未返回时为 NULL）：衡量 system+历史 前缀的缓存命中",
        ),
    )
    # phase 的 CHECK 约束扩一个 summary
    op.drop_constraint("ck_llm_call_phase", "llm_calls", type_="check")
    op.create_check_constraint(
        "ck_llm_call_phase",
        "llm_calls",
        "phase IN ('tool', 'answer', 'summary')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_llm_call_phase", "llm_calls", type_="check")
    op.create_check_constraint("ck_llm_call_phase", "llm_calls", "phase IN ('tool', 'answer')")
    op.drop_column("llm_calls", "cached_tokens")
    op.add_column(
        "conversations",
        sa.Column("summary_msg_count", sa.Integer(), nullable=True, comment="摘要已覆盖的历史消息条数（增量折叠的游标）"),
    )
    op.drop_column("conversations", "summary_upto_message_id")
