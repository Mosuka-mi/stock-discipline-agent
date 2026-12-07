"use client";

import { useEffect, useState } from "react";
import { AUTH_HEADERS } from "@/lib/auth";

const API = "http://localhost:8000/api";

type Hit = { rule: string; penalty: number; evidence?: string; level?: string };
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
      setError("加载失败：请确认后端已启动 (localhost:8000)");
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

  return (
    <div className="h-full overflow-y-auto px-6 py-6">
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
      <div className="overflow-hidden rounded-2xl bg-white shadow-sm ring-1 ring-gray-100">
        <table className="w-full text-sm">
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
    </div>
  );
}