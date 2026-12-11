"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, forwardRef, useEffect, useImperativeHandle, useState } from "react";

import { ProductNav } from "@/components/product-nav";
import {
  API_BASE,
  ATTRIBUTE_LABELS,
  confirmProductAttributes,
  getAnnotationFields,
  getProduct,
  recognizeProduct,
  updateProductAttribute,
  updateSizeChart,
  type AnnotationField,
  type AttributeValue,
  type Product,
  type Recognition,
  type SizeChartRow,
} from "@/lib/api";

const ATTR_ORDER = [
  "category",
  "cup",
  "strap",
  "lace",
  "fabric",
  "craft",
  "style",
  "selling_points",
];

function isRecognition(
  value: Product["attributes"],
): value is Recognition {
  return Boolean(value && "items" in value);
}

const DEFAULT_SIZE_CHART: SizeChartRow[] = [
  { size: "S", underbust: "68–72", bust: "78–82" },
  { size: "M", underbust: "73–77", bust: "83–87" },
  { size: "L", underbust: "78–82", bust: "88–92" },
  { size: "XL", underbust: "83–88", bust: "93–98" },
];

function readSizeChart(product: Product): SizeChartRow[] {
  const raw = (product.attributes as { size_chart?: unknown }).size_chart;
  if (!Array.isArray(raw)) return DEFAULT_SIZE_CHART;
  const rows = raw.flatMap((row) => {
    if (!row || typeof row !== "object") return [];
    const item = row as Record<string, unknown>;
    const size = String(item.size ?? "").trim();
    const underbust = String(item.underbust ?? "").trim();
    const bust = String(item.bust ?? "").trim();
    if (!size || !underbust || !bust) return [];
    return [{ size, underbust, bust }];
  });
  return rows.length ? rows : DEFAULT_SIZE_CHART;
}

function confidenceClass(confidence: number) {
  if (confidence < 0.8) return "bg-[#c8912f]";
  if (confidence < 0.9) return "bg-[#7aa99e]";
  return "bg-[#0f6b5c]";
}

