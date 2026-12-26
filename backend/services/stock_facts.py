"""公告结构化事实层：LLM 只抽候选，代码校验证据/数字/期间后落库。

设计原则（为什么不把公告全文塞进 RAG）：
- 公告正文长、套话多、模板多，整段召回后模型容易把不相关段落拼成结论；
- 这里把公告抽成稀疏事实（指标、数值、期间、同比/环比、原文引用），
  主 Agent 通过 get_stock_facts 读取紧凑事实 + 来源链接；
- 抽取本身是 LLM 步骤，也可能编数字：每条事实必须带原文逐字引用，
  代码校验引用是原文子串、数字能在引用中按 1/1e4/1e8 倍率对上、
  期间能在标题/引用中找到；不通过的不落库；
- 原文（documents）仍完整保留用于审计/复核，但事实层与用户级 memories 分开。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta
from functools import lru_cache

from services.narrative_common import ADVICE, extract_json

EXTRACTOR_VERSION = "v1"
MAX_FACTS_PER_DOC = 6
MAX_CONTENT_CHARS = 7000
MAX_EVIDENCE_CHARS = 500
EXTRACT_TIMEOUT = float(os.getenv("FACT_EXTRACT_TIMEOUT", "60"))

EVENT_LABELS: dict[str, str] = {
    "earnings": "财报业绩",
    "guidance": "业绩预告/快报",
    "buyback": "回购",
    "holder_change": "股东增减持",
    "dividend": "分红",
    "litigation": "诉讼/仲裁",
    "regulatory": "监管问询/处罚",
    "contract": "重大合同/中标",
    "restructuring": "并购重组/定增",
    "other": "其他重要事项",
}
EVENT_IMPORTANCE: dict[str, int] = {
    "earnings": 85,
    "guidance": 85,
    "regulatory": 80,
    "litigation": 75,
    "restructuring": 75,
    "holder_change": 65,
    "buyback": 65,
    "dividend": 60,
    "contract": 60,
    "other": 40,
}
EVENT_TYPES = tuple(EVENT_LABELS)

# 明显程序性/模板类公告不做抽取；宁可漏抽也不把噪声写进事实层
NON_MATERIAL_TITLE_KEYWORDS = (
    "法律意见书", "股东大会", "股东会", "会议资料", "公司章程", "独立董事候选人",
    "独立董事提名人", "征集投票权", "议事规则", "监事会决议公告", "核查意见",
)

UNIT_ALIASES: dict[str, str] = {
    "元": "元", "人民币元": "元", "rmb": "元",
    "万元": "万元", "人民币万元": "万元",
    "亿元": "亿元", "人民币亿元": "亿元",
    "%": "%", "％": "%", "百分比": "%", "个百分点": "%",
    "股": "股", "万股": "万股", "亿股": "亿股", "份": "份", "项": "项", "个": "个",
    "元/股": "元/股", "元每股": "元/股", "元人民币/股": "元/股",
    "倍": "倍", "天": "天", "日": "日",
}

_NUM_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")
_NEG_WORDS = ("下降", "减少", "下滑", "亏损", "降低", "负增长", "由盈转亏", "转亏")
_QUARTER_ALIASES = {
    "Q1": ("第一季度", "一季度", "一季报", "Q1", "1季度"),
    "Q2": ("第二季度", "二季度", "半年度", "上半年", "中报", "Q2", "2季度"),
    "Q3": ("第三季度", "三季度", "三季报", "Q3", "3季度"),
    "Q4": ("第四季度", "四季度", "年度报告", "年报", "Q4", "4季度"),
}


def compact_text(text: str) -> str:
    """去掉所有空白后比较，避免原文换行/空格导致逐字引用误判。"""
    return re.sub(r"\s+", "", str(text or ""))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_unit(raw) -> str | None:
    if raw is None:
        return None
    text = re.sub(r"\s+", "", str(raw)).lower()
    if not text:
        return None
    return UNIT_ALIASES.get(text, str(raw).strip()[:16] or None)


def normalize_period(raw) -> str | None:
    """归一化期间：2026年第三季度 → 2026Q3；无法识别返回 None。"""
    if raw is None:
        return None
    text = re.sub(r"\s+", "", str(raw))
    if not text:
        return None
    m = re.search(r"(20\d{2}|19\d{2})\s*年?\s*第?\s*([1-4一二三四])\s*季度", text)
    if m:
        num = "一二三四".index(m.group(2)) + 1 if m.group(2) in "一二三四" else int(m.group(2))
        return f"{m.group(1)}Q{num}"
    m = re.search(r"(20\d{2}|19\d{2})\s*(?:年)?\s*[Qq]([1-4])", text)
    if m:
        return f"{m.group(1)}Q{m.group(2)}"
    m = re.search(r"(20\d{2}|19\d{2})\s*(?:年)?\s*(?:半年度|上半年|H1|中报)", text, re.I)
    if m:
        return f"{m.group(1)}H1"
    m = re.search(r"(20\d{2}|19\d{2})\s*(?:年)?\s*(?:年度|全年|年报)", text)
    if m:
        return m.group(1)
    m = re.fullmatch(r"(20\d{2}|19\d{2})", text)
    if m:
        return m.group(1)
    m = re.fullmatch(r"(20\d{2}|19\d{2})-(\d{1,2})-(\d{1,2})", text)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.fullmatch(r"(20\d{2}|19\d{2})年(\d{1,2})月(\d{1,2})日?", text)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return None


def normalize_event_type(raw) -> str:
    text = str(raw or "").strip().lower()
    return text if text in EVENT_LABELS else "other"


def normalize_period_basis(raw) -> str | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if any(k in text for k in ("单季", "本报告期", "当季")):
        return "单季"
    if any(k in text for k in ("累计", "年初至", "前三季度", "半年度累计")):
        return "累计"
    if any(k in text for k in ("时点", "截至")):
        return "时点"
    return text[:16]


def parse_number(raw) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
        return value if value == value and abs(value) != float("inf") else None
    text = str(raw).strip().replace(",", "").replace("，", "")
    if not text:
        return None
    m = _NUM_RE.search(text)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _numbers_in(text: str) -> list[float]:
    out = []
    for token in _NUM_RE.findall(text or ""):
        try:
            out.append(float(token.replace(",", "").replace("+", "")))
        except ValueError:
            continue
    return out


def number_grounded(value: float, text: str) -> bool:
    """数值是否能在原文里找到（允许亿元/万元/元 之间的 1e4/1e8 换算）。"""
    if value is None:
        return False
    tokens = _numbers_in(text)
    for token in tokens:
        for factor in (1.0, 1e4, 1e8, 1e-4, 1e-8):
            target = value * factor
            if abs(token - target) <= max(abs(target) * 0.01, 1e-6):
                return True
    return False


def pct_grounded(pct: float, quote: str) -> bool:
    if pct is None:
        return False
    tokens = _numbers_in(quote)
    if not any(abs(t - abs(pct)) <= max(abs(pct) * 0.01, 0.01) for t in tokens):
        return False
    if pct < 0:
        return any(t < 0 for t in tokens) or any(w in quote for w in _NEG_WORDS)
    return True


def period_supported(period: str, title: str, content: str) -> bool:
    """期间是否能从标题/原文得到支持（年份 + 季度别名；日期兼容中文写法与空格）。"""
    blob = compact_text(f"{title}\n{content}")
    compact_title = compact_text(title)
    if re.fullmatch(r"(20\d{2}|19\d{2})Q[1-4]", period):
        year, quarter = period[:4], period[-2:]
        if year not in blob:
            return False
        aliases = [compact_text(a) for a in _QUARTER_ALIASES[quarter]]
        return any(a in compact_title or a in blob for a in aliases)
    if re.fullmatch(r"(20\d{2}|19\d{2})H1", period):
        year = period[:4]
        return year in blob and any(a in blob for a in ("半年度", "上半年", "中报", "H1"))
    if re.fullmatch(r"(20\d{2}|19\d{2})", period):
        return period in blob
    m = re.fullmatch(r"(20\d{2}|19\d{2})-(\d{2})-(\d{2})", period)
    if m:
        y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
        variants = (
            period,
            f"{y}年{mo}月{d}日", f"{y}年{mo}月{d}",
            f"{y}/{mo}/{d}", f"{y}.{mo}.{d}",
            f"{y}年{mo:02d}月{d:02d}日", f"{y}-{mo}-{d}",
        )
        return any(compact_text(v) in blob for v in variants)
    return False


def should_extract(doc: dict) -> tuple[bool, str]:
    """哪些文档进入抽取：只抽公告、跳过明显程序性公告、正文不能太短。"""
    if not doc.get("stock_code"):
        return False, "缺少股票代码"
    if doc.get("doc_type") != "notice":
        return False, "仅抽取公告（研报等不入事实层）"
    title = doc.get("title") or ""
    if any(k in title for k in NON_MATERIAL_TITLE_KEYWORDS):
        return False, "程序性/模板类公告"
    if len(doc.get("content") or "") < 80:
        return False, "正文过短"
    return True, ""


def _fact_key(fact: dict) -> str:
    canonical = {
        "event_type": fact.get("event_type"),
        "period": fact.get("period"),
        "period_basis": fact.get("period_basis"),
        "metric": fact.get("metric"),
        "value": None if fact.get("value") is None else round(float(fact["value"]), 4),
        "unit": fact.get("unit"),
        "yoy_pct": None if fact.get("yoy_pct") is None else round(float(fact["yoy_pct"]), 2),
        "qoq_pct": None if fact.get("qoq_pct") is None else round(float(fact["qoq_pct"]), 2),
        "evidence_quote": compact_text(fact.get("evidence_quote") or ""),
    }
    return _sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def validate_candidate(raw: dict, doc: dict) -> tuple[dict | None, list[str], list[str]]:
    """校验一条 LLM 候选事实 → (干净事实, errors, warnings)。errors 非空表示拒收。"""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(raw, dict):
        return None, ["候选不是对象"], warnings

    summary = str(raw.get("summary") or "").strip()
    if not summary:
        errors.append("summary 为空")
    elif len(summary) > 400:
        summary = summary[:400]
    if summary and ADVICE.search(summary):
        errors.append("summary 含买卖建议/目标价")

    evidence = str(raw.get("evidence_quote") or "").strip()
    if len(evidence) < 4:
        errors.append("evidence_quote 为空或过短")
    elif len(evidence) > MAX_EVIDENCE_CHARS:
        evidence = evidence[:MAX_EVIDENCE_CHARS]
        warnings.append("evidence_quote 已截断")

    source_blob = compact_text(f"{doc.get('title') or ''}\n{doc.get('content') or ''}")
    if evidence and compact_text(evidence) not in source_blob:
        errors.append("evidence_quote 不是原文子串")
    if summary:
        # 期间标记里的季度数字（2026Q3 / Q3 / H1）不算财务数字，先剔除
        summary_text = re.sub(r"(?:19|20)\d{2}[Qq][1-4]|[Qq][1-4]|H1", "", summary)
        for token in _NUM_RE.findall(summary_text):
            try:
                num = float(token.replace(",", "").replace("+", ""))
            except ValueError:
                continue
            if not number_grounded(num, source_blob):
                errors.append(f"summary 出现原文没有的数字 {token}")
                break

    event_type = normalize_event_type(raw.get("event_type"))
    period = None
    if raw.get("period") not in (None, ""):
        period = normalize_period(raw.get("period"))
        if period is None:
            errors.append(f"无法识别期间 {raw.get('period')!r}")
        elif not period_supported(period, doc.get("title") or "", doc.get("content") or ""):
            errors.append(f"期间 {period} 在原文中找不到依据")
    period_basis = normalize_period_basis(raw.get("period_basis"))

    metric = str(raw.get("metric") or "").strip()[:64] or None
    value = parse_number(raw.get("value"))
    unit = normalize_unit(raw.get("unit"))
    if value is not None:
        if not unit:
            errors.append("有数值但缺少单位")
        elif not number_grounded(value, evidence):
            errors.append(f"数值 {value} 无法在证据引用中对上")

    yoy = parse_number(raw.get("yoy_pct"))
    qoq = parse_number(raw.get("qoq_pct"))
    if yoy is not None and not pct_grounded(yoy, evidence):
        warnings.append(f"yoy_pct {yoy} 未在引用中体现，已置空")
        yoy = None
    if qoq is not None and not pct_grounded(qoq, evidence):
        warnings.append(f"qoq_pct {qoq} 未在引用中体现，已置空")
        qoq = None

    if errors:
        return None, errors, warnings

    clean = {
        "stock_code": doc.get("stock_code"),
        "stock_name": doc.get("stock_name"),
        "document_id": doc.get("id"),
        "event_type": event_type,
        "period": period,
        "period_basis": period_basis,
        "metric": metric,
        "value": value,
        "unit": unit,
        "yoy_pct": round(yoy, 2) if yoy is not None else None,
        "qoq_pct": round(qoq, 2) if qoq is not None else None,
        "summary": summary,
        "evidence_quote": evidence,
        "importance": EVENT_IMPORTANCE.get(event_type, 40),
        "source_url": doc.get("url"),
        "source_title": doc.get("title"),
        "published_at": doc.get("published_at"),
        "extractor_version": EXTRACTOR_VERSION,
    }
    clean["fact_key"] = _fact_key(clean)
    return clean, errors, warnings


def parse_facts_response(text: str) -> list[dict]:
    """解析模型 JSON：只接受 {"facts": [...]}，最多 MAX_FACTS_PER_DOC 条。"""
    payload = extract_json(text)
    facts = payload.get("facts")
    if facts is None:
        raise ValueError("JSON 缺少 facts 字段")
    if not isinstance(facts, list):
        raise ValueError("facts 必须是数组")
    return [item for item in facts[:MAX_FACTS_PER_DOC] if isinstance(item, dict)]


def build_extraction_messages(doc: dict) -> list[dict]:
    """构造抽取 prompt：只给当前公告文本，不共享主对话上下文。"""
    content = doc.get("content") or ""
    if len(content) > MAX_CONTENT_CHARS:
        content = content[:MAX_CONTENT_CHARS] + "\n（正文已截断，只能引用以上可见文本）"
    system = """你是 A 股公告事实抽取器。只抽取公告中明确陈述、对公司经营/股东回报/风险有事实意义的信息，输出 JSON。

