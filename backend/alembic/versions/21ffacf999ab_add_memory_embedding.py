"""add memory embedding

Revision ID: 21ffacf999ab
Revises: 7522055bfbc0
Create Date: 2026-11-16 22:43:19.911761

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '21ffacf999ab'
down_revision: Union[str, Sequence[str], None] = '7522055bfbc0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # 1) 扩展必须先于向量列存在（pgvector 镜像里已自带，这里确保安装到本库）
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # 2) 向量列：1024 维对应 text-embedding-v4 的实测输出；可空 → 存量记忆先留空，B4 回填
    op.execute("ALTER TABLE memories ADD COLUMN embedding vector(1024)")
    op.execute(
        "COMMENT ON COLUMN memories.embedding IS "
        "'内容向量（text-embedding-v4，1024 维）：语义召回用'"
    )
    # 3) HNSW 近似最近邻索引（余弦距离）：召回查询不用全表扫描
    op.execute(
        "CREATE INDEX ix_memories_embedding_hnsw ON memories "
        "USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP INDEX IF EXISTS ix_memories_embedding_hnsw")
    op.execute("ALTER TABLE memories DROP COLUMN IF EXISTS embedding")
    # 不删扩展：vector 可能被其他表/索引共用，卸载由 DBA 决定
