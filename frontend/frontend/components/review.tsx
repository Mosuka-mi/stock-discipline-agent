"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { AUTH_HEADERS } from "@/lib/auth";
import { API } from "@/lib/api";


type GroupStats = {
  n: number;
  n_ret_t5: number;
  mean_ret_t5: number | null;
  mean_ret_t20: number | null;
  mean_max_dd_5: number | null;
  win_rate_t5_pct: number | null;
};

type Report = {
  count: { total: number; buy: number; sell: number; complied: number; violated: number; pending: number };
  min_sample: number;
  comparable: boolean;
  complied: GroupStats;
  violated: GroupStats;
  contrast_violated_minus_complied: Record<string, number>;
  top_rules: { rule: string; count: number }[];
  range: { start: string | null; end: string | null };
};

type NearMissRule = {
  rule: string;
  hits: number;
  readings: number;
  near_misses: number;
  nearest: {
    trade_id: number;
    ts: string | null;
    code: string;
    actual: number | null;
    limit: number | null;
    proximity: number;
  } | null;
};

type NearMiss = {
  trades: number;
  band: number;
  near_miss_total: number;
  rules: NearMissRule[];
};

type PolicyInfo = {
  version: number;
  ruleset_version?: string;
  policy_hash: string;
  thresholds: Record<string, number>;
  note: string | null;
  source: "default" | "custom";
};

type PolicyVersion = {
  version: number;
  ruleset_version?: string;
  policy_hash: string;
  thresholds: Record<string, number>;
  note: string | null;
  created_at: string;
};

type AuditResult = {
  verified: boolean;
  checked_count: number;
  first_break_at: number | null;
  reason: string | null;
  last_record_hash: string | null;
  unchained?: number[];
};

function fmt(v: number | null | undefined, digits = 2) {
  return v === null || v === undefined ? "—" : v.toFixed(digits);
}

