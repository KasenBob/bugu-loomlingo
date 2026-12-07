import Link from "next/link";

import { useAuth } from "@/components/auth-provider";
import { API_BASE } from "@/lib/api";

const ROLE_LABEL: Record<string, string> = {
  admin: "管理员",
  labeler: "标注员",
  reviewer: "复核员",
};

export function SiteHeader() {
  const { user, loading, logout, isAdmin } = useAuth();

  return (
    <header className="border-b border-[#d9e2e0] bg-white/80 backdrop-blur">
      <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
        <Link className="flex items-baseline gap-3" href="/">
          <span className="text-xl font-bold tracking-tight text-[#0f6b5c]">
            布谷织译
          </span>
          <span className="text-[10px] font-semibold tracking-[0.22em] text-[#5b6b6b]">
            LOOMLINGO · PUNING
          </span>
        </Link>
        <nav className="flex items-center gap-5 text-sm text-[#5b6b6b]">
          <Link className="hover:text-[#0f6b5c]" href="/upload">
            上传样衣
          </Link>
          <Link className="hover:text-[#0f6b5c]" href="/label">
            标注
          </Link>
          <Link className="hover:text-[#0f6b5c]" href="/eval">
            评测
          </Link>
          {isAdmin ? (
            <Link className="hover:text-[#0f6b5c]" href="/admin/users">
              用户
            </Link>
          ) : null}
          <a
            className="hover:text-[#0f6b5c]"
            href={`${API_BASE}/docs`}
            target="_blank"
            rel="noreferrer"
          >
            API
          </a>
          {loading ? (
            <span className="text-xs text-[#8a9a9a]">…</span>
          ) : user ? (
            <span className="flex items-center gap-2">
              <span className="text-xs text-[#1f2a2a]">
                {user.display_name}
                <span className="ml-1 text-[10px] text-[#8a9a9a]">
                  {ROLE_LABEL[user.role] ?? user.role}
                </span>
              </span>
              <button
                className="rounded-full border border-[#d9e2e0] px-3 py-1 text-xs text-[#5b6b6b] hover:border-[#0f6b5c] hover:text-[#0f6b5c]"
                onClick={() => void logout()}
                type="button"
              >
                退出
              </button>
            </span>
          ) : (
            <Link
              className="rounded-full bg-[#0f6b5c] px-3 py-1 text-xs text-white hover:bg-[#0c5a4d]"
              href="/login"
            >
              登录
            </Link>
          )}
          <span className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-3 py-1 text-xs text-[#0f6b5c]">
            MVP v0.1
          </span>
        </nav>
      </div>
    </header>
  );
}
