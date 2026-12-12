"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { SiteHeader } from "@/components/site-header";
import {
  API_BASE,
  ATTRIBUTE_LABELS,
  getProduct,
  type Product,
  type Recognition,
} from "@/lib/api";

function formatValue(value: string | string[]) {
  return Array.isArray(value) ? value.join(" · ") : value;
}

function MyProductContent() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const { user, loading } = useAuth();
  const [product, setProduct] = useState<Product | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.replace(`/login?next=/my/${params.id}`);
      return;
    }
    let cancelled = false;
    getProduct(params.id)
      .then((item) => {
        if (!cancelled) setProduct(item);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "记录加载失败");
      });
    return () => {
      cancelled = true;
    };
  }, [loading, user, params.id, router]);

  const attributes =
    product && "items" in product.attributes
      ? (product.attributes as Recognition)
      : null;

  return (
    <>
      <SiteHeader />
      <main className="mx-auto max-w-7xl px-6 py-10">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <Link className="text-xs text-[#8a9a9a] hover:text-[#0f6b5c]" href="/my">
            ← 我的样衣记录
          </Link>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-[#1f2a2a]">
            {product?.title ?? "样衣记录"}
          </h1>
          <p className="mt-1 text-xs text-[#8a9a9a]">
            {product ? `${product.sku} · ${new Date(product.created_at).toLocaleString("zh-CN")}` : ""}
          </p>
        </div>
        <Link
          className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
          href={`/products/${params.id}`}
        >
          进入样衣流程
        </Link>
      </div>

      {error ? (
        <div className="mt-6 rounded-lg border border-[#f0d5c8] bg-[#fdf1e9] px-4 py-3 text-sm text-[#9a4a24]">
          {error}
        </div>
      ) : null}

      {!product && !error ? (
        <div className="mt-10 text-sm text-[#8a9a9a]">正在加载…</div>
      ) : null}

      {product ? (
        <div className="mt-8 grid gap-6 lg:grid-cols-[360px_minmax(0,1fr)]">
          <div className="overflow-hidden rounded-2xl border border-[#d9e2e0] bg-white">
            <div className="aspect-square bg-[#eef3f1]">
              {product.image_url ? (
                // eslint-disable-next-line @next/next/no-img-element
                <img
                  alt={product.title}
                  className="h-full w-full object-contain"
                  src={`${API_BASE}${product.image_url}`}
                />
              ) : null}
            </div>
            <div className="flex items-center justify-between px-4 py-3 text-[11px] text-[#8a9a9a]">
              <span>{attributes?.model ?? "识别记录"}</span>
              <span>
                {attributes ? `整体置信度 ${(attributes.overall_confidence * 100).toFixed(0)}%` : ""}
              </span>
            </div>
          </div>

          <div className="rounded-2xl border border-[#d9e2e0] bg-white p-5">
            <div className="text-sm font-semibold text-[#1f2a2a]">识别结果</div>
            <p className="mt-1 text-xs text-[#8a9a9a]">
              这张记录已保存；可以进入六步流程生成文案、检查合规并导出素材；标注与复核不在普通用户范围内。
            </p>
            {attributes ? (
              <div className="mt-4 grid gap-3 sm:grid-cols-2">
                {Object.entries(attributes.items).map(([key, item]) => (
                  <div className="rounded-xl border border-[#edf2f0] bg-[#fbfdfc] p-3" key={key}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11px] text-[#8a9a9a]">
                        {ATTRIBUTE_LABELS[key] ?? key}
                      </span>
                      <span className="text-[11px] font-medium text-[#0f6b5c]">
                        {(item.confidence * 100).toFixed(0)}%
                      </span>
                    </div>
                    <div className="mt-1.5 text-sm font-medium text-[#1f2a2a]">
                      {formatValue(item.value)}
                    </div>
                    {item.evidence ? (
                      <div className="mt-1 text-[10px] leading-4 text-[#8a9a9a]">{item.evidence}</div>
                    ) : null}
                  </div>
                ))}
              </div>
            ) : (
              <div className="mt-6 text-sm text-[#8a9a9a]">这张记录还没有识别结果。</div>
            )}
          </div>
        </div>
      ) : null}
      </main>
    </>
  );
}


export default function MyProductPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto max-w-7xl px-6 py-10 text-sm text-[#8a9a9a]">
          正在加载记录…
        </main>
      }
    >
      <MyProductContent />
    </Suspense>
  );
}
