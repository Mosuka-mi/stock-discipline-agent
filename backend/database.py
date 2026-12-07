import os
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

load_dotenv()   
DATABASE_URL = os.getenv("DATABASE_URL")
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,   # 借出前验货：死连接自动换新
    pool_recycle=3600,    # 连接寿命 1 小时：到期强制换新
)
base = declarative_base()
session = sessionmaker(bind=engine)

