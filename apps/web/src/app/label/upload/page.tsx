"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChangeEvent, DragEvent, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { LabelStepBar } from "@/components/label-step-bar";
import { SiteHeader } from "@/components/site-header";
import { createProduct, uploadImage } from "@/lib/api";

type PickedImage = { file: File; url: string };

const MAX_IMAGES = 20;

export default function LabelUploadPage() {
  const router = useRouter();
  const { user, loading } = useAuth();
  const [images, setImages] = useState<PickedImage[]>([]);
  const imagesRef = useRef<PickedImage[]>([]);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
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
    if (!loading && user?.role === "user") {
      router.replace("/my");
    }
  }, [loading, user, router]);

  function selectFiles(next: FileList | File[] | null) {
    if (!next) return;
    const incoming = Array.from(next);
    if (incoming.length === 0) return;
    if (images.length + incoming.length > MAX_IMAGES) {
      setError(`一次最多上传 ${MAX_IMAGES} 张图片。`);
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
    setError("");
    setImages((current) => [
      ...current,
      ...incoming.map((item) => ({ file: item, url: URL.createObjectURL(item) })),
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
  }

  async function onSubmit() {
    if (!images.length || busy) return;
    setBusy(true);
    setError("");
    let created = 0;

    try {
      for (let index = 0; index < images.length; index += 1) {
        const item = images[index];
        setProgress(`正在上传 ${index + 1} / ${images.length}`);
        const uploaded = await uploadImage(item.file);
        await createProduct({
          title: item.file.name.replace(/\.[^.]+$/, "").slice(0, 80) || "未命名样衣",
          image_url: uploaded.url,
        });
        created += 1;
      }
      router.push("/label");
    } catch (err) {
      setError(
        created > 0
          ? `已创建 ${created} 个标注任务，其余上传失败：${
              err instanceof Error ? err.message : "请重试"
            }`
          : err instanceof Error
            ? err.message
            : "上传失败，请重试。",
      );
    } finally {
      setBusy(false);
      setProgress("");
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
          <Link
            className="mt-6 inline-block text-sm text-[#0f6b5c] hover:underline"
            href="/login?next=%2Flabel%2Fupload"
          >
            去登录 →
          </Link>
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-8">
        <LabelStepBar activeStep={1} />

        <div className="mt-6">
          <div className="text-[11px] font-semibold tracking-[0.16em] text-[#c8912f]">
            STEP 01 · 上传图片
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">上传标注样衣图</h1>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-[#5b6b6b]">
            这里只负责创建标注任务，不进入普通用户的六步内容流程。上传完成后进入第 2
            步标注队列，再逐件完成 8 属性标注。
          </p>
        </div>

        {user.role === "reviewer" ? (
          <div className="mt-5 rounded-2xl border border-[#e1e9e6] bg-white p-6">
            <p className="text-sm font-medium">复核员无需上传样衣</p>
            <p className="mt-2 text-xs leading-6 text-[#5b6b6b]">
              直接进入标注队列查看待复核任务即可；上传权限仍保留给管理员和标注员。
            </p>
            <Link
              className="mt-4 inline-flex rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
              href="/label"
            >
              进入标注队列 →
            </Link>
          </div>
        ) : (
          <section className="mt-5 rounded-2xl border border-[#e1e9e6] bg-white p-5">
            {images.length > 0 ? (
              <div className="space-y-3">
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-5">
                  {images.map((item, index) => (
                    <div
                      className="relative overflow-hidden rounded-lg border border-[#e1e9e6] bg-[#f7faf9]"
                      key={item.url}
                    >
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        alt={`待上传图片 ${index + 1}`}
                        className="aspect-[4/3] w-full object-cover"
                        src={item.url}
                      />
                      <button
                        className="absolute right-1.5 top-1.5 flex h-6 w-6 items-center justify-center rounded-full bg-white/90 text-xs text-[#9a6512]"
                        disabled={busy}
                        onClick={() => removeImage(index)}
                        type="button"
                      >
                        ×
                      </button>
                      <span className="absolute bottom-1.5 left-1.5 rounded bg-black/55 px-1.5 py-0.5 text-[9px] text-white">
                        {index + 1}
                      </span>
                    </div>
                  ))}
                  {images.length < MAX_IMAGES ? (
                    <label className="flex aspect-[4/3] cursor-pointer flex-col items-center justify-center rounded-lg border border-dashed border-[#cfe0da] bg-[#f7faf9] text-xs text-[#5b6b6b] hover:border-[#0f6b5c]">
                      <span className="text-lg">＋</span>
                      <span className="mt-1">继续添加</span>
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
                <span className="flex h-11 w-11 items-center justify-center rounded-full bg-[#eaf4f0] text-lg text-[#0f6b5c]">
                  ↑
                </span>
                <span className="mt-3 text-sm font-medium">拖拽样衣图到这里</span>
                <span className="mt-1 text-xs text-[#8a9a9a]">
                  支持 JPG / PNG / WebP，单张 ≤10MB，可一次选择多张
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
              <p className="text-[11px] text-[#8a9a9a]">
                {busy
                  ? progress
                  : images.length
                    ? `已选 ${images.length} 张，上传后全部进入待标注队列`
                    : "未选择图片"}
              </p>
              <button
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:opacity-50"
                disabled={!images.length || busy}
                onClick={() => void onSubmit()}
                type="button"
              >
                {busy ? "上传中…" : "上传并进入标注队列"}
              </button>
            </div>
          </section>
        )}

        <div className="mt-5 rounded-xl border border-[#e1e9e6] bg-white px-4 py-3 text-xs leading-6 text-[#5b6b6b]">
          第 2 步「标注队列」：上传成功的样衣会出现在待标注列表；标注、提交和复核仍在原页面完成。
        </div>
      </div>
    </main>
  );
}
