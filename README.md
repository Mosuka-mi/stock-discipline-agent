# 交易纪律分析 Agent

> An A-share trading-discipline analysis agent that scores your trades against your own rules.

**这笔交易，你遵守自己定的纪律了吗？**

在聊天里查 A 股行情、指数、持仓和研报；记录每一笔买卖时，自动取当日行情、按 10 条纪律规则打分，并在复盘页对比「守纪律」和「违纪律」两组交易后来的收益与回撤。

它不预测涨跌，也不给买卖建议。它只回答一个问题：**你这笔交易，有没有遵守自己定的纪律？**

评分是纯函数：同一笔交易永远同一个分。规则、阈值、策略版本和审计链都可验证。

技术栈：Next.js 16 + React 19 + TypeScript、FastAPI + Python 3.13、PostgreSQL 18 + pgvector + pg_trgm、LangGraph、MCP、qwen4-max。

---

## 核心能力

### 1. 盘前纪律预检：先预演，再成交

下单前输入拟定交易（代码、方向、价格、数量、仓位、理由），用同一套纯函数规则引擎**在成交前**给出分数、命中规则、证据和 near-miss。

- **反事实推演**：拖动仓位滑块实时重算分数（例如 30% → 20%，55 → 85），不是预测涨跌；
- **存为计划**：成交后一键转「待确认 → `record_trade`」；保留计划分，并与实际成交分对比（计划-执行偏差）；
- **写安全**：预检只读不落库；真正写流水仍走数据库待确认状态机，模型无法直接落库。

### 2. 交割单导入与纪律体检

- 上传券商导出的成交明细 CSV（东方财富 / 同花顺 / 通用列名，UTF-8 / GBK）；
- 预览解析结果与疑似重复 → 确认后逐行复用 `record_trade`（行情快照、评分、持仓同步、审计链、策略指纹完全同口径）；
- **纪律体检报告**：总流水、平均分、违规率、最常踩的规则、合规 vs 违纪的事后收益/回撤对照（样本不足时如实提示）。

### 3. 可验证复盘卡

每笔流水可生成复盘卡：命中证据（actual / limit）、策略版本与 `policy_hash`、审计链序号与 `record_hash`、本笔自校验、整链校验状态；支持复制 Markdown / 下载。

### 4. Agent 对话与并行研究子图

- 标准两阶段工具循环：模型选工具 → 并发执行 → 回灌结果 → `tool_choice="none"` 流式作答；
- 7 个本地工具 + MCP `check_trade_discipline` + 盘前预检 `preflight_trade` + 多标的并行研究 `research_stocks`；
- **`research_stocks`** 用 LangGraph `StateGraph + Send` 扇出：2~4 只股票各自独立子任务并行检索本地研报库（可选 `include_web=true` 并行联网），单只失败隔离，主循环不改代码；
- 行情与持仓清单 0-LLM 直连快路；写操作（`record_trade` / `remember` / `forget_memory`）必须用户确认；
- 长期记忆、滚动摘要（数字召回闸）、pgvector + pg_trgm 混合检索、联网搜索缓存。

### 5. 公告结构化事实：盯盘子 Agent 与 `stock_facts`

盯盘抓到公告后，不把全文塞进主对话上下文，而是由独立后台子 Agent 抽成带证据的结构化事实：

- **抽取子图**：`fact_extraction_agent.py` 用 LangGraph `StateGraph + Send` 按公告并行扇出（并发上限 3），单篇失败隔离；主 Agent 与子 Agent 不共享上下文，只共享 `stock_facts` 表。
- **证据校验**：LLM 只抽候选；代码校验 `evidence_quote` 是原文子串、数值能在引用中按单位换算对上（元/万元/亿元）、期间能在标题/原文找到、`evidence_quote` 不含买卖建议；不通过的不落库。原文引用、来源链接、公告日期全部保留。
- **幂等与重抽**：`document_extractions` 按 `document_id + content_hash` 记账；同内容不重复调用模型，内容更新或失败才重抽，替换该文档旧事实。
- **只读接入**：主 Agent 新增工具 `get_stock_facts(code, days, event_types, limit)`，按股票 + 时间窗口 + 事件类型返回紧凑事实（指标/数值/期间/同比环比/原文引用/来源链接）；`/watch` 页面展示结构化事实与原始资料，原文保留用于审计复核。
- **用户记忆仍分开**：公告事实是股票实体级表，不写入用户级 `memories`；只有用户明确要求记住时才走 `remember` 确认流程。

### 6. 可观测性

- `llm_calls` / `tool_calls` 台账（route、phase、request_id、tokens、首字延迟、缓存命中）；
- 前端「用量观测」页：按请求看步骤时间线（模型决策 → 工具 → 回答），按 route/phase/工具聚合 Token、延迟、失败率；quota 与熔断状态。

