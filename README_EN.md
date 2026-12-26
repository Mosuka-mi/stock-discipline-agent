# Stock Discipline Agent

<p align="center">
  <a href="./README.md">简体中文</a> ｜ <strong>English</strong>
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

> **Did you follow your own trading rules on this trade?**
>
> An A-share trading-discipline analysis & postmortem Agent built on the **Deterministic Core + Probabilistic Shell** architecture:
> - **No price predictions, no stock picks**: Every rule score, portfolio ledger update, policy fingerprint, SHA-256 audit chain link, and announcement fact verification runs in deterministic code.
> - **LLMs stay in their lane**: Tool orchestration, LangGraph parallel research/extraction subgraphs, hybrid RAG, and postmortem narratives — **LLMs can never alter scores or write directly to the ledger without human confirmation**.

### 🚀 Live Interactive Demo (No Password / No API Key Required)

- **Interactive Demo Sandbox**: **<https://stock-discipline-web.vercel.app/demo>**
  - Drag the pre-trade position slider to watch counterfactual discipline scores recalculate live (`30% → 18%`, `45 → 70`)
  - Explore a 9-trade broker statement checkup (built from real historical daily OHLC bars) + verifiable SHA-256 review card
  - Replay request-level traces for LangGraph parallel research, write-confirmation state machine, and announcement fact grounding
- **Sample Broker CSV**: Included at [examples/sample_trades.csv](examples/sample_trades.csv) and loadable in one click inside `/import`.
- **Backend Health Probe**: <https://stock-discipline-api.vercel.app/api/health>

<p align="center">
  <a href="https://stock-discipline-web.vercel.app/demo">
    <img src="./assets/demo-walkthrough.gif" alt="Stock Discipline Agent Interactive Demo" width="100%" />
  </a>
</p>

---

## Architecture: Deterministic Core + Probabilistic Shell

```mermaid
flowchart TB
    User["User / Browser<br/>Next.js 16 + React 19 (SSE)"]

    subgraph Frontend["Web Workspace & Public Sandbox"]
        Demo["/demo Public Interactive Sandbox"]
        ChatUI["/ Chat · Tool Cards · Write Confirmation"]
        WorkflowUI["/preflight · /import Statement Checkup<br/>/trades Review Card · /review · /usage Traces"]
    end

    subgraph API["FastAPI Backend (Python 3.13)"]
        Router["0-LLM Fast Path<br/>Single Quote / Holdings"]
        Orchestrator["Two-Phase Agent Loop<br/>Phase 1 Non-Stream Decide → Phase 2 tool_choice=none Stream<br/>Fingerprint Dedup · Timeout · Circuit Breaker · Daily Quota"]
        Guard["Write-Safety State Machine (pending_actions)<br/>Human confirmation required for trades & memories"]
        ResearchGraph["LangGraph StateGraph + Send<br/>Parallel Multi-Stock Research (2–4 tickers)"]
        FactGraph["LangGraph StateGraph + Send<br/>Announcement Fact Extraction + Deterministic Grounding"]
        RAG["Hybrid RAG (pgvector + pg_trgm + RRF)<br/>Entity Guard & Out-of-Corpus Rejection"]
    end

    subgraph Core["Standalone Deterministic Core (Zero-Network)"]
        MCP["trade-discipline (MCP / Library)<br/>10 Pure-Function Rules · Category Budgets · Near-Miss<br/>policy_hash · SHA-256 Audit Chain"]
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
    Orchestrator -->|"Read-only get_stock_facts"| DB
    Guard -->|"Single DB tx: trade + holding + audit chain"| MCP
    Guard --> DB
    ResearchGraph --> RAG
    FactGraph -->|"Persisted only after verbatim quote & unit checks"| DB
    RAG --> DB
```

### Why split the rule engine into a separate repository?

