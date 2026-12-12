// 单用户口令门：共享口令 + HMAC 签名的 HttpOnly cookie。
// 只用于「自己用」的站点：不是多用户登录，后端 API 仍由 APP_TOKEN 鉴权。
import { createHmac, timingSafeEqual } from "node:crypto";

export const AUTH_COOKIE = "sd_auth";
export const MAX_AGE_SECONDS = 60 * 60 * 24 * 30; // 30 天

export function authConfigured(): boolean {
  return Boolean(process.env.APP_PASSWORD && process.env.AUTH_SECRET);
}

function sign(value: string): string {
  return createHmac("sha256", process.env.AUTH_SECRET ?? "").update(value).digest("hex");
}

export function safeEqual(a: string, b: string): boolean {
  const left = Buffer.from(a);
  const right = Buffer.from(b);
  return left.length === right.length && timingSafeEqual(left, right);
}

export function makeCookieValue(): string {
  const exp = Math.floor(Date.now() / 1000) + MAX_AGE_SECONDS;
  return `${exp}.${sign(`v1:${exp}`)}`;
}

export function isValidCookie(value: string | undefined): boolean {
  if (!value) return false;
  const [expRaw, sig] = value.split(".");
  const exp = Number(expRaw);
  if (!Number.isFinite(exp) || exp * 1000 < Date.now()) return false;
  return safeEqual(sig ?? "", sign(`v1:${exp}`));
}

export const COOKIE_OPTIONS = {
  httpOnly: true,
  secure: process.env.NODE_ENV === "production",
  sameSite: "lax" as const,
  path: "/",
  maxAge: MAX_AGE_SECONDS,
};