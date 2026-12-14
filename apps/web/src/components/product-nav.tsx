"use client";

/**
 * 样衣详情页的标题栏/面包屑（client component，纯展示）
 *
 * 位置：产品向导各步骤页面的顶部信息区（当前主要在标注/详情场景复用）。
 * 输入：title、sku、status、actions（右侧操作按钮插槽）。
 * 输出：面包屑 + 标题 + 状态徽章 + 操作区。
 * 依赖：next/link、ReactNode 类型。
 * 阅读顺序：先看 STATUS 映射，再看 badge 的兜底，最后看 actions 插槽。
 *
 * 坑：status 来自后端，可能新增枚举值；STATUS[status] 取不到时必须有兜底，
 *     否则页面会因 undefined.label 直接崩溃。
 */

import Link from "next/link";
import type { ReactNode } from "react";

import { garmentLabel, marketRegionLabel, type GarmentType } from "@/lib/api";

type ProductNavProps = {
  title: string;
  sku: string;
  status: string;
  /** 品类；老调用方不传时按文胸展示，保持向后兼容。 */
  garmentType?: GarmentType;
  /** 目标市场；老样衣没有该字段时传 GLOBAL，显示为“待选市场”。 */
  marketRegion?: string | null;
  actions?: ReactNode;
};

const STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: "待识别", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
  recognized: { label: "已识别", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  confirmed: { label: "已确认", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  annotated: { label: "已标注", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
};

/**
 * 产品页顶部信息条（受控展示组件）。
 * title/sku 展示产品身份，status 映射为中文状态徽标，
 * actions 由页面注入操作按钮（如刷新、返回列表），组件自身不发请求。
 */
export function ProductNav({
  title,
  sku,
  status,
  garmentType = "bra",
  marketRegion = "GLOBAL",
  actions,
}: ProductNavProps) {
  // 后端新增状态时前端可能还没同步；这里用“原样显示 status”兜底，
  // 保证页面可用，而不是白屏。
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
          {/* 品类徽章和状态徽章并列：状态回答“走到哪一步”，品类回答“这是什么商品”。 */}
          <span className="rounded-full border border-[#d9c9a3] bg-[#fbf7ec] px-2.5 py-1 text-[10px] text-[#8a5a16]">
            {garmentLabel(garmentType)}
          </span>
          {/* 目标市场回答“按哪个市场的平台规则检查”；与品类、状态并列显示。 */}
          <span
            className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-2.5 py-1 text-[10px] text-[#0f6b5c]"
            title="目标市场：决定 TikTok 平台规则按哪个地区过滤"
          >
            市场 {marketRegionLabel(marketRegion)}
          </span>
          <span className="text-[11px] text-[#8a9a9a]">{sku}</span>
        </div>
        {actions ? <div className="flex flex-wrap gap-2">{actions}</div> : null}
      </div>
    </div>
  );
}
