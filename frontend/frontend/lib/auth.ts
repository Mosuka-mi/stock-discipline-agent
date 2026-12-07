// P4：后端 Bearer 鉴权。开发环境默认 demo-token，与后端 .env 的 APP_TOKEN 对应
export const API_TOKEN = process.env.NEXT_PUBLIC_API_TOKEN ?? "demo-token";
export const AUTH_HEADERS: HeadersInit = { Authorization: `Bearer ${API_TOKEN}` };
