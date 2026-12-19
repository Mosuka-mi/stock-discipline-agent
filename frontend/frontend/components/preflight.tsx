"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AUTH_HEADERS } from "@/lib/auth";
import { API } from "@/lib/api";

type Hit = {
  rule: string;
  level?: string;
  penalty: number;
  evidence: string;
  advice: string;
  actual?: number | null;
  limit?: number | null;
};
type NearMiss = { rule: string; actual: number; limit: number; proximity: number };
type PreflightResult = {
  ok: boolean;
  error?: string;
  hint?: string;
  code: string;
  name: string;
  side: "buy" | "sell";
  price: number;
  qty: number;
  reason?: string | null;
  ts: string;
  snapshot_date: string;
  snapshot_stale: boolean;
  day_change?: number | null;
  ma20_dev?: number | null;
  day_high?: number | null;
  day_low?: number | null;
  position_pct_after?: number | null;
  position_auto?: boolean;
  score: number;
  verdict: string;
  raw_penalty: number;
  hits: Hit[];
  near_misses: NearMiss[];
  audit_summary?: string;
  notes: string[];
  policy_version: number;
  policy_hash: string;
};
type Comparison = {
  planned: { score: number | null; verdict: string | null; price: number | null; qty: number | null };
  actual: {
    trade_id: number | null;
    score: number | null;
    verdict: string | null;
    price: number | null;
    qty: number | null;
    ts: string | null;
  };
  score_delta: number | null;
};
type Plan = {
  id: number;
  code: string;
  name: string;
  side: "buy" | "sell";
  price: number;
  qty: number;
  ts: string;
  reason: string | null;
  position_pct_after: number | null;
  score: number;
  verdict: string;
  hits: Hit[];
  status: "planned" | "executed" | "cancelled";
  pending_action_id: number | null;
  created_at: string;
  executed_at: string | null;
  comparison?: Comparison;
};
type Pending = { planId: number; actionId: number; preview: string };

const VERDICT_STYLE: Record<string, string> = {
  ok: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  risky: "bg-amber-50 text-amber-700 ring-amber-200",
  violation: "bg-red-50 text-red-700 ring-red-200",
};
const VERDICT_LABEL: Record<string, string> = { ok: "合规", risky: "警示", violation: "违规" };
const LEVEL_LABEL: Record<string, string> = { violation: "违规", warn: "警示", note: "提醒" };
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

const ruleName = (id: string) => RULE_LABEL[id] ?? id;

function verdictBadge(verdict: string) {
  return (
    <span
      className={`rounded-full px-2.5 py-1 text-xs font-medium ring-1 ${
        VERDICT_STYLE[verdict] ?? "bg-gray-100 text-gray-600 ring-gray-200"
      }`}
    >
      {VERDICT_LABEL[verdict] ?? verdict}
    </span>
  );
}

