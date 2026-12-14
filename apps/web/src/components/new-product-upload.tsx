"use client";

/**
 * 新建样衣上传组件（“新建样衣/上传图片”页的核心表单）
 *
 * 位置：app/start/page.tsx 在“新建样衣”模式下渲染它；完成后回调 onDone 让页面跳转向导。
 * 输入：用户选择的多张样衣图片（File）。
 * 输出：onDone(productId, nextStep)，nextStep=2 表示识别已完成、直接进第 2 步确认属性。
 * 依赖：lib/api 的 uploadImage / createProduct / uploadProductImage / recognizeProduct。
 * 阅读顺序：状态与 ref → 选图校验 → 上传流水线 → 进度条 UI。
 *
 * 设计要点：
 * - 用“对象 URL”做本地预览，不把图片读成 base64（省内存、秒开）。
 * - 上传/创建/识别是三个串行阶段，进度条是“模拟进度”，真实完成点才跳到 100%。
 * - 产品一旦创建成功，后续失败不再让用户重新选图，而是带着 productId 进入第 1 步重试。
 */

import { ChangeEvent, DragEvent, useEffect, useRef, useState } from "react";

import {
  ATTRIBUTE_LABELS,
  GARMENT_OPTIONS,
  createProduct,
  recognizeProduct,
  resolveAttributeFields,
  uploadImage,
  uploadProductImage,
  type GarmentType,
} from "@/lib/api";

// 上传流水线的 5 个阶段；busy 只包含中间三态，idle/error 允许再次提交。
type Phase = "idle" | "uploading" | "creating" | "recognizing" | "error";
type PickedImage = { file: File; url: string };

// 进度条上展示的三步文案，顺序必须与 onSubmit 的执行顺序一致。
const PHASES: { key: Exclude<Phase, "idle" | "error">; label: string }[] = [
  { key: "uploading", label: "上传图片" },
  { key: "creating", label: "创建任务" },
  { key: "recognizing", label: "识别属性" },
];

// 拍照要求按品类切换：文胸看杯型/肩带，女裤看腰头/裤型/裆部，男裤看腰头/囊袋/裤长。
// 文案只影响上传引导，不参与识别逻辑，因此放在组件内联即可。
const SHOOTING_TIPS: Record<GarmentType, string[]> = {
  bra: [
    "平铺或挂拍，正面完整露出杯型与肩带。",
    "浅色背景，避免花纹干扰工艺识别。",
    "第一张作主图用于识别；洗标、成分标、面料细节可一起上传，最多 5 张。",
  ],
  women_panty: [
    "平铺正面，腰头、裤身和裆部完整入镜。",
    "浅色背景，避免褶皱堆叠遮住版型。",
    "第一张作主图用于识别；腰头、裆部、面料细节可一起上传，最多 5 张。",
  ],
  men_panty: [
    "平铺正面，腰头、囊袋/前裆和裤腿完整入镜。",
    "浅色背景，避免褶皱堆叠遮住版型；平角/三角请正面平铺。",
    "第一张作主图用于识别；腰头、囊袋、面料细节可一起上传，最多 5 张。",
  ],
};

// onDone 的第二个参数很关键：
// - 2 = 创建+识别都成功，向导直接从“确认属性”开始；
// - 1 = 产品已创建但识别失败，进入第 1 步让用户重试识别，避免重复创建。
type Props = {
  onDone: (productId: string, nextStep: 1 | 2) => void;
  /** 品类变化时通知父页面，让上传页顶部的步骤条也同步显示“男裤/女裤”。 */
  onGarmentChange?: (garmentType: GarmentType) => void;
};

/**
 * 新建样衣上传表单（受控组件）。
 * - 本地用 blob URL 预览，删除/卸载时 revoke，避免内存泄漏；
 * - 上传串行执行，进度按已完成张数推进；
 * - onDone(productId, nextStep)：全部上传并创建成功后交给父页面跳转。
 */
