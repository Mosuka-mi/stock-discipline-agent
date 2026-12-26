"""对话、长期记忆、可观测台账与写安全确认表。"""
from datetime import datetime
from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, SmallInteger, String, Text, text,
)
from sqlalchemy.dialects.postgresql import JSONB

from database import base


class Conversation(base):
    __tablename__ = "conversations"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(50), nullable=False)
    created_at = Column(
        String, nullable=False, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    )
    # B2 滚动摘要：只服务"喂给模型的视图"，messages 表原文不动
    summary = Column(
        Text, nullable=True, comment="本会话较早内容的压缩摘要（原文已折叠，仍完整保留在 messages 表）"
    )
    summary_upto_message_id = Column(
        Integer, nullable=True, comment="已折进摘要的最后一条消息 id（游标）；NULL=尚未折叠。按消息 id 记，与列表长度无关"
    )

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "created_at": self.created_at,
        }


class Message(base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_message_role"),
        CheckConstraint(
            "status IN ('streaming', 'completed', 'interrupted', 'failed')", name="ck_message_status"
        ),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(
        Integer,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="对话ID，关联 conversations 表的主键",
    )
    role = Column(String(10), nullable=False)
    content = Column(Text, nullable=False)
    status = Column(
        String(12),
        nullable=False,
        default="completed",
        server_default="completed",
        comment="消息状态：streaming/completed/interrupted/failed",
    )
    client_msg_id = Column(
        String(64), nullable=True, unique=True, comment="客户端消息幂等键：防重复提交；助手消息为 NULL"
    )
    latency_ms = Column(Integer, nullable=True, comment="端到端耗时（毫秒）：从请求进入生成器到流结束")
    first_token_ms = Column(Integer, nullable=True, comment="首字延迟（毫秒）：第一个正文片段到达前端的时间")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "conversation_id": self.conversation_id,
            "role": self.role,
            "content": self.content,
            "status": self.status,
            "created_at": self.created_at,
            "client_msg_id": self.client_msg_id,
            "latency_ms": self.latency_ms,
            "first_token_ms": self.first_token_ms,
        }


