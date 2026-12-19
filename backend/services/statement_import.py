"""交割单 CSV 解析：把券商导出的成交明细归一成可导入的交易流水。

设计原则：
- 纯函数：不查库、不联网、不调模型；前端把文件解码成文本后传进来；
- 宽松识别表头：东方财富 / 同花顺 / 通用格式的常见列名都认，前面有
  「成交明细」「查询区间」等说明行也能找到真正的表头；
- 不知道就报错到具体行：解析失败的行走 `errors`，不静默丢数据；
- 一次最多 100 行，避免一次导入触发上百次行情抓取。
"""
from __future__ import annotations

import csv
import io
import math
import re
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
MAX_IMPORT_ROWS = 100

# 规范化后的表头别名（小写、去空格、去括号内容）
HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "date": (
        "成交时间", "成交日期", "发生日期", "交易日期", "日期", "时间",
        "委托时间", "回报时间",
    ),
    "code": (
        "证券代码", "股票代码", "代码", "证券编号", "证券编码",
    ),
    "name": (
        "证券名称", "股票名称", "证券简称", "名称",
    ),
    "side": (
        "买卖标志", "买卖方向", "操作", "操作方向", "交易类别", "委托类别",
        "买卖类型", "业务名称", "买卖", "方向",
    ),
    "price": (
        "成交价格", "成交均价", "成交价", "价格", "委托价格", "成交均价元",
    ),
    "qty": (
        "成交数量", "成交量", "成交股数", "数量", "成交份额",
    ),
    "reason": (
        "备注", "理由", "摘要", "委托备注", "说明",
    ),
}

REQUIRED_FIELDS = ("date", "code", "side", "price", "qty")
FIELD_LABELS = {
    "date": "成交时间", "code": "证券代码", "name": "证券名称",
    "side": "买卖方向", "price": "成交价格", "qty": "成交数量", "reason": "备注",
}

_DT_FORMATS = (
    "%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M",
    "%Y%m%d %H:%M:%S", "%Y%m%d %H:%M",
    "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M",
    "%Y-%m-%d", "%Y/%m/%d", "%Y%m%d",
)
_DATE_ONLY_FORMATS = {"%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"}


class StatementParseError(ValueError):
    """整份文件无法解析（找不到表头、空文件、超过行数上限等）。"""


def _norm_header(value: str) -> str:
    text = re.sub(r"[（(].*?[)）]", "", str(value or ""))
    return re.sub(r"\s+", "", text).lower()


def _norm_side(raw: str) -> str | None:
    text = re.sub(r"\s+", "", str(raw or "")).upper()
    if not text:
        return None
    has_buy = "买" in text or text in ("B", "BUY")
    has_sell = "卖" in text or text in ("S", "SELL")
    if has_buy and not has_sell:
        return "buy"
    if has_sell and not has_buy:
        return "sell"
    return None


def _parse_datetime(raw: str) -> tuple[datetime, bool]:
    """返回 (本地 naive 时间, 是否缺时间只给了日期)。"""
    text = " ".join(str(raw or "").strip().replace("年", "-").replace("月", "-")
                    .replace("日", "").replace("T", " ").split())
    if not text:
        raise ValueError("成交时间为空")
    for fmt in _DT_FORMATS:
        try:
            dt = datetime.strptime(text, fmt)
            return dt, fmt in _DATE_ONLY_FORMATS
        except ValueError:
            continue
    # 20261201101500 这种紧凑格式
    if re.fullmatch(r"\d{14}", text):
        return datetime.strptime(text, "%Y%m%d%H%M%S"), False
    raise ValueError(f"无法识别成交时间：{raw!r}")


def _parse_number(raw, field: str, *, integer: bool = False) -> float | int:
    text = str(raw if raw is not None else "").strip().replace(",", "").replace("，", "")
    text = text.replace("¥", "").replace("￥", "").replace("元", "").replace("股", "").strip()
    if not text:
        raise ValueError(f"{FIELD_LABELS[field]}为空")
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{FIELD_LABELS[field]}不是数字：{raw!r}")
    if not math.isfinite(value):
        raise ValueError(f"{FIELD_LABELS[field]}不是有限数字：{raw!r}")
    if integer:
        if abs(value - round(value)) > 1e-6:
            raise ValueError(f"{FIELD_LABELS[field]}必须是整数：{raw!r}")
        value = int(round(value))
        if value <= 0:
            raise ValueError(f"{FIELD_LABELS[field]}必须大于 0")
        return value
    if value <= 0:
        raise ValueError(f"{FIELD_LABELS[field]}必须大于 0")
    return round(value, 4)


def _parse_code(raw) -> str:
    text = str(raw if raw is not None else "").strip()
    text = text.lstrip("'").lstrip("=").strip('"').strip()
    if text.endswith(".0"):
        text = text[:-2]
    text = re.sub(r"\s+", "", text)
    if text.isdigit() and 1 <= len(text) <= 6:
        text = text.zfill(6)
    if not (len(text) == 6 and text.isdigit()):
        raise ValueError(f"证券代码必须是 6 位数字：{raw!r}")
    return text


