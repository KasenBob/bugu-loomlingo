"use client";

/**
 * 标注队列（/label，第 2 步）
 *
 * 位置：标注员/复核员/管理员的主工作台；普通用户会被送回 /my。
 * 输入：筛选状态 filter（pending/rejected/submitted/reviewed/all）。
 * 输出：任务卡片（8 项属性进度 n/8 + 选填结构化字段）、按角色口径的统计数字、
 *       导出 JSONL、管理员删除入口。
 * 依赖：getAnnotationQueue/getAnnotationStats/exportAnnotations/deleteProduct、useAuth。
 * 阅读顺序：先看两个 effect 的分工（角色重定向 vs 队列加载），
 *           再看 statusOf 的状态映射，最后看导出与删除的副作用处理。
 *
 * 坑 1：复核员看到的 "pending" 实际含义是“待复核”（后端把提交映射成 submitted），
 *       筛选文案与后端 status 不是一一对应，改文案时别顺手改 key。
 * 坑 2：统计与队列由后端按角色范围计算（t103）：labeler 的 pending 含“已驳回”，
 *       reviewer 的 pending 只等于 submitted。前端不要再用 total - submitted - reviewed
 *       自行推算，否则又会和队列数字对不上。
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import { useAuth } from "@/components/auth-provider";
import { LabelStepBar } from "@/components/label-step-bar";
import {
  API_BASE,
  deleteProduct,
  exportAnnotations,
  getAnnotationQueue,
  getAnnotationStats,
  type AnnotationQueueItem,
  type AnnotationStats,
} from "@/lib/api";

const FILTERS = [
  { key: "pending", label: "待标注" },
  { key: "rejected", label: "待修改" },
  { key: "submitted", label: "已提交" },
  { key: "reviewed", label: "已复核" },
  { key: "all", label: "全部" },
];

// 复核员只处理已提交待复核与已复核任务：草稿/驳回不属于复核范围，
// 所以不要展示“待标注/待修改”筛选项。
const REVIEWER_FILTERS = [
  { key: "pending", label: "待复核" },
  { key: "reviewed", label: "已复核" },
  { key: "all", label: "全部" },
];

// 队列项可能还没有 annotation 记录（null），也可能只是草稿；
// 这两种都算“待标注”。rejected 在待标注里也会出现，但卡片要明确标成
// “已驳回 · 待修改”，避免标注员漏掉被退回的任务。
function statusOf(item: AnnotationQueueItem, isReviewer: boolean) {
  if (!item.annotation || item.annotation.status === "draft") {
    return { label: "待标注", className: "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]" };
  }
  if (item.annotation.status === "submitted") {
    return {
      label: isReviewer ? "待复核" : "已提交",
      className: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]",
    };
  }
  if (item.annotation.status === "rejected") {
    return { label: "已驳回 · 待修改", className: "border-[#f0c9c0] bg-[#fdf0ed] text-[#a4452e]" };
  }
  return { label: "已复核", className: "border-[#cfe0da] bg-[#e8f1ee] text-[#0f6b5c]" };
}

// t103 后端在详情/队列里补了原标注员的 username 与当前显示名；
// 老数据可能只有 labeler 显示名快照，按优先级兜底。
function labelerOf(item: AnnotationQueueItem) {
  const record = item.annotation;
  if (!record) return null;
  return record.labeler_display_name || record.labeler || record.labeler_username || "—";
}

function imageSrc(url: string | null) {
  if (!url) return null;
  return url.startsWith("http") ? url : `${API_BASE}${url}`;
}

/**
 * 标注工作台：按状态筛选标注队列，展示进度与角色可执行的操作。
 * 队列数据由后端按角色过滤；前端只负责展示与跳转。
 */
