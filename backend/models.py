from datetime import datetime
from sqlalchemy import (
    Column, Integer, SmallInteger, String, Numeric, DateTime, Date, Boolean, JSON,
    BigInteger, ForeignKey, Text, CheckConstraint, Index, UniqueConstraint, text,
)
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB
from database import base

# 用户表：P4 权限边界。token 只存 sha256，明文仅存在于环境变量
class User(base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(50), unique=True, nullable=False)
    token_hash = Column(String(64), unique=True, nullable=False, index=True, comment="APP_TOKEN 的 sha256；不存明文")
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
    quantity = Column(Integer, nullable=False)          # 持股数量（股）
    cost_price = Column(Numeric(10, 2), nullable=False)   # 成本价
    current_price = Column(Numeric(10, 2), nullable=False) # 现价

    def to_dict(self):
        return {
            "code": self.code,
            "name": self.name,
            "quantity": self.quantity,
            # Numeric 列在 Python 中是 Decimal，转 float 才能被 JSON 序列化
            "cost_price": float(self.cost_price),
            "current_price": float(self.current_price),
        }

class Conversation(base):
    __tablename__ = "conversations"
    id = Column(Integer, 
    primary_key=True, 
    autoincrement=True)  # 自增主键：记录录入顺序，作为稳定排序键
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(50), nullable=False)                   # 对话标题
    created_at = Column(String, nullable=False, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")) # 创建时间（默认自动填充）
    # B2 滚动摘要：只服务"喂给模型的视图"，messages 表原文不动
    summary = Column(Text, nullable=True, comment="本会话较早内容的压缩摘要（原文已折叠，仍完整保留在 messages 表）")
    summary_upto_message_id = Column(Integer, nullable=True, comment="已折进摘要的最后一条消息 id（游标）；NULL=尚未折叠。按消息 id 记，与列表长度无关")
    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "created_at": self.created_at,
        }
    
class Message(base):
    __tablename__ = "messages"
    # 约束放 __table_args__：数据库层限制 role 只允许两个值
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_message_role"),
        CheckConstraint("status IN ('streaming', 'completed', 'interrupted', 'failed')", name="ck_message_status"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)  
    conversation_id = Column(Integer, 
    ForeignKey("conversations.id", ondelete="CASCADE"),
    nullable= False,
    index=True,
    comment="对话ID，关联 conversations 表的主键",
    ) 
    role = Column(String(10), nullable=False)                  # 角色：user/assistant
    content = Column(Text, nullable=False)    
    status = Column(String(12), nullable=False, default="completed", server_default="completed", comment="消息状态：streaming/completed/interrupted/failed")              # 消息内容
    client_msg_id = Column(String(64), nullable=True, unique=True, comment="客户端消息幂等键：防重复提交；助手消息为 NULL")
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
            "client_msg_id": self.client_msg_id,  # 前端重试时要用原键重发 → 历史消息也要带上
            "latency_ms": self.latency_ms,
            "first_token_ms": self.first_token_ms,
        }

class Memory(base):
    __tablename__ = "memories"
    __table_args__ = (
        CheckConstraint( "category IN ('preference', 'fact', 'goal', 'other', 'reflection')" , name= "ck_memory_category" ),
        CheckConstraint("importance >= 0 AND importance <= 100", name="ck_memory_importance"),
        CheckConstraint("access_count >= 0", name="ck_memory_access_count"),
        # HNSW 索引必须在元数据里声明：否则 alembic 看不到它，会误判为"多余索引"要求删除
        Index("ix_memories_embedding_hnsw", "embedding",
              postgresql_using="hnsw", postgresql_ops={"embedding": "vector_cosine_ops"}),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)  
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    content = Column(Text, nullable= False , comment= "记忆内容：一条长期有效的事实/偏好，第三人称描述用户" )
    category = Column(String( 20 ), nullable= False , default= "fact" , server_default= "fact" , comment= "类别：preference/fact/goal/other/reflection" )
    source_conversation_id = Column(Integer, nullable= True , comment= "来源会话 id，便于追溯；工具记录时可空" )
    embedding = Column(Vector(1024), nullable=True, comment="内容向量（text-embedding-v4，1024 维）：语义召回用")
    embedding_model = Column(String(64), nullable=True, comment="生成该向量的模型名：换模型后旧向量需重建，不能混用")
    created_at = Column(DateTime, nullable= False , default=datetime.now) 
    last_used_at = Column(DateTime, nullable=True, comment="最近一次被召回注入的时间：用于记忆生命周期治理")
    # P1 复合排序与生命周期：importance 只存基础值，访问强化在排序时按对数计算，不改写它
    importance = Column(SmallInteger, nullable=False, default=50, server_default="50", comment="基础重要性 0-100：类别决定")
    access_count = Column(Integer, nullable=False, default=0, server_default="0", comment="被语义召回并注入 prompt 的次数")
    archived_at = Column(DateTime, nullable=True, comment="软归档时间：非空则不参与召回，也不参与冲突替换")
    ref_trade_id = Column(Integer, nullable=True, comment="reflection 关联的 trade_logs.id（可空）")
    ref_period = Column(String(32), nullable=True, comment="reflection 关联周期，如 2026-W49（可空）")
    def to_dict ( self ): 
        return { "id" : self . id , "content" : self .content, "category" : self .category, "source_conversation_id" : self .source_conversation_id, "embedding_model": self.embedding_model, "created_at" : self .created_at, "last_used_at" : self .last_used_at, "importance": self.importance, "access_count": self.access_count, "archived_at": self.archived_at, "ref_trade_id": self.ref_trade_id, "ref_period": self.ref_period,}