export default function Preflight() {
  const [code, setCode] = useState("");
  const [side, setSide] = useState<"buy" | "sell">("buy");
  const [price, setPrice] = useState("");
  const [qty, setQty] = useState("100");
  const [position, setPosition] = useState("");
  const [reason, setReason] = useState("");
  const [result, setResult] = useState<PreflightResult | null>(null);
  const [baseline, setBaseline] = useState<PreflightResult | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [plans, setPlans] = useState<Plan[]>([]);
  const [pending, setPending] = useState<Pending | null>(null);
  const [busyPlan, setBusyPlan] = useState<number | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const buildPayload = useCallback(
    (positionOverride?: string) => {
      const posValue = positionOverride ?? position;
      return {
        code: code.trim(),
        side,
        price: Number(price),
        qty: Number(qty),
        reason: reason.trim() || null,
        position_pct_after: posValue === "" ? null : Number(posValue),
      };
    },
    [code, side, price, qty, reason, position],
  );

  const loadPlans = useCallback(async () => {
    try {
      const res = await fetch(`${API}/preflight/plans?limit=30`, { headers: { ...AUTH_HEADERS } });
      const json = await res.json();
      if (res.ok && json.ok) setPlans(json.data ?? []);
    } catch {
      // 计划列表加载失败不阻塞预检表单
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadPlans();
    return () => {
      if (timerRef.current) clearTimeout(timerRef.current);
    };
  }, [loadPlans]);

  const requestCheck = useCallback(
    async (payload: ReturnType<typeof buildPayload>, asBaseline: boolean) => {
      if (!/^\d{6}$/.test(payload.code)) {
        setError("请输入 6 位股票代码");
        return null;
      }
      if (!(payload.price > 0) || !(payload.qty > 0)) {
        setError("请输入有效的计划价格和数量");
        return null;
      }
      setChecking(true);
      setError("");
      try {
        const res = await fetch(`${API}/preflight`, {
          method: "POST",
          headers: { "Content-Type": "application/json", ...AUTH_HEADERS },
          body: JSON.stringify(payload),
        });
        const json = await res.json();
        if (!res.ok || json.ok === false) {
          setError([json.error || json.detail || "预检失败", json.hint].filter(Boolean).join(" "));
          setResult(null);
          return null;
        }
        setResult(json as PreflightResult);
        if (asBaseline) setBaseline(json as PreflightResult);
        return json as PreflightResult;
      } catch {
        setError("预检失败：请确认后端服务可用");
        return null;
      } finally {
        setChecking(false);
      }
    },
    [],
  );

  const handleCheck = async () => {
    setInfo("");
    await requestCheck(buildPayload(), true);
  };

  const handlePositionChange = (value: string) => {
    setPosition(value);
    setInfo("");
    if (timerRef.current) clearTimeout(timerRef.current);
    if (!/^\d{6}$/.test(code.trim()) || !(Number(price) > 0)) return;
    timerRef.current = setTimeout(() => {
      void requestCheck(buildPayload(value), false);
    }, 300);
  };

  const savePlan = async () => {
    const payload = buildPayload();
    if (!/^\d{6}$/.test(payload.code) || !(payload.price > 0) || !(payload.qty > 0)) {
      setError("先填写有效的代码、价格和数量");
      return;
    }
    setChecking(true);
    setError("");
    setInfo("");
    try {
      const res = await fetch(`${API}/preflight/plans`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...AUTH_HEADERS },
        body: JSON.stringify(payload),
      });
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        setError([json.error || json.detail || "保存失败", json.hint].filter(Boolean).join(" "));
        return;
      }
      setResult(json.check ?? result);
      setBaseline(json.check ?? result);
      setInfo("已保存为计划。成交后可在这里对比计划分与实际分。");
      await loadPlans();
    } catch {
      setError("保存计划失败：请确认后端服务可用");
    } finally {
      setChecking(false);
    }
  };

  const toTrade = async (planId: number) => {
    setBusyPlan(planId);
    setError("");
    try {
      const res = await fetch(`${API}/preflight/plans/${planId}/to-trade`, {
        method: "POST",
        headers: { ...AUTH_HEADERS },
      });
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        setError(json.detail || json.error || "转为交易失败");
        return;
      }
      const data = json.data;
      if (data.status === "executed") {
        setInfo("计划已按实际流水执行，可在下方查看计划分与实际分对比。");
        setPending(null);
      } else {
        setPending({
          planId,
          actionId: data.pending_action_id,
          preview: data.preview || "确认记录这笔交易？",
        });
      }
      await loadPlans();
    } catch {
      setError("转为交易失败：请确认后端服务可用");
    } finally {
      setBusyPlan(null);
    }
  };

  const confirmPending = async () => {
    if (!pending) return;
    setBusyPlan(pending.planId);
    setError("");
    setInfo("");
    try {
      const res = await fetch(`${API}/actions/${pending.actionId}/confirm`, {
        method: "POST",
        headers: { ...AUTH_HEADERS },
      });
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        setError(json.detail || "确认执行失败，计划仍保留可重试");
        setPending(null);
        await loadPlans();
        return;
      }
      setInfo("已记录交易，计划与实际流水已关联。");
      setPending(null);
      await loadPlans();
    } catch {
      setError("确认执行失败：请确认后端服务可用");
    } finally {
      setBusyPlan(null);
    }
  };

  const cancelPlan = async (planId: number) => {
    if (!window.confirm("取消这个计划？计划记录会保留但不再可执行。")) return;
    setBusyPlan(planId);
    try {
      const res = await fetch(`${API}/preflight/plans/${planId}/cancel`, {
        method: "POST",
        headers: { ...AUTH_HEADERS },
      });
      const json = await res.json();
      if (!res.ok || json.ok === false) {
        setError(json.error || json.detail || "取消失败");
        return;
      }
      await loadPlans();
    } catch {
      setError("取消失败：请确认后端服务可用");
    } finally {
      setBusyPlan(null);
    }
  };

  const cancelPending = async () => {
    if (!pending) return;
    try {
      await fetch(`${API}/actions/${pending.actionId}/cancel`, {
        method: "POST",
        headers: { ...AUTH_HEADERS },
      });
      setInfo("已取消本次成交确认，计划仍保留。");
    } finally {
      setPending(null);
      await loadPlans();
    }
  };

  const delta =
    baseline && result && result.ok && baseline.score !== result.score
      ? result.score - baseline.score
      : null;

  const sliderValue = position === "" ? (result?.position_pct_after ?? 0) : Number(position);

  return (
    <div className="h-full overflow-y-auto bg-gray-50/60">
      <div className="mx-auto w-full max-w-6xl px-4 py-6 sm:px-6 lg:px-8">
        <div className="mb-5">
          <h1 className="text-xl font-semibold text-gray-900">盘前纪律预检</h1>
          <p className="mt-1 text-sm text-gray-500">
            下单前先算一遍：如果按这个价格、数量和仓位成交，会触发哪些纪律规则。
            预检只读、不落库；分数由固定规则算出，不预测涨跌。
          </p>
        </div>

        <div className="grid grid-cols-1 gap-6 xl:grid-cols-[390px_minmax(0,1fr)]">
          {/* 表单 */}
          <section className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
            <h2 className="mb-4 text-sm font-semibold text-gray-800">拟定交易</h2>
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-3">
                <label className="block">
                  <span className="mb-1 block text-xs text-gray-500">股票代码</span>
                  <input
                    aria-label="股票代码"
                    value={code}
                    onChange={(e) => {
                      setCode(e.target.value.replace(/[^\d]/g, "").slice(0, 6));
                      setBaseline(null);
                    }}
                    inputMode="numeric"
                    placeholder="600519"
                    className="w-full rounded-xl border border-gray-200 px-3 py-2 text-sm outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-xs text-gray-500">方向</span>
                  <select
                    aria-label="交易方向"
                    value={side}
                    onChange={(e) => {
                      setSide(e.target.value as "buy" | "sell");
                      setBaseline(null);
                    }}
                    className="w-full rounded-xl border border-gray-200 px-3 py-2 text-sm outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
                  >
                    <option value="buy">买入</option>
                    <option value="sell">卖出</option>
                  </select>
                </label>
              </div>
              <div className="grid grid-cols-2 gap-3">
                <label className="block">
                  <span className="mb-1 block text-xs text-gray-500">计划价格</span>
                  <input
                    aria-label="计划价格"
                    value={price}
                    onChange={(e) => {
                      setPrice(e.target.value);
                      setBaseline(null);
                    }}
                    inputMode="decimal"
                    placeholder="10.46"
                    className="w-full rounded-xl border border-gray-200 px-3 py-2 text-sm outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-xs text-gray-500">数量（股）</span>
                  <input
                    aria-label="计划数量"
                    value={qty}
                    onChange={(e) => {
                      setQty(e.target.value);
                      setBaseline(null);
                    }}
                    inputMode="numeric"
                    placeholder="300"
                    className="w-full rounded-xl border border-gray-200 px-3 py-2 text-sm outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
                  />
                </label>
              </div>

              <label className="block">
                <span className="mb-1 flex items-center justify-between text-xs text-gray-500">
                  <span>成交后该票仓位占比</span>
                  <span className="tabular-nums text-gray-400">{sliderValue}%</span>
                </span>
                <div className="flex items-center gap-3">
                  <input
                    type="range"
                    aria-label="成交后仓位占比滑块"
                    min={0}
                    max={100}
                    step={1}
                    value={Math.max(0, Math.min(100, sliderValue))}
                    onChange={(e) => handlePositionChange(e.target.value)}
                    className="h-2 w-full cursor-pointer accent-blue-500"
                  />
                  <input
                    aria-label="成交后仓位占比数值"
                    value={position}
                    onChange={(e) => handlePositionChange(e.target.value.replace(/[^\d.]/g, ""))}
                    inputMode="decimal"
                    placeholder="自动"
                    className="w-20 rounded-xl border border-gray-200 px-2 py-1.5 text-sm outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
                  />
                </div>
                <span className="mt-1 block text-[11px] text-gray-400">
                  拖动滑块实时重算分数（反事实推演）；留空则按持仓表自动估算。
                </span>
              </label>

              <label className="block">
                <span className="mb-1 block text-xs text-gray-500">下单理由</span>
                <textarea
                  aria-label="下单理由"
                  value={reason}
                  onChange={(e) => {
                    setReason(e.target.value);
                    setBaseline(null);
                  }}
                  rows={2}
                  placeholder="例如：今天大涨怕踏空，直接追进去"
                  className="w-full resize-none rounded-xl border border-gray-200 px-3 py-2 text-sm outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
                />
              </label>
            </div>

            {error && (
              <div role="alert" className="mt-3 rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-600">
                {error}
              </div>
            )}
            {info && (
              <div role="status" className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-700">
                {info}
              </div>
            )}

            <div className="mt-4 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={handleCheck}
                disabled={checking}
                className="flex-1 rounded-xl bg-blue-500 px-4 py-2.5 text-sm font-medium text-white transition-colors hover:bg-blue-600 disabled:opacity-50"
              >
                {checking ? "预检中…" : "开始预检"}
              </button>
              <button
                type="button"
                onClick={savePlan}
                disabled={checking}
                className="rounded-xl border border-gray-200 px-4 py-2.5 text-sm font-medium text-gray-700 transition-colors hover:bg-gray-50 disabled:opacity-50"
              >
                存为计划
              </button>
            </div>
          </section>

          {/* 结果 */}
          <section className="min-w-0 space-y-4">
            {!result && !checking && (
              <div className="rounded-2xl border border-dashed border-gray-200 bg-white p-10 text-center text-sm text-gray-400">
                填写左侧拟定交易，点击「开始预检」。
              </div>
            )}
            {result?.ok && (
              <div className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <h2 className="text-lg font-semibold text-gray-900">{result.name}</h2>
                      <span className="text-sm text-gray-400">{result.code}</span>
                      <span className={result.side === "buy" ? "text-sm text-red-500" : "text-sm text-green-600"}>
                        {result.side === "buy" ? "买入" : "卖出"}
                      </span>
                    </div>
                    <p className="mt-1 text-sm text-gray-500">
                      {result.price} 元 × {result.qty} 股 · 仓位 {result.position_pct_after ?? "—"}%
                      {result.position_auto ? "（自动估算）" : ""}
                    </p>
                    <p className="mt-0.5 text-xs text-gray-400">
                      行情快照 {result.snapshot_date}
                      {result.snapshot_stale ? "（当日K线未生成，使用最近交易日）" : ""}
                      {result.day_change != null ? ` · 当日涨跌 ${result.day_change}%` : ""}
                      {result.ma20_dev != null ? ` · 距MA20 ${result.ma20_dev}%` : ""}
                    </p>
                  </div>
                  <div className="flex items-center gap-3">
                    <div className="text-right">
                      <div className="text-3xl font-bold tabular-nums text-gray-900">{result.score}</div>
                      <div className="text-xs text-gray-400">/ 100</div>
                    </div>
                    {verdictBadge(result.verdict)}
                  </div>
                </div>

                {delta !== null && baseline && (
                  <div className="mt-4 rounded-xl border border-blue-100 bg-blue-50/60 px-4 py-2.5 text-sm text-blue-800">
                    仓位变化后：{baseline.score} → <strong>{result.score}</strong> 分
                    （{delta > 0 ? `+${delta}` : delta}）
                  </div>
                )}

                {result.audit_summary && (
                  <p className="mt-4 rounded-xl bg-gray-50 px-4 py-2.5 text-sm text-gray-600">
                    {result.audit_summary}
                  </p>
                )}

                <div className="mt-4 space-y-2">
                  {result.hits.length === 0 && (
                    <p className="rounded-xl border border-emerald-100 bg-emerald-50/60 px-4 py-3 text-sm text-emerald-700">
                      没有命中任何纪律规则。
                    </p>
                  )}
                  {result.hits.map((h) => (
                    <div key={h.rule} className="rounded-xl border border-gray-100 p-3.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-gray-800">{ruleName(h.rule)}</span>
                        <span className="text-xs text-gray-400">{h.rule}</span>
                        {h.level && (
                          <span className="rounded-full bg-gray-100 px-2 py-0.5 text-[11px] text-gray-500">
                            {LEVEL_LABEL[h.level] ?? h.level}
                          </span>
                        )}
                        <span className="ml-auto text-sm font-medium text-red-500">-{h.penalty}</span>
                      </div>
                      <p className="mt-1 text-sm text-gray-600">{h.evidence}</p>
                      <p className="mt-1 text-xs text-gray-500">建议：{h.advice}</p>
                    </div>
                  ))}
                </div>

                {result.near_misses.length > 0 && (
                  <div className="mt-5">
                    <h3 className="text-sm font-semibold text-gray-800">接近阈值（通过项）</h3>
                    <div className="mt-2 space-y-2">
                      {result.near_misses.slice(0, 5).map((n) => (
                        <div key={n.rule} className="text-sm">
                          <div className="flex justify-between text-xs text-gray-500">
                            <span>{ruleName(n.rule)} · 实际 {n.actual} / 阈值 {n.limit}</span>
                            <span className="tabular-nums">接近度 {(n.proximity * 100).toFixed(0)}%</span>
                          </div>
                          <div className="mt-1 h-2 w-full overflow-hidden rounded-full bg-gray-100">
                            <div
                              className="h-full rounded-full bg-amber-400"
                              style={{ width: `${Math.round(n.proximity * 100)}%` }}
                            />
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                <div className="mt-5 flex flex-wrap gap-2 text-xs text-gray-400">
                  <span>策略 v{result.policy_version}</span>
                  <span title={result.policy_hash}>指纹 {result.policy_hash.slice(0, 12)}…</span>
                  <span>原始扣分 {result.raw_penalty}</span>
                </div>
                {result.notes.length > 0 && (
                  <ul className="mt-3 list-disc space-y-1 pl-5 text-xs text-gray-400">
                    {result.notes.map((note, i) => (
                      <li key={i}>{note}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </section>
        </div>

        {/* 待确认卡片 */}
        {pending && (
          <div
            role="dialog"
            aria-label="确认转为交易记录"
            className="mt-6 rounded-2xl border border-amber-200 bg-amber-50 p-5"
          >
            <h3 className="text-sm font-semibold text-amber-800">确认转为交易记录</h3>
            <p className="mt-1 text-sm text-amber-800">{pending.preview}</p>
            <p className="mt-1 text-xs text-amber-700">
              确认后会按成交时点行情与实际生效策略重新评分并写入流水；计划分仍保留用于对比。
            </p>
            <div className="mt-3 flex gap-2">
              <button
                type="button"
                onClick={confirmPending}
                disabled={busyPlan === pending.planId}
                className="rounded-xl bg-amber-500 px-4 py-2 text-sm font-medium text-white hover:bg-amber-600 disabled:opacity-50"
              >
                确认执行
              </button>
              <button
                type="button"
                onClick={cancelPending}
                className="rounded-xl border border-amber-300 bg-white px-4 py-2 text-sm text-amber-700"
              >
                先不执行
              </button>
            </div>
          </div>
        )}

        {/* 计划列表 */}
        <section className="mt-8">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-base font-semibold text-gray-900">交易计划</h2>
            <span className="text-xs text-gray-400">{plans.length} 条</span>
          </div>
          {plans.length === 0 ? (
            <p className="rounded-2xl border border-dashed border-gray-200 bg-white px-5 py-8 text-center text-sm text-gray-400">
              还没有保存的计划。预检后点「存为计划」，成交后可以对比计划分与实际分。
            </p>
          ) : (
            <div className="space-y-3">
              {plans.map((p) => {
                const cmp = p.comparison;
                return (
                  <div
                    key={p.id}
                    className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100 sm:p-5"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium text-gray-900">{p.name}</span>
                          <span className="text-xs text-gray-400">{p.code}</span>
                          <span className={p.side === "buy" ? "text-sm text-red-500" : "text-sm text-green-600"}>
                            {p.side === "buy" ? "买入" : "卖出"}
                          </span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[11px] ${
                              p.status === "executed"
                                ? "bg-emerald-50 text-emerald-600"
                                : p.status === "cancelled"
                                ? "bg-gray-100 text-gray-500"
                                : "bg-blue-50 text-blue-600"
                            }`}
                          >
                            {p.status === "executed" ? "已成交" : p.status === "cancelled" ? "已取消" : "待执行"}
                          </span>
                        </div>
                        <p className="mt-1 text-sm text-gray-500">
                          {p.price} 元 × {p.qty} 股 · 计划 {p.ts}
                          {p.reason ? ` · 理由：${p.reason}` : ""}
                        </p>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="text-sm text-gray-500">计划分</span>
                        <span className="text-xl font-semibold tabular-nums text-gray-900">{p.score}</span>
                        {verdictBadge(p.verdict)}
                      </div>
                    </div>

                    {p.status === "executed" && cmp && (
                      <div className="mt-3 rounded-xl bg-emerald-50/60 px-4 py-3 text-sm text-gray-700">
                        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                          <span>
                            实际分 <strong className="text-gray-900">{cmp.actual.score ?? "—"}</strong>
                            {cmp.actual.verdict ? `（${VERDICT_LABEL[cmp.actual.verdict] ?? cmp.actual.verdict}）` : ""}
                          </span>
                          {cmp.score_delta !== null && (
                            <span className={cmp.score_delta < 0 ? "text-red-600" : "text-emerald-700"}>
                              计划 → 实际 {cmp.score_delta > 0 ? `+${cmp.score_delta}` : cmp.score_delta} 分
                            </span>
                          )}
                          {cmp.actual.ts && <span className="text-xs text-gray-500">实际成交 {cmp.actual.ts}</span>}
                          {cmp.actual.trade_id && (
                            <a
                              href={`/trades?highlight=${cmp.actual.trade_id}`}
                              className="text-xs text-blue-600 underline"
                            >
                              查看流水 #{cmp.actual.trade_id}
                            </a>
                          )}
                        </div>
                      </div>
                    )}

                    {p.status === "planned" && (
                      <div className="mt-3 flex flex-wrap gap-2">
                        <button
                          type="button"
                          onClick={() => toTrade(p.id)}
                          disabled={busyPlan === p.id}
                          className="rounded-xl bg-blue-500 px-3.5 py-2 text-sm font-medium text-white hover:bg-blue-600 disabled:opacity-50"
                        >
                          {p.pending_action_id ? "继续确认转为交易记录" : "转为交易记录"}
                        </button>
                        <button
                          type="button"
                          onClick={() => cancelPlan(p.id)}
                          disabled={busyPlan === p.id}
                          className="rounded-xl border border-gray-200 px-3.5 py-2 text-sm text-gray-600 hover:bg-gray-50 disabled:opacity-50"
                        >
                          取消计划
                        </button>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
