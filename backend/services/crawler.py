"""抓取编排：列表 → 详情 → 清洗 → 切片 → 向量化 → 入库。

企业标准要点：
- 任务全程落库（IngestJob），统计与错误可查
- 幂等：同一 URL 只保留一份；正文未变化直接跳过
- 失败隔离：单篇失败不影响整批，错误只记摘要
- 礼貌抓取：请求之间固定间隔
"""
import asyncio
import hashlib
from datetime import datetime

from sqlalchemy.exc import IntegrityError

from database import session
from embeddings import EMBEDDING_MODEL, embed_batch
from models import Chunk, Document, IngestJob, Source
from services import fetchers
from services.chunking import split_into_chunks

FETCH_DELAY_SECONDS = 1.0   # 礼貌间隔；后续可挪到 Source.config
MIN_CONTENT_CHARS = 80


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _create_job(source_id: int | None = None, target_id: int | None = None, doc_type: str | None = None) -> int:
    with session() as s:
        job = IngestJob(
            source_id=source_id,
            target_id=target_id,
            doc_type=doc_type,
            status="running",
            started_at=datetime.now(),
        )
        s.add(job)
        s.commit()
        return job.id


def _load_source(source_id: int) -> dict | None:
    with session() as s:
        src = s.get(Source, source_id)
        if src is None:
            return None
        return {"id": src.id, "kind": src.kind, "list_url": src.list_url, "config": src.config or {}}


def _set_total(job_id: int, total: int) -> None:
    with session() as s:
        job = s.get(IngestJob, job_id)
        if job:
            job.total = total
            s.commit()


def _finish_job(job_id: int, counts: dict, error: str | None) -> None:
    with session() as s:
        job = s.get(IngestJob, job_id)
        if job is None:
            return
        job.created_count = counts["created"]
        job.updated_count = counts["updated"]
        job.skipped_count = counts["skipped"]
        job.failed_count = counts["failed"]
        job.error = error
        job.finished_at = datetime.now()
        if counts["failed"] == 0:
            job.status = "success"
        elif counts["created"] + counts["updated"] == 0:
            job.status = "failed"
        else:
            job.status = "partial"
        s.commit()


def _fail_job(job_id: int, error: str) -> None:
    with session() as s:
        job = s.get(IngestJob, job_id)
        if job:
            job.status = "failed"
            job.error = error[:2000]
            job.finished_at = datetime.now()
            s.commit()


def _persist(source_id: int, item: dict, content: str, chunks: list[str], vectors) -> str:
    url_hash = _sha256(item["url"])
    content_hash = _sha256(content)
    now = datetime.now()
    with session() as s:
        doc = s.query(Document).filter(Document.url_hash == url_hash).one_or_none()
        if doc and doc.status == "active" and doc.content_hash == content_hash:
            # 历史文档（本功能上线前抓的）没有 doc_type：内容没变也要补上，
            # 否则公告事实抽取会一直把旧公告当「非公告」跳过
            if item.get("doc_type") and doc.doc_type != item.get("doc_type"):
                doc.doc_type = item.get("doc_type")
                s.commit()
            return "skipped"
        action = "updated" if doc else "created"
        if doc is None:
            doc = Document(source_id=source_id, url=item["url"], url_hash=url_hash,
                           content=content, content_hash=content_hash)
            s.add(doc)
        doc.title = item.get("title") or doc.title or item["url"]
        doc.publisher = item.get("publisher")
        doc.stock_name = item.get("stock_name")
        doc.stock_code = item.get("stock_code")
        if item.get("doc_type"):
            doc.doc_type = item.get("doc_type")
        doc.published_at = item.get("published_at")
        doc.content = content
        doc.content_hash = content_hash
        doc.char_count = len(content)
        doc.status = "active"
        doc.fetched_at = now
        try:
            s.flush()
        except IntegrityError:
            # 并发抓取下同一 URL 已被另一任务写入
            s.rollback()
            return "skipped"
        s.query(Chunk).filter(Chunk.document_id == doc.id).delete()
        for idx, (text, vec) in enumerate(zip(chunks, vectors)):
            s.add(Chunk(
                document_id=doc.id,
                idx=idx,
                content=text,
                char_count=len(text),
                embedding=vec,
                embedding_model=EMBEDDING_MODEL if vec is not None else None,
            ))
        s.commit()
    return action


async def _ingest_one(source_id: int | None, item: dict) -> str:
    # 公告接口直接给正文；研报等 HTML 源才需要抓详情页
    if item.get("content"):
        content, extractor = item["content"], "notice_api"
    else:
        html = await fetchers.fetch_html(item["url"])
        content, extractor = fetchers.extract_article(html)
    if len(content) < MIN_CONTENT_CHARS:
        # 提取器拒收：记录原因便于排查站点改版，不入库
        print(f"[crawler] 正文提取失败({extractor}): {item['url']}")
        return "skipped"
    chunks = [c for c in split_into_chunks(item.get("title") or "", content) if c.strip()]
    vectors = await embed_batch(chunks) if chunks else []
    return await asyncio.to_thread(_persist, source_id, item, content, chunks, vectors)


async def run_ingest(source_id: int, limit: int = 20) -> int:
    job_id = await asyncio.to_thread(_create_job, source_id)
    try:
        source = await asyncio.to_thread(_load_source, source_id)
        if source is None:
            raise RuntimeError(f"抓取源不存在: {source_id}")
        items = await fetchers.list_items(source, limit)
        await asyncio.to_thread(_set_total, job_id, len(items))
        counts = {"created": 0, "updated": 0, "skipped": 0, "failed": 0}
        errors: list[str] = []
        for item in items:
            try:
                counts[await _ingest_one(source["id"], item)] += 1
            except Exception as e:
                counts["failed"] += 1
                if len(errors) < 3:
                    errors.append(f"{item.get('url')}: {type(e).__name__}: {e}")
            await asyncio.sleep(FETCH_DELAY_SECONDS)
        await asyncio.to_thread(_finish_job, job_id, counts, "; ".join(errors) or None)
    except Exception as e:
        await asyncio.to_thread(_fail_job, job_id, f"{type(e).__name__}: {e}")
    return job_id
