# 交易纪律分析 Agent · 前端

Next.js 16（App Router）+ React 19 + TypeScript + Tailwind CSS 4。

## 启动

```bash
npm install
npm run dev          # http://localhost:3000
```

环境变量（`.env.local`）：

- `NEXT_PUBLIC_API_BASE`：后端地址，默认 `http://localhost:8000/api`
- `NEXT_PUBLIC_API_TOKEN`：后端 Bearer token，开发默认 `demo-token`
- 线上访问口令门：`APP_PASSWORD` / `AUTH_SECRET`（在 Vercel 配置）

## 脚本

```bash
npm run dev          # 开发
npm run build        # 生产构建
npm run typecheck    # tsc --noEmit
npm run lint         # eslint
npm test             # vitest run（SSE 帧切分/解析等纯函数单测）
```

## 目录

- `app/`：页面路由 —— 对话 `/`、盘前预检 `/preflight`、交割单导入 `/import`、流水 `/trades`、复盘 `/review`、周报 `/weekly`、月报 `/monthly`、持仓 `/portfolio`、盯盘 `/watch`、记忆 `/memories`、用量观测 `/usage`、登录 `/login`
- `components/chat.tsx`：SSE 流式解析（`lib/sse.ts`）、Markdown 渲染、工具卡片、确认卡片、停止生成与幂等重试
- `components/preflight.tsx`：盘前预检表单、what-if 仓位滑块、计划列表与计划/实际对比
- `components/import.tsx`：交割单 CSV 预览/导入、纪律体检报告
- `components/trades.tsx`：流水筛选、复盘卡查看/导出
- `components/usage.tsx`：用量聚合与请求步骤轨迹
- `proxy.ts` / `lib/site-auth.ts`：访问口令门（HMAC 签名 HttpOnly cookie）