export default function Review() {
  const [report, setReport] = useState<Report | null>(null);
  const [nearMiss, setNearMiss] = useState<NearMiss | null>(null);
  const [policy, setPolicy] = useState<PolicyInfo | null>(null);
  const [policyHistory, setPolicyHistory] = useState<PolicyVersion[]>([]);
  const [audit, setAudit] = useState<AuditResult | null>(null);
  const [auditLoading, setAuditLoading] = useState(false);
  const [upgradingPolicy, setUpgradingPolicy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [minSample, setMinSample] = useState(10);
  const [refreshing, setRefreshing] = useState(false);

  async function fetchReport() {
    try {
      setLoading(true);
      const params = new URLSearchParams({ min_sample: String(minSample) });
      if (start) params.set("start", start);
      if (end) params.set("end", end);
      const res = await fetch(`${API}/trades/discipline-outcomes?${params}`, {
        headers: { ...AUTH_HEADERS },
      });
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        setError(json.detail || "加载失败");
        return;
      }
      setReport(json.data);
      setError("");

      // near-miss 独立请求：失败不影响对照报告
      const nmParams = new URLSearchParams();
      if (start) nmParams.set("start", start);
      if (end) nmParams.set("end", end);
      const nmRes = await fetch(`${API}/trades/near-miss?${nmParams}`, {
        headers: { ...AUTH_HEADERS },
      });
      if (nmRes.ok) {
        const nmJson = await nmRes.json();
        if (nmJson.ok !== false) setNearMiss(nmJson.data);
      }
    } catch {
      setError("加载失败：请确认后端服务可用");
    } finally {
      setLoading(false);
    }
  }

  async function fetchGovernance() {
    try {
      const [pRes, hRes] = await Promise.all([
        fetch(`${API}/trades/policy`, { headers: { ...AUTH_HEADERS } }),
        fetch(`${API}/trades/policy/history`, { headers: { ...AUTH_HEADERS } }),
      ]);
      if (pRes.ok) setPolicy(await pRes.json());
      if (hRes.ok) {
        const hJson = await hRes.json();
        if (hJson.ok !== false) setPolicyHistory(hJson.data);
      }
    } catch {
      // 治理卡加载失败不影响主报告
    }
  }

  async function upgradePolicyToV2() {
    try {
      setUpgradingPolicy(true);
      const res = await fetch(`${API}/trades/policy`, {
        method: "PUT",
        headers: { "Content-Type": "application/json", ...AUTH_HEADERS },
        body: JSON.stringify({
          overrides: {},
          ruleset_version: "v2",
          note: "升级至 rules-v2",
        }),
      });
      if (res.ok) {
        await fetchGovernance();
      }
    } finally {
      setUpgradingPolicy(false);
    }
  }

  async function verifyAudit() {
    try {
      setAuditLoading(true);
      const res = await fetch(`${API}/trades/audit/verify`, {
        headers: { ...AUTH_HEADERS },
      });
      if (res.ok) {
        setAudit(await res.json());
      } else {
        setAudit(null);
      }
    } catch {
      setAudit(null);
    } finally {
      setAuditLoading(false);
    }
  }

  useEffect(() => {
    fetchReport();
    fetchGovernance();
    verifyAudit();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 重算后验收益（需后端联网取行情），完成后刷新报告
  async function refreshOutcomes() {
    try {
      setRefreshing(true);
      const res = await fetch(`${API}/trades/refresh-outcomes`, {
        method: "POST",
        headers: { ...AUTH_HEADERS },
      });
      if (!res.ok) {
        setError("重算后验收益失败");
        return;
      }
      await fetchReport();
    } catch {
      setError("重算失败：网络错误");
    } finally {
      setRefreshing(false);
    }
  }

  const c = report?.count;
  const contrast = report?.contrast_violated_minus_complied ?? {};
  const contrastRows: { key: string; label: string }[] = [
    { key: "mean_ret_t5", label: "T+5 收益" },
    { key: "mean_ret_t20", label: "T+20 收益" },
    { key: "mean_max_dd_5", label: "5日最大浮亏" },
  ];

  return (
    <div className="h-full overflow-y-auto px-6 py-6">
      {/* 查询条件 */}
      <div className="mb-6 rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col text-xs text-gray-500">
            起始日
            <input
              type="date"
              value={start}
              onChange={(e) => setStart(e.target.value)}
              className="mt-1 rounded-lg border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-400"
            />
          </label>
          <label className="flex flex-col text-xs text-gray-500">
            截止日
            <input
              type="date"
              value={end}
              onChange={(e) => setEnd(e.target.value)}
              className="mt-1 rounded-lg border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-400"
            />
          </label>
          <label className="flex flex-col text-xs text-gray-500">
            每组最少样本
            <input
              type="number"
              min={1}
              value={minSample}
              onChange={(e) => setMinSample(Number(e.target.value) || 1)}
              className="mt-1 w-24 rounded-lg border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-400"
            />
          </label>
          <button
            onClick={fetchReport}
            className="rounded-lg bg-blue-500 px-4 py-2 text-sm font-medium text-white hover:bg-blue-600"
          >
            查询
          </button>
          <button
            onClick={refreshOutcomes}
            disabled={refreshing}
            className="rounded-lg bg-gray-100 px-4 py-2 text-sm font-medium text-gray-600 hover:bg-gray-200 disabled:opacity-50"
          >
            {refreshing ? "重算中…" : "重算后验收益"}
          </button>
        </div>
        {error && <p className="mt-3 text-sm text-red-500">{error}</p>}
      </div>

      {loading && <p className="text-sm text-gray-400">加载中…</p>}

      {!loading && report && (
        <>
          {/* 概览：合规/违纪可点进交易明细 */}
          <div className="mb-6 grid grid-cols-5 gap-4">
            {[
              { label: "总交易", value: c!.total, href: "/trades" },
              { label: "合规买入", value: c!.complied, href: "/trades?compliance=complied&side=buy" },
              { label: "违纪买入", value: c!.violated, href: "/trades?compliance=violated&side=buy" },
              { label: "卖出", value: c!.sell, href: "/trades?side=sell" },
              { label: "待补 T+5", value: c!.pending, href: null },
            ].map((card) => {
              const body = (
                <div className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100 transition-shadow hover:shadow-md">
                  <p className="text-sm text-gray-500">{card.label}</p>
                  <p className="mt-1 text-2xl font-semibold text-gray-900">{card.value}</p>
                  {card.href && <p className="mt-1 text-xs text-blue-500">查看明细 →</p>}
                </div>
              );
              return card.href ? (
                <Link key={card.label} href={card.href}>
                  {body}
                </Link>
              ) : (
                <div key={card.label}>{body}</div>
              );
            })}
          </div>

          {/* 对照表 */}
          <div className="mb-6 overflow-hidden rounded-2xl bg-white shadow-sm ring-1 ring-gray-100">
            <div className="px-5 py-4">
              <h2 className="font-medium text-gray-800">合规 vs 违纪（仅买入笔）</h2>
              <p className="mt-1 text-xs text-gray-400">
                零命中=合规，任意命中=违纪；区间 {report.range.start ?? "—"} ~ {report.range.end ?? "—"}
              </p>
            </div>
            <table className="w-full text-sm">
              <thead>
                <tr className="border-y border-gray-100 bg-gray-50 text-left text-gray-500">
                  <th className="px-5 py-3 font-normal">组</th>
                  <th className="px-5 py-3 font-normal text-right">笔数</th>
                  <th className="px-5 py-3 font-normal text-right">T+5 均值%</th>
                  <th className="px-5 py-3 font-normal text-right">T+20 均值%</th>
                  <th className="px-5 py-3 font-normal text-right">5日浮亏%</th>
                  <th className="px-5 py-3 font-normal text-right">T+5 胜率%</th>
                </tr>
              </thead>
              <tbody>
                {([["合规", report.complied], ["违纪", report.violated]] as const).map(([label, g]) => (
                  <tr key={label} className="border-b border-gray-50 last:border-0">
                    <td className="px-5 py-4 font-medium text-gray-800">
                      {label}
                      <Link
                        href={`/trades?compliance=${label === "合规" ? "complied" : "violated"}&side=buy`}
                        className="ml-2 text-xs font-normal text-blue-500 hover:underline"
                      >
                        明细
                      </Link>
                    </td>
                    <td className="px-5 py-4 text-right text-gray-600">{g.n}</td>
                    <td className="px-5 py-4 text-right text-gray-600">{fmt(g.mean_ret_t5)}</td>
                    <td className="px-5 py-4 text-right text-gray-600">{fmt(g.mean_ret_t20)}</td>
                    <td className="px-5 py-4 text-right text-gray-600">{fmt(g.mean_max_dd_5)}</td>
                    <td className="px-5 py-4 text-right text-gray-600">{fmt(g.win_rate_t5_pct, 1)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* near-miss：离违规多近 */}
          {nearMiss && nearMiss.rules.length > 0 && (
            <div className="mb-6 overflow-hidden rounded-2xl bg-white shadow-sm ring-1 ring-gray-100">
              <div className="px-5 py-4">
                <h2 className="font-medium text-gray-800">离违规有多近（near-miss）</h2>
                <p className="mt-1 text-xs text-gray-400">
                  通过项离阈值不到 {Math.round(nearMiss.band * 100)}% 记一次「差一点」；区间{" "}
                  {report.range.start ?? "—"} ~ {report.range.end ?? "—"}，共 {nearMiss.trades} 笔
                </p>
              </div>
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-y border-gray-100 bg-gray-50 text-left text-gray-500">
                    <th className="px-5 py-3 font-normal">规则</th>
                    <th className="px-5 py-3 font-normal text-right">命中</th>
                    <th className="px-5 py-3 font-normal text-right">有读数</th>
                    <th className="px-5 py-3 font-normal text-right">差一点</th>
                    <th className="px-5 py-3 font-normal">最接近的一次</th>
                  </tr>
                </thead>
                <tbody>
                  {nearMiss.rules.map((r) => (
                    <tr key={r.rule} className="border-b border-gray-50 last:border-0">
                      <td className="px-5 py-3 font-medium text-gray-800">{r.rule}</td>
                      <td className="px-5 py-3 text-right text-gray-600">{r.hits}</td>
                      <td className="px-5 py-3 text-right text-gray-600">{r.readings}</td>
                      <td className="px-5 py-3 text-right">
                        <span className={r.near_misses > 0 ? "font-medium text-amber-600" : "text-gray-400"}>
                          {r.near_misses}
                        </span>
                      </td>
                      <td className="px-5 py-3 text-xs text-gray-500">
                        {r.nearest
                          ? `${(r.nearest.ts ?? "").slice(5, 16)} · ${r.nearest.code} · ${fmt(
                              r.nearest.actual
                            )} 对 ${fmt(r.nearest.limit)}（${Math.round(r.nearest.proximity * 100)}%）`
                          : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="px-5 pb-4 pt-2 text-xs text-gray-400">
                只有通过项参与统计；规则不适用、缺数据、或双条件规则被第二个条件拦下的，不计入。
              </p>
            </div>
          )}

          {/* 对照结论 */}
          <div className="mb-6 rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
            <h2 className="mb-3 font-medium text-gray-800">对照结论（违纪 − 合规）</h2>
            {report.comparable ? (
              <div className="space-y-2">
                {contrastRows.map(({ key, label }) =>
                  key in contrast ? (
                    <div key={key} className="flex items-center justify-between text-sm">
                      <span className="text-gray-600">{label}</span>
                      <span className={contrast[key] < 0 ? "font-medium text-red-500" : "text-gray-500"}>
                        {contrast[key] > 0 ? "+" : ""}{contrast[key].toFixed(3)}
                        <span className="ml-2 text-xs">{contrast[key] < 0 ? "违纪更差" : "违纪未更差"}</span>
                      </span>
                    </div>
                  ) : null
                )}
                <p className="pt-2 text-xs text-gray-400">
                  负值代表违纪组结果更差（收益更低 / 回撤更深）。这是观测性对照（关联非因果），仅供个人纪律反馈。
                </p>
              </div>
            ) : (
              <p className="text-sm text-gray-500">
                样本不足：两组各需 ≥ {report.min_sample} 笔 T+5 才下结论，当前只给明细。
                继续积累交易，或点「重算后验收益」补全数据。
              </p>
            )}
          </div>

          {/* 高频违纪 */}
          {report.top_rules.length > 0 && (
            <div className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
              <h2 className="mb-3 font-medium text-gray-800">高频违纪规则</h2>
              <div className="flex flex-wrap gap-2">
                {report.top_rules.map((r) => (
                  <span key={r.rule} className="rounded-full bg-red-50 px-3 py-1 text-xs text-red-600">
                    {r.rule} × {r.count}
                  </span>
                ))}
              </div>
            </div>
          )}

          {/* 策略与审计链 */}
          <div className="mb-6 grid grid-cols-1 gap-4 lg:grid-cols-2">
            <div className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
              <div className="flex items-center justify-between">
                <h2 className="font-medium text-gray-800">密封策略</h2>
                {policy && (
                  <div className="flex items-center gap-2">
                    <span className="rounded-full bg-gray-100 px-2 py-0.5 text-xs text-gray-600">
                      rules-{policy.ruleset_version ?? "v1"} · 策略 v{policy.version}
                      {policy.source === "default" ? " · 内置默认" : " · 自定义"}
                    </span>
                    {policy.ruleset_version === "v1" && (
                      <button
                        onClick={upgradePolicyToV2}
                        disabled={upgradingPolicy}
                        className="rounded-full bg-blue-50 px-2 py-0.5 text-xs text-blue-600 hover:bg-blue-100 disabled:opacity-50"
                      >
                        {upgradingPolicy ? "升级中…" : "升级到 v2"}
                      </button>
                    )}
                  </div>
                )}
              </div>
              {policy ? (
                <>
                  <p className="mt-2 break-all font-mono text-xs text-gray-500">
                    指纹 {policy.policy_hash.slice(0, 24)}…
                  </p>
                  <p className="mt-1 text-xs text-gray-400">
                    {policy.note ? `说明：${policy.note} · ` : ""}
                    修改阈值 = 封存新版本，历史流水仍指向旧版本
                  </p>
                  {policyHistory.length > 0 && (
                    <details className="mt-3">
                      <summary className="cursor-pointer text-xs text-blue-500">
                        版本历史（{policyHistory.length}）
                      </summary>
                      <table className="mt-2 w-full text-xs">
                        <thead>
                          <tr className="border-b border-gray-100 text-left text-gray-400">
                            <th className="py-1 pr-2 font-normal">版本</th>
                            <th className="py-1 pr-2 font-normal">指纹</th>
                            <th className="py-1 pr-2 font-normal">说明</th>
                            <th className="py-1 font-normal">创建</th>
                          </tr>
                        </thead>
                        <tbody>
                          {policyHistory.map((v) => (
                            <tr key={v.version} className="border-b border-gray-50 last:border-0">
                              <td className="py-1.5 pr-2 text-gray-600">v{v.version}</td>
                              <td className="py-1.5 pr-2 font-mono text-gray-500">
                                {v.policy_hash.slice(0, 12)}…
                              </td>
                              <td className="py-1.5 pr-2 text-gray-500">{v.note ?? "—"}</td>
                              <td className="py-1.5 text-gray-400">{v.created_at?.slice(0, 10)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </details>
                  )}
                </>
              ) : (
                <p className="mt-2 text-xs text-gray-400">加载中…</p>
              )}
            </div>

            <div className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
              <div className="flex items-center justify-between">
                <h2 className="font-medium text-gray-800">审计链</h2>
                <button
                  onClick={verifyAudit}
                  disabled={auditLoading}
                  className="rounded-lg bg-gray-100 px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-200 disabled:opacity-50"
                >
                  {auditLoading ? "验证中…" : "重新验证"}
                </button>
              </div>
              {audit ? (
                audit.verified ? (
                  <p className="mt-2 text-sm font-medium text-emerald-600">
                    ✓ 链完整：{audit.checked_count} 条记录逐一核对通过
                  </p>
                ) : (
                  <div className="mt-2 text-sm text-red-500">
                    <p className="font-medium">✗ 第 {audit.first_break_at ?? "?"} 条断链</p>
                    <p className="mt-1 text-xs">{audit.reason}</p>
                  </div>
                )
              ) : (
                <p className="mt-2 text-xs text-gray-400">尚未验证</p>
              )}
              {audit?.last_record_hash && (
                <p className="mt-2 break-all font-mono text-xs text-gray-500">
                  链头 {audit.last_record_hash.slice(0, 24)}…
                </p>
              )}
              {audit?.unchained && audit.unchained.length > 0 && (
                <p className="mt-1 text-xs text-amber-600">
                  未入链的流水：{audit.unchained.join("、")}（运行回填脚本）
                </p>
              )}
              <p className="mt-2 text-xs text-gray-400">
                链覆盖成交、快照、评分与规则留痕；改任何字段或删中间记录都会指出断链位置。
              </p>
            </div>
          </div>

          {c!.buy === 0 && (
            <p className="mt-6 text-sm text-gray-400">还没有买入流水。先在对话里记录几笔交易，再来看对照。</p>
          )}
        </>
      )}
    </div>
  );
}
