import os
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

load_dotenv()   


def normalize_db_url(url: str) -> str:
    """统一成 `postgresql+psycopg://`：托管平台的注入值常是 `postgresql://`，
    SQLAlchemy 会去找 psycopg2，而本项目装的是 psycopg 3。"""
    url = (url or "").strip()
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    return url


DATABASE_URL = normalize_db_url(os.getenv("DATABASE_URL", ""))
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,   # 借出前验货：死连接自动换新
    pool_recycle=3600,    # 连接寿命 1 小时：到期强制换新
)
base = declarative_base()
session = sessionmaker(bind=engine)