class ToolCall(base):
    __tablename__ = "tool_calls"
    __table_args__ = (
        CheckConstraint("status IN ('success', 'failed', 'interrupted')", name="ck_tool_call_status"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(
    Integer,
    ForeignKey("conversations.id", ondelete="CASCADE"),
    nullable=False,
    index=True,
    )
    message_id = Column(
    Integer,
    ForeignKey("messages.id", ondelete="CASCADE"),
    nullable=False,
    index=True,
    )
    tool_name = Column(String(50), nullable=False)
    args = Column(Text, nullable=True)
    result = Column(Text, nullable=True)
    status = Column(String(12), nullable=False, default="success", server_default="success", comment="success/interrupted/failed")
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
    """每次 LLM 调用的成本明细：一次问答可能包含多次工具判断 + 一次最终回答

    2026-12-15 起 conversation_id/message_id 可空：事后评价、周报/月报、记忆冲突、
    embedding 等非聊天入口也统一写这张表，用 user_id 归属用户。
    """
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
        Integer,
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    message_id = Column(
        Integer,
        ForeignKey("messages.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    phase = Column(String(12), nullable=False, comment="tool/answer/summary/fast_path/postmortem/weekly/monthly/conflict/embedding/fact_extract")
    route = Column(String(30), nullable=True, comment="quote_direct / agent / postmortem / weekly / monthly / memory_conflict / embedding")
    request_id = Column(String(64), nullable=True, comment="一次请求的追踪 id")
    model = Column(String(50), nullable=False)
    prompt_tokens = Column(Integer, nullable=True, comment="输入 tokens（服务端未返回时为 NULL）")
    completion_tokens = Column(Integer, nullable=True, comment="输出 tokens")
    total_tokens = Column(Integer, nullable=True)
    cached_tokens = Column(Integer, nullable=True, comment="prompt 命中前缀缓存的 tokens（服务端未返回时为 NULL）：衡量 system+历史 前缀的缓存命中")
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


# ---------------------------------------------------------------------------
# RAG：抓取源 / 文档 / 切片 / 抓取任务
# 知识库是公共数据，不按 user_id 隔离；写入仅由后台抓取任务完成
# ---------------------------------------------------------------------------

class Source(base):
    """抓取源：把“去哪儿抓、多久抓一次”做成配置，不写死在代码里"""
    __tablename__ = "sources"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(80), unique=True, nullable=False)
    kind = Column(String(40), nullable=False, default="eastmoney_report", comment="抓取器类型，对应 fetchers 里的实现")
    list_url = Column(Text, nullable=False)
    enabled = Column(Boolean, nullable=False, default=True, server_default="true")
    interval_minutes = Column(Integer, nullable=False, default=360, server_default="360")
    config = Column(JSON, nullable=True, comment="抓取器私有配置，如 qType/page_size")
    last_run_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "list_url": self.list_url,
            "enabled": self.enabled,
            "interval_minutes": self.interval_minutes,
            "config": self.config,
            "last_run_at": self.last_run_at,
            "created_at": self.created_at,
        }


class Document(base):
    """一篇抓取到的文章。url_hash 唯一：同一 URL 只保留一份，内容变化时原地更新"""
    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_published_at", "published_at"),
        Index("ix_documents_source_id", "source_id"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    source_id = Column(Integer, ForeignKey("sources.id", ondelete="SET NULL"), nullable=True)
    url = Column(Text, nullable=False)
    url_hash = Column(String(64), unique=True, nullable=False, comment="url 的 sha256，避免对 Text 建唯一索引")
    title = Column(Text, nullable=False)
    publisher = Column(String(120), nullable=True, comment="机构/媒体名称")
    stock_name = Column(String(50), nullable=True, comment="关联股票名，可空")
    stock_code = Column(String(6), nullable=True, index=True, comment="关联股票代码，盯盘按代码检索用")
    doc_type = Column(String(12), nullable=True, comment="report=研报，notice=公告；历史行可能为空")
    published_at = Column(DateTime, nullable=True)
    content = Column(Text, nullable=False, comment="清洗后的正文")
    content_hash = Column(String(64), nullable=False, comment="正文 sha256，用于判断是否需要重建切片")
    char_count = Column(Integer, nullable=False, default=0)
    status = Column(String(12), nullable=False, default="active", server_default="active", comment="active/failed")
    fetched_at = Column(DateTime, nullable=False, default=datetime.now)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    def to_dict(self, with_content: bool = False):
        data = {
            "id": self.id,
            "source_id": self.source_id,
            "url": self.url,
            "title": self.title,
            "publisher": self.publisher,
            "stock_name": self.stock_name,
            "stock_code": self.stock_code,
            "doc_type": self.doc_type,
            "published_at": self.published_at,
            "char_count": self.char_count,
            "status": self.status,
            "fetched_at": self.fetched_at,
        }
        if with_content:
            data["content"] = self.content
        return data


# ---------------------------------------------------------------------------
# 公告事实层：从公告原文抽取、经代码校验的结构化事实。
# 与 memories（用户级长期记忆）分开：事实是股票实体级、按期间/指标累积，
# 带原文引用与来源链接，供主 Agent 的 get_stock_facts 只读查询。
# ---------------------------------------------------------------------------
class StockFact(base):
    __tablename__ = "stock_facts"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'superseded')", name="ck_stock_fact_status"),
        UniqueConstraint("document_id", "fact_key", name="uq_stock_fact_doc_key"),
        Index("ix_stock_facts_code_published", "stock_code", "published_at"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    stock_code = Column(String(6), nullable=False, index=True)
    stock_name = Column(String(50), nullable=True)
    document_id = Column(
        Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fact_key = Column(String(64), nullable=False, comment="同一公告内事实去重键")
    event_type = Column(String(32), nullable=False, comment="earnings/guidance/buyback/holder_change/...")
    period = Column(String(32), nullable=True, comment="2026Q3 / 2026H1 / 2026-12-01 等")
    period_basis = Column(String(16), nullable=True, comment="单季 / 累计 / 时点")
    metric = Column(String(64), nullable=True, comment="归母净利润 / 营业收入 / 回购金额 ...")
    value = Column(Numeric(18, 4), nullable=True)
    unit = Column(String(16), nullable=True, comment="亿元 / 万元 / % / 元/股 ...")
    yoy_pct = Column(Numeric(10, 2), nullable=True)
    qoq_pct = Column(Numeric(10, 2), nullable=True)
    summary = Column(Text, nullable=False, comment="一句事实描述，不含投资建议")
    evidence_quote = Column(Text, nullable=False, comment="原文逐字引用，已通过子串校验")
    importance = Column(SmallInteger, nullable=False, default=50, server_default="50")
    source_url = Column(Text, nullable=False)
    source_title = Column(Text, nullable=True)
    published_at = Column(DateTime, nullable=True)
    extractor_version = Column(String(16), nullable=False, default="v1")
    status = Column(String(12), nullable=False, default="active", server_default="active")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    def to_dict(self):
        def _f(v):
            return float(v) if v is not None else None

        return {
            "id": self.id,
            "stock_code": self.stock_code,
            "stock_name": self.stock_name,
            "document_id": self.document_id,
            "event_type": self.event_type,
            "period": self.period,
            "period_basis": self.period_basis,
            "metric": self.metric,
            "value": _f(self.value),
            "unit": self.unit,
            "yoy_pct": _f(self.yoy_pct),
            "qoq_pct": _f(self.qoq_pct),
            "summary": self.summary,
            "evidence_quote": self.evidence_quote,
            "importance": self.importance,
            "source_url": self.source_url,
            "source_title": self.source_title,
            "published_at": self.published_at,
            "extractor_version": self.extractor_version,
            "status": self.status,
            "created_at": self.created_at,
        }


class DocumentExtraction(base):
    """公告抽取账本：同一文档 + 同一内容哈希只抽取一次；失败可重试。"""
    __tablename__ = "document_extractions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('extracted', 'skipped', 'failed')",
            name="ck_document_extraction_status",
        ),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    document_id = Column(
        Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    content_hash = Column(String(64), nullable=False)
    status = Column(String(12), nullable=False)
    fact_count = Column(Integer, nullable=False, default=0, server_default="0")
    error = Column(Text, nullable=True)
    extractor_version = Column(String(16), nullable=False, default="v1")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)


class Chunk(base):
    """检索的最小单位。向量与全文索引都建在这一层"""
    __tablename__ = "chunks"
    __table_args__ = (
        Index("ix_chunks_embedding_hnsw", "embedding",
              postgresql_using="hnsw", postgresql_ops={"embedding": "vector_cosine_ops"}),
        Index("ix_chunks_content_trgm", "content",
              postgresql_using="gin", postgresql_ops={"content": "gin_trgm_ops"}),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    document_id = Column(Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    idx = Column(Integer, nullable=False, comment="在文档内的序号，从 0 开始")
    content = Column(Text, nullable=False)
    char_count = Column(Integer, nullable=False, default=0)
    embedding = Column(Vector(1024), nullable=True, comment="内容向量；embedding 失败时留 NULL，不阻断入库")
    embedding_model = Column(String(64), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class IngestJob(base):
    """一次抓取任务的账本：统计与错误都落库，方便排查和前端展示"""
    __tablename__ = "ingest_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'success', 'partial', 'failed')",
            name="ck_ingest_job_status",
        ),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    source_id = Column(Integer, ForeignKey("sources.id", ondelete="SET NULL"), nullable=True)
    target_id = Column(Integer, ForeignKey("watch_targets.id", ondelete="SET NULL"), nullable=True, index=True,
                       comment="盯盘任务来源；全局源抓取时为 NULL")
    doc_type = Column(String(12), nullable=True, comment="report=研报，notice=公告；全局源抓取时为 NULL")
    status = Column(String(12), nullable=False, default="running", server_default="running")
    total = Column(Integer, nullable=False, default=0)
    created_count = Column(Integer, nullable=False, default=0)
    updated_count = Column(Integer, nullable=False, default=0)
    skipped_count = Column(Integer, nullable=False, default=0)
    failed_count = Column(Integer, nullable=False, default=0)
    error = Column(Text, nullable=True, comment="首个致命错误摘要")
    started_at = Column(DateTime, nullable=False, default=datetime.now)
    finished_at = Column(DateTime, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "source_id": self.source_id,
            "target_id": self.target_id,
            "doc_type": self.doc_type,
            "status": self.status,
            "total": self.total,
            "created_count": self.created_count,
            "updated_count": self.updated_count,
            "skipped_count": self.skipped_count,
            "failed_count": self.failed_count,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class WatchTarget(base):
    """盯盘目标：某个用户盯一只股票，定时抓它的研报与公告"""
    __tablename__ = "watch_targets"
    __table_args__ = (
        UniqueConstraint("user_id", "code", name="uq_watch_user_code"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(6), nullable=False)
    name = Column(String(50), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True, server_default="true")
    interval_minutes = Column(Integer, nullable=False, default=60, server_default="60")
    last_run_at = Column(DateTime, nullable=True, comment="上次抓取完成时间，调度按它判断是否到期")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "code": self.code,
            "name": self.name,
            "enabled": self.enabled,
            "interval_minutes": self.interval_minutes,
            "last_run_at": self.last_run_at,
            "created_at": self.created_at,
        }


class SearchCache(base):
    __tablename__ = "search_cache"
    __table_args__ = (
        UniqueConstraint("query_hash", name="uq_search_cache_query_hash"),
        # HNSW 必须在元数据里声明，否则 alembic 会把它当"多余索引"要求删除
        Index("ix_search_cache_embedding_hnsw", "embedding",
              postgresql_using="hnsw", postgresql_ops={"embedding": "vector_cosine_ops"}),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    query_hash = Column(String(64), nullable=False, comment="归一化 query 的 sha256")
    query = Column(Text, nullable=False)
    answer = Column(Text, nullable=False)
    searches = Column(JSON, nullable=False, default=list)      # 别让它是 None
    searches_count = Column(Integer, nullable=False, default=0)
    version = Column(String(32), nullable=False, default="v1") # 原写法 default=0 是 int 配 String
    hit_count = Column(Integer, nullable=False, default=0)
    # 语义缓存：同一问题的不同问法（措辞变了、hash 不同）靠向量近邻命中
    embedding = Column(Vector(1024), nullable=True, comment="query 的向量：语义命中的唯一依据")
    embedding_model = Column(String(64), nullable=True, comment="生成该向量的模型名：换模型后旧向量不能混用")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    last_hit_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=False, index=True)


class PendingAction(base):
    """写操作的待确认状态：模型提出 → 用户确认 → 才真正执行。

    为什么落库：确认可能隔几分钟、也可能刷新页面；内存态一重启就丢，
    用户点确认时无从判断这个动作还在不在。
    """
    __tablename__ = "pending_actions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'executing', 'executed', 'cancelled', 'expired', 'failed')",
            name="ck_pending_action_status",
        ),
        Index("ix_pending_actions_user_created", "user_id", "created_at"),
        Index(
            "ux_pending_actions_idempotency_active",
            "user_id", "idempotency_key",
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


# ---------------------------------------------------------------------------
# 交易流水：每笔交易连同「当时的」纪律评分一起冻结
# 评分存快照而不是事后重算：阈值和规则会变，历史分数不能跟着变
# ---------------------------------------------------------------------------
class TradeLog(base):
    __tablename__ = "trade_logs"
    __table_args__ = (
        CheckConstraint("side IN ('buy', 'sell')", name="ck_trade_log_side"),
        # 周报按「用户 + 时间区间」扫，这个复合索引是它的主查询路径
        Index("ix_trade_logs_user_ts", "user_id", "ts"),
        # 审计链：同一用户内序号唯一。并发下同序号插入直接失败，而不是静默断链
        Index("ux_trade_logs_user_audit_seq", "user_id", "audit_seq", unique=True),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(6), nullable=False)
    name = Column(String(50), nullable=False)
    side = Column(String(4), nullable=False, comment="buy/sell")
    price = Column(Numeric(10, 2), nullable=False, comment="成交价")
    qty = Column(Integer, nullable=False, comment="成交数量（股）")
    ts = Column(DateTime, nullable=False, comment="成交时间（本地时间 Asia/Shanghai，不带时区）")
    reason = Column(Text, nullable=True, comment="用户原话，不润色")

    # 下单当日行情快照：后验收益、复盘重算、周报归因都靠它
    day_change = Column(Numeric(6, 2), nullable=True, comment="当日涨跌幅 %")
    ma20_dev = Column(Numeric(6, 2), nullable=True, comment="距 MA20 偏离 %")
    ma250_dev = Column(Numeric(6, 2), nullable=True, comment="距年线偏离 %")
    day_high = Column(Numeric(10, 2), nullable=True)
    day_low = Column(Numeric(10, 2), nullable=True)
    position_pct_after = Column(Numeric(6, 2), nullable=True, comment="该票成交后占总仓位 %：历史分位要用")

    # 评分快照：写入后不再更新（改了阈值也不回写）
    score = Column(Integer, nullable=True)
    verdict = Column(String(12), nullable=True, comment="ok/risky/violation")
    hits = Column(JSONB, nullable=True, comment="规则命中明细，周报按 rule 字段聚合违规分布")
    ruleset_version = Column(String(16), nullable=True)
    thresholds = Column(JSONB, nullable=True, comment="本次生效的阈值：事后能解释『当时为什么是这个分』")
    rule_audit = Column(
        JSONB,
        nullable=True,
        comment="全部规则的命中/通过留痕：命中项带 actual/limit，用于『离违规多近』分析",
    )

    # 审计链：冻结字段的哈希链，事后可验证未被改动（算法见 trade_discipline.audit）
    audit_seq = Column(BigInteger, nullable=True, comment="用户内链序号，从 1 开始")
    prev_hash = Column(String(64), nullable=True, comment="上一条的 record_hash；第一条为 64 个 0")
    record_hash = Column(String(64), nullable=True, comment="SHA256(prev_hash + SHA256(payload))")

    # 密封策略：这笔评分引用的用户策略版本与指纹（0=内置默认策略；NULL=策略上线前的历史行）
    policy_version = Column(Integer, nullable=True, comment="生效的用户策略版本，0 为默认策略")
    policy_hash = Column(String(64), nullable=True, comment="策略指纹：SHA256(规则集版本 + 阈值快照)")

    # 只有卖出笔才有
    pnl_pct = Column(Numeric(6, 2), nullable=True, comment="相对持仓成本价的盈亏 %")
    hold_days = Column(Integer, nullable=True, comment="持有天数：由同代码最早买入流水推算，无流水时为 NULL")

    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "code": self.code,
            "name": self.name,
            "side": self.side,
            "price": float(self.price),
            "qty": self.qty,
            "ts": self.ts.strftime("%Y-%m-%d %H:%M:%S") if self.ts else None,
            "reason": self.reason,
            # Numeric 在 Python 里是 Decimal，出参统一转 float
            "day_change": float(self.day_change) if self.day_change is not None else None,
            "ma20_dev": float(self.ma20_dev) if self.ma20_dev is not None else None,
            "ma250_dev": float(self.ma250_dev) if self.ma250_dev is not None else None,
            "day_high": float(self.day_high) if self.day_high is not None else None,
            "day_low": float(self.day_low) if self.day_low is not None else None,
            "position_pct_after": float(self.position_pct_after) if self.position_pct_after is not None else None,
            "score": self.score,
            "verdict": self.verdict,
            "hits": self.hits,
            "ruleset_version": self.ruleset_version,
            "thresholds": self.thresholds,
            "rule_audit": self.rule_audit,
            "policy_version": self.policy_version,
            "policy_hash": self.policy_hash,
            "pnl_pct": float(self.pnl_pct) if self.pnl_pct is not None else None,
            "hold_days": self.hold_days,
            "created_at": self.created_at,
        }


# ---------------------------------------------------------------------------
# 盘前预检计划：成交前先预演一遍规则，确认后才转为真正的流水。
# 与 trade_logs 分开：计划可能被取消/过期，且评分基于计划时点的快照；
# 成交后通过 trade_log_id 回连，对比「计划分 vs 实际分」。
# ---------------------------------------------------------------------------
class TradePlan(base):
    __tablename__ = "trade_plans"
    __table_args__ = (
        CheckConstraint("side IN ('buy', 'sell')", name="ck_trade_plan_side"),
        CheckConstraint(
            "status IN ('planned', 'executed', 'cancelled')", name="ck_trade_plan_status"
        ),
        Index("ix_trade_plans_user_created", "user_id", "created_at"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(6), nullable=False)
    name = Column(String(50), nullable=False)
    side = Column(String(4), nullable=False, comment="buy/sell")
    price = Column(Numeric(10, 2), nullable=False)
    qty = Column(Integer, nullable=False)
    ts = Column(DateTime, nullable=False, comment="计划成交时间（本地时间 Asia/Shanghai）")
    reason = Column(Text, nullable=True)
    position_pct_after = Column(Numeric(6, 2), nullable=True)
    position_auto = Column(Boolean, nullable=False, default=False, server_default="false",
                           comment="仓位是否由持仓表估算；估算值成交时不固定")

    # 预检时点的行情快照与评分（冻结，便于事后对比）
    snapshot_date = Column(String(10), nullable=True)
    snapshot_stale = Column(Boolean, nullable=False, default=False, server_default="false")
    day_change = Column(Numeric(6, 2), nullable=True)
    ma20_dev = Column(Numeric(6, 2), nullable=True)
    ma250_dev = Column(Numeric(6, 2), nullable=True)
    day_high = Column(Numeric(10, 2), nullable=True)
    day_low = Column(Numeric(10, 2), nullable=True)
    score = Column(Integer, nullable=True)
    verdict = Column(String(12), nullable=True)
    hits = Column(JSONB, nullable=True)
    rule_audit = Column(JSONB, nullable=True)
    near_misses = Column(JSONB, nullable=True)
    notes = Column(JSONB, nullable=True)
    ruleset_version = Column(String(16), nullable=True)
    thresholds = Column(JSONB, nullable=True)
    policy_version = Column(Integer, nullable=True)
    policy_hash = Column(String(64), nullable=True)

    status = Column(String(12), nullable=False, default="planned", server_default="planned")
    pending_action_id = Column(
        Integer, ForeignKey("pending_actions.id", ondelete="SET NULL"), nullable=True,
        comment="转为待确认交易时的 pending_actions.id",
    )
    trade_log_id = Column(
        Integer, ForeignKey("trade_logs.id", ondelete="SET NULL"), nullable=True,
        comment="成交后关联的真实流水 id",
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    executed_at = Column(DateTime, nullable=True)


# ---------------------------------------------------------------------------
# 密封策略：每个用户一条不可变的阈值版本链。修改 = 插入新版本，旧版本永久保留。
# 版本 0 是内置默认策略，不落表；policy_hash 由 trade_discipline.policy 计算。
# ---------------------------------------------------------------------------
class UserPolicy(base):
    __tablename__ = "user_policies"
    __table_args__ = (
        UniqueConstraint("user_id", "version", name="uq_user_policy_version"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, nullable=False, comment="从 1 开始；0 保留给默认策略")
    thresholds = Column(
        JSONB,
        nullable=False,
        comment="完整生效阈值，与 Review.thresholds 同口径（含 budget_* 扁平键）",
    )
    policy_hash = Column(
        String(64), nullable=False, comment="SHA256(canonical_json({ruleset_version, thresholds}))"
    )
    note = Column(String(200), nullable=True, comment="为什么改，例如『追高线从 5 调到 6』")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "version": self.version,
            "policy_hash": self.policy_hash,
            "thresholds": self.thresholds,
            "note": self.note,
            "created_at": self.created_at,
        }


# ---------------------------------------------------------------------------
# 后验收益：一笔交易之后的走势。与 trade_logs 分开存：
# 评分是冻结的、永不改；后验数据每天可能被重算，两者生命周期不同
# ---------------------------------------------------------------------------
class TradeOutcome(base):
    __tablename__ = "trade_outcomes"
    __table_args__ = (
        UniqueConstraint("trade_log_id", name="uq_trade_outcome_log"),
        Index("ix_trade_outcomes_user_id", "user_id"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_log_id = Column(
        Integer,
        ForeignKey("trade_logs.id", ondelete="CASCADE"),
        nullable=False,
        comment="一笔流水一行；重算时原地覆盖",
    )
    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="冗余一份用户 id：周报按用户扫，省一次 join",
    )

    bars_after = Column(Integer, nullable=False, default=0, comment="成交日之后还有多少根日K（决定哪些窗口可算）")
    ret_t1 = Column(Numeric(6, 2), nullable=True, comment="成交价 → T+1 收盘 %")
    ret_t3 = Column(Numeric(6, 2), nullable=True)
    ret_t5 = Column(Numeric(6, 2), nullable=True)
    ret_t20 = Column(Numeric(6, 2), nullable=True)
    max_dd_5 = Column(Numeric(6, 2), nullable=True, comment="前 5 个交易日最低价相对成交价的最差表现 %")
    bench_ret_t5 = Column(Numeric(6, 2), nullable=True, comment="同期沪深300 涨跌 %")
    excess_t5 = Column(Numeric(6, 2), nullable=True, comment="ret_t5 - bench_ret_t5")
    window_complete = Column(Boolean, nullable=False, default=False, server_default="false",
                             comment="是否已满 20 个交易日：为 false 时周报不应拿它做对比")
    last_bar_date = Column(String(10), nullable=True, comment="已算到哪一天（YYYY-MM-DD）")
    computed_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        def _f(v):
            return float(v) if v is not None else None

        return {
            "trade_log_id": self.trade_log_id,
            "bars_after": self.bars_after,
            "ret_t1": _f(self.ret_t1),
            "ret_t3": _f(self.ret_t3),
            "ret_t5": _f(self.ret_t5),
            "ret_t20": _f(self.ret_t20),
            "max_dd_5": _f(self.max_dd_5),
            "bench_ret_t5": _f(self.bench_ret_t5),
            "excess_t5": _f(self.excess_t5),
            "window_complete": self.window_complete,
            "last_bar_date": self.last_bar_date,
            "computed_at": self.computed_at,
        }


# ---------------------------------------------------------------------------
# 事后评价：LLM 的叙事结果。与 trade_logs 分开存：
# 评分冻结、只由规则写；评价可重跑、可多版本，永不回写 score / verdict
# ---------------------------------------------------------------------------
class TradePostmortem(base):
    __tablename__ = "trade_postmortems"
    __table_args__ = (
        UniqueConstraint("trade_log_id", name="uq_trade_postmortem_log"),
        Index("ix_trade_postmortems_user_id", "user_id"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    trade_log_id = Column(
        Integer,
        ForeignKey("trade_logs.id", ondelete="CASCADE"),
        nullable=False,
        comment="一笔流水最多一条评价；重跑时原地覆盖",
    )
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    evaluation = Column(JSONB, nullable=False, comment="固定六字段：discipline/attribution/...")
    raw = Column(Text, nullable=True, comment="模型原始输出，校验失败时用于排查")
    model = Column(String(100), nullable=True)
    prompt_hash = Column(String(64), nullable=True, comment="prompt 的 sha256：输入变没变一眼可见")
    data_as_of = Column(
        DateTime, nullable=True, comment="当时视角的数据截止点（成交时间）；事后数据另行标注"
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "trade_log_id": self.trade_log_id,
            "evaluation": self.evaluation,
            "model": self.model,
            "prompt_hash": self.prompt_hash,
            "data_as_of": self.data_as_of.strftime("%Y-%m-%d %H:%M:%S") if self.data_as_of else None,
            "created_at": self.created_at,
        }


# ---------------------------------------------------------------------------
# AI 周报：一周一份叙事结果。统计仍由 weekly_report 现算，这张表只存模型文案。
# 输入没变（prompt_hash 相同）时直接复用，避免同一周重复烧 token。
# ---------------------------------------------------------------------------
class WeeklyReport(base):
    __tablename__ = "weekly_reports"
    __table_args__ = (
        UniqueConstraint("user_id", "week_start", name="uq_weekly_report_user_week"),
        Index("ix_weekly_reports_user_id", "user_id"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    week_start = Column(Date, nullable=False, comment="周一；按自然周唯一")
    min_sample = Column(Integer, nullable=False, default=5, comment="生成时的最小样本口径")
    narrative = Column(JSONB, nullable=False, comment="固定 11 字段的周报叙事")
    raw = Column(Text, nullable=True, comment="模型原始输出，校验失败时用于排查")
    model = Column(String(100), nullable=True)
    prompt_hash = Column(String(64), nullable=True, comment="sha256(prompt)：输入变没变一目了然")
    fallback = Column(Boolean, nullable=False, default=False, comment="True=模型失败，存的是确定性文案")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "week_start": self.week_start.isoformat() if self.week_start else None,
            "min_sample": self.min_sample,
            "narrative": self.narrative,
            "model": self.model,
            "prompt_hash": self.prompt_hash,
            "fallback": self.fallback,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S") if self.created_at else None,
            "updated_at": self.updated_at.strftime("%Y-%m-%d %H:%M:%S") if self.updated_at else None,
        }


# ---------------------------------------------------------------------------
# AI 月报：一个月一份叙事结果，存储/缓存口径与 weekly_reports 相同。
# 统计仍由 monthly_report 现算，这张表只存模型文案。
# ---------------------------------------------------------------------------
class MonthlyReport(base):
    __tablename__ = "monthly_reports"
    __table_args__ = (
        UniqueConstraint("user_id", "month_start", name="uq_monthly_report_user_month"),
        Index("ix_monthly_reports_user_id", "user_id"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    month_start = Column(Date, nullable=False, comment="当月 1 号；按自然月唯一")
    min_sample = Column(Integer, nullable=False, default=5, comment="生成时的最小样本口径")
    narrative = Column(JSONB, nullable=False, comment="固定 12 字段的月报叙事")
    raw = Column(Text, nullable=True, comment="模型原始输出，校验失败时用于排查")
    model = Column(String(100), nullable=True)
    prompt_hash = Column(String(64), nullable=True, comment="sha256(prompt)：输入变没变一目了然")
    fallback = Column(Boolean, nullable=False, default=False, comment="True=模型失败，存的是确定性文案")
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    updated_at = Column(DateTime, nullable=False, default=datetime.now, onupdate=datetime.now)

    def to_dict(self):
        return {
            "id": self.id,
            "month_start": self.month_start.isoformat() if self.month_start else None,
            "min_sample": self.min_sample,
            "narrative": self.narrative,
            "model": self.model,
            "prompt_hash": self.prompt_hash,
            "fallback": self.fallback,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S") if self.created_at else None,
            "updated_at": self.updated_at.strftime("%Y-%m-%d %H:%M:%S") if self.updated_at else None,
        }


# ---------------------------------------------------------------------------
# 板块热度：按「代码 + 交易日」落库，作为外部接口失败时的备用数据。
# 与快照文件字段一致，读的时候数据库优先、文件兜底。
# ---------------------------------------------------------------------------
class SectorHeatDaily(base):
    __tablename__ = "sector_heat_daily"
    __table_args__ = (
        UniqueConstraint("code", "as_of", name="uq_sector_heat_code_date"),
        Index("ix_sector_heat_daily_asof", "as_of"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String(6), nullable=False, comment="6 位股票代码")
    as_of = Column(Date, nullable=False, comment="该板块数据对应的交易日")
    sector = Column(String(50), nullable=False, comment="东财行业板块名称")
    source = Column(String(30), nullable=False, comment="eastmoney/akshare 等")
    metrics = Column(JSONB, nullable=False, comment="指标数组，含分位")
    note = Column(Text, nullable=True, comment="口径说明，原样喂给模型")
    created_at = Column(DateTime, nullable=False, default=datetime.now)

    def to_dict(self):
        return {
            "code": self.code,
            "as_of": self.as_of.isoformat() if self.as_of else None,
            "sector": self.sector,
            "source": self.source,
            "metrics": self.metrics,
            "note": self.note,
        }
