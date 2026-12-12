"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";

export default function RegisterPage() {
  const { user, loading, register } = useAuth();
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!loading && user) {
      window.location.replace(user.role === "user" ? "/my" : "/");
    }
  }, [loading, user]);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (password !== confirm) {
      setError("两次输入的密码不一致");
      return;
    }
    setSubmitting(true);
    try {
      await register({
        username: username.trim(),
        display_name: displayName.trim(),
        password,
      });
      window.location.replace("/my");
    } catch (err) {
      setError(err instanceof Error ? err.message : "注册失败");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-[#f2f5f6] px-6 py-10">
      <div className="w-full max-w-md">
        <div className="mb-8 text-center">
          <div className="text-2xl font-bold tracking-tight text-[#0f6b5c]">布谷织译</div>
          <div className="mt-1 text-[10px] font-semibold tracking-[0.22em] text-[#5b6b6b]">
            LOOMLINGO · PUNING
          </div>
          <h1 className="mt-6 text-xl font-bold text-[#1f2a2a]">注册普通用户</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">
            上传样衣后可走完整内容流程，生成文案、检查合规并导出素材；标注与复核不在普通用户范围内。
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
            minLength={3}
            onChange={(event) => setUsername(event.target.value)}
            placeholder="字母、数字、下划线，3–32 位"
            required
            value={username}
          />

          <label className="mt-4 block text-xs font-medium text-[#5b6b6b]" htmlFor="display-name">
            显示名
          </label>
          <input
            className="mt-2 w-full rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
            id="display-name"
            maxLength={64}
            onChange={(event) => setDisplayName(event.target.value)}
            placeholder="例如：普宁某内衣厂"
            required
            value={displayName}
          />

          <label className="mt-4 block text-xs font-medium text-[#5b6b6b]" htmlFor="password">
            密码
          </label>
          <input
            autoComplete="new-password"
            className="mt-2 w-full rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
            id="password"
            minLength={6}
            onChange={(event) => setPassword(event.target.value)}
            required
            type="password"
            value={password}
          />

          <label className="mt-4 block text-xs font-medium text-[#5b6b6b]" htmlFor="confirm">
            确认密码
          </label>
          <input
            autoComplete="new-password"
            className="mt-2 w-full rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
            id="confirm"
            minLength={6}
            onChange={(event) => setConfirm(event.target.value)}
            required
            type="password"
            value={confirm}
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
            {submitting ? "注册中…" : "注册并登录"}
          </button>

          <p className="mt-4 text-center text-[11px] text-[#8a9a9a]">
            已有账号？{" "}
            <Link className="font-medium text-[#0f6b5c] hover:underline" href="/login">
              去登录
            </Link>
          </p>
        </form>
      </div>
    </main>
  );
}
