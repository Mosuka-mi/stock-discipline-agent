"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import {
  DEMO_CHECKUP_TRADES,
  DEMO_PREFLIGHT_PRESETS,
  DEMO_TRACE_SCENARIOS,
  buildDemoReviewMarkdown,
  evaluateDemoTrade,
  type DemoPreflightInput,
  type DemoTradeRow,
} from "@/lib/demo-engine";

type TabKey = "preflight" | "checkup" | "traces";

const VERDICT_STYLE = {
  ok: { badge: "bg-emerald-50 text-emerald-700 ring-emerald-200", label: "合规 (ok)", score: "text-emerald-600" },
  risky: { badge: "bg-amber-50 text-amber-700 ring-amber-200", label: "警示 (risky)", score: "text-amber-600" },
  violation: { badge: "bg-red-50 text-red-700 ring-red-200", label: "违规 (violation)", score: "text-red-600" },
} as const;

const RULE_NAME: Record<string, string> = {
  chase_day_surge: "追当日暴涨",
  far_above_ma20: "远离 20 日线",
  far_above_year_line: "远离年线",
  panic_sell: "恐慌卖出",
  chase_top: "买在日内高位",
  over_position: "单票超仓",
  late_stop_loss: "拖延止损",
  revenge_trade: "反手交易",
  overtrade: "过度交易",
  no_reason: "无理由 / 理由过短",
};

