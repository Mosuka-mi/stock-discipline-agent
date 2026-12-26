"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AUTH_HEADERS } from "@/lib/auth";
import { API } from "@/lib/api";

type PreviewRow = {
  row_no: number;
  code: string;
  name: string | null;
  side: "buy" | "sell";
  price: number;
  qty: number;
  ts: string;
  ts_local: string;
  reason: string | null;
  warnings: string[];
  duplicate_of: number | null;
};
type PreviewData = {
  headers: string[];
  mapping: Record<string, string>;
  missing_optional: string[];
  rows: PreviewRow[];
  errors: { row_no: number; error: string }[];
  total_rows: number;
  valid_rows: number;
  duplicate_rows: number;
  max_rows: number;
  note: string;
};
type CommitData = {
  summary: { total: number; created: number; duplicate: number; failed: number };
  results: {
    row_no: number;
    status: "created" | "duplicate" | "failed";
    trade_id: number | null;
    code?: string;
    name?: string;
    side?: string;
    score?: number;
    verdict?: string;
    snapshot_stale?: boolean;
    error?: string | null;
  }[];
  parse_errors: { row_no: number; error: string }[];
};
type Checkup = {
  total: number;
  scored: number;
  by_side: { buy: number; sell: number };
  avg_score: number | null;
  verdicts: { ok: number; risky: number; violation: number };
  violation_rate_pct: number | null;
  top_rules: { rule: string; count: number; rate_pct: number | null; penalty_total: number }[];
  reasonless: number;
  range: { start: string | null; end: string | null };
  outcomes: {
    comparable: boolean;
    min_sample: number;
    count: { total: number; buy: number; sell: number; complied: number; violated: number; pending: number };
    complied: { n: number; n_ret_t5: number; mean_ret_t5: number | null; mean_ret_t20: number | null; mean_max_dd_5: number | null; win_rate_t5_pct: number | null };
    violated: { n: number; n_ret_t5: number; mean_ret_t5: number | null; mean_ret_t20: number | null; mean_max_dd_5: number | null; win_rate_t5_pct: number | null };
    contrast_violated_minus_complied: { mean_ret_t5?: number; mean_ret_t20?: number; mean_max_dd_5?: number };
  };
};

const RULE_LABEL: Record<string, string> = {
  chase_day_surge: "追当日暴涨",
  far_above_ma20: "远离 20 日线",
  far_above_year_line: "远离年线",
  panic_sell: "恐慌卖出",
  chase_top: "买在日内高位",
  over_position: "单票超仓",
  late_stop_loss: "拖延止损",
  revenge_trade: "反手交易",
  overtrade: "过度交易",
  no_reason: "无理由 / 理由太短",
};
const VERDICT_LABEL: Record<string, string> = { ok: "合规", risky: "警示", violation: "违规" };
const VERDICT_BAR: Record<string, string> = { ok: "bg-emerald-500", risky: "bg-amber-400", violation: "bg-red-500" };
const FIELD_LABEL: Record<string, string> = {
  date: "成交时间", code: "证券代码", name: "证券名称",
  side: "买卖方向", price: "成交价格", qty: "成交数量", reason: "备注",
};

function detailText(json: unknown, fallback: string): string {
  if (json && typeof json === "object") {
    const obj = json as Record<string, unknown>;
    if (typeof obj.detail === "string") return obj.detail;
    if (typeof obj.error === "string") return obj.error;
    if (obj.detail && typeof obj.detail === "object") {
      const nested = obj.detail as Record<string, unknown>;
      if (typeof nested.error === "string") return nested.error;
    }
  }
  return fallback;
}

