"use client";

/**
 * 标注队列（/label，第 2 步）
 *
 * 位置：标注员/复核员/管理员的主工作台；普通用户会被送回 /my。
 * 输入：筛选状态 filter（pending/rejected/submitted/reviewed/all）。
 * 输出：可批量选择的标注任务列表（8 项属性进度 n/8）、按角色口径的统计数字、
 *       导出 JSONL、管理员删除入口。
 * 依赖：getAnnotationQueue/getAnnotationStats/exportAnnotations/deleteProduct/batchDeleteProducts、useAuth。
 * 阅读顺序：先看两个 effect 的分工（角色重定向 vs 队列加载），
 *           再看 statusOf 的状态映射与表格列，最后看导出、单条删除和批量删除。
 *
 * t156 坑 1：复核员看到的 "pending" 实际含义是“待复核”（后端把提交映射成 submitted），
 *       筛选文案与后端 status 不是一一对应，改文案时别顺手改 key。
 * t156 坑 2：统计与队列由后端按角色范围计算（t103）：labeler 的 pending 含“已驳回”，
 *       reviewer 的 pending 只等于 submitted。前端不要再用 total - submitted - reviewed
 *       自行推算，否则又会和队列数字对不上。
 * t156 坑 3：批量删除仅管理员显示复选框；reviewer 连单条删除按钮都不显示。
 *       删除走 /products/batch-delete，因为标注任务底层是 dataset_type=annotation 的 Product。
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import { useAuth } from "@/components/auth-provider";
import { LabelStepBar } from "@/components/label-step-bar";
import {
  BatchDeleteDialog,
  BatchPagination,
  BatchResultBanner,
  BatchSelectionBar,
  BatchTable,
  type BatchColumn,
  type BatchResultItem,
  type PageSize,
} from "@/components/batch-list";
import {
  API_BASE,
  batchDeleteProducts,
  deleteProduct,
  exportAnnotations,
  garmentLabel,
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

const COLUMNS: BatchColumn[] = [
  { key: "sample", label: "样衣", className: "min-w-[230px]" },
  { key: "category", label: "品类", className: "min-w-[80px]" },
  { key: "status", label: "标注状态", className: "min-w-[130px]" },
  { key: "progress", label: "进度", className: "min-w-[110px]" },
  { key: "labeler", label: "标注员", className: "min-w-[130px]" },
  { key: "time", label: "提交/复核时间", className: "min-w-[140px]" },
  { key: "actions", label: "操作", className: "min-w-[190px] text-right" },
];

type BatchFailure = {
  deletedCount: number;
  notFound: BatchResultItem[];
  failed: BatchResultItem[];
};

// 队列项可能还没有 annotation 记录（null），也可能只是草稿；
// 这两种都算“待标注”。rejected 在待标注里也会出现，但列表要明确标成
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

function formatTime(value: string | null | undefined) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value.slice(0, 16).replace("T", " ");
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

function timeOf(item: AnnotationQueueItem) {
  const record = item.annotation;
  if (!record) return "—";
  return formatTime(record.reviewed_at || record.updated_at || record.created_at);
}

function itemLabel(item: AnnotationQueueItem) {
  return item.product.title || item.product.sku || item.product.id;
}

/**
 * 标注工作台：按状态筛选标注队列，展示进度与角色可执行的操作。
 * 队列数据由后端按角色过滤；前端只负责展示、选择与跳转。
 */