---

## 页面

| 路由 | 说明 |
|---|---|
| `/` | 对话（SSE 流式、工具卡片、写操作确认、停止/重试） |
| `/preflight` | 盘前预检 + 交易计划 |
| `/import` | 交割单 CSV 导入 + 纪律体检报告 |
| `/trades` | 交易流水、复盘卡查看/导出 |
| `/review` | 合规 vs 违纪结果对照、策略与审计链 |
| `/weekly` `/monthly` | 周报 / 月报（纯函数统计 + LLM 叙事） |
| `/portfolio` `/watch` `/memories` | 持仓、盯盘、长期记忆 |
| `/usage` | 用量与请求步骤轨迹 |

---

## 快速开始

需要 Python 3.13、Node 20+、Docker（PostgreSQL 18 + pgvector）。

```bash
# 1. 安装评分库（纯函数规则引擎 / MCP 服务端）
git clone https://github.com/Mosuka-mi/trade-discipline.git
pip install -e "./trade-discipline[dev,mcp]"

# 2. 后端
cd backend
cp .env.example .env          # 填 Qwen_API_KEY / DATABASE_URL / MODEL
docker start agent-pg
alembic upgrade head
python -m uvicorn main:app --port 8000

# 3. 前端
cd frontend/frontend
npm install
npm run dev                   # http://localhost:3000
```

默认 `APP_TOKEN=demo-token`，仅用于本地开发。

### 线上演示

- 前端：<https://stock-discipline-web.vercel.app>
- 后端健康检查：<https://stock-discipline-api.vercel.app/api/health>
- 站点有访问口令门（`APP_PASSWORD`）；面试演示可提供临时口令。

---

## 架构

```text
Next.js 16 (App Router, SSE)
  ├─ 对话 / 预检 / 导入体检 / 复盘 / 周报月报 / 用量观测
  │
FastAPI (Python 3.13)
  ├─ routes/chat.py          两阶段工具循环、快路、deadline、SSE、写确认
  ├─ tools/research_stocks.py + services/research_subagent.py
  │                           LangGraph StateGraph：Send 扇出并行检索 → fan-in
  ├─ services/fact_extraction_agent.py + stock_facts.py
  │                           LangGraph Send 并行抽取公告事实 → 证据校验 → stock_facts
  ├─ tools/get_stock_facts.py 主 Agent 只读查询结构化事实（与子 Agent 不共享上下文）
  ├─ routes/preflight.py + services/preflight.py   纯函数预检 / 交易计划
  ├─ routes/trades_import.py + services/statement_import.py  CSV 解析与批量导入
  ├─ services/review_card.py  复盘卡 + 审计链证明
  ├─ services/trade_audit.py + user_policy.py      哈希链 / 密封策略版本
  ├─ routes/system.py + services/usage_trace.py    usage / run-step 轨迹
  └─ mcp_bridge.py ──stdio──► trade-discipline 纯函数规则引擎（独立开源库）
  │
PostgreSQL 18 (Neon) + pgvector + pg_trgm
```

---

## 测试与评测

```bash
# 后端单元/回归测试（不依赖外部模型与网络）
cd backend && pytest -q

# 前端类型检查 / Lint / 单测 / 构建
cd frontend/frontend
npm run typecheck && npm run lint && npm test && npm run build

# 端到端与检索评测（需要本地库、行情与模型配置）
cd backend
python evals/run_eval.py
python evals/run_rag_eval.py
python evals/run_rag_eval.py --cases evals/rag_cases_holdout.json
python evals/run_compress_eval.py
```

CI（GitHub Actions）在 push / PR 时自动跑后端 `pytest`、前端 `typecheck`、`lint`、`test`、`build`。

---

## 设计边界（不夸大）

- **不预测涨跌**：规则只度量纪律遵守情况；追涨偶尔赚钱也照样扣分。
- **结果对照是描述性关联**：合规 vs 违纪的收益/回撤差异可能受波动率、行情环境影响，不是因果，也不是收益预测；样本不足时只给明细。
- **审计链边界**：哈希链能发现字段改动、中间删行、链接重指；删掉链尾或整链重算无法由链本身发现。
- **历史交割单导入**：没有「理由」列的行会按 `no_reason` 规则处理；行情快照取成交日及之前最近交易日。
- **LLM 只做理解与叙事**：评分、统计、持仓更新、审计链全部由确定性代码完成；LLM 输出永不回写分数。

## 相关仓库

- [trade-discipline](https://github.com/Mosuka-mi/trade-discipline) —— 纯函数纪律评分库，零网络、无数据库，可单独使用（CLI / 库 / HTTP / MCP）。

## 说明

仅供学习与研究，不构成投资建议。
