"use client";
import { useEffect, useState } from "react";
import Sidebar from "@/components/Sidebar";
import Navbar from "@/components/navbar";
import { useConversations } from "@/components/ConversationContext";
import { useRouter } from "next/navigation";
import { AUTH_HEADERS } from "@/lib/auth";

const API = "http://localhost:8000/api";

type Memory = {
  id: number;
  content: string;
  category: string;
  created_at: string;
  last_used_at: string | null;
  source_conversation_id: number | null;
};

const CATEGORY: Record<string, { label: string; className: string }> = {
  preference: { label: "偏好", className: "border-blue-200 bg-blue-50 text-blue-600" },
  fact: { label: "事实", className: "border-green-200 bg-green-50 text-green-600" },
  goal: { label: "目标", className: "border-amber-200 bg-amber-50 text-amber-600" },
  reflection: { label: "复盘", className: "border-purple-200 bg-purple-50 text-purple-600" },
  other: { label: "其他", className: "border-gray-200 bg-gray-100 text-gray-600" },
};

// "2026-11-16T23:52:44.578651" → "2026-11-16 23:52"
const fmt = (s: string | null) => (s ? s.replace("T", " ").slice(0, 16) : "");

export default function MemoriesPage() {
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const [items, setItems] = useState<Memory[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const { chats, chatId, handleNewChat, handleSelectChat, handleDeleteChat } = useConversations();
  const router = useRouter();
  const toggleSidebar = () => setIsSidebarOpen((o) => !o);

  const goToChat = (c?: { id: number; title: string }) => {
    if (c) handleSelectChat(c);
    router.push("/");
  };

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const r = await fetch(`${API}/memories`, { headers: { ...AUTH_HEADERS } });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = await r.json();
      setItems(data.data ?? []);
    } catch (e) {
      console.error("加载记忆失败", e);
      setError("加载失败，请确认后端已启动。");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, []);

  const remove = async (id: number) => {
    if (!window.confirm("删除这条长期记忆？删除后 Agent 将不再记得它。")) return;
    try {
      const r = await fetch(`${API}/memories/${id}`, {
        method: "DELETE",
        headers: { ...AUTH_HEADERS },
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      setItems((prev) => prev.filter((m) => m.id !== id));
    } catch (e) {
      console.error("删除记忆失败", e);
      setError("删除失败，请稍后重试。");
    }
  };

  return (
    <>
      <div
        className={`flex h-screen flex-col transition-all duration-300 ease-in-out ${
          isSidebarOpen ? "pl-60" : "pl-0"
        }`}
      >
        <div className="mt-3 flex h-12 flex-shrink-0 items-center">
          <div
            className={`transition-opacity duration-300 ease-in-out ${
              isSidebarOpen ? "pointer-events-none opacity-0" : "opacity-100"
            }`}
          >
            <Navbar toggleSidebar={toggleSidebar} />
          </div>
          <span
            className={`fixed left-56 top-[22px] z-20 max-w-[360px] truncate text-lg font-bold text-gray-900 transition-transform duration-300 ease-in-out ${
              isSidebarOpen ? "translate-x-9" : "translate-x-0"
            }`}
          >
            长期记忆
          </span>
        </div>

        <main className="flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-2xl px-6 py-8">
            <div className="flex items-end justify-between">
              <div>
                <h1 className="text-xl font-semibold text-gray-900">长期记忆</h1>
                <p className="mt-1 text-sm text-gray-500">
                  Agent 会在相关对话中自动召回这些信息；不相关的对话不会注入。
                </p>
              </div>
              <span className="text-sm text-gray-400">{items.length} 条</span>
            </div>

            {error && (
              <div className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-600">
                {error}
              </div>
            )}

            {loading ? (
              <p className="py-12 text-center text-sm text-gray-400">加载中…</p>
            ) : items.length === 0 ? (
              <div className="mt-10 rounded-xl border border-dashed border-gray-300 py-16 text-center">
                <p className="text-sm text-gray-500">还没有长期记忆</p>
                <p className="mt-1 text-xs text-gray-400">
                  在对话里告诉 Agent 你的偏好、目标或长期事实，它会自动记下来。
                </p>
              </div>
            ) : (
              <div className="mt-6 space-y-3">
                {items.map((m) => {
                  const cat = CATEGORY[m.category] ?? CATEGORY.other;
                  return (
                    <div
                      key={m.id}
                      className="group rounded-xl border border-gray-200 bg-white p-4 shadow-sm transition-colors hover:border-gray-300"
                    >
                      <div className="flex items-center justify-between gap-3">
                        <div className="flex items-center gap-2">
                          <span className={`rounded-full border px-2 py-0.5 text-xs ${cat.className}`}>
                            {cat.label}
                          </span>
                          <span className="text-xs text-gray-400">#{m.id}</span>
                        </div>
                        <button
                          type="button"
                          onClick={() => remove(m.id)}
                          className="cursor-pointer rounded-md px-2 py-1 text-xs text-gray-400 opacity-0 transition-all hover:bg-red-50 hover:text-red-500 group-hover:opacity-100"
                        >
                          删除
                        </button>
                      </div>
                      <p className="mt-2 text-sm leading-relaxed text-gray-800">{m.content}</p>
                      <p className="mt-2 text-xs text-gray-400">
                        创建于 {fmt(m.created_at)}
                        {m.last_used_at
                          ? ` · 最近召回 ${fmt(m.last_used_at)}`
                          : " · 尚未被召回"}
                      </p>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </main>
      </div>

      <aside
        className={`fixed top-0 left-0 h-full w-60 transition-all duration-300 ease-in-out ${
          isSidebarOpen ? "translate-x-0 opacity-100" : "-translate-x-full opacity-0"
        }`}
      >
        <Sidebar
          onSelectChat={goToChat}
          onNewChat={() => {
            handleNewChat();
            router.push("/");
          }}
          onDeleteChat={handleDeleteChat}
          toggleSidebar={toggleSidebar}
          chats={chats}
          chatId={chatId}
        />
      </aside>
    </>
  );
}
