"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { AUTH_HEADERS } from "@/lib/auth";
import { API } from "@/lib/api";


type Target = {
  id: number;
  code: string;
  name: string;
  enabled: boolean;
  interval_minutes: number;
  last_run_at: string | null;
  created_at: string;
};

type Doc = {
  id: number;
  title: string;
  publisher: string | null;
  published_at: string | null;
  url: string;
  doc_type?: string | null;
};

type Fact = {
  id: number;
  event_type: string;
  event_label?: string;
  period: string | null;
  period_basis: string | null;
  metric: string | null;
  value: number | null;
  unit: string | null;
  yoy_pct: number | null;
  qoq_pct: number | null;
  summary: string;
  evidence_quote: string;
  source_title: string | null;
  source_url: string;
  published_at: string | null;
  importance: number;
};

type Job = {
  id: number;
  status: "running" | "success" | "partial" | "failed";
  total: number;
  created_count: number;
  skipped_count: number;
  failed_count: number;
};

const INTERVALS = [
  { value: 15, label: "15 分钟" },
  { value: 60, label: "1 小时" },
  { value: 360, label: "6 小时" },
  { value: 1440, label: "24 小时" },
];

const emptyForm = { code: "", name: "", interval_minutes: 60 };

function formatTime(value: string | null) {
  if (!value) return "尚未抓取";
  return new Date(value).toLocaleString("zh-CN", { hour12: false });
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    ...init,
    headers: { ...AUTH_HEADERS, "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail ?? `请求失败（${res.status}）`);
  return body as T;
}

export default function Watch() {
  const [targets, setTargets] = useState<Target[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [docs, setDocs] = useState<Doc[]>([]);
  const [facts, setFacts] = useState<Fact[]>([]);
  const [form, setForm] = useState(emptyForm);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [running, setRunning] = useState<number | null>(null); // 正在抓取的目标 id
  const [loading, setLoading] = useState(true);
  const activeIdRef = useRef<number | null>(null); // 轮询回调里读最新选中目标，避免闭包拿到旧值

  useEffect(() => {
    activeIdRef.current = activeId;
  }, [activeId]);

  const loadDocs = useCallback(async (id: number) => {
    const body = await request<{ data: Doc[] }>(`/watch/targets/${id}/documents`);
    setDocs(body.data);
  }, []);

  const loadFacts = useCallback(async (id: number) => {
    try {
      const body = await request<{ data: Fact[] }>(`/watch/targets/${id}/facts`);
      setFacts(body.data);
    } catch {
      setFacts([]);   // 事实加载失败不阻断资料列表
    }
  }, []);

  const loadTargets = useCallback(async (preferId?: number) => {
    const body = await request<{ data: Target[] }>("/watch/targets");
    setTargets(body.data);
    return body.data;
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const list = await loadTargets();
        if (list.length > 0) {
          setActiveId(list[0].id);
          await Promise.all([loadDocs(list[0].id), loadFacts(list[0].id)]);
        }
      } catch (e) {
        setError(e instanceof Error ? e.message : "加载失败，请确认后端已启动");
      } finally {
        setLoading(false);
      }
    })();
  }, [loadDocs, loadFacts, loadTargets]);

  async function selectTarget(id: number) {
    setActiveId(id);
    setError("");
    try {
      await Promise.all([loadDocs(id), loadFacts(id)]);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载文档失败");
    }
  }

  async function refreshActive(id: number) {
    await Promise.all([loadDocs(id), loadFacts(id)]);
  }

  async function latestJob(id: number): Promise<Job | null> {
    const body = await request<{ data: Job[] }>(`/watch/jobs?target_id=${id}&limit=1`);
    return body.data[0] ?? null;
  }

  // 抓取是后台任务：轮询本次 job 的状态，结束后立即停止，不再固定等满
  async function pollAfterRun(id: number, baselineJobId: number) {
    setRunning(id);
    try {
      for (let i = 0; i < 40; i++) {
        await new Promise((resolve) => setTimeout(resolve, 2000));
        const job = await latestJob(id);
        if (job && job.id > baselineJobId && job.status !== "running") {
          setNotice(
            `抓取完成：新增 ${job.created_count}，跳过 ${job.skipped_count}` +
              (job.failed_count ? `，失败 ${job.failed_count}` : ""),
          );
          break;
        }
      }
    } catch {
      // 轮询失败不打断页面，保留当前列表
    } finally {
      setRunning(null);
      await loadTargets();
      if (activeIdRef.current === id) {
        // 抓取任务里包含公告事实抽取；跳过/失败也要刷新一次事实列表
        await refreshActive(id);
      }
    }
  }

  async function handleAdd(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setNotice("");
    try {
      const created = await request<{ data: Target }>("/watch/targets", {
        method: "POST",
        body: JSON.stringify({
          code: form.code.trim(),
          name: form.name.trim(),
          interval_minutes: form.interval_minutes,
        }),
      });
      setForm(emptyForm);
      await loadTargets();
      setActiveId(created.data.id);
      await request(`/watch/targets/${created.data.id}/run`, { method: "POST" });
      await refreshActive(created.data.id);
      void pollAfterRun(created.data.id, 0);
    } catch (e) {
      setError(e instanceof Error ? e.message : "添加失败");
    }
  }

  async function handleRun(id: number) {
    setError("");
    setNotice("");
    try {
      const baseline = (await latestJob(id))?.id ?? 0; // 先记下当前最新任务，轮询只看比它新的
      await request(`/watch/targets/${id}/run`, { method: "POST" });
      void pollAfterRun(id, baseline);
    } catch (e) {
      setError(e instanceof Error ? e.message : "触发抓取失败");
    }
  }

  async function handleToggle(target: Target) {
    try {
      await request(`/watch/targets/${target.id}`, {
        method: "PATCH",
        body: JSON.stringify({ enabled: !target.enabled }),
      });
      await loadTargets();
    } catch (e) {
      setError(e instanceof Error ? e.message : "更新失败");
    }
  }

  async function handleDelete(id: number) {
    try {
      await request(`/watch/targets/${id}`, { method: "DELETE" });
      const list = await loadTargets();
      const next = list.find((item) => item.id !== id);
      if (next) {
        setActiveId(next.id);
        await refreshActive(next.id);
      } else {
        setActiveId(null);
        setDocs([]);
        setFacts([]);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "删除失败");
    }
  }

  const active = targets.find((item) => item.id === activeId) ?? null;

  return (
    <div className="mx-auto min-h-screen max-w-6xl px-6 py-8">
      <header className="mb-6 flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-bold text-gray-900">盯盘</h1>
          <p className="mt-1 text-sm text-gray-500">
            添加股票后，后台会按设定频率抓取研报与公告，并把公告抽取成带原文引用的结构化事实；
            主对话通过 get_stock_facts 只读查询，不把公告全文塞进上下文。
          </p>
        </div>
        <Link href="/" className="text-sm text-gray-500 hover:text-gray-900">
          返回对话
        </Link>
      </header>

      <form onSubmit={handleAdd} className="mb-5 flex flex-wrap items-center gap-2 rounded-2xl border border-gray-200 bg-white p-3 shadow-sm">
        <input
          value={form.code}
          onChange={(e) => setForm((f) => ({ ...f, code: e.target.value.replace(/\D/g, "").slice(0, 6) }))}
          placeholder="股票代码，如 603259"
          className="h-10 w-44 rounded-xl border border-gray-200 px-3 text-sm outline-none focus:border-red-400"
        />
        <input
          value={form.name}
          onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
          placeholder="股票名称，如 药明康德"
          className="h-10 w-48 rounded-xl border border-gray-200 px-3 text-sm outline-none focus:border-red-400"
        />
        <select
          value={form.interval_minutes}
          onChange={(e) => setForm((f) => ({ ...f, interval_minutes: Number(e.target.value) }))}
          className="h-10 rounded-xl border border-gray-200 px-3 text-sm outline-none focus:border-red-400"
        >
          {INTERVALS.map((item) => (
            <option key={item.value} value={item.value}>
              {item.label}
            </option>
          ))}
        </select>
        <button
          type="submit"
          disabled={form.code.length !== 6 || !form.name.trim()}
          className="h-10 rounded-xl bg-red-500 px-5 text-sm font-medium text-white transition-colors hover:bg-red-600 disabled:cursor-not-allowed disabled:bg-gray-300"
        >
          添加并抓取
        </button>
      </form>

      {error && <div className="mb-4 rounded-xl bg-red-50 px-4 py-2 text-sm text-red-600">{error}</div>}
      {notice && <div className="mb-4 rounded-xl bg-green-50 px-4 py-2 text-sm text-green-700">{notice}</div>}

      <div className="grid gap-4 md:grid-cols-[320px_1fr]">
        <aside className="space-y-2">
          {loading && <div className="text-sm text-gray-400">加载中…</div>}
          {!loading && targets.length === 0 && (
            <div className="rounded-2xl border border-dashed border-gray-300 p-6 text-center text-sm text-gray-400">
              还没有盯盘目标
            </div>
          )}
          {targets.map((target) => {
            const isActive = target.id === activeId;
            const isRunning = running === target.id;
            return (
              <div
                key={target.id}
                onClick={() => void selectTarget(target.id)}
                className={`cursor-pointer rounded-2xl border bg-white p-4 shadow-sm transition-colors ${
                  isActive ? "border-red-400" : "border-gray-200 hover:border-gray-300"
                }`}
              >
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span className={`size-2 rounded-full ${target.enabled ? "bg-green-500" : "bg-gray-300"}`} />
                    <span className="font-medium text-gray-900">{target.name}</span>
                    <span className="text-xs text-gray-400">{target.code}</span>
                  </div>
                  {isRunning && <span className="text-xs text-red-500">抓取中…</span>}
                </div>
                <div className="mt-2 text-xs text-gray-500">
                  每 {INTERVALS.find((item) => item.value === target.interval_minutes)?.label ?? `${target.interval_minutes} 分钟`}
                  · 上次 {formatTime(target.last_run_at)}
                </div>
                <div className="mt-3 flex gap-2" onClick={(e) => e.stopPropagation()}>
                  <button
                    onClick={() => void handleRun(target.id)}
                    disabled={isRunning}
                    className="rounded-lg bg-gray-900 px-3 py-1 text-xs text-white hover:bg-gray-700 disabled:bg-gray-300"
                  >
                    立即抓取
                  </button>
                  <button
                    onClick={() => void handleToggle(target)}
                    className="rounded-lg border border-gray-200 px-3 py-1 text-xs text-gray-600 hover:bg-gray-50"
                  >
                    {target.enabled ? "暂停" : "启用"}
                  </button>
                  <button
                    onClick={() => void handleDelete(target.id)}
                    className="rounded-lg border border-gray-200 px-3 py-1 text-xs text-red-500 hover:bg-red-50"
                  >
                    删除
                  </button>
                </div>
              </div>
            );
          })}
        </aside>

        <section className="rounded-2xl border border-gray-200 bg-white shadow-sm">
          <div className="flex items-center justify-between border-b border-gray-100 px-5 py-3">
            <h2 className="text-sm font-medium text-gray-900">
              {active ? `${active.name} 的结构化事实与资料` : "选择左侧股票查看资料"}
            </h2>
            <button
              type="button"
              onClick={() => active && void refreshActive(active.id)}
              className="text-xs text-gray-500 hover:text-gray-900"
            >
              刷新
            </button>
          </div>

          {/* 公告抽取的结构化事实（主 Agent 通过 get_stock_facts 读取） */}
          <div className="border-b border-gray-100">
            <div className="flex items-center justify-between bg-gray-50/60 px-5 py-2">
              <span className="text-xs font-medium text-gray-500">公告结构化事实</span>
              <span className="text-[11px] text-gray-400">{facts.length} 条</span>
            </div>
            <div className="max-h-[360px] divide-y divide-gray-50 overflow-y-auto">
              {facts.length === 0 && (
                <div className="px-5 py-8 text-center text-xs text-gray-400">
                  {active
                    ? "暂无结构化事实：抓取公告后自动抽取；程序性公告不会进入事实层。"
                    : "—"}
                </div>
              )}
              {facts.map((fact) => {
                const pctParts: string[] = [];
                if (fact.yoy_pct != null) pctParts.push(`同比 ${fact.yoy_pct > 0 ? "+" : ""}${fact.yoy_pct}%`);
                if (fact.qoq_pct != null) pctParts.push(`环比 ${fact.qoq_pct > 0 ? "+" : ""}${fact.qoq_pct}%`);
                return (
                  <div key={fact.id} className="px-5 py-3">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="rounded bg-indigo-50 px-1.5 py-0.5 text-[10px] text-indigo-600">
                        {fact.event_label ?? fact.event_type}
                      </span>
                      {fact.period && (
                        <span className="rounded bg-gray-100 px-1.5 py-0.5 text-[10px] text-gray-600">
                          {fact.period}{fact.period_basis ? ` · ${fact.period_basis}` : ""}
                        </span>
                      )}
                      <span className="ml-auto text-[11px] text-gray-400">
                        {formatTime(fact.published_at)}
                      </span>
                    </div>
                    <p className="mt-1.5 text-sm leading-5 text-gray-800">{fact.summary}</p>
                    {(fact.metric || fact.value != null) && (
                      <p className="mt-1 text-xs text-gray-600">
                        {fact.metric ?? "数值"}：
                        {fact.value != null ? `${fact.value}${fact.unit ?? ""}` : "—"}
                        {pctParts.length > 0 ? `（${pctParts.join("，")}）` : ""}
                      </p>
                    )}
                    <details className="mt-1.5 text-xs">
                      <summary className="cursor-pointer text-gray-400">原文引用与来源</summary>
                      <blockquote className="mt-1.5 rounded-lg bg-gray-50 px-3 py-2 text-[11px] leading-5 text-gray-600">
                        {fact.evidence_quote}
                      </blockquote>
                      <a
                        href={fact.source_url}
                        target="_blank"
                        rel="noreferrer"
                        className="mt-1 block truncate text-[11px] text-blue-600 hover:underline"
                      >
                        {fact.source_title ?? fact.source_url}
                      </a>
                    </details>
                  </div>
                );
              })}
            </div>
          </div>

          {/* 原始资料（保留用于审计与原文核验，不作为主对话默认上下文） */}
          <div className="flex items-center justify-between bg-gray-50/60 px-5 py-2">
            <span className="text-xs font-medium text-gray-500">原始资料（研报 / 公告原文）</span>
            <span className="text-[11px] text-gray-400">{docs.length} 篇</span>
          </div>
          <div className="max-h-[360px] divide-y divide-gray-50 overflow-y-auto">
            {docs.length === 0 && (
              <div className="px-5 py-8 text-center text-sm text-gray-400">
                {active ? "暂无资料，点「立即抓取」试试" : "—"}
              </div>
            )}
            {docs.map((doc) => {
              const isNotice = doc.doc_type ? doc.doc_type === "notice" : doc.url.includes("/notices/");
              return (
                <a
                  key={doc.id}
                  href={doc.url}
                  target="_blank"
                  rel="noreferrer"
                  className="block px-5 py-3 transition-colors hover:bg-gray-50"
                >
                  <div className="flex items-start gap-2">
                    <span
                      className={`mt-0.5 shrink-0 rounded px-1.5 py-0.5 text-[10px] ${
                        isNotice ? "bg-amber-50 text-amber-600" : "bg-blue-50 text-blue-600"
                      }`}
                    >
                      {isNotice ? "公告" : "研报"}
                    </span>
                    <span className="text-sm leading-5 text-gray-800">{doc.title}</span>
                  </div>
                  <div className="mt-1 pl-10 text-xs text-gray-400">
                    {doc.publisher ?? "未知来源"} · {formatTime(doc.published_at)}
                  </div>
                </a>
              );
            })}
          </div>
        </section>
      </div>
    </div>
  );
}
