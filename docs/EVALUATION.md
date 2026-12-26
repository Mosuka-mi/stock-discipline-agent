# 评测与工程验证报告（Evaluation & Benchmarks）

本文档汇总 `stock-discipline-agent` 与独立规则引擎 `trade-discipline` 的**可复现离线评测口径、留出集结果、并发/幂等性验证与已知边界**。

原则：**不混用调参集与留出集、不隐藏已知缺陷、所有数字均有对应脚本可复现。**

---

## 1. 混合 RAG 检索评测（留出集校准防过拟合）

脚本：`backend/evals/run_rag_eval.py`（纯本地数据库检索，不含 LLM，秒级完成）。

策略：`pgvector` 向量召回 Top-50 + `pg_trgm` 关键词召回 Top-50 → RRF 融合 → 标题/报告期/专有术语轻量重排 + 实体守卫（库外标的在向量化前直接拒检，避免硬凑 Top-K）。

| 数据集 | 样本数 | 用途 | Recall@1 | Recall@5 | MRR | 负例通过率 (`neg_pass`) | 本地检索 P95 |
|---|---:|---|---:|---:|---:|---:|---:|
| `rag_cases.json` | 50 | 基础回归 | 0.929 | 1.000 | 0.956 | 1.000 | 217 ms |
| `rag_cases_hard.json` | 12 | 调参集（乐观值） | 1.000 | 1.000 | 1.000 | 1.000 | 256 ms |
| **`rag_cases_holdout.json`** | **31** | **留出集（未参与调参，对外唯一口径）** | **0.840** | **1.000** | **0.900** | **0.833** | **215 ms** |

**过拟合量化与已知边界**：
- 调参集（1.000）与留出集（0.840）的 `0.160` 差值即过拟合量化值；对外统一汇报留出集。
- 留出集未命中 R@1 的 4 条全部落在 Top-3 内，属于「同题材多篇研报」精排问题（后续需引入交叉编码器 rerank 改善）。
- 留出集唯一失败的负例是**不含股票实体的跨行业主题查询**（实体守卫只拦截有明确标的的库外查询），已知未拿留出集调参以避免污染评估基准。

复现命令：

```bash
cd backend
python evals/run_rag_eval.py --cases evals/rag_cases_holdout.json
```

---

## 2. 端到端对话与数字防编造回归

脚本：`backend/evals/run_eval.py` + `backend/evals/cases.json`（26 条真实 `/api/chat` 端到端用例）。

- **覆盖场景**：个股/指数行情（含裸代码 `000001` 平安银行 vs `000001.SH` 上证指数消歧）、持仓查询、跨会话长期记忆读写与遗忘、防编造拒答。
- **断言方式**：不硬编码行情价格，而是校验回答中出现的价格/涨跌数字必须能在当轮工具返回值中找到匹配项。
- **实测结果**：**26 / 26 通过**（开启 `web_search` 与 RAG 工具后全量平均耗时约 `12~14s/条`，命中联网搜索精确缓存时搜索耗时从 `15~24s` 降至 `8~11ms`）。

复现命令：

```bash
cd backend
python evals/run_eval.py
```

---

## 3. 上下文滚动摘要保真度与数字召回闸

脚本：`backend/evals/run_compress_eval.py` + `backend/evals/compress_cases.json`。

- 仅压缩喂给模型的历史视图，`messages` 原文表永不改写；游标按消息 `id`（`summary_upto_message_id`）记录，避免列表截断漂移。
- 内置确定性**数字召回质量闸**（默认阈值 `>= 0.8`）：抽取被折叠消息中的关键价格/代码/比例数字，核对摘要保留比例；低于阈值时携带缺失数字清单自动重试一次取较优结果。

---

## 4. 公告结构化事实的确定性证据校验

实现：`backend/services/fact_extraction_agent.py` + `backend/services/stock_facts.py`（单元测试 `backend/tests/test_stock_facts.py`、`backend/tests/test_fact_extraction_agent.py`）。

- 盯盘抓到公告后由 LangGraph `StateGraph + Send` 后台并行扇出抽取（`max_concurrency=3`），与主 Agent 零共享上下文，只共享 `stock_facts` 表。
- 每条模型抽取的候选事实必须经过 **4 项确定性代码校验** 后才允许落库：
  1. `evidence_quote` 必须是去空白后原文的逐字子串；
  2. 数值必须能在 `evidence_quote` 中按 `1 / 1e4 / 1e8`（元 / 万元 / 亿元）倍率对上；
  3. 报告期间（如 `2026Q3` / `2026H1`）必须能在公告标题或引用中核实；
  4. 摘要与引用中禁止出现买卖推荐词汇。
- 任一校验不通过直接拦截丢弃，记录于 `document_extractions` 账本。

---

## 5. 并发、幂等与容错验证

测试：`backend/tests/test_concurrency_idempotency.py` · 压测脚本：`backend/evals/run_concurrency_check.py`。

| 验证项 | 验证内容 | 结果 |
|---|---|---|
| **并发 `client_msg_id` 幂等竞争** | 12~20 个并发请求提交同一 `client_msg_id` | 严格只创建 1 条用户消息与 1 条助手占位，其余返回 `duplicate`（409） |
| **熔断器半开互斥** | 20 个并发调用在熔断恢复瞬间同时试探 | 严格仅放行 1 个半开试探请求，其余 19 个快速失败 |
| **跨用户 `contextvars` 隔离** | 24 个并发协程携带不同 `user_id` 交替挂起 | 零串号 |
| **写确认 `pending_actions` 幂等键** | JSON 键序打乱与跨 `client_msg_id` 隔离 | 同语义同消息同键、不同消息异键 |
| **纯函数规则引擎并发吞吐** | 20 并发 × 200 次规则评估（`run_concurrency_check.py --offline`） | 100% 结果一致（`unique_scores=1`），实测 ~3,974 QPS · P50 4.17ms · P95 6.49ms |

复现命令：

```bash
cd backend
python evals/run_concurrency_check.py --offline --concurrency 20 --requests 200
```

---

## 6. 自动化测试与 CI 门禁

GitHub Actions（`.github/workflows/ci.yml`）在每次 `push` 和 `pull_request` 自动运行：

- **后端单元测试**：`pytest -q`（400+ 测试，零外部网络与模型依赖，覆盖编排、工具运行时、记忆排序/冲突、RAG 分块与融合、审计链、写确认、交割单解析、LangGraph 子图、Zero-LLM 解耦、并发幂等）
- **独立规则库**：`trade-discipline`（223+ 规则边界与审计链测试）
- **前端工程检查**：`tsc --noEmit` + `eslint` + `vitest run`（SSE 解析与演示规则镜像）+ `next build`

---

## 7. 规则结果对照的统计边界（实事求是说明）

在离线脚本 `backend/evals/backtest_rules.py` 中对 8 只股票、4 类追高规则进行历史复盘时，命中组 `T+5 / T+20` 收益并未系统性差于对照组，原始回撤差异经 ATR 波动率归一化后基本消失。因此本系统明确坚持：
- 规则评分只衡量**是否遵守自己声明的交易纪律**，绝不包装为“胜率/收益预测模型”；
- 复盘页中的合规 vs 违纪收益/回撤对照仅为**描述性事后统计**，样本不足时自动提示不作比较。
