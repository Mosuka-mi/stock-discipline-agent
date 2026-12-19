"use client";

import { useCallback, useEffect, useState } from "react";
import { AUTH_HEADERS } from "@/lib/auth";
import { API } from "@/lib/api";

type LlmRow = {
  route: string | null;
  phase: string;
  calls: number;
  tokens: number;
  cached_tokens: number;
  avg_latency_ms: number | null;
  avg_first_token_ms: number | null;
};
type ToolRow = {
  tool_name: string;
  calls: number;
  failed: number;
  avg_latency_ms: number | null;
};
type UsageSummary = { days: number; llm: LlmRow[]; tools: ToolRow[] };
type Step =
  | {
      kind: "llm";
      at: string | null;
      phase: string | null;
      route: string | null;
      model: string | null;
      total_tokens: number | null;
      latency_ms: number | null;
      first_token_ms: number | null;
    }
  | {
      kind: "tool";
      at: string | null;
      tool_name: string | null;
      status: string | null;
      latency_ms: number | null;
    };
type Trace = {
  request_id: string;
  started_at: string | null;
  ended_at: string | null;
  route: string | null;
  step_count: number;
  steps: Step[];
  totals: {
    llm_calls: number;
    tool_calls: number;
    failed_tools: number;
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
    llm_latency_ms: number;
    tool_latency_ms: number;
    first_token_ms: number | null;
  };
};
type Limits = {
  quota?: { limits?: Record<string, number>; used?: Record<string, number>; exceeded?: string[] };
  circuits?: Record<string, { failures: number; open: boolean; open_seconds_left: number; last_error?: string | null }>;
};

const PHASE_LABEL: Record<string, string> = {
  tool: "工具决策", answer: "最终回答", summary: "滚动摘要", fast_path: "行情快路",
  postmortem: "事后评价", weekly: "周报", monthly: "月报", conflict: "记忆冲突", embedding: "向量化",
};

