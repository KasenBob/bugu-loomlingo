"use client";

/**
 * 知识图谱训练语料队列（/kg-data）
 *
 * 位置：面向标注员/复核员/管理员的独立训练语料入口，与样衣 8 属性“标注”页分开；
 * 导航由 site-header 按角色控制，普通用户看不到入口，直接访问会被送回 /my。
 *
 * 输入：后端 `GET /kg-text-samples?status=...` 返回的队列与 stats；
 *       标注队列 `GET /annotations/queue?status=all` 里的标注样衣（dataset_type=annotation）
 *       用于卡片缩略图与“新建语料”时选择来源样衣，不是六步流程商品。
 * 输出：统计卡、状态筛选、可批量选择的语料列表；标注员/管理员可创建空白草稿并跳转详情页，
 *       管理员可删除任意语料、标注员仅可删除自己的草稿/已驳回语料（t156 列表 + 批量删除）。
 *
 * 依赖：useAuth（仅做页面级守卫）、listKgTextSamples/createKgTextSample/deleteKgTextSample/
 *       batchDeleteKgTextSamples、getAnnotationQueue、lib/kg-data 的标签工具、BatchTable 系列组件。
 *
 * 阅读顺序：角色守卫 effect -> 队列加载 effect -> 标注样衣加载 effect -> 创建动作 -> 渲染。
 *
 * 坑 1：统计卡必须直接用后端 `stats`（已按角色可见范围计算）。复核员看不到草稿/驳回，
 *       响应里的 draft/rejected 会是 0；不要用前端自己从 items 重新推算，否则和队列口径不一致。
 * 坑 2：复核员只能筛 pending/reviewed/all（pending 等价于 submitted），不要给他展示
 *       “草稿/已驳回”筛选项，否则后端按可见范围返回空集，看起来像丢数据。
 * 坑 3：`pending` 对标注员/管理员意味着“草稿 + 已驳回（待处理）”，对复核员意味着
 *       “已提交待复核”。同一个 key，文案要按角色切换。
 * 坑 4：创建接口只收 product_id；创建成功后样本是空白草稿，需要跳详情页填写原文/实体/关系。
 * 坑 5：语料来源必须是标注数据集样衣（/label 的标注任务），不能混入六步流程商品。
 *       getAnnotationQueue 已按角色过滤（labeler 仅未标注+自己的；admin 全部），
 *       这里再兜底过滤 dataset_type，避免后端/旧数据混入 workflow 商品。
 * 坑 6（t156）：批量删除时 labeler 只能选自己的 draft/rejected；reviewer 不显示复选框与删除按钮；
 *       切换状态/来源/风格筛选时清空选择，避免删除被筛选隐藏的行。
 *       服务端整体 200 仍可能带 failed，必须逐条展示失败明细，不能当成全部成功。
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import { useAuth } from "@/components/auth-provider";
import { KgDeleteDialog } from "@/components/kg-delete-dialog";
import {
  API_BASE,
  batchDeleteKgTextSamples,
  createKgTextSample,
  deleteKgTextSample,
  downloadKgExport,
  getAnnotationQueue,
  listKgTextSamples,
  type AnnotationQueueItem,
  type KgQueueStatus,
  type KgSampleListResponse,
  type KgStats,
  type KgTextSample,
  type KgTeacherStyle,
  type Product,
  type User,
} from "@/lib/api";
import { garmentLabel } from "@/lib/api";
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
  KG_TEACHER_STYLES,
  kgSourceLabel,
  kgSplitLabel,
  kgStatusLabel,
  kgTeacherStyleLabel,
} from "@/lib/kg-data";

const EMPTY_STATS: KgStats = { total: 0, draft: 0, submitted: 0, reviewed: 0, rejected: 0 };

type FilterOption = { key: KgQueueStatus; label: string };
type SourceFilter = "all" | "real" | "teacher_synthetic";
type StyleFilter = "all" | KgTeacherStyle;

const SOURCE_FILTERS: Array<{ key: SourceFilter; label: string }> = [
  { key: "all", label: "全部来源" },
  { key: "real", label: "真实语料" },
  { key: "teacher_synthetic", label: "教师合成" },
];

const STYLE_FILTERS: Array<{ key: StyleFilter; label: string }> = [
  { key: "all", label: "全部风格" },
  ...KG_TEACHER_STYLES.map((style) => ({ key: style.key, label: style.label })),
];

// 标注员/管理员：pending = 草稿 + 已驳回（待处理），再分别提供精准筛选。
const EDITOR_FILTERS: FilterOption[] = [
  { key: "pending", label: "待处理" },
  { key: "draft", label: "草稿" },
  { key: "submitted", label: "已提交" },
  { key: "reviewed", label: "已复核" },
  { key: "rejected", label: "已驳回" },
  { key: "all", label: "全部" },
];

// 复核员：rejected 不在可见范围，且 pending 只等于 submitted。
const REVIEWER_FILTERS: FilterOption[] = [
  { key: "pending", label: "待复核" },
  { key: "reviewed", label: "已复核" },
  { key: "all", label: "全部" },
];

function imageSrc(url: string | null | undefined) {
  if (!url) return null;
  return url.startsWith("http") ? url : `${API_BASE}${url}`;
}

function errorMessage(err: unknown, fallback: string) {
  return err instanceof Error ? err.message : fallback;
}

/** 状态徽章配色：草稿/驳回是待办色，提交是进行色，复核是完成色。 */
function statusClass(status: string) {
  if (status === "draft") {
    return "border-[#d9e2e0] bg-[#f4f7f6] text-[#5b6b6b]";
  }
  if (status === "rejected") {
    return "border-[#f0c9c0] bg-[#fdf0ed] text-[#a4452e]";
  }
  if (status === "submitted") {
    return "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]";
  }
  if (status === "reviewed") {
    return "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]";
  }
  return "border-[#d9e2e0] bg-white text-[#5b6b6b]";
}