def _detect_mapping(headers: list[str], override: dict | None = None) -> dict[str, int]:
    """返回字段 → 列下标；override 用列名指定（如 {'date': '成交时间'}）。"""
    norm_to_idx: dict[str, int] = {}
    for idx, h in enumerate(headers):
        key = _norm_header(h)
        if key and key not in norm_to_idx:
            norm_to_idx[key] = idx

    mapping: dict[str, int] = {}
    if override:
        for field, col in override.items():
            if field not in HEADER_ALIASES:
                continue
            if col is None or col == "":
                continue
            idx = norm_to_idx.get(_norm_header(col))
            if idx is None:
                # 允许直接传列下标（int 或数字字符串）
                try:
                    i = int(col)
                    if 0 <= i < len(headers):
                        idx = i
                except (TypeError, ValueError):
                    idx = None
            if idx is None:
                raise StatementParseError(f"映射列不存在：{field} -> {col!r}")
            mapping[field] = idx
        return mapping

    for field, aliases in HEADER_ALIASES.items():
        alias_norm = [_norm_header(a) for a in aliases]
        for alias in alias_norm:
            if alias in norm_to_idx:
                mapping[field] = norm_to_idx[alias]
                break
        else:
            # 宽松兜底：表头包含别名（如「成交数量(股)」被去括号后已是「成交数量」）
            for alias in alias_norm:
                hit = next((i for key, i in norm_to_idx.items() if alias in key), None)
                if hit is not None:
                    mapping[field] = hit
                    break
    return mapping


def _header_score(headers: list[str]) -> int:
    mapping = _detect_mapping(headers)
    return sum(1 for field in REQUIRED_FIELDS if field in mapping)


def parse_statement(text: str, mapping: dict | None = None) -> dict:
    """解析 CSV 文本 → 预览结构。整份失败抛 StatementParseError，单行失败进 errors。"""
    if not isinstance(text, str) or not text.strip():
        raise StatementParseError("文件内容为空")
    # 去掉 UTF-8 BOM；统一换行
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")

    try:
        all_rows = list(csv.reader(io.StringIO(text)))
    except csv.Error as exc:
        raise StatementParseError(f"CSV 解析失败：{exc}")

    # 找到表头行：前 30 行里字段命中最多且必须含全部必填字段
    header_idx = None
    headers: list[str] = []
    best_score = 0
    for i, row in enumerate(all_rows[:30]):
        cells = [c.strip() for c in row]
        if not any(cells):
            continue
        score = _header_score(cells)
        if score > best_score:
            best_score = score
            header_idx = i
        if score == len(REQUIRED_FIELDS):
            headers = cells
            header_idx = i
            break
    if header_idx is None or best_score < len(REQUIRED_FIELDS):
        sample = " / ".join(HEADER_ALIASES["date"][:3])
        raise StatementParseError(
            f"找不到交割单表头：需要包含时间、代码、买卖方向、成交价、数量列（例如 {sample}、证券代码、买卖标志、成交价格、成交数量）"
        )
    if not headers:
        headers = [c.strip() for c in all_rows[header_idx]]

    field_mapping = _detect_mapping(headers, mapping)
    missing = [FIELD_LABELS[f] for f in REQUIRED_FIELDS if f not in field_mapping]
    if missing:
        raise StatementParseError(f"表头缺少必要列：{'、'.join(missing)}")

    data_rows = []
    for row in all_rows[header_idx + 1:]:
        if not any(str(c).strip() for c in row):
            continue
        if [c.strip() for c in row] == headers:   # 某些导出会重复表头
            continue
        data_rows.append(row)

    if not data_rows:
        raise StatementParseError("表头之后没有成交数据")
    if len(data_rows) > MAX_IMPORT_ROWS:
        raise StatementParseError(
            f"一次最多导入 {MAX_IMPORT_ROWS} 行，当前 {len(data_rows)} 行，请拆分文件后分批导入"
        )

    def _cell(row: list[str], field: str) -> str:
        idx = field_mapping.get(field)
        if idx is None or idx >= len(row):
            return ""
        return str(row[idx]).strip()

    rows: list[dict] = []
    errors: list[dict] = []
    for offset, raw_row in enumerate(data_rows):
        row_no = header_idx + 2 + offset     # 1-based 原始文本行号（表头下一行是第 2 行）
        warnings: list[str] = []
        try:
            code = _parse_code(_cell(raw_row, "code"))
            side = _norm_side(_cell(raw_row, "side"))
            if side is None:
                raise ValueError(f"买卖方向无法识别：{_cell(raw_row, 'side')!r}（应为买入/卖出）")
            price = _parse_number(_cell(raw_row, "price"), "price")
            qty = _parse_number(_cell(raw_row, "qty"), "qty", integer=True)
            dt, date_only = _parse_datetime(_cell(raw_row, "date"))
            if date_only:
                dt = dt.replace(hour=9, minute=30)
                warnings.append("未提供成交时间，按 09:30 处理")
            name = _cell(raw_row, "name") or None
            reason = _cell(raw_row, "reason") or None
            rows.append({
                "row_no": row_no,
                "code": code,
                "name": name,
                "side": side,
                "price": float(price),
                "qty": int(qty),
                "ts": dt.replace(tzinfo=TZ).isoformat(),
                "ts_local": dt.strftime("%Y-%m-%d %H:%M:%S"),
                "reason": reason,
                "warnings": warnings,
                "duplicate_of": None,
            })
        except ValueError as exc:
            errors.append({"row_no": row_no, "error": str(exc)})

    if not rows and errors:
        raise StatementParseError(f"全部 {len(errors)} 行都无法解析：{errors[0]['error']}")

    return {
        "ok": True,
        "headers": headers,
        "mapping": {field: headers[idx] for field, idx in field_mapping.items()},
        "missing_optional": [FIELD_LABELS[f] for f in ("name", "reason") if f not in field_mapping],
        "rows": rows,
        "errors": errors,
        "total_rows": len(data_rows),
        "valid_rows": len(rows),
        "max_rows": MAX_IMPORT_ROWS,
        "note": "没有「理由」列的行导入后会触发 no_reason 规则（遵守纪律的评分口径，不代表导入错误）",
    }
