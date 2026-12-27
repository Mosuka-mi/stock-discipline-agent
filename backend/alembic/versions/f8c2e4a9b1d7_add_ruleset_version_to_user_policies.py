"""user_policies 增加 ruleset_version 列（存量自定义策略锁定为 v1）。

存量用户的密封策略均是在 rules-v1 下生成并计算 policy_hash 的；
升级到 rules-v2 前必须显式记录 ruleset_version，确保历史指纹与历史流水完全一致。

Revision ID: f8c2e4a9b1d7
Revises: e5f9c2a7b3d1
Create Date: 2026-12-27
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "f8c2e4a9b1d7"
down_revision = "e5f9c2a7b3d1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_policies",
        sa.Column(
            "ruleset_version",
            sa.String(length=16),
            nullable=False,
            server_default="v1",
            comment="策略绑定的规则集版本（v1 / v2）",
        ),
    )


def downgrade() -> None:
    op.drop_column("user_policies", "ruleset_version")
