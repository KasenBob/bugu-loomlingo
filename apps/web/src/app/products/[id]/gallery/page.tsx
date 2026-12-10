"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ProductNav } from "@/components/product-nav";
import { SiteHeader } from "@/components/site-header";
import {
  API_BASE,
  deleteProductImage,
  exportGeneration,
  generateImageSet,
  getProduct,
  imageSetExportUrl,
  listGenerations,
  listProductImages,
  uploadProductImage,
  type Generation,
  type GenerationContent,
  type Product,
  type ProductImage,
} from "@/lib/api";

const KIND_LABELS: Record<string, string> = {
  main: "主图",
  selling: "卖点图",
  material: "材质图",
  size: "尺码图",
  scene: "场景图",
};

type Corrected = { generationId: string; content: GenerationContent };

function readCorrected(productId: string): Corrected | null {
  try {
    const raw = window.sessionStorage.getItem(`bugu:compliance:${productId}`);
    return raw ? (JSON.parse(raw) as Corrected) : null;
  } catch {
    return null;
  }
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

function GalleryView() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const inputRef = useRef<HTMLInputElement>(null);
  const [product, setProduct] = useState<Product | null>(null);
  const [images, setImages] = useState<ProductImage[]>([]);
  const [generation, setGeneration] = useState<Generation | null>(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function refresh() {
    const [nextProduct, nextImages, generations] = await Promise.all([
      getProduct(id),
      listProductImages(id),
      listGenerations(id),
    ]);
    setProduct(nextProduct);
    setImages(nextImages);
    setGeneration(generations[0] ?? null);
  }

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [nextProduct, nextImages, generations] = await Promise.all([
          getProduct(id),
          listProductImages(id),
          listGenerations(id),
        ]);
        if (!active) return;
        setProduct(nextProduct);
        setImages(nextImages);
        setGeneration(generations[0] ?? null);
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "加载失败");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [id]);

  async function generate() {
    setGenerating(true);
    setError("");
    setNotice("");
    try {
      const corrected = readCorrected(id);
      await generateImageSet(id, corrected?.content);
      await refresh();
      setNotice("已根据当前合规文案生成 5 张套图；可以继续插入或删除图片。");
    } catch (err) {
      setError(err instanceof Error ? err.message : "生成套图失败");
    } finally {
      setGenerating(false);
    }
  }

  async function onFiles(files: FileList | null) {
    if (!files?.length) return;
    if (images.length + files.length > 20) {
      setError("单款套图最多 20 张，请先删除一些图片");
      return;
    }
    setUploading(true);
    setError("");
    setNotice("");
    try {
      for (const file of Array.from(files)) {
        await uploadProductImage(id, file);
      }
      await refresh();
      setNotice(`已上传 ${files.length} 张图片`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setUploading(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  }

  async function remove(image: ProductImage) {
    if (!window.confirm(`删除「${image.filename}」？删除后不可恢复。`)) return;
    setDeleting(image.id);
    setError("");
    try {
      await deleteProductImage(id, image.id);
      setImages((prev) => prev.filter((item) => item.id !== image.id));
      setNotice("已删除 1 张图片");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setDeleting(null);
    }
  }

  async function downloadSet() {
    setError("");
    try {
      const res = await fetch(imageSetExportUrl(id));
      if (!res.ok) throw new Error("套图导出失败");
      saveBlob(await res.blob(), `images-${product?.sku ?? id}.zip`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "下载失败");
    }
  }

  async function downloadBundle() {
    if (!generation) {
      setError("还没有生成宣传内容，无法导出完整素材包");
      return;
    }
    setExporting(true);
    setError("");
    try {
      const corrected = readCorrected(id);
      const content =
        corrected?.generationId === generation.id ? corrected.content : undefined;
      const blob = await exportGeneration(generation.id, content);
      saveBlob(blob, `bundle-${product?.sku ?? id}.zip`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "导出失败");
    } finally {
      setExporting(false);
    }
  }

  if (loading) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20 text-center text-sm text-[#8a9a9a]">
          正在加载套图…
        </div>
      </main>
    );
  }
  if (error && !product) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20 text-center text-sm text-[#b42318]">
          {error}
        </div>
      </main>
    );
  }
  if (!product) return null;

  const generated = images.filter((image) => image.source === "generated");
  const uploads = images.filter((image) => image.source !== "generated");
  const total = generated.length + uploads.length + (product.image_url ? 1 : 0);

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductNav
          actions={
            <>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c]"
                onClick={() => inputRef.current?.click()}
                type="button"
              >
                添加图片
              </button>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c]"
                onClick={downloadSet}
                type="button"
              >
                导出套图 ZIP
              </button>
              <button
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0b554a] disabled:opacity-60"
                disabled={!generation || exporting}
                onClick={downloadBundle}
                type="button"
              >
                {exporting ? "打包中…" : "下载素材包"}
              </button>
            </>
          }
          id={id}
          sku={product.sku}
          status={product.status}
          title={product.title}
        />

        <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
          <div>
            <div className="text-[11px] font-semibold tracking-[0.2em] text-[#c8912f]">
              STEP 05 · 套图
            </div>
            <h1 className="mt-2 text-2xl font-semibold tracking-tight text-[#1f2a2a]">
              套图生成与编辑
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[#5b6b6b]">
              根据已通过合规的文案生成主图、卖点图、材质图、尺码图、场景图；可以继续插入自己的图片，最后连同详情长图一起导出。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Link
              className="rounded-full border border-[#e1e9e6] bg-white px-3 py-1.5 text-xs text-[#5b6b6b] hover:border-[#0f6b5c]"
              href={`/products/${id}/detail`}
            >
              查看详情长图
            </Link>
            <span className="rounded-full border border-[#e1e9e6] bg-white px-3 py-1.5 text-xs text-[#5b6b6b]">
              共 {total} 张
            </span>
          </div>
        </div>

        {error ? (
          <div className="mb-4 rounded-lg border border-[#f1c7c2] bg-[#fdf2f0] px-4 py-3 text-sm text-[#b42318]">
            {error}
          </div>
        ) : null}
        {notice ? (
          <div className="mb-4 rounded-lg border border-[#cfe0da] bg-[#eaf4f0] px-4 py-3 text-sm text-[#0f6b5c]">
            {notice}
          </div>
        ) : null}

        <div className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#d9e2e0] bg-white px-5 py-4">
          <div>
            <div className="text-sm font-medium text-[#1f2a2a]">
              5 张标准套图
            </div>
            <div className="mt-1 text-xs text-[#8a9a9a]">
              主图 / 卖点图 / 材质图 / 尺码图 / 场景图，全部来自当前合规文案；重新生成只覆盖这 5 张，不影响你上传的图片。
            </div>
          </div>
          <button
            className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0b554a] disabled:opacity-60"
            disabled={generating}
            onClick={generate}
            type="button"
          >
            {generating ? "正在生成 5 张…" : generated.length ? "重新生成套图" : "生成套图"}
          </button>
        </div>

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {product.image_url ? (
            <div className="overflow-hidden rounded-xl border border-[#d9e2e0] bg-white">
              <div className="relative aspect-[4/5] bg-[#f4f7f6]">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  alt="识别原图"
                  className="h-full w-full object-contain"
                  src={`${API_BASE}${product.image_url}`}
                />
                <span className="absolute left-3 top-3 rounded-full bg-[#5b6b6b] px-2.5 py-1 text-[10px] font-medium text-white">
                  识别原图
                </span>
              </div>
              <div className="px-4 py-3 text-xs text-[#5b6b6b]">
                识别用原图，不参与套图删除
              </div>
            </div>
          ) : null}

          {generated.map((image) => (
            <div
              className="overflow-hidden rounded-xl border border-[#d9e2e0] bg-white"
              key={image.id}
            >
              <div className="relative aspect-[4/5] bg-[#f4f7f6]">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  alt={KIND_LABELS[image.kind] ?? image.filename}
                  className="h-full w-full object-contain"
                  src={`${API_BASE}${image.image_url}`}
                />
                <span className="absolute left-3 top-3 rounded-full bg-[#0f6b5c] px-2.5 py-1 text-[10px] font-medium text-white">
                  {KIND_LABELS[image.kind] ?? "套图"}
                </span>
                <button
                  className="absolute right-3 top-3 rounded-full border border-[#f1c7c2] bg-white px-2.5 py-1 text-[10px] text-[#b42318] shadow-sm hover:bg-[#fdf2f0] disabled:opacity-50"
                  disabled={deleting === image.id}
                  onClick={() => remove(image)}
                  type="button"
                >
                  {deleting === image.id ? "删除中…" : "删除"}
                </button>
              </div>
              <div className="flex items-center justify-between px-4 py-3 text-xs text-[#5b6b6b]">
                <span>{KIND_LABELS[image.kind] ?? image.filename}</span>
                <span className="text-[10px] text-[#8a9a9a]">AI 生成</span>
              </div>
            </div>
          ))}

          {uploads.map((image) => (
            <div
              className="overflow-hidden rounded-xl border border-[#d9e2e0] bg-white"
              key={image.id}
            >
              <div className="relative aspect-[4/5] bg-[#f4f7f6]">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  alt={image.filename}
                  className="h-full w-full object-contain"
                  src={`${API_BASE}${image.image_url}`}
                />
                <span className="absolute left-3 top-3 rounded-full bg-[#c8912f] px-2.5 py-1 text-[10px] font-medium text-white">
                  自定义
                </span>
                <button
                  className="absolute right-3 top-3 rounded-full border border-[#f1c7c2] bg-white px-2.5 py-1 text-[10px] text-[#b42318] shadow-sm hover:bg-[#fdf2f0] disabled:opacity-50"
                  disabled={deleting === image.id}
                  onClick={() => remove(image)}
                  type="button"
                >
                  {deleting === image.id ? "删除中…" : "删除"}
                </button>
              </div>
              <div className="truncate px-4 py-3 text-xs text-[#5b6b6b]">
                {image.filename}
              </div>
            </div>
          ))}

          <button
            className="flex min-h-[280px] flex-col items-center justify-center rounded-xl border-2 border-dashed border-[#cfe0da] bg-white/70 px-6 text-center transition hover:border-[#0f6b5c] hover:bg-white disabled:opacity-60"
            disabled={uploading || total >= 21}
            onClick={() => inputRef.current?.click()}
            type="button"
          >
            <span className="text-2xl text-[#0f6b5c]">＋</span>
            <span className="mt-2 text-sm font-medium text-[#1f2a2a]">
              {uploading ? "正在上传…" : "插入自己的图片"}
            </span>
            <span className="mt-1 text-xs text-[#8a9a9a]">
              JPG / PNG / WebP，单张 ≤10MB
            </span>
          </button>
        </div>

        <input
          accept="image/jpeg,image/png,image/webp"
          className="hidden"
          multiple
          onChange={(event) => onFiles(event.target.files)}
          ref={inputRef}
          type="file"
        />

        <div className="mt-8 rounded-xl border border-[#f0dfbd] bg-[#fbf3e4] p-5 text-xs leading-5 text-[#8a5a16]">
          导出顺序：先在「合规检查」把风险项修正完，再回本页生成套图。完整素材包包含：5 张套图、你插入的图片、详情长图、listing、尺码表、合规报告和 manifest。
        </div>
      </section>
    </main>
  );
}

function GalleryFallback() {
  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载套图…
      </div>
    </main>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<GalleryFallback />}>
      <GalleryView />
    </Suspense>
  );
}
