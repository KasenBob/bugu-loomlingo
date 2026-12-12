"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { SiteHeader } from "@/components/site-header";
import { API_BASE, listProducts, type Product } from "@/lib/api";

type Filter = "all" | "draft" | "recognized" | "confirmed" | "annotated";

const FILTERS: { id: Filter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "draft", label: "待识别" },
  { id: "recognized", label: "已识别" },
  { id: "confirmed", label: "已确认" },
  { id: "annotated", label: "已标注" },
];

const STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: "待识别", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
  recognized: { label: "已识别", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  confirmed: { label: "已确认", tone: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" },
  annotated: { label: "已标注", tone: "border-[#e1e9e6] bg-[#f4f7f6] text-[#5b6b6b]" },
};

function formatDate(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export default function ProductsPage() {
  const router = useRouter();
  const { user, loading: authLoading } = useAuth();

  useEffect(() => {
    if (!authLoading && user?.role === "user") {
      router.replace("/my");
    }
  }, [authLoading, user, router]);

  const [products, setProducts] = useState<Product[] | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    listProducts()
      .then(setProducts)
      .catch((err: unknown) => {
        setError(err instanceof Error ? err.message : "加载失败");
        setProducts([]);
      });
  }, [reloadKey]);

  const visible = useMemo(() => {
    const list = [...(products ?? [])].sort(
      (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
    );
    const keyword = query.trim().toLowerCase();
    return list.filter((item) => {
      if (filter !== "all" && item.status !== filter) return false;
      if (!keyword) return true;
      return (
        item.title.toLowerCase().includes(keyword) ||
        item.sku.toLowerCase().includes(keyword)
      );
    });
  }, [products, filter, query]);

  const counts = useMemo(
    () => ({
      all: products?.length ?? 0,
      draft: products?.filter((item) => item.status === "draft").length ?? 0,
      recognized: products?.filter((item) => item.status === "recognized").length ?? 0,
      confirmed: products?.filter((item) => item.status === "confirmed").length ?? 0,
      annotated: products?.filter((item) => item.status === "annotated").length ?? 0,
    }),
    [products],
  );

  return (
    <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
      <SiteHeader />

      <section className="mx-auto max-w-7xl px-5 py-7">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">样衣任务</h1>
            <p className="mt-1 text-xs text-[#8a9a9a]">
              上传、识别和内容生成，都在这里管理。
            </p>
          </div>
          <Link
            className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
            href="/upload"
          >
            新建样衣
          </Link>
        </div>

        <div className="mt-5 flex flex-col gap-3 rounded-xl border border-[#e1e9e6] bg-white p-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-1">
            {FILTERS.map((item) => (
              <button
                className={`rounded-lg px-3 py-1.5 text-xs transition ${
                  filter === item.id
                    ? "bg-[#eaf4f0] font-medium text-[#0f6b5c]"
                    : "text-[#5b6b6b] hover:bg-[#f4f7f6]"
                }`}
                key={item.id}
                onClick={() => setFilter(item.id)}
                type="button"
              >
                {item.label}
                <span className="ml-1 text-[10px] text-[#8a9a9a]">{counts[item.id]}</span>
              </button>
            ))}
          </div>
          <input
            className="w-full rounded-lg border border-[#d9e2e0] bg-[#fbfcfc] px-3 py-2 text-xs outline-none placeholder:text-[#9aa8a5] focus:border-[#0f6b5c] sm:w-64"
            onChange={(event) => setQuery(event.target.value)}
            placeholder="搜索款号或名称"
            value={query}
          />
        </div>

        {error ? (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
            <span>{error}</span>
            <button
              className="rounded-md border border-[#e5c48c] bg-white px-2.5 py-1 text-[11px] font-medium text-[#9a6512] hover:border-[#c8912f]"
              onClick={() => {
                setError(null);
                setProducts(null);
                setReloadKey((key) => key + 1);
              }}
              type="button"
            >
              重试
            </button>
          </div>
        ) : null}

        <div className="mt-4 overflow-hidden rounded-xl border border-[#e1e9e6] bg-white">
          <div className="hidden grid-cols-[minmax(0,1.6fr)_100px_120px_170px] gap-4 border-b border-[#eef2f0] bg-[#fbfcfc] px-4 py-2.5 text-[10px] font-medium text-[#8a9a9a] md:grid">
            <span>样衣</span>
            <span>状态</span>
            <span>更新时间</span>
            <span className="text-right">操作</span>
          </div>

          {products === null ? (
            <div className="divide-y divide-[#f0f4f2]">
              {[0, 1, 2].map((index) => (
                <div className="flex animate-pulse items-center gap-3 px-4 py-4" key={index}>
                  <div className="h-11 w-11 rounded-lg bg-[#eef2f0]" />
                  <div className="h-3 w-40 rounded bg-[#eef2f0]" />
                </div>
              ))}
            </div>
          ) : visible.length === 0 ? (
            <div className="px-4 py-16 text-center">
              <p className="text-sm text-[#5b6b6b]">没有符合条件的样衣</p>
              <Link className="mt-3 inline-block text-xs font-medium text-[#0f6b5c]" href="/upload">
                上传第一件样衣
              </Link>
            </div>
          ) : (
            <div className="divide-y divide-[#f0f4f2]">
              {visible.map((product) => {
                const status = STATUS[product.status] ?? STATUS.draft;
                return (
                  <div
                    className="grid gap-3 px-4 py-3 transition hover:bg-[#fbfcfc] md:grid-cols-[minmax(0,1.6fr)_100px_120px_170px] md:items-center md:gap-4"
                    key={product.id}
                  >
                    <Link className="flex min-w-0 items-center gap-3" href={`/products/${product.id}`}>
                      <span className="flex h-11 w-11 shrink-0 items-center justify-center overflow-hidden rounded-lg border border-[#e1e9e6] bg-[#f7faf9]">
                        {product.image_url ? (
                          // eslint-disable-next-line @next/next/no-img-element
                          <img
                            alt={product.title}
                            className="h-full w-full object-cover"
                            src={
                              product.image_url.startsWith("http")
                                ? product.image_url
                                : `${API_BASE}${product.image_url}`
                            }
                          />
                        ) : (
                          <span className="text-[10px] text-[#9aa8a5]">无图</span>
                        )}
                      </span>
                      <span className="min-w-0">
                        <span className="block truncate text-sm font-medium">{product.title}</span>
                        <span className="mt-0.5 block truncate text-[10px] text-[#8a9a9a]">
                          {product.sku}
                        </span>
                      </span>
                    </Link>
                    <div>
                      <span className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] ${status.tone}`}>
                        {status.label}
                      </span>
                    </div>
                    <span className="text-[11px] text-[#8a9a9a]">{formatDate(product.created_at)}</span>
                    <div className="flex items-center gap-2 md:justify-end">
                      <Link
                        className="rounded-lg border border-[#d9e2e0] px-2.5 py-1.5 text-[11px] text-[#5b6b6b] hover:border-[#0f6b5c] hover:text-[#0f6b5c]"
                        href={`/products/${product.id}`}
                      >
                        {product.status === "draft"
                          ? "去识别"
                          : product.status === "recognized"
                            ? "去确认"
                            : "查看"}
                      </Link>
                      {product.status === "confirmed" ? (
                        <Link
                          className="rounded-lg bg-[#0f6b5c] px-2.5 py-1.5 text-[11px] font-medium text-white hover:bg-[#0c5a4d]"
                          href={`/products/${product.id}`}
                        >
                          继续流程
                        </Link>
                      ) : null}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </section>
    </main>
  );
}
