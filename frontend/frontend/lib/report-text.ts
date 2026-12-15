// 报告里不直接展示 rule id / 股票代码：统一换成中文名。
// 旧报告里如果还残留 id，也在渲染前替换，避免重新生成才能看懂。

export type StockLabel = { code: string; name?: string | null };

function escapeRegExp(text: string) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

const FIELD_LABELS: [string, string][] = [
  ["by_day/by_stock", "按日/按股统计"],
  ["insufficient_sample=false", "样本量充足"],
  ["insufficient_sample=true", "样本不足"],
  ["comparable=false", "两组不可对照"],
  ["comparable=true", "两组可对照"],
  ["outcome.ok", "合规组"],
  ["outcome.bad", "不合规组"],
  ["compliance.violation", "硬性违规判定"],
  ["clean_rate_pct", "零命中率"],
  ["warn_only", "仅提示级"],
  ["violation_hits", "含硬性违规"],
  ["applied_penalty_total", "封顶后实际扣分"],
  ["raw_penalty_total", "原始扣分"],
  ["sell_side", "卖出侧"],
  ["policy_versions", "策略版本"],
  ["mixed_policy", "跨策略版本"],
  ["rule_coverage", "规则覆盖"],
  ["missing_rule_audit", "缺少规则留痕"],
  ["unmeasured_total", "未参与判定"],
  ["ret_t20", "T+20收益"],
  ["excess_t5", "超额T+5"],
  ["compliance", "合规统计"],
  ["top_rules", "高频规则"],
  ["by_day/by_stock", "按日/按股统计"],
  ["by_day", "按日统计"],
  ["by_stock", "按股统计"],
  ["verdict=ok", "判定=合规"],
  ["verdict=risky", "判定=有风险"],
  ["verdict=violation", "判定=硬性违规"],
  ["max_dd_5", "5日最大回撤"],
  ["ret_t5", "T+5收益"],
  ["pos_after", "操作后仓位"],
  ["hold_days", "持有天数"],
  ["day_change", "当日涨跌幅"],
  ["ma20_dev", "20日线偏离"],
  ["pnl_pct", "已实现盈亏"],
  ["pnl", "已实现盈亏"],
  ["flagged", "非合规"],
  ["pending", "待补 T+5"],
  ["hits", "命中"],
  ["score", "评分"],
  ["price", "价格"],
  ["qty", "数量"],
  ["reason", "理由"],
  ["verdict", "判定"],
];

