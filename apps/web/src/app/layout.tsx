/**
 * 应用根布局（App Router 的页面外壳）
 *
 * 位置：app/layout.tsx 是 Next.js 16 App Router 的最外层服务端组件；
 *       所有 app 下的 page.tsx 都会作为 children 渲染进 <body>。
 * 输入：children —— 当前路由匹配到的页面。
 * 输出：<html lang="zh-CN"> 骨架 + 全局 AuthProvider 登录上下文。
 * 依赖：next 的 Metadata 类型、全局样式 globals.css、AuthProvider / AuthRequiredNotice。
 * 阅读顺序：先读本文件理解“全站共享登录态”，再读 components/auth-provider.tsx，
 *           最后按 src/app 下的页面逐个看业务流程。
 *
 * 坑：本文件没有 "use client"，属于服务端组件，不能使用 useState/useEffect；
 *     需要交互状态的组件必须自己在文件顶部声明 "use client"。
 */

import type { Metadata } from "next";

import { AuthProvider } from "@/components/auth-provider";
import { AuthRequiredNotice } from "@/components/auth-required-notice";

import "./globals.css";

/**
 * Next.js 的 Metadata API：在服务端导出，构建/请求时生成 <title> 与 <meta>。
 * 如果某个页面需要动态标题，应在对应 page.tsx 导出 generateMetadata，而不是改这里。
 */
export const metadata: Metadata = {
  title: "布谷织译 · 普宁内衣出海工作台",
  description: "普宁内衣出海工作台：样衣识别、内容生成、合规检查与素材导出。",
};

/**
 * 应用根布局（服务端组件，无 "use client"）。
 * Next.js 16 会为每个路由生成全局类型 LayoutProps<"/">，直接用即可。
 * AuthProvider 包住 children 以共享客户端登录态；
 * AuthRequiredNotice 放在 children 之后，保证 401 提示浮层盖在最上层。
 */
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
