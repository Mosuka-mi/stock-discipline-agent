"""SQLAlchemy ORM 模型包（按领域拆分，保持 `from models import ...` 零破坏兼容）。"""
from database import base
from models.chat import Conversation, LlmCall, Memory, Message, PendingAction, ToolCall
from models.core import Holding, User
from models.knowledge import (
    Chunk,
    Document,
    DocumentExtraction,
    IngestJob,
    SearchCache,
    Source,
    StockFact,
    WatchTarget,
)
from models.trade import (
    MonthlyReport,
    SectorHeatDaily,
    TradeLog,
    TradeOutcome,
    TradePlan,
    TradePostmortem,
    UserPolicy,
    WeeklyReport,
)

__all__ = [
    "base",
    "User",
    "Holding",
    "Conversation",
    "Message",
    "Memory",
    "ToolCall",
    "LlmCall",
    "PendingAction",
    "Source",
    "Document",
    "StockFact",
    "DocumentExtraction",
    "Chunk",
    "IngestJob",
    "WatchTarget",
    "SearchCache",
    "TradeLog",
    "TradePlan",
    "UserPolicy",
    "TradeOutcome",
    "TradePostmortem",
    "WeeklyReport",
    "MonthlyReport",
    "SectorHeatDaily",
]
