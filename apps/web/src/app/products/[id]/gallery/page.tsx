"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { ProductNav } from "@/components/product-nav";
import { SiteHeader } from "@/components/site-header";
import {
  API_BASE,
  deleteProductImage,
  getProduct,
  imageSetExportUrl,
  listProductImages,
  uploadProductImage,
  type Product,
  type ProductImage,
} from "@/lib/api";

function GalleryView() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const inputRef = useRef<HTMLInputElement>(null);
  const [product, setProduct] = useState<Product | null>(null);
  const [images, setImages] = useState<ProductImage[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  async function refresh() {
    const [nextProduct, nextImages] = await Promise.all([
      getProduct(id),
      listProductImages(id),
    ]);
    setProduct(nextProduct);
    setImages(nextImages);
  }

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [nextProduct, nextImages] = await Promise.all([
          getProduct(id),
          listProductImages(id),
        ]);
        if (!active) return;
        setProduct(nextProduct);
        setImages(nextImages);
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

  async function download() {
    setError("");
    try {
      const res = await fetch(imageSetExportUrl(id));
      if (!res.ok) throw new Error("套图导出失败");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `images-${product?.sku ?? id}.zip`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "下载失败");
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
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c]"
                onClick={() => inputRef.current?.click()}
                type="button"
              >
                添加图片
              </button>
              <button
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0b554a]"
                onClick={download}
                type="button"
              >
                导出套图 ZIP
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
              套图管理
            </h1>
            <p className="mt-2 text-sm leading-6 text-[#5b6b6b]">
              主图 + 自行上传的细节图/场景图，统一打包导出；详情页长图仍单独生成。
            </p>
          </div>
          <div className="rounded-full border border-[#e1e9e6] bg-white px-3 py-1.5 text-xs text-[#5b6b6b]">
            共 {total} 张 · 自定义 {images.length} 张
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

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {product.image_url ? (
            <div className="overflow-hidden rounded-xl border border-[#d9e2e0] bg-white">
              <div className="relative aspect-[4/5] bg-[#f4f7f6]">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  alt="主图"
                  className="h-full w-full object-contain"
                  src={`${API_BASE}${product.image_url}`}
                />
                <span className="absolute left-3 top-3 rounded-full bg-[#0f6b5c] px-2.5 py-1 text-[10px] font-medium text-white">
                  主图
                </span>
              </div>
              <div className="px-4 py-3 text-xs text-[#5b6b6b]">
                识别时上传的原图，不可在此删除
              </div>
            </div>
          ) : null}

          {images.map((image) => (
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
              {uploading ? "正在上传…" : "添加自己的图片"}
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
          套图导出 ZIP 包含：主图、你上传的全部套图、manifest 清单。上传前请确认图片版权或授权；删除只影响套图，不影响识别用的主图。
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
