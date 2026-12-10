// 后端地址：本地默认 8000；部署时用 NEXT_PUBLIC_API_BASE 指向线上后端
export const API = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000/api";
