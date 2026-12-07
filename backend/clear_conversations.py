import sys
sys.path.insert(0, r"d:/股票agent/backend")
from database import engine
from sqlalchemy import text

with engine.begin() as conn:
    conn.execute(text("TRUNCATE TABLE messages, conversations RESTART IDENTITY CASCADE"))
print("conversations / messages 已清空")
