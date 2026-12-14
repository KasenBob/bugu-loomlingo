"use client";

/**
 * 用户管理页（/admin/users）
 *
 * 位置：仅管理员可见（SiteHeader 会额外显示“用户”入口）。
 * 输入：无路由参数；用户列表来自 /api/v1/users。
 * 输出：新建账号、改角色、启停用、重置密码、删除。
 * 依赖：useAuth（isAdmin）、createUser/listUsers/updateUser/deleteUser。
 * 阅读顺序：先看 reload 与 effect，再看五个操作函数，
 *           最后看 loading / 非管理员 / 正常三种渲染。
 *
 * 坑：前端的 isAdmin 只决定“显不显示”，接口鉴权必须由后端再次校验；
 *     管理员不能改自己的角色/停用/删除自己，否则容易把自己锁在系统外。
 */

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import { useAuth } from "@/components/auth-provider";
import {
  createUser,
  listUsers,
  updateUser,
  deleteUser,
  type Role,
  type User,
} from "@/lib/api";

/**
 * 管理员用户管理页：列表、创建、改角色/显示名、启停与删除。
 * 仅 isAdmin 可见；所有写操作仍需后端再次校验角色（前端可被绕过）。
 */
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

  // 所有写操作成功后都重新拉列表，而不是在本地数组里手改：
  // 后端可能同时调整了 is_active、更新时间等字段，重拉最不容易出现“界面与库不一致”。
  const reload = useCallback(async () => {
    try {
      setUsers(await listUsers());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载失败");
    }
  }, []);

  // 用 setTimeout(0) 把首次加载推迟到宏任务，避免 effect 同步 setState
  // 引起的额外渲染；卸载时清定时器。isAdmin 变化（登录/退出）会重新触发。
  useEffect(() => {
    const timer = window.setTimeout(() => {
      if (isAdmin) void reload();
    }, 0);
    return () => window.clearTimeout(timer);
  }, [isAdmin, reload]);

  // 表单提交：先 busy 防重复点击 -> 创建 -> 清空表单 -> 重拉列表。
  // 失败时保留用户已填内容，只显示错误，避免白填一遍。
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

  // 不允许修改自己的角色：否则管理员可能把自己降级，瞬间失去管理入口。
  async function changeRole(target: User, role: Role) {
    if (target.id === user?.id) return;
    setBusy(true);
    setError(null);
    try {
      await updateUser(target.id, { role });
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "角色修改失败");
    } finally {
      setBusy(false);
    }
  }

  async function toggleActive(target: User) {
    setError(null);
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

  // 二次确认里明确写出“有业务记录的用户不能删除”，
  // 这是后端约束的前置提示，减少用户点完才看到报错。
  // 自己不能删自己，理由同 changeRole。
  async function removeUser(target: User) {
    if (target.id === user?.id) return;
    if (!window.confirm(`删除用户「${target.display_name}」？有业务记录的用户不能删除。`)) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await deleteUser(target.id);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setBusy(false);
    }
  }

  async function resetPassword(target: User) {
    const password = window.prompt(`给 ${target.display_name} 设置新密码（至少 6 位）`);
    if (!password) return;
    setError(null);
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

  // 前端权限兜底：直接输入 /admin/users 也要被挡住。
  // 再次强调：这只是 UX 层，真正的 403 必须由后端返回。
  // 未登录和“已登录但角色不够”要分开提示：后者再点“去登录”只会更困惑。
  if (!user) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <h1 className="text-xl font-bold text-[#1f2a2a]">请先登录</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">用户管理只对管理员开放。</p>
          <Link
            className="mt-6 inline-block text-sm text-[#0f6b5c] hover:underline"
            href="/login?next=%2Fadmin%2Fusers"
          >
            去登录 →
          </Link>
        </div>
      </main>
    );
  }
  if (!isAdmin) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <h1 className="text-xl font-bold text-[#1f2a2a]">需要管理员权限</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">
            当前账号（{user.display_name}）不是管理员，无法管理用户。
          </p>
          <Link
            className="mt-6 inline-block text-sm text-[#0f6b5c] hover:underline"
            href={user.role === "user" ? "/my" : "/products"}
          >
            ← 返回{user.role === "user" ? "我的记录" : "样衣任务"}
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
            <h1 className="text-xl font-semibold tracking-tight text-[#1f2a2a]">用户管理</h1>
            <p className="mt-1 text-xs text-[#8a9a9a]">内部账号；标注员与复核员分开，不能自审。</p>
          </div>
          <Link className="text-sm text-[#0f6b5c] hover:underline" href="/label">
            ← 回标注队列
          </Link>
        </div>

        {error ? (
          <div className="mt-6 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#f0d5c8] bg-[#fdf1e9] px-3 py-2 text-xs text-[#9a4a24]">
            <span>{error}</span>
            <button
              className="rounded-md border border-[#e6b79d] bg-white px-2.5 py-1 text-[11px] font-medium text-[#9a4a24] hover:border-[#c8912f] disabled:opacity-60"
              disabled={busy}
              onClick={() => void reload()}
              type="button"
            >
              重试
            </button>
          </div>
        ) : null}

        <section className="mt-5 rounded-xl border border-[#d9e2e0] bg-white p-4">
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
              <option value="user">普通用户</option>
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
              {users.length === 0 ? (
                <tr className="border-t border-[#edf2f0]">
                  <td className="px-4 py-10 text-center text-xs text-[#8a9a9a]" colSpan={5}>
                    {error
                      ? "账号列表加载失败，请点击上方“重试”。"
                      : "还没有可管理的账号，先在上方新建一个。"}
                  </td>
                </tr>
              ) : null}
              {users.map((item) => (
                <tr className="border-t border-[#edf2f0]" key={item.id}>
                  <td className="px-4 py-3 font-medium text-[#1f2a2a]">{item.display_name}</td>
                  <td className="px-4 py-3 text-[#5b6b6b]">{item.username}</td>
                  <td className="px-4 py-3">
                    <select
                      className="rounded border border-[#d9e2e0] bg-white px-2 py-1 text-[11px] text-[#5b6b6b] outline-none focus:border-[#0f6b5c] disabled:opacity-50"
                      disabled={busy || item.id === user?.id}
                      onChange={(event) => void changeRole(item, event.target.value as Role)}
                      value={item.role}
                    >
                      <option value="user">普通用户</option>
                      <option value="labeler">标注员</option>
                      <option value="reviewer">复核员</option>
                      <option value="admin">管理员</option>
                    </select>
                  </td>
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
                      <button
                        className="rounded border border-[#e6c9c6] px-2 py-1 text-[11px] text-[#a3423a] hover:border-[#c8912f] disabled:opacity-60"
                        disabled={busy || item.id === user.id}
                        onClick={() => void removeUser(item)}
                        type="button"
                      >
                        删除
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
