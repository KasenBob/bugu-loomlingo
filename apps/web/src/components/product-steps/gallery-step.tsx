"use client";

/**
 * 向导第 6 步：套图生成与编辑（导出前最后一站）
 *
 * 位置：products/[id]/page.tsx 的 step===6 渲染。
 * 输入：onRefresh（生成/导出后刷新父页面流程）、onBlocked（401/409 门禁提示）。
 * 输出：一次生成 5 张标准套图 + 1 张 AI 场景背景（共 6 张），插入/删除/排序图片、
 *       生成长图、下载套图 ZIP 或完整素材包。
 * 依赖：lib/api 的 generateImageSetWithBackground / listProductImages / uploadProductImage /
 *       reorderProductImages / exportGeneration / longImageUrl / imageSetExportUrl。
 *
 * 第 6 步只有一个“生成套图”按钮：场景下拉与按钮并排，点一次调用组合接口，
 * 后端先落 5 张标准套图、再换 1 张 AI 背景；背景失败时接口仍 200（warning 提示）。
 * 另有独立的“AI 全躯干模特（实验）”小面板：一次固定追加 3 张
 * （正面全躯干 / 侧身约 35° / 侧身约 65°），不影响主按钮与已有套图。
 * 阅读顺序：KIND_LABELS 与工具函数 → generationGate 门禁 → 状态 → 首次加载 → 各类操作 → 拖拽排序 → 渲染。
 *
 * 关键设计：
 * - 门禁 generationGate：文案必须“已确认”且合规分 ≥100，否则所有生成/导出按钮禁用；
 * - 所有需要登录的下载都手动 fetch 带 Authorization，再转 Blob 下载（<a href> 带不上 token）；
 * - 拖拽排序采用“乐观更新 + 失败回滚”，避免每次拖动都等网络。
 */

import { Suspense, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { ProductNav } from "@/components/product-nav";
import {
  API_BASE,
  ApiError,
  deleteProductImage,
  exportGeneration,
  generateImageSetWithBackground,
  generateModelImage,
  getProduct,
  getToken,
  imageSetExportUrl,
  listGenerations,
  listProductImages,
  longImageUrl,
  reorderProductImages,
  uploadProductImage,
  type Generation,
  type GenerationContent,
  type ImageSetScene,
  type Product,
  type ProductImage,
} from "@/lib/api";
import {
  getSelectedGenerationId,
  setSelectedGenerationId,
} from "@/lib/selected-generation";


// 图片类型 → 中文标签；后端新增类型时回退显示文件名。
const KIND_LABELS: Record<string, string> = {
  main: "主图",
  selling: "卖点图",
  material: "材质图",
  size: "尺码图",
  scene: "场景图",
  background: "AI 场景",
  model: "AI 模特",
};

// 三张全躯干模特图靠 filename 区分角度（后端固定 ai-model-{front|angle35|angle65}.png）。
// 不能用数组下标：部分失败时少一张，下标会错位，把 35° 标成 65°。
const MODEL_SHOT_LABELS: Record<string, string> = {
  "ai-model-front.png": "正面",
  "ai-model-angle35.png": "侧身 35°",
  "ai-model-angle65.png": "侧身 65°",
};

/** 图片角标文案：普通图按 kind，全躯干模特按 filename 再细分。 */
function imageLabel(image: ProductImage) {
  if (image.kind === "model" && MODEL_SHOT_LABELS[image.filename]) {
    return MODEL_SHOT_LABELS[image.filename];
  }
  return KIND_LABELS[image.kind] ?? image.filename;
}

// 合规页保存的“修正后正文”通过 sessionStorage 传递：
// 套图与导出必须使用修正后的内容，而 generation.content 可能还是修正前的旧值。
type Corrected = { generationId: string; content: GenerationContent };

function readCorrected(productId: string): Corrected | null {
  try {
    const raw = window.sessionStorage.getItem(`bugu:compliance:${productId}`);
    return raw ? (JSON.parse(raw) as Corrected) : null;
  } catch {
    return null;
  }
}

// 通用 Blob 下载：创建临时 URL → <a download> → 立即 revoke。
// 不要延迟 revoke，否则 Safari 可能下载到空文件；立即 revoke 已足够（点击是同步触发）。
function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  URL.revokeObjectURL(url);
}

