from datetime import datetime, timedelta
from services.memory_archive import select_stale, should_archive

NOW = datetime(2026, 12, 15)


def _item(**kw):
    base = {
        "id": 1, "archived_at": None, "category": "fact", "importance": 50,
        "created_at": NOW - timedelta(days=400), "last_used_at": None,
    }
    base.update(kw)
    return base


def test_stale_fact_is_archived():
    assert select_stale([_item()], NOW) == [1]


def test_recent_or_protected_not_archived():
    rows = [
        _item(id=1, last_used_at=NOW - timedelta(days=10)),       # 最近访问过
        _item(id=2, category="preference"),                       # 偏好不自动归档
        _item(id=3, category="reflection", importance=80),
        _item(id=4, importance=70),
        _item(id=5, archived_at=NOW - timedelta(days=1)),
    ]
    assert select_stale(rows, NOW) == []


def test_exactly_stale_boundary():
    assert should_archive(
        archived_at=None, category="other", importance=50,
        created_at=NOW - timedelta(days=180), last_used_at=None, now=NOW,
    ) is True
    assert should_archive(
        archived_at=None, category="fact", importance=50,
        created_at=NOW - timedelta(days=179), last_used_at=None, now=NOW,
    ) is False