规则：
1. 只输出 {"facts": [...]}，最多 5 条；没有可抽取的实质性事实就输出 {"facts": []}。不要输出解释或 Markdown。
2. 每条事实字段：
   - event_type: earnings / guidance / buyback / holder_change / dividend / litigation / regulatory / contract / restructuring / other
   - period: 如 2026Q3、2026H1、2026（年度）、2026-12-01（时点）；无法确定用 null
   - period_basis: 单季 / 累计 / 时点；无法确定用 null
   - metric: 指标名（归母净利润、营业收入、回购金额、增持比例……）
   - value: 数值（不要带单位），没有数值用 null
   - unit: 亿元 / 万元 / 元 / % / 元/股 / 万股 等；value 为 null 用 null
   - yoy_pct: 仅当原文明确写出同比数值时填写（如 -12.3），原文没写用 null
   - qoq_pct: 仅当原文明确写出环比数值时填写；原文没写用 null，禁止自己计算
   - summary: 一句客观事实描述（不超过 80 字），不写“利好/利空”，不给投资建议
   - evidence_quote: 从公告原文逐字复制的 10~200 字片段，必须包含你引用的数字和期间
3. 财报要区分「本报告期」单季与「年初至报告期末」累计，填好 period_basis；不要把累计值当单季。
4. 数字、单位、期间必须与原文一致；不确定就省略该事实或该字段。
5. 只依据下面提供的公告文本，不使用外部知识，不推测未公布数据。"""
    user = (
        f"股票：{doc.get('stock_name') or ''}（{doc.get('stock_code') or ''}）\n"
        f"公告标题：{doc.get('title') or ''}\n"
        f"发布时间：{doc.get('published_at')}\n"
        f"公告原文：\n{content}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


async def _call_llm(messages: list[dict], *, model: str | None = None, user_id: int | None = None) -> str:
    """调用模型做抽取（独立函数便于单测替换）。"""
    from services.llm_config import chat_model
    from services.llm_usage import record_usage_async
    from services.narrative_common import get_client

    resolved_model = model or os.getenv("FACT_EXTRACT_MODEL") or chat_model()
    started = time.perf_counter()
    resp = await asyncio.wait_for(
        get_client().chat.completions.create(
            model=resolved_model,
            messages=messages,
            temperature=0,
        ),
        timeout=EXTRACT_TIMEOUT,
    )
    try:
        await record_usage_async(
            phase="fact_extract",
            route="watch_extract",
            model=resolved_model,
            user_id=user_id,
            usage=getattr(resp, "usage", None),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:
        print(f"[facts] 记录抽取调用失败（忽略）: {exc}")
    return resp.choices[0].message.content or ""


def _doc_dict(row) -> dict:
    return {
        "id": row.id,
        "url": row.url,
        "title": row.title,
        "publisher": row.publisher,
        "stock_name": row.stock_name,
        "stock_code": row.stock_code,
        "doc_type": row.doc_type,
        "published_at": row.published_at,
        "content": row.content,
        "content_hash": row.content_hash,
    }


def _load_document(document_id: int) -> dict | None:
    from database import session
    from models import Document

    with session() as s:
        row = s.get(Document, document_id)
        return _doc_dict(row) if row is not None else None


def _get_extraction(document_id: int) -> dict | None:
    from database import session
    from models import DocumentExtraction

    with session() as s:
        row = s.query(DocumentExtraction).filter_by(document_id=document_id).first()
        if row is None:
            return None
        return {
            "content_hash": row.content_hash,
            "status": row.status,
            "fact_count": row.fact_count,
            "error": row.error,
            "extractor_version": row.extractor_version,
        }


def _persist_extraction(
    doc: dict,
    facts: list[dict],
    *,
    status: str,
    error: str | None = None,
) -> None:
    """事实与抽取账本同事务写入；同一文档重抽时替换旧事实。"""
    from database import session
    from models import DocumentExtraction, StockFact

    now = datetime.now()
    with session() as s:
        s.query(StockFact).filter(StockFact.document_id == doc["id"]).delete(
            synchronize_session=False
        )
        for fact in facts:
            s.add(StockFact(
                stock_code=fact["stock_code"],
                stock_name=fact.get("stock_name"),
                document_id=doc["id"],
                fact_key=fact["fact_key"],
                event_type=fact["event_type"],
                period=fact.get("period"),
                period_basis=fact.get("period_basis"),
                metric=fact.get("metric"),
                value=fact.get("value"),
                unit=fact.get("unit"),
                yoy_pct=fact.get("yoy_pct"),
                qoq_pct=fact.get("qoq_pct"),
                summary=fact["summary"],
                evidence_quote=fact["evidence_quote"],
                importance=fact.get("importance", 50),
                source_url=fact.get("source_url") or doc.get("url") or "",
                source_title=fact.get("source_title") or doc.get("title"),
                published_at=fact.get("published_at"),
                extractor_version=EXTRACTOR_VERSION,
                status="active",
            ))
        row = s.query(DocumentExtraction).filter_by(document_id=doc["id"]).first()
        if row is None:
            row = DocumentExtraction(
                document_id=doc["id"], content_hash=doc["content_hash"],
                status=status, fact_count=len(facts), error=error,
                extractor_version=EXTRACTOR_VERSION,
            )
            s.add(row)
        else:
            row.content_hash = doc["content_hash"]
            row.status = status
            row.fact_count = len(facts)
            row.error = error
            row.extractor_version = EXTRACTOR_VERSION
            row.updated_at = now
        s.commit()


def _record_skip(doc: dict, reason: str) -> None:
    _persist_extraction(doc, [], status="skipped", error=reason)


def _record_failure(doc: dict, error: str) -> None:
    _persist_extraction(doc, [], status="failed", error=error[:2000])


async def extract_facts_for_document(
    document_id: int,
    *,
    model: str | None = None,
    user_id: int | None = None,
) -> dict:
    """单篇文档抽取（子 agent 的单分支，不抛异常）。

    幂等：同一 content_hash 已成功抽取/跳过时直接返回缓存结果；
    内容更新/失败重试才重新调用模型。
    """
    doc = await asyncio.to_thread(_load_document, document_id)
    if doc is None:
        return {"document_id": document_id, "status": "failed", "fact_count": 0,
                "rejected": 0, "cached": False, "error": "文档不存在"}

    eligible, reason = should_extract(doc)
    if not eligible:
        await asyncio.to_thread(_record_skip, doc, reason)
        return {"document_id": document_id, "status": "skipped", "fact_count": 0,
                "rejected": 0, "cached": False, "error": reason}

    existing = await asyncio.to_thread(_get_extraction, document_id)
    if (
        existing is not None
        and existing["content_hash"] == doc["content_hash"]
        and existing["status"] in ("extracted", "skipped")
    ):
        return {
            "document_id": document_id,
            "status": existing["status"],
            "fact_count": existing["fact_count"],
            "rejected": 0,
            "cached": True,
            "error": existing.get("error"),
        }

    try:
        raw = await _call_llm(build_extraction_messages(doc), model=model, user_id=user_id)
        candidates = parse_facts_response(raw)
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
        await asyncio.to_thread(_record_failure, doc, err)
        return {"document_id": document_id, "status": "failed", "fact_count": 0,
                "rejected": 0, "cached": False, "error": err}

    valid: list[dict] = []
    seen_keys: set[str] = set()
    rejected_reasons: list[str] = []
    warnings: list[str] = []
    for candidate in candidates:
        clean, errors, warns = validate_candidate(candidate, doc)
        if errors or clean is None:
            rejected_reasons.append("; ".join(errors))
            continue
        warnings.extend(warns)
        if clean["fact_key"] in seen_keys:
            continue
        seen_keys.add(clean["fact_key"])
        valid.append(clean)

    detail_parts = []
    if rejected_reasons:
        detail_parts.append(f"rejected {len(rejected_reasons)}: {rejected_reasons[0]}")
    if warnings:
        detail_parts.append(f"warnings: {warnings[0]}")
    error_note = " | ".join(detail_parts) or None
    status = "extracted" if valid else "skipped"
    if not valid and not error_note:
        error_note = "未发现可抽取的实质性事实"
    await asyncio.to_thread(_persist_extraction, doc, valid, status=status, error=error_note)
    return {
        "document_id": document_id,
        "status": status,
        "fact_count": len(valid),
        "rejected": len(rejected_reasons),
        "cached": False,
        "error": error_note,
    }


def select_pending_document_ids(
    docs: list[dict], extractions: dict[int, dict], limit: int = 10
) -> list[int]:
    """纯函数：挑出还没抽取过（或内容变了/上次失败）的公告文档 id。"""
    pending: list[int] = []
    for doc in docs:
        ext = extractions.get(doc["id"])
        if (
            ext is not None
            and ext.get("content_hash") == doc.get("content_hash")
            and ext.get("status") in ("extracted", "skipped")
        ):
            continue
        pending.append(doc["id"])
        if len(pending) >= limit:
            break
    return pending


def pending_document_ids_for_code(stock_code: str, limit: int = 10) -> list[int]:
    """查该股票最近的公告里还需要抽取的文档 id（按发布时间倒序）。"""
    from database import session
    from models import Document, DocumentExtraction

    with session() as s:
        rows = (
            s.query(Document.id, Document.content_hash)
            .filter(
                Document.stock_code == stock_code,
                Document.status == "active",
                Document.doc_type == "notice",
            )
            .order_by(Document.published_at.desc().nullslast(), Document.id.desc())
            .limit(50)
            .all()
        )
        docs = [{"id": i, "content_hash": h} for i, h in rows]
        if not docs:
            return []
        ids = [d["id"] for d in docs]
        ext_rows = (
            s.query(DocumentExtraction)
            .filter(DocumentExtraction.document_id.in_(ids))
            .all()
        )
        extractions = {
            r.document_id: {
                "content_hash": r.content_hash,
                "status": r.status,
            }
            for r in ext_rows
        }
    return select_pending_document_ids(docs, extractions, limit)


# ---------------------------------------------------------------------------
# 主 Agent 只读查询
# ---------------------------------------------------------------------------
_NAME_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "stock_names.json"
)


@lru_cache(maxsize=1)
def _stock_names() -> tuple[dict[str, str], dict[str, str]]:
    try:
        with open(_NAME_PATH, encoding="utf-8") as f:
            raw: dict[str, str] = json.load(f)
    except Exception:
        raw = {}
    name_to_code: dict[str, str] = {}
    code_to_name: dict[str, str] = {}
    for name, code in raw.items():
        clean = "".join(str(name).split())
        if len(clean) >= 2:
            name_to_code[clean] = code
        code_to_name.setdefault(code, clean or str(name))
    return name_to_code, code_to_name


def resolve_stock_code(raw) -> str | None:
    text = "".join(str(raw or "").split()).upper()
    if len(text) == 6 and text.isdigit():
        return text
    m = re.fullmatch(r"(\d{6})\.(SH|SZ|BJ)", text)
    if m:
        return m.group(1)
    return _stock_names()[0].get(text)


def to_tool_fact(row) -> dict:
    """StockFact ORM 行 → 给主 Agent 的紧凑事实（保留证据与来源）。"""
    data = row.to_dict() if hasattr(row, "to_dict") else dict(row)
    return {
        "event_type": data.get("event_type"),
        "event_label": EVENT_LABELS.get(data.get("event_type"), data.get("event_type")),
        "period": data.get("period"),
        "period_basis": data.get("period_basis"),
        "metric": data.get("metric"),
        "value": data.get("value"),
        "unit": data.get("unit"),
        "yoy_pct": data.get("yoy_pct"),
        "qoq_pct": data.get("qoq_pct"),
        "summary": data.get("summary"),
        "evidence_quote": data.get("evidence_quote"),
        "source_title": data.get("source_title"),
        "source_url": data.get("source_url"),
        "published_at": (
            data["published_at"].strftime("%Y-%m-%d")
            if isinstance(data.get("published_at"), datetime)
            else data.get("published_at")
        ),
        "document_id": data.get("document_id"),
    }


def query_stock_facts(
    raw_code: str,
    *,
    days: int = 30,
    event_types: list[str] | None = None,
    limit: int = 15,
) -> dict:
    """主 Agent 只读查询：按股票 + 时间窗口 + 事件类型返回结构化事实。"""
    from sqlalchemy import func

    from database import session
    from models import StockFact

    code = resolve_stock_code(raw_code)
    if code is None:
        return {"ok": False, "error": f"无法识别的股票：{raw_code!r}，请传 6 位代码或常见股票名称"}
    days = max(1, min(int(days or 30), 365))
    limit = max(1, min(int(limit or 15), 30))
    selected: list[str] = []
    if event_types:
        unknown = [e for e in event_types if e not in EVENT_LABELS]
        if unknown:
            return {"ok": False, "error": f"未知事件类型：{'、'.join(map(str, unknown))}"}
        selected = list(dict.fromkeys(event_types))

    since = datetime.now() - timedelta(days=days)
    with session() as s:
        q = s.query(StockFact).filter(
            StockFact.stock_code == code,
            StockFact.status == "active",
            func.coalesce(StockFact.published_at, StockFact.created_at) >= since,
        )
        if selected:
            q = q.filter(StockFact.event_type.in_(selected))
        rows = (
            q.order_by(
                StockFact.published_at.desc().nullslast(),
                StockFact.importance.desc(),
                StockFact.id.desc(),
            )
            .limit(limit)
            .all()
        )
        facts = [to_tool_fact(r) for r in rows]
    name = _stock_names()[1].get(code, code)
    result = {
        "ok": True,
        "code": code,
        "name": name,
        "days": days,
        "count": len(facts),
        "facts": facts,
        "data_as_of": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    if not facts:
        result["note"] = (
            f"近 {days} 天没有已抽取的结构化事实（可能未盯盘/公告尚未抽取/确无相关公告）；"
            "如需最新公告原文可调用 web_search 或 search_docs 查证，不要编造。"
        )
    return result
