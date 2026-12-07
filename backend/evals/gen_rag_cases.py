"""从真实研报库反向构造检索评测用例（可重复运行）。

用法（在 backend 目录下）：
    python evals/gen_rag_cases.py

设计说明：
- 反向构造：先有文档，再从「标题 / 关键词 / 正文首句」生成 query，
  期望文档天然确定，标注成本几乎为零。
- 每篇文档生成 3 条不同角度的 query，覆盖「标题检索 / 关键词检索 / 内容检索」。
- 否定例固定 8 条：测「该召回为空的时候是否为空」，防硬凑。
- 目标 50 条。当前知识库只有 6 篇文档，因此先生成 18 条正例 + 8 条否定例 = 26 条；
  知识库扩容后重跑本脚本即可自动补齐（同一文档换角度会生成新的 query）。
"""
import json
import os
import random
import re
import sys

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
os.chdir(BACKEND)

from database import session  # noqa: E402
from models import Chunk, Document  # noqa: E402

random.seed(20261203)

BOILER = re.compile(
    r"证券研究报告|行业研究报告|公司研究报告|深度报告|点评报告|"
    r"投资策略报告|年度报告|半年度报告|季度报告|"
    r"维持(买入|增持|中性|减持|推荐)评级|首次覆盖|优于大市|强烈推荐"
)
CODE = re.compile(r"[（(]\s*\d{6}(\.\w+)?\s*[）)]|\b\d{6}\b")
STOP = {"公司", "研究", "报告", "点评", "分析", "观点", "更新", "跟踪"}


def clean_title(title: str) -> str:
    t = CODE.sub(" ", title or "")
    t = BOILER.sub(" ", t)
    t = re.sub(r"[：:；;，,、|]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def keywords(text: str, limit: int = 3) -> list[str]:
    """从标题里挑关键词：按空格切，过滤停用词，优先取较长的词。"""
    parts = [p for p in re.split(r"\s+", text) if p and p not in STOP]
    parts.sort(key=len, reverse=True)
    return parts[:limit]


def first_sentence(text: str, limit: int = 26) -> str:
    seg = re.split(r"[。；;！!？?]", text or "")[0]
    seg = re.sub(r"\s+", "", seg)
    return seg[:limit]


def tag_of(title: str, stock_name: str | None) -> str:
    if any(k in title for k in ("季报", "年报", "财报", "业绩")):
        return "财报点评"
    if any(k in title for k in ("行业", "策略", "专题")):
        return "行业策略"
    if stock_name:
        return "个股深度"
    return "其他"


with session() as s:
    embedded_doc_ids = {
        r[0]
        for r in s.query(Chunk.document_id).filter(Chunk.embedding.isnot(None)).distinct().all()
    }
    docs = (
        s.query(Document.id, Document.title, Document.stock_name)
        .filter(Document.status == "active", Document.id.in_(embedded_doc_ids))
        .order_by(Document.id)
        .all()
    )
    first_chunks: dict[int, str] = {}
    for doc_id, content in (
        s.query(Chunk.document_id, Chunk.content).order_by(Chunk.document_id, Chunk.idx).all()
    ):
        first_chunks.setdefault(doc_id, content or "")

print(f"可用于评测的文档: {len(docs)}")

cases: list[dict] = []
pool: list[dict] = []
for doc_id, title, stock_name in docs:
    core = clean_title(title)
    keys = keywords(core)
    snippet = first_sentence(first_chunks.get(doc_id, ""))
    tag = tag_of(title, stock_name)

    variants: list[tuple[str, str]] = []
    if core:
        variants.append((f"{stock_name} {core[:30]}".strip() if stock_name else core[:30], "easy"))
    if keys:
        kw = " ".join(keys)
        variants.append((f"{stock_name} {kw}".strip() if stock_name else kw, "medium"))
    if snippet:
        variants.append((snippet, "medium"))

    for query, difficulty in variants:
        pool.append({
            "tag": tag,
            "difficulty": difficulty,
            "query": query.strip(),
            "expect_doc_ids": [doc_id],
            "note": f"原标题：{title[:60]}",
        })

# 目标 50 条：正例 42 + 否定例 8。库更大时按固定种子抽样，保证可复现。
POSITIVE_TARGET = 42
random.shuffle(pool)
pool = pool[:POSITIVE_TARGET]
for i, item in enumerate(pool, 1):
    cases.append({"id": f"rag-{i:03d}", **item})

NEGATIVES = [
    "今天上海天气怎么样",
    "红烧肉的家常做法",
    "怎么用 Python 读取 CSV 文件",
    "推荐几部科幻电影",
    "北京到广州的高铁需要多久",
    "如何给绿萝浇水",
    "世界杯决赛是哪一天",
    "Excel 里怎么冻结首行",
]
for j, q in enumerate(NEGATIVES, 1):
    cases.append({
        "id": f"rag-neg-{j:02d}",
        "tag": "否定例",
        "difficulty": "negative",
        "query": q,
        "expect_doc_ids": [],
        "note": "期望召回为空：不该硬凑研报",
    })

out = os.path.join(BACKEND, "evals", "rag_cases.json")
with open(out, "w", encoding="utf-8") as f:
    json.dump(cases, f, ensure_ascii=False, indent=2)

pos = [c for c in cases if c["expect_doc_ids"]]
print(f"已写入 {out}")
print(f"正例 {len(pos)} 条 / 否定例 {len(cases) - len(pos)} 条 / 合计 {len(cases)} 条")
for c in cases[:3] + cases[-2:]:
    print(" ", c["id"], "|", c["tag"], "|", c["difficulty"], "|", c["query"], "→", c["expect_doc_ids"])
