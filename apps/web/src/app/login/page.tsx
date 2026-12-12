"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";

function safeNextPath() {
  const raw = new URLSearchParams(window.location.search).get("next");
  return raw && raw.startsWith("/") && !raw.startsWith("//") ? raw : "/label";
}

export default function LoginPage() {
  const { user, loading, login } = useAuth();
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!loading && user) {
      window.location.replace(safeNextPath());
    }
  }, [loading, user]);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await login(username.trim(), password);
      window.location.replace(safeNextPath());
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
          <h1 className="mt-6 text-xl font-bold text-[#1f2a2a]">登录标注与复核</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">
            标注员做标注，复核员做复核，管理员建账号。
          </p>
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
            首次使用管理员账号 <code className="text-[#0f6b5c]">admin</code>，密码见{" "}
            <code className="text-[#0f6b5c]">.env</code>；登录后请在用户管理里改密码。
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
