"use client";

/**
 * 可批量选择的列表 + 批量删除交互组件（t156）。
 *
 * 位置：`/products`（样衣任务）、`/label`（标注队列）、`/kg-data`（训练语料）
 *       三页共用，保证表头、行、复选框、全选、空态和确认弹窗样式一致。
 * 输入：列定义、当前行、可选的逐行可选性判断、已选 id 集合与回调。
 * 输出：带横向滚动容器的表格、已选计数条、二次确认弹窗、批量结果提示条。
 * 阅读顺序：先看 BatchTable 的“全选/半选”逻辑，再看结果提示如何区分
 *           deleted / not_found / failed 三种结果。
 *
 * 坑 1：表格必须包在 overflow-x-auto 里，390px 手机页面上只让表格容器横向滚动，
 *       不要让整个页面出现横向滚动条。
 * 坑 2：批量接口整体 HTTP 200 不等于每条都成功；failed 必须按明细展示，
 *       not_found 也不能算作本次删除成功。
 */

import { useEffect, useRef, type ReactNode } from "react";

export type BatchColumn = {
  key: string;
  label: string;
  /** 同时作用在 th/td，例如对齐方式与固定宽度。 */
  className?: string;
};

type BatchTableProps<T> = {
  ariaLabel: string;
  columns: BatchColumn[];
  rows: T[];
  getRowId: (row: T) => string;
  getRowLabel?: (row: T) => string;
  /** false 时整列复选框隐藏（例如 reviewer 不能删除）；仍保留调用方传入的 selectedIds。 */
  selectionEnabled?: boolean;
  /** 某一行是否允许被勾选；不可选的行仍显示禁用复选框，避免用户不知道原因。 */
  isRowSelectable?: (row: T) => boolean;
  selectDisabledReason?: string;
  selectedIds: ReadonlySet<string>;
  onToggleRow: (id: string, checked: boolean) => void;
  onToggleAll: (checked: boolean) => void;
  renderCell: (row: T, columnKey: string) => ReactNode;
  loading?: boolean;
  loadingRows?: number;
  empty?: ReactNode;
  minWidthClass?: string;
};

/**
 * 三页共用的表格。
 *
 * 全选只作用于“当前可见且可删”的行，不会把被筛选隐藏的行一起删掉；
 * 这是复用单条删除语义时最容易出错的地方。
 */
