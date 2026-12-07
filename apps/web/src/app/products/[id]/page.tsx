"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import {
  API_BASE,
  ATTRIBUTE_LABELS,
  getProduct,
  recognizeProduct,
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

function AttributeCard({ name, item }: { name: string; item: AttributeValue }) {
  const low = item.confidence < 0.8;
  const values = Array.isArray(item.value) ? item.value : [item.value];

  return (
    <article
      className={`rounded-xl border bg-white p-4 ${
        low ? "border-[#efd3a3]" : "border-[#e1e9e6]"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="text-[10px] tracking-wide text-[#5b6b6b]">
            {ATTRIBUTE_LABELS[name] ?? name}
          </div>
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
    </article>
  );
}

function ProductView() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const [product, setProduct] = useState<Product | null>(null);
  const [loading, setLoading] = useState(true);
  const [recognizing, setRecognizing] = useState(false);
  const [error, setError] = useState<string | null>(null);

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

  async function onRecognize() {
    if (!product || recognizing) return;
    try {
      setRecognizing(true);
      setError(null);
      const updated = await recognizeProduct(product.id);
      setProduct(updated);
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

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />

      <section className="mx-auto max-w-6xl px-6 py-10">
        <div className="mb-6 flex items-center gap-2 text-xs text-[#5b6b6b]">
          <Link className="hover:text-[#0f6b5c]" href="/">
            工作台
          </Link>
          <span>/</span>
          <Link className="hover:text-[#0f6b5c]" href="/upload">
            上传样衣
          </Link>
          <span>/</span>
          <span className="text-[#1f2a2a]">识别结果</span>
        </div>

        <div className="mb-8 flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
          <div>
            <p className="text-xs font-semibold tracking-[0.22em] text-[#0f6b5c]">
              STEP 02 · 结构化理解
            </p>
            <h1 className="mt-2 text-3xl font-bold tracking-tight">
              {product.title}
            </h1>
            <p className="mt-2 text-sm text-[#5b6b6b]">
              款号 {product.sku} ·{" "}
              {product.status === "recognized" ? "已识别" : "待识别"}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              className="rounded-xl border border-[#cfe0da] bg-white px-4 py-2.5 text-sm font-semibold text-[#0f6b5c] transition hover:border-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-60"
              disabled={recognizing}
              onClick={onRecognize}
              type="button"
            >
              {recognizing ? "识别中…" : "重新识别"}
            </button>
            <Link
              className="rounded-xl bg-[#0f6b5c] px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-[#0b5549]"
              href={`/products/${product.id}/studio`}
            >
              去内容工厂
            </Link>
          </div>
        </div>

        {error ? (
          <p className="mb-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
            {error}
          </p>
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
              <p className="mt-3 text-[11px] leading-5 text-[#5b6b6b]">
                {recognition
                  ? lowCount > 0
                    ? `有 ${lowCount} 个属性置信度低于 80%，建议人工确认后再生成内容。`
                    : "8 个属性均高于 80%，可直接进入内容工厂。"
                  : "点击“重新识别”开始抽取属性。"}
              </p>
            </div>
          </section>

          <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-lg font-semibold">结构化标签</h2>
                <p className="mt-1 text-xs text-[#5b6b6b]">
                  可编辑、可追溯；低置信度属性会被标黄。
                </p>
              </div>
              <span className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-3 py-1 text-[10px] text-[#0f6b5c]">
                {recognition ? `${ordered.length + extra.length} 个属性` : "尚未识别"}
              </span>
            </div>

            {recognition && ordered.length > 0 ? (
              <div className="mt-4 grid gap-3 sm:grid-cols-2">
                {[...ordered, ...extra].map((key) => (
                  <AttributeCard item={items[key]} key={key} name={key} />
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

            <div className="mt-5 rounded-xl border border-[#eef2f0] bg-[#f7faf9] px-4 py-3 text-[11px] leading-5 text-[#5b6b6b]">
              {recognition?.mock
                ? recognition.fallback_reason
                  ? `Qwen-VL 调用失败，已回退 Mock：${recognition.fallback_reason}`
                  : "当前为 Mock 识别结果：接口、数据结构和页面链路已通；下一步替换为真实多模态模型，并加入置信度校准。"
                : "识别结果已写入 products.attributes；修改属性后会进入待标注队列。"}
            </div>
          </section>
        </div>
      </section>

      <footer className="border-t border-[#d9e2e0] py-8 text-center text-xs text-[#5b6b6b]">
        布谷织译 · 识别结果 · 演示版
      </footer>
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
