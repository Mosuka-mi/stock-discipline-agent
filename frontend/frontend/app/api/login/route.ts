import { NextRequest, NextResponse } from "next/server";
import {
  AUTH_COOKIE,
  COOKIE_OPTIONS,
  authConfigured,
  makeCookieValue,
  safeEqual,
} from "@/lib/site-auth";

export async function POST(request: NextRequest) {
  if (!authConfigured()) {
    return NextResponse.json(
      { ok: false, error: "未配置 APP_PASSWORD / AUTH_SECRET" },
      { status: 500 },
    );
  }
  const body = await request.json().catch(() => null);
  const password = typeof body?.password === "string" ? body.password : "";
  if (!safeEqual(password, process.env.APP_PASSWORD ?? "")) {
    return NextResponse.json({ ok: false, error: "口令不对" }, { status: 401 });
  }

  const response = NextResponse.json({ ok: true });
  response.cookies.set(AUTH_COOKIE, makeCookieValue(), COOKIE_OPTIONS);
  return response;
}