export function humanizeReportText(
  text: string | null | undefined,
  labels: Record<string, string> = {},
  stocks: StockLabel[] = [],
): string {
  if (!text) return "";
  let out = text;

  for (const [field, label] of FIELD_LABELS) {
    out = out.split(field).join(label);
  }
  out = out
    .replace(/\bok\b/gi, "合规")
    .replace(/\brisky\b/gi, "有风险")
    .replace(/\bviolation\b/gi, "硬性违规")
    .replace(/\bwarn\b/gi, "提示级")
    .replace(/\bnote\b/gi, "提醒级")
    .replace(/\bbad\b/gi, "不合规")
    .replace(/\bgood\b/gi, "合规");

  for (const [rule, label] of Object.entries(labels)) {
    out = out.split(rule).join(label);
  }

  // 旧报告里常见「panic_sell卖出」：替换后会变成「恐慌卖出卖出」。
  // 只折叠我们自己的标签重复，不碰正文里正常的重复词。
  for (const label of Object.values(labels)) {
    out = out.split(label + label).join(label);
  }
  // 同词括号重复：合规(合规) → 合规
  out = out.split("合规(合规)").join("合规").split("合规（合规）").join("合规");
  out = out.split("有风险(有风险)").join("有风险").split("有风险（有风险）").join("有风险");
  out = out.split("风险(有风险)").join("有风险").split("风险（有风险）").join("有风险");
  out = out.split("硬性违规(硬性违规)").join("硬性违规").split("硬性违规（硬性违规）").join("硬性违规");
  out = out.split("违规(硬性违规)").join("硬性违规").split("违规（硬性违规）").join("硬性违规");
  out = out.split("待补数据待补 T+5").join("待补 T+5");
  out = out.split("已实现已实现盈亏").join("已实现盈亏");
  out = out.split("已实现 已实现盈亏").join("已实现盈亏");
  out = out.replace(/(提示级|提醒级)\s*级/g, "$1");
  out = out.split("合规组合规").join("合规组");
  out = out.split("违规组bad").join("不合规组");
  const suffixes = ["卖出", "买入", "买回", "止损", "超限", "过多", "缺失", "暴涨", "高点", "过大", "级"];
  for (const suffix of suffixes) {
    out = out.split(suffix + suffix).join(suffix);
  }

  for (const stock of stocks) {
    if (!stock.code || !stock.name) continue;
    const name = stock.name;
    // 模型两种写法都要处理：普冉股份688766 / 688766（普冉股份）
    const nameFirst = new RegExp(
      `${escapeRegExp(name)}\\s*[（(]?\\s*${escapeRegExp(stock.code)}\\s*[）)]?`,
      "g",
    );
    const codeFirst = new RegExp(
      `${escapeRegExp(stock.code)}\\s*[（(]?\\s*${escapeRegExp(name)}\\s*[）)]?`,
      "g",
    );
    out = out.replace(nameFirst, name);
    out = out.replace(codeFirst, name);
    out = out.split(stock.code).join(name);
  }
  return out;
}

// 纪律/收益这类长段：优先按 ①②③ 拆，其次按分号，最后按中文句号。
// 每一条仍然是一句完整的话，不按逗号切碎。
export function splitStatements(text: string | null | undefined): string[] {
  if (!text) return [];
  const trimmed = text.trim();
  if (!trimmed) return [];

  const markers = trimmed
    .split(/(?=[①②③④⑤⑥⑦⑧⑨⑩])/g)
    .map((s) => s.trim())
    .filter(Boolean);
  if (markers.length > 1) {
    if (/[：:]$/.test(markers[0]) && markers[0].length < 24) {
      markers[1] = markers[0] + markers[1];
      markers.shift();
    }
    return markers;
  }

  const SEMI = "@@SEMI@@";
  const protectedText = trimmed.replace(/（[^（）]*）/g, (part) =>
    part.replace(/[；;]/g, SEMI),
  );
  const semicolons = protectedText
    .split(/[；;]/g)
    .map((s) => s.split(SEMI).join("；").replace(/^[，,、\s]+|[，,、\s]+$/g, ""))
    .filter((s) => s.length >= 6);
  if (semicolons.length > 1) return semicolons;

  const periods = trimmed.split(/(?<=。)/g).map((s) => s.trim()).filter(Boolean);
  return periods.length > 1 ? periods : [trimmed];
}

// 收益对照卡片：先按分号拆，过长的再按句号拆，避免一张卡塞太多句。
export function splitOutcomeCards(text: string | null | undefined): string[] {
  return splitStatements(text).flatMap((part) => {
    if (part.length <= 160) return [part];
    return part.split(/(?<=。)/g).map((s) => s.trim()).filter(Boolean);
  });
}

// 月报「每周走势」：按「第 N 周」拆成一周一张卡。
export function splitWeekTrend(text: string | null | undefined): string[] {
  if (!text) return [];
  const parts = text
    .split(/(?<=[。；])\s*(?=第\s*\d+\s*周)/g)
    .map((s) => s.trim())
    .filter(Boolean);
  return parts.length > 1 ? parts : splitStatements(text);
}


export function verdictLabel(v?: string | null): string {
  if (v === "ok") return "合规";
  if (v === "risky") return "有风险";
  if (v === "violation") return "硬性违规";
  return v ?? "—";
}