/**
 * 标注队列里样衣的 8 属性标注状态（用于新建语料时判断来源是否已标注）。
 * 注意：这里展示的是 /label 标注任务状态，不是语料样本的“草稿/已提交/已复核”状态。
 */
function annotationStatusMeta(item: AnnotationQueueItem) {
  if (!item.annotation) {
    return {
      label: "未标注",
      className: "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]",
    };
  }
  if (item.annotation.status === "draft") {
    return {
      label: "草稿",
      className: "border-[#d9e2e0] bg-[#f4f7f6] text-[#5b6b6b]",
    };
  }
  if (item.annotation.status === "submitted") {
    return {
      label: "已提交",
      className: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]",
    };
  }
  if (item.annotation.status === "reviewed") {
    return {
      label: "已复核",
      className: "border-[#cfe0da] bg-[#e8f1ee] text-[#0f6b5c]",
    };
  }
  if (item.annotation.status === "rejected") {
    return {
      label: "已驳回",
      className: "border-[#f0c9c0] bg-[#fdf0ed] text-[#a4452e]",
    };
  }
  return {
    label: item.annotation.status || "未知状态",
    className: "border-[#d9e2e0] bg-white text-[#5b6b6b]",
  };
}

function categoryOf(sample: KgTextSample, product?: Product) {
  // 后端 category 与标注样衣的 garment_type 同源；优先用样衣实时品类，失败时回退样本字段。
  return garmentLabel(product?.garment_type ?? sample.category);
}

/** 单条/批量删除共用同一权限语义：管理员任意，标注员仅自己的草稿/已驳回。 */
function canDeleteKgSample(item: KgTextSample, user: User | null) {
  if (!user) return false;
  if (user.role === "admin") return true;
  return (
    user.role === "labeler" &&
    item.labeler_id === user.id &&
    (item.status === "draft" || item.status === "rejected")
  );
}

const KG_COLUMNS: BatchColumn[] = [
  { key: "corpus", label: "语料 / 来源", className: "min-w-[200px]" },
  { key: "sample", label: "标注样衣", className: "min-w-[185px]" },
  { key: "category", label: "品类", className: "min-w-[58px]" },
  { key: "status", label: "状态", className: "min-w-[68px]" },
  { key: "split", label: "split", className: "min-w-[100px]" },
  { key: "labeler", label: "标注员", className: "min-w-[88px]" },
  { key: "style", label: "风格", className: "min-w-[78px]" },
  { key: "actions", label: "操作", className: "min-w-[145px] text-right" },
];

type BatchFailure = {
  deletedCount: number;
  notFound: BatchResultItem[];
  failed: BatchResultItem[];
};

