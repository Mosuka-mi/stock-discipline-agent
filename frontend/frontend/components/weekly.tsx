"use client";

import { useCallback, useEffect, useState } from "react";
import { AUTH_HEADERS } from "@/lib/auth";
import { API } from "@/lib/api";

type GroupStats = {
  n: number;
  mean_ret_t5: number | null;
  win_rate_pct: number | null;
};

type WeeklyReport = {
  week: { start: string; end: string; iso_week: number };
  count: { total: number; buy: number; sell: number };
  compliance: {
    ok: number;
    risky: number;
    violation: number;
    rate_pct: number | null;
    insufficient_sample: boolean;
  };
  top_rules: { rule: string; count: number; penalty_sum: number }[];
  outcome: {
    ok: GroupStats | null;
    bad: GroupStats | null;
    bench_mean_ret_t5: number | null;
    comparable: boolean;
  };
  pending: number;
  worst_trade: { code: string; name: string; max_dd_5: number; verdict: string } | null;
  score: { mean: number | null; min: number | null; max: number | null };
  by_day: {
    date: string;
    weekday: number;
    total: number;
    buy: number;
    sell: number;
    violations: number;
  }[];
  by_stock: {
    code: string;
    name: string | null;
    count: number;
    violations: number;
    penalty_sum: number;
  }[];
  hits_total: number;
  penalty_total: number;
};

type Narrative = {
  headline: string;
  overview: string;
  discipline_review: string;
  behavior_patterns: string[];
  outcome_review: string;
  best_trade: string;
  worst_trade: string;
  week_over_week: string;
  next_week_actions: string[];
  data_gaps: string[];
  disclaimer: string;
};

type AiReport = {
  report: WeeklyReport;
  narrative: Narrative | null;
  meta: {
    model: string | null;
    fallback: boolean;
    stale: boolean;
    created_at: string | null;
    updated_at: string | null;
  } | null;
  cached?: boolean;
  fallback_reason?: string | null;
};

function pad(n: number) {
  return String(n).padStart(2, "0");
}

function ymd(d: Date) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function mondayOf(d: Date) {
  const copy = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const diff = (copy.getDay() + 6) % 7; // 周一=0
  copy.setDate(copy.getDate() - diff);
  return copy;
}

function fmt(v: number | null | undefined, digits = 2) {
  return v === null || v === undefined ? "—" : v.toFixed(digits);
}

