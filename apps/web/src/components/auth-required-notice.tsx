"use client";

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
