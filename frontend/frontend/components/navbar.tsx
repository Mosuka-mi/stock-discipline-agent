export default function Navbar({ toggleSidebar }: { toggleSidebar: () => void }) {
  return (
    <div className="flex items-center">
      {/* Logo */}
      <div className="ml-1 mr-2 flex size-10 cursor-pointer items-center justify-center transition-transform duration-200 hover:scale-105">
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" fill="none" className="size-9">
          <defs>
            <linearGradient id="logoRedNav" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0%" stopColor="#f87171" />
              <stop offset="100%" stopColor="#dc2626" />
            </linearGradient>
          </defs>
          <rect x="4" y="4" width="40" height="40" rx="13" fill="url(#logoRedNav)" />
          <path
            d="M13 31 L20 25 L25 28 L33 19"
            stroke="#ffffff"
            strokeWidth="3"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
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

      {/* 工具胶囊 */}
      <div className="ml-1 mr-3 flex h-12 items-center gap-1 rounded-full border border-gray-200/80 bg-white px-2 shadow-sm">
        {/* 打开侧边栏 */}
        <button
          type="button"
          aria-label="打开侧边栏"
          onClick={toggleSidebar}
          className="group relative flex size-10 cursor-pointer items-center justify-center rounded-full text-gray-600 transition-colors hover:bg-gray-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-400"
        >
          <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="currentColor" className="size-5" aria-hidden="true">
            <path fillRule="evenodd" d="M2 3.75A.75.75 0 0 1 2.75 3h10.5a.75.75 0 0 1 0 1.5H2.75A.75.75 0 0 1 2 3.75ZM2 8a.75.75 0 0 1 .75-.75h10.5a.75.75 0 0 1 0 1.5H2.75A.75.75 0 0 1 2 8Zm0 4.25a.75.75 0 0 1 .75-.75h10.5a.75.75 0 0 1 0 1.5H2.75a.75.75 0 0 1-.75-.75Z" clipRule="evenodd" />
          </svg>
          <span className="pointer-events-none absolute left-1/2 top-full z-10 mt-2 -translate-x-1/2 whitespace-nowrap rounded-full bg-gray-800 px-2.5 py-1 text-xs text-white opacity-0 transition-opacity duration-300 group-hover:opacity-100">
            打开侧边栏
          </span>
        </button>

        {/* 搜索 */}
        <div className="group relative flex size-10 cursor-pointer items-center justify-center rounded-full text-gray-600 transition-colors hover:bg-gray-100">
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.5} stroke="currentColor" className="size-5">
            <path strokeLinecap="round" strokeLinejoin="round" d="m21 21-4.35-4.35M17 11a6 6 0 1 1-12 0 6 6 0 0 1 12 0Z" />
          </svg>
          <div className="pointer-events-none absolute left-1/2 top-full z-10 mt-2 -translate-x-1/2 whitespace-nowrap rounded-full bg-gray-800 px-2.5 py-1 text-xs text-white opacity-0 transition-opacity duration-300 group-hover:opacity-100">
            搜索 Ctrl K
          </div>
        </div>

        {/* 新建对话 */}
        <div className="group relative flex size-10 cursor-pointer items-center justify-center rounded-full text-gray-600 transition-colors hover:bg-gray-100">
          <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" strokeWidth={1.8} stroke="currentColor" className="size-5">
            <path strokeLinecap="round" strokeLinejoin="round" d="M12 9v6m3-3H9m12 0a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z" />
          </svg>
          <div className="pointer-events-none absolute left-1/2 top-full z-10 mt-2 -translate-x-1/2 whitespace-nowrap rounded-full bg-gray-800 px-2.5 py-1 text-xs text-white opacity-0 transition-opacity duration-300 group-hover:opacity-100">
            新建对话
          </div>
        </div>
      </div>
    </div>
  );
}