export default function KgDataPage() {
  const { user, loading, isAdmin } = useAuth();
  const router = useRouter();
  const isReviewer = user?.role === "reviewer";
  const canEdit = user?.role === "admin" || user?.role === "labeler";

  const [items, setItems] = useState<KgTextSample[]>([]);
  const [stats, setStats] = useState<KgStats>(EMPTY_STATS);
  const [filter, setFilter] = useState<KgQueueStatus>("pending");
  // 来源/风格筛选只在当前角色可见列表上做前端过滤（t134 最小实现）。
  // 统计卡仍用后端 stats（不受这两个筛选影响），避免出现“统计数比列表多”的误解。
  const [sourceFilter, setSourceFilter] = useState<SourceFilter>("all");
  const [styleFilter, setStyleFilter] = useState<StyleFilter>("all");
  const [itemsLoading, setItemsLoading] = useState(true);
  const [error, setError] = useState("");
  const [reloadKey, setReloadKey] = useState(0);

  // 新建语料只能从 /label 的标注任务里选样衣；不再使用 listProducts 的六步流程商品。
  const [sourceSamples, setSourceSamples] = useState<AnnotationQueueItem[]>([]);
  const [sourceSamplesLoading, setSourceSamplesLoading] = useState(true);
  const [sourceSamplesError, setSourceSamplesError] = useState("");
  const [sourceSamplesReloadKey, setSourceSamplesReloadKey] = useState(0);

  const [createOpen, setCreateOpen] = useState(false);
  const [productQuery, setProductQuery] = useState("");
  const [selectedProductId, setSelectedProductId] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState("");

  const [deleteTarget, setDeleteTarget] = useState<KgTextSample | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const [deleteNotice, setDeleteNotice] = useState("");
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(20);
  const [batchDialogOpen, setBatchDialogOpen] = useState(false);
  const [batchDeleting, setBatchDeleting] = useState(false);
  const [batchError, setBatchError] = useState("");
  const [batchResult, setBatchResult] = useState<BatchFailure | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  const [exportNotice, setExportNotice] = useState("");

  // 普通用户没有语料权限，送回“我的记录”。用 replace，避免返回键再次触发重定向。
  useEffect(() => {
    if (!loading && user?.role === "user") {
      router.replace("/my");
    }
  }, [loading, user, router]);

  // 角色通过后才拉队列；未登录/普通用户不会预拉任何业务数据。
  // 每次筛选、登录用户或手动重试变化都重新请求，并用 cancelled 防止旧请求回写。
  useEffect(() => {
    if (loading || !user || user.role === "user") return;
    let cancelled = false;
    listKgTextSamples(filter)
      .then((response: KgSampleListResponse) => {
        if (cancelled) return;
        setItems(response.items ?? []);
        setStats(response.stats ?? EMPTY_STATS);
        setError("");
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(errorMessage(err, "加载训练语料失败"));
      })
      .finally(() => {
        if (!cancelled) setItemsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [filter, user, loading, reloadKey]);

  // 标注样衣列表用于卡片缩略图和创建弹窗；失败不阻塞语料队列，只在需要缩略图/创建时提示。
  // 角色可见范围由后端 getAnnotationQueue 保证：labeler 仅“未标注 + 自己的”，
  // admin 全部，reviewer 仅已提交/已复核（且前端不显示新建按钮）。
  useEffect(() => {
    if (loading || !user || user.role === "user") return;
    let cancelled = false;
    getAnnotationQueue("all")
      .then((queue) => {
        if (cancelled) return;
        // 防线：即使接口未来混入 workflow 商品，也不允许它出现在语料来源里。
        setSourceSamples(queue.filter((item) => item.product.dataset_type === "annotation"));
        setSourceSamplesError("");
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setSourceSamplesError(errorMessage(err, "标注样衣加载失败"));
        }
      })
      .finally(() => {
        if (!cancelled) setSourceSamplesLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [loading, user, sourceSamplesReloadKey]);

  const sourceProductMap = useMemo(
    () => new Map(sourceSamples.map((item) => [item.product.id, item.product])),
    [sourceSamples],
  );

  const filteredSourceSamples = useMemo(() => {
    const query = productQuery.trim().toLowerCase();
    if (!query) return sourceSamples;
    return sourceSamples.filter(({ product }) => {
      const haystack = [
        product.title,
        product.sku,
        garmentLabel(product.garment_type),
        product.id,
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(query);
    });
  }, [sourceSamples, productQuery]);

  const displayedItems = useMemo(() => {
    return items.filter((item) => {
      const source = item.source || "real";
      if (sourceFilter !== "all" && source !== sourceFilter) return false;
      if (styleFilter !== "all" && item.style !== styleFilter) return false;
      return true;
    });
  }, [items, sourceFilter, styleFilter]);

  // t159：分页基于来源/风格过滤后的列表切片；全选与批量删除只作用于当前页。
  const pageCount = Math.max(1, Math.ceil(displayedItems.length / pageSize));
  const currentPage = Math.min(page, pageCount);
  const pageItems = useMemo(
    () => displayedItems.slice((currentPage - 1) * pageSize, currentPage * pageSize),
    [displayedItems, currentPage, pageSize],
  );

  // 管理员可选任意可见语料；标注员只能选自己的 draft/rejected；reviewer 整列隐藏。
  const canUseBatch =
    user?.role === "admin" || user?.role === "labeler";
  const selectableVisible = useMemo(
    () => (canUseBatch ? pageItems.filter((item) => canDeleteKgSample(item, user)) : []),
    [canUseBatch, pageItems, user],
  );
  const selectedVisible = useMemo(
    () => selectableVisible.filter((item) => selectedIds.has(item.id)),
    [selectableVisible, selectedIds],
  );

  function resetSelection() {
    setSelectedIds(new Set());
  }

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
      for (const item of selectableVisible) {
        if (checked) next.add(item.id);
        else next.delete(item.id);
      }
      return next;
    });
  }

  function openCreate() {
    setProductQuery("");
    setSelectedProductId("");
    setCreateError("");
    setCreateOpen(true);
  }

  async function handleCreate() {
    if (!selectedProductId) {
      setCreateError("请先选择一条标注样衣。");
      return;
    }
    setCreating(true);
    setCreateError("");
    try {
      const sample = await createKgTextSample({ product_id: selectedProductId });
      setCreateOpen(false);
      router.push(`/kg-data/${sample.id}`);
    } catch (err) {
      setCreateError(errorMessage(err, "创建语料失败"));
    } finally {
      setCreating(false);
    }
  }

  function openDelete(item: KgTextSample) {
    setDeleteError("");
    setDeleteNotice("");
    setDeleteTarget(item);
  }

  async function handleDelete() {
    if (!deleteTarget || deleting) return;
    setDeleting(true);
    setDeleteError("");
    try {
      await deleteKgTextSample(deleteTarget.id);
      setDeleteTarget(null);
      setSelectedIds((previous) => {
        const next = new Set(previous);
        next.delete(deleteTarget.id);
        return next;
      });
      setDeleteNotice("训练语料已删除，列表已刷新。");
      setItemsLoading(true);
      setReloadKey((key) => key + 1);
    } catch (err) {
      // 403/404 的 detail 由后端返回中文，直接展示在确认弹窗内，避免误以为删除成功。
      setDeleteError(errorMessage(err, "删除训练语料失败"));
    } finally {
      setDeleting(false);
    }
  }

  function openBatchDelete() {
    if (selectedVisible.length === 0 || batchDeleting) return;
    setBatchError("");
    setBatchDialogOpen(true);
  }

  async function handleBatchDelete() {
    if (batchDeleting || selectedVisible.length === 0) return;
    const ids = selectedVisible.map((item) => item.id);
    const snapshot = new Map(displayedItems.map((item) => [item.id, item]));
    const toItem = (id: string, detail?: string): BatchResultItem => {
      const sample = snapshot.get(id);
      return {
        id,
        label: sample?.product_title || sample?.product_id || sample?.text || id,
        detail,
      };
    };
    setBatchDeleting(true);
    setBatchError("");
    try {
      const result = await batchDeleteKgTextSamples(ids);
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
      setItemsLoading(true);
      setReloadKey((key) => key + 1);
    } catch (err) {
      setBatchError(errorMessage(err, "批量删除训练语料失败"));
    } finally {
      setBatchDeleting(false);
    }
  }

  async function handleExport() {
    if (exporting) return;
    setExporting(true);
    setExportError("");
    setExportNotice("");
    try {
      const { blob, filename } = await downloadKgExport();
      // 先创建 object URL 再触发隐藏 <a> 下载；延迟 revoke，避免 Safari 在下载开始前失效。
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setExportNotice("已下载训练包");
    } catch (err) {
      // 422/403/500 与空响应都在 API 层转成中文错误；失败时不触发下载。
      setExportError(errorMessage(err, "导出训练包失败，请稍后重试"));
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
            训练语料标注与复核需要账号；请用老师分配的标注员、复核员或管理员账号登录。
          </p>
          <Link
            className="mt-6 inline-block text-sm text-[#0f6b5c] hover:underline"
            href="/login?next=%2Fkg-data"
          >
            去登录 →
          </Link>
        </div>
      </main>
    );
  }

  if (user.role === "user") {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <h1 className="text-xl font-bold">普通用户无法访问训练语料</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">
            正在返回“我的记录”… 如果页面没有跳转，请点击
            <Link className="ml-1 text-[#0f6b5c] hover:underline" href="/my">
              我的记录
            </Link>
            。
          </p>
        </div>
      </main>
    );
  }

  const filters = isReviewer ? REVIEWER_FILTERS : EDITOR_FILTERS;
  const scopeHint = isReviewer
    ? "仅统计你可见的已提交/已复核语料；待复核 = 已提交。"
    : isAdmin
      ? "统计全部训练语料；待处理 = 草稿 + 已驳回。"
      : "仅统计你本人创建的语料；待处理 = 草稿 + 已驳回。";
  const emptyHint = isReviewer
    ? "当前筛选下没有你可见的语料；可通过“待复核 / 已复核 / 全部”切换。"
    : "当前筛选下还没有语料；可以切换筛选，或点击右上角“新建语料”创建第一条。";
  const hasSourceStyleFilter = sourceFilter !== "all" || styleFilter !== "all";

  function renderCell(item: KgTextSample, columnKey: string) {
    const product = sourceProductMap.get(item.product_id);
    const title = product?.title ?? item.product_title ?? item.product_id;
    const sku = product?.sku ?? item.product_sku ?? item.id;
    const thumb = imageSrc(product?.image_url ?? item.product_image_url ?? null);
    const canDelete = canDeleteKgSample(item, user);

    switch (columnKey) {
      case "corpus":
        return (
          <div className="max-w-[320px]">
            <p
              className={`line-clamp-2 text-xs leading-5 ${
                item.text?.trim() ? "text-[#3b4b4a]" : "text-[#8a9a9a]"
              }`}
            >
              {item.text?.trim() || "（空白草稿，进入后填写真实商品描述）"}
            </p>
            <div className="mt-1.5 flex flex-wrap items-center gap-1">
              <span
                className={`rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${
                  item.source === "teacher_synthetic"
                    ? "border-[#d9c6f0] bg-[#f4effc] text-[#5b3b84]"
                    : "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]"
                }`}
              >
                {kgSourceLabel(item.source)}
              </span>
            </div>
          </div>
        );
      case "sample":
        return (
          <div className="flex items-start gap-2.5">
            {thumb ? (
              // 标注样衣缩略图来自后端静态文件，尺寸固定，避免用 Next Image 增加配置负担。
              <img
                alt={title}
                className="h-11 w-11 shrink-0 rounded-lg border border-[#eef2f0] object-cover"
                src={thumb}
              />
            ) : (
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg border border-[#eef2f0] bg-[#f4f7f6] text-[10px] text-[#8a9a9a]">
                无语图
              </span>
            )}
            <div className="min-w-0">
              <h3 className="line-clamp-1 text-xs font-semibold text-[#173b36]">
                {title}
              </h3>
              <p className="mt-0.5 text-[10px] text-[#8a9a9a]">{sku}</p>
              {item.annotation_id ? (
                <p
                  className="mt-0.5 truncate text-[10px] text-[#8a9a9a]"
                  title={`来源标注：${item.annotation_id}`}
                >
                  标注 {item.annotation_id.slice(0, 8)}…
                </p>
              ) : null}
            </div>
          </div>
        );
      case "category":
        return (
          <span className="whitespace-nowrap rounded-md border border-[#d9e2e0] bg-[#f4f7f6] px-1.5 py-0.5 text-[10px] text-[#5b6b6b]">
            {categoryOf(item, product)}
          </span>
        );
      case "status":
        return (
          <span
            className={`inline-block whitespace-nowrap rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${statusClass(item.status)}`}
          >
            {kgStatusLabel(item.status)}
          </span>
        );
      case "split":
        return (
          <span className="text-[11px] text-[#5b6b6b]">
            {kgSplitLabel(item.split)}
          </span>
        );
      case "labeler":
        return (
          <span className="text-[11px] text-[#5b6b6b]">
            {item.labeler_display_name || item.labeler_username || "—"}
          </span>
        );
      case "style":
        return item.style ? (
          <span className="whitespace-nowrap rounded-md border border-[#efd3a3] bg-[#fdf1de] px-1.5 py-0.5 text-[10px] text-[#9a6512]">
            {kgTeacherStyleLabel(item.style)}
          </span>
        ) : (
          <span className="text-[11px] text-[#8a9a9a]">—</span>
        );
      case "actions":
        return (
          <div className="flex items-center justify-end gap-2">
            <Link
              className="text-[11px] font-medium text-[#0f6b5c] hover:underline"
              href={`/kg-data/${item.id}`}
            >
              {canEdit && (item.status === "draft" || item.status === "rejected")
                ? "继续编辑"
                : "查看"}
            </Link>
            {canDelete ? (
              <button
                className="rounded-lg border border-[#f0c9c0] bg-white px-2 py-1 text-[11px] font-medium text-[#a4452e] hover:bg-[#fdf0ed] disabled:cursor-not-allowed disabled:opacity-50"
                disabled={deleting}
                onClick={() => openDelete(item)}
                type="button"
              >
                删除
              </button>
            ) : null}
          </div>
        );
      default:
        return null;
    }
  }

  return (
    <main className="min-h-screen bg-[#f2f5f6]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-10">
        <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
          <div>
            <p className="text-[11px] font-semibold tracking-[0.18em] text-[#8a9a9a]">
              KNOWLEDGE GRAPH · TRAINING CORPUS
            </p>
            <h1 className="mt-2 text-2xl font-bold tracking-tight text-[#173b36]">
              知识图谱训练语料
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[#5b6b6b]">
              给标注样衣的真实商品文案标注“实体 + 关系”，用于训练中文 BERT 抽取模型；与样衣 8 属性标注分开。
              只有复核通过的样本才会被管理员导出，split（train/dev/test）由后端按样衣固定分配。
            </p>
          </div>
          <div className="flex shrink-0 flex-wrap items-center justify-end gap-2">
            {isAdmin ? (
              <button
                className="inline-flex items-center justify-center rounded-lg border border-[#b8d5cc] bg-white px-4 py-2 text-sm font-medium text-[#0f6b5c] hover:bg-[#eaf4f0] disabled:cursor-not-allowed disabled:opacity-60"
                disabled={exporting}
                onClick={handleExport}
                type="button"
              >
                {exporting ? "正在打包…" : "导出训练包"}
              </button>
            ) : null}
            {canEdit ? (
              <button
                className="inline-flex shrink-0 items-center justify-center rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
                onClick={openCreate}
                type="button"
              >
                + 新建语料
              </button>
            ) : null}
          </div>
        </div>

        {exportError ? (
          <div
            className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#f0c9c0] bg-[#fdf0ed] px-4 py-3 text-sm text-[#a4452e]"
            role="alert"
          >
            <span>{exportError}</span>
            <button
              aria-label="关闭导出错误"
              className="rounded px-1 text-base leading-none text-[#a4452e] hover:bg-[#fbe4de]"
              onClick={() => setExportError("")}
              type="button"
            >
              ×
            </button>
          </div>
        ) : null}

        {exportNotice ? (
          <div className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#cfe0da] bg-[#eaf4f0] px-4 py-3 text-sm text-[#0f6b5c]">
            <span>{exportNotice}</span>
            <button
              aria-label="关闭导出提示"
              className="rounded px-1 text-base leading-none text-[#0f6b5c] hover:bg-[#d7ebe4]"
              onClick={() => setExportNotice("")}
              type="button"
            >
              ×
            </button>
          </div>
        ) : null}

        {error ? (
          <div className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#f0c9c0] bg-[#fdf0ed] px-4 py-3 text-sm text-[#a4452e]">
            <span>{error}</span>
            <button
              className="rounded-lg border border-[#e2b1a5] bg-white px-3 py-1 text-xs font-medium text-[#a4452e] hover:bg-[#fbe4de]"
              onClick={() => {
                setItemsLoading(true);
                setReloadKey((key) => key + 1);
              }}
              type="button"
            >
              重试
            </button>
          </div>
        ) : null}

        {deleteNotice ? (
          <div className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#cfe0da] bg-[#eaf4f0] px-4 py-3 text-sm text-[#0f6b5c]">
            <span>{deleteNotice}</span>
            <button
              aria-label="关闭提示"
              className="rounded px-1 text-base leading-none text-[#0f6b5c] hover:bg-[#d7ebe4]"
              onClick={() => setDeleteNotice("")}
              type="button"
            >
              ×
            </button>
          </div>
        ) : null}

        {batchResult ? (
          <BatchResultBanner
            deletedCount={batchResult.deletedCount}
            failed={batchResult.failed}
            notFound={batchResult.notFound}
            onClose={() => setBatchResult(null)}
            unit="训练语料"
          />
        ) : null}

        <div className="mt-6 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          {[
            ["总计", stats.total, "条语料"],
            ["草稿", stats.draft, isReviewer ? "复核员不可见" : "未提交"],
            ["已提交", stats.submitted, isReviewer ? "待你复核" : "等待复核"],
            ["已复核", stats.reviewed, "可用于导出"],
            ["已驳回", stats.rejected, isReviewer ? "复核员不可见" : "需修改重提"],
          ].map(([label, value, hint]) => (
            <div
              className="rounded-2xl border border-[#d9e2e0] bg-white px-4 py-4"
              key={String(label)}
            >
              <div className="text-xs text-[#8a9a9a]">{label}</div>
              <div className="mt-1 text-2xl font-bold text-[#173b36]">{value ?? 0}</div>
              <div className="mt-1 text-[11px] text-[#8a9a9a]">{hint}</div>
            </div>
          ))}
        </div>
        <p className="mt-2 text-[11px] text-[#8a9a9a]">{scopeHint}</p>

        <div className="mt-6 flex flex-wrap items-center gap-2">
          {filters.map((option) => (
            <button
              className={`rounded-lg px-3 py-1.5 text-sm transition ${
                filter === option.key
                  ? "bg-[#0f6b5c] font-medium text-white"
                  : "border border-[#d9e2e0] bg-white text-[#5b6b6b] hover:border-[#0f6b5c]/40 hover:text-[#173b36]"
              }`}
              key={option.key}
              onClick={() => {
                setItemsLoading(true);
                setFilter(option.key);
                setPage(1);
                resetSelection();
              }}
              type="button"
            >
              {option.label}
            </button>
          ))}
        </div>

        {/* t134：来源/风格是前端列表过滤，不改变后端 stats 与角色可见范围。 */}
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-[#5b6b6b]">
          <span className="text-[11px] text-[#8a9a9a]">来源与风格：</span>
          <select
            aria-label="按来源筛选"
            className="rounded-lg border border-[#d9e2e0] bg-white px-2.5 py-1.5 text-xs outline-none focus:border-[#0f6b5c]"
            onChange={(event) => {
              setSourceFilter(event.target.value as SourceFilter);
              setPage(1);
              resetSelection();
            }}
            value={sourceFilter}
          >
            {SOURCE_FILTERS.map((option) => (
              <option key={option.key} value={option.key}>
                {option.label}
              </option>
            ))}
          </select>
          <select
            aria-label="按风格筛选"
            className="rounded-lg border border-[#d9e2e0] bg-white px-2.5 py-1.5 text-xs outline-none focus:border-[#0f6b5c]"
            onChange={(event) => {
              setStyleFilter(event.target.value as StyleFilter);
              setPage(1);
              resetSelection();
            }}
            value={styleFilter}
          >
            {STYLE_FILTERS.map((option) => (
              <option key={option.key} value={option.key}>
                {option.label}
              </option>
            ))}
          </select>
          {hasSourceStyleFilter ? (
            <>
              <span className="text-[11px] text-[#8a9a9a]">
                当前列表 {displayedItems.length} / {items.length} 条
              </span>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-2.5 py-1.5 text-xs text-[#5b6b6b] hover:border-[#0f6b5c]/40 hover:text-[#173b36]"
                onClick={() => {
                  setSourceFilter("all");
                  setStyleFilter("all");
                  setPage(1);
                  resetSelection();
                }}
                type="button"
              >
                清除来源/风格筛选
              </button>
            </>
          ) : null}
        </div>

        {canUseBatch ? (
          <BatchSelectionBar
            deleting={batchDeleting}
            onClear={resetSelection}
            onDelete={openBatchDelete}
            selectableCount={selectableVisible.length}
            selectedCount={selectedVisible.length}
          />
        ) : null}

        <BatchTable
          ariaLabel="训练语料列表"
          columns={KG_COLUMNS}
          empty={
            <>
              <p className="text-sm font-medium text-[#173b36]">
                还没有符合条件的训练语料
              </p>
              <p className="mx-auto mt-2 max-w-md text-xs leading-5 text-[#8a9a9a]">
                {hasSourceStyleFilter
                  ? "当前来源/风格筛选下没有匹配语料；可以清除筛选或切换状态。"
                  : emptyHint}
              </p>
            </>
          }
          getRowId={(item) => item.id}
          getRowLabel={(item) => item.product_title || item.product_id || item.id}
          isRowSelectable={(item) => canDeleteKgSample(item, user)}
          loading={itemsLoading}
          minWidthClass="min-w-[1040px]"
          onToggleAll={toggleAll}
          onToggleRow={toggleRow}
          renderCell={renderCell}
          rows={pageItems}
          selectDisabledReason="当前没有可删除的训练语料"
          selectedIds={selectedIds}
          selectionEnabled={canUseBatch}
        />
        {!itemsLoading && displayedItems.length > 0 ? (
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
            total={displayedItems.length}
          />
        ) : null}
      </div>

      {createOpen ? (
        <div
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#173b36]/40 px-4 py-8"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget && !creating) setCreateOpen(false);
          }}
          role="dialog"
        >
          <div
            className="flex max-h-full w-full max-w-2xl flex-col overflow-hidden rounded-2xl bg-white shadow-xl"
            onMouseDown={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-4 border-b border-[#eef2f0] px-5 py-4">
              <div>
                <h2 className="text-base font-bold text-[#173b36]">新建训练语料</h2>
                <p className="mt-1 text-xs leading-5 text-[#8a9a9a]">
                  先选一条来自“/label”标注任务的标注样衣（dataset_type=annotation），不是六步流程里的商品。
                  创建空白草稿后会进入语料编辑页；split 由后端按样衣固定分配，创建后不可修改。
                </p>
              </div>
              <button
                aria-label="关闭"
                className="rounded-lg px-2 py-1 text-lg leading-none text-[#8a9a9a] hover:bg-[#f4f7f6]"
                disabled={creating}
                onClick={() => setCreateOpen(false)}
                type="button"
              >
                ×
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
              <p className="mb-3 rounded-lg border border-[#eef2f0] bg-[#f7f9f8] px-3 py-2 text-[11px] leading-5 text-[#5b6b6b]">
                来源：标注数据集中的样衣（/label 的标注任务）。这里只展示标注样衣，不包含六步流程商品；
                标注员只能看到自己可标注的样衣，管理员可以看到全部。
              </p>
              <label className="block text-xs font-medium text-[#5b6b6b]">
                搜索标注样衣
                <input
                  className="mt-1 w-full rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
                  onChange={(event) => setProductQuery(event.target.value)}
                  placeholder="按标题 / SKU / 品类搜索"
                  type="search"
                  value={productQuery}
                />
              </label>

              {sourceSamplesError ? (
                <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#f0c9c0] bg-[#fdf0ed] px-3 py-2 text-xs text-[#a4452e]">
                  <span>标注样衣加载失败：{sourceSamplesError}</span>
                  <button
                    className="rounded-md border border-[#e2b1a5] bg-white px-2 py-1 text-xs"
                    onClick={() => {
                      setSourceSamplesLoading(true);
                      setSourceSamplesReloadKey((key) => key + 1);
                    }}
                    type="button"
                  >
                    重试
                  </button>
                </div>
              ) : null}

              {sourceSamplesLoading ? (
                <p className="mt-6 text-center text-xs text-[#8a9a9a]">标注样衣加载中…</p>
              ) : filteredSourceSamples.length === 0 ? (
                <p className="mt-6 text-center text-xs text-[#8a9a9a]">
                  {sourceSamples.length === 0
                    ? "暂无可用于训练语料的标注样衣（请先到 /label 上传标注样衣）"
                    : "没有匹配的标注样衣"}
                </p>
              ) : (
                <div className="mt-4 grid gap-2 sm:grid-cols-2">
                  {filteredSourceSamples.map((item) => {
                    const product = item.product;
                    const thumb = imageSrc(product.image_url);
                    const selected = selectedProductId === product.id;
                    const annotationStatus = annotationStatusMeta(item);
                    return (
                      <button
                        aria-pressed={selected}
                        className={`flex items-center gap-3 rounded-xl border px-3 py-2.5 text-left transition ${
                          selected
                            ? "border-[#0f6b5c] bg-[#eaf4f0]"
                            : "border-[#e3eae8] bg-white hover:border-[#0f6b5c]/40"
                        }`}
                        key={product.id}
                        onClick={() => setSelectedProductId(product.id)}
                        type="button"
                      >
                        {thumb ? (
                          <img
                            alt={product.title}
                            className="h-11 w-11 shrink-0 rounded-lg border border-[#eef2f0] object-cover"
                            src={thumb}
                          />
                        ) : (
                          <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg bg-[#f4f7f6] text-[10px] text-[#8a9a9a]">
                            无语图
                          </span>
                        )}
                        <span className="min-w-0 flex-1">
                          <span className="flex items-center gap-1.5">
                            <span className="block truncate text-xs font-medium text-[#173b36]">
                              {product.title}
                            </span>
                            <span
                              className={`shrink-0 rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${annotationStatus.className}`}
                            >
                              {annotationStatus.label}
                            </span>
                          </span>
                          <span className="mt-0.5 block truncate text-[10px] text-[#8a9a9a]">
                            {product.sku} · {garmentLabel(product.garment_type)}
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}

              {createError ? (
                <div className="mt-3 rounded-lg border border-[#f0c9c0] bg-[#fdf0ed] px-3 py-2 text-xs text-[#a4452e]">
                  {createError}
                </div>
              ) : null}
            </div>
            <div className="flex items-center justify-end gap-2 border-t border-[#eef2f0] px-5 py-3">
              <button
                className="rounded-lg border border-[#d9e2e0] px-3 py-1.5 text-sm text-[#5b6b6b] hover:bg-[#f4f7f6]"
                disabled={creating}
                onClick={() => setCreateOpen(false)}
                type="button"
              >
                取消
              </button>
              <button
                className="rounded-lg bg-[#0f6b5c] px-4 py-1.5 text-sm font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:opacity-50"
                disabled={!selectedProductId || creating}
                onClick={() => void handleCreate()}
                type="button"
              >
                {creating ? "创建中…" : "创建语料草稿"}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      <KgDeleteDialog
        deleting={deleting}
        error={deleteError}
        onCancel={() => {
          if (deleting) return;
          setDeleteTarget(null);
          setDeleteError("");
        }}
        onConfirm={() => void handleDelete()}
        open={Boolean(deleteTarget)}
        targetLabel={
          deleteTarget
            ? deleteTarget.text?.trim() ||
              deleteTarget.product_title ||
              deleteTarget.product_id ||
              deleteTarget.id
            : undefined
        }
      />

      <BatchDeleteDialog
        count={selectedVisible.length}
        deleting={batchDeleting}
        description="仅删除勾选的训练语料，不影响关联的样衣、标注、教师来源或其它语料；已导出的训练数据包不会自动回滚，需要重新导出。"
        error={batchError}
        onCancel={() => {
          if (batchDeleting) return;
          setBatchDialogOpen(false);
          setBatchError("");
        }}
        onConfirm={() => void handleBatchDelete()}
        open={batchDialogOpen}
        unit="训练语料"
        warning="删除后不可恢复；服务端会逐条按单条权限语义校验，部分项可能因状态变化、权限或无权限而失败，失败项不会被当作删除成功。"
      />
    </main>
  );
}