export function NewProductUpload({ onDone, onGarmentChange }: Props) {
  // images 是渲染用的 state；imagesRef 是“最新值镜像”，
  // 供卸载清理时读取——effect 清理函数若直接读 images 会拿到首次渲染的闭包旧值。
  const [images, setImages] = useState<PickedImage[]>([]);
  const imagesRef = useRef<PickedImage[]>([]);
  const [phase, setPhase] = useState<Phase>("idle");
  // 品类是创建请求的一部分，必须在 onSubmit 前确定；
  // 默认文胸，保证老用户不操作也能得到和以前一致的结果。
  const [garmentType, setGarmentType] = useState<GarmentType>("bra");
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    imagesRef.current = images;
  }, [images]);

  useEffect(() => {
    return () => {
      // 组件卸载时释放所有对象 URL，否则 blob 会一直占内存（单页应用尤其明显）。
      // 空依赖数组保证只在真正卸载时执行一次。
      imagesRef.current.forEach((item) => URL.revokeObjectURL(item.url));
    };
  }, []);

  useEffect(() => {
    // 只在识别阶段推进“假进度”：识别是同步 HTTP 调用，前端拿不到真实进度，
    // 所以封顶 94%，真正的 100% 由 onSubmit 在接口返回后设置。
    // 返回清理函数：阶段切换/卸载时清掉定时器，避免 setState on unmounted 警告。
    if (phase !== "recognizing") return;
    const timer = window.setInterval(() => {
      setProgress((value) => Math.min(94, value + 2));
    }, 450);
    return () => window.clearInterval(timer);
  }, [phase]);

  // 选图统一入口（点击选择与拖拽都走这里）：
  // 1) 最多 5 张（1 主图 + 4 细节图）；
  // 2) 只接受 JPG/PNG/WebP 且 ≤10MB；
  // 3) 校验失败只提示、不改已有选择，用户不需要重新选。
  // 任何一次重新选图都重置 phase/progress，避免上次的错误状态残留。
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

  // 关键：提交后把 input.value 清空。
  // 否则用户再次选择“同一个文件”时不会触发 change 事件（浏览器认为值没变）。
  function onFileChange(event: ChangeEvent<HTMLInputElement>) {
    selectFiles(event.target.files);
    event.target.value = "";
  }

  // 拖拽必须 preventDefault，否则浏览器会用图片替换整个页面。
  // dragenter/leave 只负责高亮，真正的文件在 drop 里处理。
  function onDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setDragging(false);
    selectFiles(event.dataTransfer.files);
  }

  // 删除时立即 revoke 该图的对象 URL；filter 用下标比较，
  // 不要用对象引用相等（重建数组后引用会变）。
  function removeImage(index: number) {
    setImages((current) => {
      const target = current[index];
      if (target) URL.revokeObjectURL(target.url);
      return current.filter((_, currentIndex) => currentIndex !== index);
    });
    setPhase("idle");
    setProgress(0);
  }

  // 上传流水线（串行，任何一步失败都中断后面的步骤）：
  // 1) 上传主图 → 2) 创建产品 → 3) 逐张上传细节图 → 4) 触发识别。
  // catch 里分两种情况：
  // - createdProductId 已存在：产品已落库，带 id 进第 1 步重试识别（不重复创建）；
  // - 尚未创建：停在 error 阶段，保留已选图片让用户重试。
  // 注意：最后 320ms 延迟只是让用户看清 100%，不是业务必需。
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
      const product = await createProduct({
        title,
        image_url: uploaded.url,
        garment_type: garmentType,
      });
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
      onDone(product.id, 2);
    } catch (err) {
      if (createdProductId) {
        // 产品已创建但识别/细节图失败：进入现有第 1 步识别态，可重试识别。
        onDone(createdProductId, 1);
        return;
      }
      setPhase("error");
      setError(err instanceof Error ? err.message : "上传失败，请重试。");
    }
  }

  // busy 用于禁用按钮并显示进度面板；activeIndex=-1 表示 idle/error，
  // 此时 PHASES 全部显示为“未开始”。
  const busy = ["uploading", "creating", "recognizing"].includes(phase);
  const activeIndex = PHASES.findIndex((item) => item.key === phase);

  return (
    <div className="grid gap-4 lg:grid-cols-[1.1fr_0.9fr]">
      <section className="rounded-xl border border-[#e1e9e6] bg-white p-5">
        {/* 品类放在图片区最上方：它决定识别字段、尺码表列和第 6 步入口，
            用户先选品类再传图，避免传完才发现字段不对。 */}
        <div className="mb-4 rounded-lg border border-[#e1e9e6] bg-[#fbfcfc] px-3 py-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <span className="text-xs font-medium text-[#1f2a2a]">品类</span>
              <p className="mt-0.5 text-[10px] text-[#8a9a9a]">
                决定识别字段与尺码表；创建后不可修改。
              </p>
            </div>
            <div className="flex items-center gap-1 rounded-lg border border-[#d9e2e0] bg-white p-0.5">
              {GARMENT_OPTIONS.map((option) => (
                <button
                  className={`rounded-md px-3 py-1.5 text-xs transition ${
                    garmentType === option.value
                      ? "bg-[#0f6b5c] font-medium text-white"
                      : "text-[#5b6b6b] hover:bg-[#f4f7f6]"
                  }`}
                  key={option.value}
                  onClick={() => {
                    setGarmentType(option.value);
                    onGarmentChange?.(option.value);
                  }}
                  type="button"
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>
        </div>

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
              {/* done/active 由 activeIndex 与当前下标比较得出：
                  下标小于 activeIndex 表示已完成，等于表示进行中。 */}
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
            {resolveAttributeFields(garmentType).map((field) => (
              <div
                className="rounded-lg border border-[#eef2f0] bg-[#fbfcfc] px-2.5 py-2 text-[11px] text-[#5b6b6b]"
                key={field.key}
              >
                {ATTRIBUTE_LABELS[field.key] ?? field.label}
              </div>
            ))}
          </div>
          <p className="mt-3 text-[10px] leading-5 text-[#8a9a9a]">
            低置信度字段会标黄，可在第 2 步逐项修正。
          </p>
        </section>

        <section className="rounded-xl border border-[#e1e9e6] bg-white p-4">
          <h2 className="text-sm font-semibold">拍摄要求</h2>
          <ul className="mt-2 space-y-1.5 text-[11px] leading-5 text-[#5b6b6b]">
            {SHOOTING_TIPS[garmentType].map((tip) => (
              <li key={tip}>{tip}</li>
            ))}
          </ul>
        </section>
      </aside>
    </div>
  );
}
