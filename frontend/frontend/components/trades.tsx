"use client";

import { useEffect, useState } from "react";
import { AUTH_HEADERS } from "@/lib/auth";
import { API } from "@/lib/api";


type Hit = { rule: string; penalty: number; evidence?: string; level?: string; advice?: string };
type Trade = {
  id: number;
  code: string;
  name: string;
  side: "buy" | "sell";
  price: number;
  qty: number;
  ts: string;
  reason: string | null;
  score: number | null;
  verdict: string | null;
  hits: Hit[] | null;
  day_change: number | null;
  position_pct_after: number | null;
};
type ReviewCard = {
  trade_id: number;
  code: string;
  name: string;
  side: string;
  ts: string;
  price: number;
  qty: number;
  score: number | null;
  verdict_label: string;
  raw_penalty: number | null;
  day_change: number | null;
  ma20_dev: number | null;
  day_high: number | null;
  day_low: number | null;
  position_pct_after: number | null;
  hits: Hit[];
  near_misses: { rule: string; label: string; actual: number; limit: number; proximity: number }[];
  markdown: string;
  proof: {
    audit_seq: number | null;
    record_hash: string | null;
    self_consistent: boolean | null;
    chain_verified: boolean;
    checked_count: number | null;
    first_break_at: number | null;
    chain_reason?: string | null;
    policy_version: number | null;
    policy_hash: string | null;
    ruleset_version: string | null;
  };
};

const VERDICT_STYLE: Record<string, string> = {
  ok: "bg-emerald-50 text-emerald-600",
  risky: "bg-amber-50 text-amber-600",
  violation: "bg-red-50 text-red-600",
};
const VERDICT_LABEL: Record<string, string> = { ok: "合规", risky: "警示", violation: "违规" };

