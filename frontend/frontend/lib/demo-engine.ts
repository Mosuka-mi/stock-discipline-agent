/**
 * 纯前端确定性演示引擎：与独立开源库 `trade-discipline` v1 规则口径一致。
 *
 * 用途：为 `/demo` 免密游客沙盒提供零延迟、零 LLM 成本的反事实推演与样例交割单体验；
 * 真正入库、行情快照拉取与 SHA-256 持久化审计链仍由后端 FastAPI + MCP `trade-discipline` 执行。
 */

export type DemoSide = "buy" | "sell";
export type DemoSeverity = "violation" | "warn" | "note";
export type DemoVerdict = "ok" | "risky" | "violation";

export interface DemoPreflightInput {
  code: string;
  name: string;
  side: DemoSide;
  price: number;
  qty: number;
  positionPctAfter: number;
  reason: string;
  dayChangePct: number;
  intradayPos: number; // 0 ~ 1
  ma20DevPct: number;
  ma250DevPct: number;
  todayTradeCount: number;
  holdDays?: number | null;
  pnlPct?: number | null;
  revengeGapHours?: number | null;
}

export interface DemoRuleHit {
  rule: string;
  label: string;
  category: "chase" | "position" | "exit" | "behavior" | "record";
  severity: DemoSeverity;
  penalty: number;
  actual: string;
  limit: string;
  detail: string;
  advice: string;
}

export interface DemoNearMiss {
  rule: string;
  label: string;
  actual: string;
  limit: string;
  proximity: number; // 0 ~ 1
}

export interface DemoEvaluation {
  score: number;
  rawPenalty: number;
  cappedPenalty: number;
  verdict: DemoVerdict;
  hits: DemoRuleHit[];
  nearMisses: DemoNearMiss[];
  policyHash: string;
  rulesetVersion: string;
}

const CATEGORY_BUDGET: Record<DemoRuleHit["category"], number> = {
  chase: 30,
  position: 25,
  exit: 25,
  behavior: 25,
  record: 5,
};

export const DEMO_POLICY_HASH = "sha256:8f3c2d91a4e7b5c0d1e2f3a4b5c6d7e8";
export const DEMO_RULESET_VERSION = "v1.0";

function clamp01(value: number): number {
  return Math.max(0, Math.min(1, value));
}

