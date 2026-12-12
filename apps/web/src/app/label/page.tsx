"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import { useAuth } from "@/components/auth-provider";
import {
  API_BASE,
  createProduct,
  deleteProduct,
  exportAnnotations,
  getAnnotationQueue,
  getAnnotationStats,
  uploadImage,
  type AnnotationQueueItem,
  type AnnotationStats,
} from "@/lib/api";

const FILTERS = [
  { key: "pending", label: "待标注" },
  { key: "submitted", label: "已提交" },
  { key: "reviewed", label: "已复核" },
  { key: "all", label: "全部" },
];

function statusOf(item: AnnotationQueueItem) {
  if (!item.annotation || item.annotation.status === "draft") {
    return { label: "待标注", className: "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]" };
  }
  if (item.annotation.status === "submitted") {
    return { label: "已提交", className: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]" };
  }
  if (item.annotation.status === "rejected") {
    return { label: "已驳回", className: "border-[#f0c9c0] bg-[#fdf0ed] text-[#a4452e]" };
  }
  return { label: "已复核", className: "border-[#cfe0da] bg-[#e8f1ee] text-[#0f6b5c]" };
}

function imageSrc(url: string | null) {
  if (!url) return null;
  return url.startsWith("http") ? url : `${API_BASE}${url}`;
}

