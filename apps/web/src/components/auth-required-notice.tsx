"use client";

/**
 * 全局 401 提示条（client component）
 *
 * 位置：挂在 app/layout.tsx 的 <body> 末尾，任何页面都能看到。
 * 输入：无 props；监听 lib/api.ts 广播的 "bugu:unauthorized" 自定义事件。
 * 输出：固定底部的登录提示与跳转链接（带 next 回跳参数）。
 * 依赖：window 事件、Next Link、useEffect 清理。
 * 阅读顺序：先看 useEffect 的订阅/退订，再看 next 的拼接方式。
 *
 * 坑：事件监听必须在 cleanup 里 removeEventListener，否则热更新/路由切换会重复叠加监听。
 *     登录页自身已有错误提示，因此这里用 pathname 判断避免重复打扰。
 */

import Link from "next/link";
import { useEffect, useState } from "react";

/**
 * 写接口返回 401 时由 api.ts 广播；全站给出可点击的登录入口，
 * 避免用户只看到一句“请求失败”却不知道下一步。
 */
export function AuthRequiredNotice() {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const onUnauthorized = () => {
      // 登录页本身已有错误提示，且回跳后会刷新会话，不再叠加全局浮层。
      if (window.location.pathname !== "/login") setVisible(true);
    };
    window.addEventListener("bugu:unauthorized", onUnauthorized);
    return () => window.removeEventListener("bugu:unauthorized", onUnauthorized);
  }, []);

  if (!visible) return null;

  const next =
    typeof window === "undefined"
      ? "/"
      : `${window.location.pathname}${window.location.search}`;

  return (
    <div className="fixed inset-x-0 bottom-4 z-50 flex justify-center px-4">
      <div className="flex max-w-xl items-center gap-3 rounded-xl border border-[#f0dfbd] bg-[#fffaf0] px-4 py-3 text-sm text-[#8a5a16] shadow-lg">
        <span>登录状态已失效，当前修改没有保存。请重新登录后重试。</span>
        <Link
          className="shrink-0 rounded-lg bg-[#8a5a16] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#734a12]"
          href={`/login?next=${encodeURIComponent(next)}`}
        >
          去登录
        </Link>
        <button
          aria-label="关闭登录提示"
          className="shrink-0 rounded px-1 text-base leading-none text-[#8a9a9a] hover:text-[#1f2a2a]"
          onClick={() => setVisible(false)}
          type="button"
        >
          ×
        </button>
      </div>
    </div>
  );
}