/** 纯函数评分：同一份输入永远同一份分数与逐条证据。 */
export function evaluateDemoTrade(input: DemoPreflightInput): DemoEvaluation {
  const hits: DemoRuleHit[] = [];
  const nearMisses: DemoNearMiss[] = [];

  if (input.side === "buy") {
    if (input.dayChangePct > 5) {
      hits.push({
        rule: "chase_day_surge",
        label: "追当日暴涨",
        category: "chase",
        severity: "violation",
        penalty: 10,
        actual: `+${input.dayChangePct.toFixed(1)}%`,
        limit: "≤ 5.0%",
        detail: `当日涨幅 +${input.dayChangePct.toFixed(1)}%，高于 5.0% 阈值`,
        advice: "当日涨幅过大时，把买入推迟到次日开盘后重新判断",
      });
    } else if (input.dayChangePct >= 3.5) {
      nearMisses.push({
        rule: "chase_day_surge",
        label: "追当日暴涨",
        actual: `+${input.dayChangePct.toFixed(1)}%`,
        limit: "5.0%",
        proximity: clamp01(input.dayChangePct / 5),
      });
    }

    if (input.intradayPos > 0.9) {
      hits.push({
        rule: "chase_top",
        label: "买在日内高位",
        category: "chase",
        severity: "warn",
        penalty: 15,
        actual: `${Math.round(input.intradayPos * 100)}%`,
        limit: "≤ 90%",
        detail: `成交价位于当日振幅 ${Math.round(input.intradayPos * 100)}% 位置`,
        advice: "追高时把委托价下移到分时均价（VWAP）附近，避免尾盘扫最高价",
      });
    } else if (input.intradayPos >= 0.78) {
      nearMisses.push({
        rule: "chase_top",
        label: "买在日内高位",
        actual: `${Math.round(input.intradayPos * 100)}%`,
        limit: "90%",
        proximity: clamp01(input.intradayPos / 0.9),
      });
    }

    if (input.ma20DevPct > 8) {
      hits.push({
        rule: "far_above_ma20",
        label: "远离 20 日线",
        category: "chase",
        severity: "violation",
        penalty: 10,
        actual: `+${input.ma20DevPct.toFixed(1)}%`,
        limit: "≤ 8.0%",
        detail: `距 MA20 偏离 +${input.ma20DevPct.toFixed(1)}%，高于 8.0% 阈值`,
        advice: "远离 20 日线时改用回踩分批建仓，不要在偏离最大时一次买满",
      });
    } else if (input.ma20DevPct >= 6) {
      nearMisses.push({
        rule: "far_above_ma20",
        label: "远离 20 日线",
        actual: `+${input.ma20DevPct.toFixed(1)}%`,
        limit: "8.0%",
        proximity: clamp01(input.ma20DevPct / 8),
      });
    }

    if (input.ma250DevPct > 30) {
      hits.push({
        rule: "far_above_year_line",
        label: "远离年线",
        category: "chase",
        severity: "warn",
        penalty: 10,
        actual: `+${input.ma250DevPct.toFixed(1)}%`,
        limit: "≤ 30.0%",
        detail: `距年线（MA250）偏离 +${input.ma250DevPct.toFixed(1)}%，高于 30.0% 阈值`,
        advice: "长期高位区域缩减单次建仓比例，预留回撤安全垫",
      });
    }
  } else {
    const holdDays = input.holdDays ?? null;
    const pnlPct = input.pnlPct ?? null;
    if (input.dayChangePct < -4 && holdDays !== null && holdDays < 3) {
      hits.push({
        rule: "panic_sell",
        label: "恐慌卖出",
        category: "exit",
        severity: "violation",
        penalty: 20,
        actual: `跌幅 ${input.dayChangePct.toFixed(1)}% / 持有 ${holdDays} 天`,
        limit: "跌幅 ≤ 4% 或持有 ≥ 3 天",
        detail: `当日大跌 ${input.dayChangePct.toFixed(1)}% 且仅持有 ${holdDays} 天即割肉`,
        advice: "按预设止损位执行而非情绪化市价抛售",
      });
    }
    if (pnlPct !== null && pnlPct < -8 && holdDays !== null && holdDays > 5) {
      hits.push({
        rule: "late_stop_loss",
        label: "拖延止损",
        category: "exit",
        severity: "violation",
        penalty: 20,
        actual: `亏损 ${pnlPct.toFixed(1)}% / 持有 ${holdDays} 天`,
        limit: "亏损 ≤ 8% 或 ≤ 5 天果断止损",
        detail: `亏损已达 ${pnlPct.toFixed(1)}% 且拖延至第 ${holdDays} 天才离场`,
        advice: "建仓同时挂条件止损单，避免小亏拖成深套",
      });
    }
  }

  if (input.positionPctAfter > 20) {
    hits.push({
      rule: "over_position",
      label: "单票超仓",
      category: "position",
      severity: "violation",
      penalty: 25,
      actual: `${input.positionPctAfter.toFixed(0)}%`,
      limit: "≤ 20%",
      detail: `成交后单票仓位 ${input.positionPctAfter.toFixed(0)}%，超过 20% 上限`,
      advice: "将本次仓位下调至 20% 以内，避免单一标的波动主导整账户回撤",
    });
  } else if (input.positionPctAfter >= 16) {
    nearMisses.push({
      rule: "over_position",
      label: "单票超仓",
      actual: `${input.positionPctAfter.toFixed(0)}%`,
      limit: "20%",
      proximity: clamp01(input.positionPctAfter / 20),
    });
  }

  if (input.revengeGapHours !== null && input.revengeGapHours !== undefined) {
    const limitHours = input.side === "buy" ? 24 : 2;
    if (input.revengeGapHours < limitHours) {
      hits.push({
        rule: "revenge_trade",
        label: "反手交易",
        category: "behavior",
        severity: "violation",
        penalty: 25,
        actual: `${input.revengeGapHours.toFixed(1)}h`,
        limit: `≥ ${limitHours}h 冷静期`,
        detail: `与上笔反向成交仅间隔 ${input.revengeGapHours.toFixed(1)} 小时，处于情绪冷静期内`,
        advice: "强制设置反向操作冷却期，避免“卖飞追回”或“买完后悔秒割”",
      });
    }
  }

  if (input.todayTradeCount > 2) {
    hits.push({
      rule: "overtrade",
      label: "过度交易",
      category: "behavior",
      severity: "warn",
      penalty: 10,
      actual: `${input.todayTradeCount} 笔`,
      limit: "≤ 2 笔/日",
      detail: `当日累计第 ${input.todayTradeCount} 笔交易，超过每日 2 笔上限`,
      advice: "收紧日内交易频率，把精力留在计划内高赔率机会",
    });
  }

  const trimmedReason = input.reason.trim();
  if (trimmedReason.length < 8) {
    hits.push({
      rule: "no_reason",
      label: "无理由 / 理由过短",
      category: "record",
      severity: "note",
      penalty: 5,
      actual: `${trimmedReason.length} 字`,
      limit: "≥ 8 字",
      detail: trimmedReason.length === 0 ? "下单理由为空" : `下单理由仅 ${trimmedReason.length} 字，不足 8 字`,
      advice: "下单前写清买入逻辑与失效止损位，方便事后复盘核对",
    });
  }

  const rawPenalty = hits.reduce((sum, h) => sum + h.penalty, 0);
  const byCategory: Record<string, number> = {};
  for (const h of hits) {
    byCategory[h.category] = (byCategory[h.category] ?? 0) + h.penalty;
  }
  const cappedPenalty = Object.entries(byCategory).reduce(
    (sum, [cat, p]) => sum + Math.min(p, CATEGORY_BUDGET[cat as DemoRuleHit["category"]]),
    0,
  );
  const score = Math.max(0, 100 - cappedPenalty);
  const hasViolation = hits.some((h) => h.severity === "violation");

  let verdict: DemoVerdict;
  if (score >= 85 && !hasViolation) {
    verdict = "ok";
  } else if (score >= 60) {
    verdict = "risky";
  } else {
    verdict = "violation";
  }

  return {
    score,
    rawPenalty,
    cappedPenalty,
    verdict,
    hits,
    nearMisses: nearMisses.sort((a, b) => b.proximity - a.proximity),
    policyHash: DEMO_POLICY_HASH,
    rulesetVersion: DEMO_RULESET_VERSION,
  };
}