const fmtMs = (v: number | null | undefined) =>
  v == null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(2)}s` : `${Math.round(v)}ms`;

const shortTime = (s: string | null) => (s ? s.replace("T", " ").slice(5, 19) : "—");

export default function Usage() {
  const [days, setDays] = useState(7);
  const [summary, setSummary] = useState<UsageSummary | null>(null);
  const [traces, setTraces] = useState<Trace[]>([]);
  const [limits, setLimits] = useState<Limits | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async (d: number) => {
    setLoading(true);
    setError("");
    try {
      const headers = { ...AUTH_HEADERS };
      const [usageRes, tracesRes, limitsRes] = await Promise.all([
        fetch(`${API}/system/usage-summary?days=${d}`, { headers }),
        fetch(`${API}/system/traces?days=${d}&limit=12`, { headers }),
        fetch(`${API}/system/limits`, { headers }),
      ]);
      const usageJson = await usageRes.json();
      const tracesJson = await tracesRes.json();
      const limitsJson = await limitsRes.json();
      if (!usageRes.ok || usageJson.ok === false) throw new Error(usageJson.detail || "加载失败");
      setSummary(usageJson.data as UsageSummary);
      setTraces((tracesJson.data?.traces ?? []) as Trace[]);
      setLimits((limitsJson.data ?? null) as Limits | null);
    } catch {
      setError("观测数据加载失败：请确认后端服务可用");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load(days);
  }, [days, load]);

  const totalLlmCalls = summary?.llm.reduce((a, r) => a + r.calls, 0) ?? 0;
  const totalTokens = summary?.llm.reduce((a, r) => a + r.tokens, 0) ?? 0;
  const totalCached = summary?.llm.reduce((a, r) => a + (r.cached_tokens ?? 0), 0) ?? 0;
  const totalToolCalls = summary?.tools.reduce((a, r) => a + r.calls, 0) ?? 0;
  const failedToolCalls = summary?.tools.reduce((a, r) => a + r.failed, 0) ?? 0;
  const quotaEntries = Object.entries(limits?.quota?.used ?? {});

  return (
    <div className="h-full overflow-y-auto bg-gray-50/60">
      <div className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-6 lg:px-8">
        <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold text-gray-900">用量与轨迹观测</h1>
            <p className="mt-1 text-sm text-gray-500">
              按请求看一次问答的步骤时间线（模型决策 → 工具调用 → 最终回答），以及按路由/阶段聚合的
              Token、延迟与失败率。
            </p>
          </div>
          <div className="flex gap-1 rounded-xl bg-white p-1 shadow-sm ring-1 ring-gray-100" role="group" aria-label="统计天数">
            {[1, 7, 30].map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => setDays(d)}
                className={`rounded-lg px-3 py-1.5 text-xs font-medium ${
                  days === d ? "bg-blue-500 text-white" : "text-gray-500 hover:bg-gray-100"
                }`}
              >
                近 {d} 天
              </button>
            ))}
          </div>
        </div>

        {error && (
          <div role="alert" className="mb-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-600">
            {error}
          </div>
        )}

        {/* 指标卡 */}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
            <div className="text-xs text-gray-400">模型调用</div>
            <div className="mt-1 text-2xl font-semibold text-gray-900">{loading ? "…" : totalLlmCalls}</div>
            <div className="mt-0.5 text-[11px] text-gray-400">含工具决策 / 回答 / 摘要等</div>
          </div>
          <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
            <div className="text-xs text-gray-400">总 Token</div>
            <div className="mt-1 text-2xl font-semibold text-gray-900">
              {loading ? "…" : totalTokens.toLocaleString()}
            </div>
            <div className="mt-0.5 text-[11px] text-gray-400">
              其中命中前缀缓存 {totalCached.toLocaleString()}
            </div>
          </div>
          <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
            <div className="text-xs text-gray-400">工具调用</div>
            <div className="mt-1 text-2xl font-semibold text-gray-900">{loading ? "…" : totalToolCalls}</div>
            <div className="mt-0.5 text-[11px] text-gray-400">
              失败 {failedToolCalls} 次
            </div>
          </div>
          <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
            <div className="text-xs text-gray-400">配额</div>
            <div className="mt-1 text-sm font-medium text-gray-800">
              {quotaEntries.length === 0
                ? "—"
                : quotaEntries.map(([key, value]) => `${key} ${value}`).join(" · ")}
            </div>
            <div className="mt-0.5 text-[11px] text-gray-400">
              {limits?.quota?.exceeded?.length ? `已超限：${limits.quota.exceeded.join("、")}` : "未超限"}
            </div>
          </div>
        </div>

        <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          {/* LLM 聚合 */}
          <section className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
            <h2 className="text-sm font-semibold text-gray-800">模型调用（按路由 / 阶段）</h2>
            <div className="mt-3 overflow-x-auto">
              <table className="w-full min-w-[520px] text-left text-xs">
                <thead className="text-gray-400">
                  <tr>
                    <th className="py-2 pr-3 font-normal">路由 / 阶段</th>
                    <th className="py-2 pr-3 text-right font-normal">次数</th>
                    <th className="py-2 pr-3 text-right font-normal">Tokens</th>
                    <th className="py-2 pr-3 text-right font-normal">缓存</th>
                    <th className="py-2 pr-3 text-right font-normal">平均延迟</th>
                    <th className="py-2 text-right font-normal">平均首字</th>
                  </tr>
                </thead>
                <tbody>
                  {(summary?.llm ?? []).map((row, idx) => (
                    <tr key={`${row.route}-${row.phase}-${idx}`} className="border-t border-gray-50">
                      <td className="py-2 pr-3 text-gray-700">
                        {row.route ?? "—"} <span className="text-gray-400">/ {PHASE_LABEL[row.phase] ?? row.phase}</span>
                      </td>
                      <td className="py-2 pr-3 text-right tabular-nums text-gray-600">{row.calls}</td>
                      <td className="py-2 pr-3 text-right tabular-nums text-gray-600">{row.tokens.toLocaleString()}</td>
                      <td className="py-2 pr-3 text-right tabular-nums text-gray-500">{row.cached_tokens ?? 0}</td>
                      <td className="py-2 pr-3 text-right tabular-nums text-gray-600">{fmtMs(row.avg_latency_ms)}</td>
                      <td className="py-2 text-right tabular-nums text-gray-600">{fmtMs(row.avg_first_token_ms)}</td>
                    </tr>
                  ))}
                  {!loading && (summary?.llm ?? []).length === 0 && (
                    <tr><td colSpan={6} className="py-6 text-center text-gray-400">暂无模型调用记录</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>

          {/* 工具聚合 */}
          <section className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
            <h2 className="text-sm font-semibold text-gray-800">工具调用（按工具）</h2>
            <div className="mt-3 overflow-x-auto">
              <table className="w-full min-w-[420px] text-left text-xs">
                <thead className="text-gray-400">
                  <tr>
                    <th className="py-2 pr-3 font-normal">工具</th>
                    <th className="py-2 pr-3 text-right font-normal">次数</th>
                    <th className="py-2 pr-3 text-right font-normal">失败</th>
                    <th className="py-2 text-right font-normal">平均延迟</th>
                  </tr>
                </thead>
                <tbody>
                  {(summary?.tools ?? []).map((row) => (
                    <tr key={row.tool_name} className="border-t border-gray-50">
                      <td className="py-2 pr-3 font-mono text-gray-700">{row.tool_name}</td>
                      <td className="py-2 pr-3 text-right tabular-nums text-gray-600">{row.calls}</td>
                      <td className={`py-2 pr-3 text-right tabular-nums ${row.failed > 0 ? "text-red-500" : "text-gray-400"}`}>
                        {row.failed}
                      </td>
                      <td className="py-2 text-right tabular-nums text-gray-600">{fmtMs(row.avg_latency_ms)}</td>
                    </tr>
                  ))}
                  {!loading && (summary?.tools ?? []).length === 0 && (
                    <tr><td colSpan={4} className="py-6 text-center text-gray-400">暂无工具调用记录</td></tr>
                  )}
                </tbody>
              </table>
            </div>
            {limits?.circuits && Object.keys(limits.circuits).length > 0 && (
              <div className="mt-4 border-t border-gray-50 pt-3">
                <h3 className="text-xs font-medium text-gray-500">熔断状态</h3>
                <div className="mt-1.5 flex flex-wrap gap-2">
                  {Object.entries(limits.circuits).map(([name, state]) => (
                    <span
                      key={name}
                      className={`rounded-full px-2.5 py-1 text-[11px] ${
                        state.open ? "bg-red-50 text-red-600" : "bg-gray-100 text-gray-500"
                      }`}
                    >
                      {name} · 失败 {state.failures}{state.open ? ` · 打开 ${state.open_seconds_left}s` : ""}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </section>
        </div>

        {/* 请求轨迹 */}
        <section className="mt-6">
          <h2 className="mb-3 text-sm font-semibold text-gray-800">最近请求步骤轨迹</h2>
          {!loading && traces.length === 0 && (
            <p className="rounded-2xl border border-dashed border-gray-200 bg-white px-5 py-8 text-center text-sm text-gray-400">
              暂无带 request_id 的请求记录。发起一次对话后再来看。
            </p>
          )}
          <div className="space-y-3">
            {traces.map((t) => (
              <div key={t.request_id} className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100 sm:p-5">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-mono text-gray-700">#{t.request_id}</span>
                  {t.route && <span className="rounded-full bg-blue-50 px-2 py-0.5 text-blue-600">{t.route}</span>}
                  <span className="text-gray-400">{shortTime(t.started_at)}</span>
                  <span className="ml-auto flex flex-wrap gap-2 text-gray-500">
                    <span>{t.totals.llm_calls} 次模型</span>
                    <span>{t.totals.tool_calls} 次工具</span>
                    <span>{t.totals.total_tokens.toLocaleString()} tokens</span>
                    <span>首字 {fmtMs(t.totals.first_token_ms)}</span>
                    <span>总耗时 {fmtMs(t.totals.llm_latency_ms + t.totals.tool_latency_ms)}</span>
                  </span>
                </div>
                <ol className="mt-3 space-y-1.5 border-l-2 border-gray-100 pl-4">
                  {t.steps.map((s, i) => (
                    <li key={i} className="relative text-xs">
                      <span className="absolute -left-[21px] top-1.5 size-2 rounded-full bg-blue-300" />
                      {s.kind === "llm" ? (
                        <span className="text-gray-600">
                          <span className="font-medium text-gray-800">模型 · {PHASE_LABEL[s.phase ?? ""] ?? s.phase}</span>
                          <span className="text-gray-400"> · {s.model ?? "—"} · {fmtMs(s.latency_ms)}</span>
                          {s.total_tokens != null && <span className="text-gray-400"> · {s.total_tokens} tokens</span>}
                          {s.first_token_ms != null && <span className="text-gray-400"> · 首字 {fmtMs(s.first_token_ms)}</span>}
                        </span>
                      ) : (
                        <span className="text-gray-600">
                          <span className="font-medium text-gray-800">工具 · {s.tool_name}</span>
                          <span className={`ml-1.5 rounded-full px-1.5 py-0.5 text-[10px] ${
                            s.status === "success" ? "bg-emerald-50 text-emerald-600" : "bg-red-50 text-red-600"
                          }`}>
                            {s.status}
                          </span>
                          <span className="text-gray-400"> · {fmtMs(s.latency_ms)}</span>
                        </span>
                      )}
                    </li>
                  ))}
                </ol>
              </div>
            ))}
          </div>
        </section>
      </div>
    </div>
  );
}