export function BatchTable<T>({
  ariaLabel,
  columns,
  rows,
  getRowId,
  getRowLabel,
  selectionEnabled = true,
  isRowSelectable,
  selectDisabledReason,
  selectedIds,
  onToggleRow,
  onToggleAll,
  renderCell,
  loading = false,
  loadingRows = 3,
  empty,
  minWidthClass = "min-w-[860px]",
}: BatchTableProps<T>) {
  const selectableIds = selectionEnabled
    ? rows
        .filter((row) => (isRowSelectable ? isRowSelectable(row) : true))
        .map(getRowId)
    : [];
  const allSelected =
    selectableIds.length > 0 && selectableIds.every((id) => selectedIds.has(id));
  const someSelected = selectableIds.some((id) => selectedIds.has(id));
  const selectAllRef = useRef<HTMLInputElement>(null);

  // input.indeterminate 只能通过 DOM 属性设置，React 没有对应的受控 prop。
  useEffect(() => {
    if (selectAllRef.current) {
      selectAllRef.current.indeterminate = someSelected && !allSelected;
    }
  }, [allSelected, someSelected, selectionEnabled, selectableIds.length]);

  const columnCount = columns.length + (selectionEnabled ? 1 : 0);

  return (
    <div className="overflow-x-auto rounded-xl border border-[#e1e9e6] bg-white">
      <table
        aria-label={ariaLabel}
        className={`w-full ${minWidthClass} border-collapse text-left`}
      >
        <thead>
          <tr className="border-b border-[#eef2f0] bg-[#fbfcfc] text-[10px] font-medium text-[#8a9a9a]">
            {selectionEnabled ? (
              <th className="w-10 px-4 py-2.5" scope="col">
                <input
                  aria-label="全选当前列表可删除项"
                  checked={allSelected}
                  className="h-4 w-4 accent-[#0f6b5c]"
                  disabled={selectableIds.length === 0}
                  onChange={(event) => onToggleAll(event.target.checked)}
                  ref={selectAllRef}
                  title={
                    selectableIds.length === 0
                      ? selectDisabledReason ?? "当前没有可删除项"
                      : "全选当前列表可删除项"
                  }
                  type="checkbox"
                />
              </th>
            ) : null}
            {columns.map((column) => (
              <th
                className={`px-4 py-2.5 font-medium ${column.className ?? ""}`}
                key={column.key}
                scope="col"
              >
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-[#f0f4f2] text-xs text-[#1f2a2a]">
          {loading ? (
            Array.from({ length: loadingRows }).map((_, index) => (
              <tr key={`skeleton-${index}`}>
                {selectionEnabled ? (
                  <td className="px-4 py-4">
                    <div className="h-4 w-4 animate-pulse rounded bg-[#eef2f0]" />
                  </td>
                ) : null}
                {columns.map((column) => (
                  <td className="px-4 py-4" key={column.key}>
                    <div className="h-3 w-24 animate-pulse rounded bg-[#eef2f0]" />
                  </td>
                ))}
              </tr>
            ))
          ) : rows.length === 0 ? (
            <tr>
              <td className="px-4 py-16 text-center" colSpan={columnCount}>
                {empty ?? (
                  <p className="text-sm text-[#5b6b6b]">暂无符合条件的记录</p>
                )}
              </td>
            </tr>
          ) : (
            rows.map((row) => {
              const id = getRowId(row);
              const canSelect = selectionEnabled && (isRowSelectable ? isRowSelectable(row) : true);
              const label = getRowLabel?.(row) ?? id;
              return (
                <tr className="transition hover:bg-[#fbfcfc]" key={id}>
                  {selectionEnabled ? (
                    <td className="px-4 py-3 align-middle">
                      <input
                        aria-label={`选择 ${label}`}
                        checked={canSelect && selectedIds.has(id)}
                        className="h-4 w-4 accent-[#0f6b5c]"
                        disabled={!canSelect}
                        onChange={(event) => onToggleRow(id, event.target.checked)}
                        title={canSelect ? `选择 ${label}` : selectDisabledReason}
                        type="checkbox"
                      />
                    </td>
                  ) : null}
                  {columns.map((column) => (
                    <td
                      className={`px-4 py-3 align-middle ${column.className ?? ""}`}
                      key={column.key}
                    >
                      {renderCell(row, column.key)}
                    </td>
                  ))}
                </tr>
              );
            })
          )}
        </tbody>
      </table>
    </div>
  );
}

type BatchSelectionBarProps = {
  selectedCount: number;
  selectableCount: number;
  deleting: boolean;
  onClear: () => void;
  onDelete: () => void;
};

/** 已选计数 + 批量删除入口；三页统一放在表格上方。 */
export function BatchSelectionBar({
  selectedCount,
  selectableCount,
  deleting,
  onClear,
  onDelete,
}: BatchSelectionBarProps) {
  return (
    <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#d9e2e0] bg-white px-4 py-3">
      <div className="flex flex-wrap items-center gap-2 text-xs text-[#5b6b6b]">
        <span>
          已选{" "}
          <strong className="tabular-nums text-[#0f6b5c]">{selectedCount}</strong> 项
        </span>
        <span className="text-[#9aa8a5]">/ 当前可删除 {selectableCount} 项</span>
        {selectedCount > 0 ? (
          <button
            className="text-[#0f6b5c] underline-offset-2 hover:underline"
            disabled={deleting}
            onClick={onClear}
            type="button"
          >
            取消选择
          </button>
        ) : null}
      </div>
      <button
        className="rounded-lg bg-[#a4452e] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#8a3825] disabled:cursor-not-allowed disabled:opacity-50"
        disabled={selectedCount === 0 || deleting}
        onClick={onDelete}
        type="button"
      >
        {deleting ? "删除中…" : `批量删除（${selectedCount}）`}
      </button>
    </div>
  );
}

type BatchDeleteDialogProps = {
  open: boolean;
  unit: string;
  count: number;
  description: string;
  warning: string;
  deleting: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: () => void;
};

/** 批量删除二次确认弹窗；请求失败的错误显示在弹窗内，不自动关闭。 */
export function BatchDeleteDialog({
  open,
  unit,
  count,
  description,
  warning,
  deleting,
  error,
  onCancel,
  onConfirm,
}: BatchDeleteDialogProps) {
  if (!open) return null;

  return (
    <div
      aria-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#173b36]/40 px-4 py-8"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !deleting) onCancel();
      }}
      role="dialog"
    >
      <div
        className="w-full max-w-md rounded-2xl bg-white shadow-xl"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="border-b border-[#eef2f0] px-5 py-4">
          <h2 className="text-base font-bold text-[#173b36]">确认批量删除{unit}？</h2>
          <p className="mt-1 text-xs text-[#8a9a9a]">
            已选择 <strong className="tabular-nums text-[#a4452e]">{count}</strong> 条{unit}；
            删除后会逐条校验权限与关联数据。
          </p>
        </div>
        <div className="px-5 py-4">
          <p className="rounded-lg border border-[#f0c9c0] bg-[#fdf0ed] px-3 py-2.5 text-sm leading-6 text-[#a4452e]">
            {warning}
          </p>
          <p className="mt-3 text-xs leading-5 text-[#8a9a9a]">{description}</p>
          {error ? (
            <div
              className="mt-3 rounded-lg border border-[#f0c9c0] bg-[#fdf0ed] px-3 py-2 text-xs leading-5 text-[#a4452e]"
              role="alert"
            >
              {error}
            </div>
          ) : null}
        </div>
        <div className="flex justify-end gap-2 border-t border-[#eef2f0] px-5 py-3">
          <button
            className="rounded-lg border border-[#d9e2e0] px-3 py-1.5 text-sm text-[#5b6b6b] hover:bg-[#f4f7f6] disabled:cursor-not-allowed disabled:opacity-50"
            disabled={deleting}
            onClick={onCancel}
            type="button"
          >
            取消
          </button>
          <button
            className="rounded-lg bg-[#a4452e] px-4 py-1.5 text-sm font-medium text-white hover:bg-[#8a3825] disabled:cursor-not-allowed disabled:opacity-50"
            disabled={deleting}
            onClick={onConfirm}
            type="button"
          >
            {deleting ? "删除中…" : "确认删除"}
          </button>
        </div>
      </div>
    </div>
  );
}

export type BatchResultItem = {
  id: string;
  label: string;
  detail?: string;
};

type BatchResultBannerProps = {
  deletedCount: number;
  unit: string;
  notFound: BatchResultItem[];
  failed: BatchResultItem[];
  onClose: () => void;
};

/**
 * 批量删除后的结果提示。
 *
 * 即使 deletedCount > 0，只要 failed/notFound 非空就使用警示色并列出每条明细；
 * 这样“部分失败”不会被一句绿色的“删除成功”盖过去。
 */
export function BatchResultBanner({
  deletedCount,
  unit,
  notFound,
  failed,
  onClose,
}: BatchResultBannerProps) {
  const hasIssues = notFound.length > 0 || failed.length > 0;
  if (deletedCount === 0 && !hasIssues) return null;

  return (
    <div
      className={`mt-4 flex items-start justify-between gap-3 rounded-xl border px-4 py-3 text-xs leading-5 ${
        hasIssues
          ? "border-[#f0c9c0] bg-[#fdf0ed] text-[#a4452e]"
          : "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]"
      }`}
      role={hasIssues ? "alert" : "status"}
    >
      <div className="min-w-0 space-y-1">
        <p className="font-medium">
          {deletedCount > 0 ? `已删除 ${deletedCount} 条${unit}。` : `没有删除任何${unit}。`}
        </p>
        {notFound.length > 0 ? (
          <div>
            <p>以下 {notFound.length} 条{unit}已不存在（可能已被其他人删除）：</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">
              {notFound.map((item) => (
                <li className="break-all" key={item.id}>
                  {item.label}（{item.id}）
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {failed.length > 0 ? (
          <div>
            <p>以下 {failed.length} 条{unit}删除失败，未计入成功：</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-4">
              {failed.map((item) => (
                <li className="break-all" key={item.id}>
                  {item.label}（{item.id}）：{item.detail || "删除失败，请稍后重试"}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
      <button
        aria-label="关闭批量删除结果"
        className="shrink-0 rounded px-1 text-base leading-none opacity-70 hover:opacity-100"
        onClick={onClose}
        type="button"
      >
        ×
      </button>
    </div>
  );
}


export const PAGE_SIZE_OPTIONS = [10, 20, 50] as const;
export type PageSize = (typeof PAGE_SIZE_OPTIONS)[number];

type BatchPaginationProps = {
  /** 1-based current page; pages are derived from filtered total and page size. */
  page: number;
  pageCount: number;
  pageSize: PageSize;
  total: number;
  onPageChange: (page: number) => void;
  onPageSizeChange: (pageSize: PageSize) => void;
  disabled?: boolean;
};

function paginationTokens(current: number, pageCount: number): (number | "ellipsis")[] {
  if (pageCount <= 7) return Array.from({ length: pageCount }, (_, index) => index + 1);
  const tokens: (number | "ellipsis")[] = [1];
  const start = Math.max(2, current - 1);
  const end = Math.min(pageCount - 1, current + 1);
  if (start > 2) tokens.push("ellipsis");
  for (let page = start; page <= end; page += 1) tokens.push(page);
  if (end < pageCount - 1) tokens.push("ellipsis");
  tokens.push(pageCount);
  return tokens;
}

/**
 * 三页共用的前端分页条（t159）。
 *
 * 只在已经拉取到的筛选结果上切片，不额外请求后端；因此切换页码不会丢失筛选/搜索，
 * 但真正跨页的数据量仍受接口 limit（500）限制。
 * 全选与批量删除只作用于当前页；切换页码时由调用方清空选择。
 */
export function BatchPagination({
  page,
  pageCount,
  pageSize,
  total,
  onPageChange,
  onPageSizeChange,
  disabled = false,
}: BatchPaginationProps) {
  const safePageCount = Math.max(1, pageCount);
  const current = Math.min(Math.max(1, page), safePageCount);
  if (total <= 0) return null;

  return (
    <nav
      aria-label="列表分页"
      className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#e1e9e6] bg-white px-4 py-2.5 text-xs text-[#5b6b6b]"
    >
      <span>
        共 <strong className="tabular-nums text-[#173b36]">{total}</strong> 条
        <span className="ml-2 text-[#9aa8a5]">
          第 {current} / {safePageCount} 页
        </span>
      </span>
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-1.5">
          每页
          <select
            aria-label="每页条数"
            className="rounded-lg border border-[#d9e2e0] bg-white px-2 py-1.5 text-xs outline-none focus:border-[#0f6b5c] disabled:opacity-60"
            disabled={disabled}
            onChange={(event) => onPageSizeChange(Number(event.target.value) as PageSize)}
            value={pageSize}
          >
            {PAGE_SIZE_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
          条
        </label>
        <button
          aria-label="上一页"
          className="rounded-lg border border-[#d9e2e0] px-2.5 py-1.5 text-xs text-[#5b6b6b] hover:border-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-40"
          disabled={disabled || current <= 1}
          onClick={() => onPageChange(current - 1)}
          type="button"
        >
          上一页
        </button>
        {paginationTokens(current, safePageCount).map((token, index) =>
          token === "ellipsis" ? (
            <span aria-hidden="true" className="px-1 text-[#9aa8a5]" key={`ellipsis-${index}`}>
              …
            </span>
          ) : (
            <button
              aria-current={token === current ? "page" : undefined}
              aria-label={`第 ${token} 页`}
              className={`min-w-7 rounded-lg border px-2 py-1.5 text-xs tabular-nums ${
                token === current
                  ? "border-[#0f6b5c] bg-[#0f6b5c] font-medium text-white"
                  : "border-[#d9e2e0] text-[#5b6b6b] hover:border-[#0f6b5c]"
              }`}
              disabled={disabled}
              key={token}
              onClick={() => onPageChange(token)}
              type="button"
            >
              {token}
            </button>
          ),
        )}
        <button
          aria-label="下一页"
          className="rounded-lg border border-[#d9e2e0] px-2.5 py-1.5 text-xs text-[#5b6b6b] hover:border-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-40"
          disabled={disabled || current >= safePageCount}
          onClick={() => onPageChange(current + 1)}
          type="button"
        >
          下一页
        </button>
      </div>
    </nav>
  );
}
