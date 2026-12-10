"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChangeEvent, DragEvent, useEffect, useRef, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import {
  ATTRIBUTE_LABELS,
  createProduct,
  recognizeProduct,
  uploadImage,
} from "@/lib/api";

type Phase = "idle" | "uploading" | "creating" | "recognizing" | "error";

const PHASES: { key: Exclude<Phase, "idle" | "error">; label: string }[] = [
  { key: "uploading", label: "上传图片" },
  { key: "creating", label: "创建任务" },
  { key: "recognizing", label: "识别属性" },
];

const ATTR_ORDER = [
  "category",
  "cup",
  "strap",
  "lace",
  "fabric",
  "craft",
  "style",
  "selling_points",
];

export default function UploadPage() {
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    return () => {
      if (preview) URL.revokeObjectURL(preview);
    };
  }, [preview]);

  useEffect(() => {
    if (phase !== "recognizing") return;
    const timer = window.setInterval(() => {
      setProgress((value) => Math.min(94, value + 2));
    }, 450);
    return () => window.clearInterval(timer);
  }, [phase]);

  function selectFile(next: File | null) {
    if (!next) return;
    if (!["image/jpeg", "image/png", "image/webp"].includes(next.type)) {
      setError("只支持 JPG / PNG / WebP。");
      return;
    }
    if (next.size > 10 * 1024 * 1024) {
      setError("图片不能超过 10MB。");
      return;
    }
    setError(null);
    setPhase("idle");
    setProgress(0);
    setFile(next);
    setPreview(URL.createObjectURL(next));
  }

  function onFileChange(event: ChangeEvent<HTMLInputElement>) {
    selectFile(event.target.files?.[0] ?? null);
  }

  function onDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setDragging(false);
    selectFile(event.dataTransfer.files?.[0] ?? null);
  }

  async function onSubmit() {
    if (!file || ["uploading", "creating", "recognizing"].includes(phase)) return;

    try {
      setError(null);
      setProgress(6);
      setPhase("uploading");
      const uploaded = await uploadImage(file);

      setProgress(34);
      setPhase("creating");
      const title = file.name.replace(/\.[^.]+$/, "") || "未命名样衣";
      const product = await createProduct({ title, image_url: uploaded.url });

      setProgress(68);
      setPhase("recognizing");
      await recognizeProduct(product.id);
      setProgress(100);

      await new Promise((resolve) => window.setTimeout(resolve, 320));
      router.push(`/products/${product.id}`);
    } catch (err) {
      setPhase("error");
      setError(err instanceof Error ? err.message : "上传失败，请重试。");
    }
  }

  const busy = ["uploading", "creating", "recognizing"].includes(phase);
  const activeIndex = PHASES.findIndex((item) => item.key === phase);

  return (
    <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
      <SiteHeader />

      <section className="mx-auto max-w-5xl px-5 py-7">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">新建样衣</h1>
            <p className="mt-1 text-xs text-[#8a9a9a]">上传后自动识别 8 个属性。</p>
          </div>
          <Link className="text-xs text-[#5b6b6b] hover:text-[#0f6b5c]" href="/products">
            返回任务列表
          </Link>
        </div>

        <div className="mt-5 grid gap-4 lg:grid-cols-[1.1fr_0.9fr]">
          <section className="rounded-xl border border-[#e1e9e6] bg-white p-5">
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-sm font-semibold">样衣图片</h2>
              <span className="text-[10px] text-[#8a9a9a]">JPG / PNG / WebP · ≤10MB</span>
            </div>

            {preview ? (
              <div className="relative overflow-hidden rounded-lg border border-[#e1e9e6] bg-[#f7faf9]">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  alt="样衣预览"
                  className="max-h-[420px] w-full object-contain"
                  src={preview}
                />
                <button
                  className="absolute right-3 top-3 rounded-lg border border-[#e1e9e6] bg-white/90 px-3 py-1.5 text-xs text-[#5b6b6b] hover:text-[#0f6b5c]"
                  onClick={() => {
                    setFile(null);
                    setPreview(null);
                    setPhase("idle");
                    if (inputRef.current) inputRef.current.value = "";
                  }}
                  type="button"
                >
                  换一张
                </button>
              </div>
            ) : (
              <label
                className={`flex min-h-[320px] cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed px-6 text-center transition ${
                  dragging
                    ? "border-[#0f6b5c] bg-[#eaf4f0]"
                    : "border-[#cfe0da] bg-[#f7faf9] hover:border-[#0f6b5c]"
                }`}
                onDragEnter={(event) => {
                  event.preventDefault();
                  setDragging(true);
                }}
                onDragLeave={() => setDragging(false)}
                onDragOver={(event) => event.preventDefault()}
                onDrop={onDrop}
              >
                <span className="flex h-11 w-11 items-center justify-center rounded-full bg-[#eaf4f0] text-lg text-[#0f6b5c]">
                  ↑
                </span>
                <span className="mt-3 text-sm font-medium">拖拽样衣图到这里</span>
                <span className="mt-1 text-xs text-[#8a9a9a]">或点击选择文件</span>
                <input
                  ref={inputRef}
                  accept="image/jpeg,image/png,image/webp"
                  className="hidden"
                  onChange={onFileChange}
                  type="file"
                />
              </label>
            )}

            {error ? (
              <p className="mt-3 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
                {error}
              </p>
            ) : null}

            <div className="mt-4 flex flex-col gap-3 border-t border-[#eef2f0] pt-4 sm:flex-row sm:items-center sm:justify-between">
              <p className="truncate text-[11px] text-[#8a9a9a]">
                {file ? `${file.name} · ${(file.size / 1024 / 1024).toFixed(2)}MB` : "未选择图片"}
              </p>
              <button
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:bg-[#9fb8b1]"
                disabled={!file || busy}
                onClick={onSubmit}
                type="button"
              >
                {busy ? "处理中…" : "上传并识别"}
              </button>
            </div>

            {busy || phase === "error" ? (
              <div className="mt-4 rounded-lg bg-[#f7faf9] p-3">
                <div className="flex items-center justify-between text-[10px] text-[#5b6b6b]">
                  <span>
                    {phase === "error"
                      ? "识别中断"
                      : phase === "recognizing"
                        ? "正在识别 8 个属性"
                        : "正在准备样衣"}
                  </span>
                  <span className="font-semibold text-[#0f6b5c]">{progress}%</span>
                </div>
                <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-[#e1e9e6]">
                  <div
                    className="h-full rounded-full bg-[#0f6b5c] transition-[width] duration-500"
                    style={{ width: `${progress}%` }}
                  />
                </div>
                <ol className="mt-3 grid gap-2 text-xs">
                {PHASES.map((item, index) => {
                  const done = activeIndex > index;
                  const active = activeIndex === index;
                  return (
                    <li
                      className={`flex items-center gap-2 ${
                        active ? "text-[#0f6b5c]" : done ? "text-[#5b6b6b]" : "text-[#9aa8a5]"
                      }`}
                      key={item.key}
                    >
                      <span
                        className={`flex h-4 w-4 items-center justify-center rounded-full border text-[9px] ${
                          done
                            ? "border-[#0f6b5c] bg-[#0f6b5c] text-white"
                            : active
                              ? "border-[#0f6b5c] bg-white text-[#0f6b5c]"
                              : "border-[#cfe0da] bg-white"
                        }`}
                      >
                        {done ? "✓" : index + 1}
                      </span>
                      {item.label}
                    </li>
                  );
                })}
                </ol>
              </div>
            ) : null}
          </section>

          <aside className="space-y-4">
            <section className="rounded-xl border border-[#e1e9e6] bg-white p-4">
              <h2 className="text-sm font-semibold">识别字段</h2>
              <div className="mt-3 grid grid-cols-2 gap-2">
                {ATTR_ORDER.map((key) => (
                  <div
                    className="rounded-lg border border-[#eef2f0] bg-[#fbfcfc] px-2.5 py-2 text-[11px] text-[#5b6b6b]"
                    key={key}
                  >
                    {ATTRIBUTE_LABELS[key]}
                  </div>
                ))}
              </div>
              <p className="mt-3 text-[10px] leading-5 text-[#8a9a9a]">
                低置信度字段会标黄，可在结果页人工修正。
              </p>
            </section>

            <section className="rounded-xl border border-[#e1e9e6] bg-white p-4">
              <h2 className="text-sm font-semibold">拍摄要求</h2>
              <ul className="mt-2 space-y-1.5 text-[11px] leading-5 text-[#5b6b6b]">
                <li>平铺或挂拍，正面完整露出杯型与肩带。</li>
                <li>浅色背景，避免花纹干扰工艺识别。</li>
                <li>有洗标或成分标时，加拍一张细节图。</li>
              </ul>
            </section>
          </aside>
        </div>
      </section>
    </main>
  );
}
