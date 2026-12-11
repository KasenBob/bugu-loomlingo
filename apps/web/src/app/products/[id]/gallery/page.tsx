"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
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
  longImageUrl,
  reorderProductImages,
  uploadProductImage,
  type Generation,
  type GenerationContent,
  type Product,
  type ProductImage,
} from "@/lib/api";

const LANGUAGE_LABELS: Record<string, string> = {
  en: "English",
  id: "Bahasa Indonesia",
  th: "ภาษาไทย",
  zh: "中文原版",
};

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
  const router = useRouter();
  const id = params.id;
  const inputRef = useRef<HTMLInputElement>(null);
  const [product, setProduct] = useState<Product | null>(null);
  const [images, setImages] = useState<ProductImage[]>([]);
  const [generation, setGeneration] = useState<Generation | null>(null);
  const [generations, setGenerations] = useState<Generation[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [downloadingSet, setDownloadingSet] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [dragId, setDragId] = useState<string | null>(null);
  const [overId, setOverId] = useState<string | null>(null);
  const [savingOrder, setSavingOrder] = useState(false);
  const [longing, setLonging] = useState(false);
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
    setGenerations(generations);
    setSelectedId((current) =>
      current && generations.some((item) => item.id === current)
        ? current
        : generations[0]?.id ?? "",
    );
    setGeneration((current) =>
      generations.find((item) => item.id === current?.id) ?? generations[0] ?? null,
    );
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
        setGenerations(generations);
        const corrected = readCorrected(id);
        const preferred =
          window.sessionStorage.getItem(`bugu:studio:${id}`) ??
          corrected?.generationId ??
          generations[0]?.id ??
          "";
        const nextSelected = generations.find((item) => item.id === preferred) ?? generations[0];
        setSelectedId(nextSelected?.id ?? "");
        setGeneration(nextSelected ?? null);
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
      const active = generations.find((item) => item.id === selectedId) ?? generation;
      const corrected = readCorrected(id);
      const content =
        corrected && corrected.generationId === active?.id ? corrected.content : undefined;
      await generateImageSet(id, content, active?.id);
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

  function moveLocal(sourceId: string, targetId: string): ProductImage[] {
    const from = images.findIndex((item) => item.id === sourceId);
    const to = images.findIndex((item) => item.id === targetId);
    if (from < 0 || to < 0) return images;
    const next = [...images];
    const [item] = next.splice(from, 1);
    next.splice(to, 0, item);
    return next;
  }

  async function dropOn(targetId: string) {
    const sourceId = dragId;
    setDragId(null);
    setOverId(null);
    if (!sourceId || sourceId === targetId) return;
    const before = images;
    const next = moveLocal(sourceId, targetId);
    if (next === before) return;
    setImages(next);
    setSavingOrder(true);
    setError("");
    try {
      const saved = await reorderProductImages(
        id,
        next.map((item) => item.id),
      );
      setImages(saved);
      setNotice("顺序已保存；长图和导出会按这个顺序生成。");
    } catch (err) {
      setImages(before);
      setError(err instanceof Error ? err.message : "保存顺序失败");
    } finally {
      setSavingOrder(false);
    }
  }

  async function generateLong() {
    if (!images.length) {
      setError("还没有套图，请先生成或上传图片");
      return;
    }
    setLonging(true);
    setError("");
    try {
      const res = await fetch(longImageUrl(id));
      if (!res.ok) {
        let message = "生成长图失败";
        try {
          const body = (await res.json()) as { detail?: string };
          if (body.detail) message = body.detail;
        } catch {
          // keep default
        }
        throw new Error(message);
      }
      setNotice("已按当前顺序生成长图。");
      router.push(`/products/${id}/detail?t=${Date.now()}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "生成长图失败");
    } finally {
      setLonging(false);
    }
  }

  async function downloadSet() {
    if (downloadingSet) return;
    setDownloadingSet(true);
    setError("");
    try {
      const res = await fetch(imageSetExportUrl(id));
      if (!res.ok) throw new Error("套图导出失败");
      saveBlob(await res.blob(), `images-${product?.sku ?? id}.zip`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "下载失败");
    } finally {
      setDownloadingSet(false);
    }
  }

  async function downloadBundle() {
    if (exporting) return;
    const active = generations.find((item) => item.id === selectedId) ?? generation;
    if (!active) {
      setError("还没有生成宣传内容，无法导出完整素材包");
      return;
    }
    setExporting(true);
    setError("");
    try {
      const corrected = readCorrected(id);
      const content =
        corrected?.generationId === active.id ? corrected.content : undefined;
      const blob = await exportGeneration(active.id, content);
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

  const total = images.length + (product.image_url ? 1 : 0);

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductNav
          actions={
            <>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-50"
                disabled={uploading}
                onClick={() => inputRef.current?.click()}
                type="button"
              >
                {uploading ? "上传中…" : "添加图片"}
              </button>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-50"
                disabled={downloadingSet || images.length === 0}
                onClick={downloadSet}
                type="button"
              >
                {downloadingSet ? "导出中…" : "导出套图 ZIP"}
              </button>
              <button
                className="rounded-lg border border-[#e8c98b] bg-[#fbf3e4] px-4 py-2 text-sm font-medium text-[#8a5a16] hover:bg-[#f7e8c9] disabled:opacity-60"
                disabled={!images.length || longing}
                onClick={generateLong}
                type="button"
              >
                {longing ? "正在拼接…" : "生成长图"}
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
            {generations.length ? (
              <label className="mt-3 flex flex-wrap items-center gap-2 text-xs text-[#5b6b6b]">
                <span>基于哪一版文案</span>
                <select
                  className="rounded-lg border border-[#d9e2e0] bg-white px-2.5 py-1.5 text-xs text-[#1f2a2a] outline-none focus:border-[#0f6b5c]"
                  onChange={(event) => {
                    const next = generations.find((item) => item.id === event.target.value);
                    setSelectedId(event.target.value);
                    setGeneration(next ?? null);
                  }}
                  value={selectedId}
                >
                  {generations.map((item) => (
                    <option key={item.id} value={item.id}>
                      {LANGUAGE_LABELS[item.language] ?? item.language} · {item.platform} ·{" "}
                      {item.variant} · {new Date(item.created_at).toLocaleTimeString("zh-CN", {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            {generations.length ? (
              <p className="mt-1 text-[11px] text-[#7a8a88]">
                切换版本只改变生成依据；已生成的图片需点“重新生成套图”才会更新。
              </p>
            ) : null}
          </div>
          <div className="flex items-center gap-2">
            <Link
              className="rounded-full border border-[#e1e9e6] bg-white px-3 py-1.5 text-xs text-[#5b6b6b] hover:border-[#0f6b5c]"
              href={`/products/${id}/detail`}
            >
              查看长图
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
              主图 / 卖点图 / 材质图 / 尺码图 / 场景图，全部来自当前合规文案；拖动卡片可调整顺序，顺序会用于长图和导出。重新生成只覆盖这 5 张，不影响你上传的图片。
            </div>
          </div>
          <button
            className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0b554a] disabled:opacity-60"
            disabled={generating}
            onClick={generate}
            type="button"
          >
            {generating
              ? "正在生成 5 张…"
              : images.some((image) => image.source === "generated")
                ? "重新生成套图"
                : "生成套图"}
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
                识别用原图，不参与排序和长图
              </div>
            </div>
          ) : null}

          {images.map((image, index) => {
            const label = KIND_LABELS[image.kind] ?? image.filename;
            const isGenerated = image.source === "generated";
            return (
              <div
                className={`group overflow-hidden rounded-xl border bg-white transition ${
                  dragId === image.id ? "opacity-40" : ""
                } ${
                  overId === image.id && dragId !== image.id
                    ? "border-[#0f6b5c] ring-2 ring-[#cfe0da]"
                    : "border-[#d9e2e0]"
                } ${savingOrder ? "cursor-wait" : "cursor-grab active:cursor-grabbing"}`}
                draggable={!savingOrder}
                key={image.id}
                onDragEnd={() => {
                  setDragId(null);
                  setOverId(null);
                }}
                onDragOver={(event) => {
                  event.preventDefault();
                  setOverId(image.id);
                }}
                onDragStart={(event) => {
                  setDragId(image.id);
                  event.dataTransfer.effectAllowed = "move";
                }}
                onDrop={(event) => {
                  event.preventDefault();
                  void dropOn(image.id);
                }}
              >
                <div className="relative aspect-[4/5] bg-[#f4f7f6]">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    alt={label}
                    className="pointer-events-none h-full w-full object-contain"
                    src={`${API_BASE}${image.image_url}`}
                  />
                  <span
                    className={`absolute left-3 top-3 rounded-full px-2.5 py-1 text-[10px] font-medium text-white ${
                      isGenerated ? "bg-[#0f6b5c]" : "bg-[#c8912f]"
                    }`}
                  >
                    {isGenerated ? label : "自定义"}
                  </span>
                  <button
                    className="absolute right-3 top-3 rounded-full border border-[#f1c7c2] bg-white px-2.5 py-1 text-[10px] text-[#b42318] shadow-sm hover:bg-[#fdf2f0] disabled:opacity-50"
                    disabled={deleting === image.id}
                    draggable={false}
                    onClick={() => remove(image)}
                    onPointerDown={(event) => event.stopPropagation()}
                    type="button"
                  >
                    {deleting === image.id ? "删除中…" : "删除"}
                  </button>
                  <span className="absolute bottom-3 left-3 rounded-full bg-[#1f2a2a]/70 px-2 py-1 text-[10px] font-medium text-white">
                    {String(index + 1).padStart(2, "0")}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2 px-4 py-3 text-xs text-[#5b6b6b]">
                  <span className="truncate">
                    {index + 1}. {isGenerated ? label : image.filename}
                  </span>
                  <span className="shrink-0 text-[10px] text-[#8a9a9a]">
                    {savingOrder ? "保存中…" : isGenerated ? "AI 生成" : "自定义"}
                  </span>
                </div>
              </div>
            );
          })}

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
