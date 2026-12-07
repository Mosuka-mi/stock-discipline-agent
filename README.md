# 股票分析 Agent / A-Share Stock Agent

> 一个把「LLM 负责查与讲」和「确定性规则负责判」分开的 A 股分析 Agent。
> 它不预测涨跌；它检测你有没有遵守自己定的交易纪律。

**状态**：P0–P6 与 P1 记忆复合排序已完成；后端 136 个测试、评分库 185 个测试通过。

## 为什么不是又一个 AI 炒股 Agent

| 常见做法 | 这个项目 |
|---|---|
| 让 LLM 直接给买卖建议 | 规则引擎打分，LLM 只负责查数据、讲人话 |
| 用回测证明“能赚钱” | 回测是 null 就写 null：追高规则在收益维度是动量，回撤差异被波动率解释 |
| 写操作模型自己落库 | 模型只提提案，用户确认后才执行 |
| 记忆只按语义 top-k | 两段候选 + 复合排序（语义/新近/重要性），复盘教训单独成类 |

一句话：**纪律 adherence 度量，不是收益预测器。**

## 功能

- **对话 Agent**：双阶段工具循环（非流式决策 + 流式回答），SSE 逐字输出
- **长期记忆**：pgvector 两段召回 + 复合排序；冲突替换；`reflection` 复盘教训层
- **交易纪律**：10 条规则、类别封顶双分数、冻结阈值快照；进程内库 + MCP 双接法
- **复盘**：T+1/3/5/20 后验收益、合规 vs 违纪对照、周报、LLM 事后评价（不回写评分）
- **RAG**：研报抓取 → 分块 → 向量 + trgm 双路召回 → RRF 融合
- **盯盘**：定时抓研报/公告入同一知识库

## 架构

```text
Next.js :3000 ── /api/* ── FastAPI :8000
                             ├─ 双阶段 LLM 工具循环（最多 5 轮）
                             ├─ 长期记忆（memories + pgvector）
                             ├─ RAG 知识库（documents / chunks）
                             ├─ trade-discipline（纯函数评分 / MCP 子进程）
                             └─ 复盘（trade_logs / trade_outcomes / postmortems）
```

## 快速开始

### 前置

- Python 3.13、Node 20+
- Docker（PostgreSQL 18 + pgvector，容器名 `agent-pg`）

### 1. 安装核心评分库

```bash
git clone https://github.com/Mosuka-mi/trade-discipline.git
pip install -e "./trade-discipline[dev,mcp]"
```

（PyPI 发布前从源码安装；MCP 工具需要 `mcp` extra。）

### 2. 后端

```bash
cd backend
cp .env.example .env          # 填入 Qwen_API_KEY / DATABASE_URL / MODEL
docker start agent-pg
alembic upgrade head
python -m uvicorn main:app --port 8000
```

### 3. 前端

```bash
cd frontend/frontend
npm install
npm run dev                   # http://localhost:3000
```

## 配置

最少需要（见 `backend/.env.example`）：

| 变量 | 说明 |
|---|---|
| `Qwen_API_KEY` / `Qwen_CHAT_BASE_URL` | 对话模型（OpenAI 兼容） |
| `DATABASE_URL` | `postgresql+psycopg://postgres:postgres@localhost:5432/agent` |
| `MODEL` | 默认 `qwen4-max` |
| `APP_TOKEN` | 客户端 Bearer token，默认 `demo-token`，**上线前必须改** |

## 测试

```bash
cd backend && python -m pytest -q           # 136 passed
cd trade-discipline && python -m pytest -q  # 185 passed
```

## 相关仓库

- [trade-discipline](https://github.com/Mosuka-mi/trade-discipline)：纯函数纪律评分库（MIT，零网络、无数据库）

## 免责声明

仅供学习与研究，不构成投资建议。默认 token、CORS、数据库口令均为开发配置，不要直接暴露到公网。

## License

MIT