"use client";

/**
 * 登录页（/login）
 *
 * 位置：未登录用户从各页面“去登录”跳转而来，支持 ?next= 回跳。
 * 输入：username、password 表单；?next= 目标路径。
 * 输出：登录成功后写 token 并整页跳转（普通用户去 /my，其余去 next 或 /）。
 * 依赖：useAuth().login、lib/navigation.ts 的 safeNextPath、lib/api.ts 的 getToken、Next Link。
 * 阅读顺序：先看 lib/navigation.ts 的 safeNextPath 安全校验，再看“已登录自动跳走”的 effect，
 *           最后看 handleSubmit 的错误处理。
 *
 * 坑：登录用 window.location.replace 而不是 router.push：
 *     整页刷新能让 AuthProvider 重新初始化、所有页面拿到最新会话；
 *     replace 则避免用户按“返回”回到登录页。
 */

import Link from "next/link";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { getToken } from "@/lib/api";
import { safeNextPath } from "@/lib/navigation";

// 从当前地址栏读取并校验 next；校验规则统一收口在 lib/navigation.ts，
// 页面只负责传 origin，避免各处复制一份不完整的 startsWith("/") 判断。
function readSafeNext(): string {
  const raw = new URLSearchParams(window.location.search).get("next");
  return safeNextPath(raw, window.location.origin);
}

/**
 * 登录页：表单校验后调用 AuthProvider.login，成功回跳 ?next= 指定的站内路径。
 * next 只接受以单个 / 开头的相对路径，防止开放重定向。
 */
export default function LoginPage() {
  const { user, loading, login } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // 已登录用户访问 /login 时直接送去目标页，避免重复登录。
  // 必须等 loading=false，否则刷新瞬间 user 还是 null，会误判为未登录。
  // 同时要求 localStorage 里确实有 token：如果 401 已清 token 但 user 状态因竞态没清干净，
  // 这里不能把用户自动跳回原页，否则会看不到登录表单（F-01 的另一道保险）。
  useEffect(() => {
    if (!loading && user && getToken()) {
      // 与 handleSubmit 保持一致：普通用户一律回 /my，
      // 不能因为 URL 带了 ?next=/products 就把普通用户送进内部页面。
      window.location.replace(user.role === "user" ? "/my" : readSafeNext());
    }
  }, [loading, user]);

  // 表单提交状态机：error 先清空 -> submitting 置 true -> 成功整页跳转 / 失败展示后端消息。
  // username 做 trim：手机输入法容易在末尾带空格，后端会当成不同用户名。
  // 普通用户（role=user）没有内部模块权限，登录后统一落到 /my，而不是 next。
  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const signedIn = await login(username.trim(), password);
      window.location.replace(
        signedIn.role === "user" ? "/my" : readSafeNext(),
      );
    // ApiError.message 已经是后端 detail 的中文文案（见 lib/api.ts detailMessage），
    // 直接展示即可；不要在这里拼接 HTTP 状态码，否则用户会看到双重错误信息。
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-[#f2f5f6] px-6">
      <div className="w-full max-w-md">
        <div className="mb-8 text-center">
          <div className="text-2xl font-bold tracking-tight text-[#0f6b5c]">
            布谷织译
          </div>
          <div className="mt-1 text-[10px] font-semibold tracking-[0.22em] text-[#5b6b6b]">
            LOOMLINGO · PUNING
          </div>
          <h1 className="mt-6 text-xl font-bold text-[#1f2a2a]">登录</h1>
        </div>

        <form
          className="rounded-2xl border border-[#d9e2e0] bg-white p-6 shadow-sm"
          onSubmit={handleSubmit}
        >
          <label className="block text-xs font-medium text-[#5b6b6b]" htmlFor="username">
            用户名
          </label>
          <input
            autoComplete="username"
            className="mt-2 w-full rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
            id="username"
            onChange={(event) => setUsername(event.target.value)}
            required
            value={username}
          />

          <label
            className="mt-4 block text-xs font-medium text-[#5b6b6b]"
            htmlFor="password"
          >
            密码
          </label>
          <input
            autoComplete="current-password"
            className="mt-2 w-full rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
            id="password"
            onChange={(event) => setPassword(event.target.value)}
            required
            type="password"
            value={password}
          />

          {error ? (
            <div className="mt-4 rounded-lg border border-[#f0d5c8] bg-[#fdf1e9] px-3 py-2 text-xs text-[#9a4a24]">
              {error}
            </div>
          ) : null}

          <button
            className="mt-6 w-full rounded-lg bg-[#0f6b5c] py-2.5 text-sm font-medium text-white hover:bg-[#0c5a4d] disabled:opacity-60"
            disabled={submitting}
            type="submit"
          >
            {submitting ? "登录中…" : "登录"}
          </button>

          <p className="mt-4 text-center text-[11px] text-[#8a9a9a]">
            还没有账号？{" "}
            <Link className="font-medium text-[#0f6b5c] hover:underline" href="/register">
              注册普通用户
            </Link>
          </p>
        </form>

        <p className="mt-6 text-center text-xs text-[#5b6b6b]">
          <Link className="hover:text-[#0f6b5c]" href="/">
            ← 回到工作台
          </Link>
        </p>
      </div>
    </main>
  );
}
