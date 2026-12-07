"""知识库接口：抓取源、任务状态、文档列表、检索调试。

知识库是公共数据（所有登录用户共享读取），写操作只来自后台抓取任务。
"""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query

from auth import get_current_user
from database import session
from models import Document, IngestJob, Source
from services.crawler import run_ingest
from services.retrieval import search_documents

router = APIRouter()


@router.get("/library/sources")
def list_sources(user=Depends(get_current_user)):
    with session() as s:
        rows = s.query(Source).order_by(Source.id).all()
        return {"data": [row.to_dict() for row in rows]}


@router.post("/library/sources/{source_id}/crawl")
def trigger_crawl(
    source_id: int,
    background: BackgroundTasks,
    limit: int = Query(20, ge=1, le=50),
    user=Depends(get_current_user),
):
    with session() as s:
        if s.get(Source, source_id) is None:
            raise HTTPException(404, "抓取源不存在")
    background.add_task(run_ingest, source_id, limit)
    return {"data": {"accepted": True, "source_id": source_id, "limit": limit}}


@router.get("/library/jobs")
def list_jobs(limit: int = Query(20, ge=1, le=100), user=Depends(get_current_user)):
    with session() as s:
        rows = (
            s.query(IngestJob)
            .order_by(IngestJob.id.desc())
            .limit(limit)
            .all()
        )
        return {"data": [row.to_dict() for row in rows]}


@router.get("/library/documents")
def list_documents(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user=Depends(get_current_user),
):
    with session() as s:
        total = s.query(Document).count()
        rows = (
            s.query(Document)
            .order_by(Document.published_at.desc().nullslast(), Document.id.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return {"data": [row.to_dict() for row in rows], "total": total}


@router.get("/library/search")
async def debug_search(
    q: str = Query(..., min_length=1, max_length=200),
    top_k: int = Query(5, ge=1, le=20),
    user=Depends(get_current_user),
):
    return {"data": await search_documents(q, top_k)}


@router.delete("/library/documents/{doc_id}")
def delete_document(doc_id: int, user=Depends(get_current_user)):
    with session() as s:
        doc = s.get(Document, doc_id)
        if doc is None:
            raise HTTPException(404, "文档不存在")
        s.delete(doc)  # chunks 由外键 CASCADE 一并删除
        s.commit()
    return {"data": {"deleted": doc_id}}
