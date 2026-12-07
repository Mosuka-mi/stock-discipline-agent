"""add users and user_id isolation

Revision ID: 6a88921249fe
Revises: 97035621f2a0
Create Date: 2026-11-28 12:37:05.482326

"""
from typing import Sequence, Union

import hashlib
import os

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '6a88921249fe'
down_revision: Union[str, Sequence[str], None] = '97035621f2a0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# 与 auth.py 的 app_token() 保持一致
TOKEN_HASH = hashlib.sha256(os.getenv("APP_TOKEN", "demo-token").encode("utf-8")).hexdigest()


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('users',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name', sa.String(length=50), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False, comment='APP_TOKEN 的 sha256；不存明文'),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name')
    )
    op.create_index(op.f('ix_users_token_hash'), 'users', ['token_hash'], unique=True)

    # 1) 先建默认用户：所有存量数据都归它，避免加 NOT NULL 列时失败
    op.execute(
        sa.text(
            "INSERT INTO users (name, token_hash, created_at) "
            "VALUES ('demo', :h, now()) ON CONFLICT (name) DO NOTHING"
        ).bindparams(h=TOKEN_HASH)
    )

    # 2) 三张业务表：加可空列 → 回填 → 收紧为 NOT NULL → 建索引与外键
    for table in ("conversations", "holdings", "memories"):
        op.add_column(table, sa.Column('user_id', sa.Integer(), nullable=True))
        op.execute(
            sa.text(
                f"UPDATE {table} SET user_id = "
                "(SELECT id FROM users WHERE name = 'demo') WHERE user_id IS NULL"
            )
        )
        op.alter_column(table, 'user_id', nullable=False)
        op.create_index(op.f(f'ix_{table}_user_id'), table, ['user_id'], unique=False)
        op.create_foreign_key(
            f'fk_{table}_user_id', table, 'users', ['user_id'], ['id'], ondelete='CASCADE'
        )

    # 3) 持仓唯一键从「全局 code 唯一」改为「用户内 code 唯一」
    op.drop_constraint(op.f('uq_holdings_code'), 'holdings', type_='unique')
    op.create_unique_constraint('uq_holding_user_code', 'holdings', ['user_id', 'code'])

    op.add_column('memories', sa.Column('embedding_model', sa.String(length=64), nullable=True, comment='生成该向量的模型名：换模型后旧向量需重建，不能混用'))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('memories', 'embedding_model')
    op.drop_constraint('uq_holding_user_code', 'holdings', type_='unique')
    op.create_unique_constraint(op.f('uq_holdings_code'), 'holdings', ['code'])
    for table in ("memories", "holdings", "conversations"):
        op.drop_constraint(f'fk_{table}_user_id', table, type_='foreignkey')
        op.drop_index(op.f(f'ix_{table}_user_id'), table_name=table)
        op.drop_column(table, 'user_id')
    op.drop_index(op.f('ix_users_token_hash'), table_name='users')
    op.drop_table('users')
