"use client";

/**
 * 向导第 6 步：套图生成与素材包导出（全流程唯一的导出入口）
 *
 * 位置：products/[id]/page.tsx 的 step===6 渲染。
 * 输入：onRefresh（生成/导出后刷新父页面流程）、onBlocked（401/409 门禁提示）。
 * 输出：一次生成 5 张标准套图，插入/删除/排序图片、生成长图预览、下载完整素材包。
 *       第 6 步右上角只保留一个“下载素材包”按钮；长图只预览，下载统一走素材包。
 * 依赖：lib/api 的 generateImageSet / listProductImages / uploadProductImage /
 *       reorderProductImages / exportGeneration / longImageUrl。
 *
 * 第 6 步只有一个“生成 5 张标准套图”按钮，调普通 image-set/generate（不带场景）；
 * 另有独立的“AI 模特（3 张，辅图）”面板：文胸固定追加
 * 正面全躯干 / 侧身约 35° / 侧身约 65°，女裤/男裤追加正面腰胯 / 侧身约 35° / 侧身约 65°，
 * 不影响主按钮与已有套图。
 * 裤装面板还并列一个“AI 多图编辑（实验）”次级入口：真实平铺图 + AI 正面底图
 * 交给多图编辑模型，一次 1 张，角标“AI 编辑·正面”；仅女裤/男裤显示。
 * 本步不再提供 2D 保真合成入口。
 * 阅读顺序：KIND_LABELS 与工具函数 → generationGate 门禁 → 状态 → 首次加载 → 各类操作 → 拖拽排序 → 渲染。
 *
 * 关键设计：
 * - 门禁 generationGate：文案必须“已确认”且合规分 ≥100，否则所有生成/导出按钮禁用；
 * - t84：TikTok 导出还要过平台硬闸门。第 6 步会为当前文案版本调一次 checkCompliance，
 *   把 platform_blocking_skipped / manual_review_* 展示出来并禁用导出；不能只读响应头，
 *   因为跨域响应未 expose X-Compliance-Warning / X-Manual-Review-Fields；
 * - 需要登录的下载手动 fetch 带 Authorization，再转 Blob 下载（<a href> 带不上 token）；
 * - 拖拽排序采用“乐观更新 + 失败回滚”，避免每次拖动都等网络；
 * - 第 1–5 步不再出现任何下载/导出按钮，避免“导出锁定”状态分散在流程中间。
 */

