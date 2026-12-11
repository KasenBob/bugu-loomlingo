"use client";

import Link from "next/link";
import type { ReactNode } from "react";

type ProductNavProps = {
  title: string;
  sku: string;
  status: string;
  actions?: ReactNode;
};

const STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: "待识别", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
  recognized: { label: "已识别", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  confirmed: { label: "已确认", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  annotated: { label: "已标注", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
};

export function ProductNav({ title, sku, status, actions }: ProductNavProps) {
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
    </div>
  );
}
