"""行业表：代码归一、时点选择、覆盖率。"""

from services.industry import coverage, industry_for, load_rows, normalize_code

CSV = """code,industry_l1,industry_l2,effective_date
600519.SH,食品饮料,白酒,2024-01-01
600519.SH,电子,半导体,2026-11-01
1,银行,股份制银行,2024-01-01
000001.SZ,银行,股份制银行,2025-01-01
,缺失行业,,2024-01-01
"""


def _write(tmp_path) -> "object":
    path = tmp_path / "industry.csv"
    path.write_text(CSV, encoding="utf-8-sig")
    return path


def test_normalize_code():
    assert normalize_code("600519.SH") == "600519"
    assert normalize_code("sz000001") == "000001"
    assert normalize_code("1") == "000001"
    assert normalize_code("abc") is None


def test_load_rows_skips_bad_lines(tmp_path):
    rows = load_rows(_write(tmp_path))

    assert len(rows) == 4                       # 空代码那行被跳过
    assert {r["code"] for r in rows} == {"600519", "000001"}


def test_industry_for_respects_effective_date(tmp_path):
    rows = load_rows(_write(tmp_path))

    old = industry_for("600519", "2026-10-15", rows)
    new = industry_for("600519", "2026-11-02", rows)

    assert old["industry_l1"] == "食品饮料"      # 用当时生效的那版
    assert new["industry_l1"] == "电子"
    assert industry_for("000002", "2026-10-15", rows) is None


def test_coverage(tmp_path):
    stats = coverage(load_rows(_write(tmp_path)))

    assert stats["rows"] == 4
    assert stats["codes"] == 2
    assert stats["industries_l1"] == 3
    assert stats["duplicate_versions"] == 0


def test_missing_file_returns_empty():
    assert load_rows("no_such_industry.csv") == []
