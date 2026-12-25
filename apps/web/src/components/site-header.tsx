"use client";

/**
 * 全站顶部导航（client component）
 *
 * 位置：几乎所有页面顶部都会渲染；负责品牌、模块导航、当前用户与退出。
 * 输入：无 props；从 useAuth() 读取 user/loading/logout/isAdmin。
 * 输出：<header>；导航项根据角色动态变化。
 * 依赖：next/link、next/navigation 的 usePathname、Suspense、AuthProvider、API_BASE。
 * 阅读顺序：先看 NAV/USER_NAV 的匹配函数，再看 SiteHeader 里的角色分支，
 *           最后看 Suspense 包裹 HeaderNav 的原因。
 *
 * 坑：普通用户（role=user）只看到“我的记录”，管理员额外看到“用户”；
 *     不要把角色判断散落到各个 Link 上，集中在这里便于维护。
 */

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Suspense } from "react";

import { useAuth } from "@/components/auth-provider";
import { API_BASE } from "@/lib/api";

const ROLE_LABEL: Record<string, string> = {
  admin: "管理员",
  labeler: "标注员",
  reviewer: "复核员",
  user: "普通用户",
};

type NavItem = {
  href: string;
  label: string;
  match: (path: string) => boolean;
};

// 普通用户看不到标注/评测等内部模块，只保留“我的记录”。
// match 用 startsWith 而不是全等，保证详情页（/my/xxx）也能高亮父级菜单。
const USER_NAV: NavItem[] = [
  {
    href: "/my",
    label: "我的记录",
    match: (path: string) => path.startsWith("/my"),
  },
];

// 复核员只做标注复核与评测查看，不进入样衣任务/工作台列表：
// 即使后端允许只读，也不在导航暴露入口（t65 P2-2 / t66）。
const REVIEWER_NAV: NavItem[] = [
  {
    href: "/label",
    label: "标注",
    match: (path: string) => path.startsWith("/label"),
  },
  {
    href: "/kg-data",
    label: "语料",
    match: (path: string) => path.startsWith("/kg-data"),
  },
  {
    href: "/eval",
    label: "评测",
    match: (path: string) => path.startsWith("/eval"),
  },
];

const NAV: NavItem[] = [
  { href: "/", label: "工作台", match: (path: string) => path === "/" },
  {
    href: "/products",
    label: "样衣任务",
    match: (path: string) => path.startsWith("/products"),
  },
  {
    href: "/label",
    label: "标注",
    match: (path: string) => path.startsWith("/label"),
  },
  {
    href: "/kg-data",
    label: "语料",
    match: (path: string) => path.startsWith("/kg-data"),
  },
  {
    href: "/eval",
    label: "评测",
    match: (path: string) => path.startsWith("/eval"),
  },
];

function HeaderNav({ items }: { items: NavItem[] }) {
  const pathname = usePathname();
  return (
    <nav className="flex min-w-0 items-center gap-1 overflow-x-auto text-sm">
      {items.map((item) => {
        const active = item.match(pathname);
        return (
          <Link
            className={`shrink-0 rounded-lg px-3 py-1.5 transition ${
              active
                ? "bg-[#eaf4f0] font-medium text-[#0f6b5c]"
                : "text-[#5b6b6b] hover:bg-[#f4f7f6] hover:text-[#1f2a2a]"
            }`}
            href={item.href}
            key={item.href}
          >
            {item.label}
          </Link>
        );
      })}
    </nav>
  );
}

/**
 * 全站顶部导航（客户端组件，无 props）。
 * 根据 useAuth() 的 user/role 决定展示哪些入口：
 * 普通用户只看“我的记录”；复核员只看“标注/评测”；标注员/管理员保留全站入口。
 * 退出登录会调用 AuthProvider.logout，失败也会清本地 token。
 */
export function SiteHeader() {
  const { user, loading, logout, isAdmin } = useAuth();

  // 权限矩阵（显示层，真正鉴权仍由后端负责）：
  //   未登录 -> 空；普通用户 -> 仅“我的记录”；复核员 -> 仅“标注/评测”；
  //   标注员 -> 全站导航；管理员 -> 全站导航 + 用户管理。
  // 未登录时不能 fallback 到完整 NAV，复核员也不能看到“样衣任务”。
  const items: NavItem[] = !user
    ? []
    : user.role === "user"
      ? USER_NAV
      : user.role === "reviewer"
        ? REVIEWER_NAV
        : isAdmin
          ? [
              ...NAV,
              {
                href: "/admin/users",
                label: "用户",
                match: (path: string) => path.startsWith("/admin"),
              },
            ]
          : NAV;

  return (
    <header className="sticky top-0 z-40 border-b border-[#d9e2e0] bg-white/95 backdrop-blur">
      <div className="mx-auto flex h-14 max-w-7xl items-center justify-between gap-4 px-5">
        <div className="flex min-w-0 items-center gap-6">
          <Link
            className="flex shrink-0 items-center gap-2.5"
            href={
              user?.role === "user"
                ? "/my"
                : user?.role === "reviewer"
                  ? "/label"
                  : "/"
            }
          >
            <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#0f6b5c] text-sm font-bold text-white">
              布
            </span>
            <span className="leading-none">
              <span className="block text-[15px] font-bold tracking-tight text-[#173b36]">
                布谷织译
              </span>
              <span className="mt-1 block text-[8px] font-semibold tracking-[0.18em] text-[#8a9a9a]">
                LOOMLINGO
              </span>
            </span>
          </Link>

          {/* HeaderNav 里调用了 usePathname()。Next 16 在预渲染时要求这类
                      动态 hook 处于 Suspense 边界内，否则 build 会报错；
                      fallback 用同尺寸骨架，避免导航条在 hydration 时跳动。 */}
          <Suspense fallback={<div className="h-8 w-56 rounded-lg bg-[#f4f7f6]" />}>
            <HeaderNav items={items} />
          </Suspense>
        </div>

        <div className="flex shrink-0 items-center gap-3">
          <a
            className="hidden text-xs text-[#8a9a9a] hover:text-[#0f6b5c] sm:block"
            href={`${API_BASE}/api/docs`}
            rel="noreferrer"
            target="_blank"
          >
            接口文档
          </a>
          {loading ? (
            <span className="h-8 w-20 animate-pulse rounded-lg bg-[#eef2f0]" />
          ) : user ? (
            <div className="flex items-center gap-2">
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[#eaf4f0] text-xs font-semibold text-[#0f6b5c]">
                {user.display_name.slice(0, 1)}
              </span>
              <span className="hidden leading-tight sm:block">
                <span className="block text-xs font-medium text-[#1f2a2a]">
                  {user.display_name}
                </span>
                <span className="block text-[10px] text-[#8a9a9a]">
                  {ROLE_LABEL[user.role] ?? user.role}
                </span>
              </span>
              <button
                className="rounded-lg px-2 py-1 text-xs text-[#8a9a9a] hover:bg-[#f4f7f6] hover:text-[#1f2a2a]"
                onClick={() => void logout()}
                type="button"
              >
                退出
              </button>
            </div>
          ) : (
            <Link
              className="rounded-lg bg-[#0f6b5c] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#0c5a4d]"
              href="/login"
            >
              登录
            </Link>
          )}
        </div>
      </div>
    </header>
  );
}
