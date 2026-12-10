"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { ProductNav } from "@/components/product-nav";
import { SiteHeader } from "@/components/site-header";
import {
  API_BASE,
  ATTRIBUTE_LABELS,
  confirmProductAttributes,
  getAnnotationFields,
  getProduct,
  recognizeProduct,
  updateProductAttribute,
  type AnnotationField,
  type AttributeValue,
  type Product,
  type Recognition,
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

function ProductView() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const [product, setProduct] = useState<Product | null>(null);
  const [loading, setLoading] = useState(true);
  const [recognizing, setRecognizing] = useState(false);
  const [recognizeProgress, setRecognizeProgress] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [attributeError, setAttributeError] = useState<string | null>(null);
  const [fields, setFields] = useState<AnnotationField[]>([]);
  const [confirming, setConfirming] = useState(false);
  const router = useRouter();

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
    setAttributeError(null);
    setConfirming(true);
    try {
      await confirmProductAttributes(product.id);
      router.push(`/products/${product.id}/studio`);
    } catch (err) {
      setAttributeError(err instanceof Error ? err.message : "确认失败");
    } finally {
      setConfirming(false);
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
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
          正在加载识别结果…
        </div>
      </main>
    );
  }

  if (error || !product) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <p className="text-sm text-[#9a6512]">{error ?? "没有找到这件样衣。"}</p>
          <Link
            className="mt-4 inline-block text-sm font-semibold text-[#0f6b5c]"
            href="/upload"
          >
            ← 返回上传
          </Link>
        </div>
      </main>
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
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />

      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductNav
          id={product.id}
          title={product.title}
          sku={product.sku}
          status={product.status}
          showWorkflow={confirmed}
          actions={
            <>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-60"
                disabled={recognizing}
                onClick={onRecognize}
                type="button"
              >
                {recognizing ? "识别中…" : "重新识别"}
              </button>
              {confirmed ? (
                <Link
                  className="rounded-lg bg-[#0f6b5c] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#0c5a4d]"
                  href={`/products/${product.id}/studio`}
                >
                  内容工厂
                </Link>
              ) : null}
            </>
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

        <div className="grid gap-5 lg:grid-cols-[0.9fr_1.6fr]">
          <section className="space-y-5">
            <div className="overflow-hidden rounded-2xl border border-[#e1e9e6] bg-white">
              <div className="flex min-h-[360px] items-center justify-center bg-[#f7faf9]">
                {product.image_url ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    alt={product.title}
                    className="max-h-[460px] w-full object-contain"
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
              <div className="flex items-center justify-between border-t border-[#eef2f0] px-4 py-3">
                <span className="text-[10px] text-[#5b6b6b]">
                  {recognition?.model ?? "尚未识别"}
                </span>
                <span className="text-[10px] text-[#5b6b6b]">
                  {recognition ? `${recognition.latency_ms}ms` : "—"}
                </span>
              </div>
            </div>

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
                    ? `${lowCount} 个字段低于 80%，建议确认。`
                    : "全部字段高于 80%。"
                  : "尚未识别。"}
              </p>
            </div>
          </section>

          <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold">结构化标签</h2>
              </div>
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

            <p className="mt-4 text-[10px] text-[#8a9a9a]">
              {recognition?.mock
                ? recognition.fallback_reason
                  ? `识别服务已回退：${recognition.fallback_reason}`
                  : "当前为示例识别结果。"
                : "识别结果已保存。"}
            </p>
          </section>
        </div>

        {recognition && ordered.length > 0 ? (
          <div className="mt-5 flex flex-col gap-3 rounded-2xl border border-[#e1e9e6] bg-white p-5 lg:flex-row lg:items-center lg:justify-between">
            <div>
              <p className="text-sm font-semibold text-[#1f2a2a]">
                {confirmed ? "属性已确认，可以生成文案" : "先确认属性，再生成文案"}
              </p>
              <p className="mt-1 text-xs text-[#5b6b6b]">
                {confirmed
                  ? "8 个属性已锁定；内容工厂会使用这份属性生成第一版内容。"
                  : pendingCount > 0
                    ? `还有 ${pendingCount} 项待确认。逐项点“确认无误”或“修改”，全部通过后再进入下一步。`
                    : "8 个属性都已达到 80% 以上，可以确认并进入内容工厂。"}
              </p>
            </div>
            {confirmed ? (
              <Link
                className="inline-flex items-center justify-center rounded-xl bg-[#0f6b5c] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[#0c5a4d]"
                href={`/products/${product.id}/studio`}
              >
                进入内容工厂 →
              </Link>
            ) : (
              <button
                className="inline-flex items-center justify-center rounded-xl bg-[#0f6b5c] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:bg-[#9db8b1]"
                disabled={pendingCount > 0 || confirming}
                onClick={onConfirmAll}
                type="button"
              >
                {confirming ? "确认中…" : pendingCount > 0 ? `还有 ${pendingCount} 项待确认` : "确认属性，生成内容 →"}
              </button>
            )}
          </div>
        ) : null}
      </section>

    </main>
  );
}

function ProductFallback() {
  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载识别结果…
      </div>
    </main>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<ProductFallback />}>
      <ProductView />
    </Suspense>
  );
}
