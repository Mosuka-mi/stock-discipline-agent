"use client";
import Chat from "@/components/chat";
import Sidebar from "@/components/Sidebar";
import Navbar from "@/components/navbar";
import { useConversations } from "@/components/ConversationContext";
import { useState } from "react";

export default function Home() {
  // 会话相关状态全部来自全局 Context（两个页面共享同一份数据）
  const { chats, chatId, chatTitle, handleNewChat, handleSelectChat, handleDeleteChat } = useConversations();
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);

  const toggleSidebar = () => {
    setIsSidebarOpen(!isSidebarOpen);
  };
  return (
    <>
      <div className={`flex h-screen flex-col transition-all duration-300 ease-in-out ${isSidebarOpen ? 'pl-60' : 'pl-0'}`}>
        <div className="mt-3 flex-shrink-0 flex h-12 items-center">
          <div className={`transition-opacity duration-300 ease-in-out ${isSidebarOpen ? 'pointer-events-none opacity-0' : 'opacity-100'}`}>
            <Navbar toggleSidebar={toggleSidebar} />
          </div>
          <span className={`fixed left-56 top-[22px] z-20 max-w-[360px] truncate text-lg font-bold text-gray-900 transition-transform duration-300 ease-in-out ${isSidebarOpen ? 'translate-x-9' : 'translate-x-0'}`}>
            {chatTitle}
          </span>
        </div>
        <main className="flex-1 overflow-hidden">
          <div className="h-full">
            <Chat />
          </div>
        </main>
      </div>
      <aside className={`fixed top-0 left-0 w-60 h-full transition-all duration-300 ease-in-out ${isSidebarOpen ? 'opacity-100 translate-x-0' : 'opacity-0 -translate-x-full'}`}>
        <Sidebar
          onSelectChat={handleSelectChat}
          onNewChat={handleNewChat}
          onDeleteChat={handleDeleteChat}
          toggleSidebar={toggleSidebar}
          chats={chats}
          chatId={chatId}
        />
      </aside>
    </>
  );
}