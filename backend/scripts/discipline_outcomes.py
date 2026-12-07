"""纪律—结果对照（真实数据）：读 trade_logs + trade_outcomes，按合规/违纪对比收益与回撤。

用法（在 backend/ 下，需 Postgres 在跑）：
    python scripts/discipline_outcomes.py                          # 默认用户 demo，全历史
    python scripts/discipline_outcomes.py --user demo --start 2026-01-01 --end 2026-12-31
    python scripts/discipline_outcomes.py --refresh                # 先重算后验收益（需联网取行情）
    python scripts/discipline_outcomes.py --json out.json          # 另存 JSON

分组口径：零命中=合规，任意命中=违纪；只统计买入笔；两组各 >= min_sample 才下结论。
这是观测性对照（关联非因果），样本不足只给明细。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from database import session  # noqa: E402
from models import User  # noqa: E402
from services.discipline_outcomes import build_report  # noqa: E402
from services.trade_rows import load_rows  # noqa: E402


def _resolve_user(name: str) -> int | None:
    with session() as s:
        u = s.query(User).filter_by(name=name).first()
        return u.id if u else None


def _fmt(v) -> str:
    return f"{v:.3f}" if isinstance(v, (int, float)) else "—"


def _print_report(r: dict) -> None:
    c = r["count"]
    print("=" * 72)
    print("纪律—结果对照（真实流水）")
    print("=" * 72)
    print(f"区间 {r['range']['start']} ~ {r['range']['end']}")
    print(f"交易 {c['total']} 笔（买 {c['buy']} / 卖 {c['sell']}）；"
          f"买入中合规 {c['complied']} / 违纪 {c['violated']}；待补 T+5 {c['pending']} 笔")

    print(f"\n{'组':<8}{'n':>5}{'T+5均值%':>11}{'T+20均值%':>12}{'5日浮亏%':>11}{'T+5胜率%':>11}")
    for label, g in (("合规", r["complied"]), ("违纪", r["violated"])):
        print(f"{label:<8}{g['n']:>5}{_fmt(g['mean_ret_t5']):>11}{_fmt(g['mean_ret_t20']):>12}"
              f"{_fmt(g['mean_max_dd_5']):>11}{_fmt(g['win_rate_t5_pct']):>11}")

    print()
    if r["comparable"]:
        ct = r["contrast_violated_minus_complied"]
        print("对照（违纪 − 合规，负值=违纪组更差）：")
        for m, label in (("mean_ret_t5", "T+5 收益"), ("mean_ret_t20", "T+20 收益"),
                         ("mean_max_dd_5", "5日最大浮亏")):
            if m in ct:
                print(f"  {label:<12}{ct[m]:>9.3f}   {'违纪更差' if ct[m] < 0 else '违纪未更差'}")
    else:
        print(f"对照：样本不足（两组各需 >= {r['min_sample']} 笔 T+5），只给明细不下结论")

    if r["top_rules"]:
        print("\n高频违纪规则：" + "、".join(f"{x['rule']}×{x['count']}" for x in r["top_rules"]))
    print("=" * 72)


def main() -> int:
    parser = argparse.ArgumentParser(description="纪律—结果对照（真实流水）")
    parser.add_argument("--user", default="demo", help="用户名（默认 demo）")
    parser.add_argument("--start", type=date.fromisoformat, default=None, help="起始日 YYYY-MM-DD")
    parser.add_argument("--end", type=date.fromisoformat, default=None, help="截止日 YYYY-MM-DD")
    parser.add_argument("--min-sample", type=int, default=10, help="每组最少 T+5 样本数")
    parser.add_argument("--refresh", action="store_true", help="先重算后验收益（需联网）")
    parser.add_argument("--json", default=None, help="另存结果 JSON 的路径")
    args = parser.parse_args()

    uid = _resolve_user(args.user)
    if uid is None:
        print(f"用户 {args.user!r} 不存在")
        return 2

    if args.refresh:
        from services.trade_outcome import refresh_outcomes
        print("重算后验收益：", refresh_outcomes(uid))

    rows = load_rows(uid, args.start or date(2000, 1, 1), args.end or date.today())
    report = build_report(rows, min_sample=args.min_sample)
    _print_report(report)

    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"结果已存：{args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
