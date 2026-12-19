"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";

type ChatItem = {
  id: number;
  title: string;
};

export default function Sidebar({
  onSelectChat,
  onNewChat,
  onDeleteChat,
  toggleSidebar,
  chats,
  chatId,
}: {
  onSelectChat: (chat: ChatItem) => void;
  onNewChat: () => void;
  onDeleteChat: (cid: number) => void;
  toggleSidebar: () => void;
  chats: ChatItem[];
  chatId: number | null;
}) {
  const pathname = usePathname(); // 当前路径做高亮判断

  return (
    <div className="flex h-full w-60 flex-col border-r border-gray-200/80 bg-white shadow-sm">
      {/* 顶部工具栏 */}
      <div className="flex h-14 items-center justify-between border-b border-gray-100 px-3">
        <div className="flex items-center gap-1">
          {/* Logo */}
          <div className="flex size-10 cursor-pointer items-center justify-center transition-transform duration-200 hover:scale-105">
            <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" fill="none" className="size-9">
              <defs>
                <linearGradient id="logoRed" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0%" stopColor="#f87171" />
                  <stop offset="100%" stopColor="#dc2626" />
                </linearGradient>
              </defs>
              <rect x="4" y="4" width="40" height="40" rx="13" fill="url(#logoRed)" />
              {/* 上升趋势折线 */}
              <path
                d="M13 31 L20 25 L25 28 L33 19"
                stroke="#ffffff"
                strokeWidth="3"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              {/* 上升箭头 */}
              <path d="M33 20 L33 12" stroke="#ffffff" strokeWidth="3" strokeLinecap="round" />
              <path
                d="M28 15 L33 12 M38 15 L33 12"
                stroke="#ffffff"
                strokeWidth="3"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </div>
        </div>

        <div className="flex items-center gap-1">
          {/* 搜索 */}
          <div className="group relative flex size-10 cursor-pointer items-center justify-center rounded-full text-gray-600 transition-colors hover:bg-gray-100">
            <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="size-5">
              <path strokeLinecap="round" strokeLinejoin="round" d="m21 21-4.35-4.35M17 11a6 6 0 1 1-12 0 6 6 0 0 1 12 0Z" />
            </svg>
            <div className="pointer-events-none absolute left-1/2 top-full z-10 mt-2 -translate-x-1/2 whitespace-nowrap rounded-full bg-gray-800 px-2.5 py-1 text-xs text-white opacity-0 transition-opacity duration-300 group-hover:opacity-100">
              搜索 Ctrl K
            </div>
          </div>
          {/* 收起 */}
          <button
            type="button"
            aria-label="收起侧边栏"
            onClick={toggleSidebar}
            className="group relative flex size-10 cursor-pointer items-center justify-center rounded-full text-gray-600 transition-colors hover:bg-gray-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-400"
          >
            <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="currentColor" className="size-5" aria-hidden="true">
              <path fillRule="evenodd" d="M4.25 3a.75.75 0 0 0-1.5 0v10a.75.75 0 0 0 1.5 0V3Zm8.03 4.03a.75.75 0 0 0-1.06-1.06L9.22 7.969a.75.75 0 0 1-1.06 0L6.16 6.626a.75.75 0 1 0-1.06 1.06l2.47 2.47a.75.75 0 0 0 1.06 0l2.47-2.47a.75.75 0 0 0 1.06-1.06Z" clipRule="evenodd" />
            </svg>
            <span className="pointer-events-none absolute left-1/2 top-full z-10 mt-2 -translate-x-1/2 whitespace-nowrap rounded-full bg-gray-800 px-2.5 py-1 text-xs text-white opacity-0 transition-opacity duration-300 group-hover:opacity-100">
              收起侧边栏
            </span>
          </button>
        </div>
      </div>

      {/* 中部导航 */}
      <div className="min-h-0 flex-1 space-y-1 overflow-y-auto px-3 pb-3 pt-4">
        {/* 新建对话 - 主按钮 */}
        <Link
          href="/"
          onClick={onNewChat}
          className={`flex h-12 w-full cursor-pointer items-center justify-center gap-2 rounded-xl text-sm font-medium transition-all ${
            pathname === "/"
              ? "border border-gray-200 bg-white text-gray-900 shadow-md shadow-gray-400/50"
              : "border border-gray-200 bg-white text-gray-700 hover:shadow-md hover:shadow-gray-400/50"
          }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.8} stroke="currentColor" className="size-5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M12 9v6m3-3H9m12 0a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z" />
          </svg>
          新建对话
        </Link>

        {/* 对话历史 */}
        <div className="flex items-center justify-between pb-1 pt-6">
          <span className="text-xs font-medium uppercase tracking-wider text-gray-400">
            对话历史
          </span>
          <span className="text-xs text-gray-300">{chats.length}</span>
        </div>
        <div className="max-h-56 space-y-1 overflow-y-auto">
          {chats.map((c) => (
            <div key={c.id} className="group relative">
              <Link
                href="/"
                onClick={() => onSelectChat(c)}
                className={`flex h-9 cursor-pointer items-center rounded-lg pl-3 pr-9 text-sm transition-colors ${
                  chatId === c.id
                    ? "bg-blue-50 text-blue-600"
                    : "text-gray-600 hover:bg-gray-100 hover:text-gray-900"
                }`}
              >
                <span className="flex min-w-0 items-center">
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    fill="none"
                    viewBox="0 0 24 24"
                    strokeWidth={1.5}
                    stroke="currentColor"
                    className="mr-2 size-4 shrink-0 opacity-60"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      d="M7.5 8.25h9m-9 3H12m-9.75 1.51c0 1.6 1.123 2.994 2.707 3.227 1.087.16 2.185.283 3.293.369V21l4.184-4.183a1.14 1.14 0 0 1 .778-.332 48.294 48.294 0 0 0 5.83-.498c1.585-.233 2.708-1.626 2.708-3.228V6.741c0-1.602-1.123-2.995-2.707-3.228A48.394 48.394 0 0 0 12 3c-2.392 0-4.744.175-7.043.513C3.373 3.746 2.25 5.14 2.25 6.741v6.018Z"
                    />
                  </svg>
                  <span className="truncate">{c.title}</span>
                </span>
              </Link>
              {/* 删除按钮：悬停时浮现。放在 Link 外面，避免按钮嵌在 <a> 里的非法嵌套，点击也不会触发跳转 */}
              <button
                type="button"
                aria-label="删除会话"
                onClick={() => {
                  if (window.confirm(`删除会话「${c.title}」？删除后无法恢复。`)) {
                    onDeleteChat(c.id);
                  }
                }}
                className="absolute right-2 top-1/2 flex size-6 -translate-y-1/2 cursor-pointer items-center justify-center rounded-md text-gray-400 opacity-0 transition-opacity hover:bg-gray-200 hover:text-red-500 group-hover:opacity-100"
              >
                <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="size-4">
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    d="m14.74 9-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 0 1-2.244 2.077H8.084a2.25 2.25 0 0 1-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 0 0-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 0 1 3.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 0 0-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 0 0-7.5 0"
                  />
                </svg>
              </button>
            </div>
          ))}
          {chats.length === 0 && (
            <p className="px-3 py-2 text-xs text-gray-400">暂无对话历史</p>
          )}
        </div>

        {/* 分组标题 */}
        <div className="pt-6 pb-1 text-xs font-medium uppercase tracking-wider text-gray-400">
          资产与工具
        </div>

        {/* 盘前预检 */}
        <Link
          href="/preflight"
          aria-label="盘前预检"
          className={`flex h-11 w-full items-center rounded-xl px-3 text-sm font-medium transition-colors ${
            pathname === "/preflight"
              ? "bg-blue-50 text-blue-600"
              : "text-gray-600 hover:bg-gray-100 hover:text-gray-900"
          }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="mr-3 size-5" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" d="M9 12.75 11.25 15 15 9.75M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z" />
          </svg>
          盘前预检
        </Link>

        {/* 我的持仓 */}
        <Link
          href="/portfolio"
          className={`flex h-11 w-full items-center rounded-xl px-3 text-sm font-medium transition-colors ${
            pathname === "/portfolio"
              ? "bg-blue-50 text-blue-600"
              : "text-gray-600 hover:bg-gray-100 hover:text-gray-900"
          }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="mr-3 size-5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M20.25 6.375c0 2.278-3.694 4.125-8.25 4.125S3.75 8.653 3.75 6.375m16.5 0c0-2.278-3.694-4.125-8.25-4.125S3.75 4.097 3.75 6.375m16.5 0v11.25c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125V6.375m16.5 0v3.75m-16.5-3.75v3.75m16.5 0v3.75C20.25 16.153 16.556 18 12 18s-8.25-1.847-8.25-4.125v-3.75m16.5 0c0 2.278-3.694 4.125-8.25 4.125s-8.25-1.847-8.25-4.125" />
          </svg>
          我的持仓
        </Link>

        {/* 交易记录 */}
        <Link
          href="/trades"
          className={`flex h-11 w-full items-center rounded-xl px-3 text-sm font-medium transition-colors ${
            pathname === "/trades"
              ? "bg-blue-50 text-blue-600"
              : "text-gray-600 hover:bg-gray-100 hover:text-gray-900"
          }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="mr-3 size-5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M8.25 6.75h12M8.25 12h12m-12 5.25h12M3.75 6.75h.007v.008H3.75V6.75Zm.375 0a.375.375 0 1 1-.75 0 .375.375 0 0 1 .75 0ZM3.75 12h.007v.008H3.75V12Zm.375 0a.375.375 0 1 1-.75 0 .375.375 0 0 1 .75 0Zm-.375 5.25h.007v.008H3.75v-.008Zm.375 0a.375.375 0 1 1-.75 0 .375.375 0 0 1 .75 0Z" />
          </svg>
          交易记录
        </Link>

        {/* 交割单导入与体检 */}
        <Link
          href="/import"
          aria-label="交割单导入与纪律体检"
          className={`flex h-11 w-full items-center rounded-xl px-3 text-sm font-medium transition-colors ${
            pathname === "/import"
              ? "bg-blue-50 text-blue-600"
              : "text-gray-600 hover:bg-gray-100 hover:text-gray-900"
          }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="mr-3 size-5" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" d="M3 16.5v2.25A2.25 2.25 0 0 0 5.25 21h13.5A2.25 2.25 0 0 0 21 18.75V16.5m-13.5-9L12 3m0 0 4.5 4.5M12 3v13.5" />
          </svg>
          导入体检
        </Link>

        {/* 周报 */}
        <Link
          href="/weekly"
          className={`flex h-11 w-full items-center rounded-xl px-3 text-sm font-medium transition-colors ${
            pathname === "/weekly"
              ? "bg-blue-50 text-blue-600"
              : "text-gray-600 hover:bg-gray-100 hover:text-gray-900"
          }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="mr-3 size-5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M6.75 3v2.25M17.25 3v2.25M3 18.75V7.5a2.25 2.25 0 0 1 2.25-2.25h13.5A2.25 2.25 0 0 1 21 7.5v11.25m-18 0A2.25 2.25 0 0 0 5.25 21h13.5A2.25 2.25 0 0 0 21 18.75m-18 0v-7.5A2.25 2.25 0 0 1 5.25 9h13.5A2.25 2.25 0 0 1 21 11.25v7.5" />
          </svg>
          周报
        </Link>

        {/* 月报 */}
        <Link
          href="/monthly"
          className={`flex h-11 w-full items-center rounded-xl px-3 text-sm font-medium transition-colors ${
            pathname === "/monthly"
              ? "bg-blue-50 text-blue-600"
              : "text-gray-600 hover:bg-gray-100 hover:text-gray-900"
          }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="mr-3 size-5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M6.75 3v2.25M17.25 3v2.25M3 18.75V7.5a2.25 2.25 0 0 1 2.25-2.25h13.5A2.25 2.25 0 0 1 21 7.5v11.25m-18 0A2.25 2.25 0 0 0 5.25 21h13.5A2.25 2.25 0 0 0 21 18.75m-18 0v-7.5A2.25 2.25 0 0 1 5.25 9h13.5A2.25 2.25 0 0 1 21 11.25v7.5M7.5 13.5h3v3h-3v-3Z" />
          </svg>
          月报
        </Link>

        {/* 纪律复盘 */}
        <Link
          href="/review"
          className={`flex h-11 w-full items-center rounded-xl px-3 text-sm font-medium transition-colors ${
            pathname === "/review"
              ? "bg-blue-50 text-blue-600"
              : "text-gray-600 hover:bg-gray-100 hover:text-gray-900"
          }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="mr-3 size-5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M3 13.125C3 12.504 3.504 12 4.125 12h2.25c.621 0 1.125.504 1.125 1.125v6.75C7.5 20.496 6.996 21 6.375 21h-2.25A1.125 1.125 0 0 1 3 19.875v-6.75ZM9.75 8.625c0-.621.504-1.125 1.125-1.125h2.25c.621 0 1.125.504 1.125 1.125v11.25c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 0 1-1.125-1.125V8.625ZM16.5 4.125c0-.621.504-1.125 1.125-1.125h2.25C20.496 3 21 3.504 21 4.125v15.75c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 0 1-1.125-1.125V4.125Z" />
          </svg>
          纪律复盘
        </Link>

        {/* 盯盘 */}
        <Link
          href="/watch"
          className={`flex h-11 w-full items-center rounded-xl px-3 text-sm font-medium transition-colors ${
            pathname === "/watch"
              ? "bg-blue-50 text-blue-600"
              : "text-gray-600 hover:bg-gray-100 hover:text-gray-900"
          }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="mr-3 size-5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M2.036 12.322a1.012 1.012 0 0 1 0-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178Z" />
            <path strokeLinecap="round" strokeLinejoin="round" d="M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z" />
          </svg>
          盯盘
        </Link>

        {/* 长期记忆 */}
        <Link
          href="/memories"
          className={`flex h-11 w-full items-center rounded-xl px-3 text-sm font-medium transition-colors ${
            pathname === "/memories"
              ? "bg-blue-50 text-blue-600"
              : "text-gray-600 hover:bg-gray-100 hover:text-gray-900"
          }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="mr-3 size-5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M12 6.042A8.967 8.967 0 0 0 6 3.75c-1.052 0-2.062.18-3 .512v14.25A8.987 8.987 0 0 1 6 18c2.305 0 4.408.867 6 2.292m0-14.25a8.966 8.966 0 0 1 6-2.292c1.052 0 2.062.18 3 .512v14.25A8.987 8.987 0 0 0 18 18a8.967 8.967 0 0 0-6 2.292m0-14.25v14.25" />
          </svg>
          长期记忆
        </Link>

        {/* 用量观测 */}
        <Link
          href="/usage"
          aria-label="用量与轨迹观测"
          className={`flex h-11 w-full items-center rounded-xl px-3 text-sm font-medium transition-colors ${
            pathname === "/usage"
              ? "bg-blue-50 text-blue-600"
              : "text-gray-600 hover:bg-gray-100 hover:text-gray-900"
          }`}
        >
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="mr-3 size-5" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" d="M3 13.125C3 12.504 3.504 12 4.125 12h2.25c.621 0 1.125.504 1.125 1.125v6.75C7.5 20.496 6.996 21 6.375 21h-2.25A1.125 1.125 0 0 1 3 19.875v-6.75ZM9.75 8.625c0-.621.504-1.125 1.125-1.125h2.25c.621 0 1.125.504 1.125 1.125v11.25c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 0 1-1.125-1.125V8.625ZM16.5 4.125c0-.621.504-1.125 1.125-1.125h2.25C20.496 3 21 3.504 21 4.125v15.75c0 .621-.504 1.125-1.125 1.125h-2.25a1.125 1.125 0 0 1-1.125-1.125V4.125Z" />
          </svg>
          用量观测
        </Link>
      </div>

      {/* 底部用户卡片 */}
      <div className="border-t border-gray-100 p-3">
        <div className="flex items-center gap-3 rounded-xl p-2 transition-colors hover:bg-gray-100">
          <div className="flex size-9 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-blue-400 to-indigo-500 text-sm font-medium text-white">
            李
          </div>
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium text-gray-800">用户昵称</p>
            <p className="truncate text-xs text-gray-400">免费用户</p>
          </div>
          <button
            onClick={async () => {
              await fetch("/api/logout", { method: "POST" });
              window.location.href = "/login";
            }}
            className="rounded-lg px-2 py-1 text-xs text-gray-400 transition-colors hover:bg-gray-200 hover:text-gray-600"
            title="退出登录"
          >
            退出
          </button>
          <button className="group relative flex size-8 items-center justify-center rounded-full text-gray-400 transition-colors hover:bg-gray-200 hover:text-gray-600">
            <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="size-4">
              <path strokeLinecap="round" strokeLinejoin="round" d="M15.75 15.75 18 18m-7.5 0A5.25 5.25 0 1 1 15.75 12 5.25 5.25 0 0 1 8.25 18Z" />
            </svg>
          </button>
        </div>
      </div>
    </div>
  );
}