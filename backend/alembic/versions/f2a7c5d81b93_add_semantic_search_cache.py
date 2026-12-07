"""add semantic search cache

Revision ID: f2a7c5d81b93
Revises: e6b83d1a2c54
Create Date: 2026-12-05 17:20:00.000000

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'f2a7c5d81b93'
down_revision: Union[str, Sequence[str], None] = 'e6b83d1a2c54'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # 向量列可空：存量缓存行没有向量，只影响语义命中，精确命中照旧
    op.execute("ALTER TABLE search_cache ADD COLUMN embedding vector(1024)")
    op.execute(
        "COMMENT ON COLUMN search_cache.embedding IS "
        "'query 的向量：同一问题不同问法靠它命中同一条缓存'"
    )
    op.execute("ALTER TABLE search_cache ADD COLUMN embedding_model varchar(64)")
    op.execute(
        "COMMENT ON COLUMN search_cache.embedding_model IS "
        "'生成该向量的模型名：换模型后旧向量不能混用'"
    )
    op.execute(
        "CREATE INDEX ix_search_cache_embedding_hnsw ON search_cache "
        "USING hnsw (embedding vector_cosine_ops)"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP INDEX IF EXISTS ix_search_cache_embedding_hnsw")
    op.execute("ALTER TABLE search_cache DROP COLUMN IF EXISTS embedding_model")
    op.execute("ALTER TABLE search_cache DROP COLUMN IF EXISTS embedding")
