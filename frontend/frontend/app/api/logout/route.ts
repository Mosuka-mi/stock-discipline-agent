import { NextResponse } from "next/server";
import { AUTH_COOKIE, COOKIE_OPTIONS } from "@/lib/site-auth";

export async function POST() {
  const response = NextResponse.json({ ok: true });
  response.cookies.set(AUTH_COOKIE, "", { ...COOKIE_OPTIONS, maxAge: 0 });
  return response;
}