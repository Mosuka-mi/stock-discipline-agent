# Stock Discipline Agent · 交易纪律分析 Agent

<p align="center">
  <strong>简体中文</strong> ｜ <a href="./README_EN.md">English</a>
</p>

<p align="center">
  <a href="https://github.com/Mosuka-mi/stock-discipline-agent/actions/workflows/ci.yml">
    <img src="https://github.com/Mosuka-mi/stock-discipline-agent/actions/workflows/ci.yml/badge.svg" alt="CI Status" />
  </a>
  <img src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white" alt="Python 3.13" />
  <img src="https://img.shields.io/badge/Next.js-16-000000?logo=nextdotjs&logoColor=white" alt="Next.js 16" />
  <img src="https://img.shields.io/badge/LangGraph-Send%20Subgraphs-1C3C3C" alt="LangGraph" />
  <img src="https://img.shields.io/badge/MCP-trade--discipline-059669" alt="MCP" />
  <img src="https://img.shields.io/badge/Tests-404%20backend%20%2B%20223%20rules-16a34a" alt="Tests" />
  <a href="./LICENSE">
    <img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" />
  </a>
</p>

> **这笔交易，你遵守自己定的纪律了吗？**
>
> 一个采用 **Deterministic Core + Probabilistic Shell（确定性内核 + 概率性外壳）** 架构的 A 股交易纪律分析与复盘 Agent：
> - **不预测涨跌、不荐股**：所有评分、持仓账本、策略指纹、SHA-256 审计链与公告数字证据校验全部由确定性代码执行；
> - **LLM 只做它擅长的事**：意图理解、两阶段工具编排、LangGraph 并行研报/公告子图、混合 RAG 与复盘叙事，**永不改分、永不绕过人工确认直接写库**。

### 🚀 立即免密在线体验（零口令 / 零 Key）

- **互动演示沙盒（Demo Sandbox）**：**<https://stock-discipline-web.vercel.app/demo>**
  - 实时拖动盘前仓位滑块观察纪律分反事实变化（如 `30% → 18%`，`45 → 70`）
  - 查看 9 笔真实历史行情交割单体检报告 + SHA-256 可验证复盘卡
  - 回放 LangGraph 并行研究、写确认状态机、公告证据校验的请求步骤轨迹
- **示例交割单 CSV**：仓库内置 [examples/sample_trades.csv](examples/sample_trades.csv)（9 笔基于真实历史日 K 价格区间的脱敏成交明细），本地启动后可在 `/import` 一键载入体验。
- **后端健康探针**：<https://stock-discipline-api.vercel.app/api/health>

<p align="center">
  <a href="https://stock-discipline-web.vercel.app/demo">
    <img src="./assets/demo-walkthrough.gif" alt="Stock Discipline Agent Interactive Demo" width="100%" />
  </a>
</p>

---

## 核心架构：Deterministic Core + Probabilistic Shell

```mermaid
flowchart TB
    User["用户 / 浏览器<br/>Next.js 16 + React 19 (SSE)"]

    subgraph Frontend["前端工作台 & 免密沙盒"]
        Demo["/demo 免密互动演示"]
        ChatUI["/ 对话 · 工具卡片 · 写确认"]
        WorkflowUI["/preflight 预检 · /import 交割单体检<br/>/trades 复盘卡 · /review 对照 · /usage 轨迹"]
    end

    subgraph API["FastAPI 后端（Python 3.13）"]
        Router["0-LLM 直连快路<br/>单股行情 / 持仓列表"]
        Orchestrator["两阶段 Agent 编排<br/>Phase1 非流式决策 → Phase2 tool_choice=none 流式作答<br/>指纹去重 · 超时隔离 · 熔断 · 日配额"]
        Guard["写安全状态机 (pending_actions)<br/>record_trade / remember / forget 必须人工确认"]
        ResearchGraph["LangGraph StateGraph + Send<br/>多标的并行研究子图 (2~4 只)"]
        FactGraph["LangGraph StateGraph + Send<br/>公告结构化事实抽取 + 确定性证据校验"]
        RAG["混合检索 (pgvector + pg_trgm + RRF)<br/>实体守卫 + 库外标的拒检"]
    end

    subgraph Core["独立确定性内核（零网络 · 纯函数）"]
        MCP["trade-discipline (MCP / Library)<br/>10 条规则 · 类别预算 · Near-Miss<br/>策略哈希 policy_hash · SHA-256 审计链"]
    end

    subgraph Store["PostgreSQL 18 + pgvector"]
        DB[("trade_logs / holdings / audit_chain<br/>documents / chunks / stock_facts<br/>memories / llm_calls / tool_calls")]
    end

    User --> Frontend
    ChatUI --> Router
    ChatUI --> Orchestrator
    WorkflowUI --> Guard
    WorkflowUI --> MCP
    Orchestrator --> Guard
    Orchestrator --> ResearchGraph
    Orchestrator --> RAG
    Orchestrator -->|"只读查询 get_stock_facts"| DB
    Guard -->|"同事务落库：流水 + 持仓 + 审计链"| MCP
    Guard --> DB
    ResearchGraph --> RAG
    FactGraph -->|"原文子串 + 单位换算校验通过后落库"| DB
    RAG --> DB
```