In financial postmortems, **LLMs drift and rationalize impulsive trades**. Extracting [trade-discipline](https://github.com/Mosuka-mi/trade-discipline) as a standalone, zero-network pure-function package integrated via **MCP** enforces a strict contract:
- Identical trade + market snapshot inputs always yield an identical score (`diff` is empty).
- Thresholds and category budgets are hashed into `policy_hash` and frozen alongside each trade log.
- Each ledger entry links into a SHA-256 hash chain within the same database transaction to detect field tampering, mid-chain deletions, or broken links.

---

## Key Capabilities

1. **Pre-Trade Discipline Preflight (`/preflight`)**: Score a planned order before execution, drag the position slider for live counterfactual simulation, save as a trade plan, and compare planned vs. executed discipline scores.
2. **30-Second Broker Statement Checkup (`/import`)**: Import broker CSV exports (UTF-8/GBK auto-detection, Excel `="000001"` cleanup, one-click sample CSV loader). Every row reuses `record_trade` for identical scoring, portfolio sync, and audit chaining.
3. **Verifiable Review Card (`/trades`, `/review`)**: Per-trade evidence (`actual` vs `limit`), near-miss proximity, `policy_hash`, SHA-256 chain sequence & `record_hash`, full-chain verification status, and Markdown export.
4. **Reliable Two-Phase Tool Loop (`/`)**: Separates non-streaming tool planning from `tool_choice="none"` streaming answers to prevent silent empty completions; includes SHA-256 tool-call fingerprint deduplication, 100-char streaming checkpoints, `client_msg_id` idempotency, and zombie message recovery on startup.
5. **LangGraph `StateGraph + Send` Parallel Subgraphs**:
   - `research_stocks`: Fans out 2–4 tickers in parallel with isolated failure handling and compact structured evidence return.
   - `fact_extraction_agent`: Extracts structured announcement facts in background with strict deterministic grounding (verbatim substring quote check, CNY unit-scaled numeric verification, period matching, and no-advice filter).
6. **Hybrid RAG, Dual-Layer Memory & Observability (`/memories`, `/usage`)**: `pgvector` + `pg_trgm` RRF fusion with out-of-corpus entity guard; composite memory reranking + LLM conflict check; rolling conversation summaries with a ≥ 0.8 numeric recall gate; request-level step timelines (`llm_calls` / `tool_calls`), daily token quotas, and tool circuit breakers.

---

## Offline Evaluations & Benchmarks

> Full methodology, overfitting analysis, concurrency/idempotency benchmarks, and reproducible commands are documented in **[docs/EVALUATION.md](docs/EVALUATION.md)**. Retrieval tuning is strictly separated from evaluation; publicly reported RAG numbers come exclusively from the **31-case holdout set**.

| Benchmark | Suite | Metrics | Notes & Honest Limits |
|---|---|---|---|
| **Hybrid RAG (Holdout)** | `rag_cases_holdout.json` (31 cases) | **Recall@1 84.0%** · **Recall@5 100%** · **MRR 0.900** · **P95 215ms** | `neg_pass = 83.3%` (cross-sector queries without a stock entity can still false-match; deliberately not tuned on holdout) |
| **End-to-End Agent Eval** | `evals/cases.json` (26 live `/api/chat` cases) | **26 / 26 passed** | Asserts numbers in answers trace back to current-turn tool outputs (zero hardcoded prices) |
| **Summary Compression Gate** | `evals/run_compress_eval.py` | Numeric recall ≥ 0.8 | Automatically retries once with missing-number list if below threshold |
| **Automated CI Tests** | GitHub Actions (`push` / `PR`) | **404 backend tests** · **223+ rule-engine tests** · **frontend typecheck/lint/vitest/build** | Zero external network or LLM keys required |

---

## 3-Minute Quickstart

### Option 1: Docker Compose (Zero-LLM Mode — Works Out of the Box)

No LLM API key required. Spins up PostgreSQL 18 (`pgvector`), FastAPI (auto-migrating via Alembic), and Next.js:

```bash
git clone https://github.com/Mosuka-mi/stock-discipline-agent.git
cd stock-discipline-agent

docker compose up --build
```

Open:
- Workspace: <http://localhost:3000> (click **"一键载入示例交割单"** in `/import` to try the 9-trade sample CSV)
- Public Demo Sandbox: <http://localhost:3000/demo>
- Health & Capability Probe: <http://localhost:8000/api/health>

### Option 2: Enable Full Agent Chat (Any OpenAI-Compatible Provider)

Works with DeepSeek, OpenAI, DashScope, or any OpenAI-compatible endpoint, plus optional Tavily web search:

```bash
LLM_API_KEY=sk-your-key \
LLM_BASE_URL=https://api.deepseek.com/v1 \
LLM_MODEL=deepseek-chat \
TAVILY_API_KEY=tvly-optional-key \
docker compose up --build
```

See [backend/.env.example](backend/.env.example) for all configuration options.

---

## Related Repository

- **[trade-discipline](https://github.com/Mosuka-mi/trade-discipline)** — Standalone deterministic trading-discipline rule engine & MCP server (zero network, no database, usable via CLI / Python API / HTTP / MCP).

## Disclaimer & License

For research and educational purposes only; not financial or investment advice. Licensed under [MIT](./LICENSE).