export default function Trades() {
  const [trades, setTrades] = useState<Trade[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [compliance, setCompliance] = useState<"all" | "complied" | "violated">("all");
  const [side, setSide] = useState<"all" | "buy" | "sell">("all");
  const [card, setCard] = useState<ReviewCard | null>(null);
  const [cardLoading, setCardLoading] = useState(false);
  const [copied, setCopied] = useState(false);

  // 从 URL 读初始筛选：复盘页的「查看明细」会带参数过来
  useEffect(() => {
    const q = new URLSearchParams(window.location.search);
    const c = q.get("compliance");
    const s = q.get("side");
    if (c === "complied" || c === "violated") setCompliance(c);
    if (s === "buy" || s === "sell") setSide(s);
  }, []);

  async function fetchTrades(c = compliance, s = side) {
    try {
      setLoading(true);
      const params = new URLSearchParams({ limit: "200" });
      if (c !== "all") params.set("compliance", c);
      if (s !== "all") params.set("side", s);
      const res = await fetch(`${API}/trades?${params}`, { headers: { ...AUTH_HEADERS } });
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        setError(json.detail || "加载失败");
        return;
      }
      setTrades(json.data);
      setError("");
    } catch {
      setError("加载失败：请确认后端服务可用");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    fetchTrades(compliance, side);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [compliance, side]);

  const btn = (active: boolean) =>
    `rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
      active ? "bg-blue-500 text-white" : "bg-gray-100 text-gray-600 hover:bg-gray-200"
    }`;

  const openCard = async (id: number) => {
    setCardLoading(true);
    setCopied(false);
    try {
      const res = await fetch(`${API}/trades/${id}/card`, { headers: { ...AUTH_HEADERS } });
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        setError(json.detail || "复盘卡加载失败");
        return;
      }
      setCard(json.data as ReviewCard);
    } catch {
      setError("复盘卡加载失败：请确认后端服务可用");
    } finally {
      setCardLoading(false);
    }
  };

  const copyCard = async () => {
    if (!card) return;
    try {
      await navigator.clipboard.writeText(card.markdown);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setError("复制失败，请手动选择文本复制");
    }
  };

  const downloadCard = () => {
    if (!card) return;
    const blob = new Blob([card.markdown], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `review-card-${card.trade_id}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="h-full overflow-y-auto px-4 py-4 sm:px-6 sm:py-6">
      {/* 筛选 */}
      <div className="mb-6 rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
        <div className="flex flex-wrap items-center gap-2">
          <span className="mr-1 text-xs text-gray-400">纪律</span>
          {(
            [
              ["all", "全部"],
              ["complied", "合规"],
              ["violated", "违纪"],
            ] as const
          ).map(([key, label]) => (
            <button key={key} onClick={() => setCompliance(key)} className={btn(compliance === key)}>
              {label}
            </button>
          ))}
          <span className="ml-4 mr-1 text-xs text-gray-400">方向</span>
          {(
            [
              ["all", "全部"],
              ["buy", "买入"],
              ["sell", "卖出"],
            ] as const
          ).map(([key, label]) => (
            <button key={key} onClick={() => setSide(key)} className={btn(side === key)}>
              {label}
            </button>
          ))}
          <span className="ml-auto text-sm text-gray-400">
            {loading ? "加载中…" : `共 ${trades.length} 笔`}
          </span>
        </div>
        {error && <p className="mt-3 text-sm text-red-500">{error}</p>}
      </div>

      {/* 明细表 */}
      <div className="overflow-x-auto rounded-2xl bg-white shadow-sm ring-1 ring-gray-100">
        <table className="w-full min-w-[760px] text-sm">
          <thead>
            <tr className="border-b border-gray-100 bg-gray-50 text-left text-gray-500">
              <th className="px-5 py-3 font-normal">时间</th>
              <th className="px-5 py-3 font-normal">股票</th>
              <th className="px-5 py-3 font-normal">方向</th>
              <th className="px-5 py-3 font-normal text-right">成交价</th>
              <th className="px-5 py-3 font-normal text-right">数量</th>
              <th className="px-5 py-3 font-normal text-right">评分</th>
              <th className="px-5 py-3 font-normal">结论</th>
              <th className="px-5 py-3 font-normal">命中规则</th>
              <th className="px-5 py-3 font-normal">复盘卡</th>
            </tr>
          </thead>
          <tbody>
            {trades.map((t) => {
              const hits = t.hits ?? [];
              return (
                <tr key={t.id} className="border-b border-gray-50 last:border-0 hover:bg-gray-50/50">
                  <td className="px-5 py-4 whitespace-nowrap text-gray-500">{t.ts}</td>
                  <td className="px-5 py-4">
                    <div className="font-medium text-gray-800">{t.name}</div>
                    <div className="text-xs text-gray-400">{t.code}</div>
                    {t.reason && (
                      <div className="mt-0.5 max-w-[220px] truncate text-xs text-gray-400" title={t.reason}>
                        理由：{t.reason}
                      </div>
                    )}
                  </td>
                  <td className="px-5 py-4">
                    <span className={t.side === "buy" ? "text-red-500" : "text-green-600"}>
                      {t.side === "buy" ? "买入" : "卖出"}
                    </span>
                  </td>
                  <td className="px-5 py-4 text-right text-gray-600">{t.price}</td>
                  <td className="px-5 py-4 text-right text-gray-600">{t.qty}</td>
                  <td className="px-5 py-4 text-right font-medium text-gray-800">
                    {t.score ?? "—"}
                  </td>
                  <td className="px-5 py-4">
                    <span
                      className={`rounded-full px-2.5 py-1 text-xs ${
                        VERDICT_STYLE[t.verdict ?? ""] ?? "bg-gray-100 text-gray-500"
                      }`}
                    >
                      {VERDICT_LABEL[t.verdict ?? ""] ?? t.verdict ?? "—"}
                    </span>
                  </td>
                  <td className="px-5 py-4">
                    {hits.length === 0 ? (
                      <span className="text-xs text-emerald-600">零命中</span>
                    ) : (
                      <div className="flex flex-wrap gap-1.5">
                        {hits.map((h, i) => (
                          <span
                            key={`${h.rule}-${i}`}
                            title={h.evidence}
                            className="rounded bg-red-50 px-2 py-0.5 text-xs text-red-600"
                          >
                            {h.rule} −{h.penalty}
                          </span>
                        ))}
                      </div>
                    )}
                  </td>
                  <td className="px-5 py-4">
                    <button
                      type="button"
                      onClick={() => openCard(t.id)}
                      disabled={cardLoading}
                      className="whitespace-nowrap rounded-lg border border-gray-200 px-2.5 py-1.5 text-xs text-gray-600 hover:bg-gray-50 disabled:opacity-50"
                    >
                      查看 / 导出
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {!loading && trades.length === 0 && (
          <p className="px-5 py-10 text-center text-sm text-gray-400">
            没有符合条件的交易记录。先在对话里记录几笔交易（确认后才会落库）。
          </p>
        )}
      </div>

      {card && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="交易纪律复盘卡"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 p-4"
          onClick={(e) => {
            if (e.target === e.currentTarget) setCard(null);
          }}
        >
          <div className="max-h-[88vh] w-full max-w-2xl overflow-y-auto rounded-2xl bg-white p-5 shadow-xl sm:p-6">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="text-lg font-semibold text-gray-900">
                  {card.name} {card.code} · {card.side === "buy" ? "买入" : "卖出"}
                </h2>
                <p className="mt-0.5 text-xs text-gray-400">{card.ts}</p>
              </div>
              <button
                type="button"
                aria-label="关闭复盘卡"
                onClick={() => setCard(null)}
                className="rounded-lg px-2 py-1 text-sm text-gray-400 hover:bg-gray-100"
              >
                关闭
              </button>
            </div>

            <div className="mt-4 flex flex-wrap items-center gap-3">
              <span className="text-3xl font-bold tabular-nums text-gray-900">{card.score}</span>
              <span className="text-xs text-gray-400">/ 100</span>
              <span
                className={`rounded-full px-2.5 py-1 text-xs ${
                  VERDICT_STYLE[card.verdict_label === "合规" ? "ok" : card.verdict_label === "警示" ? "risky" : "violation"] ??
                  "bg-gray-100 text-gray-500"
                }`}
              >
                {card.verdict_label}
              </span>
              <span className="text-xs text-gray-400">原始扣分 {card.raw_penalty ?? "—"}</span>
            </div>
            <p className="mt-2 text-sm text-gray-500">
              {card.price} 元 × {card.qty} 股 · 仓位 {card.position_pct_after ?? "—"}%
              {card.day_change != null ? ` · 当日涨跌 ${card.day_change}%` : ""}
              {card.ma20_dev != null ? ` · 距MA20 ${card.ma20_dev}%` : ""}
            </p>

            <div className="mt-4 flex flex-wrap gap-2 text-[11px]">
              <span className="rounded-full bg-gray-100 px-2.5 py-1 text-gray-600">
                策略 v{card.proof.policy_version ?? "—"} · {card.proof.policy_hash?.slice(0, 10) ?? "—"}…
              </span>
              {card.proof.audit_seq != null ? (
                <span className="rounded-full bg-gray-100 px-2.5 py-1 text-gray-600">
                  审计链 #{card.proof.audit_seq}
                </span>
              ) : (
                <span className="rounded-full bg-gray-100 px-2.5 py-1 text-gray-500">未入链</span>
              )}
              <span
                className={`rounded-full px-2.5 py-1 ${
                  card.proof.self_consistent
                    ? "bg-emerald-50 text-emerald-700"
                    : "bg-red-50 text-red-600"
                }`}
              >
                本笔自校验 {card.proof.self_consistent ? "通过" : card.proof.self_consistent === false ? "未通过" : "—"}
              </span>
              <span
                className={`rounded-full px-2.5 py-1 ${
                  card.proof.chain_verified ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-700"
                }`}
              >
                整链校验 {card.proof.chain_verified ? `通过（${card.proof.checked_count} 条）` : "未通过"}
              </span>
            </div>

            {card.hits.length === 0 ? (
              <p className="mt-4 rounded-xl bg-emerald-50/60 px-4 py-3 text-sm text-emerald-700">
                没有命中任何纪律规则。
              </p>
            ) : (
              <div className="mt-4 space-y-2">
                {card.hits.map((h) => (
                  <div key={h.rule} className="rounded-xl border border-gray-100 p-3">
                    <div className="flex items-center gap-2 text-sm">
                      <span className="font-medium text-gray-800">{h.rule}</span>
                      <span className="ml-auto text-red-500">-{h.penalty}</span>
                    </div>
                    <p className="mt-1 text-sm text-gray-600">{h.evidence}</p>
                    {h.advice && <p className="mt-1 text-xs text-gray-500">建议：{h.advice}</p>}
                  </div>
                ))}
              </div>
            )}

            {card.near_misses.length > 0 && (
              <p className="mt-3 text-xs text-gray-500">
                接近阈值：
                {card.near_misses.slice(0, 3).map((n) => `${n.label} ${Math.round(n.proximity * 100)}%`).join("，")}
              </p>
            )}

            <details className="mt-4">
              <summary className="cursor-pointer text-xs text-gray-500">查看 Markdown 原文 / 可验证文本</summary>
              <pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap rounded-xl bg-gray-50 p-3 text-xs leading-relaxed text-gray-700">
                {card.markdown}
              </pre>
            </details>

            <div className="mt-4 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={copyCard}
                className="rounded-xl bg-blue-500 px-4 py-2 text-sm font-medium text-white hover:bg-blue-600"
              >
                {copied ? "已复制" : "复制 Markdown"}
              </button>
              <button
                type="button"
                onClick={downloadCard}
                className="rounded-xl border border-gray-200 px-4 py-2 text-sm text-gray-700 hover:bg-gray-50"
              >
                下载 .md
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}