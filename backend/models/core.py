"""核心基础表：用户鉴权与持仓账本。"""
from datetime import datetime
from sqlalchemy import Column, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint

from database import base


# 用户表：P4 权限边界。token 只存 sha256，明文仅存在于环境变量
class User(base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(50), unique=True, nullable=False)
    token_hash = Column(
        String(64), unique=True, nullable=False, index=True, comment="APP_TOKEN 的 sha256；不存明文"
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {"id": self.id, "name": self.name, "created_at": self.created_at}


# 持仓表：字段对齐前端 portfolio.tsx 里的数据
class Holding(base):
    __tablename__ = "holdings"
    __table_args__ = (
        UniqueConstraint("user_id", "code", name="uq_holding_user_code"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)  # 自增主键：记录录入顺序，作为稳定排序键
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(6), nullable=False)                    # 股票代码：同一用户内唯一
    name = Column(String(50), nullable=False)                   # 股票名称
    quantity = Column(Integer, nullable=False)                  # 持股数量（股）
    cost_price = Column(Numeric(10, 2), nullable=False)         # 成本价
    current_price = Column(Numeric(10, 2), nullable=False)      # 现价

    def to_dict(self):
        return {
            "code": self.code,
            "name": self.name,
            "quantity": self.quantity,
            # Numeric 列在 Python 中是 Decimal，转 float 才能被 JSON 序列化
            "cost_price": float(self.cost_price),
            "current_price": float(self.current_price),
        }
