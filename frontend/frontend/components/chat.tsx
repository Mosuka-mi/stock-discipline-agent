"use client";
import { memo, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { Components } from "react-markdown";
import { useConversations } from "@/components/ConversationContext";
import { AUTH_HEADERS } from "@/lib/auth";
import { API } from "@/lib/api";
import { parseSseFrame, splitSseFrames } from "@/lib/sse";

// 插件数组提到模块作用域：避免每次渲染新建，导致 ReactMarkdown 认为配置变了
const REMARK_PLUGINS = [remarkGfm];

// Markdown 元素样式（Tailwind v4 未装 typography 插件，这里直接映射）
const mdComponents: Components = {
  p: ({ children }) => <p className="mb-3 leading-7 last:mb-0">{children}</p>,
  ul: ({ children }) => <ul className="mb-3 list-disc space-y-1.5 pl-5 last:mb-0">{children}</ul>,
  ol: ({ children }) => <ol className="mb-3 list-decimal space-y-1.5 pl-5 last:mb-0">{children}</ol>,
  li: ({ children }) => <li className="leading-7">{children}</li>,
  h1: ({ children }) => <h1 className="mb-3 mt-5 text-xl font-semibold text-gray-900 first:mt-0">{children}</h1>,
  h2: ({ children }) => <h2 className="mb-2 mt-4 text-lg font-semibold text-gray-900 first:mt-0">{children}</h2>,
  h3: ({ children }) => <h3 className="mb-2 mt-3 text-base font-semibold text-gray-900 first:mt-0">{children}</h3>,
  strong: ({ children }) => <strong className="font-semibold text-gray-900">{children}</strong>,
  a: ({ href, children }) => {
    // 引用图标：🔗 单独渲染成小圆描边，不要下划线，视觉上更像角标
    if (children === "🔗") {
      return (
        <a
          href={href}
          target="_blank"
          rel="noreferrer"
          title="查看来源"
          className="relative -top-[1px] mx-0.5 inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full border border-blue-300 align-middle text-blue-600 no-underline hover:border-blue-500 hover:bg-blue-50"
        >
          {/* 用内联 SVG 而不是 emoji：emoji 会强制彩色渲染，没法变蓝，也居中不准 */}
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
            className="h-2.5 w-2.5"
          >
            <path d="M10 13a5 5 0 0 0 7.07 0l1.41-1.41a5 5 0 0 0-7.07-7.07L10 5.8" />
            <path d="M14 11a5 5 0 0 0-7.07 0l-1.41 1.41a5 5 0 0 0 7.07 7.07L14 18.2" />
          </svg>
        </a>
      );
    }
    return (
      <a href={href} target="_blank" rel="noreferrer" className="break-all text-blue-600 underline">
        {children}
      </a>
    );
  },
  // 行内代码样式；代码块（pre > code）由 pre 的子选择器清零，避免浅灰底压浅灰字
  code: ({ children }) => (
    <code className="rounded bg-gray-200 px-1 py-0.5 text-[13px] text-gray-800">{children}</code>
  ),
  pre: ({ children }) => (
    <pre className="mb-2 overflow-x-auto rounded-lg bg-gray-800 p-3 text-xs text-gray-100 last:mb-0 [&>code]:bg-transparent [&>code]:p-0 [&>code]:text-inherit">
      {children}
    </pre>
  ),
  img: ({ src, alt }) => (
    <img src={src} alt={alt ?? ""} className="my-2 max-w-full rounded-lg" />
  ),
  blockquote: ({ children }) => (
    <blockquote className="mb-2 border-l-4 border-gray-300 pl-3 text-gray-600 last:mb-0">
      {children}
    </blockquote>
  ),
  table: ({ children }) => (
    <div className="mb-2 overflow-x-auto last:mb-0">
      <table className="min-w-full border-collapse text-xs">{children}</table>
    </div>
  ),
  th: ({ children }) => (
    <th className="border border-gray-300 bg-gray-200 px-2 py-1 text-left font-medium">{children}</th>
  ),
  td: ({ children }) => <td className="border border-gray-300 px-2 py-1">{children}</td>,
  hr: () => <hr className="my-3 border-gray-300" />,
};

// 内容不变的助手消息直接跳过重解析：流式时只有最后一条在变
const MarkdownContent = memo(function MarkdownContent({ content }: { content: string }) {
  return (
    <ReactMarkdown remarkPlugins={REMARK_PLUGINS} components={mdComponents}>
      {content}
    </ReactMarkdown>
  );
});

type ToolCallEvent = {
  tool_name: string;
  status: string; // success/failed
  latency_ms?: number | null;
  args?: unknown;
  result?: unknown;
};

// 成本与延迟统计：实时来自 SSE usage 事件，历史来自消息接口
type Usage = {
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  latency_ms?: number | null;
  first_token_ms?: number | null;
  llm_calls?: number;
};

// 写操作待确认：模型只提出提案，用户点「确认」才真正落库
type PendingState = "pending" | "executing" | "executed" | "cancelled" | "expired" | "failed";

type PendingAction = {
  pending_action_id: number;
  tool_name: string;
  preview: string;
  args?: unknown;
  state: PendingState;
  result?: unknown;
};

// 后端 SSE 事件：delta=正文片段，tool=一次工具调用，usage=本轮成本统计，
// confirmation=写操作待确认，done=终态（与服务端落库的 status 一致）
type StreamEvent =
  | { type: "delta"; content: string }
  | ({ type: "tool" } & ToolCallEvent)
  | ({ type: "usage" } & Usage)
  | { type: "ping"; stage?: string }
  | { type: "done"; status: string }
  | {
      type: "confirmation";
      pending_action_id: number;
      tool_name: string;
      args?: unknown;
      preview: string;
    };

type Message = {
  id: number;
  role: "user" | "assistant";
  content: string;
  status?: string; // 数据库消息带的状态：streaming/completed/interrupted/failed
  client_msg_id?: string; // 幂等键：重试时沿用原键重发，服务端据此判断是否已落库
  tools?: ToolCallEvent[]; // 本轮调用的工具（只用于展示）
  usage?: Usage | null; // token 用量（实时或历史）
  latency_ms?: number | null; // 端到端耗时（历史消息）
  first_token_ms?: number | null; // 首字延迟（历史消息）
  confirmation?: PendingAction; // 写操作确认卡片（实时来自 SSE，刷新后来自历史接口）
  pending_actions?: {
    id: number;
    tool_name: string;
    preview: string;
    args?: unknown;
    status: PendingState;
    result?: unknown;
  }[]; // 历史接口返回的原始待确认记录
};

// 工具参数/结果可能是对象，也可能是字符串：统一格式化后展示
const prettyJson = (v: unknown) => {
  if (v === undefined || v === null) return "（无）";
  if (typeof v === "string") {
    try {
      return JSON.stringify(JSON.parse(v), null, 2);
    } catch {
      return v;
    }
  }
  try {
    return JSON.stringify(v, null, 2);
  } catch {
    return String(v);
  }
};

export default function Chat() {
  const { chatId, ensureConversation } = useConversations();
  const conversationID = chatId;
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [deepThink, setDeepThink] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  // 标记"本次会话 id 变化由懒创建触发"，跳过历史拉取（新会话本就没历史）
  const skipHistoryRef = useRef(false);
  // 发送中同步守卫：useState 的 loading 双击时是旧值，拦不住
  const sendingRef = useRef(false);
  // 停止生成：持有当前流的 AbortController
  const abortRef = useRef<AbortController | null>(null);
  // 会话切换时：加载该会话的历史消息
  useEffect(() => {
    if (conversationID === null) {
      setMessages([]); // 新建对话：清空，回到欢迎页
      return;
    }
    if (skipHistoryRef.current) {
      skipHistoryRef.current = false;
      return; // 懒创建产生的新 id，消息由 sendMessage 直接管理
    }
    setLoadingHistory(true);
    fetch(`${API}/conversations/${conversationID}/messages`, {
      headers: { ...AUTH_HEADERS },
    })
      .then((r) => r.json())
      .then((data) => {
        const list = (data.data ?? []).map((m: Message) => {
          // 刷新后恢复确认卡片：只取最后一条，同一轮不会并发多个写操作
          const lastPending = (m.pending_actions ?? []).slice(-1)[0];
          return {
            id: m.id,
            role: m.role,
            content: m.content,
            status: m.status,
            client_msg_id: m.client_msg_id,
            tools: m.tools ?? [],
            usage: m.usage ?? null,
            latency_ms: m.latency_ms ?? null,
            first_token_ms: m.first_token_ms ?? null,
            confirmation: lastPending
              ? {
                  pending_action_id: lastPending.id,
                  tool_name: lastPending.tool_name,
                  preview: lastPending.preview,
                  args: lastPending.args,
                  state: lastPending.status,
                  result: lastPending.result,
                }
              : undefined,
          };
        });
        setMessages(list);
      })
      .catch((e) => console.error("加载历史失败", e))
      .finally(() => setLoadingHistory(false));
  }, [conversationID]);

  // 用用户首条消息生成会话标题（压缩空白 + 截断）
  const makeTitle = (text: string) => {
    const t = text.replace(/\s+/g, " ").trim();
    return t.length > 15 ? `${t.slice(0, 15)}…` : t;
  };

  // 给最后一条助手消息打本地状态（断流/请求被拒时用）
  const markLastAssistant = (status: string) => {
    setMessages((prev) => {
      const next = [...prev];
      const last = next[next.length - 1];
      if (last?.role === "assistant" && !last.status) {
        next[next.length - 1] = { ...last, status };
      }
      return next;
    });
  };

  // 流式请求 + 逐字渲染：发送与重试共用同一段，只有 retry 标志不同。
  // 只发本轮问题：历史由服务端从库里重建（失败/中断的答复在服务端统一过滤），
  // 以前前端拼历史会导致两条路径的历史长度不一致，摘要游标对不上
  const streamReply = async (
    cid: number,
    content: string,
    clientKey: string,
    isRetry: boolean,
  ) => {
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const res: Response = await fetch(`${API}/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...AUTH_HEADERS },
        signal: controller.signal, // 用户点"停止"时中断流
        body: JSON.stringify({
          conversation_id: cid,
          client_msg_id: clientKey, // 幂等键：重试沿用同一个 → 服务端可知"这次是不是已落过库"
          retry: isRetry,           // 重试语义：同键已存在时重新生成答复，而不是回 409
          content,
          deepThink,
        }),
      });
      if (!res.ok) {
        console.warn("chat 请求被拒:", res.status);
        markLastAssistant("failed"); // 没拿到流：空占位标失败，用户可以再点重试
        return;
      }
      if (!res.body) return;
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let acc = "";
      let buffer = ""; // SSE 帧边界是 \n\n，网络分块可能把一帧拆开，需要先攒再切

      // 处理一帧（形如 "data: {...}"）
      const handleFrame = (frame: string) => {
        const evt = parseSseFrame<StreamEvent>(frame);
        if (!evt) return; // 不认识的帧直接忽略，不能让解析错误打断流
        if (evt.type === "delta") {
          acc += evt.content;
          // 累积到同一条 assistant 消息，而不是新增
          setMessages((prev) => {
            const next = [...prev];
            next[next.length - 1] = { ...next[next.length - 1], content: acc };
            return next;
          });
        } else if (evt.type === "tool") {
          setMessages((prev) => {
            const next = [...prev];
            const last = next[next.length - 1];
            next[next.length - 1] = { ...last, tools: [...(last.tools ?? []), evt] };
            return next;
          });
        } else if (evt.type === "confirmation") {
          setMessages((prev) => {
            const next = [...prev];
            const last = next[next.length - 1];
            next[next.length - 1] = {
              ...last,
              confirmation: {
                pending_action_id: evt.pending_action_id,
                tool_name: evt.tool_name,
                preview: evt.preview,
                args: evt.args,
                state: "pending",
              },
            };
            return next;
          });
        } else if (evt.type === "done") {
          // 终态事件：与服务端落库的 status 一致（completed/failed）
          markLastAssistant(evt.status);
        } else if (evt.type === "usage") {
          const usage: Usage = {
            prompt_tokens: evt.prompt_tokens,
            completion_tokens: evt.completion_tokens,
            total_tokens: evt.total_tokens,
            latency_ms: evt.latency_ms,
            first_token_ms: evt.first_token_ms,
          };
          setMessages((prev) => {
            const next = [...prev];
            const last = next[next.length - 1];
            next[next.length - 1] = { ...last, usage };
            return next;
          });
        }
      };

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const { frames, rest } = splitSseFrames(buffer);
        buffer = rest;
        frames.forEach(handleFrame);
      }
      // 流结束时先冲出解码器残留字节，再处理最后一帧（没有以 \n\n 收尾）
      buffer += decoder.decode();
      const tail = splitSseFrames(buffer);
      tail.frames.forEach(handleFrame);
      if (tail.rest.trim()) handleFrame(tail.rest);
    } catch (e) {
      if ((e as Error)?.name === "AbortError") {
        // 用户主动停止：与后端 finally 的 interrupted 判定一致
        markLastAssistant("interrupted");
        return;
      }
      console.error("流式请求失败", e);
      markLastAssistant("interrupted"); // 网络断流：与后端 finally 的判定对齐
    } finally {
      abortRef.current = null;
      setLoading(false);
      sendingRef.current = false;
    }
  };

  // 停止生成：中断 HTTP 流；后端检测到断开后会把消息状态落为 interrupted
  const stopGeneration = () => {
    abortRef.current?.abort();
  };

  // 更新某条消息上的确认卡片状态（只改本地，不动流式内容）
  const setConfirmationState = (
    messageId: number,
    patch: Partial<PendingAction>,
  ) => {
    setMessages((prev) =>
      prev.map((m) =>
        m.id === messageId && m.confirmation
          ? { ...m, confirmation: { ...m.confirmation, ...patch } }
          : m,
      ),
    );
  };

  // 确认 / 取消写操作：这是唯一会让写操作真正落库的入口
  const resolveAction = async (
    messageId: number,
    actionId: number,
    mode: "confirm" | "cancel",
  ) => {
    setConfirmationState(messageId, { state: "executing" });
    try {
      const res = await fetch(
        `${API}/actions/${actionId}/${mode}`,
        { method: "POST", headers: { ...AUTH_HEADERS } },
      );
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        throw new Error(data?.detail ?? `HTTP ${res.status}`);
      }
      setConfirmationState(messageId, {
        state: (data?.data?.status ?? "failed") as PendingState,
        result: data?.data?.result,
      });
    } catch (e) {
      setConfirmationState(messageId, {
        state: "failed",
        result: { error: (e as Error).message },
      });
    }
  };

  // 执行结果压成一句话：确认后用户要立刻知道「到底成没成」
  const summarizeAction = (result: unknown) => {
    if (!result || typeof result !== "object") return "已生效";
    const r = result as Record<string, unknown>;
    if (r.error) return `失败：${String(r.error)}`;
    if (typeof r.score === "number") {
      const h = r.holding as { action?: string; quantity?: number; cost_price?: number } | undefined;
      let suffix = "";
      if (h) {
        if (h.action === "missing") suffix = "；无持仓记录，未更新持仓";
        else if (typeof h.quantity === "number") {
          suffix = `；持仓 ${h.quantity} 股`;
          if (typeof h.cost_price === "number") suffix += `，成本 ${h.cost_price}`;
        }
      }
      return `已记录：纪律评分 ${r.score}（${String(r.verdict ?? "")}）${suffix}`;
    }
    if (r.duplicate) return "已存在等价记忆，未重复写入";
    const superseded = Array.isArray(r.superseded)
      ? (r.superseded as { id: number; content: string }[])
      : [];
    if (superseded.length > 0) {
      const first = superseded[0];
      return `已写入；已替换旧记忆 ${superseded.length} 条（#${first.id}「${first.content}」）`;
    }
    if (typeof r.content === "string") return `已生效：${r.content}`;
    return "已生效";
  };

  const sendMessage = async () => {
    const text = input.trim();
    if (!text || sendingRef.current) return;
    sendingRef.current = true;
    setInput("");

    // 首次发消息：还没有会话则懒创建，用首条消息生成标题
    let cid = conversationID;
    if (cid === null) {
      skipHistoryRef.current = true; // 阻止 useEffect 用空历史覆盖下面追加的消息
      cid = await ensureConversation(makeTitle(text));
      if (cid === null) {
        setLoading(false); // 创建失败，不继续
        sendingRef.current = false; // 释放守卫
        return;
      }
    }

    const clientKey = crypto.randomUUID(); // 幂等键：一次发送一个，重试时沿用
    // 追加用户消息 + 占位助手消息
    setMessages((prev) => [
      ...prev,
      { id: Date.now(), role: "user", content: text, client_msg_id: clientKey },
      { id: Date.now() + 1, role: "assistant", content: "" },
    ]);
    setLoading(true);

    // 只提交本轮问题（历史由服务端从库里重建）
    await streamReply(cid, text, clientKey, false);
  };

  // 重试：把最后一条失败/中断的答复重新生成。
  // 沿用原用户消息的幂等键 → 原始请求若已落库，不会多出第二条用户消息（服务端改为重新生成）
  const retryMessage = async () => {
    if (sendingRef.current) return;
    const last = messages[messages.length - 1];
    if (!last || last.role !== "assistant" || (last.status !== "interrupted" && last.status !== "failed")) return;
    if (conversationID === null) return;

    // 找到这条答复对应的用户消息（往前最近的一条 user）
    let idx = -1;
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].role === "user") { idx = i; break; }
    }
    if (idx < 0) return;
    const clientKey = messages[idx].client_msg_id;
    if (!clientKey) return; // 幂等键上线前的老消息：没有键无法安全重试（否则会重复插入用户消息）

    sendingRef.current = true;
    // 追加新的助手气泡；旧气泡保留 —— 与库里"追加不改写"的历史一致
    setMessages((prev) => [...prev, { id: Date.now(), role: "assistant", content: "" }]);
    setLoading(true);

    // 重发原问题（历史由服务端从库里重建；失败/中断的答复在服务端统一过滤）
    await streamReply(conversationID, messages[idx].content, clientKey, true);
  };

  // 输入框 + 功能按钮（复用）
  const inputArea = (
    <div className="mx-auto flex w-full max-w-4xl flex-col gap-2">
      <div className="rounded-3xl border border-gray-200 bg-white p-3 shadow-sm transition-colors focus-within:border-gray-300">
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && sendMessage()}
          placeholder="给交易纪律分析 Agent 发送消息"
          aria-label="消息输入框"
          className="w-full bg-transparent px-1 py-2 text-sm outline-none placeholder:text-gray-400"
        />
        <div className="mt-1 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
        <button
          type="button"
          aria-pressed={deepThink}
          onClick={() => setDeepThink(!deepThink)}
          className={`flex h-8 cursor-pointer items-center gap-1.5 rounded-full border px-3 text-xs font-medium transition-colors ${deepThink
            ? "border-blue-500 bg-blue-50 text-blue-600"
            : "border-gray-200 bg-gray-50 text-gray-500 hover:bg-gray-100 hover:text-gray-700"
            }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.6} stroke="currentColor" className="size-3.5" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" d="M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0 3.181 3.183a8.25 8.25 0 0 0 13.803-3.7M4.031 9.865a8.25 8.25 0 0 1 13.803-3.7l3.181 3.182m0-4.991v4.99" />
          </svg>
              深度思考
            </button>
          </div>

          {/* 右侧发送 / 停止 */}
          {loading ? (
            <button
              type="button"
              aria-label="停止生成"
              onClick={stopGeneration}
              title="停止生成"
              className="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full bg-gray-700 text-white hover:bg-gray-800"
            >
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" className="size-4" aria-hidden="true">
                <rect x="6" y="6" width="12" height="12" rx="2" />
              </svg>
            </button>
          ) : (
            <button
              type="button"
              aria-label="发送消息"
              onClick={sendMessage}
              title="发送"
              className="flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full bg-blue-500 text-white hover:bg-blue-600"
            >
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" className="size-5" aria-hidden="true">
                <path d="M3.478 2.404a.75.75 0 0 0-.926.941l2.432 7.905H13.5a.75.75 0 0 1 0 1.5H4.984l-2.432 7.905a.75.75 0 0 0 .926.94 60.519 60.519 0 0 0 18.445-8.986.75.75 0 0 0 0-1.218A60.517 60.517 0 0 0 3.478 2.404Z" />
              </svg>
            </button>
          )}
        </div>
      </div>

      <p className="text-center text-xs text-gray-400">内容由 AI 生成，请仔细甄别</p>
    </div>
  );

  // 欢迎页条件：还没建会话，或新建的空会话
  const isNewChat = conversationID === null || (messages.length === 0 && !loadingHistory);

  // 重试按钮条件：最后一条是失败/中断的助手消息，且能找到带幂等键的用户消息
  const lastMsg = messages[messages.length - 1];
  const lastUserKey = [...messages].reverse().find((m) => m.role === "user")?.client_msg_id;
  const canRetry =
    !loading &&
    lastMsg?.role === "assistant" &&
    (lastMsg.status === "interrupted" || lastMsg.status === "failed") &&
    !!lastUserKey;

  return (
    <div className="flex h-full flex-col">
      {isNewChat ? (
        <div className="flex flex-1 flex-col items-center justify-center px-6">
          {/* Logo + 问候语 横向并排居中 */}
          <div className="flex items-center justify-center gap-3">
            <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" fill="none" className="size-12">
              <defs>
                <linearGradient id="logoRedChat" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0%" stopColor="#f87171" />
                  <stop offset="100%" stopColor="#dc2626" />
                </linearGradient>
              </defs>
              <rect x="4" y="4" width="40" height="40" rx="13" fill="url(#logoRedChat)" />
              <path d="M13 31 L20 25 L25 28 L33 19" stroke="#ffffff" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
              <path d="M33 20 L33 12" stroke="#ffffff" strokeWidth="3" strokeLinecap="round" />
              <path d="M28 15 L33 12 M38 15 L33 12" stroke="#ffffff" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            <h1 className="text-xl font-medium text-gray-800">
              有什么我能帮你的吗？
            </h1>
          </div>
          <div className="mt-8 flex w-full justify-center">{inputArea}</div>
        </div>
      ) : (
        <>
          {/* 消息列表 - 在主视口居中 */}
          <div className="flex-1 overflow-y-auto">
            <div className="flex min-h-full flex-col items-center">
              <div className="mx-auto w-full max-w-4xl space-y-6 px-6 py-8">
                {loadingHistory && (
                  <p className="py-4 text-center text-sm text-gray-400">加载中…</p>
                )}
                {messages.map((m, i) => {
                  const isLast = i === messages.length - 1;
                  const confirmation = m.confirmation;
                  const note =
                    m.role === "assistant" && (m.status === "interrupted" || m.status === "failed")
                      ? m.status === "interrupted"
                        ? "已中断（内容保存在断开处）"
                        : "生成失败"
                      : null;
                  const thinking =
                    m.role === "assistant" && !m.content && (loading || m.status === "streaming");
                  // 实时看 SSE usage，刷新后看消息字段
                  const latency = m.latency_ms ?? m.usage?.latency_ms;
                  const ttft = m.first_token_ms ?? m.usage?.first_token_ms;
                  return (
                    <div
                      key={m.id}
                      className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}
                    >
                      {m.role === "user" ? (
                        <div className="max-w-[80%] whitespace-pre-wrap break-words rounded-2xl bg-gray-100 px-4 py-2.5 text-sm leading-7 text-gray-900">
                          {m.content}
                        </div>
                      ) : (
                        <div className="w-full text-[15px] leading-7 text-gray-800">
                          {m.tools && m.tools.length > 0 && (
                            <div className="mb-3 space-y-2">
                              {m.tools.map((t, ti) => (
                                <details
                                  key={ti}
                                  className="rounded-lg border border-gray-200 bg-gray-50 text-xs"
                                >
                                  <summary className="flex cursor-pointer select-none items-center gap-2 px-3 py-2 text-gray-500">
                                    <span className="font-medium text-gray-700">{t.tool_name}</span>
                                    <span
                                      className={
                                        t.status === "success" ? "text-green-600" : "text-red-500"
                                      }
                                    >
                                      {t.status === "success" ? "成功" : "失败"}
                                    </span>
                                    {typeof t.latency_ms === "number" && (
                                      <span className="ml-auto text-gray-400">
                                        {(t.latency_ms / 1000).toFixed(2)}s
                                      </span>
                                    )}
                                  </summary>
                                  <div className="space-y-2 border-t border-gray-200 px-3 py-2">
                                    <div>
                                      <div className="mb-0.5 text-gray-400">参数</div>
                                      <pre className="overflow-x-auto whitespace-pre-wrap break-all rounded bg-white p-2 text-[11px] leading-5 text-gray-700">
                                        {prettyJson(t.args)}
                                      </pre>
                                    </div>
                                    <div>
                                      <div className="mb-0.5 text-gray-400">结果</div>
                                      <pre className="overflow-x-auto whitespace-pre-wrap break-all rounded bg-white p-2 text-[11px] leading-5 text-gray-700">
                                        {prettyJson(t.result)}
                                      </pre>
                                    </div>
                                  </div>
                                </details>
                              ))}
                            </div>
                          )}
                          {thinking ? (
                            <span className="text-gray-400">
                              {m.status === "streaming" ? "生成中…" : "思考中…"}
                            </span>
                          ) : (
                            <MarkdownContent content={m.content} />
                          )}
                          {confirmation && (
                            <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2.5 text-sm">
                              <div className="mb-1 flex items-center gap-2">
                                <span className="font-medium text-amber-900">写操作待确认</span>
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[11px] text-amber-700">
                                  {confirmation.tool_name}
                                </span>
                              </div>
                              <p className="text-amber-900">{confirmation.preview}</p>
                              {(confirmation.state === "pending" ||
                                confirmation.state === "executing") && (
                                <div className="mt-2 flex gap-2">
                                  <button
                                    type="button"
                                    disabled={confirmation.state === "executing"}
                                    onClick={() =>
                                      resolveAction(m.id, confirmation.pending_action_id, "confirm")
                                    }
                                    className="cursor-pointer rounded-lg bg-blue-500 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-600 disabled:cursor-not-allowed disabled:opacity-60"
                                  >
                                    {confirmation.state === "executing" ? "执行中…" : "确认执行"}
                                  </button>
                                  <button
                                    type="button"
                                    disabled={confirmation.state === "executing"}
                                    onClick={() =>
                                      resolveAction(m.id, confirmation.pending_action_id, "cancel")
                                    }
                                    className="cursor-pointer rounded-lg border border-gray-300 bg-white px-3 py-1.5 text-xs text-gray-600 hover:bg-gray-50 disabled:cursor-not-allowed disabled:opacity-60"
                                  >
                                    取消
                                  </button>
                                </div>
                              )}
                              {confirmation.state === "executed" && (
                                <p className="mt-2 text-emerald-700">
                                  {summarizeAction(confirmation.result)}
                                </p>
                              )}
                              {confirmation.state === "cancelled" && (
                                <p className="mt-2 text-gray-500">已取消，未写入任何数据。</p>
                              )}
                              {confirmation.state === "expired" && (
                                <p className="mt-2 text-gray-500">
                                  已过期（超过 10 分钟），请重新发起。
                                </p>
                              )}
                              {confirmation.state === "failed" && (
                                <p className="mt-2 text-red-600">
                                  {summarizeAction(confirmation.result)}
                                </p>
                              )}
                            </div>
                          )}
                          {note && (
                            <span className="mt-2 flex items-center gap-2 text-xs text-gray-400">
                              {note}
                              {isLast && canRetry && (
                                <button
                                  type="button"
                                  onClick={retryMessage}
                                  className="cursor-pointer text-blue-500 hover:underline"
                                >
                                  重试
                                </button>
                              )}
                            </span>
                          )}
                          {(typeof latency === "number" || typeof m.usage?.total_tokens === "number") && (
                            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-gray-400">
                              {typeof latency === "number" && <span>耗时 {(latency / 1000).toFixed(2)}s</span>}
                              {typeof ttft === "number" && <span>首字 {(ttft / 1000).toFixed(2)}s</span>}
                              {typeof m.usage?.total_tokens === "number" && (
                                <span>
                                  {m.usage.total_tokens.toLocaleString()} tokens
                                  {typeof m.usage.prompt_tokens === "number" &&
                                    typeof m.usage.completion_tokens === "number" &&
                                    `（输入 ${m.usage.prompt_tokens.toLocaleString()} / 输出 ${m.usage.completion_tokens.toLocaleString()}）`}
                                </span>
                              )}
                            </div>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>

          {/* 输入区域 - 底部固定宽度 */}
          <div className="flex shrink-0 items-center justify-center px-3 pb-4 sm:px-6 sm:pb-6">
            {inputArea}
          </div>
        </>
      )}
    </div>
  );
}