export default function LabelPage() {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const { user, loading, canReview, isAdmin } = useAuth();
  const router = useRouter();
  const [items, setItems] = useState<AnnotationQueueItem[]>([]);
  const [stats, setStats] = useState<AnnotationStats | null>(null);
  const [filter, setFilter] = useState("pending");
  const [uploading, setUploading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [itemsLoading, setItemsLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!loading && user?.role === "user") {
      router.replace("/my");
    }
  }, [loading, user, router]);

  useEffect(() => {
    if (!user) return;
    let cancelled = false;
    Promise.all([getAnnotationQueue(filter), getAnnotationStats()])
      .then(([queue, nextStats]) => {
        if (cancelled) return;
        setItems(queue);
        setStats(nextStats);
        setError("");
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载标注队列失败");
      })
      .finally(() => {
        if (!cancelled) setItemsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [filter, user]);

  async function refresh(nextFilter?: string) {
    setItemsLoading(true);
    try {
      const [queue, nextStats] = await Promise.all([
        getAnnotationQueue(nextFilter ?? filter),
        getAnnotationStats(),
      ]);
      setItems(queue);
      setStats(nextStats);
      setError("");
    } finally {
      setItemsLoading(false);
    }
  }

  async function handleFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    setUploading(true);
    setError("");
    try {
      for (const file of Array.from(files)) {
        const uploaded = await uploadImage(file);
        await createProduct({
          title: file.name.replace(/\.[^.]+$/, "").slice(0, 80) || "未命名样衣",
          image_url: uploaded.url,
        });
      }
      setFilter("pending");
      await refresh("pending");
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setUploading(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  }

  async function handleDelete(item: AnnotationQueueItem) {
    const label = item.product.title || item.product.sku;
    if (
      !window.confirm(
        `确定删除「${label}」？\n\n图片、标注和生成记录会一起删除，且不可恢复。`,
      )
    ) {
      return;
    }
    setDeletingId(item.product.id);
    setError("");
    try {
      await deleteProduct(item.product.id);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setDeletingId(null);
    }
  }

  async function handleExport() {
    setExporting(true);
    setError("");
    try {
      const blob = await exportAnnotations();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "bugu-annotations.jsonl";
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "导出失败");
    } finally {
      setExporting(false);
    }
  }

  if (loading) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">加载中…</div>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <h1 className="text-xl font-bold">请先登录</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">
            标注和复核都需要账号；请用老师分配的账号登录。
          </p>
          <Link className="mt-6 inline-block text-sm text-[#0f6b5c] hover:underline" href="/login">
            去登录 →
          </Link>
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-10">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">标注工作台</h1>
            <p className="mt-1 text-xs text-[#8a9a9a]">上传样衣，完成 8 属性标注与复核。</p>
          </div>
          {canReview ? (
            <button
              className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c] disabled:opacity-60"
              disabled={exporting}
              onClick={() => void handleExport()}
              type="button"
            >
              {exporting ? "导出中…" : "导出 JSONL"}
            </button>
          ) : null}
        </div>

        <section className="mt-6 grid gap-3 sm:grid-cols-4">
          {[
            ["总计", stats?.total ?? 0, "件样衣"],
            ["待标注", stats?.pending ?? 0, "含草稿"],
            ["已提交", stats?.submitted ?? 0, "待复核"],
            ["已复核", stats?.reviewed ?? 0, "可用于评测"],
          ].map(([label, value, note]) => (
            <div className="rounded-xl border border-[#e1e9e6] bg-white p-4" key={String(label)}>
              <div className="text-[10px] tracking-wide text-[#5b6b6b]">{label}</div>
              <div className="mt-1 text-2xl font-bold tabular-nums text-[#0f6b5c]">{value}</div>
              <div className="mt-1 text-[10px] text-[#9aa8a5]">{note}</div>
            </div>
          ))}
        </section>

        <section className="mt-5 rounded-xl border border-dashed border-[#bcd4cc] bg-white p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold">上传样衣</h2>
              <p className="mt-0.5 text-[11px] text-[#8a9a9a]">JPG / PNG / WebP，单张 ≤10MB。</p>
            </div>
            <button
              className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white disabled:cursor-not-allowed disabled:opacity-50"
              disabled={uploading}
              onClick={() => inputRef.current?.click()}
              type="button"
            >
              {uploading ? "上传中..." : "选择图片"}
            </button>
            <input
              accept="image/jpeg,image/png,image/webp"
              className="hidden"
              multiple
              onChange={(event) => void handleFiles(event.target.files)}
              ref={inputRef}
              type="file"
            />
          </div>
        </section>

        {error ? (
          <div className="mt-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-4 py-3 text-xs text-[#9a6512]">
            {error}
          </div>
        ) : null}

        <div className="mt-6 flex flex-wrap gap-2">
          {(isAdmin
            ? FILTERS
            : canReview
              ? [
                  { key: "pending", label: "待复核" },
                  { key: "reviewed", label: "已复核" },
                  { key: "all", label: "全部" },
                ]
              : FILTERS
          ).map((item) => (
            <button
              className={`rounded-full border px-4 py-1.5 text-xs font-medium ${
                filter === item.key
                  ? "border-[#0f6b5c] bg-[#0f6b5c] text-white"
                  : "border-[#d9e2e0] bg-white text-[#5b6b6b]"
              }`}
              key={item.key}
              onClick={() => {
                if (filter === item.key) return;
                setFilter(item.key);
                setItemsLoading(true);
              }}
              type="button"
            >
              {item.label}
            </button>
          ))}
        </div>

        {itemsLoading ? (
          <div className="mt-10 rounded-2xl border border-[#e1e9e6] bg-white py-16 text-center">
            <div className="text-sm font-medium">加载中…</div>
            <p className="mt-2 text-xs text-[#9aa8a5]">正在读取当前筛选下的标注任务。</p>
          </div>
        ) : items.length === 0 ? (
          <div className="mt-10 rounded-2xl border border-[#e1e9e6] bg-white py-16 text-center">
            <div className="text-sm font-medium">当前没有任务</div>
            <p className="mt-2 text-xs text-[#9aa8a5]">先上传样衣图，或切换到其他筛选。</p>
          </div>
        ) : (
          <div className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {items.map((item) => {
              const status = statusOf(item);
              const src = imageSrc(item.product.image_url);
              return (
                <div
                  className="group relative overflow-hidden rounded-2xl border border-[#e1e9e6] bg-white transition hover:-translate-y-0.5 hover:border-[#bcd4cc]"
                  key={item.product.id}
                >
                  <Link className="block" href={`/label/${item.product.id}`}>
                    <div className="relative aspect-[4/3] bg-[#f7faf9]">
                      {src ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img alt={item.product.title} className="h-full w-full object-cover" src={src} />
                      ) : (
                        <div className="flex h-full items-center justify-center text-xs text-[#9aa8a5]">
                          暂无图片
                        </div>
                      )}
                      <span className={`absolute left-3 top-3 rounded-full border px-2.5 py-1 text-[10px] font-medium ${status.className}`}>
                        {status.label}
                      </span>
                    </div>
                    <div className="p-4">
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <h3 className="line-clamp-1 text-sm font-semibold">{item.product.title}</h3>
                          <p className="mt-1 font-mono text-[10px] text-[#9aa8a5]">{item.product.sku}</p>
                        </div>
                        <span className="text-xs font-semibold tabular-nums text-[#0f6b5c]">
                          {item.progress}/8
                        </span>
                      </div>
                      <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-[#eef3f1]">
                        <div
                          className="h-full rounded-full bg-[#0f6b5c]"
                          style={{ width: `${(item.progress / 8) * 100}%` }}
                        />
                      </div>
                    </div>
                  </Link>
                  {isAdmin ? (
                    <button
                      className="absolute right-3 top-3 z-10 rounded-md border border-[#f0c9c0] bg-white/95 px-2.5 py-1 text-[10px] font-medium text-[#a4452e] shadow-sm hover:bg-[#fdf0ed] disabled:opacity-60"
                      disabled={deletingId === item.product.id}
                      onClick={() => void handleDelete(item)}
                      title="仅管理员可删除"
                      type="button"
                    >
                      {deletingId === item.product.id ? "删除中…" : "删除"}
                    </button>
                  ) : null}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </main>
  );
}
