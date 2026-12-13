"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { ProductNav } from "@/components/product-nav";
import {
  API_BASE,
  ApiError,
  deleteProductImage,
  generateBackground,
  exportGeneration,
  generateImageSet,
  getProduct,
  getToken,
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
import {
  getSelectedGenerationId,
  setSelectedGenerationId,
} from "@/lib/selected-generation";


const KIND_LABELS: Record<string, string> = {
  main: "主图",
  selling: "卖点图",
  material: "材质图",
  size: "尺码图",
  scene: "场景图",
  background: "AI 场景",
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

function authHeaders(json = false): HeadersInit {
  const headers: Record<string, string> = {};
  if (json) headers["Content-Type"] = "application/json";
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

async function errorFromResponse(res: Response, fallback: string) {
  let message = fallback;
  try {
    const payload = (await res.json()) as { detail?: unknown };
    const detail = payload.detail;
    if (typeof detail === "string" && detail) message = detail;
    else if (detail && typeof detail === "object" && "message" in detail) {
      const value = (detail as { message?: unknown }).message;
      if (typeof value === "string" && value) message = value;
    }
  } catch {
    // keep fallback
  }
  return new ApiError(message, res.status);
}

function generationGate(generation: Generation | null) {
  const score = generation?.compliance_score ?? null;
  const ready =
    Boolean(generation?.content_confirmed_at) && score !== null && score >= 100;
  const message = !generation
    ? "还没有生成文案，请先完成第 3 步。"
    : !generation.content_confirmed_at
      ? "当前文案版本尚未确认，请回到第 5 步确认文案后再生成套图/导出。"
      : `当前文案版本合规分为 ${score ?? 0}，未达到 100 分，请回到第 4 步重新检查。`;
  return { ready, message };
}

type StepProps = {
  onRefresh?: () => void;
  onBlocked?: (message: string) => void;
};

function GalleryView({ onRefresh, onBlocked }: StepProps) {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const inputRef = useRef<HTMLInputElement>(null);
  const [product, setProduct] = useState<Product | null>(null);
  const [images, setImages] = useState<ProductImage[]>([]);
  const [generation, setGeneration] = useState<Generation | null>(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [generateProgress, setGenerateProgress] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [downloadingSet, setDownloadingSet] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [dragId, setDragId] = useState<string | null>(null);
  const [overId, setOverId] = useState<string | null>(null);
  const [savingOrder, setSavingOrder] = useState(false);
  const [longing, setLonging] = useState(false);
  const [bgScene, setBgScene] = useState<"home" | "commute" | "resort" | "studio">("home");
  const [bgBusy, setBgBusy] = useState(false);
  const [longPreview, setLongPreview] = useState<string | null>(null);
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
    const preferred =
      nextProduct.active_generation_id ?? getSelectedGenerationId(id);
    const target =
      generations.find((item) => item.id === preferred) ?? generations[0] ?? null;
    setGeneration(target);
    if (!target) setError("还没有生成文案，请先完成第 3 步。");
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
        const corrected = readCorrected(id);
        const preferred =
          nextProduct.active_generation_id ??
          getSelectedGenerationId(id) ??
          corrected?.generationId ??
          "";
        const nextSelected =
          generations.find((item) => item.id === preferred) ?? generations[0] ?? null;
        if (nextSelected?.id) setSelectedGenerationId(id, nextSelected.id);
        setGeneration(nextSelected);
        if (!nextSelected) setError("还没有生成文案，请先完成第 3 步。");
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

  useEffect(() => {
    return () => {
      if (longPreview) URL.revokeObjectURL(longPreview);
    };
  }, [longPreview]);

  async function generate() {
    const active = generation;
    if (!active) {
      setError("还没有生成文案，请先完成第 3 步。");
      return;
    }
    if (!generationGate(active).ready) {
      setError(generationGate(active).message);
      return;
    }
    setGenerating(true);
    setGenerateProgress(8);
    setError("");
    setNotice("");
    const timer = window.setInterval(() => {
      setGenerateProgress((value) => Math.min(92, value + 4));
    }, 350);
    try {
      const corrected = readCorrected(id);
      const content =
        corrected && corrected.generationId === active?.id ? corrected.content : undefined;
      await generateImageSet(id, content, active?.id);
      await refresh();
      onRefresh?.();
      setNotice("已根据当前合规文案生成 5 张套图；可以继续插入或删除图片。");
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      setError(err instanceof Error ? err.message : "生成套图失败");
    } finally {
      window.clearInterval(timer);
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

  async function makeBackground() {
    setBgBusy(true);
    setError("");
    setNotice("");
    try {
      const image = await generateBackground(id, bgScene);
      setImages((prev) => [...prev, image]);
      setNotice("已生成 1 张 AI 场景背景图；商品主体来自原图，背景由模型生成，请人工复核后再使用。");
    } catch (err) {
      setError(err instanceof Error ? err.message : "生成背景失败");
    } finally {
      setBgBusy(false);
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
    const active = generation;
    if (!active) {
      setError("还没有生成文案，请先完成第 3 步。");
      return;
    }
    if (!generationGate(active).ready) {
      setError(generationGate(active).message);
      return;
    }
    if (!images.length) {
      setError("还没有套图，请先生成或上传图片");
      return;
    }
    setLonging(true);
    setError("");
    try {
      const res = await fetch(longImageUrl(id), {
        headers: authHeaders(),
        credentials: "include",
      });
      if (!res.ok) throw await errorFromResponse(res, "生成长图失败");
      const blob = await res.blob();
      setLongPreview(URL.createObjectURL(blob));
      setNotice("已按当前顺序生成长图，可在下方预览和下载。");
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      setError(err instanceof Error ? err.message : "生成长图失败");
    } finally {
      setLonging(false);
    }
  }

  async function downloadSet() {
    if (downloadingSet) return;
    if (!generationGate(generation).ready) {
      setError(generationGate(generation).message);
      return;
    }
    setDownloadingSet(true);
    setError("");
    try {
      const res = await fetch(imageSetExportUrl(id), {
        headers: authHeaders(),
        credentials: "include",
      });
      if (!res.ok) throw await errorFromResponse(res, "套图导出失败");
      saveBlob(await res.blob(), `images-${product?.sku ?? id}.zip`);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      setError(err instanceof Error ? err.message : "下载失败");
    } finally {
      setDownloadingSet(false);
    }
  }

  async function downloadBundle() {
    if (exporting) return;
    const active = generation;
    if (!active) {
      setError("还没有生成宣传内容，无法导出完整素材包");
      return;
    }
    if (!generationGate(active).ready) {
      setError(generationGate(active).message);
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
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      setError(err instanceof Error ? err.message : "导出失败");
    } finally {
      setExporting(false);
    }
  }

  if (loading) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-20 text-center text-sm text-[#8a9a9a]">
          正在加载套图…
        </div>
      </div>
    );
  }
  if (error && !product) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-20 text-center text-sm text-[#b42318]">
          {error}
        </div>
      </div>
    );
  }
  if (!product) return null;

  const total = images.length + (product.image_url ? 1 : 0);
  const activeGeneration = generation;
  const activeGate = generationGate(activeGeneration);
  const activeReady = activeGate.ready;
  const gateMessage = activeGate.message;

  return (
    <div className="text-[#1f2a2a]">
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
                disabled={downloadingSet || images.length === 0 || !activeReady}
                onClick={downloadSet}
                type="button"
              >
                {downloadingSet ? "导出中…" : "导出套图 ZIP"}
              </button>
              <button
                className="rounded-lg border border-[#e8c98b] bg-[#fbf3e4] px-4 py-2 text-sm font-medium text-[#8a5a16] hover:bg-[#f7e8c9] disabled:opacity-60"
                disabled={!images.length || longing || !activeReady}
                onClick={generateLong}
                type="button"
              >
                {longing ? "正在拼接…" : "生成长图"}
              </button>
              <button
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0b554a] disabled:opacity-60"
                disabled={!activeGeneration || exporting || !activeReady}
                onClick={downloadBundle}
                type="button"
              >
                {exporting ? "打包中…" : "下载素材包"}
              </button>
            </>
          }
          sku={product.sku}
          status={product.status}
          title={product.title}
        />

        <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
          <div>
            <div className="text-[11px] font-semibold tracking-[0.2em] text-[#c8912f]">
              STEP 06 · 套图
            </div>
            <h1 className="mt-2 text-2xl font-semibold tracking-tight text-[#1f2a2a]">
              套图生成与编辑
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[#5b6b6b]">
              生成主图、卖点图、材质图、尺码图、场景图，也可以插入自己的图片。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <span className="rounded-full border border-[#e1e9e6] bg-white px-3 py-1.5 text-xs text-[#5b6b6b]">
              共 {total} 张
            </span>
          </div>
        </div>

        {!activeReady && !error ? (
          <div className="mb-4 rounded-lg border border-[#f0dfbd] bg-[#fbf3e4] px-4 py-3 text-sm text-[#8a5a16]">
            {gateMessage}
          </div>
        ) : null}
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
            disabled={!activeGeneration || generating || !activeReady}
            onClick={generate}
            type="button"
          >
            {generating
              ? "正在生成 5 张…"
              : images.some((image) => image.source === "generated")
                ? "重新生成套图"
                : "生成套图"}
          </button>
          {generating ? (
            <div className="w-full pt-1">
              <div className="flex items-center justify-between text-xs text-[#5b6b6b]">
                <span>
                  {generateProgress < 45
                    ? "读取合规文案"
                    : generateProgress < 75
                      ? "生成主图与卖点图"
                      : "拼接尺码图与场景图"}
                </span>
                <span className="tabular-nums">{generateProgress}%</span>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-[#e7efec]">
                <div
                  className="h-full rounded-full bg-[#0f6b5c] transition-all duration-300"
                  style={{ width: `${generateProgress}%` }}
                />
              </div>
            </div>
          ) : null}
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
            const isGenerated = image.source === "generated" || image.source === "ai";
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

        {longPreview ? (
          <div className="mt-8 rounded-xl border border-[#d9e2e0] bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="text-sm font-medium text-[#1f2a2a]">详情长图预览</div>
                <div className="mt-1 text-xs text-[#8a9a9a]">
                  按当前图片顺序拼接，可直接下载；不会跳转到独立页面。
                </div>
              </div>
              <a
                className="rounded-lg border border-[#d9e2e0] px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c]"
                download={`long-image-${product.sku ?? id}.png`}
                href={longPreview}
              >
                下载长图
              </a>
            </div>
            <div className="mt-4 max-h-[520px] overflow-y-auto rounded-lg border border-[#e1e9e6] bg-[#f4f7f6]">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img alt="详情长图预览" className="w-full" src={longPreview} />
            </div>
          </div>
        ) : null}

        <div className="mt-8 rounded-xl border border-[#f0dfbd] bg-[#fbf3e4] p-5 text-xs leading-5 text-[#8a5a16]">
          完整素材包包含：5 张套图、你插入的图片、详情长图、listing、尺码表、合规报告和 manifest。
        </div>
      </section>
    </div>
  );
}

function GalleryFallback() {
  return (
    <div className="text-[#1f2a2a]">
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载套图…
      </div>
    </div>
  );
}

export default function GalleryStep(props: StepProps) {
  return (
    <Suspense fallback={<GalleryFallback />}>
      <GalleryView {...props} />
    </Suspense>
  );
}
