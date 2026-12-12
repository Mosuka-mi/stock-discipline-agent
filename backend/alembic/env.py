import os
from pathlib import Path
from dotenv import load_dotenv
from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool

from alembic import context

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# 迁移优先走直连（Neon 的 pooler 做 DDL 容易碰到事务模式限制）；
# 没有 UNPOOLED 时退回 DATABASE_URL。scheme 统一成 psycopg 3。
from database import normalize_db_url

_migration_url = os.getenv("DATABASE_URL_UNPOOLED") or os.getenv("DATABASE_URL", "")
config.set_main_option("sqlalchemy.url", normalize_db_url(_migration_url))

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
from models import base
# target_metadata = mymodel.Base.metadata
target_metadata = base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    from alembic.script import ScriptDirectory
    from sqlalchemy import inspect

    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata
        )

        # 迁移链假设 pgvector / pg_trgm 已存在；托管库是全新的，
        # 在这里幂等建扩展，避免迁移在建 vector 列时失败。
        connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        connection.commit()

        # 全新库基线：迁移链的前几个迁移假定 conversations / messages / holdings
        # 是迁移之前就建好的（本地库如此）。全新托管库没有这些表，直接按当前
        # 模型建全量 schema，再把版本戳到 head（与本地库等价）。
        if "messages" not in inspect(connection).get_table_names():
            base.metadata.create_all(bind=connection)
            head = ScriptDirectory.from_config(config).get_current_head()
            connection.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS alembic_version "
                "(version_num VARCHAR(32) NOT NULL, "
                "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num))"
            )
            connection.exec_driver_sql("DELETE FROM alembic_version")
            connection.exec_driver_sql(
                f"INSERT INTO alembic_version (version_num) VALUES ('{head}')"
            )
            connection.commit()
            print(f"[alembic] 全新库：按模型建全量 schema，版本戳到 {head}")
            return

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
