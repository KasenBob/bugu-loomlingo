"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import { useAuth } from "@/components/auth-provider";
import {
  API_BASE,
  deleteProduct,
  getAnnotation,
  getAnnotationFields,
  reviewAnnotation,
  saveAnnotation,
  submitAnnotation,
  type AnnotationField,
  type AnnotationRecord,
  type Product,
} from "@/lib/api";

function imageSrc(url: string | null) {
  if (!url) return null;
  return url.startsWith("http") ? url : `${API_BASE}${url}`;
}

function splitPoints(value: string | undefined) {
  return value ? value.split(" / ").filter(Boolean) : [];
}

function LabelDetailView() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const productId = params.id;
  const { user, loading: authLoading, canReview, isAdmin } = useAuth();
  const [product, setProduct] = useState<Product | null>(null);
  const [annotation, setAnnotation] = useState<AnnotationRecord | null>(null);
  const [fields, setFields] = useState<AnnotationField[]>([]);
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState("");
  const [reviewNote, setReviewNote] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  useEffect(() => {
    if (!authLoading && user?.role === "user") {
      router.replace("/my");
    }
  }, [authLoading, user, router]);

  useEffect(() => {
    let cancelled = false;
    Promise.all([getAnnotation(productId), getAnnotationFields()])
      .then(([detail, fieldData]) => {
        if (cancelled) return;
        setProduct(detail.product);
        setAnnotation(detail.annotation);
        setLabels(detail.annotation?.labels ?? {});
        setNotes(detail.annotation?.notes ?? "");
        setFields(fieldData.fields);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载标注任务失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [productId]);

  const progress = fields.filter((field) => labels[field.key]?.trim()).length;
  const status = annotation?.status ?? "draft";

  function setField(key: string, value: string) {
    setLabels((current) => ({ ...current, [key]: value }));
    setMessage("");
  }

  function togglePoint(point: string) {
    const current = splitPoints(labels.selling_points);
    const next = current.includes(point)
      ? current.filter((item) => item !== point)
      : [...current, point];
    setField("selling_points", next.join(" / "));
  }


  async function handleSave() {
    setSaving(true);
    setError("");
    try {
      const saved = await saveAnnotation(productId, { labels, notes });
      setAnnotation(saved);
      setMessage("草稿已保存");
    } catch (err) {
      setMessage("");
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  async function handleSubmit() {
    if (submitting) return;
    setSubmitting(true);
    setSaving(true);
    setError("");
    try {
      const saved = await submitAnnotation(productId, { labels, notes });
      setAnnotation(saved);
      setMessage("已提交，等待复核");
    } catch (err) {
      setMessage("");
      setError(err instanceof Error ? err.message : "提交失败");
    } finally {
      setSubmitting(false);
      setSaving(false);
    }
  }

  async function handleReview(decision: "reviewed" | "rejected") {
    setSaving(true);
    setError("");
    try {
      const saved = await reviewAnnotation(productId, {
        decision,
        note: reviewNote || undefined,
      });
      setAnnotation(saved);
      setMessage(decision === "reviewed" ? "复核通过，可用于评测" : "已驳回，标注员可修改后重新提交");
    } catch (err) {
      setMessage("");
      setError(err instanceof Error ? err.message : "复核失败");
    } finally {
      setSaving(false);
    }
  }

  if (loading || authLoading) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20 text-sm text-[#5b6b6b]">加载中...</div>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <h1 className="text-xl font-bold">请先登录</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">请用老师分配的账号登录后再标注或复核。</p>
          <Link className="mt-6 inline-block text-sm text-[#0f6b5c] hover:underline" href="/login">
            去登录 →
          </Link>
        </div>
      </main>
    );
  }

  if (!product) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20 text-sm text-[#9a6512]">
          {error || "找不到这件样衣"}
        </div>
      </main>
    );
  }

  const src = imageSrc(product.image_url);
  const editable =
    status !== "submitted" &&
    status !== "reviewed" &&
    (user.role !== "reviewer" || isAdmin) &&
    (annotation?.labeler_id == null || annotation.labeler_id === user.id || isAdmin);
  const canReviewThis =
    canReview &&
    status === "submitted" &&
    annotation?.labeler_id !== user.id;

  async function handleDelete() {
    const current = product;
    if (!current) return;
    if (
      !window.confirm(
        `确定删除「${current.title}」？\n\n图片、标注和生成记录会一起删除，且不可恢复。`,
      )
    ) {
      return;
    }
    setDeleting(true);
    setError("");
    try {
      await deleteProduct(current.id);
      router.push("/label");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
      setDeleting(false);
    }
  }

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2 text-[10px] tracking-wide text-[#5b6b6b]">
              <Link className="hover:text-[#0f6b5c]" href="/label">
                标注工作台
              </Link>
              <span>/</span>
              <span>{product.sku}</span>
            </div>
            <h1 className="mt-2 text-2xl font-bold tracking-tight">{product.title}</h1>
          </div>
          <div className="flex items-center gap-2">
            {isAdmin ? (
              <button
                className="rounded-lg border border-[#f0c9c0] bg-white px-3 py-1.5 text-[11px] font-medium text-[#a4452e] hover:bg-[#fdf0ed] disabled:opacity-60"
                disabled={deleting}
                onClick={() => void handleDelete()}
                type="button"
              >
                {deleting ? "删除中…" : "删除样衣"}
              </button>
            ) : null}
            <span className="rounded-full border border-[#d9e2e0] bg-white px-3 py-1 text-[10px] text-[#5b6b6b]">
              进度 {progress}/8
            </span>
            <span
              className={`rounded-full border px-3 py-1 text-[10px] font-medium ${
                status === "reviewed"
                  ? "border-[#cfe0da] bg-[#e8f1ee] text-[#0f6b5c]"
                  : status === "submitted"
                    ? "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]"
                    : status === "rejected"
                      ? "border-[#f0c9c0] bg-[#fdf0ed] text-[#a4452e]"
                      : "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]"
              }`}
            >
              {status === "reviewed"
                ? "已复核"
                : status === "submitted"
                  ? "已提交"
                  : status === "rejected"
                    ? "已驳回"
                    : "待标注"}
            </span>
          </div>
        </div>

        {error ? (
          <div className="mt-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-4 py-3 text-xs text-[#9a6512]">
            {error}
          </div>
        ) : null}
        {message ? (
          <div className="mt-4 rounded-lg border border-[#cfe0da] bg-[#eaf4f0] px-4 py-3 text-xs text-[#0f6b5c]">
            {message}
          </div>
        ) : null}

        <div className="mt-6 grid gap-6 lg:grid-cols-[0.8fr_1.2fr]">
          <section className="lg:sticky lg:top-6 lg:self-start">
            <div className="overflow-hidden rounded-2xl border border-[#e1e9e6] bg-white">
              <div className="aspect-[3/4] bg-[#f7faf9]">
                {src ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img alt={product.title} className="h-full w-full object-contain" src={src} />
                ) : (
                  <div className="flex h-full items-center justify-center text-xs text-[#9aa8a5]">
                    暂无图片
                  </div>
                )}
              </div>
              <div className="border-t border-[#e1e9e6] p-4 text-xs text-[#5b6b6b]">
                <div className="flex justify-between gap-3">
                  <span>款号</span>
                  <span className="font-mono text-[#1f2a2a]">{product.sku}</span>
                </div>
                <div className="mt-2 flex justify-between gap-3">
                  <span>状态</span>
                  <span>
                    {status === "reviewed"
                      ? "已复核"
                      : status === "submitted"
                        ? "已提交"
                        : status === "rejected"
                          ? "已驳回"
                          : "草稿"}
                  </span>
                </div>
              </div>
            </div>

            <div className="mt-4 rounded-xl border border-[#e1e9e6] bg-white p-4">
              <h2 className="text-xs font-semibold">标注规范</h2>
              <ul className="mt-2 space-y-1.5 text-[11px] leading-5 text-[#5b6b6b]">
                <li>· 以图片可见为准，不凭想象补属性。</li>
                <li>· 看不清的选“其他”，并在备注写原因。</li>
                <li>· 卖点可多选，用“/”分隔。</li>
                <li>· 提交前 8 项必须全部填写。</li>
              </ul>
            </div>
          </section>

          <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold">8 属性标注</h2>
                <p className="mt-1 text-[11px] text-[#5b6b6b]">
                  选择最接近的允许值；不确定时选“其他”并备注。
                </p>
              </div>
              <span className="rounded-md border border-[#d9e2e0] bg-[#f7faf9] px-2.5 py-1 text-xs text-[#5b6b6b]">
                {user.display_name}
                {annotation?.labeler_id === user.id ? " · 本人" : ""}
              </span>
            </div>

            <div className="mt-5 grid gap-4 sm:grid-cols-2">
              {fields.map((field) => (
                <div key={field.key}>
                  <label className="text-[10px] font-medium tracking-wide text-[#5b6b6b]">
                    {field.label}
                  </label>
                  {field.key === "selling_points" ? (
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {field.options.map((option) => {
                        const active = splitPoints(labels.selling_points).includes(option);
                        return (
                          <button
                            className={`rounded-md border px-2.5 py-1.5 text-xs ${
                              active
                                ? "border-[#0f6b5c] bg-[#eaf4f0] text-[#0f6b5c]"
                                : "border-[#d9e2e0] bg-white text-[#5b6b6b]"
                            }`}
                            disabled={!editable}
                            key={option}
                            onClick={() => togglePoint(option)}
                            type="button"
                          >
                            {option}
                          </button>
                        );
                      })}
                    </div>
                  ) : (
                    <select
                      className="mt-1.5 w-full rounded-md border border-[#d9e2e0] bg-white px-3 py-2 text-xs outline-none focus:border-[#0f6b5c] disabled:bg-[#f7faf9] disabled:text-[#8a9a9a]"
                      disabled={!editable}
                      onChange={(event) => setField(field.key, event.target.value)}
                      value={labels[field.key] ?? ""}
                    >
                      <option value="">请选择</option>
                      {field.options.map((option) => (
                        <option key={option} value={option}>
                          {option}
                        </option>
                      ))}
                    </select>
                  )}
                </div>
              ))}
            </div>

            <div className="mt-5">
              <label className="text-[10px] font-medium tracking-wide text-[#5b6b6b]">
                备注（可选）
              </label>
              <textarea
                className="mt-1.5 w-full rounded-md border border-[#d9e2e0] px-3 py-2 text-xs outline-none focus:border-[#0f6b5c] disabled:bg-[#f7faf9]"
                disabled={!editable}
                onChange={(event) => setNotes(event.target.value)}
                placeholder="例如：肩带扣看不清，按可拆卸处理；图片来自 2026 秋季样衣。"
                rows={3}
                value={notes}
              />
            </div>

            {editable ? (
              <div className="mt-6 flex flex-wrap items-center gap-3 border-t border-[#e1e9e6] pt-5">
                <button
                  className="rounded-lg border border-[#d9e2e0] bg-white px-5 py-2.5 text-sm font-medium text-[#0f6b5c] disabled:opacity-50"
                  disabled={saving}
                  onClick={() => void handleSave()}
                  type="button"
                >
                  {saving ? "保存中..." : "保存草稿"}
                </button>
                <button
                  className="rounded-lg bg-[#0f6b5c] px-5 py-2.5 text-sm font-medium text-white disabled:cursor-not-allowed disabled:opacity-50"
                  disabled={saving || submitting || progress < 8}
                  onClick={() => void handleSubmit()}
                  type="button"
                >
                  {submitting ? "提交中…" : "提交标注"}
                </button>
                <span className="text-[11px] text-[#9aa8a5]">
                  {progress < 8 ? `还差 ${8 - progress} 项` : "8 项已齐"}
                </span>
              </div>
            ) : !canReviewThis ? (
              <div className="mt-6 border-t border-[#e1e9e6] pt-5 text-xs text-[#5b6b6b]">
                {status === "submitted"
                  ? "已提交，等待复核；复核前不能再改。"
                  : status === "reviewed"
                    ? "已复核，标注已锁定。"
                    : "当前账号没有编辑权限。"}
              </div>
            ) : null}

            {canReviewThis ? (
              <div className="mt-5 rounded-xl border border-[#cfe0da] bg-[#f7faf9] p-4">
                <h3 className="text-xs font-semibold">复核</h3>
                <p className="mt-1 text-[11px] text-[#5b6b6b]">
                  复核通过后，这条标注才进入评测/训练数据集。驳回必须写原因。
                </p>
                <textarea
                  className="mt-3 w-full rounded-md border border-[#d9e2e0] px-3 py-2 text-xs outline-none focus:border-[#0f6b5c]"
                  onChange={(event) => setReviewNote(event.target.value)}
                  placeholder="复核意见（驳回时必填）"
                  rows={2}
                  value={reviewNote}
                />
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <button
                    className="rounded-lg border border-[#0f6b5c] px-4 py-1.5 text-xs font-medium text-[#0f6b5c] disabled:opacity-50"
                    disabled={saving}
                    onClick={() => void handleReview("reviewed")}
                    type="button"
                  >
                    复核通过
                  </button>
                  <button
                    className="rounded-lg border border-[#d9a08e] px-4 py-1.5 text-xs font-medium text-[#a4452e] disabled:opacity-50"
                    disabled={saving || !reviewNote.trim()}
                    onClick={() => void handleReview("rejected")}
                    type="button"
                  >
                    驳回
                  </button>
                </div>
              </div>
            ) : null}

            {annotation?.review_note ? (
              <div className="mt-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-[11px] text-[#9a6512]">
                复核意见：{annotation.review_note}
              </div>
            ) : null}

            <div className="mt-6">
              <Link className="text-xs text-[#0f6b5c] hover:underline" href="/label">
                ← 返回标注队列
              </Link>
            </div>
          </section>
        </div>
      </div>
    </main>
  );
}


function LabelFallback() {
  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载标注任务…
      </div>
    </main>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<LabelFallback />}>
      <LabelDetailView />
    </Suspense>
  );
}