export interface DemoPreset {
  id: string;
  label: string;
  tag: string;
  input: DemoPreflightInput;
}

export const DEMO_PREFLIGHT_PRESETS: DemoPreset[] = [
  {
    id: "chase-overweight",
    label: "贵州茅台 · 追高重仓",
    tag: "违规样例",
    input: {
      code: "600519",
      name: "贵州茅台",
      side: "buy",
      price: 1531.5,
      qty: 200,
      positionPctAfter: 30,
      reason: "看着要突破了赶紧追进去",
      dayChangePct: 5.8,
      intradayPos: 0.95,
      ma20DevPct: 9.2,
      ma250DevPct: 12.4,
      todayTradeCount: 2,
    },
  },
  {
    id: "disciplined-pullback",
    label: "招商银行 · 回踩低吸",
    tag: "合规样例",
    input: {
      code: "600036",
      name: "招商银行",
      side: "buy",
      price: 42.5,
      qty: 300,
      positionPctAfter: 14,
      reason: "高股息底仓回踩 20 日线分批低吸，跌破前低 40.8 止损",
      dayChangePct: 1.1,
      intradayPos: 0.32,
      ma20DevPct: 1.8,
      ma250DevPct: 6.5,
      todayTradeCount: 1,
    },
  },
  {
    id: "revenge-buyback",
    label: "平安银行 · 卖飞追回",
    tag: "反手样例",
    input: {
      code: "000001",
      name: "平安银行",
      side: "buy",
      price: 12.2,
      qty: 500,
      positionPctAfter: 18,
      reason: "卖飞了赶紧买回来",
      dayChangePct: 2.3,
      intradayPos: 0.68,
      ma20DevPct: 4.1,
      ma250DevPct: 5.2,
      todayTradeCount: 2,
      revengeGapHours: 0.8,
    },
  },
  {
    id: "late-stop-loss",
    label: "比亚迪 · 拖延止损",
    tag: "卖出样例",
    input: {
      code: "002594",
      name: "比亚迪",
      side: "sell",
      price: 73.5,
      qty: 200,
      positionPctAfter: 0,
      reason: "跌破止损线拖了一周才下决心割肉离场",
      dayChangePct: -2.4,
      intradayPos: 0.12,
      ma20DevPct: -6.2,
      ma250DevPct: -3.1,
      todayTradeCount: 1,
      holdDays: 7,
      pnlPct: -8.1,
    },
  },
];

