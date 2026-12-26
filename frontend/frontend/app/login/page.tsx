"use client";

import { FormEvent, Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";

function LoginForm() {
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const router = useRouter();
  const params = useSearchParams();

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!password || busy) return;
    setBusy(true);
    setError("");
    try {
      const res = await fetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ password }),
      });
      if (!res.ok) {
        setError("口令不对，再试一次");
        return;
      }
      const next = params.get("next");
      router.replace(next && next.startsWith("/") && !next.startsWith("//") ? next : "/");
      router.refresh();
    } catch {
      setError("网络错误，请重试");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-gray-50 px-4">
      <div className="w-full max-w-md space-y-4">
        {/* 免密游客体验入口：零口令、零 LLM 成本，直接体验核心能力 */}
        <div className="rounded-2xl bg-gradient-to-br from-slate-900 to-slate-800 p-6 text-white shadow-md">
          <div className="flex items-center justify-between gap-2">
            <span className="rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300">
              免密互动演示 · Demo Sandbox
            </span>
            <span className="text-[11px] text-slate-400">无需口令 / 零 Key</span>
          </div>
          <h1 className="mt-3 text-lg font-semibold">交易纪律分析 Agent</h1>
          <p className="mt-1.5 text-xs leading-relaxed text-slate-300">
            实时体验盘前仓位滑块反事实推演、交割单 30 秒纪律体检、SHA-256 可验证复盘卡，以及
            LangGraph 并行研究与写确认状态机轨迹回放。
          </p>
          <Link
            href="/demo"
            className="mt-4 flex w-full items-center justify-center rounded-xl bg-emerald-500 px-4 py-2.5 text-sm font-medium text-white transition-colors hover:bg-emerald-400"
          >
            免密进入互动演示 →
          </Link>
        </div>

        {/* 站主口令登录 */}
        <form
          onSubmit={submit}
          className="rounded-2xl bg-white p-6 shadow-sm ring-1 ring-gray-200/80"
        >
          <h2 className="text-sm font-semibold text-gray-900">完整工作台登录（站主 / 面试口令）</h2>
          <p className="mt-1 text-xs text-gray-400">输入访问口令进入个人实时对话与持仓账本</p>
          <input
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            placeholder="访问口令"
            className="mt-4 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-400"
          />
          {error && <p className="mt-2 text-xs text-red-500">{error}</p>}
          <button
            type="submit"
            disabled={busy}
            className="mt-3 w-full rounded-lg bg-blue-500 px-4 py-2 text-sm font-medium text-white hover:bg-blue-600 disabled:opacity-50"
          >
            {busy ? "验证中…" : "使用口令进入"}
          </button>
        </form>
      </div>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={null}>
      <LoginForm />
    </Suspense>
  );
}