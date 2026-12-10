"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { ProductNav } from "@/components/product-nav";
import { SiteHeader } from "@/components/site-header";
import {
  API_BASE,
  detailPageUrl,
  getProduct,
  listGenerations,
  type Generation,
  type Product,
} from "@/lib/api";

function DetailView() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const [product, setProduct] = useState<Product | null>(null);
  const [generation, setGeneration] = useState<Generation | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [downloading, setDownloading] = useState(false);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [nextProduct, generations] = await Promise.all([
          getProduct(id),
          listGenerations(id),
        ]);
        if (!active) return;
        setProduct(nextProduct);
        setGeneration(
          [...generations].sort(
            (a, b) => Date.parse(b.created_at) - Date.parse(a.created_at),
          )[0] ?? null,
        );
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

  async function download() {
    if (!generation) return;
    setDownloading(true);
    try {
      const res = await fetch(detailPageUrl(generation.id));
      if (!res.ok) throw new Error("详情页生成失败");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `detail-${product?.sku ?? generation.id}.png`;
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
          正在生成详情页…
        </div>
      </main>
    );
  }
  if (error || !product) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20 text-center text-sm text-[#b42318]">
          {error || "未找到样衣"}
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <section className="mx-auto max-w-6xl px-6 py-10">
      <ProductNav
        actions={
          generation ? (
            <>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c]"
                disabled={downloading}
                onClick={download}
                type="button"
              >
                {downloading ? "下载中…" : "下载详情页 PNG"}
              </button>
              <Link
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0b554a]"
                href={`/products/${id}/studio`}
              >
                返回内容工厂
              </Link>
            </>
          ) : null
        }
        id={id}
        sku={product.sku}
        status={product.status}
        title={product.title}
      />

      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="text-[11px] font-semibold tracking-[0.2em] text-[#c8912f]">
            STEP 05 · 素材
          </div>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-[#1f2a2a]">
            详情页预览
          </h1>
          <p className="mt-2 text-sm leading-6 text-[#5b6b6b]">
            图文并茂的长图，包含卖点、材质工艺、尺码、洗护与合规提示；导出素材包会附带这张图。
          </p>
        </div>
        <div className="rounded-full border border-[#e1e9e6] bg-white px-3 py-1.5 text-xs text-[#5b6b6b]">
          {generation
            ? `${generation.platform} · ${generation.language} · ${generation.variant}`
            : "尚未生成内容"}
        </div>
      </div>

      {!generation ? (
        <div className="rounded-xl border border-dashed border-[#cfe0da] bg-white p-10 text-center">
          <p className="text-sm text-[#5b6b6b]">
            还没有可用的内容版本，请先在内容工厂生成一版文案。
          </p>
          <Link
            className="mt-4 inline-block rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white"
            href={`/products/${id}/studio`}
          >
            去内容工厂
          </Link>
        </div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-[minmax(0,760px)_320px]">
          <div className="overflow-hidden rounded-xl border border-[#d9e2e0] bg-white shadow-sm">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              alt={`${product.sku} 详情页`}
              className="block h-auto w-full"
              src={detailPageUrl(generation.id)}
            />
          </div>
          <aside className="space-y-4">
            <div className="rounded-xl border border-[#d9e2e0] bg-white p-5">
              <h2 className="text-sm font-semibold text-[#1f2a2a]">这张图包含什么</h2>
              <ul className="mt-3 space-y-2 text-xs leading-5 text-[#5b6b6b]">
                <li>· 商品主图与标题</li>
                <li>· 3 条消费者语言卖点</li>
                <li>· 面料 / 工艺 / 花边</li>
                <li>· 当前样衣尺码表</li>
                <li>· 洗护说明与合规提示</li>
              </ul>
            </div>
            <div className="rounded-xl border border-[#f0dfbd] bg-[#fbf3e4] p-5 text-xs leading-5 text-[#8a5a16]">
              详情页是程序排版生成，不是 AI 生图；商品图仍使用你上传的样衣照片。上架前请人工复核事实与图片授权。
            </div>
            <div className="rounded-xl border border-[#d9e2e0] bg-white p-5 text-xs leading-5 text-[#8a9a9a]">
              服务地址：{API_BASE}
              <br />
              生成时间：{new Date(generation.created_at).toLocaleString("zh-CN")}
            </div>
          </aside>
        </div>
      )}
      </section>
    </main>
  );
}

function DetailFallback() {
  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载详情页…
      </div>
    </main>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<DetailFallback />}>
      <DetailView />
    </Suspense>
  );
}
