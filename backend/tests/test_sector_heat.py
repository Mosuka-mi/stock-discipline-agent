"""板块热度：分位计算与快照选择，全部离线。"""

from __future__ import annotations

import json

import pytest

from services.sector_heat import MIN_SAMPLES, for_code, load_snapshot, percentile, retry


def test_percentile_basic():
    series = list(range(100))
    assert percentile(series, 50) == 50.0
    assert percentile(series, -1) == 0.0


def test_percentile_insufficient_samples():
    assert percentile(list(range(MIN_SAMPLES - 1)), 3) is None


def test_percentile_ignores_nan_and_none():
    series = [float("nan"), None, *range(MIN_SAMPLES)]
    assert percentile(series, 10) == round(10 / MIN_SAMPLES * 100, 1)


def test_retry_succeeds_after_transient_failures():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("RemoteDisconnected")
        return "ok"

    assert retry(flaky, attempts=3, base_delay=0) == "ok"
    assert calls["n"] == 3


def test_retry_gives_up_and_raises():
    calls = {"n": 0}

    def always_fail():
        calls["n"] += 1
        raise RuntimeError("blocked")

    with pytest.raises(RuntimeError, match="blocked"):
        retry(always_fail, attempts=2, base_delay=0)
    assert calls["n"] == 2


def test_load_snapshot_missing_and_broken(tmp_path):
    assert load_snapshot(tmp_path / "nope.json") is None

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert load_snapshot(broken) is None


def test_for_code_selects_sector(tmp_path):
    snapshot = {
        "as_of": "2026-12-02",
        "code_sector": {"600519": "白酒"},
        "sectors": {
            "白酒": {
                "metrics": [{"name": "板块成交额", "value": 120.5, "unit": "亿", "pct": 82.0}],
                "note": "东财行业板块",
            }
        },
    }
    path = tmp_path / "sector_heat.json"
    path.write_text(json.dumps(snapshot, ensure_ascii=False), encoding="utf-8")

    block = for_code(load_snapshot(path), "600519")
    assert block["sector"] == "白酒"
    assert block["as_of"] == "2026-12-02"
    assert block["metrics"][0]["pct"] == 82.0
    assert for_code(load_snapshot(path), "000001") is None
    assert for_code(None, "600519") is None