### 为什么把规则引擎拆成独立仓库？

金融复盘场景的最大痛点是 **LLM 会漂移、会迎合用户、会为追高找借口**。把 [trade-discipline](https://github.com/Mosuka-mi/trade-discipline) 抽离为零网络纯函数库并通过 MCP 接入，确立了硬契约：
- 同一笔交易与行情快照，跑 100 次永远是同一个分、`diff` 为空；
- 策略阈值与预算计算 `policy_hash` 随流水冻结，改规则不会改写历史分数；
- 每次落库同事务串联 SHA-256 哈希链，可检测字段篡改、中间删行与链接重指。

---

## 核心能力一览

| 模块 | 解决什么问题 | 关键工程实现 |
|---|---|---|
| **盘前纪律预检** (`/preflight`) | 下单前先看自己有没有违纪 | 纯函数实时评分 + **反事实仓位滑块推演** + 存为交易计划，成交后一键转写确认并对比「计划分 vs 实际成交分」 |
| **交割单 30 秒体检** (`/import`) | 快速定位亏钱是不是管不住手 | 兼容东财 / 同花顺 / 通用 CSV（UTF-8 & GBK 自动解码、Excel `="000001"` 清洗），支持一键载入示例 CSV；逐行复用 `record_trade`，生成违规率、高频踩坑规则与事后收益/回撤对照 |
| **可验证复盘卡** (`/trades` `/review`) | 让复盘结论可核验、可分享 | 展示每条规则 `actual vs limit`、擦边预警（near-miss）、`policy_hash`、审计链序号与 `record_hash`，支持整链校验与复制 Markdown |
| **两阶段 Agent 编排** (`/`) | 解决流式重复调工具与空回答 | Phase 1 `stream=False` 决策并发执行工具（带 SHA-256 调用指纹去重 + 轮次/预算上限），Phase 2 `tool_choice="none"` 流式输出；每 100 字 checkpoint 落库 + `client_msg_id` 幂等 + 启动清扫僵尸消息 |
| **LangGraph 双并行子图** | 防止长文本撑爆主对话上下文 | ① `research_stocks`：`Send` 扇出 2~4 只标的并行检索本地研报库，单只失败隔离；② `fact_extraction_agent`：盯盘抓公告后后台并行抽取结构化事实，经**原文子串 + 元/万元/亿元换算 + 期间核对**确定性校验后入库 `stock_facts` |
| **混合 RAG 与双层记忆** (`/memories`) | 防止噪声凑满 Top-K 与长对话忘数字 | `pgvector` + `pg_trgm` 两路召回 + RRF + 实体守卫（库外标的直接拒检）；长期记忆复合排序（语义 + 新近 + 重要性 + 冲突替换）；滚动摘要带**数字召回率 ≥ 0.8 质量闸** |
| **可观测与治理** (`/usage`) | 线上排障与成本可控 | `llm_calls` / `tool_calls` 台账按 `request_id` 串起完整步骤时间线，统计 Token、首字延迟（TTFT）、失败率；内置用户日配额闸与工具级熔断器 |

---

## 离线评测与工程验证（透明口径，不夸大）

> 完整评测方法、过拟合校准、并发幂等基准与复现命令见 **[docs/EVALUATION.md](docs/EVALUATION.md)**。所有检索参数均在独立调参集迭代，**对外只汇报从未参与调参的 31 条留出集（Holdout）**。

| 评测维度 | 测试集 / 范围 | 关键指标 | 备注与已知边界 |
|---|---|---|---|
| **RAG 混合检索（留出集）** | `rag_cases_holdout.json`（31 条） | **Recall@1 84.0%** · **Recall@5 100%** · **MRR 0.900** · **P95 215ms** | 负例通过率 **83.3%**（无股票实体的跨行业主题仍可能误召回，已知未拿留出集调参） |
| **端到端对话回归** | `evals/cases.json`（26 条真实 `/api/chat`） | **26 / 26 通过** | 断言回答中所有数字必须与本轮工具返回值一致（防编造），不硬编码行情 |
| **滚动摘要保真度** | `evals/run_compress_eval.py` | 数字召回闸 ≥ 0.8 | 不达标时携带缺失数字清单自动重试一次取较优 |
| **自动化单测与 CI** | GitHub Actions (`push` / `PR`) | **后端 404 passed** · **规则库 223+ passed** · **前端 typecheck / lint / vitest / build** | 零外部网络/模型依赖，确保重构安全 |

---

## 3 分钟快速启动

### 方式一：Docker Compose 一键体验（推荐，支持 Zero-LLM 零配置模式）

**无需任何大模型 API Key**，3 分钟拉起完整前后端 + PostgreSQL 18（pgvector），自动完成数据库迁移：

```bash
git clone https://github.com/Mosuka-mi/stock-discipline-agent.git
cd stock-discipline-agent

# 零 Key 直接启动（盘前预检、交割单导入、规则打分、复盘卡、审计链、单股行情直连全部可用）
docker compose up --build
```

启动后访问：
- 前端工作台：<http://localhost:3000>（在 `/import` 可直接点击 **「一键载入示例交割单」**）
- 免密互动沙盒：<http://localhost:3000/demo>
- 后端健康检查：<http://localhost:8000/api/health>

### 方式二：接入任意 OpenAI 兼容大模型（启用完整 Agent 对话与子图）

支持 DeepSeek、公共阿里云 DashScope、OpenAI 或任意 OpenAI-compatible 网关，联网搜索支持 Tavily（可选）：

```bash
# 示例：使用 DeepSeek（或换成你的 OpenAI / DashScope Key）
LLM_API_KEY=sk-your-key \
LLM_BASE_URL=https://api.deepseek.com/v1 \
LLM_MODEL=deepseek-chat \
TAVILY_API_KEY=tvly-optional-key \
docker compose up --build
```

> 详细环境变量说明（含 1024 维 Embedding 配置、配额与熔断、向后兼容旧 `Qwen_*` 配置）见 [backend/.env.example](backend/.env.example)。

### 方式三：本地开发模式

环境要求：Python 3.13、Node 20+、Docker（PostgreSQL 18 + pgvector）。

```bash
# 1. 安装独立纯函数规则引擎（含 MCP Server）
pip install "trade-discipline[mcp] @ git+https://github.com/Mosuka-mi/trade-discipline.git"

# 2. 启动后端
cd backend
cp .env.example .env          # 填 DATABASE_URL；LLM_API_KEY 可留空走 Zero-LLM 模式
pip install -r requirements.txt
alembic upgrade head
python -m uvicorn main:app --port 8000

# 3. 启动前端
cd ../frontend/frontend
npm install
npm run dev                   # http://localhost:3000
```

---

## 运行测试与评测

```bash
# 后端全量单测（不依赖网络与大模型）
cd backend && pytest -q

# 前端类型检查 / Lint / 单测 / 构建
cd frontend/frontend
npm run typecheck && npm run lint && npm test && npm run build

# 离线评测（需本地 Postgres 与模型配置）
cd backend
python evals/run_eval.py
python evals/run_rag_eval.py --cases evals/rag_cases_holdout.json
python evals/run_compress_eval.py
```

---

## 设计边界与免责声明

- **不预测涨跌，不构成投资建议**：规则只度量是否遵守交易纪律；追涨偶尔赚钱也同样扣分。
- **事后对照仅作描述性统计**：合规 vs 违纪的 T+5 / T+20 收益与回撤受行情环境与波动率影响，不是因果证明，样本不足时只展示明细。
- **审计链边界**：SHA-256 哈希链可检测字段改动、中间删行与链接重指；删除链尾或整链重算无法仅靠链本身发现。
- **数据源说明**：默认内置 TickFlow 免费日 K（非实时盘口），生产部署建议替换为商业行情源。

## 相关仓库

- **[trade-discipline](https://github.com/Mosuka-mi/trade-discipline)** —— 独立的纯函数交易纪律评分库与 MCP 服务端（零网络、无数据库，可单独作为 CLI / Python 库 / HTTP / MCP 工具使用）。

## License

[MIT](./LICENSE)