export default function Weekly() {
  const [weekStart, setWeekStart] = useState("");
  const [minSample, setMinSample] = useState(5);
  // 报告实际使用的口径：改了下拉框但没点「查询」时，生成/沉淀仍跟已加载报告一致
  const [loadedMinSample, setLoadedMinSample] = useState(5);
  const [report, setReport] = useState<WeeklyReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reflection, setReflection] = useState("");
  const [writing, setWriting] = useState(false);
  const [ai, setAi] = useState<AiReport | null>(null);
  const [aiLoading, setAiLoading] = useState(false);
  const [aiError, setAiError] = useState("");

  // 默认选「交易最多的一周」：打开页面就能看到有内容的周报
  useEffect(() => {
    (async () => {
      try {
        const res = await fetch(`${API}/trades?limit=200`, {
          headers: { ...AUTH_HEADERS },
        });
        const json = await res.json();
        const rows: { ts?: string }[] = json?.data ?? [];
        const counts = new Map<string, number>();
        for (const row of rows) {
          if (!row.ts) continue;
          const d = new Date(row.ts.replace(" ", "T"));
          if (Number.isNaN(d.getTime())) continue;
          const key = ymd(mondayOf(d));
          counts.set(key, (counts.get(key) ?? 0) + 1);
        }
        let best = "";
        let bestCount = -1;
        for (const [key, n] of counts) {
          if (n > bestCount || (n === bestCount && key > best)) {
            best = key;
            bestCount = n;
          }
        }
        setWeekStart(best || ymd(mondayOf(new Date())));
      } catch {
        setWeekStart(ymd(mondayOf(new Date())));
      }
    })();
  }, []);

  const fetchReport = useCallback(
    async (start: string) => {
      if (!start) return;
      try {
        setLoading(true);
        setAi(null);
        setAiError("");
        const params = new URLSearchParams({ week_start: start, min_sample: String(minSample) });
        const res = await fetch(`${API}/trades/weekly?${params}`, {
          headers: { ...AUTH_HEADERS },
        });
        const json = await res.json();
        if (!res.ok) {
          setError(json.detail || "加载失败");
          return;
        }
        setReport(json);
        setLoadedMinSample(minSample);
        setError("");
        setReflection("");

        // AI 周报单独取：读失败不影响统计展示
        try {
          const aiRes = await fetch(`${API}/trades/weekly/report?${params}`, {
            headers: { ...AUTH_HEADERS },
          });
          const aiJson = await aiRes.json();
          if (aiRes.ok) {
            setAi(aiJson.data ?? null);
          } else {
            setAiError(aiJson.detail || "AI 周报读取失败");
          }
        } catch {
          setAiError("AI 周报读取失败");
        }
      } catch {
        setError("加载失败：请确认后端已启动");
      } finally {
        setLoading(false);
      }
    },
    [minSample],
  );

  useEffect(() => {
    if (weekStart) fetchReport(weekStart);
  }, [weekStart, fetchReport]);

  async function writeReflection() {
    if (!report || report.count.total === 0 || writing) return;
    try {
      setWriting(true);
      setReflection("");
      const params = new URLSearchParams({ week_start: weekStart, min_sample: String(loadedMinSample) });
      const res = await fetch(`${API}/trades/weekly/reflection?${params}`, {
        method: "POST",
        headers: { ...AUTH_HEADERS },
      });
      const json = await res.json();
      const data = json?.data ?? {};
      if (!res.ok || json.ok === false) {
        setReflection(data.error || "沉淀失败");
      } else if (data.written === false) {
        setReflection(data.reason || "该周没有可沉淀的内容");
      } else {
        setReflection(data.duplicate ? "这周已经沉淀过，未重复写入" : "已沉淀为一条 reflection 记忆");
      }
    } catch {
      setReflection("沉淀失败：网络错误");
    } finally {
      setWriting(false);
    }
  }

  async function generateAi(force: boolean) {
    if (!report || report.count.total === 0 || aiLoading) return;
    try {
      setAiLoading(true);
      setAiError("");
      const params = new URLSearchParams({
        week_start: weekStart,
        min_sample: String(loadedMinSample),
        force: String(force),
      });
      const res = await fetch(`${API}/trades/weekly/report?${params}`, {
        method: "POST",
        headers: { ...AUTH_HEADERS },
      });
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        setAiError(json.detail || "生成失败");
        return;
      }
      setAi(json.data);
      if (json.data?.meta?.fallback) {
        setAiError("模型输出未通过校验或调用失败，已降级为规则文案（数字仍然准确）");
      }
    } catch {
      setAiError("生成失败：网络错误或模型超时");
    } finally {
      setAiLoading(false);
    }
  }

  const c = report?.compliance;
  const o = report?.outcome;

  return (
    <div className="h-full overflow-y-auto px-6 py-6">
      {/* 查询条件 */}
      <div className="mb-6 rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col text-xs text-gray-500">
            周起始（周一）
            <input
              type="date"
              value={weekStart}
              onChange={(e) => setWeekStart(e.target.value)}
              className="mt-1 rounded-lg border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-400"
            />
          </label>
          <label className="flex flex-col text-xs text-gray-500">
            每组最少样本
            <select
              value={minSample}
              onChange={(e) => setMinSample(Number(e.target.value))}
              className="mt-1 rounded-lg border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-400"
            >
              {[3, 5, 10].map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>
          <button
            onClick={() => fetchReport(weekStart)}
            className="rounded-lg bg-blue-500 px-4 py-2 text-sm font-medium text-white hover:bg-blue-600"
          >
            查询
          </button>
          <button
            onClick={writeReflection}
            disabled={writing || !report || report.count.total === 0}
            className="rounded-lg bg-gray-100 px-4 py-2 text-sm font-medium text-gray-600 hover:bg-gray-200 disabled:opacity-50"
          >
            {writing ? "沉淀中…" : "沉淀为记忆"}
          </button>
        </div>
        {reflection && <p className="mt-3 text-xs text-gray-500">{reflection}</p>}
        {error && <p className="mt-3 text-sm text-red-500">{error}</p>}
      </div>

      {loading && <p className="text-sm text-gray-400">加载中…</p>}

      {!loading && report && (
        <>
          <div className="mb-6">
            <h2 className="text-lg font-semibold text-gray-900">
              第 {report.week.iso_week} 周
              <span className="ml-2 text-sm font-normal text-gray-400">
                {report.week.start} ~ {report.week.end}
              </span>
            </h2>
          </div>

          {report.count.total === 0 ? (
            <div className="rounded-2xl bg-white p-8 text-center text-sm text-gray-500 shadow-sm ring-1 ring-gray-100">
              这一周没有交易。换一个周起始日期，或者在对话里先记几笔交易。
            </div>
          ) : (
            <>
              {/* AI 周报：统计归规则，叙事归模型 */}
              <div className="mb-6 rounded-2xl bg-slate-900 p-6 text-white shadow-sm">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div>
                    <h3 className="text-base font-semibold">AI 周报解读</h3>
                    <p className="mt-1 text-xs text-slate-300">
                      数字由规则统计，文字由模型基于这些数字生成；不构成投资建议。
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {ai?.meta?.fallback && (
                      <span className="rounded-full bg-amber-400/15 px-2.5 py-1 text-[11px] text-amber-300">
                        规则文案（模型未通过校验）
                      </span>
                    )}
                    {ai?.meta?.stale && (
                      <span className="rounded-full bg-sky-400/15 px-2.5 py-1 text-[11px] text-sky-300">
                        数据已变化
                      </span>
                    )}
                    {ai?.cached && (
                      <span className="rounded-full bg-white/10 px-2.5 py-1 text-[11px] text-slate-300">
                        已复用上次结果
                      </span>
                    )}
                    <button
                      onClick={() => generateAi(Boolean(ai?.narrative))}
                      disabled={aiLoading || report.count.total === 0}
                      className="rounded-lg bg-white px-4 py-2 text-sm font-medium text-slate-900 hover:bg-slate-100 disabled:opacity-50"
                    >
                      {aiLoading ? "生成中…" : ai?.narrative ? "重新生成" : "生成 AI 周报"}
                    </button>
                  </div>
                </div>

                {aiLoading && (
                  <p className="mt-4 text-sm text-slate-300">
                    模型正在读这一周的数据，通常 10~30 秒…
                  </p>
                )}
                {aiError && <p className="mt-3 text-xs text-amber-300">{aiError}</p>}

                {ai?.narrative ? (
                  <article className="mt-5">
                    <p className="text-lg font-semibold leading-relaxed">{ai.narrative.headline}</p>
                    <p className="mt-3 text-sm leading-6 text-slate-200">{ai.narrative.overview}</p>

                    <section className="mt-5 border-t border-white/10 pt-4">
                      <h4 className="text-xs font-medium uppercase tracking-wide text-slate-400">
                        纪律执行
                      </h4>
                      <p className="mt-2 text-sm leading-6 text-slate-200">
                        {ai.narrative.discipline_review}
                      </p>
                    </section>

                    <section className="mt-4 border-t border-white/10 pt-4">
                      <h4 className="text-xs font-medium uppercase tracking-wide text-slate-400">
                        行为模式
                      </h4>
                      <ul className="mt-2 list-disc space-y-1 pl-5 text-sm leading-6 text-slate-200">
                        {ai.narrative.behavior_patterns.map((p, i) => (
                          <li key={i}>{p}</li>
                        ))}
                      </ul>
                    </section>

                    <section className="mt-4 border-t border-white/10 pt-4">
                      <h4 className="text-xs font-medium uppercase tracking-wide text-slate-400">
                        收益对照
                      </h4>
                      <p className="mt-2 text-sm leading-6 text-slate-200">
                        {ai.narrative.outcome_review}
                      </p>
                    </section>

                    <div className="mt-4 grid gap-4 border-t border-white/10 pt-4 md:grid-cols-2">
                      <div>
                        <h4 className="text-xs font-medium uppercase tracking-wide text-slate-400">
                          最好的一笔
                        </h4>
                        <p className="mt-2 text-sm leading-6 text-emerald-300">
                          {ai.narrative.best_trade}
                        </p>
                      </div>
                      <div>
                        <h4 className="text-xs font-medium uppercase tracking-wide text-slate-400">
                          最差的一笔
                        </h4>
                        <p className="mt-2 text-sm leading-6 text-rose-300">
                          {ai.narrative.worst_trade}
                        </p>
                      </div>
                    </div>

                    <section className="mt-4 border-t border-white/10 pt-4">
                      <h4 className="text-xs font-medium uppercase tracking-wide text-slate-400">
                        环比上周
                      </h4>
                      <p className="mt-2 text-sm leading-6 text-slate-200">
                        {ai.narrative.week_over_week}
                      </p>
                    </section>

                    <section className="mt-4 border-t border-white/10 pt-4">
                      <h4 className="text-xs font-medium uppercase tracking-wide text-slate-400">
                        下周纪律动作
                      </h4>
                      <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm leading-6 text-slate-200">
                        {ai.narrative.next_week_actions.map((p, i) => (
                          <li key={i}>{p}</li>
                        ))}
                      </ol>
                    </section>

                    {ai.narrative.data_gaps.length > 0 && (
                      <section className="mt-4 border-t border-white/10 pt-4">
                        <h4 className="text-xs font-medium uppercase tracking-wide text-slate-400">
                          数据缺口
                        </h4>
                        <ul className="mt-2 space-y-1 text-xs leading-5 text-amber-200/90">
                          {ai.narrative.data_gaps.map((p, i) => (
                            <li key={i}>· {p}</li>
                          ))}
                        </ul>
                      </section>
                    )}

                    <p className="mt-5 border-t border-white/10 pt-3 text-[11px] text-slate-400">
                      {ai.narrative.disclaimer}
                      {ai.meta?.model && ` · 模型 ${ai.meta.model}`}
                      {ai.meta?.updated_at && ` · 生成于 ${ai.meta.updated_at}`}
                    </p>
                  </article>
                ) : (
                  !aiLoading && (
                    <p className="mt-4 text-sm text-slate-300">
                      还没有生成。点右上角「生成 AI 周报」，模型会基于本周统计写一份完整的文字周报。
                    </p>
                  )
                )}
              </div>

              <h3 className="mb-3 text-sm font-medium text-gray-500">统计明细</h3>

              {/* 概览 */}
              <div className="mb-6 grid grid-cols-4 gap-4 xl:grid-cols-7">
                {[
                  { label: "总交易", value: report.count.total },
                  { label: "买入", value: report.count.buy },
                  { label: "卖出", value: report.count.sell },
                  { label: "平均分", value: report.score?.mean ?? "—" },
                  {
                    label: "违规次数",
                    value: (c?.risky ?? 0) + (c?.violation ?? 0),
                  },
                  { label: "合规率", value: c?.rate_pct === null ? "—" : `${c?.rate_pct}%` },
                  { label: "待补 T+5", value: report.pending },
                ].map((card) => (
                  <div key={card.label} className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                    <p className="text-sm text-gray-500">{card.label}</p>
                    <p className="mt-1 text-2xl font-semibold text-gray-900">{card.value}</p>
                  </div>
                ))}
              </div>

              {/* 合规分布 */}
              <div className="mb-6 rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                <h3 className="mb-3 font-medium text-gray-800">合规分布</h3>
                <div className="flex flex-wrap gap-3 text-sm">
                  <span className="rounded-full bg-emerald-50 px-3 py-1 text-emerald-700">
                    合规 {c?.ok}
                  </span>
                  <span className="rounded-full bg-amber-50 px-3 py-1 text-amber-700">
                    有风险 {c?.risky}
                  </span>
                  <span className="rounded-full bg-red-50 px-3 py-1 text-red-700">
                    违规 {c?.violation}
                  </span>
                  {c?.insufficient_sample && (
                    <span className="text-xs text-gray-400">样本不足 {loadedMinSample} 笔，仅作参考</span>
                  )}
                </div>
              </div>

              {/* 每日分布 */}
              <div className="mb-6 rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                <h3 className="mb-3 font-medium text-gray-800">每日交易分布</h3>
                <div className="grid grid-cols-7 gap-2">
                  {(report.by_day ?? []).map((d) => {
                    const weekday = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][
                      d.weekday - 1
                    ];
                    return (
                      <div
                        key={d.date}
                        className={`rounded-xl p-3 ${
                          d.violations > 0 ? "bg-red-50/70" : d.total > 0 ? "bg-gray-50" : "bg-gray-50/40"
                        }`}
                      >
                        <p className="text-[11px] text-gray-400">
                          {weekday} · {d.date.slice(5)}
                        </p>
                        <p className="mt-1 text-xl font-semibold text-gray-900">{d.total}</p>
                        <p className="text-[11px] text-gray-400">
                          买 {d.buy} / 卖 {d.sell}
                        </p>
                        {d.violations > 0 && (
                          <p className="mt-1 text-[11px] text-red-500">违规 {d.violations}</p>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* 违规分布 */}
              <div className="mb-6 rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                <h3 className="mb-3 font-medium text-gray-800">
                  本周高频违规
                  {report.penalty_total > 0 && (
                    <span className="ml-2 text-xs font-normal text-gray-400">
                      累计扣分 {report.penalty_total}
                    </span>
                  )}
                </h3>
                {report.top_rules.length === 0 ? (
                  <p className="text-sm text-gray-400">没有命中的规则。</p>
                ) : (
                  <div className="flex flex-wrap gap-2">
                    {report.top_rules.map((r) => (
                      <span key={r.rule} className="rounded-full bg-red-50 px-3 py-1 text-xs text-red-600">
                        {r.rule} × {r.count}
                        <span className="ml-1 text-red-400">扣 {r.penalty_sum}</span>
                      </span>
                    ))}
                  </div>
                )}
              </div>

              {/* 个股分布 */}
              {(report.by_stock ?? []).length > 0 && (
                <div className="mb-6 overflow-hidden rounded-2xl bg-white shadow-sm ring-1 ring-gray-100">
                  <div className="px-5 py-4">
                    <h3 className="font-medium text-gray-800">个股分布</h3>
                    <p className="mt-1 text-xs text-gray-400">
                      按交易笔数排序；违规次数含 risky / violation
                    </p>
                  </div>
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-y border-gray-100 bg-gray-50 text-left text-gray-500">
                        <th className="px-5 py-3 font-normal">股票</th>
                        <th className="px-5 py-3 font-normal text-right">笔数</th>
                        <th className="px-5 py-3 font-normal text-right">违规</th>
                        <th className="px-5 py-3 font-normal text-right">扣分</th>
                      </tr>
                    </thead>
                    <tbody>
                      {report.by_stock.slice(0, 8).map((s) => (
                        <tr key={s.code} className="border-b border-gray-50 last:border-0">
                          <td className="px-5 py-3 text-gray-800">
                            {s.name || "—"}
                            <span className="ml-2 text-xs text-gray-400">{s.code}</span>
                          </td>
                          <td className="px-5 py-3 text-right text-gray-600">{s.count}</td>
                          <td
                            className={`px-5 py-3 text-right ${
                              s.violations > 0 ? "text-red-500" : "text-gray-600"
                            }`}
                          >
                            {s.violations}
                          </td>
                          <td className="px-5 py-3 text-right text-gray-600">{s.penalty_sum}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {/* 收益对照 */}
              <div className="mb-6 overflow-hidden rounded-2xl bg-white shadow-sm ring-1 ring-gray-100">
                <div className="px-5 py-4">
                  <h3 className="font-medium text-gray-800">合规 vs 违规（仅买入笔，T+5）</h3>
                  <p className="mt-1 text-xs text-gray-400">
                    合规 = verdict ok；违规 = risky / violation；基准为沪深300
                  </p>
                </div>
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-y border-gray-100 bg-gray-50 text-left text-gray-500">
                      <th className="px-5 py-3 font-normal">组</th>
                      <th className="px-5 py-3 font-normal text-right">笔数</th>
                      <th className="px-5 py-3 font-normal text-right">T+5 均值%</th>
                      <th className="px-5 py-3 font-normal text-right">T+5 胜率%</th>
                    </tr>
                  </thead>
                  <tbody>
                    {([
                      { label: "合规", group: o?.ok },
                      { label: "违规", group: o?.bad },
                    ] as { label: string; group: GroupStats | null | undefined }[]).map(
                      ({ label, group: g }) => (
                        <tr key={label} className="border-b border-gray-50 last:border-0">
                          <td className="px-5 py-4 font-medium text-gray-800">{label}</td>
                          <td className="px-5 py-4 text-right text-gray-600">{g ? g.n : 0}</td>
                          <td className="px-5 py-4 text-right text-gray-600">{fmt(g?.mean_ret_t5)}</td>
                          <td className="px-5 py-4 text-right text-gray-600">{fmt(g?.win_rate_pct, 1)}</td>
                        </tr>
                      ),
                    )}
                  </tbody>
                </table>
                <div className="px-5 pb-4 pt-2 text-xs text-gray-400">
                  {o?.comparable
                    ? `两组各 ≥ ${loadedMinSample} 笔，可下结论；基准 T+5 ${fmt(o.bench_mean_ret_t5)}%。`
                    : `样本不足（两组各需 ≥ ${loadedMinSample} 笔 T+5），只给明细，不给结论。`}
                </div>
              </div>

              {/* 最差一笔 */}
              {report.worst_trade && (
                <div className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                  <h3 className="mb-2 font-medium text-gray-800">本周回撤最大的一笔</h3>
                  <p className="text-sm text-gray-600">
                    {report.worst_trade.name}（{report.worst_trade.code}）· 5 日最大浮亏{" "}
                    <span className="font-medium text-red-500">{report.worst_trade.max_dd_5}%</span> ·{" "}
                    {report.worst_trade.verdict}
                  </p>
                </div>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}