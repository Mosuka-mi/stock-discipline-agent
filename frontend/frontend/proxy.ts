import { NextResponse, type NextRequest } from "next/server";
import { AUTH_COOKIE, authConfigured, isValidCookie } from "@/lib/site-auth";

// Next 16 的中间件约定：proxy.ts（Node 运行时）。
// 未配置口令时放行——本地开发不强制登录。
export function proxy(request: NextRequest) {
  if (!authConfigured()) return NextResponse.next();
  if (isValidCookie(request.cookies.get(AUTH_COOKIE)?.value)) {
    return NextResponse.next();
  }

  const url = request.nextUrl.clone();
  const next = `${url.pathname}${url.search}`;
  url.pathname = "/login";
  url.search = "";
  if (next && next !== "/login") url.searchParams.set("next", next);
  return NextResponse.redirect(url);
}

export const config = {
  // 放行静态资源、登录页、免密互动演示页与示例交割单，其余私有工作台路由要求口令
  matcher: ["/((?!_next/static|_next/image|favicon.ico|login|demo|sample_trades\\.csv|api/login).*)"],
};