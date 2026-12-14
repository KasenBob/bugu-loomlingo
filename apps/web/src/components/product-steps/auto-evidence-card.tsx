"use client";

/**
 * 第 2 步「自动 OCR / 视觉证据」卡片（t94 后端 / t95 前端）
 *
 * 位置：recognize-attributes-step.tsx 第 2 步，紧跟卖家资料卡片之后。
 * 输入：product（父组件当前商品，含 ocr_text / visual_analysis / image_url）；
 *       invalidated（父组件重新识别后置 true，表示旧的自动结果已过期）；
 *       onUpdated(updated) 把 AI 提取 / 手工 OCR 保存后的商品回写父组件；
 *       onInvalidatedChange(false) 在重新 AI 提取成功后清掉失效标记。
 * 输出：调用 runAutoEvidence 触发 Qwen 自动 OCR/视觉分析；调用 updateProduct 保存
 *       手工 OCR；页面展示分析时间、模型、置信度、来源图和 visual_analysis 特征。
 * 依赖：lib/api 的 runAutoEvidence / updateProduct / listProductImages / API_BASE；
 *       components/auth-provider 的 useAuth 判断是否可编辑。
 * 阅读顺序：常量与展示工具 → 状态初始化 → 过期判断 → AI 提取 / 手工 OCR 处理 → JSX。
 *
 * 学生容易踩的坑：
 * - 自动证据的置信度阈值 0.65 写在后端（t94），这里只负责把 < 65% 或 usable=false
 *   标成“需人工复核”，绝不能把低置信结果显示成“通过”。
 * - 手工 ocr_text 优先于自动 OCR：AI 提取返回的 ocr_text 可能是已保留的手工文本，
 *   真正的自动文本是 auto_ocr_text；不要拿 ocr_text 和手工输入比较来判断谁是人工。
 * - “重新识别”不会立刻清掉数据库里的旧 visual_analysis（后端只排队后台重算），
 *   父组件通过 invalidated 让卡片隐藏旧结果；用户点击“重新 AI 提取”拿到新结果后
 *   才清除标记，保证页面不展示过期证据。
 * - 图片变化（新增/删除上传图、换主图）用 visual_analysis.evidence 里的 image_url
 *   与当前主图 + 前 2 张上传图比较；不一致就视为失效，而不是继续拿旧 OCR 当证据。
 * - 后端权限为 admin/labeler/owner；reviewer 只读，所以按钮和文本框要按角色禁用。
 */

import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import {
  API_BASE,
  listProductImages,
  runAutoEvidence,
  updateProduct,
  type AutoEvidenceImage,
  type Product,
  type ProductImage,
} from "@/lib/api";

const INPUT_CLASS =
  "mt-1 w-full rounded-md border border-[#d9e2e0] bg-white px-2 py-1.5 text-[11px] text-[#1f2a2a] outline-none placeholder:text-[#b5c1be] focus:border-[#0f6b5c] disabled:bg-[#f7faf9] disabled:text-[#8a9a9a]";

// visual_analysis 是“扁平特征 + 审计元数据”；下面只展示模型提取的特征，元数据单独渲染。
const FEATURE_FIELDS: { key: string; label: string }[] = [
  { key: "pattern", label: "图案" },
  { key: "lace", label: "蕾丝" },
  { key: "transparent", label: "透明" },
  { key: "exposed_skin", label: "暴露皮肤" },
  { key: "logo", label: "品牌 Logo" },
  { key: "brand_logo_text", label: "Logo 文字" },
  { key: "watermark", label: "水印" },
  { key: "watermark_text", label: "水印文字" },
  { key: "certification_marks", label: "认证标识" },
  { key: "certification_text", label: "认证文字" },
  { key: "text_overlay", label: "文字叠加" },
  { key: "blur", label: "模糊" },
  { key: "pixelation", label: "像素化" },
  { key: "obstruction_by_sticker_or_watermark", label: "贴纸/水印遮挡" },
  { key: "product_obscured", label: "商品被遮挡" },
  { key: "accessories_not_included", label: "配件未包含" },
  { key: "items_not_delivered", label: "商品未交付" },
  { key: "misleading_before_after_comparison", label: "误导性前后对比" },
  { key: "misleading_effect_exaggeration", label: "夸大效果" },
  { key: "untrue_omission", label: "虚假遗漏" },
  { key: "authentic_product_reflection", label: "真实反映商品" },
  { key: "consistent_with_listing", label: "与 Listing 一致" },
  { key: "background", label: "背景" },
  { key: "product_coverage_percent", label: "商品占比" },
  { key: "front_view_in_entirety", label: "正面完整展示" },
  { key: "not_cropped", label: "未被裁切" },
  { key: "color_image", label: "彩色图片" },
  { key: "high_quality", label: "图片清晰" },
  { key: "different_angles", label: "多角度" },
  { key: "no_duplicate_same_angle", label: "无重复角度" },
  { key: "origin_text", label: "原产地文字" },
  { key: "composition_text", label: "成分文字" },
  { key: "size_text", label: "尺码文字" },
  { key: "care_text", label: "洗护文字" },
];