export default function DemoSandbox() {
  const [tab, setTab] = useState<TabKey>("preflight");

  // Tab 1: 盘前预检状态
  const [presetId, setPresetId] = useState(DEMO_PREFLIGHT_PRESETS[0].id);
  const [form, setForm] = useState<DemoPreflightInput>(DEMO_PREFLIGHT_PRESETS[0].input);
  const evaluation = useMemo(() => evaluateDemoTrade(form), [form]);

  // Tab 2: 交割单体检与复盘卡状态
  const [selectedTrade, setSelectedTrade] = useState<DemoTradeRow>(DEMO_CHECKUP_TRADES[8]);
  const [copiedCard, setCopiedCard] = useState(false);

  // Tab 3: Agent 轨迹回放状态
  const [scenarioId, setScenarioId] = useState(DEMO_TRACE_SCENARIOS[0].id);
  const activeScenario =
    DEMO_TRACE_SCENARIOS.find((s) => s.id === scenarioId) ?? DEMO_TRACE_SCENARIOS[0];

  const checkupStats = useMemo(() => {
    const total = DEMO_CHECKUP_TRADES.length;
    const avgScore = Math.round(
      DEMO_CHECKUP_TRADES.reduce((sum, t) => sum + t.score, 0) / total,
    );
    const complied = DEMO_CHECKUP_TRADES.filter((t) => t.verdict === "ok");
    const violated = DEMO_CHECKUP_TRADES.filter((t) => t.verdict !== "ok");
    const mean = (arr: number[]) =>
      arr.length ? arr.reduce((a, b) => a + b, 0) / arr.length : 0;

    const counts: Record<string, number> = {};
    for (const t of DEMO_CHECKUP_TRADES) {
      for (const h of t.hits) counts[h] = (counts[h] ?? 0) + 1;
    }
    const topRules = Object.entries(counts)
      .sort((a, b) => b[1] - a[1])
      .slice(0, 5);

    return {
      total,
      avgScore,
      compliedCount: complied.length,
      violatedCount: violated.length,
      violationRate: Math.round((violated.length / total) * 100),
      compliedT5: mean(complied.map((t) => t.retT5)),
      violatedT5: mean(violated.map((t) => t.retT5)),
      compliedDd5: mean(complied.map((t) => t.maxDd5)),
      violatedDd5: mean(violated.map((t) => t.maxDd5)),
      topRules,
    };
  }, []);

  const selectPreset = (id: string) => {
    const found = DEMO_PREFLIGHT_PRESETS.find((p) => p.id === id);
    if (!found) return;
    setPresetId(id);
    setForm(found.input);
  };

  const copyReviewCard = async () => {
    const md = buildDemoReviewMarkdown(selectedTrade);
    try {
      await navigator.clipboard.writeText(md);
      setCopiedCard(true);
      setTimeout(() => setCopiedCard(false), 1800);
    } catch {
      // 忽略剪贴板权限受限
    }
  };

  const verdictUi = VERDICT_STYLE[evaluation.verdict];

  return (
    <div className="min-h-screen bg-gray-50 text-gray-900">
      {/* 顶部栏 */}
      <header className="sticky top-0 z-20 border-b border-gray-200/80 bg-white/90 backdrop-blur">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex size-8 items-center justify-center rounded-xl bg-gradient-to-br from-red-400 to-red-600 text-xs font-bold text-white shadow-sm">
              SD
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-sm font-semibold text-gray-900 sm:text-base">
                  交易纪律分析 Agent
                </h1>
                <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 ring-1 ring-emerald-200">
                  免密互动演示
                </span>
              </div>
              <p className="text-[11px] text-gray-500">
                Deterministic Core (MCP) + Probabilistic Agent Shell · 不预测涨跌，只检查是否守纪律
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 text-xs">
            <a
              href="/sample_trades.csv"
              download="sample_trades.csv"
              className="rounded-lg border border-gray-200 bg-white px-3 py-1.5 font-medium text-gray-700 hover:bg-gray-50"
            >
              下载示例 CSV
            </a>
            <a
              href="https://github.com/Mosuka-mi/stock-discipline-agent"
              target="_blank"
              rel="noreferrer"
              className="rounded-lg border border-gray-200 bg-white px-3 py-1.5 font-medium text-gray-700 hover:bg-gray-50"
            >
              GitHub 源码
            </a>
            <Link
              href="/login"
              className="rounded-lg bg-slate-900 px-3 py-1.5 font-medium text-white hover:bg-slate-800"
            >
              口令登录完整版
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 py-6 sm:px-6">
        {/* 架构定位横幅 */}
        <section className="mb-6 rounded-2xl bg-gradient-to-r from-slate-900 via-slate-800 to-slate-900 p-5 text-white shadow-sm">
          <div className="flex flex-col justify-between gap-4 md:flex-row md:items-center">
            <div className="max-w-2xl">
              <p className="text-xs font-medium uppercase tracking-wider text-emerald-300">
                Deterministic Core + Probabilistic Shell
              </p>
              <h2 className="mt-1 text-lg font-semibold sm:text-xl">
                这笔交易，你遵守自己定的纪律了吗？
              </h2>
              <p className="mt-1.5 text-xs leading-relaxed text-slate-300 sm:text-sm">
                规则评分、持仓账本、SHA-256 审计链与公告证据校验全部由确定性代码执行；LLM 只做意图理解、
                LangGraph 并行检索与复盘叙事，绝不改分、绝不越权写库。下方 3 个面板均可零门槛直接体验。
              </p>
            </div>
            <div className="grid shrink-0 grid-cols-3 gap-2 text-center">
              <div className="rounded-xl bg-white/10 px-3 py-2">
                <div className="text-base font-bold text-emerald-300">10 条</div>
                <div className="text-[11px] text-slate-300">纯函数规则</div>
              </div>
              <div className="rounded-xl bg-white/10 px-3 py-2">
                <div className="text-base font-bold text-sky-300">399+</div>
                <div className="text-[11px] text-slate-300">自动化单测</div>
              </div>
              <div className="rounded-xl bg-white/10 px-3 py-2">
                <div className="text-base font-bold text-amber-300">84%</div>
                <div className="text-[11px] text-slate-300">留出集 R@1</div>
              </div>
            </div>
          </div>
        </section>

        {/* 三大核心体验 Tab */}
        <div className="mb-6 flex flex-wrap gap-2">
          {[
            { key: "preflight" as const, title: "1. 盘前预检 · 滑块反事实推演", desc: "拖动仓位实时重算" },
            { key: "checkup" as const, title: "2. 交割单体检 · 可验证复盘卡", desc: "9 笔真实历史行情样例" },
            { key: "traces" as const, title: "3. Agent 编排 · 请求步骤轨迹", desc: "LangGraph + 写确认 + 证据校验" },
          ].map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => setTab(item.key)}
              className={`flex-1 min-w-[200px] rounded-2xl border px-4 py-3 text-left transition-all ${
                tab === item.key
                  ? "border-blue-500 bg-white shadow-sm ring-2 ring-blue-100"
                  : "border-gray-200 bg-white/70 hover:bg-white"
              }`}
            >
              <div className="text-sm font-semibold text-gray-900">{item.title}</div>
              <div className="mt-0.5 text-xs text-gray-500">{item.desc}</div>
            </button>
          ))}
        </div>

        {/* ===================== TAB 1: 盘前预检 ===================== */}
        {tab === "preflight" && (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)]">
            <section className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-gray-900">拟定交易参数（先预演，再成交）</h3>
                <span className="text-[11px] text-gray-400">纯函数 · 同输入永远同分</span>
              </div>

              <div className="mt-3 flex flex-wrap gap-2">
                {DEMO_PREFLIGHT_PRESETS.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => selectPreset(p.id)}
                    className={`rounded-xl border px-3 py-1.5 text-xs font-medium transition-colors ${
                      presetId === p.id
                        ? "border-blue-500 bg-blue-50 text-blue-700"
                        : "border-gray-200 text-gray-600 hover:bg-gray-50"
                    }`}
                  >
                    {p.label}
                  </button>
                ))}
              </div>

              {/* 关键互动：反事实仓位滑块 */}
              <div className="mt-5 rounded-xl border border-blue-100 bg-blue-50/50 p-4">
                <div className="flex items-center justify-between">
                  <label htmlFor="demo-pos-slider" className="text-xs font-semibold text-blue-900">
                    反事实推演：拖动成交后单票仓位（上限 20%）
                  </label>
                  <span className="rounded-lg bg-white px-2.5 py-0.5 font-mono text-sm font-bold text-blue-700 ring-1 ring-blue-200">
                    {form.positionPctAfter}%
                  </span>
                </div>
                <input
                  id="demo-pos-slider"
                  type="range"
                  min={5}
                  max={50}
                  step={1}
                  value={form.positionPctAfter}
                  onChange={(e) =>
                    setForm((prev) => ({ ...prev, positionPctAfter: Number(e.target.value) }))
                  }
                  className="mt-3 w-full accent-blue-600"
                />
                <div className="mt-1 flex justify-between text-[11px] text-gray-500">
                  <span>5%（轻仓）</span>
                  <span className="font-medium text-amber-600">20% 纪律线</span>
                  <span>50%（重仓）</span>
                </div>
              </div>

              {/* 当日行情快照滑块 */}
              <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="block rounded-xl border border-gray-100 bg-gray-50/60 p-3">
                  <div className="flex justify-between text-xs text-gray-600">
                    <span>当日涨跌幅</span>
                    <span className="font-mono font-semibold">
                      {form.dayChangePct >= 0 ? "+" : ""}
                      {form.dayChangePct.toFixed(1)}%
                    </span>
                  </div>
                  <input
                    type="range"
                    min={-10}
                    max={10}
                    step={0.2}
                    value={form.dayChangePct}
                    onChange={(e) =>
                      setForm((prev) => ({ ...prev, dayChangePct: Number(e.target.value) }))
                    }
                    className="mt-2 w-full accent-slate-700"
                  />
                </label>

                <label className="block rounded-xl border border-gray-100 bg-gray-50/60 p-3">
                  <div className="flex justify-between text-xs text-gray-600">
                    <span>日内振幅位置（阈值 90%）</span>
                    <span className="font-mono font-semibold">
                      {Math.round(form.intradayPos * 100)}%
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    step={1}
                    value={Math.round(form.intradayPos * 100)}
                    onChange={(e) =>
                      setForm((prev) => ({ ...prev, intradayPos: Number(e.target.value) / 100 }))
                    }
                    className="mt-2 w-full accent-slate-700"
                  />
                </label>

                <label className="block rounded-xl border border-gray-100 bg-gray-50/60 p-3">
                  <div className="flex justify-between text-xs text-gray-600">
                    <span>距 MA20 偏离（阈值 +8%）</span>
                    <span className="font-mono font-semibold">
                      {form.ma20DevPct >= 0 ? "+" : ""}
                      {form.ma20DevPct.toFixed(1)}%
                    </span>
                  </div>
                  <input
                    type="range"
                    min={-15}
                    max={20}
                    step={0.5}
                    value={form.ma20DevPct}
                    onChange={(e) =>
                      setForm((prev) => ({ ...prev, ma20DevPct: Number(e.target.value) }))
                    }
                    className="mt-2 w-full accent-slate-700"
                  />
                </label>

                <label className="block rounded-xl border border-gray-100 bg-gray-50/60 p-3">
                  <div className="flex justify-between text-xs text-gray-600">
                    <span>当日累计交易笔数（阈值 2）</span>
                    <span className="font-mono font-semibold">{form.todayTradeCount} 笔</span>
                  </div>
                  <input
                    type="range"
                    min={1}
                    max={6}
                    step={1}
                    value={form.todayTradeCount}
                    onChange={(e) =>
                      setForm((prev) => ({ ...prev, todayTradeCount: Number(e.target.value) }))
                    }
                    className="mt-2 w-full accent-slate-700"
                  />
                </label>
              </div>

              <label className="mt-4 block">
                <span className="text-xs font-medium text-gray-600">
                  下单理由（少于 8 字触发 `no_reason`）
                </span>
                <input
                  type="text"
                  value={form.reason}
                  onChange={(e) => setForm((prev) => ({ ...prev, reason: e.target.value }))}
                  className="mt-1.5 w-full rounded-xl border border-gray-200 px-3 py-2 text-sm outline-none focus:border-blue-400 focus:ring-2 focus:ring-blue-100"
                />
              </label>
            </section>

            {/* 实时评分与逐条证据 */}
            <section className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
              <div className="flex items-start justify-between gap-4 border-b border-gray-100 pb-4">
                <div>
                  <div className="text-xs text-gray-500">
                    {form.name}（{form.code}） · {form.side === "buy" ? "拟买入" : "拟卖出"}{" "}
                    {form.qty} 股 @ {form.price.toFixed(2)} 元
                  </div>
                  <div className="mt-2 flex items-baseline gap-3">
                    <span className={`text-4xl font-bold tracking-tight ${verdictUi.score}`}>
                      {evaluation.score}
                    </span>
                    <span className="text-sm text-gray-400">/ 100</span>
                    <span
                      className={`rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ${verdictUi.badge}`}
                    >
                      {verdictUi.label}
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs text-gray-500">
                    原始扣分 -{evaluation.rawPenalty} · 按类别预算封顶后扣分 -{evaluation.cappedPenalty}
                  </p>
                </div>
                <div className="text-right font-mono text-[11px] text-gray-400">
                  <div>ruleset {evaluation.rulesetVersion}</div>
                  <div className="mt-0.5 truncate max-w-[140px]">{evaluation.policyHash}</div>
                </div>
              </div>

              <div className="mt-4">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-gray-400">
                  命中规则证据（{evaluation.hits.length} 条）
                </h4>
                {evaluation.hits.length === 0 ? (
                  <div className="mt-2 rounded-xl border border-emerald-100 bg-emerald-50/70 px-4 py-4 text-sm text-emerald-700">
                    全部 10 条纪律规则均通过，未触发任何扣分项。
                  </div>
                ) : (
                  <ul className="mt-2 space-y-2.5">
                    {evaluation.hits.map((h) => (
                      <li
                        key={h.rule}
                        className="rounded-xl border border-gray-100 bg-gray-50/80 p-3 text-xs"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="font-mono font-semibold text-gray-900">{h.rule}</span>
                            <span className="text-gray-500">{h.label}</span>
                          </div>
                          <span className="rounded-md bg-red-50 px-2 py-0.5 font-mono font-semibold text-red-600">
                            -{h.penalty}
                          </span>
                        </div>
                        <div className="mt-1.5 flex flex-wrap gap-3 text-[11px] text-gray-600">
                          <span>
                            实测：<strong className="font-mono text-gray-900">{h.actual}</strong>
                          </span>
                          <span>
                            阈值：<strong className="font-mono text-gray-900">{h.limit}</strong>
                          </span>
                        </div>
                        <p className="mt-1 text-gray-600">{h.detail}</p>
                        <p className="mt-1 text-blue-700">建议：{h.advice}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              {evaluation.nearMisses.length > 0 && (
                <div className="mt-4">
                  <h4 className="text-xs font-semibold uppercase tracking-wider text-gray-400">
                    擦边预警（Near-Miss）
                  </h4>
                  <div className="mt-2 space-y-2">
                    {evaluation.nearMisses.map((nm) => (
                      <div
                        key={nm.rule}
                        className="rounded-xl border border-amber-100 bg-amber-50/60 px-3 py-2 text-xs"
                      >
                        <div className="flex items-center justify-between">
                          <span className="font-medium text-amber-900">
                            {nm.label}（{nm.actual} / 阈值 {nm.limit}）
                          </span>
                          <span className="font-mono text-amber-700">
                            接近度 {Math.round(nm.proximity * 100)}%
                          </span>
                        </div>
                        <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-amber-100">
                          <div
                            className="h-full rounded-full bg-amber-500"
                            style={{ width: `${Math.round(nm.proximity * 100)}%` }}
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </section>
          </div>
        )}

        {/* ===================== TAB 2: 交割单体检与复盘卡 ===================== */}
        {tab === "checkup" && (
          <div className="space-y-6">
            {/* 体检总览卡片 */}
            <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
              <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
                <div className="text-xs text-gray-500">示例交割单笔数</div>
                <div className="mt-1 text-2xl font-bold text-gray-900">{checkupStats.total} 笔</div>
                <div className="mt-1 text-[11px] text-gray-400">2026-11-20 ~ 2026-12-07 真实日 K</div>
              </div>
              <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
                <div className="text-xs text-gray-500">平均纪律分</div>
                <div className="mt-1 text-2xl font-bold text-blue-600">{checkupStats.avgScore}</div>
                <div className="mt-1 text-[11px] text-gray-400">
                  合规 {checkupStats.compliedCount} / 违规及警示 {checkupStats.violatedCount}
                </div>
              </div>
              <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
                <div className="text-xs text-gray-500">合规组 T+5 均值</div>
                <div className="mt-1 text-2xl font-bold text-emerald-600">
                  +{checkupStats.compliedT5.toFixed(2)}%
                </div>
                <div className="mt-1 text-[11px] text-gray-400">
                  5日最大回撤 {checkupStats.compliedDd5.toFixed(2)}%
                </div>
              </div>
              <div className="rounded-2xl bg-white p-4 shadow-sm ring-1 ring-gray-100">
                <div className="text-xs text-gray-500">违纪组 T+5 均值</div>
                <div className="mt-1 text-2xl font-bold text-red-600">
                  {checkupStats.violatedT5.toFixed(2)}%
                </div>
                <div className="mt-1 text-[11px] text-gray-400">
                  5日最大回撤 {checkupStats.violatedDd5.toFixed(2)}%（仅描述对照，非因果）
                </div>
              </div>
            </div>

            <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,0.95fr)]">
              {/* 流水列表 */}
              <section className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-gray-900">
                    点击任意一笔查看可验证复盘卡与审计链证明
                  </h3>
                  <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-medium text-emerald-700">
                    整链 SHA-256 校验通过（9/9）
                  </span>
                </div>

                <div className="mt-3 overflow-x-auto rounded-xl ring-1 ring-gray-100">
                  <table className="w-full min-w-[540px] text-left text-xs">
                    <thead className="bg-gray-50 text-gray-500">
                      <tr>
                        <th className="px-3 py-2 font-normal">时间</th>
                        <th className="px-3 py-2 font-normal">标的</th>
                        <th className="px-3 py-2 font-normal">方向</th>
                        <th className="px-3 py-2 text-right font-normal">成交价</th>
                        <th className="px-3 py-2 text-right font-normal">分数</th>
                        <th className="px-3 py-2 font-normal">命中规则</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-100">
                      {DEMO_CHECKUP_TRADES.map((t) => {
                        const active = selectedTrade.id === t.id;
                        const st = VERDICT_STYLE[t.verdict];
                        return (
                          <tr
                            key={t.id}
                            onClick={() => setSelectedTrade(t)}
                            className={`cursor-pointer transition-colors ${
                              active ? "bg-blue-50/70" : "hover:bg-gray-50"
                            }`}
                          >
                            <td className="px-3 py-2.5 font-mono text-[11px] text-gray-500">{t.ts}</td>
                            <td className="px-3 py-2.5 font-medium text-gray-900">
                              {t.name} <span className="text-gray-400">{t.code}</span>
                            </td>
                            <td className="px-3 py-2.5">
                              <span
                                className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${
                                  t.side === "buy"
                                    ? "bg-red-50 text-red-600"
                                    : "bg-emerald-50 text-emerald-700"
                                }`}
                              >
                                {t.side === "buy" ? "买入" : "卖出"}
                              </span>
                            </td>
                            <td className="px-3 py-2.5 text-right font-mono">{t.price.toFixed(2)}</td>
                            <td className={`px-3 py-2.5 text-right font-mono font-bold ${st.score}`}>
                              {t.score}
                            </td>
                            <td className="px-3 py-2.5 text-[11px] text-gray-600">
                              {t.hits.length
                                ? t.hits.map((h) => RULE_NAME[h] ?? h).join("、")
                                : "全部通过"}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                {/* 高频踩坑规则 */}
                <div className="mt-4 flex flex-wrap items-center gap-2 text-xs">
                  <span className="text-gray-400">最常触发规则：</span>
                  {checkupStats.topRules.map(([rule, count]) => (
                    <span
                      key={rule}
                      className="rounded-full bg-red-50 px-2.5 py-0.5 text-[11px] font-medium text-red-700"
                    >
                      {RULE_NAME[rule] ?? rule} ×{count}
                    </span>
                  ))}
                </div>
              </section>

              {/* 可验证复盘卡 */}
              <section className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-gray-900">
                    可验证复盘卡 #{selectedTrade.id}
                  </h3>
                  <button
                    type="button"
                    onClick={() => void copyReviewCard()}
                    className="rounded-lg border border-gray-200 px-3 py-1 text-xs font-medium text-gray-700 hover:bg-gray-50"
                  >
                    {copiedCard ? "已复制 Markdown ✓" : "复制 Markdown"}
                  </button>
                </div>

                <div className="mt-3 rounded-xl border border-gray-200 bg-gray-50/70 p-4 text-xs">
                  <div className="flex items-baseline justify-between">
                    <div className="font-semibold text-gray-900">
                      {selectedTrade.name}（{selectedTrade.code}）
                    </div>
                    <span
                      className={`font-mono text-lg font-bold ${VERDICT_STYLE[selectedTrade.verdict].score}`}
                    >
                      {selectedTrade.score} / 100
                    </span>
                  </div>
                  <p className="mt-1 text-gray-500">
                    {selectedTrade.ts} · {selectedTrade.side === "buy" ? "买入" : "卖出"}{" "}
                    {selectedTrade.qty} 股 @ {selectedTrade.price.toFixed(2)} 元
                  </p>
                  <p className="mt-2 rounded-lg bg-white px-3 py-2 text-gray-700 ring-1 ring-gray-100">
                    理由：{selectedTrade.reason}
                  </p>
                  <div className="mt-3 grid grid-cols-3 gap-2 text-center">
                    <div className="rounded-lg bg-white p-2 ring-1 ring-gray-100">
                      <div className="text-[10px] text-gray-400">T+5 收益</div>
                      <div className="mt-0.5 font-mono font-semibold">
                        {selectedTrade.retT5 >= 0 ? "+" : ""}
                        {selectedTrade.retT5.toFixed(1)}%
                      </div>
                    </div>
                    <div className="rounded-lg bg-white p-2 ring-1 ring-gray-100">
                      <div className="text-[10px] text-gray-400">T+20 收益</div>
                      <div className="mt-0.5 font-mono font-semibold">
                        {selectedTrade.retT20 >= 0 ? "+" : ""}
                        {selectedTrade.retT20.toFixed(1)}%
                      </div>
                    </div>
                    <div className="rounded-lg bg-white p-2 ring-1 ring-gray-100">
                      <div className="text-[10px] text-gray-400">5日最大回撤</div>
                      <div className="mt-0.5 font-mono font-semibold">
                        {selectedTrade.maxDd5.toFixed(1)}%
                      </div>
                    </div>
                  </div>

                  {/* 审计链块 */}
                  <div className="mt-3 space-y-1 rounded-lg bg-slate-900 p-3 font-mono text-[11px] text-slate-200">
                    <div className="flex justify-between text-emerald-300">
                      <span>SHA-256 AUDIT CHAIN</span>
                      <span>VERIFIED ✓</span>
                    </div>
                    <div>seq: #{selectedTrade.chainSeq}</div>
                    <div>prev: {selectedTrade.prevHash}</div>
                    <div>hash: {selectedTrade.recordHash}</div>
                    <div className="text-slate-400">
                      policy: v1.0 · sha256:8f3c2d91...d7e8
                    </div>
                  </div>
                </div>
              </section>
            </div>
          </div>
        )}

        {/* ===================== TAB 3: Agent 编排与请求轨迹 ===================== */}
        {tab === "traces" && (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-2">
              {DEMO_TRACE_SCENARIOS.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => setScenarioId(s.id)}
                  className={`rounded-xl border px-3.5 py-2 text-xs font-medium transition-colors ${
                    activeScenario.id === s.id
                      ? "border-blue-500 bg-blue-50 text-blue-700"
                      : "border-gray-200 bg-white text-gray-600 hover:bg-gray-50"
                  }`}
                >
                  <span className="mr-1.5 rounded bg-white/80 px-1.5 py-0.5 text-[10px] text-gray-500">
                    {s.badge}
                  </span>
                  {s.title}
                </button>
              ))}
            </div>

            <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
              <section className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                <div className="text-xs font-medium text-blue-600">{activeScenario.badge}</div>
                <h3 className="mt-1 text-base font-semibold text-gray-900">
                  {activeScenario.title}
                </h3>
                <p className="mt-2 rounded-xl bg-gray-50 p-3 text-xs leading-relaxed text-gray-600">
                  {activeScenario.architectureNote}
                </p>

                <h4 className="mt-4 text-xs font-semibold uppercase tracking-wider text-gray-400">
                  请求步骤时间线（与 `/usage` 观测台同口径）
                </h4>
                <ol className="mt-2 space-y-2.5">
                  {activeScenario.steps.map((step, idx) => (
                    <li
                      key={step.name}
                      className="rounded-xl border border-gray-100 bg-gray-50/70 p-3 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <span className="flex size-5 items-center justify-center rounded-full bg-slate-900 font-mono text-[10px] text-white">
                            {idx + 1}
                          </span>
                          <span className="font-semibold text-gray-900">{step.name}</span>
                        </div>
                        <span className="font-mono text-[11px] text-gray-500">
                          {step.latencyMs} ms
                        </span>
                      </div>
                      <p className="mt-1.5 pl-7 text-gray-600">{step.summary}</p>
                    </li>
                  ))}
                </ol>

                <div className="mt-4 flex flex-wrap gap-3 border-t border-gray-100 pt-3 font-mono text-[11px] text-gray-500">
                  <span>route: {activeScenario.metrics.route}</span>
                  <span>tokens: {activeScenario.metrics.totalTokens}</span>
                  <span>TTFT: {activeScenario.metrics.ttftMs}ms</span>
                  <span>total: {activeScenario.metrics.totalMs}ms</span>
                </div>
              </section>

              <section className="rounded-2xl bg-white p-5 shadow-sm ring-1 ring-gray-100">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-gray-400">
                  对话回放（零外部模型消耗）
                </h4>
                <div className="mt-3 flex justify-end">
                  <div className="max-w-[85%] rounded-2xl rounded-tr-sm bg-blue-500 px-4 py-2.5 text-sm text-white">
                    {activeScenario.question}
                  </div>
                </div>
                <div className="mt-3 rounded-2xl rounded-tl-sm border border-gray-100 bg-gray-50 p-4 text-sm leading-relaxed text-gray-800 whitespace-pre-wrap">
                  {activeScenario.answer}
                </div>
                <p className="mt-3 text-[11px] text-gray-400">
                  完整本地部署支持任意 OpenAI 兼容模型（DeepSeek / DashScope / OpenAI），通过{" "}
                  <code className="rounded bg-gray-100 px-1 py-0.5">docker compose up --build</code>{" "}
                  一键运行。
                </p>
              </section>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
