"""知识库、盯盘、公告结构化事实与联网搜索缓存表。"""
from datetime import datetime
from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, JSON,
    Numeric, SmallInteger, String, Text, UniqueConstraint,
)

from database import base


class Source(base):
    """抓取源：把“去哪儿抓、多久抓一次”做成配置，不写死在代码里。"""

    __tablename__ = "sources"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(80), unique=True, nullable=False)
    kind = Column(
        String(40), nullable=False, default="eastmoney_report", comment="抓取器类型，对应 fetchers 里的实现"
    )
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
    """一篇抓取到的文章。url_hash 唯一：同一 URL 只保留一份，内容变化时原地更新。"""

    __tablename__ = "documents"
    __table_args__ = (
        Index("ix_documents_published_at", "published_at"),
        Index("ix_documents_source_id", "source_id"),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    source_id = Column(Integer, ForeignKey("sources.id", ondelete="SET NULL"), nullable=True)
    url = Column(Text, nullable=False)
    url_hash = Column(
        String(64), unique=True, nullable=False, comment="url 的 sha256，避免对 Text 建唯一索引"
    )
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


class StockFact(base):
    """公告事实层：从公告原文抽取、经代码校验的结构化事实。"""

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
    """检索的最小单位。向量与全文索引都建在这一层。"""

    __tablename__ = "chunks"
    __table_args__ = (
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index(
            "ix_chunks_content_trgm",
            "content",
            postgresql_using="gin",
            postgresql_ops={"content": "gin_trgm_ops"},
        ),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    document_id = Column(
        Integer, ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    idx = Column(Integer, nullable=False, comment="在文档内的序号，从 0 开始")
    content = Column(Text, nullable=False)
    char_count = Column(Integer, nullable=False, default=0)
    embedding = Column(
        Vector(1024), nullable=True, comment="内容向量；embedding 失败时留 NULL，不阻断入库"
    )
    embedding_model = Column(String(64), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class IngestJob(base):
    """一次抓取任务的账本：统计与错误都落库，方便排查和前端展示。"""

    __tablename__ = "ingest_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'success', 'partial', 'failed')",
            name="ck_ingest_job_status",
        ),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    source_id = Column(Integer, ForeignKey("sources.id", ondelete="SET NULL"), nullable=True)
    target_id = Column(
        Integer,
        ForeignKey("watch_targets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="盯盘任务来源；全局源抓取时为 NULL",
    )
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
    """盯盘目标：某个用户盯一只股票，定时抓它的研报与公告。"""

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
    """联网搜索两层缓存（精确归一化 hash + 语义向量近邻）。"""

    __tablename__ = "search_cache"
    __table_args__ = (
        UniqueConstraint("query_hash", name="uq_search_cache_query_hash"),
        Index(
            "ix_search_cache_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )
    id = Column(Integer, primary_key=True, autoincrement=True)
    query_hash = Column(String(64), nullable=False, comment="归一化 query 的 sha256")
    query = Column(Text, nullable=False)
    answer = Column(Text, nullable=False)
    searches = Column(JSON, nullable=False, default=list)
    searches_count = Column(Integer, nullable=False, default=0)
    version = Column(String(32), nullable=False, default="v1")
    hit_count = Column(Integer, nullable=False, default=0)
    embedding = Column(Vector(1024), nullable=True, comment="query 的向量：语义命中的唯一依据")
    embedding_model = Column(
        String(64), nullable=True, comment="生成该向量的模型名：换模型后旧向量不能混用"
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    last_hit_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=False, index=True)
