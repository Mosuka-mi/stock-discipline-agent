"""用 demo_pipeline 的合成流水演示「纪律—结果对照」。不连库、不联网。

注意：这里全是合成数据，只演示机制与字段口径，不代表任何真实收益。
真实结论需要积累你自己的交易流水后，把 build_demo() 换成 trade_rows.load_rows()。

用法（在 backend/ 下）：
    python scripts/demo_discipline_outcomes.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.demo_pipeline import build_demo  # noqa: E402
from services.discipline_outcomes import build_report  # noqa: E402

# 演示数据每组只有 9 笔买入，放低门槛才能看到对照（真实使用建议 >=10）
DEMO_MIN_SAMPLE = 5


def _print_report(r: dict) -> None:
    c = r["count"]
    print("=" * 72)
    print("纪律—结果对照（合成数据演示，非真实收益）")
    print("=" * 72)
    print(f"区间 {r['range']['start']} ~ {r['range']['end']}")
    print(f"交易 {c['total']} 笔（买 {c['buy']} / 卖 {c['sell']}）；"
          f"买入中合规 {c['complied']} / 违纪 {c['violated']}；待补 T+5 {c['pending']} 笔")
    print(f"分组口径：零命中=合规，任意命中=违纪（不按 verdict，避免 warn 命中被误判合规）")

    print(f"\n{'组':<8}{'n':>5}{'T+5均值%':>10}{'T+20均值%':>11}{'5日浮亏%':>10}{'T+5胜率%':>10}")
    for label, g in (("合规", r["complied"]), ("违纪", r["violated"])):
        def fmt(v):
            return f"{v:>10.3f}" if isinstance(v, (int, float)) else f"{'—':>10}"
        print(f"{label:<8}{g['n']:>5}{fmt(g['mean_ret_t5'])}{fmt(g['mean_ret_t20']):>11}"
              f"{fmt(g['mean_max_dd_5'])}{fmt(g['win_rate_t5_pct'])}")

    print()
    if r["comparable"]:
        ct = r["contrast_violated_minus_complied"]
        print("对照（违纪 − 合规，负值=违纪组更差）：")
        labels = {"mean_ret_t5": "T+5 收益", "mean_ret_t20": "T+20 收益", "mean_max_dd_5": "5日最大浮亏"}
        for m, label in labels.items():
            if m in ct:
                worse = "违纪更差" if ct[m] < 0 else "违纪未更差"
                print(f"  {label:<12} {ct[m]:>8.3f}   {worse}")
    else:
        print(f"对照：样本不足（两组各需 >= {r['min_sample']} 笔 T+5），只给明细不下结论")

    if r["top_rules"]:
        print("\n高频违纪规则：" + "、".join(f"{x['rule']}×{x['count']}" for x in r["top_rules"]))
    print("=" * 72)


if __name__ == "__main__":
    demo = build_demo()
    _print_report(build_report(demo["rows"], min_sample=DEMO_MIN_SAMPLE))
