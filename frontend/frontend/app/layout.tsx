import type { Metadata } from "next";
import "./globals.css";
import { ConversationProvider } from "@/components/ConversationContext";
export const metadata: Metadata = {
  title: "交易纪律分析 Agent",
  description: "按自己定的规则检查每一笔交易：可复现的纪律评分、证据与事后对照。",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="zh-CN">
      <body>
        <ConversationProvider>{children}</ConversationProvider>
      </body>
    </html>
  );
}