import { Suspense, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import { ProductNav } from "@/components/product-nav";
import {
  modelPresentationFor,
  type ModelPresentation,
} from "@/lib/api";
import {
  API_BASE,
  ApiError,
  checkCompliance,
  dataFieldLabel,
  editModelImage,
  deleteProductImage,
  exportGeneration,
  generateImageSet,
  generateModelImage,
  getProduct,
  getToken,
  listGenerations,
  listProductImages,
  longImageUrl,
  reorderProductImages,
  uploadProductImage,
  type ComplianceResult,
  type Generation,
  type GenerationContent,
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

// 三张模特图靠 filename 区分角度（后端固定 ai-model-{front|angle35|angle65}.png）。
// 不能用数组下标：部分失败时少一张，下标会错位，把 35° 标成 65°。
// 文胸是“正面/侧身”，女裤/男裤是“正面腰胯/侧身”——同一张图在不同品类下的叫法不同，
// 所以要按取景形态分表，而不是只维护一套文案。
const MODEL_SHOT_LABELS: Record<ModelPresentation, Record<string, string>> = {
  upper_body: {
    "ai-model-front.png": "正面",
    "ai-model-angle35.png": "侧身 35°",
    "ai-model-angle65.png": "侧身 65°",
  },
  lower_body_women: {
    "ai-model-front.png": "正面腰胯",
    "ai-model-angle35.png": "侧身 35°",
    "ai-model-angle65.png": "侧身 65°",
  },
  lower_body_men: {
    "ai-model-front.png": "正面腰胯",
    "ai-model-angle35.png": "侧身 35°",
    "ai-model-angle65.png": "侧身 65°",
  },
};

/**
 * AI 模特面板文案：文胸讲“全躯干/肩带/领口”，女裤/男裤只讲“腰胯/腿部”。
 * 男裤单独一套，标题/按钮换成“男模”，但生成流程与女裤完全一致；
 * 文案集中在这里，避免标题、进度、失败提示各写一份后互相不一致。
 */
type ModelCopy = {
  title: string;
  description: string;
  caution: string;
  button: string;
  progress: [string, string, string];
  merging: string;
  success: string;
  failure: string;
};

const MODEL_COPY: Record<ModelPresentation, ModelCopy> = {
  upper_body: {
    title: "AI 全躯干模特（3 张，辅图）",
    description:
      "以真实上传主图为参考，一次生成正面全躯干 + 侧身约 35° + 侧身约 65° 共 3 张。角度为近似值，需人工挑选；背面需补背面参考图。只追加到列表，不影响上面的套图生成。",
    caution:
      "AI 辅图，仅供详情页/氛围图参考，不替代真实主图：商品结构（肩带/领口/下摆）需人工比对；不替换 5 张标准套图。",
    button: "生成 3 张全躯干模特图",
    progress: ["生成正面全躯干", "生成侧身约 35°", "生成侧身约 65°"],
    merging: "合并结果",
    success: "已生成 3 张全躯干模特图；角度为近似值，请人工挑选并复核。",
    failure: "生成全躯干模特图失败",
  },
  lower_body_women: {
    title: "AI 下半身模特（腰胯/腿部，3 张辅图）",
    description:
      "以真实上传主图为参考，一次生成正面腰胯 + 侧身约 35° + 侧身约 65° 共 3 张，画面只覆盖腰胯与腿部。角度为近似值，需人工挑选；背面需补背面参考图。只追加到列表，不影响上面的套图生成。",
    caution:
      "AI 辅图，仅供详情页/氛围图参考，不替代真实主图：腰头、裆部、裤长与版型需人工比对；不替换 5 张标准套图。",
    button: "生成腰胯/腿部三角度",
    progress: ["生成正面腰胯", "生成侧身约 35°", "生成侧身约 65°"],
    merging: "合并结果",
    success: "已生成 3 张下半身模特图；角度为近似值，请人工挑选并复核。",
    failure: "生成下半身模特图失败",
  },
  lower_body_men: {
    title: "AI 男模腰胯/腿部（3 张辅图）",
    description:
      "以真实上传主图为参考，一次生成正面腰胯 + 侧身约 35° + 侧身约 65° 共 3 张男模图，画面只覆盖腰胯与腿部。角度为近似值，需人工挑选；背面需补背面参考图。只追加到列表，不影响上面的套图生成。",
    caution:
      "AI 辅图，仅供详情页/氛围图参考，不替代真实主图：腰头、囊袋/裆部、裤长与版型需人工比对；不替换 5 张标准套图。",
    button: "生成腰胯/腿部三角度",
    progress: ["生成正面腰胯", "生成侧身约 35°", "生成侧身约 65°"],
    merging: "合并结果",
    success: "已生成 3 张男模腰胯/腿部图；角度为近似值，请人工挑选并复核。",
    failure: "生成男模腰胯/腿部图失败",
  },
};

/** 图片角标文案：普通图按 kind，模特图按 filename + 当前取景形态细分。 */
function imageLabel(image: ProductImage, presentation: ModelPresentation) {
  const labels = MODEL_SHOT_LABELS[presentation];
  // 多图编辑图单独一个角标，避免和“正面”AI 模特图混淆。
  if (image.kind === "model" && image.filename === "ai-model-edit.png") {
    return "AI 编辑·正面";
  }
  if (image.kind === "model" && labels[image.filename]) {
    return labels[image.filename];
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
  // 图片相关操作的状态：上传/删除/排序/生成长图/生成 AI 模特各自 busy，
  // 避免一个按钮的 loading 把整页锁死。
  const [product, setProduct] = useState<Product | null>(null);
  const [images, setImages] = useState<ProductImage[]>([]);
  const [generation, setGeneration] = useState<Generation | null>(null);
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [generateProgress, setGenerateProgress] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [deleting, setDeleting] = useState<string | null>(null);
  const [dragId, setDragId] = useState<string | null>(null);
  const [overId, setOverId] = useState<string | null>(null);
  const [savingOrder, setSavingOrder] = useState(false);
  const [longing, setLonging] = useState(false);
  // 实验面板独立状态：和主生成互不阻塞，一个在跑另一个仍可操作。
  const [modelBusy, setModelBusy] = useState(false);
  const [modelProgress, setModelProgress] = useState(0);
  // AI 多图编辑是同步的 Pillow 接口，耗时短，不需要假进度条，只用 busy 防重入。
  const [editBusy, setCompositeBusy] = useState(false);
  const [longPreview, setLongPreview] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  // t84：TikTok 平台硬闸门检查结果。按 generationId 关联，避免切换文案版本时把旧结果当新结果用。
  // result 为 null 且 error 为空表示还在检查；error 非空表示检查请求失败（同样先禁用导出，避免误以为可导出）。
  const [platformGate, setPlatformGate] = useState<{
    generationId: string;
    result: ComplianceResult | null;
    error: string;
  } | null>(null);
  const [platformGateLoading, setPlatformGateLoading] = useState(false);
  const [platformCheckSeq, setPlatformCheckSeq] = useState(0);

  // 统一刷新：产品、图片、文案版本并发拉取。
  // 版本优先级：服务端 active_generation_id > sessionStorage 记录 > 列表第一条。
  async function refresh() {
    const [nextProduct, nextImages, generations] = await Promise.all([
      getProduct(id),
      listProductImages(id),
      listGenerations(id),
    ]);
    setProduct(nextProduct);
    // 第 6 步只展示标准套图、AI 模特和用户自定义图；历史 AI 背景不再展示。
    setImages(nextImages.filter((image) => image.kind !== "background"));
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
        setImages(nextImages.filter((image) => image.kind !== "background"));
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

  // t84：TikTok 的导出闸门包含平台规则，但 workflow/generation 上只带通用分；
  // 这里在进入第 6 步或切换文案版本时按需调一次 checkCompliance（只读校验、不发图、不改库），
  // 把阻断原因和人工复核 warning 取回来。非 TikTok 不发请求，保持原有体验。
  useEffect(() => {
    const active = generation;
    if (!active || active.platform !== "tiktok") return;
    let cancelled = false;
    (async () => {
      // 先让出当前任务再 setState，避免 react-hooks/set-state-in-effect 把 effect 里的同步 setState 判为级联渲染。
      await Promise.resolve();
      if (cancelled) return;
      setPlatformGateLoading(true);
      try {
        const result = await checkCompliance(active.id);
        if (!cancelled) setPlatformGate({ generationId: active.id, result, error: "" });
      } catch (err) {
        if (!cancelled) {
          setPlatformGate({
            generationId: active.id,
            result: null,
            error: err instanceof Error ? err.message : "TikTok 平台规则检查失败",
          });
        }
      } finally {
        if (!cancelled) setPlatformGateLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [generation, platformCheckSeq]);

  // 生成 5 张标准套图（第 6 步唯一的生成按钮）：
  // - 调用普通 image-set/generate，不再带 scene、不再生成 AI 背景；
  // - 进度条是估算值：接口不推送进度，用定时器缓慢推进避免“卡在 8%”；
  // - 成功后只 refresh 一次，直接以服务端返回/列表为准，避免本地拼错误；
  // - 409/401（未确认文案、合规未满 100）交给 onBlocked 统一提示。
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
      const result = await generateImageSet(id, undefined, active.id);
      await refresh();
      onRefresh?.();
      setNotice(
        `已生成 ${result.length} 张标准套图；可以继续插入、删除或排序图片。`,
      );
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

  // “AI 模特”实验入口：不并入 5 张标准套图主流程，也不替换主“生成套图”按钮。
  // 文胸生成上半身，女裤/男裤生成下半身腰胯/腿部，具体文案由 modelCopy 决定。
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
        setError(`${modelCopy.failure}，请稍后重试`);
        return;
      }
      setImages((prev) => [...prev, ...result.images]);
      // 后端 warning 永远非空：全成功是复核提示，部分失败会追加失败构图与原因。
      // 图片已成功落库，所以放 notice，不能放 error 把用户吓一跳。
      setNotice(
        result.images.length < 3
          ? `本次成功 ${result.images.length}/3 张。${result.warning}`
          : (result.warning ?? modelCopy.success),
      );
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      setError(err instanceof Error ? err.message : modelCopy.failure);
    } finally {
      window.clearInterval(timer);
      setModelBusy(false);
    }
  }

  /**
   * “AI 多图编辑（实验）”入口：仅裤装（女裤/男裤）显示，和“生成腰胯/腿部三角度”并列。
   *
   * 为什么单独成入口：它把真实平铺图和 AI 正面底图一起交给多图编辑模型，
   * 比纯生成更贴商品结构；但仍可能简化高腰/侧拼/花纹，
   * 所以只作为“简单平铺正面款”的实验示意，不能替代真实主图。
   *
   * 前置：后端要求已有一张 kind=model/source=ai 且文件名含 front 的正面底图，
   * 以及一张 source=upload 的真实平铺图；否则返回 400，页面只展示错误、不写库。
   * 一次固定 1 张，容量按“当前 + 1”预检；没有底图时后端先现场生成正面底图再编辑；warning 原样放 notice。
   */
  async function generateModelEdit() {
    if (editBusy || modelBusy) return;
    if (
      product?.garment_type !== "women_panty" &&
      product?.garment_type !== "men_panty"
    ) {
      setError("AI 多图编辑目前只支持裤装");
      return;
    }
    if (images.length + 1 > 20) {
      setError(
        images.length >= 20
          ? "单款套图已满 20 张（单款上限），请先删除一些图片再编辑"
          : "剩余不足 1 张（单款上限 20 张），请先删除一些图片再编辑",
      );
      return;
    }
    setCompositeBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await editModelImage(id);
      // 只追加本次 1 张，不清空已有图；角标由 imageLabel 按 filename 识别。
      setImages((prev) => [...prev, result.image]);
      // warning 是后端给的完整复核提示（含“仅供示意/不能替代主图”），不要改写。
      setNotice(result.warning);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      // t41 起高腰/侧拼等高风险版型返回 422：后端早退、不写库、不占容量，
      // 前端只展示 detail 里的中文原因，不追加图片、不显示成功角标/notice。
      setError(err instanceof Error ? err.message : "AI 多图编辑失败");
    } finally {
      setCompositeBusy(false);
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
      setNotice("已按当前顺序生成长图；下载素材包时会一并导出。");
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 401)) {
        onBlocked?.(err.message);
      }
      setError(err instanceof Error ? err.message : "生成长图失败");
    } finally {
      setLonging(false);
    }
  }

  // 下载完整素材包：第 6 步右上角唯一的导出按钮（第 1–5 步不再有下载入口）。
  // 使用合规修正后的正文（corrected），保证导出内容与第 4 步看到的最终文案一致。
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
    setNotice("");
    try {
      const corrected = readCorrected(id);
      const content =
        corrected?.generationId === active.id ? corrected.content : undefined;
      const blob = await exportGeneration(active.id, content);
      saveBlob(blob, `bundle-${product?.sku ?? id}.zip`);
      // 仅人工复核类 skipped 时导出是 200，但人工复核项没有被自动验证：
      // 后端不会再抛错，前端必须自己把 warning 留在页面上（不要静默下载完就消失）。
      const gateForActive =
        platformGate?.generationId === active.id ? platformGate : null;
      const warning =
        active.platform === "tiktok" &&
        gateForActive?.result?.manual_review_required
          ? gateForActive.result.manual_review_warning ??
            "人工复核项未自动验证，导出仅代表通用 8 条与平台可自动判定规则通过。"
          : "";
      if (warning) {
        setNotice(`素材包已开始下载。warning：${warning}`);
        onRefresh?.();
      }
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

  // 模特面板对所有品类开放：文胸取上半身，女裤/男裤取下半身腰胯/腿部。
  const presentation = modelPresentationFor(product.garment_type);
  const modelCopy = MODEL_COPY[presentation];
  // AI 多图编辑只对裤装开放；文胸面板不渲染这个次级入口。
  const isPants =
    product.garment_type === "women_panty" || product.garment_type === "men_panty";
  // 页面“共 N 张”把识别原图也算进去（与原图卡片数量一致）；
  // 但后端的 20 张上限只统计 product_images 行，不含原图，上传禁用要按 images.length 判断。
  const total = images.length + (product.image_url ? 1 : 0);
  const activeGeneration = generation;
  const activeGate = generationGate(activeGeneration);
  const activeReady = activeGate.ready;
  const gateMessage = activeGate.message;

  // t84：TikTok 平台硬闸门派生状态（全部来自后端字段，禁止用 platform_score 推断）。
  const isTikTok = activeGeneration?.platform === "tiktok";
  const platformGateForActive =
    isTikTok && platformGate?.generationId === activeGeneration?.id ? platformGate : null;
  const platformResult = platformGateForActive?.result ?? null;
  const platformError = platformGateForActive?.error ?? "";
  // 刚进入页面/切换版本时 platformGate 还没回来，也算 loading，此时导出按钮应禁用而不是放行。
  const platformCheckLoading =
    isTikTok && (platformGateLoading || !platformGateForActive);
  const platformFailedChecks =
    platformResult?.platform_checks?.filter(
      (check) => check.level === "warn" || check.level === "high",
    ) ?? [];
  const platformBlockingSkipped = platformResult?.platform_blocking_skipped ?? [];
  const platformBlockingDetails = platformBlockingSkipped.map((ruleId) => ({
    ruleId,
    detail: platformResult?.rules_skipped_details?.find((item) => item.rule_id === ruleId),
  }));
  const platformManualRequired = Boolean(platformResult?.manual_review_required);
  const platformManualFields = platformResult?.manual_fields ?? [];
  const platformManualRuleIds = platformResult?.manual_review_rule_ids ?? [];
  const platformPendingRuleIds = platformResult?.manual_review_pending_rule_ids ?? [];
  const platformManualConfirmed = platformResult?.manual_review_confirmed === true;
  const platformManualReviews = platformResult?.manual_reviews ?? [];
  // t93：manual_reviews 同时包含已撤销/驳回历史记录，只有 status=confirmed 才算当前已确认。
  const platformConfirmedReviews = platformManualReviews.filter(
    (review) => review.status === "confirmed",
  );
  const platformAuditReviews = platformManualReviews.filter(
    (review) => review.status !== "confirmed" || review.revoked_at,
  );
  // t89：manual-only skipped 不再算“平台未通过”。纯人工复核 pending 时
  // platform_export_allowed 仍为 true，但 export_allowed=false、导出会 409；
  // 前端要把“平台自动规则通过”与“人工确认未完成”分开提示，按钮文案也要不同。
  const platformManualPending =
    isTikTok &&
    Boolean(platformResult) &&
    platformManualRuleIds.length > 0 &&
    !platformManualConfirmed &&
    !platformResult?.platform_error &&
    !platformResult?.platform_fallback &&
    platformBlockingSkipped.length === 0 &&
    platformFailedChecks.length === 0;
  const platformBlocked =
    isTikTok &&
    Boolean(platformResult) &&
    (Boolean(platformResult?.platform_error) ||
      Boolean(platformResult?.platform_fallback) ||
      platformBlockingSkipped.length > 0 ||
      platformFailedChecks.length > 0 ||
      (platformResult?.platform_export_allowed === false && !platformManualPending));
  const platformManualWarning =
    platformResult?.manual_review_warning ??
    (platformManualRequired
      ? "人工复核项未自动验证，导出仅代表通用 8 条与平台可自动判定规则通过。"
      : "");
  // 导出总闸门：通用（已确认 + 100 分）+ TikTok 平台检查通过且没有阻断项。
  // 注意：生成长图/套图仍只看 activeReady，不受平台规则影响，避免把“导出闸门”扩大成全页锁死。
  const platformExportReady =
    !isTikTok ||
    (!platformCheckLoading && !platformError && !platformBlocked && !platformManualPending);

  return (
    <div className="text-[#1f2a2a]">
      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductNav
          actions={
            <>
              {/* 不在这里放“添加图片”：网格底部已有“插入自己的图片”卡片（同一 inputRef），
                  两个入口会让人以为要分别操作。工具栏只保留长图与素材包。 */}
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
                disabled={
                  !activeGeneration ||
                  exporting ||
                  !activeReady ||
                  !platformExportReady ||
                  platformManualPending
                }
                onClick={downloadBundle}
                title={
                  isTikTok && platformBlocked
                    ? "TikTok 平台规则未通过，导出会被 409 拒绝，请查看页面上的阻断原因"
                    : isTikTok && platformManualPending
                      ? "人工复核项尚未确认，导出会被 409 拒绝，请回到第 4 步完成确认"
                      : isTikTok && (platformCheckLoading || platformError)
                        ? "正在核对 TikTok 平台规则"
                        : undefined
                }
                type="button"
              >
                {exporting
                  ? "打包中…"
                  : isTikTok && platformBlocked
                    ? "平台未通过，无法导出"
                    : isTikTok && platformManualPending
                      ? "待人工确认，无法导出"
                      : isTikTok && (platformCheckLoading || platformError)
                        ? "平台规则核对中…"
                        : "下载素材包"}
              </button>
            </>
          }
          garmentType={product.garment_type ?? "bra"}
          sku={product.sku}
          status={product.status}
          marketRegion={product.market_region}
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
        {/* t84：以下三块只在 TikTok 显示，解释“为什么现在不能导出/为什么可导出但要人工复核”。 */}
        {isTikTok && platformCheckLoading ? (
          <div className="mb-4 rounded-lg border border-[#d9e2e0] bg-[#f7faf9] px-4 py-3 text-sm text-[#5b6b6b]">
            正在核对 TikTok 平台规则（导出闸门）…
          </div>
        ) : null}
        {isTikTok && platformError ? (
          <div className="mb-4 rounded-lg border border-[#f1c7c2] bg-[#fdf2f0] px-4 py-3 text-sm text-[#b42318]">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>TikTok 平台规则检查失败：{platformError}。请重新检查后再导出。</span>
              <button
                className="rounded-lg border border-[#f1c7c2] bg-white px-3 py-1.5 text-xs font-medium text-[#b42318] hover:bg-[#fbeae6]"
                onClick={() => setPlatformCheckSeq((seq) => seq + 1)}
                type="button"
              >
                重新检查平台规则
              </button>
            </div>
          </div>
        ) : null}
        {isTikTok && platformBlocked && platformResult ? (
          <div className="mb-4 rounded-lg border border-[#f1c7c2] bg-[#fdf2f0] px-4 py-3 text-sm text-[#b42318]">
            <div className="font-semibold">
              TikTok 平台规则未通过，导出会被 409 拒绝（不是网络错误，是后端导出闸门）
            </div>
            <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-5">
              {platformResult.platform_error ? (
                <li>{platformResult.platform_error}</li>
              ) : null}
              {platformResult.platform_fallback ? (
                <li>TikTok 平台规则数据未加载，无法完成平台合规检查（platform_fallback=true）。</li>
              ) : null}
              {platformFailedChecks.map((check) => (
                <li key={check.rule_id}>
                  <b>{check.rule_id}</b>（{check.level}）：{check.message}
                </li>
              ))}
              {platformBlockingDetails.map(({ ruleId, detail }) => (
                <li key={ruleId}>
                  <b>{ruleId}</b>（blocking skipped）：
                  {detail?.missing_fields?.length
                    ? `缺少数据 ${detail.missing_fields
                        .map(
                          (field) =>
                            `${detail.missing_field_labels?.[field] ?? dataFieldLabel(field)}（${field}）`,
                        )
                        .join("、")}`
                    : "未列出缺失字段（见第 4 步平台规则明细）"}
                  {detail?.detail ? `；${detail.detail}` : ""}
                </li>
              ))}
              {platformFailedChecks.length === 0 &&
              platformBlockingSkipped.length === 0 &&
              !platformResult.platform_fallback ? (
                <li>平台规则未通过（platform_export_allowed=false），请回到第 4 步查看明细。</li>
              ) : null}
            </ul>
            <div className="mt-2 text-xs">
              解决方式：回到第 4 步按提示补齐数据或修正平台规则；仅“人工复核”类不会阻断导出。
            </div>
          </div>
        ) : null}
        {isTikTok && platformManualPending && !platformBlocked ? (
          <div className="mb-4 rounded-lg border border-[#efd3a3] bg-[#fdf6e9] px-4 py-3 text-sm text-[#8a5a0a]">
            <div className="font-semibold">
              人工复核待确认：平台自动规则已通过，但人工复核项尚未确认，导出会被 409 拒绝
            </div>
            <div className="mt-1 text-xs leading-5">
              待确认规则：{platformPendingRuleIds.length > 0 ? platformPendingRuleIds.join("、") : "—"}
            </div>
            {platformManualFields.length > 0 ? (
              <div className="mt-1 text-xs leading-5">
                需人工确认字段：
                {platformManualFields
                  .map((field) => `${dataFieldLabel(field)}（${field}）`)
                  .join("、")}
              </div>
            ) : null}
            <div className="mt-1 text-xs leading-5">
              请回到第 4 步“人工复核确认”逐条勾选并保存；确认后按钮会变为可导出，导出仍会附带人工复核 warning。
            </div>
            {platformAuditReviews.length > 0 ? (
              <div className="mt-2 rounded border border-[#efd3a3] bg-white/60 px-2.5 py-2 text-xs leading-5">
                <div className="font-medium text-[#8a5a0a]">撤销 / 驳回记录（不计为已确认）</div>
                {platformAuditReviews.map((review) => (
                  <div className="mt-1 text-[#5b6b6b]" key={review.id}>
                    {review.rule_id}：
                    {review.status === "revoked"
                      ? "已撤销 · 待重新确认"
                      : review.status === "rejected"
                        ? "已驳回 · 待重新确认"
                        : "已重新确认"}
                    {" · "}最近撤销/驳回：操作人 {review.revoked_by || "—"} · 时间{" "}
                    {review.revoked_at
                      ? new Date(review.revoked_at).toLocaleString("zh-CN")
                      : "—"}
                    {review.review_note ? ` · 原因：${review.review_note}` : ""}
                  </div>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}
        {isTikTok && !platformBlocked && platformManualRequired && platformResult ? (
          <div className="mb-4 rounded-lg border border-[#efd3a3] bg-[#fdf6e9] px-4 py-3 text-sm text-[#8a5a0a]">
            <div className="font-semibold">
              人工复核 warning（不阻断导出，但人工复核项未被自动验证）
            </div>
            <p className="mt-1 text-xs leading-5">{platformManualWarning}</p>
            {platformManualFields.length > 0 ? (
              <div className="mt-2 text-xs">
                <span className="font-medium">manual_fields：</span>
                <span className="flex flex-wrap gap-1">
                  {platformManualFields.map((field) => (
                    <span
                      className="inline-flex items-center gap-1 rounded border border-[#efd3a3] bg-white px-1.5 py-0.5 text-[10px]"
                      key={field}
                      title={field}
                    >
                      {dataFieldLabel(field)}
                      <span className="text-[#9a6512]">（{field}）</span>
                    </span>
                  ))}
                </span>
              </div>
            ) : null}
            {platformManualRuleIds.length > 0 ? (
              <div className="mt-2 text-xs">
                <span className="font-medium">manual_review_rule_ids：</span>
                <span className="break-all">{platformManualRuleIds.join("、")}</span>
              </div>
            ) : null}
            <div className="mt-2 text-xs">
              {platformManualConfirmed ? (
                <span className="text-[#0f6b5c]">
                  人工复核已确认（{platformConfirmedReviews.length} 条），可导出。
                  {platformConfirmedReviews.map((review) => (
                    <span className="mt-1 block text-[#5b6b6b]" key={review.id}>
                      {review.rule_id}：确认人 {review.confirmed_by || "—"} · 确认时间{" "}
                      {review.confirmed_at
                        ? new Date(review.confirmed_at).toLocaleString("zh-CN")
                        : "—"}
                      {review.note ? ` · 确认备注：${review.note}` : ""}
                      {review.revoked_at
                        ? ` · 最近撤销/驳回：操作人 ${review.revoked_by || "—"} · 时间 ${new Date(review.revoked_at).toLocaleString("zh-CN")}${
                            review.review_note ? ` · 原因：${review.review_note}` : ""
                          }`
                        : ""}
                    </span>
                  ))}
                </span>
              ) : (
                <span className="text-[#8a5a16]">
                  尚未确认：{platformPendingRuleIds.length > 0 ? platformPendingRuleIds.join("、") : "请回到第 4 步确认"}
                  （导出会被 409 拒绝）。
                </span>
              )}
            </div>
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
              5 张标准套图
            </div>
            <div className="mt-1 max-w-xl text-xs text-[#8a9a9a]">
              主图 / 卖点图 / 材质图 / 尺码图 / 场景图共 5 张，来自当前合规文案；一个按钮一次生成。重新生成只覆盖这 5 张标准套图，不影响你上传的图片。
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0b554a] disabled:opacity-60"
              disabled={!activeGeneration || generating || !activeReady}
              onClick={generate}
              type="button"
            >
              {generating
                ? "正在生成…"
                : images.some((image) => image.source === "generated")
                  ? "重新生成 5 张标准套图"
                  : "生成 5 张标准套图"}
            </button>
          </div>
          {generating ? (
            <div className="w-full pt-1">
              <div className="flex items-center justify-between text-xs text-[#5b6b6b]">
                <span>
                  {generateProgress < 30
                    ? "读取合规文案"
                    : generateProgress < 85
                      ? "生成 5 张标准套图"
                      : "整理结果"}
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

        {/* 实验入口单独成卡：不抢主按钮的位置，也不改变“生成套图”的调用链。
            模特面板不按品类隐藏，只切换文案与角标（见 MODEL_COPY）。 */}
        <div className="mb-5 rounded-xl border border-[#e8c98b] bg-[#fbf3e4]/50 px-5 py-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2 text-sm font-medium text-[#1f2a2a]">
                <span className="rounded-full bg-[#f3e2bd] px-2 py-0.5 text-[10px] font-semibold text-[#8a5a16]">
                  实验
                </span>
                {modelCopy.title}
              </div>
              <p className="mt-1 max-w-xl text-xs leading-5 text-[#8a9a9a]">
                {modelCopy.description}
              </p>
              <p className="mt-1 max-w-xl text-xs leading-5 text-[#8a5a16]">
                {modelCopy.caution}
              </p>
              {isPants ? (
                <p className="mt-1 max-w-xl text-xs leading-5 text-[#b42318]">
                  实验功能：只适合简单平铺正面款；高腰/侧拼/复杂结构可能失真，不能替代真实主图。
                </p>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <button
                className="rounded-lg border border-[#e8c98b] bg-white px-4 py-2 text-xs font-medium text-[#8a5a16] hover:bg-[#f7e8c9] disabled:cursor-not-allowed disabled:opacity-50"
                disabled={modelBusy || images.length + 3 > 20}
                onClick={generateModel}
                type="button"
              >
                {modelBusy ? "正在生成…" : modelCopy.button}
              </button>
              {isPants ? (
                <button
                  className="rounded-lg border border-[#cfe0da] bg-[#eaf4f0] px-4 py-2 text-xs font-medium text-[#0f6b5c] hover:bg-[#dceee7] disabled:cursor-not-allowed disabled:opacity-50"
                  disabled={editBusy || modelBusy || images.length + 1 > 20}
                  onClick={generateModelEdit}
                  type="button"
                >
                  {editBusy ? "编辑中…" : "AI 多图编辑（实验）"}
                </button>
              ) : null}
            </div>
          </div>
          {modelBusy ? (
            <div className="mt-3">
              <div className="flex items-center justify-between text-xs text-[#8a5a16]">
                <span>
                  {modelProgress < 30
                    ? modelCopy.progress[0]
                    : modelProgress < 55
                      ? modelCopy.progress[1]
                      : modelProgress < 85
                        ? modelCopy.progress[2]
                        : modelCopy.merging}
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
              当前 {images.length} 张，生成三角度模特需 3 张，剩余不足 3 张（单款上限 20 张）；
              删除一些图片后才能继续生成模特图。
            </p>
          ) : null}
          {isPants && images.length >= 20 ? (
            <p className="mt-2 text-[11px] text-[#b42318]">
              当前 {images.length} 张，已满 20 张（单款上限），删除一些图片后才能多图编辑。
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
            const label = imageLabel(image, presentation);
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
            disabled={uploading || images.length >= 20}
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
                  按当前图片顺序拼接，可在这里预览；下载统一走右上角“下载素材包”。
                </div>
              </div>
            </div>
            <div className="mt-4 max-h-[520px] overflow-y-auto rounded-lg border border-[#e1e9e6] bg-[#f4f7f6]">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img alt="详情长图预览" className="w-full" src={longPreview} />
            </div>
          </div>
        ) : null}

        <div className="mt-8 rounded-xl border border-[#f0dfbd] bg-[#fbf3e4] p-5 text-xs leading-5 text-[#8a5a16]">
          完整素材包包含：5 张标准套图、AI 模特辅图、你插入的图片、详情长图、listing、尺码表、合规报告和 manifest。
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
