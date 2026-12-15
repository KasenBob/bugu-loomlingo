"use client";

/**
 * 标注上传页（/label/upload，第 1 步）
 *
 * 位置：标注流程的起点；只创建标注任务，不进入普通用户的六步内容流程。
 * 输入：多张图片（最多 20 张，JPG/PNG/WebP，单张 ≤10MB）。
 * 输出：逐张上传 + 创建 product，完成后跳 /label。
 * 依赖：uploadImage/createProduct、useAuth、LabelStepBar。
 * 阅读顺序：先看 imagesRef 与 object URL 生命周期，再看 selectFiles 校验，
 *           最后看 onSubmit 的顺序上传与“部分成功”错误文案。
 *
 * 坑 1：URL.createObjectURL 必须 revoke，否则大图会一直占内存；
 *       组件卸载时用 ref 读“最新列表”，不能用 effect 闭包里的旧 images。
 * 坑 2：input 选完文件后要清空 value，否则连续选同一张图不会再触发 change。
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChangeEvent, DragEvent, useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { LabelStepBar } from "@/components/label-step-bar";
import { SiteHeader } from "@/components/site-header";
import { createProduct, uploadImage } from "@/lib/api";

type PickedImage = { file: File; url: string };

const MAX_IMAGES = 20;

/**
 * 标注上传页：选择图片后逐张上传并创建标注任务，成功后进入详情。
 * 上传是串行的，避免一次并发太多请求把后端打满；失败会停在当前张并提示。
 */
export default function LabelUploadPage() {
  const router = useRouter();
  const { user, loading } = useAuth();
  const [images, setImages] = useState<PickedImage[]>([]);
  // 为什么要额外维护 ref？
  // 卸载清理的 effect 依赖是 []，它闭包捕获的是首次渲染的 images（空数组）。
  // 用 ref 始终指向最新列表，才能在卸载时 revoke 所有已创建的 object URL。
  const imagesRef = useRef<PickedImage[]>([]);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  const [dragging, setDragging] = useState(false);
  // 标注任务必须带品类：决定第 2 步加载文胸/女裤/男裤的 8 个字段。
  const [garmentType, setGarmentType] = useState<"bra" | "women_panty" | "men_panty">("bra");

  useEffect(() => {
    imagesRef.current = images;
  }, [images]);

  // 组件卸载时统一释放预览地址，避免内存泄漏（SPA 路由切换不会自动回收）。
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

  // 选图校验分三层：数量上限、MIME 类型、单张大小。
  // 任一张不合法就整体拒绝（而不是跳过坏图），让用户明确知道问题所在。
  // 校验通过后为每张图创建 object URL 用于本地预览。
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

  // 清空 input.value：浏览器对“同一个文件”不会再次触发 change，
  // 用户删掉再选同一张时会以为按钮坏了。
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

  // 顺序上传而不是 Promise.all：
  // 1) 进度文案可以精确到第几张；2) 避免同时打满后端；
  // 3) created 计数让“部分成功”可以给出准确提示。
  // 失败时保留已创建的任务，告诉用户成功了几个、剩下可重试。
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
          garment_type: garmentType,
          dataset_type: "annotation",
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

        {/* 复核员不需要上传：直接去队列处理待复核任务。
                    这里只隐藏上传 UI，后端仍会校验角色权限。 */}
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
            <div className="mb-4 rounded-xl border border-[#e1e9e6] bg-[#f7faf9] p-3">
              <p className="text-xs font-medium text-[#1f2a2a]">标注品类</p>
              <p className="mt-1 text-[11px] text-[#5b6b6b]">
                决定第 2 步的 8 个属性与尺码表字段；一张图只做一个品类。
              </p>
              <div className="mt-2 flex gap-2">
                {[
                  ["bra", "文胸"],
                  ["women_panty", "女裤"],
                  ["men_panty", "男裤"],
                ].map(([value, label]) => (
                  <button
                    className={`rounded-lg border px-3 py-1.5 text-xs font-medium ${
                      garmentType === value
                        ? "border-[#0f6b5c] bg-[#0f6b5c] text-white"
                        : "border-[#d9e2e0] bg-white text-[#5b6b6b]"
                    }`}
                    disabled={busy}
                    key={value}
                    onClick={() => setGarmentType(value as "bra" | "women_panty" | "men_panty")}
                    type="button"
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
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
