"""add watch_targets and link columns

Revision ID: c7d8e9f0a1b2
Revises: b1f4c2d9a7e3
Create Date: 2026-11-29
"""
from alembic import op
import sqlalchemy as sa

revision = "c7d8e9f0a1b2"
down_revision = "b1f4c2d9a7e3"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "watch_targets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=6), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("interval_minutes", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("last_run_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "code", name="uq_watch_user_code"),
    )
    op.create_index("ix_watch_targets_user_id", "watch_targets", ["user_id"])

    op.add_column("documents", sa.Column("stock_code", sa.String(length=6), nullable=True))
    op.create_index("ix_documents_stock_code", "documents", ["stock_code"])

    op.add_column("ingest_jobs", sa.Column("target_id", sa.Integer(), nullable=True))
    op.add_column("ingest_jobs", sa.Column("doc_type", sa.String(length=12), nullable=True))
    op.create_foreign_key(
        "fk_ingest_jobs_target_id", "ingest_jobs", "watch_targets",
        ["target_id"], ["id"], ondelete="SET NULL",
    )
    op.create_index("ix_ingest_jobs_target_id", "ingest_jobs", ["target_id"])


def downgrade():
    op.drop_index("ix_ingest_jobs_target_id", table_name="ingest_jobs")
    op.drop_constraint("fk_ingest_jobs_target_id", "ingest_jobs", type_="foreignkey")
    op.drop_column("ingest_jobs", "doc_type")
    op.drop_column("ingest_jobs", "target_id")
    op.drop_index("ix_documents_stock_code", table_name="documents")
    op.drop_column("documents", "stock_code")
    op.drop_index("ix_watch_targets_user_id", table_name="watch_targets")
    op.drop_table("watch_targets")