export default function LabelPage() {
  const { user, loading, canReview, isAdmin } = useAuth();
  const isReviewer = user?.role === "reviewer";
  const isLabeler = user?.role === "labeler";
  const canBatchDelete = isAdmin || isLabeler;
  // 标注员只能删待标注（无 annotation）或自己的草稿/驳回；与后端 _can_delete_product 同口径。
  const canDeleteItem = (item: AnnotationQueueItem) =>
    isAdmin ||
    (isLabeler &&
      (!item.annotation ||
        item.annotation.status === "draft" ||
        item.annotation.status === "rejected"));
  const router = useRouter();
  const [items, setItems] = useState<AnnotationQueueItem[]>([]);
  const [stats, setStats] = useState<AnnotationStats | null>(null);
  const [filter, setFilter] = useState("pending");
  const [exporting, setExporting] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [itemsLoading, setItemsLoading] = useState(true);
  const [error, setError] = useState("");
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(20);
  const [batchDialogOpen, setBatchDialogOpen] = useState(false);
  const [batchDeleting, setBatchDeleting] = useState(false);
  const [batchError, setBatchError] = useState("");
  const [batchResult, setBatchResult] = useState<BatchFailure | null>(null);
  // 从详情页/复核页返回时，浏览器可能恢复旧页面状态（bfcache），
  // 导致“已提交/已驳回”的队列仍是旧的。页面重新可见时主动再拉一次。
  const [refreshTick, setRefreshTick] = useState(0);

  useEffect(() => {
    const bump = () => {
      if (!document.hidden) setRefreshTick((value) => value + 1);
    };
    window.addEventListener("focus", bump);
    window.addEventListener("pageshow", bump);
    document.addEventListener("visibilitychange", bump);
    return () => {
      window.removeEventListener("focus", bump);
      window.removeEventListener("pageshow", bump);
      document.removeEventListener("visibilitychange", bump);
    };
  }, []);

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
  }, [filter, user, refreshTick]);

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

  function resetSelection() {
    setSelectedIds(new Set());
  }

  // t159：分页只对当前筛选结果切片；全选/批量删除只作用于当前页。
  const pageCount = Math.max(1, Math.ceil(items.length / pageSize));
  const currentPage = Math.min(page, pageCount);
  const pageItems = useMemo(
    () => items.slice((currentPage - 1) * pageSize, currentPage * pageSize),
    [items, currentPage, pageSize],
  );
  const selectedVisible = useMemo(
    () =>
      canBatchDelete
        ? pageItems.filter(
            (item) =>
              selectedIds.has(item.product.id) &&
              (isAdmin ||
                (isLabeler &&
                  (!item.annotation ||
                    item.annotation.status === "draft" ||
                    item.annotation.status === "rejected"))),
          )
        : [],
    [canBatchDelete, pageItems, selectedIds, isAdmin, isLabeler],
  );

  function toggleRow(id: string, checked: boolean) {
    setSelectedIds((previous) => {
      const next = new Set(previous);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  function toggleAll(checked: boolean) {
    setSelectedIds((previous) => {
      const next = new Set(previous);
      for (const item of pageItems) {
        if (checked) next.add(item.product.id);
        else next.delete(item.product.id);
      }
      return next;
    });
  }

  async function handleDelete(item: AnnotationQueueItem) {
    const label = item.product.title || item.product.sku;
    if (
      !window.confirm(
        `确定删除「${label}」？\n\n会同时删除该标注样衣及其图片、标注、关联 KG 语料，不只是标注记录，且不可恢复。`,
      )
    ) {
      return;
    }
    setDeletingId(item.product.id);
    setError("");
    try {
      await deleteProduct(item.product.id);
      setSelectedIds((previous) => {
        const next = new Set(previous);
        next.delete(item.product.id);
        return next;
      });
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setDeletingId(null);
    }
  }

  function openBatchDelete() {
    if (selectedVisible.length === 0 || batchDeleting) return;
    setBatchError("");
    setBatchDialogOpen(true);
  }

  async function handleBatchDelete() {
    if (batchDeleting || selectedVisible.length === 0) return;
    const ids = selectedVisible.map((item) => item.product.id);
    const snapshot = new Map(items.map((item) => [item.product.id, item]));
    const toItem = (id: string, detail?: string): BatchResultItem => {
      const item = snapshot.get(id);
      return { id, label: item ? itemLabel(item) : id, detail };
    };

    setBatchDeleting(true);
    setBatchError("");
    try {
      const result = await batchDeleteProducts(ids);
      const notFound = result.not_found_ids.map((id) => toItem(id));
      const failed = result.failed.map((item) => toItem(item.id, item.detail));
      setBatchDialogOpen(false);
      setBatchResult({
        deletedCount: result.deleted_ids.length,
        notFound,
        failed,
      });
      // t159：批量删除流程结束后清空选择。
      setSelectedIds(new Set());
      try {
        await refresh();
      } catch (refreshError) {
        setError(refreshError instanceof Error ? refreshError.message : "删除后刷新列表失败");
      }
    } catch (err) {
      setBatchError(err instanceof Error ? err.message : "批量删除失败，请稍后重试");
    } finally {
      setBatchDeleting(false);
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

  const emptyNode =
    error && items.length === 0 ? (
      <span />
    ) : (
      <div>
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
    );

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
          <div
            className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-4 py-3 text-xs text-[#9a6512]"
            role="alert"
          >
            <span>{error}</span>
            <button
              className="rounded-md border border-[#e5c48c] bg-white px-2.5 py-1 text-[11px] font-medium text-[#9a6512] hover:border-[#c8912f]"
              onClick={() => void refresh()}
              type="button"
            >
              重试
            </button>
          </div>
        ) : null}

        {batchResult ? (
          <BatchResultBanner
            deletedCount={batchResult.deletedCount}
            failed={batchResult.failed}
            notFound={batchResult.notFound}
            onClose={() => setBatchResult(null)}
            unit="样衣"
          />
        ) : null}

        <div className="mt-6 flex flex-wrap items-center gap-2">
          {/* 筛选口径按角色区分：
              管理员/标注员看“待标注/待修改/已提交/已复核/全部”；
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
                setPage(1);
                setItemsLoading(true);
                resetSelection();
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

        {canBatchDelete ? (
          <div className="mt-4">
            <BatchSelectionBar
              deleting={batchDeleting}
              onClear={resetSelection}
              onDelete={openBatchDelete}
              selectableCount={pageItems.filter(canDeleteItem).length}
              selectedCount={selectedVisible.length}
            />
          </div>
        ) : null}

        <div className="mt-4">
          <BatchTable
            ariaLabel="标注任务列表"
            columns={COLUMNS}
            empty={emptyNode}
            getRowId={(item) => item.product.id}
            getRowLabel={(item) => itemLabel(item)}
            isRowSelectable={(item) => canDeleteItem(item)}
            loading={itemsLoading}
            minWidthClass="min-w-[1000px]"
            onToggleAll={toggleAll}
            onToggleRow={toggleRow}
            renderCell={(item, columnKey) => {
              const status = statusOf(item, Boolean(isReviewer));
              const src = imageSrc(item.product.image_url);
              const labeler = labelerOf(item) ?? "—";
              const record = item.annotation;
              if (columnKey === "sample") {
                return (
                  <Link className="flex min-w-0 items-center gap-3" href={`/label/${item.product.id}`}>
                    <span className="flex h-11 w-11 shrink-0 items-center justify-center overflow-hidden rounded-lg border border-[#e1e9e6] bg-[#f7faf9]">
                      {src ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img alt={item.product.title} className="h-full w-full object-cover" src={src} />
                      ) : (
                        <span className="text-[10px] text-[#9aa8a5]">无图</span>
                      )}
                    </span>
                    <span className="min-w-0">
                      <span className="block truncate text-sm font-medium hover:text-[#0f6b5c]">
                        {item.product.title}
                      </span>
                      <span className="mt-0.5 block truncate font-mono text-[10px] text-[#9aa8a5]">
                        {item.product.sku}
                      </span>
                    </span>
                  </Link>
                );
              }
              if (columnKey === "category") {
                return (
                  <span className="rounded-full border border-[#d9c9a3] bg-[#fbf7ec] px-2 py-0.5 text-[10px] text-[#8a5a16]">
                    {garmentLabel(item.product.garment_type)}
                  </span>
                );
              }
              if (columnKey === "status") {
                return (
                  <span className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-medium ${status.className}`}>
                    {status.label}
                  </span>
                );
              }
              if (columnKey === "progress") {
                return (
                  <div className="min-w-[86px]">
                    <div className="flex items-center justify-between text-[10px]">
                      <span className="font-semibold tabular-nums text-[#0f6b5c]">
                        {item.progress}/8
                      </span>
                      {record?.status === "rejected" ? (
                        <span
                          className="max-w-[100px] truncate text-[#a4452e]"
                          title={record.review_note || "复核未填写原因"}
                        >
                          待修改
                        </span>
                      ) : null}
                    </div>
                    <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[#eef3f1]">
                      <div
                        className="h-full rounded-full bg-[#0f6b5c]"
                        style={{ width: `${(item.progress / 8) * 100}%` }}
                      />
                    </div>
                  </div>
                );
              }
              if (columnKey === "labeler") {
                return <span className="text-[11px] text-[#5b6b6b]">{labeler}</span>;
              }
              if (columnKey === "time") {
                return (
                  <span className="text-[11px] text-[#8a9a9a]" title={record?.reviewed_at || record?.updated_at || undefined}>
                    {timeOf(item)}
                  </span>
                );
              }
              if (columnKey === "actions") {
                const actionText = isReviewer
                  ? record?.status === "submitted"
                    ? "复核"
                    : "查看"
                  : !record || record.status === "draft" || record.status === "rejected"
                    ? "继续标注"
                    : "查看";
                const isPrimary = isReviewer
                  ? record?.status === "submitted"
                  : !record || record.status === "draft" || record.status === "rejected";
                return (
                  <div className="flex items-center justify-end gap-2">
                    {record?.status === "rejected" ? (
                      <span
                        className="max-w-[150px] truncate text-[10px] text-[#a4452e]"
                        title={record.review_note || undefined}
                      >
                        {record.review_note ? `驳回：${record.review_note}` : "已驳回 · 待修改"}
                      </span>
                    ) : null}
                    <Link
                      className={
                        isPrimary
                          ? "rounded-lg bg-[#0f6b5c] px-2.5 py-1.5 text-[11px] font-medium text-white hover:bg-[#0c5a4d]"
                          : "rounded-lg border border-[#d9e2e0] px-2.5 py-1.5 text-[11px] text-[#5b6b6b] hover:border-[#0f6b5c] hover:text-[#0f6b5c]"
                      }
                      href={`/label/${item.product.id}`}
                    >
                      {actionText}
                    </Link>
                    {/* 管理员可删任意标注样衣；标注员只能删待标注/自己的草稿与被驳回任务。 */}
                    {canDeleteItem(item) ? (
                      <button
                        className="rounded-lg border border-[#f0c9c0] bg-white px-2.5 py-1.5 text-[11px] font-medium text-[#a4452e] hover:bg-[#fdf0ed] disabled:opacity-60"
                        disabled={deletingId === item.product.id || batchDeleting}
                        onClick={() => void handleDelete(item)}
                        title={isAdmin ? "管理员删除" : "删除待标注/自己的草稿"}
                        type="button"
                      >
                        {deletingId === item.product.id ? "删除中…" : "删除"}
                      </button>
                    ) : null}
                  </div>
                );
              }
              return null;
            }}
            rows={pageItems}
            selectedIds={selectedIds}
            selectionEnabled={canBatchDelete}
          />
          {!itemsLoading && items.length > 0 ? (
            <BatchPagination
              disabled={batchDeleting}
              onPageChange={(nextPage) => {
                setPage(nextPage);
                resetSelection();
              }}
              onPageSizeChange={(nextSize) => {
                setPageSize(nextSize);
                setPage(1);
                resetSelection();
              }}
              page={currentPage}
              pageCount={pageCount}
              pageSize={pageSize}
              total={items.length}
            />
          ) : null}
        </div>
      </div>

      {canBatchDelete ? (
        <BatchDeleteDialog
          count={selectedVisible.length}
          deleting={batchDeleting}
          description="会同时删除选中的标注样衣及其图片、标注、关联 KG 语料，不只是标注记录；每条都会单独校验权限并级联清理，关联数据不再保留。"
          error={batchError}
          onCancel={() => {
            if (batchDeleting) return;
            setBatchDialogOpen(false);
            setBatchError("");
          }}
          onConfirm={() => void handleBatchDelete()}
          open={batchDialogOpen}
          unit="样衣"
          warning="批量删除会同时删除该标注样衣及其图片、标注、关联 KG 语料，不只是标注记录，且不可恢复；部分记录失败会逐条列出，不会算作成功。"
        />
      ) : null}
    </main>
  );
}
