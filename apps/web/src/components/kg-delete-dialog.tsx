"use client";

/**
 * 训练语料删除二次确认弹窗（t148）。
 *
 * 位置：`/kg-data` 列表卡片与 `/kg-data/[id]` 详情页共用。
 * 输入：open、被删除语料的展示文案、deleting/error 状态、取消与确认回调。
 * 输出：模态确认层；真正调用 DELETE 的逻辑放在页面，弹窗只负责确认与错误展示。
 *
 * 为什么单独抽组件：列表和详情都要展示同一句“不可恢复 / 已导出需重导”的风险提示，
 * 抽出来避免两处文案或交互漂移。确认按钮在请求中禁用，防止重复 DELETE。
 */
type KgDeleteDialogProps = {
  open: boolean;
  targetLabel?: string;
  deleting: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: () => void;
};

export function KgDeleteDialog({
  open,
  targetLabel,
  deleting,
  error,
  onCancel,
  onConfirm,
}: KgDeleteDialogProps) {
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
          <h2 className="text-base font-bold text-[#173b36]">确认删除训练语料？</h2>
          {targetLabel ? (
            <p className="mt-1 break-all text-xs text-[#8a9a9a]">语料：{targetLabel}</p>
          ) : null}
        </div>
        <div className="px-5 py-4">
          <p className="rounded-lg border border-[#f0c9c0] bg-[#fdf0ed] px-3 py-2.5 text-sm leading-6 text-[#a4452e]">
            删除后不可恢复；如果该语料已导出，需要重新导出训练数据。
          </p>
          <p className="mt-3 text-xs leading-5 text-[#8a9a9a]">
            仅删除这一条训练语料，不会删除关联的商品、标注或其他语料。
          </p>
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