function AttributeCard({
  name,
  item,
  options,
  onSave,
  onConfirm,
}: {
  name: string;
  item: AttributeValue;
  options: string[];
  onSave: (key: string, value: string | string[]) => Promise<void>;
  onConfirm: (key: string) => Promise<void>;
}) {
  const low = item.confidence < 0.8;
  const values = Array.isArray(item.value) ? item.value : [item.value];
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(values.join(" / "));
  const [busy, setBusy] = useState(false);

  async function save() {
    const parts = draft
      .split(/[\/、,，]/)
      .map((part) => part.trim())
      .filter(Boolean);
    if (!parts.length) return;
    setBusy(true);
    try {
      await onSave(name, name === "selling_points" ? parts : parts[0]);
      setEditing(false);
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    setBusy(true);
    try {
      await onConfirm(name);
    } finally {
      setBusy(false);
    }
  }

  return (
    <article
      className={`rounded-xl border bg-white p-4 ${
        low ? "border-[#efd3a3]" : "border-[#e1e9e6]"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="text-[10px] tracking-wide text-[#5b6b6b]">
            {ATTRIBUTE_LABELS[name] ?? name}
          </div>
          {editing ? (
            <div className="mt-1">
              <input
                autoFocus
                className="w-full rounded-md border border-[#cfe0da] bg-white px-2 py-1.5 text-sm outline-none focus:border-[#0f6b5c]"
                list={`attr-options-${name}`}
                onChange={(event) => setDraft(event.target.value)}
                value={draft}
              />
              <datalist id={`attr-options-${name}`}>
                {options.map((option) => (
                  <option key={option} value={option} />
                ))}
              </datalist>
              <p className="mt-1 text-[10px] text-[#9aa8a5]">
                {name === "selling_points"
                  ? "多个卖点用 / 分隔，例如：聚拢 / 不勒 / 透气"
                  : "可直接输入，或从候选中选择"}
              </p>
            </div>
          ) : (
            <div className="mt-1 flex flex-wrap gap-1">
              {values.map((value) => (
                <span
                  className="rounded-md bg-[#f7faf9] px-2 py-0.5 text-sm font-medium text-[#1f2a2a]"
                  key={value}
                >
                  {value}
                </span>
              ))}
            </div>
          )}
        </div>
        <div className="text-right">
          <div
            className={`text-xs font-semibold ${
              low ? "text-[#9a6512]" : "text-[#0f6b5c]"
            }`}
          >
            {Math.round(item.confidence * 100)}%
          </div>
          {low ? (
            <span className="mt-1 inline-block rounded-full border border-[#efd3a3] bg-[#fdf1de] px-2 py-0.5 text-[9px] text-[#9a6512]">
              待确认
            </span>
          ) : null}
        </div>
      </div>
      <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-[#eef2f0]">
        <div
          className={`h-full rounded-full ${confidenceClass(item.confidence)}`}
          style={{ width: `${Math.round(item.confidence * 100)}%` }}
        />
      </div>
      <p className="mt-2 text-[10px] leading-5 text-[#9aa8a5]">
        依据：{item.evidence}
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {editing ? (
          <>
            <button
              className="rounded-md bg-[#0f6b5c] px-2.5 py-1 text-[10px] font-medium text-white disabled:opacity-50"
              disabled={busy}
              onClick={save}
              type="button"
            >
              {busy ? "保存中…" : "保存"}
            </button>
            <button
              className="rounded-md border border-[#d9e2e0] bg-white px-2.5 py-1 text-[10px] text-[#5b6b6b] disabled:opacity-50"
              disabled={busy}
              onClick={() => setEditing(false)}
              type="button"
            >
              取消
            </button>
          </>
        ) : (
          <>
            <button
              className="rounded-md border border-[#d9e2e0] bg-white px-2.5 py-1 text-[10px] text-[#0f6b5c] hover:border-[#0f6b5c]"
              onClick={() => {
                setDraft(values.join(" / "));
                setEditing(true);
              }}
              type="button"
            >
              修改
            </button>
            {low ? (
              <button
                className="rounded-md border border-[#efd3a3] bg-[#fdf1de] px-2.5 py-1 text-[10px] text-[#9a6512] hover:border-[#c8912f] disabled:opacity-50"
                disabled={busy}
                onClick={confirm}
                type="button"
              >
                {busy ? "确认中…" : "确认无误"}
              </button>
            ) : null}
          </>
        )}
      </div>
    </article>
  );
}

function SizeChartCard({
  rows,
  onSave,
}: {
  rows: SizeChartRow[];
  onSave: (rows: SizeChartRow[]) => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<SizeChartRow[]>(rows);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function updateRow(index: number, key: keyof SizeChartRow, value: string) {
    setDraft((current) =>
      current.map((row, i) => (i === index ? { ...row, [key]: value } : row)),
    );
  }

  function addRow() {
    if (draft.length >= 12) return;
    setDraft((current) => [
      ...current,
      { size: "", underbust: "", bust: "" },
    ]);
  }

  function removeRow(index: number) {
    if (draft.length <= 1) return;
    setDraft((current) => current.filter((_, i) => i !== index));
  }

  async function save() {
    const clean = draft.map((row) => ({
      size: row.size.trim(),
      underbust: row.underbust.trim(),
      bust: row.bust.trim(),
    }));
    if (
      !clean.length ||
      clean.some((row) => !row.size || !row.underbust || !row.bust)
    ) {
      setError("每一行的尺码、下胸围、上胸围都要填写。");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await onSave(clean);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="mt-5 rounded-2xl border border-[#e1e9e6] bg-white p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold">尺码表</h2>
          <p className="mt-1 text-[10px] text-[#5b6b6b]">
            商品事实，会写进 Listing、合规检查和导出包。识别不会猜尺码，请按工厂实际数据填写。
          </p>
        </div>
        {!editing ? (
          <button
            className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
            onClick={() => {
              setDraft(rows);
              setError(null);
              setEditing(true);
            }}
            type="button"
          >
            修改尺码表
          </button>
        ) : null}
      </div>

      {error ? (
        <p className="mt-3 rounded-lg bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
          {error}
        </p>
      ) : null}

      <div className="mt-4 overflow-x-auto">
        <table className="w-full min-w-[520px] border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-[#d9e2e0] bg-[#eef5f2] text-[10px] text-[#5b6b6b]">
              <th className="px-3 py-2 font-medium">尺码</th>
              <th className="px-3 py-2 font-medium">下胸围（cm）</th>
              <th className="px-3 py-2 font-medium">上胸围（cm）</th>
              {editing ? <th className="w-12 px-3 py-2" /> : null}
            </tr>
          </thead>
          <tbody>
            {draft.map((row, index) => (
              <tr className="border-b border-[#eef2f0] last:border-0" key={index}>
                <td className="px-3 py-2">
                  {editing ? (
                    <input
                      className="w-16 rounded-md border border-[#d9e2e0] px-2 py-1 text-xs outline-none focus:border-[#0f6b5c]"
                      onChange={(event) => updateRow(index, "size", event.target.value)}
                      placeholder="S"
                      value={row.size}
                    />
                  ) : (
                    <span className="font-semibold">{row.size}</span>
                  )}
                </td>
                <td className="px-3 py-2">
                  {editing ? (
                    <input
                      className="w-28 rounded-md border border-[#d9e2e0] px-2 py-1 text-xs outline-none focus:border-[#0f6b5c]"
                      onChange={(event) =>
                        updateRow(index, "underbust", event.target.value)
                      }
                      placeholder="68–72"
                      value={row.underbust}
                    />
                  ) : (
                    row.underbust
                  )}
                </td>
                <td className="px-3 py-2">
                  {editing ? (
                    <input
                      className="w-28 rounded-md border border-[#d9e2e0] px-2 py-1 text-xs outline-none focus:border-[#0f6b5c]"
                      onChange={(event) => updateRow(index, "bust", event.target.value)}
                      placeholder="78–82"
                      value={row.bust}
                    />
                  ) : (
                    row.bust
                  )}
                </td>
                {editing ? (
                  <td className="px-3 py-2 text-right">
                    <button
                      className="text-[10px] text-[#b25b4b] hover:underline disabled:opacity-40"
                      disabled={draft.length <= 1}
                      onClick={() => removeRow(index)}
                      type="button"
                    >
                      删除
                    </button>
                  </td>
                ) : null}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {editing ? (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <button
            className="text-xs font-medium text-[#0f6b5c] hover:underline disabled:opacity-40"
            disabled={draft.length >= 12}
            onClick={addRow}
            type="button"
          >
            + 增加一行
          </button>
          <div className="flex gap-2">
            <button
              className="rounded-lg border border-[#d9e2e0] px-3 py-1.5 text-xs text-[#5b6b6b]"
              onClick={() => {
                setDraft(rows);
                setError(null);
                setEditing(false);
              }}
              type="button"
            >
              取消
            </button>
            <button
              className="rounded-lg bg-[#0f6b5c] px-4 py-1.5 text-xs font-medium text-white disabled:opacity-60"
              disabled={saving}
              onClick={save}
              type="button"
            >
              {saving ? "保存中…" : "保存尺码表"}
            </button>
          </div>
        </div>
      ) : null}
    </section>
  );
}

type StepProps = {
  phase: 1 | 2;
  onAdvance?: (target: number) => void;
  onRefresh?: () => void;
};

export type RecognizeAttributesHandle = {
  confirm: () => void;
};

const ProductView = forwardRef<RecognizeAttributesHandle, StepProps>(
  function ProductView({ phase, onAdvance, onRefresh }, ref) {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const [product, setProduct] = useState<Product | null>(null);
  const [loading, setLoading] = useState(true);
  const [recognizing, setRecognizing] = useState(false);
  const [recognizeProgress, setRecognizeProgress] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [attributeError, setAttributeError] = useState<string | null>(null);
  const [sizeChartError, setSizeChartError] = useState<string | null>(null);
  const [fields, setFields] = useState<AnnotationField[]>([]);
  const [confirming, setConfirming] = useState(false);

  useEffect(() => {
    let cancelled = false;

    getProduct(id)
      .then((data) => {
        if (!cancelled) setProduct(data);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [id]);

  useEffect(() => {
    getAnnotationFields()
      .then((data) => setFields(data.fields))
      .catch(() => setFields([]));
  }, []);

  useEffect(() => {
    if (!recognizing) return;
    const timer = window.setInterval(() => {
      setRecognizeProgress((value) => Math.min(93, value + 3));
    }, 450);
    return () => window.clearInterval(timer);
  }, [recognizing]);

  async function onSaveAttribute(key: string, value: string | string[]) {
    if (!product) return;
    setAttributeError(null);
    try {
      const updated = await updateProductAttribute(product.id, key, { value });
      setProduct(updated);
    } catch (err) {
      setAttributeError(err instanceof Error ? err.message : "保存失败");
      throw err;
    }
  }

  async function onConfirmAttribute(key: string) {
    if (!product) return;
    setAttributeError(null);
    try {
      const updated = await updateProductAttribute(product.id, key, {
        confirm: true,
      });
      setProduct(updated);
    } catch (err) {
      setAttributeError(err instanceof Error ? err.message : "确认失败");
      throw err;
    }
  }

  async function onConfirmAll() {
    if (!product || confirming) return;
    if (pendingCount > 0) {
      setAttributeError(`还有 ${pendingCount} 项待确认，请逐项确认或修改。`);
      return;
    }
    setAttributeError(null);
    setConfirming(true);
    try {
      await confirmProductAttributes(product.id);
      onAdvance?.(3);
    } catch (err) {
      setAttributeError(err instanceof Error ? err.message : "确认失败");
    } finally {
      setConfirming(false);
    }
  }

  useImperativeHandle(ref, () => ({ confirm: onConfirmAll }));

  async function onSaveSizeChart(rows: SizeChartRow[]) {
    if (!product) return;
    setSizeChartError(null);
    try {
      const updated = await updateSizeChart(product.id, rows);
      setProduct(updated);
    } catch (err) {
      setSizeChartError(err instanceof Error ? err.message : "尺码表保存失败");
      throw err;
    }
  }

  async function onRecognize() {
    if (!product || recognizing) return;
    try {
      setRecognizing(true);
      setRecognizeProgress(8);
      setError(null);
      const updated = await recognizeProduct(product.id);
      setProduct(updated);
      onRefresh?.();
      setRecognizeProgress(100);
      await new Promise((resolve) => window.setTimeout(resolve, 320));
    } catch (err) {
      setError(err instanceof Error ? err.message : "识别失败");
    } finally {
      setRecognizing(false);
    }
  }

  if (loading) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
          正在加载识别结果…
        </div>
      </div>
    );
  }

  if (error || !product) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-16">
          <p className="text-sm text-[#9a6512]">{error ?? "没有找到这件样衣。"}</p>
          <Link
            className="mt-4 inline-block text-sm font-semibold text-[#0f6b5c]"
            href="/upload"
          >
            ← 返回上传
          </Link>
        </div>
      </div>
    );
  }

  const recognition = isRecognition(product.attributes)
    ? product.attributes
    : null;
  const items = recognition?.items ?? {};
  const ordered = ATTR_ORDER.filter((key) => items[key]);
  const extra = Object.keys(items).filter((key) => !ATTR_ORDER.includes(key));
  const overall = recognition?.overall_confidence ?? 0;
  const lowCount = Object.values(items).filter(
    (item) => item.confidence < 0.8,
  ).length;
  const missingCount = ATTR_ORDER.filter((key) => !items[key]).length;
  const pendingCount = lowCount + missingCount;
  const confirmed = product.status === "confirmed";

  return (
    <div className="text-[#1f2a2a]">
      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductNav
          title={product.title}
          sku={product.sku}
          status={product.status}
          actions={
            <button
              className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-60"
              disabled={recognizing}
              onClick={onRecognize}
              type="button"
            >
              {recognizing ? "识别中…" : phase === 1 ? "重新识别" : "重新识别属性"}
            </button>
          }
        />

        {error ? (
          <p className="mb-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
            {error}
          </p>
        ) : null}

        {attributeError ? (
          <p className="mb-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
            {attributeError}
          </p>
        ) : null}

        {recognizing ? (
          <div className="mb-4 rounded-xl border border-[#d8e6e1] bg-white px-4 py-3">
            <div className="flex items-center justify-between text-xs text-[#5b6b6b]">
              <span>正在识别 8 个属性，请稍候…</span>
              <span className="font-semibold text-[#0f6b5c]">{recognizeProgress}%</span>
            </div>
            <div className="mt-2 h-2 overflow-hidden rounded-full bg-[#eef2f0]">
              <div
                className="h-full rounded-full bg-[#0f6b5c] transition-[width] duration-500"
                style={{ width: `${recognizeProgress}%` }}
              />
            </div>
          </div>
        ) : null}

        {phase === 1 ? (
          <div className="grid gap-5 lg:grid-cols-[1.05fr_1fr]">
            <section className="overflow-hidden rounded-2xl border border-[#e1e9e6] bg-white">
              <div className="flex min-h-[420px] items-center justify-center bg-[#f7faf9]">
                {product.image_url ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    alt={product.title}
                    className="max-h-[520px] w-full object-contain"
                    src={
                      product.image_url.startsWith("http")
                        ? product.image_url
                        : `${API_BASE}${product.image_url}`
                    }
                  />
                ) : (
                  <span className="text-xs text-[#9aa8a5]">暂无图片，请回到上传页补充</span>
                )}
              </div>
              <div className="flex items-center justify-between border-t border-[#eef2f0] px-4 py-3">
                <span className="text-[10px] text-[#5b6b6b]">
                  {recognition?.model ?? "尚未识别"}
                </span>
                <span className="text-[10px] text-[#5b6b6b]">
                  {recognition ? `${recognition.latency_ms}ms` : "—"}
                </span>
              </div>
            </section>

            <section className="space-y-5">
              <div className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">识别质量</h2>
                  <span className="text-xs font-semibold text-[#0f6b5c]">
                    {recognition ? `${Math.round(overall * 100)}%` : "—"}
                  </span>
                </div>
                <div className="mt-3 h-2 overflow-hidden rounded-full bg-[#eef2f0]">
                  <div
                    className="h-full rounded-full bg-[#0f6b5c]"
                    style={{ width: `${Math.round(overall * 100)}%` }}
                  />
                </div>
                <p className="mt-2 text-[10px] text-[#8a9a9a]">
                  {recognition
                    ? lowCount > 0
                      ? `${lowCount} 个字段低于 80%，下一步可逐项修改或确认。`
                      : "全部字段高于 80%，下一步确认后即可生成内容。"
                    : "尚未识别。"}
                </p>
              </div>

              <div className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
                {recognition && ordered.length > 0 ? (
                  <>
                    <h2 className="text-sm font-semibold">识别完成</h2>
                    <p className="mt-2 text-xs leading-6 text-[#5b6b6b]">
                      共识别 {ordered.length + extra.length} 个属性，其中 {lowCount} 项置信度低于
                      80%。识别结果已保存，可以进入第 2 步确认属性。
                    </p>
                    <p className="mt-3 text-[10px] text-[#8a9a9a]">
                      {recognition.mock
                        ? recognition.fallback_reason
                          ? `识别服务已回退：${recognition.fallback_reason}`
                          : "当前为示例识别结果。"
                        : "识别结果已保存。"}
                    </p>
                  </>
                ) : (
                  <div className="rounded-xl border border-dashed border-[#cfe0da] bg-[#f7faf9] px-5 py-10 text-center">
                    <p className="text-sm text-[#5b6b6b]">这件样衣还没有识别结果。</p>
                    <button
                      className="mt-4 rounded-xl bg-[#0f6b5c] px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
                      disabled={recognizing}
                      onClick={onRecognize}
                      type="button"
                    >
                      {recognizing ? "识别中…" : "开始识别"}
                    </button>
                  </div>
                )}
              </div>
            </section>
          </div>
        ) : (
          <>
            <div className="grid gap-5 lg:grid-cols-[0.7fr_1.6fr]">
              <section className="overflow-hidden rounded-2xl border border-[#e1e9e6] bg-white">
                <div className="flex min-h-[280px] items-center justify-center bg-[#f7faf9]">
                  {product.image_url ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      alt={product.title}
                      className="max-h-[360px] w-full object-contain"
                      src={
                        product.image_url.startsWith("http")
                          ? product.image_url
                          : `${API_BASE}${product.image_url}`
                      }
                    />
                  ) : (
                    <span className="text-xs text-[#9aa8a5]">暂无图片</span>
                  )}
                </div>
                <div className="border-t border-[#eef2f0] px-4 py-3 text-[10px] text-[#5b6b6b]">
                  当前识别模型：{recognition?.model ?? "尚未识别"}
                </div>
              </section>

              <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <h2 className="text-sm font-semibold">结构化标签</h2>
                  <span className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-3 py-1 text-[10px] text-[#0f6b5c]">
                    {recognition ? `${ordered.length + extra.length} 个属性` : "尚未识别"}
                  </span>
                </div>

                {recognition && ordered.length > 0 ? (
                  <div className="mt-4 grid gap-3 sm:grid-cols-2">
                    {[...ordered, ...extra].map((key) => (
                      <AttributeCard
                        item={items[key]}
                        key={key}
                        name={key}
                        onConfirm={onConfirmAttribute}
                        onSave={onSaveAttribute}
                        options={fields.find((field) => field.key === key)?.options ?? []}
                      />
                    ))}
                  </div>
                ) : (
                  <div className="mt-6 rounded-xl border border-dashed border-[#cfe0da] bg-[#f7faf9] px-5 py-10 text-center">
                    <p className="text-sm text-[#5b6b6b]">这件样衣还没有识别结果，请先完成第 1 步。</p>
                  </div>
                )}

                <p className="mt-4 text-[10px] text-[#8a9a9a]">
                  逐项点“确认无误”或“修改”；所有属性确认后才能进入第 3 步生成内容。
                </p>
              </section>
            </div>

            {recognition && ordered.length > 0 ? (
              <SizeChartCard rows={readSizeChart(product)} onSave={onSaveSizeChart} />
            ) : null}

            {sizeChartError ? (
              <p className="mt-3 rounded-lg bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
                {sizeChartError}
              </p>
            ) : null}

            {recognition && ordered.length > 0 ? (
              <div className="mt-5 flex flex-col gap-3 rounded-2xl border border-[#e1e9e6] bg-white p-5 lg:flex-row lg:items-center lg:justify-between">
                <div>
                  <p className="text-sm font-semibold text-[#1f2a2a]">
                    {confirmed ? "属性已确认，可以生成文案" : "先确认属性，再生成文案"}
                  </p>
                  <p className="mt-1 text-xs text-[#5b6b6b]">
                    {confirmed
                      ? "8 个属性已锁定；第 3 步会使用这份属性生成第一版内容。"
                      : pendingCount > 0
                        ? `还有 ${pendingCount} 项待确认。逐项点“确认无误”或“修改”，全部通过后再进入下一步。`
                        : "8 个属性都已达到 80% 以上，可以确认并进入内容生成。"}
                  </p>
                </div>
                <span className={`inline-flex items-center justify-center rounded-xl border px-5 py-2.5 text-sm font-semibold ${
                  confirmed
                    ? "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]"
                    : pendingCount > 0
                      ? "border-[#f0dfbd] bg-[#fbf3e4] text-[#8a5a16]"
                      : "border-[#cfe0da] bg-white text-[#0f6b5c]"
                }`}>
                  {confirmed
                    ? "已确认，可进入第 3 步"
                    : pendingCount > 0
                      ? `还有 ${pendingCount} 项待确认`
                      : "属性已确认，可进入第 3 步"}
                </span>
              </div>
            ) : null}
          </>
        )}
      </section>
    </div>
  );
});

function ProductFallback() {
  return (
    <div className="text-[#1f2a2a]">
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载识别结果…
      </div>
    </div>
  );
}

function RecognizeAttributesStepInner(
  props: StepProps,
  ref: React.ForwardedRef<RecognizeAttributesHandle>,
) {
  return (
    <Suspense fallback={<ProductFallback />}>
      <ProductView ref={ref} {...props} />
    </Suspense>
  );
}

const RecognizeAttributesStep = forwardRef<
  RecognizeAttributesHandle,
  StepProps
>(RecognizeAttributesStepInner);

export default RecognizeAttributesStep;
