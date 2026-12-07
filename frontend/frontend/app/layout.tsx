import type { Metadata } from "next";
import "./globals.css";
import { ConversationProvider } from "@/components/ConversationContext";
export const metadata: Metadata = {
  title: "股票agent",
  description: "股票agent，next.js 项目 + typescript + fastapi + postgresql + 一系列ai agent技术",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en">
      <body>
        <ConversationProvider>{children}</ConversationProvider>
      </body>
    </html>
  );
}
