"use client";

/**
 * 样衣任务列表页（/products）
 *
 * 位置：工作台“查看全部”入口；管理所有六步流程样衣任务（dataset_type=workflow）。
 * 输入：无路由参数；列表来自 /api/v1/products，当前步骤来自每条样衣的 workflow 快照。
 * 输出：筛选/搜索后的可批量选择表格，点击进入 /products/[id] 向导。
 * 依赖：lib/api.ts、lib/product-access.ts、SiteHeader、BatchTable 系列组件。
 * 阅读顺序：先看产品列表加载 effect，再看当前步骤的并发加载 effect，
 *           接着看筛选/选中派生，最后看表格列渲染和批量删除流程。
 *
 * t156 教学坑：
 * 1) 批量删除只允许管理员；labeler/user 看不到复选框，不发送批量删除请求。
 * 2) 全选只能选中“当前可见”的行，筛选/搜索切换时清空选择，避免误删隐藏行。
 * 3) 批量接口 HTTP 200 仍可能包含 failed；必须按返回的 deleted/not_found/failed
 *    逐项展示，失败项不能当成成功。
 * 4) 当前步骤不是 Product 字段，只能逐条拉 workflow（并发限制为 4，失败显示占位），
 *    不要在渲染函数里发请求。
 */

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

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
import { ProductAccessNotice } from "@/components/product-access-notice";
import { useAuth } from "@/components/auth-provider";
import { SiteHeader } from "@/components/site-header";
import {
  API_BASE,
  batchDeleteProducts,
  garmentLabel,
  getProductWorkflow,
  listProducts,
  marketRegionLabel,
  type Product,
} from "@/lib/api";
import { canUseProductWizard } from "@/lib/product-access";

type Filter = "all" | "draft" | "recognized" | "confirmed" | "annotated";

const FILTERS: { id: Filter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "draft", label: "待识别" },
  { id: "recognized", label: "已识别" },
  { id: "confirmed", label: "已确认" },
  { id: "annotated", label: "已标注" },
];

const STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: "待识别", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
  recognized: { label: "已识别", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  confirmed: { label: "已确认", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  annotated: { label: "已标注", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
};

const COLUMNS: BatchColumn[] = [
  { key: "sample", label: "样衣", className: "min-w-[220px]" },
  { key: "sku", label: "SKU", className: "min-w-[135px]" },
  { key: "category", label: "品类/市场", className: "min-w-[150px]" },
  { key: "status", label: "状态", className: "min-w-[90px]" },
  { key: "step", label: "当前步骤", className: "min-w-[170px]" },
  { key: "updated", label: "更新时间", className: "min-w-[110px]" },
  { key: "actions", label: "操作", className: "min-w-[150px] text-right" },
];

type StepState = {
  loading?: boolean;
  step?: number;
  title?: string;
  error?: string;
};

type BatchFailure = {
  deletedCount: number;
  notFound: BatchResultItem[];
  failed: BatchResultItem[];
};

function formatDate(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

function productLabel(product: Product | undefined, fallback: string) {
  if (!product) return fallback;
  return product.title || product.sku || fallback;
}

/**
 * 样衣列表页：客户端拉取产品列表，支持搜索、状态筛选、管理员批量删除。
 * 列表数据是服务端状态，页面只做展示与筛选，不在本地缓存真值。
 */
export default function ProductsPage() {
  const { user, loading: authLoading } = useAuth();
  // 商品列表/向导的角色准入与新建权限共用白名单：admin / labeler / user。
  // 未登录（null）与 reviewer 都为 false；旧写法 `user?.role !== "reviewer"`
  // 会把 null 当成允许，导致未登录访客看到入口（t65 P1-1）。
  const canUseWizard = canUseProductWizard(user?.role);
  const canCreate = canUseWizard;
  // t156：批量删除只对管理员开放（对应 t155 的 products/batch-delete 权限）。
  const canDelete = user?.role === "admin";
  const [products, setProducts] = useState<Product[] | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [stepById, setStepById] = useState<Record<string, StepState>>({});

  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(20);
  const [batchDialogOpen, setBatchDialogOpen] = useState(false);
  const [batchDeleting, setBatchDeleting] = useState(false);
  const [batchError, setBatchError] = useState("");
  const [batchResult, setBatchResult] = useState<BatchFailure | null>(null);

  useEffect(() => {
    // 登录态还在恢复时不要发请求；未登录或角色不允许（reviewer）都直接返回，
    // 避免把内部样衣数据拉给访客/复核员，或触发无意义的 401。
    // 不要在这里同步 setState（会触发 react-hooks/set-state-in-effect）。
    if (authLoading || !user || !canUseWizard) return;
    // reloadKey 是“手动重试”的触发器：点击重试时只 +1，effect 依赖变化后重新请求。
    // active 防止登出/切换账号后，旧请求的响应覆盖新状态。
    let active = true;
    listProducts()
      .then((list) => {
        if (!active) return;
        setProducts(list);
        setError(null);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "加载失败");
        setProducts([]);
      });
    return () => {
      active = false;
    };
  }, [reloadKey, authLoading, user, canUseWizard]);

  /**
   * 当前步骤来自逐条 workflow 快照，而不是 Product 字段。
   * 50 条列表若无限并发会打爆接口，这里用简单的 4 路 worker 拉取；
   * 失败只影响该行的“当前步骤”列显示占位，不影响整张列表。
   */
  useEffect(() => {
    if (authLoading || !user || !canUseWizard || !products || products.length === 0) {
      return;
    }
    let active = true;
    const ids = products.map((product) => product.id);
    let cursor = 0;

    async function worker() {
      while (active && cursor < ids.length) {
        const id = ids[cursor++];
        try {
          const workflow = await getProductWorkflow(id);
          if (!active) return;
          const current = workflow.steps.find((step) => step.step === workflow.current_step);
          setStepById((previous) => ({
            ...previous,
            [id]: { step: workflow.current_step, title: current?.title ?? "" },
          }));
        } catch {
          if (!active) return;
          setStepById((previous) => ({
            ...previous,
            [id]: { error: "步骤加载失败" },
          }));
        }
      }
    }

    void Promise.all(Array.from({ length: Math.min(4, ids.length) }, () => worker()));
    return () => {
      active = false;
    };
  }, [products, authLoading, user, canUseWizard]);

  // 列表展示 = 排序 + 状态筛选 + 关键字（标题/款号，忽略大小写）。
  // 全部在客户端完成：数据量小、交互即时；数据量大时应改为后端分页/搜索。
  const visible = useMemo(() => {
    const list = [...(products ?? [])].sort(
      (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
    );
    const keyword = query.trim().toLowerCase();
    return list.filter((item) => {
      if (filter !== "all" && item.status !== filter) return false;
      if (!keyword) return true;
      return (
        item.title.toLowerCase().includes(keyword) ||
        item.sku.toLowerCase().includes(keyword)
      );
    });
  }, [products, filter, query]);

  // 每个筛选按钮上的数量基于全量 products，而不是当前过滤结果，
  // 这样用户切筛选前就能看到各状态有多少条。
  const counts = useMemo(
    () => ({
      all: products?.length ?? 0,
      draft: products?.filter((item) => item.status === "draft").length ?? 0,
      recognized: products?.filter((item) => item.status === "recognized").length ?? 0,
      confirmed: products?.filter((item) => item.status === "confirmed").length ?? 0,
      annotated: products?.filter((item) => item.status === "annotated").length ?? 0,
    }),
    [products],
  );

  // 批量操作只针对“当前可见且已选”的行，隐藏行永远不会被误删。
  // t159：列表在前端分页；全选、已选计数与批量删除都只作用于当前页。
  const pageCount = Math.max(1, Math.ceil(visible.length / pageSize));
  const currentPage = Math.min(page, pageCount);
  const pageProducts = useMemo(
    () => visible.slice((currentPage - 1) * pageSize, currentPage * pageSize),
    [visible, currentPage, pageSize],
  );
  const selectedVisible = useMemo(
    () => (canDelete ? pageProducts.filter((item) => selectedIds.has(item.id)) : []),
    [canDelete, pageProducts, selectedIds],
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
      for (const item of pageProducts) {
        if (checked) next.add(item.id);
        else next.delete(item.id);
      }
      return next;
    });
  }

  function resetSelection() {
    setSelectedIds(new Set());
  }

  function openBatchDelete() {
    if (selectedVisible.length === 0 || batchDeleting) return;
    setBatchError("");
    setBatchDialogOpen(true);
  }

  async function handleBatchDelete() {
    if (batchDeleting || selectedVisible.length === 0) return;
    const ids = selectedVisible.map((item) => item.id);
    const snapshot = new Map(visible.map((item) => [item.id, item]));
    const toItem = (id: string, detail?: string): BatchResultItem => ({
      id,
      label: productLabel(snapshot.get(id), id),
      detail,
    });

    setBatchDeleting(true);
    setBatchError("");
    try {
      const result = await batchDeleteProducts(ids);
      // HTTP 200 仍可能部分失败：把三类结果分别记录下来，失败项保留选中以便重试。
      const notFound = result.not_found_ids.map((id) => toItem(id));
      const failed = result.failed.map((item) => toItem(item.id, item.detail));
      const removed = new Set([...result.deleted_ids, ...result.not_found_ids]);
      setBatchDialogOpen(false);
      setBatchResult({
        deletedCount: result.deleted_ids.length,
        notFound,
        failed,
      });
      // t159：一次批量删除流程结束后清空选择，避免旧页码/旧结果里的勾选残留。
      setSelectedIds(new Set());
      // 先本地移除已删除/不存在的行，再触发后台刷新与统计同步。
      setProducts((previous) =>
        previous ? previous.filter((item) => !removed.has(item.id)) : previous,
      );
      setReloadKey((key) => key + 1);
    } catch (err) {
      // 弹窗内保留错误，用户可直接修正后重试，不自动关闭。
      setBatchError(err instanceof Error ? err.message : "批量删除失败，请稍后重试");
    } finally {
      setBatchDeleting(false);
    }
  }

  // 首帧还在校验 token：只显示骨架，不能马上当未登录渲染登录提示。
  if (authLoading) {
    return (
      <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
        <SiteHeader />
        <section className="mx-auto max-w-7xl px-5 py-7">
          <div className="h-8 w-32 animate-pulse rounded bg-[#e8efec]" />
          <div className="mt-5 h-28 animate-pulse rounded-xl border border-[#e1e9e6] bg-white" />
        </section>
      </main>
    );
  }

  // 未登录访客：隐藏筛选、统计、样衣列表与详情链接，只给出登录提示。
  if (!user) {
    return (
      <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
        <SiteHeader />
        <ProductAccessNotice
          message="请先登录后查看样衣任务列表。"
          mode="login"
          nextPath="/products"
        />
      </main>
    );
  }

  // 复核员只做标注复核/评测，不进入样衣列表与向导；与六步页面保持同一守卫。
  if (!canUseWizard) {
    return (
      <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
        <SiteHeader />
        <ProductAccessNotice mode="reviewer" nextPath="/products" />
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
      <SiteHeader />

      <section className="mx-auto max-w-7xl px-5 py-7">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">样衣任务</h1>
            <p className="mt-1 text-xs text-[#8a9a9a]">
              上传、识别和内容生成，都在这里管理。
            </p>
          </div>
          {canCreate ? (
            <Link
              className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
              href="/start"
            >
              新建样衣
            </Link>
          ) : null}
        </div>

        <div className="mt-5 flex flex-col gap-3 rounded-xl border border-[#e1e9e6] bg-white p-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-1">
            {FILTERS.map((item) => (
              <button
                className={`rounded-lg px-3 py-1.5 text-xs transition ${
                  filter === item.id
                    ? "bg-[#eaf4f0] font-medium text-[#0f6b5c]"
                    : "text-[#5b6b6b] hover:bg-[#f4f7f6]"
                }`}
                key={item.id}
                onClick={() => {
                  if (filter === item.id) return;
                  setFilter(item.id);
                  setPage(1);
                  // 切换筛选时清空已选，避免把筛选前选中的隐藏行带入批量删除。
                  resetSelection();
                }}
                type="button"
              >
                {item.label}
                <span className="ml-1 text-[10px] text-[#8a9a9a]">{counts[item.id]}</span>
              </button>
            ))}
          </div>
          <input
            aria-label="搜索样衣款号或名称"
            className="w-full rounded-lg border border-[#d9e2e0] bg-[#fbfcfc] px-3 py-2 text-xs outline-none placeholder:text-[#9aa8a5] focus:border-[#0f6b5c] sm:w-64"
            onChange={(event) => {
              setQuery(event.target.value);
              setPage(1);
              resetSelection();
            }}
            placeholder="搜索款号或名称"
            value={query}
          />
        </div>

        {/* 错误与列表分开渲染：请求失败时保留重试入口，
            而不是把整页替换成错误页，用户还能看到页面结构。 */}
        {error ? (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
            <span>{error}</span>
            <button
              className="rounded-md border border-[#e5c48c] bg-white px-2.5 py-1 text-[11px] font-medium text-[#9a6512] hover:border-[#c8912f]"
              onClick={() => {
                setError(null);
                setProducts(null);
                setReloadKey((key) => key + 1);
              }}
              type="button"
            >
              重试
            </button>
          </div>
        ) : null}

        {canDelete ? (
          <div className="mt-4">
            <BatchSelectionBar
              deleting={batchDeleting}
              onClear={resetSelection}
              onDelete={openBatchDelete}
              selectableCount={pageProducts.length}
              selectedCount={selectedVisible.length}
            />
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

        <div className="mt-4">
          <BatchTable
            ariaLabel="样衣任务列表"
            columns={COLUMNS}
            empty={
              error && (products?.length ?? 0) === 0 ? (
                <p className="text-sm text-[#5b6b6b]">加载失败，请点击上方重试。</p>
              ) : products?.length === 0 ? (
                <p className="text-sm text-[#5b6b6b]">
                  还没有样衣{canCreate ? "，点击右上角“新建样衣”上传第一件。" : "。"}
                </p>
              ) : (
                <div>
                  <p className="text-sm text-[#5b6b6b]">没有符合当前筛选条件的样衣</p>
                  <button
                    className="mt-3 rounded-md border border-[#d9e2e0] px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                    onClick={() => {
                      setFilter("all");
                      setQuery("");
                      setPage(1);
                      resetSelection();
                    }}
                    type="button"
                  >
                    清除筛选
                  </button>
                </div>
              )
            }
            getRowId={(product) => product.id}
            getRowLabel={(product) => product.title || product.sku || product.id}
            loading={products === null}
            minWidthClass="min-w-[1080px]"
            onToggleAll={toggleAll}
            onToggleRow={toggleRow}
            renderCell={(product, columnKey) => {
              const status = STATUS[product.status] ?? STATUS.draft;
              const step = stepById[product.id];
              if (columnKey === "sample") {
                return (
                  <Link className="flex min-w-0 items-center gap-3" href={`/products/${product.id}`}>
                    <span className="flex h-11 w-11 shrink-0 items-center justify-center overflow-hidden rounded-lg border border-[#e1e9e6] bg-[#f7faf9]">
                      {product.image_url ? (
                        // 同首页：相对路径要补 API_BASE，绝对 URL 原样使用。
                        // eslint-disable-next-line @next/next/no-img-element
                        <img
                          alt={product.title}
                          className="h-full w-full object-cover"
                          src={
                            product.image_url.startsWith("http")
                              ? product.image_url
                              : `${API_BASE}${product.image_url}`
                          }
                        />
                      ) : (
                        <span className="text-[10px] text-[#9aa8a5]">无图</span>
                      )}
                    </span>
                    <span className="min-w-0">
                      <span className="block truncate text-sm font-medium hover:text-[#0f6b5c]">
                        {product.title}
                      </span>
                      <span className="mt-0.5 block truncate text-[10px] text-[#8a9a9a]">
                        {formatDate(product.created_at)}
                      </span>
                    </span>
                  </Link>
                );
              }
              if (columnKey === "sku") {
                return <span className="font-mono text-[11px] text-[#5b6b6b]">{product.sku}</span>;
              }
              if (columnKey === "category") {
                return (
                  <div className="flex flex-wrap gap-1.5">
                    <span className="rounded-full border border-[#d9c9a3] bg-[#fbf7ec] px-2 py-0.5 text-[10px] text-[#8a5a16]">
                      {garmentLabel(product.garment_type)}
                    </span>
                    <span className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-2 py-0.5 text-[10px] text-[#0f6b5c]">
                      市场 {marketRegionLabel(product.market_region)}
                    </span>
                  </div>
                );
              }
              if (columnKey === "status") {
                return (
                  <span className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] ${status.tone}`}>
                    {status.label}
                  </span>
                );
              }
              if (columnKey === "step") {
                if (step?.error) {
                  return (
                    <span className="text-[11px] text-[#9a6512]" title={step.error}>
                      步骤加载失败
                    </span>
                  );
                }
                if (step?.step) {
                  return (
                    <span className="text-[11px] text-[#3b4b4a]">
                      第 {step.step} 步{step.title ? ` · ${step.title}` : ""}
                    </span>
                  );
                }
                return <span className="text-[11px] text-[#9aa8a5]">加载中…</span>;
              }
              if (columnKey === "updated") {
                // 后端 ProductOut 只有 created_at，沿用既有时间口径展示。
                return <span className="text-[11px] text-[#8a9a9a]">{formatDate(product.created_at)}</span>;
              }
              if (columnKey === "actions") {
                return (
                  <div className="flex items-center justify-end gap-2">
                    {/* 每行只保留一个主操作入口：旧版已确认行同时有“查看”和“继续流程”，
                        两者 href 完全相同，属于重复 CTA。 */}
                    <Link
                      className={
                        product.status === "confirmed"
                          ? "rounded-lg bg-[#0f6b5c] px-2.5 py-1.5 text-[11px] font-medium text-white hover:bg-[#0c5a4d]"
                          : "rounded-lg border border-[#d9e2e0] px-2.5 py-1.5 text-[11px] text-[#5b6b6b] hover:border-[#0f6b5c] hover:text-[#0f6b5c]"
                      }
                      href={`/products/${product.id}`}
                    >
                      {product.status === "draft"
                        ? "去识别"
                        : product.status === "recognized"
                          ? "去确认"
                          : product.status === "confirmed"
                            ? "继续流程"
                            : "查看"}
                    </Link>
                  </div>
                );
              }
              return null;
            }}
            rows={pageProducts}
            selectedIds={selectedIds}
            selectionEnabled={canDelete}
          />
          {products !== null && visible.length > 0 ? (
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
              total={visible.length}
            />
          ) : null}
        </div>
      </section>

      {canDelete ? (
        <BatchDeleteDialog
          count={selectedVisible.length}
          deleting={batchDeleting}
          description="会同时删除选中的样衣及其图片、文案生成记录、标注和关联 KG 语料；每条样衣都会单独校验权限并级联清理，关联数据不再保留。"
          error={batchError}
          onCancel={() => {
            if (batchDeleting) return;
            setBatchDialogOpen(false);
            setBatchError("");
          }}
          onConfirm={() => void handleBatchDelete()}
          open={batchDialogOpen}
          unit="样衣"
          warning="批量删除会同时删除该样衣的图片、文案生成记录、标注和关联 KG 语料，且不可恢复；如果部分记录删除失败，会逐条列出，失败项不计入成功。"
        />
      ) : null}
    </main>
  );
}
