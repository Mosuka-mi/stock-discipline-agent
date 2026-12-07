"""把申万（或其他来源）的行业分类文件清洗成 services/industry.py 认识的 CSV。

用法（在 backend/ 下）：
    python scripts/import_industry.py 申万行业分类.xlsx
    python scripts/import_industry.py 行业.csv -o data/industry.csv --effective-date 2026-09-30

输出固定四列：code,industry_l1,industry_l2,effective_date
- code 统一成 6 位，去掉 .SH/.SZ/.BJ 后缀
- effective_date 缺失时用 --effective-date（默认今天），并明确警告
- 同一 (code, effective_date) 重复时保留最后一行
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from services.industry import DEFAULT_PATH, coverage, load_rows, normalize_code  # noqa: E402

CODE_ALIASES = ("code", "股票代码", "证券代码", "代码", "symbol")
L1_ALIASES = ("industry_l1", "一级行业", "行业一级", "申万一级", "所属行业")
L2_ALIASES = ("industry_l2", "二级行业", "行业二级", "申万二级")
DATE_ALIASES = ("effective_date", "生效日期", "纳入日期", "日期")


def _pick(columns: list[str], aliases: tuple[str, ...]) -> str | None:
    normalized = {str(c).strip().lower(): c for c in columns}
    for alias in aliases:
        if alias.lower() in normalized:
            return normalized[alias.lower()]
    return None


def _read(path: Path, header_row: int) -> pd.DataFrame:
    if path.suffix.lower() in (".xlsx", ".xls"):
        return pd.read_excel(path, dtype=str, header=header_row)
    return pd.read_csv(path, dtype=str, encoding="utf-8-sig", header=header_row)


def main() -> int:
    parser = argparse.ArgumentParser(description="清洗行业分类文件")
    parser.add_argument("input", type=Path)
    parser.add_argument("-o", "--output", type=Path, default=DEFAULT_PATH)
    parser.add_argument("--header-row", type=int, default=0, help="表头所在行，申万 Excel 常需调整")
    parser.add_argument("--effective-date", type=str, default=None,
                        help="文件里没有生效日期时使用，格式 YYYY-MM-DD，默认今天")
    args = parser.parse_args()

    if not args.input.exists():
        print(f"读不到文件：{args.input}")
        return 2

    df = _read(args.input, args.header_row)
    code_col = _pick(list(df.columns), CODE_ALIASES)
    l1_col = _pick(list(df.columns), L1_ALIASES)
    l2_col = _pick(list(df.columns), L2_ALIASES)
    date_col = _pick(list(df.columns), DATE_ALIASES)
    if code_col is None or l1_col is None:
        print(f"找不到代码列或一级行业列，实际列名：{list(df.columns)}")
        return 2

    default_date = args.effective_date or date.today().isoformat()
    if date_col is None:
        print(f"警告：没有生效日期列，统一使用 {default_date}——这会让所有历史交易都用同一版行业")

    records: dict[tuple[str, str], dict] = {}
    skipped = 0
    for _, row in df.iterrows():
        code = normalize_code(row.get(code_col))
        l1 = str(row.get(l1_col) or "").strip()
        if code is None or not l1 or l1.lower() == "nan":
            skipped += 1
            continue
        effective = str(row.get(date_col) or "").strip()[:10] if date_col else default_date
        if not effective or effective.lower() == "nan":
            effective = default_date
        records[(code, effective)] = {
            "code": code,
            "industry_l1": l1,
            "industry_l2": str(row.get(l2_col) or "").strip() if l2_col else "",
            "effective_date": effective,
        }

    rows = sorted(records.values(), key=lambda r: (r["code"], r["effective_date"]))
    if not rows:
        print(f"没有可用的行（跳过 {skipped} 行）")
        return 1

    args.output.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(args.output, index=False, encoding="utf-8-sig")

    stats = coverage(load_rows(args.output))
    print(f"已写入 {args.output}")
    print(f"行数 {stats['rows']} / 覆盖 {stats['codes']} 只 / 一级行业 {stats['industries_l1']} 个")
    print(f"重复版本 {stats['duplicate_versions']} 行 / 缺二级行业 {stats['missing_l2']} 行 / 跳过 {skipped} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
