"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import { useAuth } from "@/components/auth-provider";
import {
  createUser,
  listUsers,
  updateUser,
  type Role,
  type User,
} from "@/lib/api";

const ROLE_LABEL: Record<Role, string> = {
  admin: "管理员",
  labeler: "标注员",
  reviewer: "复核员",
};

export default function AdminUsersPage() {
  const { user, isAdmin, loading } = useAuth();
  const [users, setUsers] = useState<User[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({
    username: "",
    display_name: "",
    password: "",
    role: "labeler" as Role,
  });

  const reload = useCallback(async () => {
    try {
      setUsers(await listUsers());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载失败");
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (isAdmin) void reload();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [isAdmin, reload]);

  async function handleCreate(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await createUser(form);
      setForm({ username: "", display_name: "", password: "", role: "labeler" });
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建失败");
    } finally {
      setBusy(false);
    }
  }

  async function toggleActive(target: User) {
    setBusy(true);
    try {
      await updateUser(target.id, { is_active: !target.is_active });
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新失败");
    } finally {
      setBusy(false);
    }
  }

  async function resetPassword(target: User) {
    const password = window.prompt(`给 ${target.display_name} 设置新密码（至少 6 位）`);
    if (!password) return;
    setBusy(true);
    try {
      await updateUser(target.id, { password });
      window.alert("密码已更新");
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新失败");
    } finally {
      setBusy(false);
    }
  }

  if (loading) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">加载中…</div>
      </main>
    );
  }

  if (!user || !isAdmin) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <h1 className="text-xl font-bold text-[#1f2a2a]">需要管理员权限</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">请用管理员账号登录后再管理用户。</p>
          <Link className="mt-6 inline-block text-sm text-[#0f6b5c] hover:underline" href="/login">
            去登录 →
          </Link>
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#f2f5f6]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-10">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <div className="text-[10px] font-semibold tracking-[0.18em] text-[#0f6b5c]">
              ADMIN · 账号与角色
            </div>
            <h1 className="mt-2 text-2xl font-bold text-[#1f2a2a]">用户管理</h1>
            <p className="mt-1 text-sm text-[#5b6b6b]">
              只建内部账号，不开放注册。标注员与复核员分开，后端强制不能自审。
            </p>
          </div>
          <Link className="text-sm text-[#0f6b5c] hover:underline" href="/label">
            ← 回标注队列
          </Link>
        </div>

        {error ? (
          <div className="mt-6 rounded-lg border border-[#f0d5c8] bg-[#fdf1e9] px-3 py-2 text-xs text-[#9a4a24]">
            {error}
          </div>
        ) : null}

        <section className="mt-6 rounded-2xl border border-[#d9e2e0] bg-white p-5">
          <h2 className="text-sm font-bold text-[#1f2a2a]">新建账号</h2>
          <form className="mt-4 grid gap-3 md:grid-cols-5" onSubmit={handleCreate}>
            <input
              className="rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
              onChange={(e) => setForm({ ...form, username: e.target.value })}
              placeholder="用户名（英文/数字）"
              required
              value={form.username}
            />
            <input
              className="rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
              onChange={(e) => setForm({ ...form, display_name: e.target.value })}
              placeholder="显示名（如 学生 A）"
              required
              value={form.display_name}
            />
            <input
              className="rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
              minLength={6}
              onChange={(e) => setForm({ ...form, password: e.target.value })}
              placeholder="初始密码 ≥6 位"
              required
              type="password"
              value={form.password}
            />
            <select
              className="rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
              onChange={(e) => setForm({ ...form, role: e.target.value as Role })}
              value={form.role}
            >
              <option value="labeler">标注员</option>
              <option value="reviewer">复核员</option>
              <option value="admin">管理员</option>
            </select>
            <button
              className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm text-white hover:bg-[#0c5a4d] disabled:opacity-60"
              disabled={busy}
              type="submit"
            >
              创建
            </button>
          </form>
        </section>

        <section className="mt-6 overflow-hidden rounded-2xl border border-[#d9e2e0] bg-white">
          <table className="w-full text-left text-sm">
            <thead className="bg-[#eaf4f0] text-[11px] text-[#0f6b5c]">
              <tr>
                <th className="px-4 py-3 font-medium">显示名</th>
                <th className="px-4 py-3 font-medium">用户名</th>
                <th className="px-4 py-3 font-medium">角色</th>
                <th className="px-4 py-3 font-medium">状态</th>
                <th className="px-4 py-3 font-medium">操作</th>
              </tr>
            </thead>
            <tbody>
              {users.map((item) => (
                <tr className="border-t border-[#edf2f0]" key={item.id}>
                  <td className="px-4 py-3 font-medium text-[#1f2a2a]">{item.display_name}</td>
                  <td className="px-4 py-3 text-[#5b6b6b]">{item.username}</td>
                  <td className="px-4 py-3 text-[#5b6b6b]">{ROLE_LABEL[item.role]}</td>
                  <td className="px-4 py-3">
                    <span
                      className={
                        item.is_active
                          ? "rounded-full bg-[#eaf4f0] px-2 py-0.5 text-[11px] text-[#0f6b5c]"
                          : "rounded-full bg-[#f4f6f6] px-2 py-0.5 text-[11px] text-[#8a9a9a]"
                      }
                    >
                      {item.is_active ? "启用" : "停用"}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex gap-2">
                      <button
                        className="rounded border border-[#d9e2e0] px-2 py-1 text-[11px] text-[#5b6b6b] hover:border-[#0f6b5c] hover:text-[#0f6b5c] disabled:opacity-60"
                        disabled={busy}
                        onClick={() => void resetPassword(item)}
                        type="button"
                      >
                        改密码
                      </button>
                      <button
                        className="rounded border border-[#d9e2e0] px-2 py-1 text-[11px] text-[#5b6b6b] hover:border-[#0f6b5c] hover:text-[#0f6b5c] disabled:opacity-60"
                        disabled={busy || item.id === user.id}
                        onClick={() => void toggleActive(item)}
                        type="button"
                      >
                        {item.is_active ? "停用" : "启用"}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      </div>
    </main>
  );
}
