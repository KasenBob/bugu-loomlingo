import type { Metadata } from "next";

import { AuthProvider } from "@/components/auth-provider";
import { AuthRequiredNotice } from "@/components/auth-required-notice";

import "./globals.css";

export const metadata: Metadata = {
  title: "布谷织译 · 普宁内衣出海工作台",
  description: "普宁内衣出海工作台：样衣识别、内容生成、合规检查与素材导出。",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="zh-CN">
      <body className="antialiased">
        <AuthProvider>
          {children}
          <AuthRequiredNotice />
        </AuthProvider>
      </body>
    </html>
  );
}