export interface DemoTradeRow {
  id: number;
  ts: string;
  code: string;
  name: string;
  side: DemoSide;
  price: number;
  qty: number;
  reason: string;
  score: number;
  verdict: DemoVerdict;
  hits: string[];
  retT5: number;
  retT20: number;
  maxDd5: number;
  chainSeq: number;
  recordHash: string;
  prevHash: string;
}

export const DEMO_CHECKUP_TRADES: DemoTradeRow[] = [
  {
    id: 101, ts: "2026-11-20 09:45", code: "000001", name: "平安银行", side: "buy",
    price: 12.02, qty: 1000, reason: "回踩均线支撑分批建仓，止损设在前低11.50",
    score: 100, verdict: "ok", hits: [], retT5: 2.4, retT20: 4.1, maxDd5: -1.1,
    chainSeq: 1, prevHash: "00000000...genesis", recordHash: "9a4e1c7b...f218",
  },
  {
    id: 102, ts: "2026-11-20 10:30", code: "600036", name: "招商银行", side: "buy",
    price: 43.10, qty: 300, reason: "高股息底仓按计划低吸，严格控制单票仓位",
    score: 100, verdict: "ok", hits: [], retT5: 1.6, retT20: 3.2, maxDd5: -0.9,
    chainSeq: 2, prevHash: "9a4e1c7b...f218", recordHash: "3d8b2f0e...c441",
  },
  {
    id: 103, ts: "2026-11-20 14:40", code: "600519", name: "贵州茅台", side: "buy",
    price: 1486.00, qty: 100, reason: "尾盘拉升怕踏空追进",
    score: 60, verdict: "risky", hits: ["chase_top", "over_position"], retT5: -1.8, retT20: -0.6, maxDd5: -3.2,
    chainSeq: 3, prevHash: "3d8b2f0e...c441", recordHash: "7c1f9a2d...b903",
  },
  {
    id: 104, ts: "2026-11-20 14:52", code: "002594", name: "比亚迪", side: "buy",
    price: 79.90, qty: 200, reason: "（空）",
    score: 70, verdict: "risky", hits: ["chase_top", "overtrade", "no_reason"], retT5: -6.4, retT20: -8.1, maxDd5: -7.5,
    chainSeq: 4, prevHash: "7c1f9a2d...b903", recordHash: "5e2a4b8c...e117",
  },
  {
    id: 105, ts: "2026-11-27 09:50", code: "000001", name: "平安银行", side: "sell",
    price: 12.35, qty: 500, reason: "反弹至前高压力位按计划减半仓兑现利润",
    score: 100, verdict: "ok", hits: [], retT5: 0.8, retT20: 1.5, maxDd5: -0.7,
    chainSeq: 5, prevHash: "5e2a4b8c...e117", recordHash: "1b6d8e3f...a502",
  },
  {
    id: 106, ts: "2026-11-27 10:40", code: "000001", name: "平安银行", side: "buy",
    price: 12.20, qty: 500, reason: "卖飞了赶紧买回来",
    score: 75, verdict: "risky", hits: ["revenge_trade"], retT5: -1.4, retT20: -2.2, maxDd5: -2.8,
    chainSeq: 6, prevHash: "1b6d8e3f...a502", recordHash: "c49f2a71...d389",
  },
  {
    id: 107, ts: "2026-11-27 13:30", code: "002594", name: "比亚迪", side: "sell",
    price: 73.50, qty: 200, reason: "跌破止损线拖了几天才下决心割肉离场",
    score: 80, verdict: "risky", hits: ["late_stop_loss"], retT5: -2.1, retT20: -3.5, maxDd5: -4.1,
    chainSeq: 7, prevHash: "c49f2a71...d389", recordHash: "8f0e6c5a...914d",
  },
  {
    id: 108, ts: "2026-11-27 14:15", code: "600036", name: "招商银行", side: "buy",
    price: 42.50, qty: 200, reason: "按周计划逢回调小幅加仓，仓位保持在阈值内",
    score: 100, verdict: "ok", hits: [], retT5: 1.9, retT20: 3.6, maxDd5: -0.8,
    chainSeq: 8, prevHash: "8f0e6c5a...914d", recordHash: "2a7c4d1b...6f20",
  },
  {
    id: 109, ts: "2026-12-07 14:50", code: "600519", name: "贵州茅台", side: "buy",
    price: 1531.50, qty: 100, reason: "看着要突破了临时决定加一笔",
    score: 55, verdict: "violation", hits: ["chase_top", "over_position", "chase_day_surge"], retT5: -2.9, retT20: -4.0, maxDd5: -4.4,
    chainSeq: 9, prevHash: "2a7c4d1b...6f20", recordHash: "e6d1b904...7c8a",
  },
];

