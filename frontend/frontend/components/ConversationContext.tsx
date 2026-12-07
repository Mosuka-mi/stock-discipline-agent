"use client";
import { createContext, useContext, useEffect, useState } from "react";
import { AUTH_HEADERS } from "@/lib/auth";

export type ChatItem = { id: number; title: string };

type ConversationCtx = {
  chats: ChatItem[];          // 侧边栏会话列表
  chatId: number | null;      // 当前选中的会话
  chatTitle: string;          // 顶栏标题
  handleNewChat: () => void;  // 仅重置选中态，真正建会话推迟到首次发消息
  handleSelectChat: (c: ChatItem) => void;
  handleDeleteChat: (cid: number) => Promise<void>; // 删除会话；若删的是当前会话则回到"新对话"
  ensureConversation: (title?: string) => Promise<number | null>; // 首次发消息前确保有会话 id
};

const Ctx = createContext<ConversationCtx | null>(null);

export function ConversationProvider({ children }: { children: React.ReactNode }) {
  const [chats, setChats] = useState<ChatItem[]>([]);
  const [chatId, setChatId] = useState<number | null>(null);
  const [chatTitle, setChatTitle] = useState("新对话");

  // 刷新会话列表（两个页面打开都会拉一次，保证侧边栏有数据）
  const refreshChats = async () => {
    const r = await fetch("http://localhost:8000/api/conversations", {
      headers: { ...AUTH_HEADERS },
    });
    const data = await r.json();
    setChats(data.data ?? []);
  };

  useEffect(() => {
    refreshChats().catch((e) => console.error("加载会话列表失败", e));
  }, []);

  // 新建对话：只重置选中状态，不立即建会话（避免产生空会话）
  const handleNewChat = () => {
    setChatId(null);
    setChatTitle("新对话");
  };

  const handleSelectChat = (c: ChatItem) => {
    setChatId(c.id);
    setChatTitle(c.title);
  };

  // 删除会话：成功才刷新列表；若删的是当前打开的会话，回到"新对话"（chat.tsx 会随之清空消息区）
  const handleDeleteChat = async (cid: number) => {
    try {
      const r = await fetch(`http://localhost:8000/api/conversations/${cid}`, {
        method: "DELETE",
        headers: { ...AUTH_HEADERS },
      });
      if (!r.ok) {
        console.error("删除会话失败", r.status);
        return;
      }
      if (chatId === cid) {
        setChatId(null);
        setChatTitle("新对话");
      }
      await refreshChats();
    } catch (e) {
      console.error("删除会话失败", e);
    }
  };

  // 首次发消息前调用：已有会话则复用 id，否则用首条消息生成标题创建会话
  const ensureConversation = async (title?: string): Promise<number | null> => {
    if (chatId !== null) return chatId;
    try {
      const r = await fetch("http://localhost:8000/api/conversations", {
        method: "POST",
        headers: { "Content-Type": "application/json", ...AUTH_HEADERS },
        body: JSON.stringify({ title: title ?? "新对话" }),
      });
      const data = await r.json();
      const id = data.data?.id ?? null;
      if (id) {
        setChatId(id);
        setChatTitle(title ?? "新对话"); // 顶栏同步更新为标题
        await refreshChats(); // 侧边栏立刻出现新会话
      }
      return id;
    } catch (e) {
      console.error("创建会话失败", e);
      return null;
    }
  };

  return (
    <Ctx.Provider
      value={{ chats, chatId, chatTitle, handleNewChat, handleSelectChat, handleDeleteChat, ensureConversation }}
    >
      {children}
    </Ctx.Provider>
  );
}

export function useConversations() {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error("useConversations 必须在 ConversationProvider 内使用");
  return ctx;
}