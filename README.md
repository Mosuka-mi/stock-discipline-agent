# 交易纪律分析 Agent

> An A-share trading-discipline analysis agent that scores your trades against your own rules.

在聊天里查 A 股行情、指数、持仓和研报；记录每一笔买卖时，自动取当日行情、按 10 条纪律规则打分，并在复盘页对比「守纪律」和「违纪律」两组交易后来的收益与回撤。

它不预测涨跌，也不给买卖建议。它只回答一个问题：**这笔交易，你遵守自己定的纪律了吗？**

评分是纯函数：同一笔交易永远同一个分。

技术栈：FastAPI + Next.js + PostgreSQL/pgvector，对话模型 qwen4-max。

## 能做什么

- **聊天**：查行情、指数、持仓、研报；行情来自 TickFlow 日 K，研报来自本地知识库 + 联网搜索
- **记一笔交易**：自动取当日行情快照，按 10 条规则评分（追高、超仓、恐慌卖出、拖延止损、反手、过度交易等），写入流水
- **复盘**：对比合规 vs 违纪两组买入的 T+5 / T+20 收益、5 日最大浮亏、胜率
- **周报与事后评价**：LLM 负责把事实讲清楚，评分永不回写
- **长期记忆**：跨会话记住你的偏好、目标和复盘教训

## 快速开始

需要 Python 3.13、Node 20+、Docker（PostgreSQL 18 + pgvector）。

```bash
# 1. 安装评分库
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

## 相关仓库

[trade-discipline](https://github.com/Mosuka-mi/trade-discipline) —— 纯函数纪律评分库，零网络、无数据库，可以单独使用。

## 说明

仅供学习与研究，不构成投资建议。