export interface DemoTraceScenario {
  id: string;
  title: string;
  badge: string;
  question: string;
  architectureNote: string;
  steps: {
    phase: string;
    name: string;
    latencyMs: number;
    status: "success" | "pending_confirm" | "verified";
    summary: string;
  }[];
  answer: string;
  metrics: { totalTokens: number; ttftMs: number; totalMs: number; route: string };
}

export const DEMO_TRACE_SCENARIOS: DemoTraceScenario[] = [
  {
    id: "parallel-research",
    title: "多标的并行研究（LangGraph Send 扇出）",
    badge: "LangGraph Subgraph",
    question: "帮我对比一下贵州茅台、五粮液、宁德时代近期的机构研报观点与公告要点",
    architectureNote:
      "主 Agent 仅发起一次 `research_stocks` 调用；底层由 LangGraph `StateGraph + Send` 扇出 3 个独立子任务并行执行 pgvector + pg_trgm 混合检索，单只失败隔离，只回传紧凑结构化证据，避免长文污染主上下文。",
    steps: [
      { phase: "phase-1", name: "LLM 工具决策 (stream=False)", latencyMs: 1180, status: "success", summary: "选择 research_stocks(codes=['600519','000858','300750'], top_k=3)" },
      { phase: "subgraph", name: "Send 扇出 ×3 并行混合检索", latencyMs: 245, status: "success", summary: "600519 (212ms, 3 chunks) ∥ 000858 (198ms, 3 chunks) ∥ 300750 (245ms, 2 chunks)" },
      { phase: "phase-2", name: "LLM 流式作答 (tool_choice='none')", latencyMs: 2140, status: "success", summary: "禁止二次调工具，基于来源片段输出横向对比表与原文链接" },
    ],
    answer:
      "已并行检索 3 只标的的本地研报库（pgvector + pg_trgm RRF 融合）：\n\n" +
      "- **贵州茅台（600519）**：机构关注直营渠道占比提升与现金分红回报率，2026Q3 合同负债保持稳健。\n" +
      "- **五粮液（000858）**：研报重点跟踪批价企稳与渠道库存去化节奏，估值处于近五年中低分位。\n" +
      "- **宁德时代（300750）**：储能出货增速与海外产能爬坡为主要看点，毛利率环比维持韧性。\n\n" +
      "注：以上为客观研报观点汇总，不构成买卖建议。",
    metrics: { totalTokens: 3420, ttftMs: 1620, totalMs: 3565, route: "agent + langgraph_send" },
  },
  {
    id: "write-safety",
    title: "写操作状态机拦截 + MCP 确定性评分",
    badge: "Write Safety + MCP",
    question: "我刚在 1531.50 元买了 100 股贵州茅台，看着要突破了临时追进的，帮我记一下",
    architectureNote:
      "所有写操作（`record_trade` / `remember` / `forget_memory`）绝不允许模型直接落库：工具调用被拦截进入 `pending_actions` 表并生成预览卡片，只有用户点击「确认」后才在单一数据库事务内同步写入流水、持仓与 SHA-256 审计链。",
    steps: [
      { phase: "phase-1", name: "LLM 工具决策 (stream=False)", latencyMs: 920, status: "success", summary: "构造 record_trade(code='600519', side='buy', price=1531.5, qty=100)" },
      { phase: "guard", name: "写确认拦截器 (pending_actions)", latencyMs: 18, status: "pending_confirm", summary: "拦截直接落库，生成幂等确认单 #pa_4091 等待人工确认" },
      { phase: "mcp", name: "MCP check_trade_discipline 预评", latencyMs: 14, status: "verified", summary: "纯函数评分 55/100 (violation)：命中 chase_top(-15)、over_position(-25)" },
    ],
    answer:
      "已为你生成交易记录确认单（**尚未写入账本**，请核对后点击确认）：\n\n" +
      "- 标的：贵州茅台（600519） · 买入 100 股 @ 1531.50 元\n" +
      "- 纪律预评分：**55 / 100（violation）**\n" +
      "- 命中证据：`chase_top`（日内振幅 95% > 90%）、`over_position`（仓位超 20% 阈值）\n\n" +
      "确认后将在同一事务中更新持仓均价、冻结规则阈值快照并写入 SHA-256 审计链。",
    metrics: { totalTokens: 2180, ttftMs: 1090, totalMs: 1890, route: "agent + pending_action" },
  },
  {
    id: "fact-grounding",
    title: "公告事实抽取子 Agent + 确定性证据校验",
    badge: "Evidence Grounding",
    question: "盯盘刚抓到 3 篇公告，怎么保证不把幻觉数字塞进主对话？",
    architectureNote:
      "后台 `fact_extraction_agent` 用 LangGraph `Send` 按文档并行抽取（并发上限 3），与主 Agent 零共享上下文；每条候选事实必须通过代码级确定性校验（原文子串匹配 + 元/万元/亿元换算核对 + 期间核对 + 禁止投资建议），未通过直接丢弃。",
    steps: [
      { phase: "subgraph", name: "Send 扇出抽取 3 篇公告 (max_concurrency=3)", latencyMs: 2890, status: "success", summary: "产出 8 条候选结构化事实，按 content_hash 幂等记账" },
      { phase: "verify", name: "代码级确定性证据校验", latencyMs: 6, status: "verified", summary: "6 条通过（原文子串+单位换算一致）；拦截 2 条未在引用中出现期间/数字的候选" },
      { phase: "tool", name: "主 Agent 只读查询 get_stock_facts", latencyMs: 12, status: "success", summary: "按 code + 时间窗口返回紧凑事实 + 原文引用 + 公告直链" },
    ],
    answer:
      "本次盯盘共处理 3 篇公告，经确定性证据校验后入库 **6 条可核验事实**（拦截 2 条无原文支撑的候选）：\n\n" +
      "1. **回购进展**：累计回购金额 `12.35 亿元`（原文引用核验通过，单位换算一致）\n" +
      "2. **2026Q3 财报（单季）**：归母净利润同比 `+9.4%`（已区分单季与年初至今累计口径）\n\n" +
      "原始公告全文仍保留于 `documents` 表供随时复核，不污染用户级长期记忆 `memories`。",
    metrics: { totalTokens: 1940, ttftMs: 850, totalMs: 2910, route: "watch_extract + stock_facts" },
  },
];

