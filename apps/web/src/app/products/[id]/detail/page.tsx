"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { ProductNav } from "@/components/product-nav";
import { SiteHeader } from "@/components/site-header";
import { getProduct, longImageUrl, type Product } from "@/lib/api";

function LongView() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const [product, setProduct] = useState<Product | null>(null);
  const [imageUrl, setImageUrl] = useState("");
  const [imageLoading, setImageLoading] = useState(false);
  const [imageError, setImageError] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [downloading, setDownloading] = useState(false);
  const imageUrlRef = useRef<string | null>(null);

  const releaseImage = useCallback(() => {
    if (imageUrlRef.current) {
      URL.revokeObjectURL(imageUrlRef.current);
      imageUrlRef.current = null;
    }
  }, []);

  const loadImage = useCallback(async () => {
    setImageLoading(true);
    setImageError("");
    setImageUrl("");
    try {
      const res = await fetch(longImageUrl(id));
      if (!res.ok) {
        let message = "长图生成失败";
        try {
          const body = (await res.json()) as { detail?: string };
          if (body.detail) message = body.detail;
        } catch {
          // keep default
        }
        throw new Error(message);
      }
      const blob = await res.blob();
      releaseImage();
      const url = URL.createObjectURL(blob);
      imageUrlRef.current = url;
      setImageUrl(url);
    } catch (err) {
      setImageError(err instanceof Error ? err.message : "长图加载失败");
    } finally {
      setImageLoading(false);
    }
  }, [id, releaseImage]);

  async function reload() {
    setError("");
    setImageError("");
    try {
      const nextProduct = await getProduct(id);
      setProduct(nextProduct);
      await loadImage();
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载失败");
    }
  }

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const nextProduct = await getProduct(id);
        if (!active) return;
        setProduct(nextProduct);
        await loadImage();
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "加载失败");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
      releaseImage();
    };
  }, [id, loadImage, releaseImage]);

  async function download() {
    setDownloading(true);
    setError("");
    try {
      const res = await fetch(longImageUrl(id));
      if (!res.ok) {
        let message = "长图生成失败";
        try {
          const body = (await res.json()) as { detail?: string };
          if (body.detail) message = body.detail;
        } catch {
          // keep default
        }
        throw new Error(message);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `long-${product?.sku ?? id}.png`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "下载失败");
    } finally {
      setDownloading(false);
    }
  }

  if (loading) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20 text-center text-sm text-[#8a9a9a]">
          正在生成长图…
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

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductNav
          actions={
            <>
              <Link
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c]"
                href={`/products/${id}/gallery`}
              >
                返回套图
              </Link>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c]"
                onClick={reload}
                type="button"
              >
                刷新
              </button>
              <button
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0b554a] disabled:opacity-60"
                disabled={downloading}
                onClick={download}
                type="button"
              >
                {downloading ? "下载中…" : "下载长图"}
              </button>
            </>
          }
          id={id}
          sku={product.sku}
          status={product.status}
          title={product.title}
        />

        <div className="mb-6">
          <div className="text-[11px] font-semibold tracking-[0.2em] text-[#c8912f]">
            STEP 05 · 长图
          </div>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight">长图预览</h1>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-[#5b6b6b]">
            按「套图」页当前顺序拼接。先在套图页拖动排序，再点「生成长图」，这里会跟着更新。
          </p>
        </div>

        {error ? (
          <div className="mb-4 rounded-lg border border-[#f1c7c2] bg-[#fdf2f0] px-4 py-3 text-sm text-[#b42318]">
            {error}
          </div>
        ) : null}

        <div className="rounded-2xl border border-[#d9e2e0] bg-white p-4 shadow-sm">
          {imageLoading ? (
            <div className="py-20 text-center text-sm text-[#8a9a9a]">正在生成长图…</div>
          ) : imageUrl ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              alt="按套图顺序生成的长图"
              className="mx-auto w-full max-w-3xl rounded-lg"
              src={imageUrl}
            />
          ) : (
            <div className="py-20 text-center text-sm text-[#8a9a9a]">
              {imageError || "还没有可拼接的套图，请先在套图页生成或上传图片。"}
            </div>
          )}
        </div>
      </section>
    </main>
  );
}

function LongFallback() {
  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在生成长图…
      </div>
    </main>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<LongFallback />}>
      <LongView />
    </Suspense>
  );
}
