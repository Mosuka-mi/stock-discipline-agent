"use client";
import Portfolio from "@/components/portfolio";
import Sidebar from "@/components/Sidebar";
import Navbar from "@/components/navbar";
import { useConversations } from "@/components/ConversationContext";
import { useState } from "react";
import { useRouter } from "next/navigation";

export default function PortfolioPage() {
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  // 同一份全局会话数据：持仓页侧边栏也显示历史、新建会话
  const { chats, chatId, handleNewChat, handleSelectChat, handleDeleteChat } = useConversations();
  const router = useRouter();
  const toggleSidebar = () => setIsSidebarOpen((o) => !o);

  // 持仓页里点历史会话/新建 → 跳到首页聊天，由 Context 更新选中
  const goToChat = (c?: { id: number; title: string }) => {
    if (c) handleSelectChat(c);
    router.push("/");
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
            我的持仓
          </span>
        </div>
        <main className="flex-1 overflow-hidden">
          <div className="h-full">
            <Portfolio />
          </div>
        </main>
        <footer></footer>
      </div>
      <aside
        className={`
  fixed top-0 left-0 w-60 h-full
  transition-all duration-300 ease-in-out
  ${isSidebarOpen ? "opacity-100 translate-x-0" : "opacity-0 -translate-x-full"}
`}
      >
        <Sidebar
          onSelectChat={goToChat}
          onNewChat={() => {
            handleNewChat(); // 先创建新会话，再跳回首页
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