"""add stock facts and document extraction ledger

- documents 增加 doc_type（report=研报 / notice=公告）
- 新增 stock_facts：公告结构化事实（带原文引用与来源）
- 新增 document_extractions：每个文档的抽取幂等账本
- llm_calls 允许 phase='fact_extract'

Revision ID: e5f9c2a7b3d1
Revises: d4a1b7c9e2f8
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "e5f9c2a7b3d1"
down_revision = "d4a1b7c9e2f8"
branch_labels = None
depends_on = None

PHASES = (
    "tool", "answer", "summary", "fast_path", "postmortem", "weekly",
    "monthly", "conflict", "embedding", "fact_extract",
)


def upgrade() -> None:
    op.add_column("documents", sa.Column("doc_type", sa.String(length=12), nullable=True))

    op.create_table(
        "stock_facts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("stock_code", sa.String(length=6), nullable=False),
        sa.Column("stock_name", sa.String(length=50), nullable=True),
        sa.Column(
            "document_id", sa.Integer(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("fact_key", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("period", sa.String(length=32), nullable=True),
        sa.Column("period_basis", sa.String(length=16), nullable=True),
        sa.Column("metric", sa.String(length=64), nullable=True),
        sa.Column("value", sa.Numeric(18, 4), nullable=True),
        sa.Column("unit", sa.String(length=16), nullable=True),
        sa.Column("yoy_pct", sa.Numeric(10, 2), nullable=True),
        sa.Column("qoq_pct", sa.Numeric(10, 2), nullable=True),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("evidence_quote", sa.Text(), nullable=False),
        sa.Column("importance", sa.SmallInteger(), nullable=False, server_default="50"),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("source_title", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("extractor_version", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('active', 'superseded')", name="ck_stock_fact_status"),
        sa.UniqueConstraint("document_id", "fact_key", name="uq_stock_fact_doc_key"),
    )
    op.create_index(op.f("ix_stock_facts_stock_code"), "stock_facts", ["stock_code"])
    op.create_index(op.f("ix_stock_facts_document_id"), "stock_facts", ["document_id"])
    op.create_index("ix_stock_facts_code_published", "stock_facts", ["stock_code", "published_at"])

    op.create_table(
        "document_extractions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "document_id", sa.Integer(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, unique=True,
        ),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("fact_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("extractor_version", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('extracted', 'skipped', 'failed')",
            name="ck_document_extraction_status",
        ),
    )

    op.drop_constraint("ck_llm_call_phase", "llm_calls", type_="check")
    phases = ", ".join(f"'{p}'" for p in PHASES)
    op.create_check_constraint("ck_llm_call_phase", "llm_calls", f"phase IN ({phases})")


def downgrade() -> None:
    op.drop_constraint("ck_llm_call_phase", "llm_calls", type_="check")
    old_phases = (
        "tool", "answer", "summary", "fast_path", "postmortem", "weekly",
        "monthly", "conflict", "embedding",
    )
    phases = ", ".join(f"'{p}'" for p in old_phases)
    op.create_check_constraint("ck_llm_call_phase", "llm_calls", f"phase IN ({phases})")

    op.drop_table("document_extractions")
    op.drop_index("ix_stock_facts_code_published", table_name="stock_facts")
    op.drop_index(op.f("ix_stock_facts_document_id"), table_name="stock_facts")
    op.drop_index(op.f("ix_stock_facts_stock_code"), table_name="stock_facts")
    op.drop_table("stock_facts")
    op.drop_column("documents", "doc_type")
