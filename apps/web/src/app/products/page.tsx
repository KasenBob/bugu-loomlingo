"use client";

/**
 * 样衣任务列表页（/products）
 *
 * 位置：工作台“查看全部”入口；管理所有样衣任务。
 * 输入：无路由参数；列表来自 /api/v1/products。
 * 输出：筛选/搜索后的列表，点击进入 /products/[id] 向导。
 * 依赖：lib/api.ts、SiteHeader、useMemo。
 * 阅读顺序：先看 reloadKey 驱动的加载 effect，再看 visible 的派生过滤，
 *           最后看空态/错误重试/列表三种渲染。
 *
 * 坑：筛选与搜索都用 useMemo 从 products 派生，不要为“过滤结果”再建一份 state，
 *     否则列表刷新后两份状态容易不同步。
 */

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { SiteHeader } from "@/components/site-header";
import {
  API_BASE,
  garmentLabel,
  listProducts,
  marketRegionLabel,
  type Product,
} from "@/lib/api";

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

/**
 * 样衣列表页：客户端拉取产品列表，支持搜索与状态筛选，并保留“新建”入口。
 * 列表数据是服务端状态，页面只做展示与筛选，不在本地缓存真值。
 */
export default function ProductsPage() {
  const { user, loading: authLoading } = useAuth();
  // 新建权限白名单：admin / labeler / user。
  // 旧写法 `user?.role !== "reviewer"` 在 user=null 时也会得到 true，
  // 导致未登录访客看到“新建样衣”（t65 P1-1）。
  const canCreate =
    user?.role === "admin" || user?.role === "labeler" || user?.role === "user";
  const [products, setProducts] = useState<Product[] | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    // 登录态还在恢复时不要发请求；未登录直接收敛为空列表，
    // 避免把内部样衣数据拉给访客或触发无意义的 401。
    // 未登录直接返回：下面有专门的登录提示分支负责渲染，
    // 不要在这里同步 setState（会触发 react-hooks/set-state-in-effect）。
    if (authLoading || !user) return;
    // reloadKey 是“手动重试”的触发器：点击重试时只 +1，effect 依赖变化后重新请求。
    // 这比在点击回调里直接发请求更好测，也避免请求逻辑散落两处。
    // active 防止登出/切换账号后，旧请求的响应覆盖新状态。
    let active = true;
    listProducts()
      .then((list) => {
        if (!active) return;
        setProducts(list);
        setError(null);
      })
      .catch((err: unknown) => {
        if (!active) return;
        setError(err instanceof Error ? err.message : "加载失败");
        setProducts([]);
      });
    return () => {
      active = false;
    };
  }, [reloadKey, authLoading, user]);

  // 列表展示 = 排序 + 状态筛选 + 关键字（标题/款号，忽略大小写）。
  // 全部在客户端完成：数据量小、交互即时；数据量大时应改为后端分页/搜索。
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

  // 每个筛选按钮上的数量基于全量 products，而不是当前过滤结果，
  // 这样用户切筛选前就能看到各状态有多少条。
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

  // 首帧还在校验 token：只显示骨架，不能马上当未登录渲染登录提示。
  if (authLoading) {
    return (
      <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
        <SiteHeader />
        <section className="mx-auto max-w-7xl px-5 py-7">
          <div className="h-8 w-32 animate-pulse rounded bg-[#e8efec]" />
          <div className="mt-5 h-28 animate-pulse rounded-xl border border-[#e1e9e6] bg-white" />
        </section>
      </main>
    );
  }

  // 未登录访客：隐藏筛选、统计、样衣列表与详情链接，只给出登录提示。
  if (!user) {
    return (
      <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
        <SiteHeader />
        <section className="mx-auto max-w-7xl px-5 py-16">
          <div className="mx-auto max-w-md rounded-xl border border-[#e1e9e6] bg-white px-6 py-12 text-center">
            <h1 className="text-xl font-semibold tracking-tight">样衣任务</h1>
            <p className="mt-2 text-sm text-[#5b6b6b]">
              请先登录后查看样衣任务列表。
            </p>
            <div className="mt-6 flex justify-center gap-3">
              <Link
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
                href="/login?next=%2Fproducts"
              >
                登录
              </Link>
              <Link
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                href="/register"
              >
                注册
              </Link>
            </div>
          </div>
        </section>
      </main>
    );
  }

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
          {canCreate ? (
            <Link
              className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
              href="/start"
            >
              新建样衣
            </Link>
          ) : null}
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

        {/* 错误与列表分开渲染：请求失败时保留重试入口，
                    而不是把整页替换成错误页，用户还能看到页面结构。 */}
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
          ) : error && (products?.length ?? 0) === 0 ? null : visible.length === 0 ? (
            <div className="px-4 py-16 text-center">
              {/* 区分“真的没有数据”和“筛选/搜索没命中”，避免空态让人误以为记录丢了。 */}
              {products?.length === 0 ? (
                <p className="text-sm text-[#5b6b6b]">
                  还没有样衣{canCreate ? "，点击右上角“新建样衣”上传第一件。" : "。"}
                </p>
              ) : (
                <>
                  <p className="text-sm text-[#5b6b6b]">没有符合当前筛选条件的样衣</p>
                  <button
                    className="mt-3 rounded-md border border-[#d9e2e0] px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                    onClick={() => {
                      setFilter("all");
                      setQuery("");
                    }}
                    type="button"
                  >
                    清除筛选
                  </button>
                </>
              )}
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
                          // 同首页：相对路径要补 API_BASE，绝对 URL 原样使用。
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
                        <span className="mt-0.5 flex items-center gap-1.5 text-[10px] text-[#8a9a9a]">
                          <span>{product.sku}</span>
                          <span className="rounded-full border border-[#d9c9a3] bg-[#fbf7ec] px-1.5 py-0.5 text-[9px] text-[#8a5a16]">
                            {garmentLabel(product.garment_type)}
                          </span>
                          <span className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-1.5 py-0.5 text-[9px] text-[#0f6b5c]">
                            市场 {marketRegionLabel(product.market_region)}
                          </span>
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
                      {/* 每行只保留一个主操作入口：旧版已确认行同时有“查看”和“继续流程”，
                          两者 href 完全相同，属于重复 CTA。 */}
                      <Link
                        className={
                          product.status === "confirmed"
                            ? "rounded-lg bg-[#0f6b5c] px-2.5 py-1.5 text-[11px] font-medium text-white hover:bg-[#0c5a4d]"
                            : "rounded-lg border border-[#d9e2e0] px-2.5 py-1.5 text-[11px] text-[#5b6b6b] hover:border-[#0f6b5c] hover:text-[#0f6b5c]"
                        }
                        href={`/products/${product.id}`}
                      >
                        {product.status === "draft"
                          ? "去识别"
                          : product.status === "recognized"
                            ? "去确认"
                            : product.status === "confirmed"
                              ? "继续流程"
                              : "查看"}
                      </Link>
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