// 把相对 /media/... 转成可访问的完整 URL；已经是 http(s) 的图片地址原样返回。
function imageSrc(url: string): string {
  return url.startsWith("http://") || url.startsWith("https://")
    ? url
    : `${API_BASE}${url}`;
}

function formatFeatureValue(value: unknown, key: string): string {
  if (typeof value === "boolean") return value ? "是" : "否";
  if (key === "product_coverage_percent" && typeof value === "number") {
    return `${value}%`;
  }
  if (typeof value === "number") return String(value);
  if (typeof value === "string") return value;
  if (Array.isArray(value)) {
    return value.map((item) => String(item)).join("、");
  }
  return JSON.stringify(value);
}

// 把 visual_analysis.evidence 收窄成结构化数组；历史数据可能缺失或不是数组。
function parseEvidence(raw: unknown): AutoEvidenceImage[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const record = item as Record<string, unknown>;
    if (typeof record.image_url !== "string" || !record.image_url) return [];
    return [
      {
        image_url: record.image_url,
        role: typeof record.role === "string" ? record.role : "detail",
        mtime_ns:
          typeof record.mtime_ns === "number" ? record.mtime_ns : undefined,
        mtime: typeof record.mtime === "number" ? record.mtime : undefined,
        size_bytes:
          typeof record.size_bytes === "number" ? record.size_bytes : undefined,
        source: typeof record.source === "string" ? record.source : undefined,
      },
    ];
  });
}

