"""检索第二阶段：IDF 加权的词项覆盖重排。

为什么召回之后还要重排：
同一个事件会同时入库「通知 / 决议公告 / 法律意见书」三篇，召回阶段三篇都该进来，
但只有一篇真正回答了问题。RRF 只看「两路排名」，分不出这个差别。

为什么用词面而不是 cross-encoder：
零额外依赖、零网络延迟，且可解释（命中了哪几个词、权重多少）。
代价是同义改述没有收益——那部分交给向量召回兜底，重排只做「同题材内的区分」。

词项怎么来（这里踩过坑）：
一开始用整句 2-gram，结果「通信:临时」会切出「信临」这种跨词碎片，
两篇标题各命中一个不同碎片，覆盖率反而一样。改成**按空白/标点分段后整段匹配**：
「天孚通信 / 临时股东会 / 通知」各自是独立词项，通知类公告才会命中「通知」。

打分口径：
- idf 只在候选集内统计：df 越低的词越能区分候选，泛词（如「公司」）几乎不贡献
- 标题命中按 2 倍计权：标题是「这篇讲什么」的最强信号
- 归一化到 0~1，乘到融合分上：score × (1 + RERANK_WEIGHT × coverage)
"""
import math
import re

# 按空白与常见标点切段：模型给的检索词通常已经用空格分好段
_SPLIT_RE = re.compile(r"[\s,，、;；:：|/\\()（）\[\]【】《》\"'“”‘’\-—]+")
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-]{1,}")
# 超过这个长度的段退回 2-gram：否则要求整句原样出现，条件过严
MAX_TERM_CHARS = 12


def _query_terms(text: str) -> set[str]:
    terms: set[str] = set()
    for segment in _SPLIT_RE.split((text or "").lower()):
        segment = segment.strip()
        if len(segment) < 2:
            continue
        if len(segment) <= MAX_TERM_CHARS:
            terms.add(segment)
        else:
            cleaned = "".join(ch for ch in segment if ch.isalnum())
            terms |= {cleaned[i:i + 2] for i in range(len(cleaned) - 1)}
        terms |= {t.rstrip(".-") for t in _TOKEN_RE.findall(segment) if len(t) >= 2}
    return {t for t in terms if len(t) >= 2}


def coverage_scores(query: str, docs: list[dict]) -> list[float]:
    """返回与 docs 等长的覆盖率列表，取值 0~1。

    docs 每项需含 title / content；缺 content 时只用标题。
    候选集里一个都没出现的词项直接剔除：它们对排序没有任何区分力，
    留在分母里只会把所有人的覆盖率一起压低。
    """
    terms = _query_terms(query)
    if not terms or not docs:
        return [0.0] * len(docs)

    texts: list[tuple[str, str]] = [
        ((doc.get("title") or "").lower(), (doc.get("content") or "").lower()) for doc in docs
    ]

    df = {t: sum(1 for title, content in texts if t in title or t in content) for t in terms}
    terms = {t: df[t] for t in terms if df[t] > 0}
    if not terms:
        return [0.0] * len(docs)

    total = len(docs)
    idf = {t: math.log((total - n + 0.5) / (n + 0.5) + 1) for t, n in terms.items()}
    denominator = 2 * sum(idf.values())   # 每个词都在标题命中时的上限

    scores: list[float] = []
    for title, content in texts:
        hit = 0.0
        for term, weight in idf.items():
            if term in title:
                hit += 2 * weight
            elif term in content:
                hit += weight
        scores.append(round(hit / denominator, 4) if denominator else 0.0)
    return scores