export default function LabelPage() {
  const { user, loading, canReview, isAdmin } = useAuth();
  const isReviewer = user?.role === "reviewer";
  const router = useRouter();
  const [items, setItems] = useState<AnnotationQueueItem[]>([]);
  const [stats, setStats] = useState<AnnotationStats | null>(null);
  const [filter, setFilter] = useState("pending");
  const [exporting, setExporting] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [itemsLoading, setItemsLoading] = useState(true);
  const [error, setError] = useState("");

  // 普通用户没有标注权限，直接送回“我的记录”；用 replace 避免返回键又进来。
  useEffect(() => {
    if (!loading && user?.role === "user") {
      router.replace("/my");
    }
  }, [loading, user, router]);

  // filter 或 user 变化时重新拉队列 + 统计。
  // 两个请求用 Promise.all 并发，任一失败都进入错误态；
  // itemsLoading 在 finally 里复位，保证加载骨架一定会消失。
  useEffect(() => {
    if (!user) return;
    let cancelled = false;
    Promise.all([getAnnotationQueue(filter), getAnnotationStats()])
      .then(([queue, nextStats]) => {
        if (cancelled) return;
        setItems(queue);
        setStats(nextStats);
        setError("");
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载标注队列失败");
      })
      .finally(() => {
        if (!cancelled) setItemsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [filter, user]);

  // 删除成功后复用同一套“拉队列 + 统计”逻辑；
  // nextFilter 允许调用方指定筛选（当前删除场景传默认值）。
  async function refresh(nextFilter?: string) {
    setItemsLoading(true);
    try {
      const [queue, nextStats] = await Promise.all([
        getAnnotationQueue(nextFilter ?? filter),
        getAnnotationStats(),
      ]);
      setItems(queue);
      setStats(nextStats);
      setError("");
    } finally {
      setItemsLoading(false);
    }
  }

  async function handleDelete(item: AnnotationQueueItem) {
    const label = item.product.title || item.product.sku;
    if (
      !window.confirm(
        `确定删除「${label}」？\n\n图片、标注和生成记录会一起删除，且不可恢复。`,
      )
    ) {
      return;
    }
    setDeletingId(item.product.id);
    setError("");
    try {
      await deleteProduct(item.product.id);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setDeletingId(null);
    }
  }

  // 导出是二进制 Blob，不走 api.ts 的 JSON request：
  // 1) createObjectURL 生成临时地址；2) 动态 <a download> 触发下载；
  // 3) 立刻 revokeObjectURL 释放内存。
  // 坑：revoke 太早可能让部分浏览器下载失败；若遇到，可延后到 setTimeout 里释放。
  async function handleExport() {
    setExporting(true);
    setError("");
    try {
      const blob = await exportAnnotations();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "bugu-annotations.jsonl";
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "导出失败");
    } finally {
      setExporting(false);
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

  if (!user) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <h1 className="text-xl font-bold">请先登录</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">
            标注和复核都需要账号；请用老师分配的账号登录。
          </p>
          <Link
            className="mt-6 inline-block text-sm text-[#0f6b5c] hover:underline"
            href="/login?next=%2Flabel"
          >
            去登录 →
          </Link>
        </div>
      </main>
    );
  }

  // 统计卡片严格使用后端 stats（与队列同一角色范围），文案随角色切换：
  // - labeler：我的任务（未标注 + 自己标注）；pending 含草稿与驳回，rejected 单独展示待修改；
  // - reviewer：我的复核队列（pending 仅等于 submitted），不出现“待标注”；
  // - admin：全部任务。
  const scopeTitle = isReviewer ? "我的复核队列" : isAdmin ? "全部任务" : "我的任务";
  const scopeHint = isReviewer
    ? "仅统计你可见的已提交/已复核任务；数字与下方队列同一口径。"
    : isAdmin
      ? "统计全部标注任务；待标注含未标注、草稿与已驳回。"
      : "仅统计未标注任务与你本人标注的任务；数字与下方队列同一口径。";
  const statCards = isReviewer
    ? [
        ["总计", stats?.total ?? 0, "件样衣"],
        ["待复核", stats?.submitted ?? 0, "已提交、等待你复核"],
        ["已复核", stats?.reviewed ?? 0, "可用于评测"],
      ]
    : [
        ["总计", stats?.total ?? 0, "件样衣"],
        ["待标注", stats?.pending ?? 0, "含草稿与已驳回"],
        ["待修改", stats?.rejected ?? 0, "已驳回，需返工重提"],
        ["已提交", stats?.submitted ?? 0, "等待复核"],
        ["已复核", stats?.reviewed ?? 0, "可用于评测"],
      ];
  const visibleFilters = isReviewer ? REVIEWER_FILTERS : FILTERS;
  const pendingEmpty = filter === "pending" && !isReviewer;

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-10">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <div className="text-[11px] font-semibold tracking-[0.16em] text-[#c8912f]">
              STEP 02 · 标注队列
            </div>
            <h1 className="mt-1 text-xl font-semibold tracking-tight">
              {isReviewer ? "我的复核队列" : isAdmin ? "全部标注队列" : "我的标注队列"}
            </h1>
            <p className="mt-1 text-xs text-[#8a9a9a]">
              {isReviewer
                ? "从队列选择已提交任务进行复核；待复核按 submitted、已复核按 reviewed 统计。"
                : "从队列选择任务，完成 8 属性标注、提交与复核。"}
            </p>
          </div>
          {canReview ? (
            <button
              className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c] disabled:opacity-60"
              disabled={exporting}
              onClick={() => void handleExport()}
              type="button"
            >
              {exporting ? "导出中…" : "导出 JSONL"}
            </button>
          ) : null}
        </div>

        <div className="mt-5">
          <LabelStepBar activeStep={2} canUpload={user.role !== "reviewer"} />
        </div>

        <div className="mt-6 flex flex-wrap items-end justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold">{scopeTitle}</h2>
            <p className="mt-0.5 text-[11px] text-[#8a9a9a]">{scopeHint}</p>
          </div>
          <span className="text-[11px] text-[#8a9a9a]">统计与队列同一数据范围</span>
        </div>
        <section
          className={`mt-3 grid gap-3 ${isReviewer ? "sm:grid-cols-3" : "grid-cols-2 sm:grid-cols-5"}`}
        >
          {statCards.map(([label, value, note]) => (
            <div className="rounded-xl border border-[#e1e9e6] bg-white p-4" key={String(label)}>
              <div className="text-[10px] tracking-wide text-[#5b6b6b]">{label}</div>
              <div className="mt-1 text-2xl font-bold tabular-nums text-[#0f6b5c]">{value}</div>
              <div className="mt-1 text-[10px] text-[#9aa8a5]">{note}</div>
            </div>
          ))}
        </section>

        {error ? (
          <div className="mt-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-4 py-3 text-xs text-[#9a6512]">
            {error}
          </div>
        ) : null}

        <div className="mt-6 flex flex-wrap gap-2">
          {/* 筛选口径按角色区分：
                      管理员/标注员看“待标注/已提交/已复核/全部”；
                      复核员只看“待复核/已复核/全部”，避免把草稿当成待复核。 */}
          {visibleFilters.map((item) => (
            <button
              className={`rounded-full border px-4 py-1.5 text-xs font-medium ${
                filter === item.key
                  ? "border-[#0f6b5c] bg-[#0f6b5c] text-white"
                  : "border-[#d9e2e0] bg-white text-[#5b6b6b]"
              }`}
              key={item.key}
              onClick={() => {
                if (filter === item.key) return;
                setFilter(item.key);
                setItemsLoading(true);
              }}
              type="button"
            >
              {item.label}
            </button>
          ))}
        </div>
        {!itemsLoading && !error ? (
          <p className="mt-2 text-[11px] text-[#8a9a9a]">
            当前筛选「{visibleFilters.find((item) => item.key === filter)?.label ?? filter}」共{" "}
            {items.length} 项
            {!isReviewer && filter === "pending"
              ? `（与统计“待标注”${stats?.pending ?? 0} 一致）`
              : ""}
          </p>
        ) : null}

        {itemsLoading ? (
          <div className="mt-10 rounded-2xl border border-[#e1e9e6] bg-white py-16 text-center">
            <div className="text-sm font-medium">加载中…</div>
            <p className="mt-2 text-xs text-[#9aa8a5]">正在读取当前筛选下的标注任务。</p>
          </div>
        ) : error && items.length === 0 ? null : items.length === 0 ? (
          <div className="mt-10 rounded-2xl border border-[#e1e9e6] bg-white py-16 text-center">
            <div className="text-sm font-medium">
              {isReviewer
                ? filter === "pending"
                  ? "当前没有待复核任务"
                  : "当前筛选下没有任务"
                : pendingEmpty
                  ? "还没有待标注任务"
                  : filter === "rejected"
                    ? "当前没有待修改的驳回任务"
                    : "当前筛选下没有任务"}
            </div>
            <p className="mt-2 text-xs text-[#9aa8a5]">
              {/* 复核员没有上传权限，不能引导到 /label/upload（进去只有只读提示）。 */}
              {user.role === "reviewer"
                ? "当前筛选下没有待复核任务，可以切换到其他筛选。"
                : pendingEmpty
                  ? "请先到第 1 步上传样衣；上传成功后会自动进入这里，或切换到其他筛选查看已提交/已复核任务。"
                  : "可以切换到其他筛选，或到第 1 步上传新的样衣。"}
            </p>
            {user.role !== "reviewer" && (filter === "pending" || filter === "all") ? (
              <Link
                className="mt-4 inline-flex rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
                href="/label/upload"
              >
                去第 1 步上传 →
              </Link>
            ) : null}
          </div>
        ) : (
          <div className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {items.map((item) => {
              const status = statusOf(item, Boolean(isReviewer));
              const src = imageSrc(item.product.image_url);
              const labeler = labelerOf(item);
              const rejected = item.annotation?.status === "rejected";
              return (
                <div
                  className="group relative overflow-hidden rounded-2xl border border-[#e1e9e6] bg-white transition hover:-translate-y-0.5 hover:border-[#bcd4cc]"
                  key={item.product.id}
                >
                  <Link className="block" href={`/label/${item.product.id}`}>
                    <div className="relative aspect-[4/3] bg-[#f7faf9]">
                      {src ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img alt={item.product.title} className="h-full w-full object-cover" src={src} />
                      ) : (
                        <div className="flex h-full items-center justify-center text-xs text-[#9aa8a5]">
                          暂无图片
                        </div>
                      )}
                      <span className={`absolute left-3 top-3 rounded-full border px-2.5 py-1 text-[10px] font-medium ${status.className}`}>
                        {status.label}
                      </span>
                    </div>
                    <div className="p-4">
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <h3 className="line-clamp-1 text-sm font-semibold">{item.product.title}</h3>
                          <p className="mt-1 font-mono text-[10px] text-[#9aa8a5]">{item.product.sku}</p>
                        </div>
                        <span className="text-xs font-semibold tabular-nums text-[#0f6b5c]">
                          {item.progress}/8
                        </span>
                      </div>
                      <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-[#eef3f1]">
                        <div
                          className="h-full rounded-full bg-[#0f6b5c]"
                          style={{ width: `${(item.progress / 8) * 100}%` }}
                        />
                      </div>
                      {rejected ? (
                        <div className="mt-3 rounded-lg border border-[#f0c9c0] bg-[#fdf0ed] px-2.5 py-2 text-[11px] leading-5 text-[#a4452e]">
                          <div className="font-medium">
                            已驳回 · 待修改
                            {item.annotation?.review_note
                              ? `：${item.annotation.review_note}`
                              : "（复核未填写原因，请打开任务查看并修改）"}
                          </div>
                          {Boolean(item.annotation?.reviewed_at) ? (
                            <div className="mt-0.5 text-[10px] opacity-80">
                              驳回时间：{item.annotation?.reviewed_at?.slice(0, 16).replace("T", " ")}
                            </div>
                          ) : null}
                        </div>
                      ) : null}
                      {labeler && (isReviewer || isAdmin) ? (
                        <div className="mt-2 text-[10px] text-[#8a9a9a]">标注员：{labeler}</div>
                      ) : null}
                    </div>
                  </Link>
                  {/* 删除是管理员专属的高危操作：会连带删除图片、标注与生成记录。
                              按钮放在卡片右上角并单独做 deletingId 防重复点击。 */}
                  {isAdmin ? (
                    <button
                      className="absolute right-3 top-3 z-10 rounded-md border border-[#f0c9c0] bg-white/95 px-2.5 py-1 text-[10px] font-medium text-[#a4452e] shadow-sm hover:bg-[#fdf0ed] disabled:opacity-60"
                      disabled={deletingId === item.product.id}
                      onClick={() => void handleDelete(item)}
                      title="仅管理员可删除"
                      type="button"
                    >
                      {deletingId === item.product.id ? "删除中…" : "删除"}
                    </button>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </main>
  );
}
