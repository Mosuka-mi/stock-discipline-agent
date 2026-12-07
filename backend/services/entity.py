"""股票实体识别：从自然语言问题里找出 A 股标的。

用途：检索前判断「用户问的标的库里有没有」——
- 提到库外标的（如问宁德时代，而研报库只有光模块）→ 直接返回空，避免拿无关研报硬凑
- 提到库内标的 → 把候选限制在该标的，提升时间限定类问题的精度

名称表：`data/stock_names.json`（全 A 股 5500+ 名称 → 代码），由新浪行情列表生成。
缺失时退化为「不识别」，不影响主流程。
"""
import json
import os
import re
import threading

_DATA_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "stock_names.json"
)

_lock = threading.Lock()
_loaded = False
_name_to_code: dict[str, str] = {}
_sorted_names: list[tuple[str, str]] = []   # 按名称长度倒序，保证最长匹配

_CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")


def _load() -> None:
    global _loaded, _name_to_code, _sorted_names
    if _loaded:
        return
    with _lock:
        if _loaded:
            return
        try:
            with open(_DATA_PATH, encoding="utf-8") as f:
                _name_to_code = json.load(f)
        except Exception as e:
            print(f"[entity] 股票名称表加载失败，实体识别降级为关闭: {type(e).__name__}: {e}")
            _name_to_code = {}
        _sorted_names = sorted(_name_to_code.items(), key=lambda kv: len(kv[0]), reverse=True)
        _loaded = True


def detect_stocks(text: str) -> list[dict]:
    """返回问题中提到的 A 股标的：[{name, code}]，按出现顺序去重。

    规则：
    - 名称按最长优先匹配，命中后占用字符区间，避免「中国平安」被拆成「平安」
    - 6 位数字只有在名称表中存在时才认，避免把金额/年份误判成代码
    """
    text = text or ""
    if not text.strip():
        return []
    _load()
    if not _sorted_names:
        return []

    taken: list[tuple[int, int]] = []
    found: list[dict] = []

    def _free(start: int, end: int) -> bool:
        return all(end <= s or start >= e for s, e in taken)

    for name, code in _sorted_names:
        if len(name) < 2:
            continue
        start = text.find(name)
        while start != -1:
            end = start + len(name)
            if _free(start, end):
                taken.append((start, end))
                found.append({"name": name, "code": code, "pos": start})
                break
            start = text.find(name, start + 1)

    valid_codes = set(_name_to_code.values())
    for match in _CODE_RE.finditer(text):
        code = match.group(1)
        if code not in valid_codes:
            continue
        start, end = match.span()
        if not _free(start, end):
            continue
        taken.append((start, end))
        name = next((n for n, c in _name_to_code.items() if c == code), code)
        found.append({"name": name, "code": code, "pos": start})

    found.sort(key=lambda item: item["pos"])
    seen: set[str] = set()
    result: list[dict] = []
    for item in found:
        if item["code"] in seen:
            continue
        seen.add(item["code"])
        result.append({"name": item["name"], "code": item["code"]})
    return result
