"""切片策略：决定检索粒度，是 RAG 效果的第一杠杆。

研报正文的典型结构：文档标题 → 章节（投资要点/盈利预测/风险提示）→ 段落。
策略：
1. 清洗：丢弃页码、免责声明及其后的全部内容
2. 按章节分组：章节标题随该章节的块一起走，避免「风险提示」被切到投资要点里
3. 块内按句子聚合到 max_chars；超长句子在逗号/顿号处退让，避免切断数字
4. 相邻块保留 overlap 字（按句子边界），减少语义断裂
5. 每个块加「《文档标题》【章节】」上下文头，单块被召回时也知道出处
"""
import re

# 章节标题：可带「一、」「1.」「（1）」编号，后面是研报常见小节名
_SECTION_RE = re.compile(
    r"^(?:[一二三四五六七八九十]+[、.．]\s*|\d{1,2}[、.．]\s*|[（(][一二三四五六七八九十\d]{1,2}[）)]\s*)?"
    r"(投资要点|核心观点|主要观点|盈利预测|业绩预测|业绩点评|公司动态|投资建议|"
    r"估值分析|估值|行业分析|行业趋势|风险提示|财务摘要|盈利预测与投资评级|正文)"
)
_HEADING_PREFIX_RE = re.compile(
    r"^(?:[一二三四五六七八九十]+[、.．]\s*|\d{1,2}[、.．]\s*|[（(][一二三四五六七八九十\d]{1,2}[）)]\s*)"
)
# 这些行之后的内容属于免责声明/合规声明，不再入库
_STOP_RE = re.compile(r"^(免责声明|法律声明|特别声明|分析师声明|投资评级说明)[:：]?$")
_PAGE_NO_RE = re.compile(r"^\s*(?:第\s*)?\d{1,3}\s*(?:页)?\s*$")
_SENTENCE_RE = re.compile(r"(?<=[。！？；!?;])")
# 匹配块首的上下文头：《文档标题》【章节】
_CONTEXT_HEAD_RE = re.compile(r"^(?:《[^》]*》)?(?:【[^】]*】)?")
MIN_TAIL_CHARS = 80
MIN_CHUNK_CHARS = 60


def _clean_lines(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or _PAGE_NO_RE.match(line):
            continue
        if _STOP_RE.match(line):
            break
        lines.append(line)
    return lines


def _group_sections(lines: list[str]) -> list[tuple[str, list[str]]]:
    sections: list[tuple[str, list[str]]] = []
    section_title = ""
    paragraphs: list[str] = []
    for line in lines:
        if len(line) <= 40 and _SECTION_RE.match(line):
            if paragraphs or section_title:
                sections.append((section_title, paragraphs))
            section_title = _HEADING_PREFIX_RE.sub("", line).strip()
            paragraphs = []
        else:
            paragraphs.append(line)
    if paragraphs or section_title:
        sections.append((section_title, paragraphs))
    return sections


def _split_sentences(paragraph: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_RE.split(paragraph) if part.strip()]


def _hard_split(text: str, budget: int) -> list[str]:
    """超长句子退让：优先在逗号/顿号/空格断开，实在没有才硬切"""
    out: list[str] = []
    rest = text
    while len(rest) > budget:
        window = rest[:budget]
        cut = max(window.rfind("，"), window.rfind("、"), window.rfind(" "))
        if cut < budget // 2:
            cut = budget
        out.append(rest[:cut])
        rest = rest[cut:]
    if rest:
        out.append(rest)
    return out


def _pack(paragraphs: list[str], prefix: str, max_chars: int, overlap: int) -> list[str]:
    budget = max(120, max_chars - len(prefix))
    units: list[str] = []
    for paragraph in paragraphs:
        for sentence in _split_sentences(paragraph):
            units.extend(_hard_split(sentence, budget) if len(sentence) > budget else [sentence])
    if not units:
        return []

    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for unit in units:
        if buf and buf_len + len(unit) > budget:
            chunks.append(prefix + "".join(buf))
            # 从尾部按句子回退 overlap，作为下一块的开头
            tail: list[str] = []
            tail_len = 0
            for prev in reversed(buf):
                if tail_len + len(prev) > overlap:
                    break
                tail.insert(0, prev)
                tail_len += len(prev)
            buf, buf_len = tail, tail_len
        buf.append(unit)
        buf_len += len(unit)
    if buf:
        chunks.append(prefix + "".join(buf))

    # 尾块过短则并入前一块，避免产生无检索价值的碎片
    if len(chunks) >= 2 and len(chunks[-1]) - len(prefix) < MIN_TAIL_CHARS:
        merged = chunks[-2] + chunks[-1][len(prefix):]
        if len(merged) <= max_chars + len(prefix):
            chunks[-2] = merged
            chunks.pop()
    return chunks


def split_into_chunks(title: str, text: str, max_chars: int = 600, overlap: int = 80) -> list[str]:
    lines = _clean_lines(text)
    if not lines:
        return []
    doc_title = (title or "").strip()
    chunks: list[str] = []
    for section_title, paragraphs in _group_sections(lines):
        prefix = f"《{doc_title}》" if doc_title else ""
        if section_title:
            prefix += f"【{section_title}】"
        chunks.extend(_pack(paragraphs, prefix, max_chars, overlap))

    # 全局过滤过短碎片（如只有「股票名(代码)」的标题段）：
    # 必须在所有章节汇总后判断，否则「独立成段但单块」的章节会被漏掉
    if len(chunks) > 1:
        chunks = [chunk for chunk in chunks if len(_CONTEXT_HEAD_RE.sub("", chunk)) >= MIN_CHUNK_CHARS]
    return [chunk for chunk in chunks if chunk.strip()]
