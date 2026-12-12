"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChangeEvent, DragEvent, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { SiteHeader } from "@/components/site-header";
import {
  ATTRIBUTE_LABELS,
  createProduct,
  recognizeProduct,
  uploadImage,
  uploadProductImage,
} from "@/lib/api";

type Phase = "idle" | "uploading" | "creating" | "recognizing" | "error";
type PickedImage = { file: File; url: string };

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
  const { user } = useAuth();
  const [images, setImages] = useState<PickedImage[]>([]);
  const imagesRef = useRef<PickedImage[]>([]);
  const [phase, setPhase] = useState<Phase>("idle");
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    imagesRef.current = images;
  }, [images]);

  useEffect(() => {
    return () => {
      imagesRef.current.forEach((item) => URL.revokeObjectURL(item.url));
    };
  }, []);

  useEffect(() => {
    if (phase !== "recognizing") return;
    const timer = window.setInterval(() => {
      setProgress((value) => Math.min(94, value + 2));
    }, 450);
    return () => window.clearInterval(timer);
  }, [phase]);

  function selectFiles(next: FileList | File[] | null) {
    if (!next) return;
    const incoming = Array.from(next);
    if (incoming.length === 0) return;

    if (images.length + incoming.length > 5) {
      setError("最多上传 5 张：1 张主图 + 最多 4 张细节图。");
      return;
    }

    for (const item of incoming) {
      if (!["image/jpeg", "image/png", "image/webp"].includes(item.type)) {
        setError("只支持 JPG / PNG / WebP。");
        return;
      }
      if (item.size > 10 * 1024 * 1024) {
        setError("单张图片不能超过 10MB。");
        return;
      }
    }

    setError(null);
    setPhase("idle");
    setProgress(0);
    setImages((current) => [
      ...current,
      ...incoming.map((item) => ({
        file: item,
        url: URL.createObjectURL(item),
      })),
    ]);
  }

  function onFileChange(event: ChangeEvent<HTMLInputElement>) {
    selectFiles(event.target.files);
    event.target.value = "";
  }

  function onDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setDragging(false);
    selectFiles(event.dataTransfer.files);
  }

  function removeImage(index: number) {
    setImages((current) => {
      const target = current[index];
      if (target) URL.revokeObjectURL(target.url);
      return current.filter((_, currentIndex) => currentIndex !== index);
    });
    setPhase("idle");
    setProgress(0);
  }

  async function onSubmit() {
    if (images.length === 0 || ["uploading", "creating", "recognizing"].includes(phase)) {
      return;
    }

    const [main, ...details] = images;
    let createdProductId: string | null = null;

    try {
      setError(null);
      setProgress(6);
      setPhase("uploading");
      const uploaded = await uploadImage(main.file);

      setProgress(30);
      setPhase("creating");
      const title = main.file.name.replace(/\.[^.]+$/, "") || "未命名样衣";
      const product = await createProduct({ title, image_url: uploaded.url });
      createdProductId = product.id;

      if (details.length > 0) {
        setProgress(50);
        for (const detail of details) {
          await uploadProductImage(product.id, detail.file);
        }
      }

      setProgress(68);
      setPhase("recognizing");
      await recognizeProduct(product.id);
      setProgress(100);

      await new Promise((resolve) => window.setTimeout(resolve, 320));
      router.push(
        user?.role === "user" ? `/my/${product.id}` : `/products/${product.id}`,
      );
    } catch (err) {
      if (createdProductId) {
        router.push(`/products/${createdProductId}`);
        return;
      }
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

            {images.length > 0 ? (
              <div className="space-y-3">
                <div className="relative overflow-hidden rounded-lg border border-[#e1e9e6] bg-[#f7faf9]">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    alt="样衣主图预览"
                    className="max-h-[420px] w-full object-contain"
                    src={images[0].url}
                  />
                  <span className="absolute left-3 top-3 rounded-full bg-[#0f6b5c] px-2.5 py-1 text-[10px] font-medium text-white">
                    主图 · 用于识别
                  </span>
                  <button
                    className="absolute right-3 top-3 rounded-lg border border-[#e1e9e6] bg-white/90 px-3 py-1.5 text-xs text-[#5b6b6b] hover:text-[#0f6b5c]"
                    onClick={() => removeImage(0)}
                    type="button"
                  >
                    移除
                  </button>
                </div>

                {images.length > 1 ? (
                  <div className="grid grid-cols-3 gap-2">
                    {images.slice(1).map((item, index) => (
                      <div
                        className="relative overflow-hidden rounded-lg border border-[#e1e9e6] bg-[#f7faf9]"
                        key={item.url}
                      >
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          alt={`细节图 ${index + 1}`}
                          className="h-24 w-full object-cover"
                          src={item.url}
                        />
                        <button
                          className="absolute right-1.5 top-1.5 flex h-5 w-5 items-center justify-center rounded-full bg-white/90 text-[11px] text-[#9a6512]"
                          onClick={() => removeImage(index + 1)}
                          type="button"
                        >
                          ×
                        </button>
                      </div>
                    ))}
                  </div>
                ) : null}

                {images.length < 5 ? (
                  <label className="flex cursor-pointer items-center justify-between rounded-lg border border-dashed border-[#cfe0da] bg-[#f7faf9] px-4 py-3 text-xs text-[#5b6b6b] hover:border-[#0f6b5c]">
                    <span>+ 添加细节图 / 场景图</span>
                    <span className="text-[10px] text-[#8a9a9a]">
                      还可添加 {5 - images.length} 张
                    </span>
                    <input
                      accept="image/jpeg,image/png,image/webp"
                      className="hidden"
                      multiple
                      onChange={onFileChange}
                      type="file"
                    />
                  </label>
                ) : null}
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
                <span className="mt-1 text-xs text-[#8a9a9a]">
                  可一次选多张，第一张作主图，其余作细节图
                </span>
                <input
                  accept="image/jpeg,image/png,image/webp"
                  className="hidden"
                  multiple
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
                {images.length > 0
                  ? `已选 ${images.length} 张 · 主图 ${images[0].file.name}`
                  : "未选择图片"}
              </p>
              <button
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:bg-[#9fb8b1]"
                disabled={images.length === 0 || busy}
                onClick={onSubmit}
                type="button"
              >
                {busy
                  ? "处理中…"
                  : images.length > 1
                    ? `上传并识别（${images.length} 张）`
                    : "上传并识别"}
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
                <li>第一张作主图用于识别；洗标、成分标、面料细节可一起上传，最多 5 张。</li>
              </ul>
            </section>
          </aside>
        </div>
      </section>
    </main>
  );
}
