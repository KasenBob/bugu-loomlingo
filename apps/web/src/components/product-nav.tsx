"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

type ProductNavProps = {
  id: string;
  title: string;
  sku: string;
  status: string;
  actions?: ReactNode;
  showWorkflow?: boolean;
};

const STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: "待识别", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
  recognized: { label: "已识别", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  confirmed: { label: "已确认", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  annotated: { label: "已标注", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
};

export function ProductNav({
  id,
  title,
  sku,
  status,
  actions,
  showWorkflow = true,
}: ProductNavProps) {
  const pathname = usePathname();
  const base = `/products/${id}`;
  const tabs = [
    { href: base, label: "识别结果", active: pathname === base },
    ...(showWorkflow
      ? [
          { href: `${base}/studio`, label: "内容工厂", active: pathname.endsWith("/studio") },
          { href: `${base}/compliance`, label: "合规检查", active: pathname.endsWith("/compliance") },
          { href: `${base}/detail`, label: "详情页", active: pathname.endsWith("/detail") },
          { href: `${base}/gallery`, label: "套图", active: pathname.endsWith("/gallery") },
        ]
      : []),
  ];
  const badge = STATUS[status] ?? {
    label: status,
    tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]",
  };

  return (
    <div className="mb-6">
      <div className="flex flex-wrap items-center gap-2 text-xs text-[#8a9a9a]">
        <Link className="hover:text-[#0f6b5c]" href="/products">
          样衣任务
        </Link>
        <span>/</span>
        <span className="max-w-[320px] truncate text-[#5b6b6b]">{title}</span>
      </div>

      <div className="mt-3 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex min-w-0 flex-wrap items-center gap-3">
          <h1 className="max-w-[420px] truncate text-xl font-semibold tracking-tight text-[#1f2a2a]">
            {title}
          </h1>
          <span className={`rounded-full border px-2.5 py-1 text-[10px] ${badge.tone}`}>
            {badge.label}
          </span>
          <span className="text-[11px] text-[#8a9a9a]">{sku}</span>
        </div>
        {actions ? <div className="flex flex-wrap gap-2">{actions}</div> : null}
      </div>

      <nav className="mt-4 flex items-center gap-1 border-b border-[#d9e2e0]">
        {tabs.map((tab) => (
          <Link
            className={`-mb-px border-b-2 px-3 py-2 text-sm transition ${
              tab.active
                ? "border-[#0f6b5c] font-medium text-[#0f6b5c]"
                : "border-transparent text-[#5b6b6b] hover:text-[#1f2a2a]"
            }`}
            href={tab.href}
            key={tab.href}
          >
            {tab.label}
          </Link>
        ))}
      </nav>
    </div>
  );
}
