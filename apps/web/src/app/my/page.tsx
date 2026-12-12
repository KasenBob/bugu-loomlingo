"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { SiteHeader } from "@/components/site-header";
import { API_BASE, listProducts, type Product } from "@/lib/api";

function formatDate(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function MyRecordsPage() {
  const router = useRouter();
  const { user, loading } = useAuth();
  const [products, setProducts] = useState<Product[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(true);

  useEffect(() => {
    if (loading) return;
    if (!user) {
      router.replace("/login?next=/my");
      return;
    }
    if (user.role !== "user") {
      router.replace("/products");
      return;
    }
    let cancelled = false;
    listProducts()
      .then((items) => {
        if (!cancelled) setProducts(items);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "记录加载失败");
      })
      .finally(() => {
        if (!cancelled) setBusy(false);
      });
    return () => {
      cancelled = true;
    };
  }, [loading, user, router]);

  return (
    <>
      <SiteHeader />
      <main className="mx-auto max-w-7xl px-6 py-10">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="text-[11px] font-semibold tracking-[0.16em] text-[#8a9a9a]">
            MY SAMPLES
          </div>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-[#1f2a2a]">我的样衣记录</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">
            每次上传都会保存一张识别记录；从记录进入六步流程，可生成文案、检查合规并导出素材。标注与复核不在普通用户范围内。
          </p>
        </div>
        <Link
          className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
          href="/upload"
        >
          上传样衣
        </Link>
      </div>

      {error ? (
        <div className="mt-6 rounded-lg border border-[#f0d5c8] bg-[#fdf1e9] px-4 py-3 text-sm text-[#9a4a24]">
          {error}
        </div>
      ) : null}

      {busy ? (
        <div className="mt-10 text-sm text-[#8a9a9a]">正在加载记录…</div>
      ) : products.length === 0 ? (
        <div className="mt-10 rounded-2xl border border-dashed border-[#cfdeda] bg-white/60 px-6 py-16 text-center">
          <div className="text-base font-medium text-[#1f2a2a]">还没有上传记录</div>
          <p className="mt-2 text-sm text-[#5b6b6b]">上传第一张样衣图，系统会自动识别 8 个属性。</p>
          <Link
            className="mt-5 inline-flex rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
            href="/upload"
          >
            上传第一张
          </Link>
        </div>
      ) : (
        <div className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {products.map((product) => (
            <Link
              className="group overflow-hidden rounded-2xl border border-[#d9e2e0] bg-white transition hover:border-[#a9c8be] hover:shadow-sm"
              href={`/products/${product.id}`}
              key={product.id}
            >
              <div className="aspect-[4/3] bg-[#eef3f1]">
                {product.image_url ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    alt={product.title}
                    className="h-full w-full object-cover transition duration-300 group-hover:scale-[1.02]"
                    src={`${API_BASE}${product.image_url}`}
                  />
                ) : null}
              </div>
              <div className="p-4">
                <div className="flex items-center justify-between gap-3">
                  <div className="truncate text-sm font-semibold text-[#1f2a2a]">
                    {product.title}
                  </div>
                  <span className="shrink-0 rounded-full bg-[#eaf4f0] px-2 py-0.5 text-[10px] text-[#0f6b5c]">
                    已保存
                  </span>
                </div>
                <div className="mt-2 flex items-center justify-between text-[11px] text-[#8a9a9a]">
                  <span>{product.sku}</span>
                  <span>{formatDate(product.created_at)}</span>
                </div>
              </div>
            </Link>
          ))}
        </div>
      )}
      </main>
    </>
  );
}