export default function ImportTrades() {
  const [csvText, setCsvText] = useState("");
  const [fileName, setFileName] = useState("");
  const [preview, setPreview] = useState<PreviewData | null>(null);
  const [commit, setCommit] = useState<CommitData | null>(null);
  const [checkup, setCheckup] = useState<Checkup | null>(null);
  const [defaultReason, setDefaultReason] = useState("");
  const [loading, setLoading] = useState(false);
  const [loadingCheckup, setLoadingCheckup] = useState(true);
  const [error, setError] = useState("");
  const fileRef = useRef<HTMLInputElement | null>(null);

  const loadCheckup = useCallback(async () => {
    setLoadingCheckup(true);
    try {
      const res = await fetch(`${API}/trades/checkup`, { headers: { ...AUTH_HEADERS } });
      const json = await res.json();
      if (res.ok && json.ok) setCheckup(json.data as Checkup);
    } catch {
      // 体检加载失败不阻止导入
    } finally {
      setLoadingCheckup(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadCheckup();
  }, [loadCheckup]);

  const handleFile = async (file: File | undefined) => {
    if (!file) return;
    setError("");
    setPreview(null);
    setCommit(null);
    setFileName(file.name);
    try {
      const buf = await file.arrayBuffer();
      let text: string;
      try {
        text = new TextDecoder("utf-8", { fatal: true }).decode(buf);
      } catch {
        // 部分券商导出是 GBK/GB18030
        text = new TextDecoder("gbk").decode(buf);
      }
      setCsvText(text);
    } catch {
      setError("读取文件失败，请确认是 CSV / 文本文件");
    }
  };

  const handleLoadSample = async () => {
    setError("");
    setPreview(null);
    setCommit(null);
    try {
      const res = await fetch("/sample_trades.csv");
      if (!res.ok) throw new Error("fetch failed");
      const text = await res.text();
      setFileName("sample_trades.csv（9 笔真实历史行情示例）");
      setCsvText(text);
    } catch {
      setError("加载示例交割单失败，请稍后重试");
    }
  };

  const handlePreview = async () => {
    if (!csvText.trim()) {
      setError("请先选择 CSV 文件或粘贴交割单文本");
      return;
    }
    setLoading(true);
    setError("");
    setCommit(null);
    try {
      const res = await fetch(`${API}/trades/import/preview`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...AUTH_HEADERS },
        body: JSON.stringify({ csv_text: csvText }),
      });
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        setError(detailText(json, "解析失败"));
        setPreview(null);
        return;
      }
      setPreview(json.data as PreviewData);
    } catch {
      setError("解析失败：请确认后端服务可用");
    } finally {
      setLoading(false);
    }
  };

  const handleCommit = async () => {
    if (!preview || preview.rows.length === 0) return;
    setLoading(true);
    setError("");
    try {
      const res = await fetch(`${API}/trades/import/commit`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...AUTH_HEADERS },
        body: JSON.stringify({
          csv_text: csvText,
          default_reason: defaultReason.trim() || null,
        }),
      });
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        setError(detailText(json, "导入失败"));
        return;
      }
      setCommit(json.data as CommitData);
      setPreview(null);
      await loadCheckup();
    } catch {
      setError("导入失败：请确认后端服务可用");
    } finally {
      setLoading(false);
    }
  };

  const verdictTotal = checkup ? Math.max(checkup.scored, 1) : 1;

  return (
    <div className="h-full overflow-y-auto bg-gray-50/60">
      <div className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-6 lg:px-8">
        <div className="mb-5">
          <h1 className="text-xl font-semibold text-gray-900">交割单导入与纪律体检</h1>
          <p className="mt-1 text-sm text-gray-500">
            上传券商导出的成交明细 CSV，先预览再确认导入；每一笔都会按你的密封策略重新评分并冻结，
            与手工记账走同一条流水/持仓/审计链。
          </p>
        </div>

        <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          {/* 上传与解析 */}
          <section className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
            <h2 className="text-sm font-semibold text-gray-800">1. 选择交割单</h2>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <input
                ref={fileRef}
                type="file"
                accept=".csv,.txt,text/csv,text/plain"
                aria-label="选择交割单 CSV 文件"
                className="sr-only"
                onChange={(e) => void handleFile(e.target.files?.[0])}
              />
              <button
                type="button"
                onClick={() => fileRef.current?.click()}
                className="rounded-xl border border-gray-200 px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50"
              >
                选择 CSV 文件
              </button>
              <button
                type="button"
                onClick={() => void handleLoadSample()}
                className="rounded-xl border border-blue-200 bg-blue-50/70 px-3.5 py-2 text-sm font-medium text-blue-700 hover:bg-blue-100/70"
              >
                一键载入示例交割单
              </button>
              <a
                href="/sample_trades.csv"
                download="sample_trades.csv"
                className="rounded-xl border border-gray-200 px-3 py-2 text-xs font-medium text-gray-500 hover:bg-gray-50 hover:text-gray-700"
              >
                下载示例 CSV
              </a>
              <span className="truncate text-xs text-gray-400">{fileName || "未选择文件（也可直接粘贴文本）"}</span>
            </div>
            <label className="mt-3 block">
              <span className="mb-1 block text-xs text-gray-500">
                CSV 文本（UTF-8 / GBK 自动识别；至少包含时间、代码、方向、价格、数量五列）
              </span>
              <textarea
                aria-label="交割单 CSV 文本"
                value={csvText}
                onChange={(e) => {
                  setCsvText(e.target.value);
                  setPreview(null);
                  setCommit(null);
                }}
                rows={8}
                placeholder={"成交时间,证券代码,证券名称,买卖标志,成交价格,成交数量,备注\n2026-12-01 10:15:00,600519,贵州茅台,买入,10.46,300,怕踏空追进去"}
                className="w-full resize-y rounded-xl border border-gray-200 px-3 py-2 font-mono text-xs outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
              />
            </label>
            {error && (
              <div role="alert" className="mt-3 rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-600">
                {error}
              </div>
            )}
            <button
              type="button"
              onClick={handlePreview}
              disabled={loading || !csvText.trim()}
              className="mt-3 w-full rounded-xl bg-blue-500 px-4 py-2.5 text-sm font-medium text-white hover:bg-blue-600 disabled:opacity-50"
            >
              {loading ? "解析中…" : "解析预览"}
            </button>
          </section>

          {/* 预览 / 导入结果 */}
          <section className="min-w-0 rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
            <h2 className="text-sm font-semibold text-gray-800">2. 预览并确认</h2>
            {!preview && !commit && (
              <p className="mt-4 rounded-xl border border-dashed border-gray-200 px-4 py-12 text-center text-sm text-gray-400">
                解析后在这里核对每一行，确认无误再导入。
              </p>
            )}
            {preview && (
              <div className="mt-3">
                <div className="flex flex-wrap gap-2 text-xs">
                  <span className="rounded-full bg-gray-100 px-2.5 py-1 text-gray-600">
                    识别 {preview.valid_rows} / {preview.total_rows} 行
                  </span>
                  {preview.duplicate_rows > 0 && (
                    <span className="rounded-full bg-amber-50 px-2.5 py-1 text-amber-700">
                      疑似重复 {preview.duplicate_rows} 行（导入时会跳过）
                    </span>
                  )}
                  {preview.errors.length > 0 && (
                    <span className="rounded-full bg-red-50 px-2.5 py-1 text-red-600">
                      解析失败 {preview.errors.length} 行
                    </span>
                  )}
                </div>
                <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-gray-400">
                  {Object.entries(preview.mapping).map(([field, col]) => (
                    <span key={field}>
                      {FIELD_LABEL[field] ?? field} ← {col}
                    </span>
                  ))}
                </div>
                {preview.missing_optional.length > 0 && (
                  <p className="mt-1 text-[11px] text-gray-400">
                    未识别列：{preview.missing_optional.join("、")}（{preview.note}）
                  </p>
                )}

                {preview.errors.length > 0 && (
                  <ul className="mt-3 max-h-28 overflow-y-auto rounded-xl border border-red-100 bg-red-50/60 px-3 py-2 text-xs text-red-600">
                    {preview.errors.map((e) => (
                      <li key={e.row_no}>第 {e.row_no} 行：{e.error}</li>
                    ))}
                  </ul>
                )}

                <div className="mt-3 max-h-72 overflow-auto rounded-xl ring-1 ring-gray-100">
                  <table className="w-full min-w-[640px] text-left text-xs">
                    <thead className="sticky top-0 bg-gray-50 text-gray-500">
                      <tr>
                        <th className="px-3 py-2 font-normal">行</th>
                        <th className="px-3 py-2 font-normal">时间</th>
                        <th className="px-3 py-2 font-normal">股票</th>
                        <th className="px-3 py-2 font-normal">方向</th>
                        <th className="px-3 py-2 text-right font-normal">价格</th>
                        <th className="px-3 py-2 text-right font-normal">数量</th>
                        <th className="px-3 py-2 font-normal">状态</th>
                      </tr>
                    </thead>
                    <tbody>
                      {preview.rows.map((r) => (
                        <tr key={r.row_no} className="border-t border-gray-50">
                          <td className="px-3 py-2 text-gray-400">{r.row_no}</td>
                          <td className="whitespace-nowrap px-3 py-2 text-gray-500">{r.ts_local}</td>
                          <td className="px-3 py-2">
                            <span className="font-medium text-gray-800">{r.name || "—"}</span>
                            <span className="ml-1 text-gray-400">{r.code}</span>
                          </td>
                          <td className={`px-3 py-2 ${r.side === "buy" ? "text-red-500" : "text-green-600"}`}>
                            {r.side === "buy" ? "买入" : "卖出"}
                          </td>
                          <td className="px-3 py-2 text-right tabular-nums text-gray-600">{r.price}</td>
                          <td className="px-3 py-2 text-right tabular-nums text-gray-600">{r.qty}</td>
                          <td className="px-3 py-2">
                            {r.duplicate_of ? (
                              <span className="text-amber-600">疑似重复 #{r.duplicate_of}</span>
                            ) : (
                              <span className="text-gray-400">待导入</span>
                            )}
                            {r.warnings.length > 0 && (
                              <div className="text-[10px] text-amber-500">{r.warnings.join("；")}</div>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <label className="mt-3 block">
                  <span className="mb-1 block text-xs text-gray-500">
                    默认下单理由（可选，只填没有备注的行）
                  </span>
                  <input
                    aria-label="默认下单理由"
                    value={defaultReason}
                    onChange={(e) => setDefaultReason(e.target.value)}
                    placeholder="留空则按「无理由」评（触发 no_reason）"
                    className="w-full rounded-xl border border-gray-200 px-3 py-2 text-sm outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
                  />
                </label>
                <button
                  type="button"
                  onClick={handleCommit}
                  disabled={loading || preview.valid_rows === 0}
                  className="mt-3 w-full rounded-xl bg-emerald-500 px-4 py-2.5 text-sm font-medium text-white hover:bg-emerald-600 disabled:opacity-50"
                >
                  {loading ? "导入中（逐笔取行情并评分）…" : `确认导入 ${preview.valid_rows} 笔`}
                </button>
              </div>
            )}

            {commit && (
              <div className="mt-3">
                <div className="grid grid-cols-3 gap-2 text-center">
                  <div className="rounded-xl bg-emerald-50 px-2 py-3">
                    <div className="text-xl font-semibold text-emerald-700">{commit.summary.created}</div>
                    <div className="text-[11px] text-emerald-600">已导入</div>
                  </div>
                  <div className="rounded-xl bg-amber-50 px-2 py-3">
                    <div className="text-xl font-semibold text-amber-700">{commit.summary.duplicate}</div>
                    <div className="text-[11px] text-amber-600">重复跳过</div>
                  </div>
                  <div className="rounded-xl bg-red-50 px-2 py-3">
                    <div className="text-xl font-semibold text-red-600">{commit.summary.failed}</div>
                    <div className="text-[11px] text-red-500">失败</div>
                  </div>
                </div>
                <ul className="mt-3 max-h-64 space-y-1.5 overflow-y-auto text-xs">
                  {commit.results.map((r) => (
                    <li key={r.row_no} className="flex flex-wrap items-center gap-2 rounded-lg bg-gray-50 px-3 py-2">
                      <span className="text-gray-400">#{r.trade_id ?? "—"}</span>
                      <span className="text-gray-700">{r.name || r.code || "—"}</span>
                      {r.status === "created" && (
                        <>
                          <span className="text-gray-500">评分 {r.score}</span>
                          <span className="text-gray-400">{VERDICT_LABEL[r.verdict ?? ""] ?? r.verdict}</span>
                          {r.snapshot_stale && <span className="text-amber-500">快照为最近交易日</span>}
                        </>
                      )}
                      {r.status === "duplicate" && (
                        <span className="text-amber-600">疑似重复（原流水 #{r.trade_id}），已跳过</span>
                      )}
                      {r.status === "failed" && (
                        <span className="text-red-500">{r.error}</span>
                      )}
                    </li>
                  ))}
                </ul>
                <div className="mt-3 flex flex-wrap gap-3 text-sm">
                  <a href="/trades" className="text-blue-600 underline">查看交易记录</a>
                  <a href="/review" className="text-blue-600 underline">去纪律复盘</a>
                </div>
              </div>
            )}
          </section>
        </div>

        {/* 体检报告 */}
        <section className="mt-8">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-base font-semibold text-gray-900">纪律体检报告</h2>
            {loadingCheckup && <span className="text-xs text-gray-400">加载中…</span>}
          </div>
          {!checkup && !loadingCheckup && (
            <p className="rounded-2xl border border-dashed border-gray-200 bg-white px-5 py-8 text-center text-sm text-gray-400">
              暂无数据。导入交割单或记录几笔交易后，这里会汇总你的纪律基线。
            </p>
          )}
          {checkup && (
            <>
              <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
                  <div className="text-xs text-gray-400">总流水</div>
                  <div className="mt-1 text-2xl font-semibold text-gray-900">{checkup.total}</div>
                  <div className="mt-0.5 text-[11px] text-gray-400">
                    买 {checkup.by_side.buy} · 卖 {checkup.by_side.sell}
                  </div>
                </div>
                <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
                  <div className="text-xs text-gray-400">平均纪律分</div>
                  <div className="mt-1 text-2xl font-semibold text-gray-900">{checkup.avg_score ?? "—"}</div>
                  <div className="mt-0.5 text-[11px] text-gray-400">已评分 {checkup.scored} 笔</div>
                </div>
                <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
                  <div className="text-xs text-gray-400">违规率</div>
                  <div className="mt-1 text-2xl font-semibold text-red-600">
                    {checkup.violation_rate_pct != null ? `${checkup.violation_rate_pct}%` : "—"}
                  </div>
                  <div className="mt-0.5 text-[11px] text-gray-400">违规 {checkup.verdicts.violation} 笔</div>
                </div>
                <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
                  <div className="text-xs text-gray-400">时间跨度</div>
                  <div className="mt-1 text-sm font-medium text-gray-800">
                    {checkup.range.start ?? "—"} ~ {checkup.range.end ?? "—"}
                  </div>
                  <div className="mt-0.5 text-[11px] text-gray-400">无理由 {checkup.reasonless} 笔</div>
                </div>
              </div>

              <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
                <div className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                  <h3 className="text-sm font-semibold text-gray-800">结论分布</h3>
                  <div className="mt-4 space-y-3">
                    {(["ok", "risky", "violation"] as const).map((v) => (
                      <div key={v}>
                        <div className="flex justify-between text-xs text-gray-500">
                          <span>{VERDICT_LABEL[v]}</span>
                          <span className="tabular-nums">{checkup.verdicts[v]} 笔</span>
                        </div>
                        <div className="mt-1 h-2 overflow-hidden rounded-full bg-gray-100">
                          <div
                            className={`h-full rounded-full ${VERDICT_BAR[v]}`}
                            style={{ width: `${Math.round((checkup.verdicts[v] / verdictTotal) * 100)}%` }}
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                  <h3 className="text-sm font-semibold text-gray-800">最常踩的规则</h3>
                  {checkup.top_rules.length === 0 ? (
                    <p className="mt-4 text-sm text-gray-400">没有命中任何规则，保持住。</p>
                  ) : (
                    <div className="mt-3 space-y-2.5">
                      {checkup.top_rules.map((item) => (
                        <div key={item.rule} className="flex items-center gap-3 text-sm">
                          <span className="w-28 shrink-0 truncate text-gray-700">
                            {RULE_LABEL[item.rule] ?? item.rule}
                          </span>
                          <div className="h-2 flex-1 overflow-hidden rounded-full bg-gray-100">
                            <div
                              className="h-full rounded-full bg-amber-400"
                              style={{ width: `${Math.min(100, item.rate_pct ?? 0)}%` }}
                            />
                          </div>
                          <span className="w-16 shrink-0 text-right text-xs tabular-nums text-gray-400">
                            {item.count} 次 · {item.rate_pct ?? 0}%
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              <div className="mt-4 rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                <h3 className="text-sm font-semibold text-gray-800">合规 vs 违纪：事后结果对照</h3>
                {checkup.outcomes.comparable ? (
                  <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
                    {(
                      [
                        ["mean_ret_t5", "T+5 平均收益", "%"],
                        ["mean_ret_t20", "T+20 平均收益", "%"],
                        ["mean_max_dd_5", "5 日最大浮亏", "%"],
                      ] as const
                    ).map(([key, label, unit]) => {
                      const cs = checkup.outcomes.complied[key];
                      const vs = checkup.outcomes.violated[key];
                      const diff = (checkup.outcomes.contrast_violated_minus_complied as Record<string, number | undefined>)[key];
                      return (
                        <div key={key} className="rounded-xl bg-gray-50 px-4 py-3">
                          <div className="text-xs text-gray-500">{label}</div>
                          <div className="mt-1 flex items-baseline gap-3 text-sm">
                            <span className="text-emerald-700">合规 {cs != null ? `${cs}${unit}` : "—"}</span>
                            <span className="text-red-600">违纪 {vs != null ? `${vs}${unit}` : "—"}</span>
                          </div>
                          <div className="mt-0.5 text-xs text-gray-400">
                            违纪 − 合规：{diff != null ? `${diff > 0 ? "+" : ""}${diff}${unit}` : "—"}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="mt-3 text-sm text-gray-500">
                    样本不足（两组各需 ≥ {checkup.outcomes.min_sample} 笔有 T+5 收益的买入）：
                    当前合规 {checkup.outcomes.complied.n} 笔、违纪 {checkup.outcomes.violated.n} 笔。
                    这里只做描述性对照，不证明因果。
                  </p>
                )}
                <p className="mt-3 text-[11px] leading-relaxed text-gray-400">
                  分组口径：零命中规则 = 合规，任一命中 = 违纪；只统计买入笔。
                  这是观察性关联（可能受波动率、行情环境影响），不是收益预测。
                </p>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