// 手动 fetch 的鉴权头：token 放 Authorization，浏览器同时带 cookie（credentials: include）。
function authHeaders(json = false): HeadersInit {
  const headers: Record<string, string> = {};
  if (json) headers["Content-Type"] = "application/json";
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

// 把后端错误响应转成 ApiError，保留 status 供调用方识别 409/401。
// detail 兼容三种形态：字符串、{message}、其他（回退默认文案）。
async function errorFromResponse(res: Response, fallback: string) {
  let message = fallback;
  try {
    const payload = (await res.json()) as { detail?: unknown };
    const detail = payload.detail;
    if (typeof detail === "string" && detail) message = detail;
    else if (detail && typeof detail === "object" && "message" in detail) {
      const value = (detail as { message?: unknown }).message;
      if (typeof value === "string" && value) message = value;
    }
  } catch {
    // keep fallback
  }
  return new ApiError(message, res.status);
}

// 套图门禁（前端预判，后端仍会校验）：
// - 必须有当前文案版本；
// - content_confirmed_at 非空（第 5 步确认过）；
// - compliance_score >= 100（第 4 步全部通过）。
// 返回 ready + 具体原因，按钮禁用时也把原因展示给用户。
function generationGate(generation: Generation | null) {
  const score = generation?.compliance_score ?? null;
  const ready =
    Boolean(generation?.content_confirmed_at) && score !== null && score >= 100;
  const message = !generation
    ? "还没有生成文案，请先完成第 3 步。"
    : !generation.content_confirmed_at
      ? "当前文案版本尚未确认，请回到第 5 步确认文案后再生成套图/导出。"
      : `当前文案版本合规分为 ${score ?? 0}，未达到 100 分，请回到第 4 步重新检查。`;
  return { ready, message };
}

/**
 * 向导第 6 步的 props。
 * - onRefresh：生成套图/导出/删除图片后让父页面重新拉 workflow 与图片计数。
 * - onBlocked：401/409（文案未确认、合规未满 100 分等）时交给父页面统一提示。
 */
type StepProps = {
  onRefresh?: () => void;
  onBlocked?: (message: string) => void;
};

// 视图主体：同时管理“图片列表”和“当前文案版本”，两者缺一不可。
function GalleryView({ onRefresh, onBlocked }: StepProps) {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const inputRef = useRef<HTMLInputElement>(null);
  // 图片相关操作的状态：上传/导出/删除/排序/长图/背景各自 busy，
  // 避免一个按钮的 loading 把整页锁死。
  const [product, setProduct] = useState<Product | null>(null);
  const [images, setImages] = useState<ProductImage[]>([]);
  const [generation, setGeneration] = useState<Generation | null>(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [generateProgress, setGenerateProgress] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [downloadingSet, setDownloadingSet] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [dragId, setDragId] = useState<string | null>(null);
  const [overId, setOverId] = useState<string | null>(null);
  const [savingOrder, setSavingOrder] = useState(false);
  const [longing, setLonging] = useState(false);
  const [bgScene, setBgScene] = useState<ImageSetScene>("home");
  // 实验面板独立状态：和主生成互不阻塞，一个在跑另一个仍可操作。
  const [modelBusy, setModelBusy] = useState(false);
  const [modelProgress, setModelProgress] = useState(0);
  const [longPreview, setLongPreview] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // 统一刷新：产品、图片、文案版本并发拉取。
  // 版本优先级：服务端 active_generation_id > sessionStorage 记录 > 列表第一条。
  async function refresh() {
    const [nextProduct, nextImages, generations] = await Promise.all([
      getProduct(id),
      listProductImages(id),
      listGenerations(id),
    ]);
    setProduct(nextProduct);
    setImages(nextImages);
    const preferred =
      nextProduct.active_generation_id ?? getSelectedGenerationId(id);
    const target =
      generations.find((item) => item.id === preferred) ?? generations[0] ?? null;
    setGeneration(target);
    if (!target) setError("还没有生成文案，请先完成第 3 步。");
  }

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        // 首次加载：额外读取合规页写入的 corrected 记录，作为“没有 active/session 记录”时的候选。
        // active 标志防止组件卸载后 setState。
        const [nextProduct, nextImages, generations] = await Promise.all([
          getProduct(id),
          listProductImages(id),
          listGenerations(id),
        ]);
        if (!active) return;
        setProduct(nextProduct);
        setImages(nextImages);
        const corrected = readCorrected(id);
        const preferred =
          nextProduct.active_generation_id ??
          getSelectedGenerationId(id) ??
          corrected?.generationId ??
          "";
        const nextSelected =
          generations.find((item) => item.id === preferred) ?? generations[0] ?? null;
        if (nextSelected?.id) setSelectedGenerationId(id, nextSelected.id);
        setGeneration(nextSelected);
        if (!nextSelected) setError("还没有生成文案，请先完成第 3 步。");
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : "加载失败");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [id]);

  useEffect(() => {
    return () => {
      // 长图预览是 Blob URL，换图/卸载时必须 revoke，否则每生成一次泄漏一份图片内存。
      if (longPreview) URL.revokeObjectURL(longPreview);
    };
  }, [longPreview]);

  // 生成套图（组合接口，第 6 步唯一的生成按钮）：
  // - 一次请求 = 5 张标准套图 + 1 张 AI 场景背景，后端先提交套图再换背景；
  // - 背景失败时接口仍 200，返回 warning + 5 张图，前端展示提示但保留套图；
  // - 进度条是估算值：接口不推送进度，用定时器缓慢推进避免“卡在 8%”；
  // - 成功后只 refresh 一次，直接以服务端返回/列表为准，避免本地拼 6 张出错。
  // - 401/409（未确认文案、合规未满 100）交给 onBlocked 统一提示。
  async function generate() {
    const active = generation;
    if (!active) {
      setError("还没有生成文案，请先完成第 3 步。");
      return;
    }
    if (!generationGate(active).ready) {
      setError(generationGate(active).message);
      return;
    }
    setGenerating(true);
    setGenerateProgress(8);
    setError("");
    setNotice("");
    const timer = window.setInterval(() => {
      setGenerateProgress((value) => Math.min(92, value + 4));
    }, 350);
    try {
      const result = await generateImageSetWithBackground(id, active.id, bgScene);
      await refresh();
      onRefresh?.();
      if (result.warning) {
        // 5 张仍在：提示失败原因，不把整次操作判为失败。
        setNotice(`已生成 5 张标准套图；${result.warning}`);
      } else {
        setNotice(
          `已生成 ${result.images.length} 张图片（含 AI 场景背景）；可以继续插入或删除图片。`,
        );
      }
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      setError(err instanceof Error ? err.message : "生成套图失败");
    } finally {
      window.clearInterval(timer);
      setGenerating(false);
    }
  }

  // “AI 全躯干模特”实验入口：不并入 5+1 主流程，也不替换主“生成套图”按钮。
  // - 后端以真实上传主图为参考，顺序生成 正面全躯干 → 侧身约 35° → 侧身约 65°，
  //   固定裁掉脸/下巴（正面 y0≈150、侧身 y0≈170）成 3:4，保留双肩/肩带/领口/下摆；
  // - 一次请求返回 images 数组，成功几张贴几张（可能 1~3 张），已有套图与排序不动；
  // - 容量按“当前 + 3”预检：剩余不足 3 张就直接禁用，避免请求到后端才 400；
  // - 失败（无真实主图 / 满 20 张 / 模型全部失败 502）只影响本次，不清空列表；
  // - warning 必须展示：侧身角度是近似值、需人工挑，背面要补背面参考图；
  //   这些图只能当 AI 辅图，不能替代真实主图。
  async function generateModel() {
    if (modelBusy) return;
    if (images.length + 3 > 20) {
      setError(
        `单款套图最多 20 张，当前 ${images.length} 张，剩余不足 3 张，请先删除一些图片`,
      );
      return;
    }
    setModelBusy(true);
    setModelProgress(6);
    setError("");
    setNotice("");
    // 接口没有真实进度：用慢速定时器模糊推进到 90%，文案按阶段切换。
    // 速度刻意放慢（约 30 秒），因为三张要顺序生成，推太快会“卡在 90%”。
    const timer = window.setInterval(() => {
      setModelProgress((value) => Math.min(90, value + 2));
    }, 700);
    try {
      const result = await generateModelImage(id, generation?.id);
      if (result.images.length === 0) {
        setError("生成全躯干模特图失败，请稍后重试");
        return;
      }
      setImages((prev) => [...prev, ...result.images]);
      // 后端 warning 永远非空：全成功是复核提示，部分失败会追加失败构图与原因。
      // 图片已成功落库，所以放 notice，不能放 error 把用户吓一跳。
      setNotice(
        result.images.length < 3
          ? `本次成功 ${result.images.length}/3 张。${result.warning}`
          : (result.warning ??
            "已生成 3 张全躯干模特图；角度为近似值，请人工挑选并复核。"),
      );
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      setError(err instanceof Error ? err.message : "生成全躯干模特图失败");
    } finally {
      window.clearInterval(timer);
      setModelBusy(false);
    }
  }

  // 追加用户自己的图片：最多 20 张（前端先挡），逐张上传。
  // 结束后清空 input.value，否则连续选同一文件不会触发 change。
  async function onFiles(files: FileList | null) {
    if (!files?.length) return;
    if (images.length + files.length > 20) {
      setError("单款套图最多 20 张，请先删除一些图片");
      return;
    }
    setUploading(true);
    setError("");
    setNotice("");
    try {
      for (const file of Array.from(files)) {
        await uploadProductImage(id, file);
      }
      await refresh();
      setNotice(`已上传 ${files.length} 张图片`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "上传失败");
    } finally {
      setUploading(false);
      if (inputRef.current) inputRef.current.value = "";
    }
  }

  // 删除前 window.confirm；成功后本地移除，不整页刷新。
  // 删除中只禁用当前卡片按钮（deleting 存 id）。
  async function remove(image: ProductImage) {
    if (!window.confirm(`删除「${image.filename}」？删除后不可恢复。`)) return;
    setDeleting(image.id);
    setError("");
    try {
      await deleteProductImage(id, image.id);
      setImages((prev) => prev.filter((item) => item.id !== image.id));
      setNotice("已删除 1 张图片");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    } finally {
      setDeleting(null);
    }
  }

  // 本地移动：splice 取出再插入到目标位置，返回新数组（不修改原数组）。
  function moveLocal(sourceId: string, targetId: string): ProductImage[] {
    const from = images.findIndex((item) => item.id === sourceId);
    const to = images.findIndex((item) => item.id === targetId);
    if (from < 0 || to < 0) return images;
    const next = [...images];
    const [item] = next.splice(from, 1);
    next.splice(to, 0, item);
    return next;
  }

  // 拖拽落点：先乐观更新 UI，再提交完整 id 顺序；
  // 失败时回滚到 before，保证界面与后端一致。
  async function dropOn(targetId: string) {
    const sourceId = dragId;
    setDragId(null);
    setOverId(null);
    if (!sourceId || sourceId === targetId) return;
    const before = images;
    const next = moveLocal(sourceId, targetId);
    if (next === before) return;
    setImages(next);
    setSavingOrder(true);
    setError("");
    try {
      const saved = await reorderProductImages(
        id,
        next.map((item) => item.id),
      );
      setImages(saved);
      setNotice("顺序已保存；长图和导出会按这个顺序生成。");
    } catch (err) {
      setImages(before);
      setError(err instanceof Error ? err.message : "保存顺序失败");
    } finally {
      setSavingOrder(false);
    }
  }

  // 生成长图：后端按当前图片顺序拼图，返回 PNG。
  // 这里手动 fetch 是因为需要 Authorization；成功后把 Blob 转成预览 URL。
  // 409/401 交给 onBlocked。
  async function generateLong() {
    const active = generation;
    if (!active) {
      setError("还没有生成文案，请先完成第 3 步。");
      return;
    }
    if (!generationGate(active).ready) {
      setError(generationGate(active).message);
      return;
    }
    if (!images.length) {
      setError("还没有套图，请先生成或上传图片");
      return;
    }
    setLonging(true);
    setError("");
    try {
      const res = await fetch(longImageUrl(id), {
        headers: authHeaders(),
        credentials: "include",
      });
      if (!res.ok) throw await errorFromResponse(res, "生成长图失败");
      const blob = await res.blob();
      setLongPreview(URL.createObjectURL(blob));
      setNotice("已按当前顺序生成长图，可在下方预览和下载。");
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      setError(err instanceof Error ? err.message : "生成长图失败");
    } finally {
      setLonging(false);
    }
  }

  // 下载套图 ZIP：同样手动 fetch → Blob → saveBlob。
  // 门禁不通过时按钮已禁用，这里再判一次防直接调用。
  async function downloadSet() {
    if (downloadingSet) return;
    if (!generationGate(generation).ready) {
      setError(generationGate(generation).message);
      return;
    }
    setDownloadingSet(true);
    setError("");
    try {
      const res = await fetch(imageSetExportUrl(id), {
        headers: authHeaders(),
        credentials: "include",
      });
      if (!res.ok) throw await errorFromResponse(res, "套图导出失败");
      saveBlob(await res.blob(), `images-${product?.sku ?? id}.zip`);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      setError(err instanceof Error ? err.message : "下载失败");
    } finally {
      setDownloadingSet(false);
    }
  }

  // 下载完整素材包：使用合规修正后的正文（corrected），
  // 保证导出内容与第 4 步看到的最终文案一致。
  async function downloadBundle() {
    if (exporting) return;
    const active = generation;
    if (!active) {
      setError("还没有生成宣传内容，无法导出完整素材包");
      return;
    }
    if (!generationGate(active).ready) {
      setError(generationGate(active).message);
      return;
    }
    setExporting(true);
    setError("");
    try {
      const corrected = readCorrected(id);
      const content =
        corrected?.generationId === active.id ? corrected.content : undefined;
      const blob = await exportGeneration(active.id, content);
      saveBlob(blob, `bundle-${product?.sku ?? id}.zip`);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      setError(err instanceof Error ? err.message : "导出失败");
    } finally {
      setExporting(false);
    }
  }

  if (loading) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-20 text-center text-sm text-[#8a9a9a]">
          正在加载套图…
        </div>
      </div>
    );
  }
  if (error && !product) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-20 text-center text-sm text-[#b42318]">
          {error}
        </div>
      </div>
    );
  }
  if (!product) return null;

  const total = images.length + (product.image_url ? 1 : 0);
  const activeGeneration = generation;
  const activeGate = generationGate(activeGeneration);
  const activeReady = activeGate.ready;
  const gateMessage = activeGate.message;

  return (
    <div className="text-[#1f2a2a]">
      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductNav
          actions={
            <>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-50"
                disabled={uploading}
                onClick={() => inputRef.current?.click()}
                type="button"
              >
                {uploading ? "上传中…" : "添加图片"}
              </button>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-50"
                disabled={downloadingSet || images.length === 0 || !activeReady}
                onClick={downloadSet}
                type="button"
              >
                {downloadingSet ? "导出中…" : "导出套图 ZIP"}
              </button>
              <button
                className="rounded-lg border border-[#e8c98b] bg-[#fbf3e4] px-4 py-2 text-sm font-medium text-[#8a5a16] hover:bg-[#f7e8c9] disabled:opacity-60"
                disabled={!images.length || longing || !activeReady}
                onClick={generateLong}
                type="button"
              >
                {longing ? "正在拼接…" : "生成长图"}
              </button>
              <button
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0b554a] disabled:opacity-60"
                disabled={!activeGeneration || exporting || !activeReady}
                onClick={downloadBundle}
                type="button"
              >
                {exporting ? "打包中…" : "下载素材包"}
              </button>
            </>
          }
          sku={product.sku}
          status={product.status}
          title={product.title}
        />

        <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
          <div>
            <div className="text-[11px] font-semibold tracking-[0.2em] text-[#c8912f]">
              STEP 06 · 套图
            </div>
            <h1 className="mt-2 text-2xl font-semibold tracking-tight text-[#1f2a2a]">
              套图生成与编辑
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[#5b6b6b]">
              生成主图、卖点图、材质图、尺码图、场景图，也可以插入自己的图片。
            </p>
          </div>
          <div className="flex items-center gap-2">
            <span className="rounded-full border border-[#e1e9e6] bg-white px-3 py-1.5 text-xs text-[#5b6b6b]">
              共 {total} 张
            </span>
          </div>
        </div>

        {!activeReady && !error ? (
          <div className="mb-4 rounded-lg border border-[#f0dfbd] bg-[#fbf3e4] px-4 py-3 text-sm text-[#8a5a16]">
            {gateMessage}
          </div>
        ) : null}
        {error ? (
          <div className="mb-4 rounded-lg border border-[#f1c7c2] bg-[#fdf2f0] px-4 py-3 text-sm text-[#b42318]">
            {error}
          </div>
        ) : null}
        {notice ? (
          <div className="mb-4 rounded-lg border border-[#cfe0da] bg-[#eaf4f0] px-4 py-3 text-sm text-[#0f6b5c]">
            {notice}
          </div>
        ) : null}

        <div className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#d9e2e0] bg-white px-5 py-4">
          <div>
            <div className="text-sm font-medium text-[#1f2a2a]">
              生成套图（5 张标准套图 + 1 张 AI 场景背景）
            </div>
            <div className="mt-1 max-w-xl text-xs text-[#8a9a9a]">
              主图 / 卖点图 / 材质图 / 尺码图 / 场景图来自当前合规文案，随后以排序最前的图为原图生成 1 张 AI 背景；一个按钮一次完成，共 6 张。重新生成只覆盖这 5 张标准套图，不影响你上传的图片。
            </div>
          </div>
          <div className="flex items-center gap-2">
            {/* 场景下拉放在主按钮旁边：选场景 → 点一次按钮，不再有独立的“生成背景图”入口。 */}
            <label className="flex items-center gap-1.5 text-xs text-[#5b6b6b]">
              场景
              <select
                className="rounded-lg border border-[#d9e2e0] bg-white px-2.5 py-2 text-xs text-[#1f2a2a] outline-none focus:border-[#0f6b5c] disabled:opacity-60"
                disabled={generating || !activeReady}
                onChange={(event) =>
                  setBgScene(event.target.value as ImageSetScene)
                }
                value={bgScene}
              >
                <option value="home">居家</option>
                <option value="commute">通勤</option>
                <option value="resort">度假</option>
                <option value="studio">棚拍</option>
              </select>
            </label>
            <button
              className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0b554a] disabled:opacity-60"
              disabled={!activeGeneration || generating || !activeReady}
              onClick={generate}
              type="button"
            >
              {generating
                ? "正在生成…"
                : images.some((image) => image.source === "generated")
                  ? "重新生成套图"
                  : "生成套图"}
            </button>
          </div>
          {generating ? (
            <div className="w-full pt-1">
              <div className="flex items-center justify-between text-xs text-[#5b6b6b]">
                <span>
                  {generateProgress < 30
                    ? "读取合规文案"
                    : generateProgress < 65
                      ? "生成 5 张标准套图"
                      : generateProgress < 90
                        ? "生成 AI 场景背景"
                        : "合并结果"}
                </span>
                <span className="tabular-nums">{generateProgress}%</span>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-[#e7efec]">
                <div
                  className="h-full rounded-full bg-[#0f6b5c] transition-all duration-300"
                  style={{ width: `${generateProgress}%` }}
                />
              </div>
            </div>
          ) : null}
        </div>

        {/* 实验入口单独成卡：不抢主按钮的位置，也不改变“生成套图”的调用链。 */}
        <div className="mb-5 rounded-xl border border-[#e8c98b] bg-[#fbf3e4]/50 px-5 py-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 text-sm font-medium text-[#1f2a2a]">
                <span className="rounded-full bg-[#f3e2bd] px-2 py-0.5 text-[10px] font-semibold text-[#8a5a16]">
                  实验
                </span>
                AI 全躯干模特
              </div>
              <p className="mt-1 max-w-xl text-xs leading-5 text-[#8a9a9a]">
                以真实上传主图为参考，一次生成正面全躯干 + 侧身约 35° + 侧身约 65° 共 3 张。角度为近似值，需人工挑选；背面需补背面参考图。只追加到列表，不影响上面的套图生成。
              </p>
              <p className="mt-1 max-w-xl text-xs leading-5 text-[#8a5a16]">
                AI 辅图，仅供详情页/氛围图参考，不替代真实主图：商品结构（肩带/领口/下摆）需人工比对；不替换 5 张标准套图。
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                className="rounded-lg border border-[#e8c98b] bg-white px-4 py-2 text-xs font-medium text-[#8a5a16] hover:bg-[#f7e8c9] disabled:cursor-not-allowed disabled:opacity-50"
                disabled={modelBusy || images.length + 3 > 20}
                onClick={generateModel}
                type="button"
              >
                {modelBusy ? "正在生成…" : "生成 3 张全躯干模特图"}
              </button>
            </div>
          </div>
          {modelBusy ? (
            <div className="mt-3">
              <div className="flex items-center justify-between text-xs text-[#8a5a16]">
                <span>
                  {modelProgress < 30
                    ? "生成正面全躯干"
                    : modelProgress < 55
                      ? "生成侧身约 35°"
                      : modelProgress < 85
                        ? "生成侧身约 65°"
                        : "合并结果"}
                </span>
                <span className="tabular-nums">{modelProgress}%</span>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-[#f3e2bd]">
                <div
                  className="h-full rounded-full bg-[#c8912f] transition-all duration-300"
                  style={{ width: `${modelProgress}%` }}
                />
              </div>
            </div>
          ) : null}
          {images.length + 3 > 20 ? (
            <p className="mt-2 text-[11px] text-[#b42318]">
              当前 {images.length} 张，剩余不足 3 张（单款上限 20 张），删除一些图片后才能继续生成。
            </p>
          ) : null}
        </div>

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {product.image_url ? (
            <div className="overflow-hidden rounded-xl border border-[#d9e2e0] bg-white">
              <div className="relative aspect-[4/5] bg-[#f4f7f6]">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  alt="识别原图"
                  className="h-full w-full object-contain"
                  src={`${API_BASE}${product.image_url}`}
                />
                <span className="absolute left-3 top-3 rounded-full bg-[#5b6b6b] px-2.5 py-1 text-[10px] font-medium text-white">
                  识别原图
                </span>
              </div>
              <div className="px-4 py-3 text-xs text-[#5b6b6b]">
                识别用原图，不参与排序和长图
              </div>
            </div>
          ) : null}

          {images.map((image, index) => {
            const label = imageLabel(image);
            const isGenerated = image.source === "generated" || image.source === "ai";
            return (
              <div
                className={`group overflow-hidden rounded-xl border bg-white transition ${
                  dragId === image.id ? "opacity-40" : ""
                } ${
                  overId === image.id && dragId !== image.id
                    ? "border-[#0f6b5c] ring-2 ring-[#cfe0da]"
                    : "border-[#d9e2e0]"
                } ${savingOrder ? "cursor-wait" : "cursor-grab active:cursor-grabbing"}`}
                draggable={!savingOrder}
                key={image.id}
                onDragEnd={() => {
                  setDragId(null);
                  setOverId(null);
                }}
                onDragOver={(event) => {
                  event.preventDefault();
                  setOverId(image.id);
                }}
                onDragStart={(event) => {
                  setDragId(image.id);
                  event.dataTransfer.effectAllowed = "move";
                }}
                onDrop={(event) => {
                  event.preventDefault();
                  void dropOn(image.id);
                }}
              >
                <div className="relative aspect-[4/5] bg-[#f4f7f6]">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    alt={label}
                    className="pointer-events-none h-full w-full object-contain"
                    src={`${API_BASE}${image.image_url}`}
                  />
                  <span
                    className={`absolute left-3 top-3 rounded-full px-2.5 py-1 text-[10px] font-medium text-white ${
                      isGenerated ? "bg-[#0f6b5c]" : "bg-[#c8912f]"
                    }`}
                  >
                    {isGenerated ? label : "自定义"}
                  </span>
                  <button
                    className="absolute right-3 top-3 rounded-full border border-[#f1c7c2] bg-white px-2.5 py-1 text-[10px] text-[#b42318] shadow-sm hover:bg-[#fdf2f0] disabled:opacity-50"
                    disabled={deleting === image.id}
                    draggable={false}
                    onClick={() => remove(image)}
                    onPointerDown={(event) => event.stopPropagation()}
                    type="button"
                  >
                    {deleting === image.id ? "删除中…" : "删除"}
                  </button>
                  <span className="absolute bottom-3 left-3 rounded-full bg-[#1f2a2a]/70 px-2 py-1 text-[10px] font-medium text-white">
                    {String(index + 1).padStart(2, "0")}
                  </span>
                </div>
                <div className="flex items-center justify-between gap-2 px-4 py-3 text-xs text-[#5b6b6b]">
                  <span className="truncate">
                    {index + 1}. {isGenerated ? label : image.filename}
                  </span>
                  <span className="shrink-0 text-[10px] text-[#8a9a9a]">
                    {savingOrder ? "保存中…" : isGenerated ? "AI 生成" : "自定义"}
                  </span>
                </div>
              </div>
            );
          })}

          <button
            className="flex min-h-[280px] flex-col items-center justify-center rounded-xl border-2 border-dashed border-[#cfe0da] bg-white/70 px-6 text-center transition hover:border-[#0f6b5c] hover:bg-white disabled:opacity-60"
            disabled={uploading || total >= 21}
            onClick={() => inputRef.current?.click()}
            type="button"
          >
            <span className="text-2xl text-[#0f6b5c]">＋</span>
            <span className="mt-2 text-sm font-medium text-[#1f2a2a]">
              {uploading ? "正在上传…" : "插入自己的图片"}
            </span>
            <span className="mt-1 text-xs text-[#8a9a9a]">
              JPG / PNG / WebP，单张 ≤10MB
            </span>
          </button>
        </div>

        <input
          accept="image/jpeg,image/png,image/webp"
          className="hidden"
          multiple
          onChange={(event) => onFiles(event.target.files)}
          ref={inputRef}
          type="file"
        />

        {longPreview ? (
          <div className="mt-8 rounded-xl border border-[#d9e2e0] bg-white p-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <div className="text-sm font-medium text-[#1f2a2a]">详情长图预览</div>
                <div className="mt-1 text-xs text-[#8a9a9a]">
                  按当前图片顺序拼接，可直接下载；不会跳转到独立页面。
                </div>
              </div>
              <a
                className="rounded-lg border border-[#d9e2e0] px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c]"
                download={`long-image-${product.sku ?? id}.png`}
                href={longPreview}
              >
                下载长图
              </a>
            </div>
            <div className="mt-4 max-h-[520px] overflow-y-auto rounded-lg border border-[#e1e9e6] bg-[#f4f7f6]">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img alt="详情长图预览" className="w-full" src={longPreview} />
            </div>
          </div>
        ) : null}

        <div className="mt-8 rounded-xl border border-[#f0dfbd] bg-[#fbf3e4] p-5 text-xs leading-5 text-[#8a5a16]">
          完整素材包包含：5 张套图、你插入的图片、详情长图、listing、尺码表、合规报告和 manifest。
        </div>
      </section>
    </div>
  );
}

// Suspense 占位：GalleryView 使用 useParams，Next.js 要求被 Suspense 包裹。
function GalleryFallback() {
  return (
    <div className="text-[#1f2a2a]">
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载套图…
      </div>
    </div>
  );
}

/**
 * 向导第 6 步：套图生成与导出（默认导出）。
 * 外层 Suspense 包住使用 useParams 的 GalleryView，满足 Next 16 的构建约束。
 */
export default function GalleryStep(props: StepProps) {
  return (
    <Suspense fallback={<GalleryFallback />}>
      <GalleryView {...props} />
    </Suspense>
  );
}
