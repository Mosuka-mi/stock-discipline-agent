"use client";
import ImportTrades from "@/components/import";
import Sidebar from "@/components/Sidebar";
import Navbar from "@/components/navbar";
import { useConversations } from "@/components/ConversationContext";
import { useState } from "react";
import { useRouter } from "next/navigation";

export default function ImportPage() {
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const { chats, chatId, handleNewChat, handleSelectChat, handleDeleteChat } = useConversations();
  const router = useRouter();
  const toggleSidebar = () => setIsSidebarOpen((o) => !o);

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
            交割单导入
          </span>
        </div>
        <main className="flex-1 overflow-hidden">
          <div className="h-full">
            <ImportTrades />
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