class Memory(base):
    __tablename__ = "memories"
    __table_args__ = (
        CheckConstraint(
            "category IN ('preference', 'fact', 'goal', 'other', 'reflection')",
            name="ck_memory_category",
        ),
        CheckConstraint("importance >= 0 AND importance <= 100", name="ck_memory_importance"),
        CheckConstraint("access_count >= 0", name="ck_memory_access_count"),
        Index(
            "ix_memories_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    content = Column(Text, nullable=False, comment="记忆内容：一条长期有效的事实/偏好，第三人称描述用户")
    category = Column(
        String(20),
        nullable=False,
        default="fact",
        server_default="fact",
        comment="类别：preference/fact/goal/other/reflection",
    )
    source_conversation_id = Column(Integer, nullable=True, comment="来源会话 id，便于追溯；工具记录时可空")
    embedding = Column(Vector(1024), nullable=True, comment="内容向量（text-embedding-v4，1024 维）：语义召回用")
    embedding_model = Column(
        String(64), nullable=True, comment="生成该向量的模型名：换模型后旧向量需重建，不能混用"
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    last_used_at = Column(DateTime, nullable=True, comment="最近一次被召回注入的时间：用于记忆生命周期治理")
    importance = Column(
        SmallInteger, nullable=False, default=50, server_default="50", comment="基础重要性 0-100：类别决定"
    )
    access_count = Column(
        Integer, nullable=False, default=0, server_default="0", comment="被语义召回并注入 prompt 的次数"
    )
    archived_at = Column(DateTime, nullable=True, comment="软归档时间：非空则不参与召回，也不参与冲突替换")
    ref_trade_id = Column(Integer, nullable=True, comment="reflection 关联的 trade_logs.id（可空）")
    ref_period = Column(String(32), nullable=True, comment="reflection 关联周期，如 2026-W49（可空）")

    def to_dict(self):
        return {
            "id": self.id,
            "content": self.content,
            "category": self.category,
            "source_conversation_id": self.source_conversation_id,
            "embedding_model": self.embedding_model,
            "created_at": self.created_at,
            "last_used_at": self.last_used_at,
            "importance": self.importance,
            "access_count": self.access_count,
            "archived_at": self.archived_at,
            "ref_trade_id": self.ref_trade_id,
            "ref_period": self.ref_period,
        }


class ToolCall(base):
    __tablename__ = "tool_calls"
    __table_args__ = (
        CheckConstraint("status IN ('success', 'failed', 'interrupted')", name="ck_tool_call_status"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(
        Integer, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    message_id = Column(
        Integer, ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tool_name = Column(String(50), nullable=False)
    args = Column(Text, nullable=True)
    result = Column(Text, nullable=True)
    status = Column(
        String(12),
        nullable=False,
        default="success",
        server_default="success",
        comment="success/interrupted/failed",
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    latency_ms = Column(Integer, nullable=True, comment="工具调用耗时（毫秒）")
    request_id = Column(String(64), nullable=True, comment="一次聊天请求的追踪 id")

    def to_dict(self):
        return {
            "id": self.id,
            "conversation_id": self.conversation_id,
            "message_id": self.message_id,
            "tool_name": self.tool_name,
            "args": self.args,
            "result": self.result,
            "status": self.status,
            "created_at": self.created_at,
            "latency_ms": self.latency_ms,
            "request_id": self.request_id,
        }


class LlmCall(base):
    """每次 LLM 调用的成本明细：一次问答可能包含多次工具判断 + 一次最终回答。"""

    __tablename__ = "llm_calls"
    __table_args__ = (
        CheckConstraint(
            "phase IN ('tool', 'answer', 'summary', 'fast_path', "
            "'postmortem', 'weekly', 'monthly', 'conflict', 'embedding', 'fact_extract')",
            name="ck_llm_call_phase",
        ),
        Index("ix_llm_calls_user_created", "user_id", "created_at"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    conversation_id = Column(
        Integer, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    message_id = Column(
        Integer, ForeignKey("messages.id", ondelete="CASCADE"), nullable=True, index=True
    )
    phase = Column(
        String(12),
        nullable=False,
        comment="tool/answer/summary/fast_path/postmortem/weekly/monthly/conflict/embedding/fact_extract",
    )
    route = Column(
        String(30),
        nullable=True,
        comment="quote_direct / agent / postmortem / weekly / monthly / memory_conflict / embedding",
    )
    request_id = Column(String(64), nullable=True, comment="一次请求的追踪 id")
    model = Column(String(50), nullable=False)
    prompt_tokens = Column(Integer, nullable=True, comment="输入 tokens（服务端未返回时为 NULL）")
    completion_tokens = Column(Integer, nullable=True, comment="输出 tokens")
    total_tokens = Column(Integer, nullable=True)
    cached_tokens = Column(
        Integer,
        nullable=True,
        comment="prompt 命中前缀缓存的 tokens（服务端未返回时为 NULL）：衡量 system+历史 前缀的缓存命中",
    )
    latency_ms = Column(Integer, nullable=True, comment="本次 LLM 调用耗时（毫秒）")
    first_token_ms = Column(Integer, nullable=True, comment="流式首字延迟（毫秒），仅 answer 阶段")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "conversation_id": self.conversation_id,
            "message_id": self.message_id,
            "phase": self.phase,
            "route": self.route,
            "request_id": self.request_id,
            "model": self.model,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "latency_ms": self.latency_ms,
            "first_token_ms": self.first_token_ms,
            "created_at": self.created_at,
        }


class PendingAction(base):
    """写操作的待确认状态：模型提出 → 用户确认 → 才真正执行。"""

    __tablename__ = "pending_actions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'executing', 'executed', 'cancelled', 'expired', 'failed')",
            name="ck_pending_action_status",
        ),
        Index("ix_pending_actions_user_created", "user_id", "created_at"),
        Index(
            "ux_pending_actions_idempotency_active",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text(
                "idempotency_key IS NOT NULL AND status IN ('pending','executing')"
            ),
        ),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    conversation_id = Column(
        Integer, ForeignKey("conversations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    message_id = Column(
        Integer, ForeignKey("messages.id", ondelete="CASCADE"), nullable=True, index=True
    )
    tool_name = Column(String(50), nullable=False)
    args = Column(JSONB, nullable=False, comment="模型给出的实参：确认后原样执行，不允许二次编辑")
    preview = Column(Text, nullable=False, comment="给用户看的一句话：确认前必须能看懂要做什么")
    status = Column(String(12), nullable=False, default="pending", server_default="pending")
    idempotency_key = Column(String(64), nullable=True, comment="sha256(tool+canonical args)：活跃提案唯一")
    result = Column(JSONB, nullable=True, comment="执行结果或失败原因；取消/过期时为空")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    started_at = Column(DateTime, nullable=True, comment="进入 executing 的时间，用于崩溃恢复判断")
    resolved_at = Column(DateTime, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "tool_name": self.tool_name,
            "args": self.args,
            "preview": self.preview,
            "status": self.status,
            "result": self.result,
            "idempotency_key": self.idempotency_key,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S") if self.created_at else None,
            "started_at": self.started_at.strftime("%Y-%m-%d %H:%M:%S") if self.started_at else None,
            "resolved_at": self.resolved_at.strftime("%Y-%m-%d %H:%M:%S") if self.resolved_at else None,
        }