/** 构建可复制的 Markdown 复盘卡（与后端 review_card.py 同口径结构）。 */
export function buildDemoReviewMarkdown(trade: DemoTradeRow): string {
  return [
    `# 交易纪律复盘卡 #${trade.id}`,
    "",
    `- **标的**：${trade.name}（${trade.code}）`,
    `- **方向 / 价格 / 数量**：${trade.side === "buy" ? "买入" : "卖出"} · ${trade.price.toFixed(2)} 元 × ${trade.qty} 股`,
    `- **成交时间**：${trade.ts}`,
    `- **纪律评分**：**${trade.score} / 100**（${trade.verdict}）`,
    `- **命中规则**：${trade.hits.length ? trade.hits.map((h) => `\`${h}\``).join("、") : "无（全部 10 条规则通过）"}`,
    `- **下单理由**：${trade.reason}`,
    `- **事后对照（描述性统计）**：T+5 ${trade.retT5 >= 0 ? "+" : ""}${trade.retT5.toFixed(1)}% ｜ T+20 ${trade.retT20 >= 0 ? "+" : ""}${trade.retT20.toFixed(1)}% ｜ 5日最大回撤 ${trade.maxDd5.toFixed(1)}%`,
    "",
    "## 可验证审计证明",
    `- **策略版本 / 哈希**：\`${DEMO_RULESET_VERSION}\` / \`${DEMO_POLICY_HASH}\``,
    `- **审计链序号**：#${trade.chainSeq}（整链校验：VERIFIED）`,
    `- **前序哈希**：\`${trade.prevHash}\``,
    `- **本笔哈希**：\`${trade.recordHash}\``,
  ].join("\n");
}