export function AutoEvidenceCard({
  product,
  invalidated,
  onUpdated,
  onInvalidatedChange,
}: {
  product: Product;
  invalidated: boolean;
  onUpdated: (updated: Product) => void;
  onInvalidatedChange: (invalidated: boolean) => void;
}) {
  const { user } = useAuth();
  const canEdit =
    !!user && ["admin", "labeler", "user"].includes(user.role);

  // 先推导“服务端生效 OCR 是否是人工值”，再初始化手工文本框：
  // 自动 OCR 只展示在“自动 OCR 文本”只读区，不预填进“手工 OCR”输入框，
  // 否则重新识别/图片变更后，过期 AI 文本会看起来像用户手填的内容。
  const visual =
    product.visual_analysis && typeof product.visual_analysis === "object"
      ? product.visual_analysis
      : null;
  const autoOcr =
    typeof visual?.ocr_text === "string" ? visual.ocr_text.trim() : "";
  const effectiveOcr = (product.ocr_text ?? "").trim();
  const manualFromServer =
    effectiveOcr && effectiveOcr !== autoOcr ? effectiveOcr : "";

  const [running, setRunning] = useState(false);
  const [savingOcr, setSavingOcr] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [ocrText, setOcrText] = useState(manualFromServer);
  const [ocrDirty, setOcrDirty] = useState(false);
  // 上传图列表只用于判断“图片是否变化”，加载失败不影响证据展示。
  const [images, setImages] = useState<ProductImage[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    listProductImages(product.id)
      .then((rows) => {
        if (!cancelled) setImages(rows);
      })
      .catch(() => {
        if (!cancelled) setImages([]);
      });
    return () => {
      cancelled = true;
    };
  }, [product.id]);

  const hasAiAnalysis = visual?.source === "ai";
  const evidence = hasAiAnalysis ? parseEvidence(visual?.evidence) : [];
  const confidence =
    typeof visual?.confidence === "number" ? visual.confidence : 0;
  const usable =
    hasAiAnalysis && visual?.usable !== false && confidence >= 0.65;
  const lowConfidence = hasAiAnalysis && !usable;
  const model = typeof visual?.model === "string" ? visual.model : "";
  const analyzedAt =
    typeof visual?.analyzed_at === "string" ? visual.analyzed_at : "";
  const summary = typeof visual?.summary === "string" ? visual.summary.trim() : "";

  // 后端默认取“主图 + 前 2 张 source=upload & kind=upload 的上传图”做自动证据。
  // 当前图片集合与 evidence 不一致，说明图片在分析后被换/增/删，旧证据已过期。
  const uploadUrls = (images ?? [])
    .filter((image) => image.source === "upload" && image.kind === "upload")
    .sort((left, right) => left.sort_order - right.sort_order)
    .slice(0, 2)
    .map((image) => image.image_url);
  const expectedUrls = [product.image_url ?? "", ...uploadUrls]
    .filter((url, index, list) => Boolean(url) && list.indexOf(url) === index);
  const evidenceUrls = evidence.map((item) => item.image_url);
  const imageChanged =
    images !== null &&
    evidenceUrls.length > 0 &&
    (expectedUrls.some((url) => !evidenceUrls.includes(url)) ||
      evidenceUrls.some((url) => !expectedUrls.includes(url)));
  const stale = invalidated || imageChanged;

  const manualOverride = Boolean(effectiveOcr) && effectiveOcr !== autoOcr;
  const ocrSource = !effectiveOcr
    ? "缺失"
    : stale && !manualOverride
      ? "缺失（旧 AI 提取已失效，待重新提取）"
      : manualOverride
        ? "人工填写（优先于 AI）"
        : "AI 提取";

  const featureEntries = hasAiAnalysis
    ? FEATURE_FIELDS.flatMap(({ key, label }) => {
        const value = visual?.[key];
        if (value === null || value === undefined || value === "") return [];
        return [{ key, label, text: formatFeatureValue(value, key) }];
      })
    : [];
  const statusLabel = stale
    ? "已失效 · 需重新提取"
    : running
      ? "AI 提取中…"
      : !hasAiAnalysis
        ? "尚未 AI 提取"
        : lowConfidence
          ? "AI 低置信 · 需人工复核"
          : "AI 已提取";

  async function extract() {
    if (!canEdit || running) return;
    setRunning(true);
    setError(null);
    setNotice(null);
    try {
      const result = await runAutoEvidence(product.id);
      // 用响应更新本地商品：后端已把 visual_analysis / ocr_text 写库；
      // 若用户手工改过 OCR，result.ocr_text 就是手工值，不会被自动结果覆盖。
      onUpdated({
        ...product,
        ocr_text: result.ocr_text,
        visual_analysis: result.visual_analysis,
      });
      // 自动 OCR 只展示在只读区，不写入手工输入框；只有已保留的手工值才回填。
      if (!ocrDirty) {
        setOcrText(result.manual_overridden ? result.ocr_text ?? "" : "");
      }
      onInvalidatedChange(false);
      const pct = Math.round(result.confidence * 100);
      if (!result.usable) {
        setNotice(
          `AI 提取完成，但置信度 ${pct}% 低于 65%，已标记“需人工复核”，不会计为通过。${
            result.manual_overridden ? "已保留手工 OCR 文本。" : ""
          }`,
        );
      } else {
        setNotice(
          `AI 已提取 OCR/视觉${result.cached ? "（缓存命中，未重复调用模型）" : ""}。${
            result.manual_overridden ? "已保留手工 OCR 文本，未被覆盖。" : ""
          }`,
        );
      }
    } catch (err) {
      const message =
        err instanceof Error && err.message ? err.message : "请稍后重试。";
      setError(`AI 提取失败：${message} 可继续使用手工 OCR / 人工复核。`);
    } finally {
      setRunning(false);
    }
  }

  async function saveOcr() {
    if (!canEdit || savingOcr) return;
    setSavingOcr(true);
    setError(null);
    setNotice(null);
    try {
      const trimmed = ocrText.trim();
      // 空字符串要显式传 null（清空），否则后端 PATCH 会忽略空值。
      const updated = await updateProduct(product.id, {
        ocr_text: trimmed ? trimmed : null,
      });
      onUpdated(updated);
      setOcrText(updated.ocr_text ?? "");
      setOcrDirty(false);
      setNotice(
        trimmed
          ? "手工 OCR 已保存：平台规则会优先使用这段人工文本。"
          : "OCR 已清空；若已有 AI 证据且需要自动文本，可重新点击“AI 提取”。",
      );
    } catch (err) {
      const message =
        err instanceof Error && err.message ? err.message : "请稍后重试。";
      setError(`保存 OCR 失败：${message}`);
    } finally {
      setSavingOcr(false);
    }
  }

  return (
    <section className="mt-4 rounded-2xl border border-[#e1e9e6] bg-white p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold">自动 OCR / 视觉证据（AI）</h2>
          <p className="mt-1 text-[10px] leading-5 text-[#5b6b6b]">
            AI 只看图片像素提取 OCR 与视觉事实，用于 TikTok 平台规则中
            “图片文字 / 视觉 / 侵权”等自动判定；低置信或未提取时不会伪造通过，可手工填写 OCR 或到第 4 步人工复核。
          </p>
        </div>
        <span
          className={`shrink-0 rounded-full px-2 py-0.5 text-[9px] font-semibold ${
            stale
              ? "bg-[#c8912f] text-white"
              : running
                ? "bg-[#5b6b6b] text-white"
                : !hasAiAnalysis
                  ? "bg-[#e8efec] text-[#5b6b6b]"
                  : lowConfidence
                    ? "bg-[#c8912f] text-white"
                    : "bg-[#0f6b5c] text-white"
          }`}
        >
          {statusLabel}
        </span>
      </div>

      {stale ? (
        <div className="mt-3 rounded-lg border border-[#efd3a3] bg-[#fffaf1] px-3 py-2 text-[10px] leading-5 text-[#8a5a0a]">
          {invalidated
            ? "重新识别后，旧的自动证据已失效；请点击“重新 AI 提取”重跑，页面不会继续展示过期结果。"
            : "当前图片与 AI 分析时的来源图不一致（图片已变更），旧证据已失效；请重新 AI 提取或手工填写 OCR。"}
        </div>
      ) : !hasAiAnalysis ? (
        <p className="mt-3 rounded-lg border border-[#e1e9e6] bg-[#f7faf9] px-3 py-2 text-[10px] leading-5 text-[#5b6b6b]">
          尚未进行 AI 提取。识别成功后后端通常会后台自动触发；若没有结果（例如未配置模型或调用失败），可点击下方按钮手动重试，不影响手工 OCR / 人工复核流程。
        </p>
      ) : (
        <>
          <div className="mt-3 grid gap-2 text-[10px] leading-5 text-[#5b6b6b] sm:grid-cols-2">
            <p>
              分析时间：
              <span className="text-[#1f2a2a]">
                {analyzedAt
                  ? new Date(analyzedAt).toLocaleString("zh-CN")
                  : "未记录"}
              </span>
            </p>
            <p>
              模型：
              <span className="text-[#1f2a2a]">{model || "未记录"}</span>
            </p>
            <p>
              置信度：
              <span
                className={
                  lowConfidence
                    ? "font-semibold text-[#8a5a0a]"
                    : "font-semibold text-[#0f6b5c]"
                }
              >
                {Math.round(confidence * 100)}%
              </span>
              {lowConfidence ? " · 需人工复核（不会自动判定为通过）" : ""}
            </p>
            <p>
              生效 OCR 来源：
              <span className="font-semibold text-[#1f2a2a]">{ocrSource}</span>
            </p>
          </div>

          {lowConfidence ? (
            <p className="mt-2 rounded-lg border border-[#efd3a3] bg-[#fffaf1] px-3 py-2 text-[10px] leading-5 text-[#8a5a0a]">
              AI 置信度低于 65% 或结果不可用：平台规则会按“未判定 / 人工复核”处理，不会当作通过。
            </p>
          ) : null}

          {summary ? (
            <p className="mt-2 text-[10px] leading-5 text-[#1f2a2a]">
              视觉摘要：{summary}
            </p>
          ) : null}

          <div className="mt-3">
            <p className="text-[10px] font-semibold text-[#1f2a2a]">来源图</p>
            {evidence.length > 0 ? (
              <div className="mt-1 flex flex-wrap gap-2">
                {evidence.map((item, index) => (
                  <a
                    className="flex items-center gap-2 rounded-lg border border-[#e1e9e6] bg-[#f7faf9] p-1.5 text-[9px] text-[#5b6b6b] hover:border-[#0f6b5c]"
                    href={imageSrc(item.image_url)}
                    key={`${item.image_url}-${index}`}
                    rel="noreferrer"
                    target="_blank"
                  >
                    {/* 缩略图使用原始 <img>，域名未在 next.config 的 images 白名单中。 */}
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img
                      alt={`来源图 ${index + 1}`}
                      className="h-12 w-12 rounded object-cover"
                      src={imageSrc(item.image_url)}
                    />
                    <span>
                      {item.role === "main" ? "主图" : "细节图"} · 来源{" "}
                      {item.source === "upload" ? "手工上传" : item.source ?? "系统"}
                    </span>
                  </a>
                ))}
              </div>
            ) : (
              <p className="mt-1 text-[10px] text-[#8a9a9a]">未记录来源图</p>
            )}
          </div>

          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            <div className="rounded-xl border border-[#e1e9e6] bg-[#f7faf9] p-2.5">
              <p className="text-[10px] font-semibold text-[#1f2a2a]">
                自动 OCR 文本
              </p>
              <p className="mt-1 max-h-32 overflow-y-auto whitespace-pre-wrap text-[10px] leading-5 text-[#5b6b6b]">
                {autoOcr || "未提取到可见文字"}
              </p>
            </div>
            <div className="rounded-xl border border-[#e1e9e6] bg-[#f7faf9] p-2.5">
              <p className="text-[10px] font-semibold text-[#1f2a2a]">
                视觉分析特征
              </p>
              {featureEntries.length > 0 ? (
                <dl className="mt-1 max-h-40 space-y-0.5 overflow-y-auto text-[10px] leading-5">
                  {featureEntries.map((item) => (
                    <div className="flex gap-1" key={item.key}>
                      <dt className="shrink-0 text-[#8a9a9a]">{item.label}：</dt>
                      <dd className="text-[#1f2a2a]">{item.text}</dd>
                    </div>
                  ))}
                </dl>
              ) : (
                <p className="mt-1 text-[10px] text-[#8a9a9a]">
                  模型未返回可用视觉特征（不伪造通过）
                </p>
              )}
            </div>
          </div>
        </>
      )}

      {error ? (
        <p className="mt-3 rounded-lg border border-[#ecc5bd] bg-[#fbeae6] px-3 py-2 text-xs text-[#7a2a1e]">
          {error}
        </p>
      ) : null}
      {/* 重新识别后旧的成功提示不能继续显示（stale 期间隐藏，成功重跑后真实恢复）；错误仍照常显示。 */}
      {notice && !stale ? (
        <p className="mt-3 rounded-lg border border-[#cfe0da] bg-[#f4faf7] px-3 py-2 text-[10px] leading-5 text-[#0f6b5c]">
          {notice}
        </p>
      ) : null}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button
          className="rounded-md bg-[#0f6b5c] px-3 py-1.5 text-[10px] font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:bg-[#9fb8b1]"
          disabled={!canEdit || running || savingOcr}
          onClick={() => void extract()}
          type="button"
        >
          {running
            ? "AI 提取中…"
            : stale || hasAiAnalysis
              ? "重新 AI 提取"
              : "AI 提取"}
        </button>
        {!canEdit ? (
          <span className="text-[9px] text-[#8a9a9a]">
            当前角色只读，仅管理员/标注员/商品所有者可运行 AI 提取或保存手工 OCR。
          </span>
        ) : null}
      </div>

      <div className="mt-3">
        <label className="text-[10px] font-semibold text-[#1f2a2a]">
          手工 OCR（可选；保存后优先于 AI 自动 OCR）
        </label>
        <textarea
          className={INPUT_CLASS}
          disabled={!canEdit}
          maxLength={4000}
          onChange={(event) => {
            setOcrText(event.target.value);
            setOcrDirty(true);
          }}
          placeholder="可手动粘贴图片上的文字；留空保存表示清空 OCR，不会用空值覆盖已保存的手工输入。"
          rows={3}
          value={ocrText}
        />
        <div className="mt-1 flex flex-wrap items-center justify-between gap-2">
          <span className="text-[9px] leading-4 text-[#8a9a9a]">
            当前生效 OCR 来源：{ocrSource}。手工文本保存后不会被 AI 提取覆盖；清空后需重新 AI 提取才能恢复自动 OCR。
          </span>
          <button
            className="rounded-md border border-[#0f6b5c] bg-white px-2.5 py-1 text-[10px] font-medium text-[#0f6b5c] hover:bg-[#f4faf7] disabled:cursor-not-allowed disabled:opacity-50"
            disabled={!canEdit || savingOcr || running}
            onClick={() => void saveOcr()}
            type="button"
          >
            {savingOcr ? "保存中…" : "保存手工 OCR"}
          </button>
        </div>
      </div>
    </section>
  );
}
