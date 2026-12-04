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

const PHASES: { key: Exclude<Phase, "idle" | "error">; label: string; hint: string }[] = [
  { key: "uploading", label: "上传图片", hint: "压缩并保存到素材目录" },
  { key: "creating", label: "创建任务", hint: "生成款号，写入 products" },
  { key: "recognizing", label: "结构化识别", hint: "抽取 8 个属性与置信度" },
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
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    return () => {
      if (preview) URL.revokeObjectURL(preview);
    };
  }, [preview]);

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
      setPhase("uploading");
      const uploaded = await uploadImage(file);

      setPhase("creating");
      const title = file.name.replace(/\.[^.]+$/, "") || "未命名样衣";
      const product = await createProduct({ title, image_url: uploaded.url });

      setPhase("recognizing");
      await recognizeProduct(product.id);

      router.push(`/products/${product.id}`);
    } catch (err) {
      setPhase("error");
      setError(err instanceof Error ? err.message : "上传失败，请重试。");
    }
  }

  const busy = ["uploading", "creating", "recognizing"].includes(phase);
  const activeIndex = PHASES.findIndex((item) => item.key === phase);

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />

      <section className="mx-auto max-w-6xl px-6 py-10">
        <div className="mb-6 flex items-center gap-2 text-xs text-[#5b6b6b]">
          <Link className="hover:text-[#0f6b5c]" href="/">
            工作台
          </Link>
          <span>/</span>
          <span className="text-[#1f2a2a]">上传样衣</span>
        </div>

        <div className="mb-8 flex flex-col gap-2">
          <p className="text-xs font-semibold tracking-[0.22em] text-[#0f6b5c]">
            STEP 01 · 输入
          </p>
          <h1 className="text-3xl font-bold tracking-tight">上传一件样衣</h1>
          <p className="max-w-2xl text-sm leading-7 text-[#5b6b6b]">
            拍一张平铺图，或上传工厂现有的商品图。系统会先识别 8 个结构化属性，
            再进入内容工厂。
          </p>
        </div>

        <div className="grid gap-5 lg:grid-cols-[1.35fr_0.85fr]">
          <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-lg font-semibold">样衣图片</h2>
              <span className="rounded-full border border-[#e1e9e6] px-3 py-1 text-[10px] text-[#5b6b6b]">
                JPG / PNG / WebP · ≤10MB
              </span>
            </div>

            {preview ? (
              <div className="relative overflow-hidden rounded-xl border border-[#e1e9e6] bg-[#f7faf9]">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  alt="样衣预览"
                  className="max-h-[440px] w-full object-contain"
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
                className={`flex min-h-[300px] cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed px-6 text-center transition ${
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
                <span className="flex h-12 w-12 items-center justify-center rounded-full bg-[#eaf4f0] text-xl text-[#0f6b5c]">
                  ↑
                </span>
                <span className="mt-4 text-sm font-semibold">
                  拖拽样衣图到这里
                </span>
                <span className="mt-1 text-xs text-[#5b6b6b]">
                  或点击选择文件
                </span>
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

            <div className="mt-5 flex flex-col gap-3 border-t border-[#eef2f0] pt-5 sm:flex-row sm:items-center sm:justify-between">
              <p className="text-xs text-[#5b6b6b]">
                {file ? `${file.name} · ${(file.size / 1024 / 1024).toFixed(2)}MB` : "还没有选择图片"}
              </p>
              <button
                className="rounded-xl bg-[#0f6b5c] px-5 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-[#0b5549] disabled:cursor-not-allowed disabled:bg-[#9fb8b1]"
                disabled={!file || busy}
                onClick={onSubmit}
                type="button"
              >
                {busy ? "处理中…" : "上传并识别"}
              </button>
            </div>

            {busy || phase === "error" ? (
              <ol className="mt-5 grid gap-2 rounded-xl bg-[#f7faf9] p-4 text-xs">
                {PHASES.map((item, index) => {
                  const done = activeIndex > index;
                  const active = activeIndex === index;
                  return (
                    <li
                      className={`flex items-center gap-3 ${
                        active ? "text-[#0f6b5c]" : done ? "text-[#5b6b6b]" : "text-[#9aa8a5]"
                      }`}
                      key={item.key}
                    >
                      <span
                        className={`flex h-5 w-5 items-center justify-center rounded-full border text-[10px] ${
                          done
                            ? "border-[#0f6b5c] bg-[#0f6b5c] text-white"
                            : active
                              ? "border-[#0f6b5c] bg-white text-[#0f6b5c]"
                              : "border-[#cfe0da] bg-white"
                        }`}
                      >
                        {done ? "✓" : index + 1}
                      </span>
                      <span className="font-medium">{item.label}</span>
                      <span className="text-[#9aa8a5]">{item.hint}</span>
                    </li>
                  );
                })}
              </ol>
            ) : null}
          </section>

          <aside className="space-y-5">
            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
              <h2 className="text-lg font-semibold">识别会输出什么</h2>
              <p className="mt-1 text-xs leading-6 text-[#5b6b6b]">
                不是一段描述，而是可编辑、可校验的结构化 JSON。
              </p>
              <div className="mt-4 grid grid-cols-2 gap-2">
                {ATTR_ORDER.map((key) => (
                  <div
                    className="rounded-lg border border-[#eef2f0] bg-[#f7faf9] px-3 py-2"
                    key={key}
                  >
                    <div className="text-[10px] text-[#5b6b6b]">
                      {ATTRIBUTE_LABELS[key]}
                    </div>
                    <div className="mt-0.5 text-xs font-medium text-[#1f2a2a]">
                      {key === "selling_points" ? "聚拢 / 不勒 / 透气" : "自动抽取"}
                    </div>
                  </div>
                ))}
              </div>
              <div className="mt-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-[11px] leading-5 text-[#9a6512]">
                当前识别为 Mock 数据，接口链路已通；下一步替换为真实多模态模型，
                低置信度属性会标黄并要求人工确认。
              </div>
            </section>

            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
              <h2 className="text-sm font-semibold">拍摄建议</h2>
              <ul className="mt-3 space-y-2 text-xs leading-6 text-[#5b6b6b]">
                <li>· 平铺或挂拍，正面完整露出杯型与肩带。</li>
                <li>· 浅色背景，避免花纹干扰工艺识别。</li>
                <li>· 有洗标/成分标时，加拍一张细节图。</li>
              </ul>
            </section>
          </aside>
        </div>
      </section>

      <footer className="border-t border-[#d9e2e0] py-8 text-center text-xs text-[#5b6b6b]">
        布谷织译 · 上传样衣 · 演示版
      </footer>
    </main>
  );
}
