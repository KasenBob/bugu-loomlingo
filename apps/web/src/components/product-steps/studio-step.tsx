"use client";

/**
 * 向导第 3 步：内容工厂（生成 Listing 文案）
 *
 * 位置：products/[id]/page.tsx 的 step===3 渲染。
 * 输入：onRefresh（切换版本/生成后刷新父页面流程）、onBlocked（409 等门禁提示）。
 * 输出：生成或切换 generation，并把 active_generation_id 写回后端；右侧展示合规分与生成依据。
 * 依赖：lib/api 的 generateListing / listGenerations / setActiveGeneration / checkCompliance / getProduct。
 * 阅读顺序：常量与 map 工具 → 状态 → 加载 effect → 生成 → 切换版本同步 effect → 渲染。
 *
 * 关键设计：
 * - 平台/语言是“展示维度”，真正的文案存在 generations[`${platform}:${language}`] 里；
 * - 切换平台/语言只切展示，不会自动生成；点“生成文案”才调用模型；
 * - 生成时固定 variant="stable"（先出稳健版），其他变体只是前端预览切换。
 */

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { sizeChartColumns, sizeChartText, sizeChartTitle } from "@/lib/size-chart";

import { ProductNav } from "@/components/product-nav";
import {
  ApiError,
  checkCompliance,
  generateListing,
  getProduct,
  listGenerations,
  setActiveGeneration,
  type ComplianceResult,
  type Generation,
  type Product,
  type VariantPreview,
} from "@/lib/api";
import {
  getSelectedGenerationId,
  setSelectedGenerationId,
} from "@/lib/selected-generation";

// 维度类型收窄，避免手写字符串导致 key 拼错。
type Platform = "tiktok" | "shopee" | "lazada";
type Language = "en" | "id" | "th" | "zh";
type Variant = "stable" | "social" | "promo";

// 平台/语言/变体是前端展示枚举；后端返回未知值时会被过滤（见加载 effect）。
const PLATFORMS: { id: Platform; label: string }[] = [
  { id: "tiktok", label: "TikTok Shop" },
  { id: "shopee", label: "Shopee" },
  { id: "lazada", label: "Lazada" },
];

const LANGUAGES: { id: Language; label: string }[] = [
  { id: "en", label: "English" },
  { id: "id", label: "Bahasa Indonesia" },
  { id: "th", label: "ภาษาไทย" },
  { id: "zh", label: "中文原版" },
];

// 把 generations 数组转成 `${platform}:${language}` → Generation 的映射：
// - 默认取同平台同语言“最新创建的 stable 版本”（按 created_at 升序覆盖）；
// - 若用户/服务端显式选中了某个版本，则它覆盖映射，
//   否则从合规页返回时会显示最新但未合规的版本，导致“明明 100 分却显示未通过”。
function buildGenerationMap(
  items: Generation[],
  selectedId?: string | null,
): Record<string, Generation> {
  const map: Record<string, Generation> = {};
  for (const item of [...items].sort(
    (a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime(),
  )) {
    if (item.variant === "stable") {
      map[`${item.platform}:${item.language}`] = item;
    }
  }
  // 用户显式选中的版本优先于“同平台同语言最新 stable”：
  // 否则从合规页返回内容工厂时，会把 100 分版本覆盖成最新但未合规的版本。
  if (selectedId) {
    const selected = items.find((item) => item.id === selectedId);
    if (selected) {
      map[`${selected.platform}:${selected.language}`] = selected;
    }
  }
  return map;
}

// 三个文案变体的名称与卖点；只影响预览卡片，不影响生成参数。
const VARIANTS: { id: Variant; name: string; tag: string }[] = [
  { id: "stable", name: "稳健版", tag: "平台友好" },
  { id: "social", name: "种草版", tag: "TikTok 口播" },
  { id: "promo", name: "促销版", tag: "转化优先" },
];

const FALLBACK_PREVIEWS: VariantPreview[] = VARIANTS.map((item) => ({
  id: item.id,
  name: item.name,
  tag: item.tag,
  title: "生成后显示…",
  scores: { comp: 0, read: 0, kw: 0, culture: 0 },
  note: "",
}));

const SCORE_LABELS: { key: "comp" | "read" | "kw" | "culture"; label: string }[] = [
  { key: "comp", label: "合规" },
  { key: "read", label: "可读" },
  { key: "kw", label: "关键词" },
  { key: "culture", label: "文化" },
];

function scoreColor(value: number) {
  if (value >= 90) return "bg-[#0f6b5c]";
  if (value >= 80) return "bg-[#7aa99e]";
  return "bg-[#c8912f]";
}

// 假进度阶段文案：区间与 generateProgress 的推进节奏对应。
function generationStage(value: number) {
  if (value < 30) return "读取商品属性";
  if (value < 58) return "检索知识库";
  if (value < 86) return "生成文案";
  return "合规预检";
}

/**
 * 向导第 3 步的 props。
 * - onRefresh：生成/切换文案版本后让父页面重新拉 workflow（可能推进 current_step）。
 * - onBlocked：409（属性未确认等门禁）或 401 时把消息交给父页面统一提示。
 */
type StepProps = {
  onRefresh?: () => void;
  onBlocked?: (message: string) => void;
};

// 视图主体。注意它只负责“生成/展示”，门禁由父页面和后端 workflow 决定。
function StudioView({ onRefresh, onBlocked }: StepProps) {
  const params = useParams<{ id: string }>();
  const id = params.id;

  // generations 用 Record 而非数组：渲染时按当前 comboKey O(1) 取。
  // error 带 key 是为了区分“加载失败”和“生成失败”两种展示位置。
  const [product, setProduct] = useState<Product | null>(null);
  const [platform, setPlatform] = useState<Platform>("tiktok");
  const [language, setLanguage] = useState<Language>("en");
  const [variant, setVariant] = useState<Variant>("stable");
  const [generations, setGenerations] = useState<Record<string, Generation>>({});
  const [generating, setGenerating] = useState(false);
  const [actionError, setActionError] = useState("");
  const [loadingProduct, setLoadingProduct] = useState(true);
  const [error, setError] = useState<{ key: string; message: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [compliance, setCompliance] = useState<ComplianceResult | null>(null);
  const [generateProgress, setGenerateProgress] = useState(0);
  const syncedGenerationId = useRef<string | null>(null);

  // 当前选中组合；generation 可能为 null（该平台/语言还没生成过）。
  const comboKey = `${platform}:${language}`;
  const generation = generations[comboKey] ?? null;

  useEffect(() => {
    let cancelled = false;
    // 加载：产品 + 全部文案版本。
    // 选中版本优先级：服务端 active_generation_id > sessionStorage 记录。
    // 选中后把平台/语言/变体同步到 UI，保证“看到的就是当前版本”。
    // syncedGenerationId 记录已同步的版本，避免下面的 effect 重复调用 setActiveGeneration。
    Promise.all([getProduct(id), listGenerations(id)])
      .then(([data, items]) => {
        if (cancelled) return;
        setProduct(data);
        // 服务端 active 优先；sessionStorage 只在 active 尚未写入时兼容。
        const selectedId =
          data.active_generation_id ?? getSelectedGenerationId(id);
        const selected = selectedId
          ? items.find((item) => item.id === selectedId)
          : undefined;
        syncedGenerationId.current = selected?.id ?? null;
        setGenerations(buildGenerationMap(items, selectedId));
        if (selected) {
          if (PLATFORMS.some((item) => item.id === selected.platform)) {
            setPlatform(selected.platform as Platform);
          }
          if (LANGUAGES.some((item) => item.id === selected.language)) {
            setLanguage(selected.language as Language);
          }
          if (VARIANTS.some((item) => item.id === selected.variant)) {
            setVariant(selected.variant as Variant);
          }
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError({
            key: "load",
            message: err instanceof Error ? err.message : "加载失败",
          });
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingProduct(false);
      });
    return () => {
      cancelled = true;
    };
  }, [id]);

  // 生成一版文案：
  // - 前端先检查 product.status==="confirmed"，否则直接返回（后端也会 409）；
  // - 生成成功后重新拉列表（后端可能同步生成了中文原版），失败则至少保留当前返回值；
  // - 进度条是模拟的，finally 里必须 clearInterval。
  // 409 交给 onBlocked，页面内同时展示 actionError。
  async function runGenerate() {
    if (!product || product.status !== "confirmed" || generating) return;
    setGenerating(true);
    setActionError("");
    setGenerateProgress(6);
    const timer = window.setInterval(() => {
      setGenerateProgress((value) => Math.min(94, Math.max(6, value) + 3));
    }, 500);
    try {
      const data = await generateListing(product.id, {
        platform,
        language,
        variant: "stable",
      });
      let items: Generation[] = [data];
      try {
        items = await listGenerations(product.id);
      } catch {
        // 中文原版已由后端同步生成；列表失败时至少保留当前语言。
      }
      setSelectedGenerationId(product.id, data.id);
      setVariant("stable");
      setGenerations(buildGenerationMap(items, data.id));
      setGenerateProgress(100);
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 409) {
        onBlocked?.(err.message);
      }
      setActionError(err instanceof Error ? err.message : "生成失败");
    } finally {
      window.clearInterval(timer);
      setGenerating(false);
    }
  }

  // 当前 generation 变化时：
  // 1) 同步 sessionStorage，供合规/套图页读取；
  // 2) 若不是最近一次同步的版本，调用 setActiveGeneration 把它设为服务端 active；
  // 3) 顺带拉一次合规检查（失败静默：内容工厂不因合规不可用而不可用）。
  // cancelled 防止切换版本后旧请求覆盖新状态。
  useEffect(() => {
    if (!generation) return;
    const target = generation;
    let cancelled = false;
    setSelectedGenerationId(target.product_id, target.id);
    if (syncedGenerationId.current !== target.id) {
      syncedGenerationId.current = target.id;
      setActionError("");
      setActiveGeneration(target.product_id, target.id)
        .then((updated) => {
          if (cancelled) return;
          setProduct(updated);
          onRefresh?.();
        })
        .catch((err: unknown) => {
          if (cancelled) return;
          setActionError(
            `切换当前版本失败：${err instanceof Error ? err.message : "请重试"}`,
          );
        });
    }
    checkCompliance(generation.id)
      .then((result) => {
        if (!cancelled) setCompliance(result);
      })
      .catch(() => {
        // 合规检查失败不阻断内容工厂；用户可进入合规页重试。
      });
    return () => {
      cancelled = true;
    };
  }, [generation, onRefresh]);

  useEffect(() => {
    // “已复制”提示 1.8s 后自动复位；清理定时器避免卸载后 setState。
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1800);
    return () => window.clearTimeout(timer);
  }, [copied]);

  const content = generation?.content;
  const currentCompliance =
    compliance?.generation_id === generation?.id ? compliance : null;
  const activeError = actionError || (error?.key === "load" ? error.message : null);
  const previews = content?.variant_previews?.length
    ? content.variant_previews
    : FALLBACK_PREVIEWS;
  const activePreview = useMemo(
    () => previews.find((item) => item.id === variant) ?? previews[0],
    [previews, variant],
  );

  // 把结构化内容拼成可粘贴到平台的纯文本：
  // 标题 / 卖点 / 描述 / 关键词 / 尺码 / 成分 / 洗护。
  // clipboard API 在非安全上下文或权限被拒时会抛错，这里降级为提示手动复制。
  async function copyListing() {
    if (!content) return;
    const text = [
      content.title,
      "",
      ...content.bullets.map((bullet) => `• ${bullet}`),
      "",
      content.description,
      "",
      `Keywords: ${content.keywords.join(", ")}`,
      `Size: ${sizeChartText(content.size_chart).replaceAll("\n", " | ")}`,
      `Fabric: ${content.fabric}`,
      `Care: ${content.care}`,
    ].join("\n");

    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      setActionError("复制失败，请手动选择文本。");
    }
  }

  if (loadingProduct) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
          正在加载内容工厂…
        </div>
      </div>
    );
  }

  if (!product) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-16">
          <p className="text-sm text-[#9a6512]">
            {error?.key === "load" ? error.message : "没有找到这件样衣。"}
          </p>
          <Link className="mt-4 inline-block text-sm font-semibold text-[#0f6b5c]" href="/start">
            ← 返回上传
          </Link>
        </div>
      </div>
    );
  }

  // 硬门禁：属性未确认不允许进入内容工厂。
  // 正常路径下父页面/后端也会拦截，这里是“直接输 URL”时的兜底。
  if (product.status !== "confirmed") {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-16">
          <p className="text-sm text-[#5b6b6b]">
            这件样衣还没有完成属性确认，请先回到第 2 步确认 8 个属性。
          </p>
          <Link
            className="mt-4 inline-block rounded-xl bg-[#0f6b5c] px-4 py-2 text-sm font-semibold text-white"
            href={`/products/${product.id}`}
          >
            返回样衣流程
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="text-[#1f2a2a]">

      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductNav
          garmentType={product.garment_type ?? "bra"}
          title={product.title}
          sku={product.sku}
          status={product.status}
          marketRegion={product.market_region}
          actions={
            <>
              {/* 空状态卡片里已有“生成这一版文案”主按钮；
                  没有内容时不再于顶部重复渲染同名“生成文案”，避免同一动作两个入口。 */}
              {content ? (
                <button
                  className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                  disabled={generating}
                  onClick={() => void runGenerate()}
                  type="button"
                >
                  {generating ? "生成中…" : "重新生成"}
                </button>
              ) : null}
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c] disabled:opacity-50"
                disabled={!content || generating}
                onClick={copyListing}
                type="button"
              >
                {copied ? "已复制" : "复制 Listing"}
              </button>
            </>
          }
        />

        <div className="mb-5 flex flex-wrap items-center gap-3 rounded-2xl border border-[#e1e9e6] bg-white px-4 py-3">
          <div className="flex flex-wrap gap-1">
            {PLATFORMS.map((item) => (
              <button
                className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                  platform === item.id
                    ? "bg-[#0f6b5c] text-white"
                    : "text-[#5b6b6b] hover:bg-[#f2f5f6]"
                }`}
                key={item.id}
                onClick={() => setPlatform(item.id)}
                type="button"
              >
                {item.label}
              </button>
            ))}
          </div>
          <span className="hidden h-4 w-px bg-[#e1e9e6] sm:block" />
          <div className="flex flex-wrap gap-1">
            {LANGUAGES.map((item) => (
              <button
                className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                  language === item.id
                    ? "bg-[#0f6b5c] text-white"
                    : "text-[#5b6b6b] hover:bg-[#f2f5f6]"
                }`}
                key={item.id}
                onClick={() => setLanguage(item.id)}
                type="button"
              >
                {item.label}
              </button>
            ))}
          </div>
          <span className="ml-auto text-[10px] text-[#9aa8a5]">
            {generating
              ? `正在生成… ${generateProgress}%`
              : content
                ? `${content.model} · ${generation?.latency_ms ?? "—"}ms`
                : "等待生成"}
          </span>
        </div>

        {activeError ? (
          <p className="mb-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
            {activeError}
          </p>
        ) : null}

        <div className="grid gap-5 lg:grid-cols-[1.55fr_0.85fr]">
          <div className="space-y-5">
            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-4">
              <div className="mb-3 flex items-center justify-between">
                <h2 className="text-sm font-semibold">版本</h2>
                <span className="text-[10px] text-[#9aa8a5]">点选切换</span>
              </div>
              <div className="grid gap-2 md:grid-cols-3">
                {previews.map((item) => {
                  const active = item.id === variant;
                  return (
                    <button
                      className={`rounded-xl border p-3 text-left transition ${
                        active
                          ? "border-[#0f6b5c] bg-[#f2faf7]"
                          : "border-[#e1e9e6] bg-white hover:border-[#b9d4cb]"
                      }`}
                      key={item.id}
                      onClick={() => setVariant(item.id as Variant)}
                      type="button"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-semibold">{item.name}</span>
                        <span className="text-[9px] text-[#9aa8a5]">{item.tag}</span>
                      </div>
                      <p className="mt-2 line-clamp-2 min-h-8 text-[11px] leading-5 text-[#5b6b6b]">
                        {item.title}
                      </p>
                      <div className="mt-2 flex gap-2 text-[9px] text-[#5b6b6b]">
                        <span>预估 {item.scores.comp}</span>
                        <span>可读 {item.scores.read}</span>
                        <span>关键词 {item.scores.kw}</span>
                      </div>
                    </button>
                  );
                })}
              </div>
            </section>

            <section
              aria-busy={generating}
              className={`rounded-2xl border border-[#e1e9e6] bg-white p-6 transition ${
                generating && content ? "opacity-60" : ""
              }`}
            >
              {generating && content ? (
                <div className="mb-4 rounded-lg border border-[#d8e6e1] bg-[#f7faf9] px-3 py-2">
                  <div className="flex items-center justify-between text-[10px] text-[#5b6b6b]">
                    <span>{generationStage(generateProgress)}</span>
                    <span className="font-semibold text-[#0f6b5c]">{generateProgress}%</span>
                  </div>
                  <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-[#e1e9e6]">
                    <div
                      className="h-full rounded-full bg-[#0f6b5c] transition-[width] duration-500"
                      style={{ width: `${generateProgress}%` }}
                    />
                  </div>
                </div>
              ) : null}
              {!content && !generating ? (
                <div className="rounded-xl border border-dashed border-[#cfe0da] bg-[#f7faf9] p-8 text-center">
                  <p className="text-sm font-semibold text-[#1f2a2a]">
                    先选平台和语言，再生成文案
                  </p>
                  <p className="mt-1 text-xs text-[#5b6b6b]">
                    当前选择：{PLATFORMS.find((item) => item.id === platform)?.label} ·{" "}
                    {LANGUAGES.find((item) => item.id === language)?.label}
                  </p>
                  <button
                    className="mt-4 rounded-lg bg-[#0f6b5c] px-4 py-2 text-xs font-medium text-white hover:bg-[#0c5a4d]"
                    onClick={() => void runGenerate()}
                    type="button"
                  >
                    生成这一版文案
                  </button>
                </div>
              ) : null}
              {generating && !content ? (
                <div className="py-8">
                  <div className="flex items-center justify-between text-[11px] text-[#5b6b6b]">
                    <span>{generationStage(generateProgress)}</span>
                    <span className="font-semibold text-[#0f6b5c]">{generateProgress}%</span>
                  </div>
                  <div className="mt-2 h-2 overflow-hidden rounded-full bg-[#e1e9e6]">
                    <div
                      className="h-full rounded-full bg-[#0f6b5c] transition-[width] duration-500"
                      style={{ width: `${generateProgress}%` }}
                    />
                  </div>
                  <p className="mt-3 text-xs text-[#9aa8a5]">
                    正在生成 {PLATFORMS.find((item) => item.id === platform)?.label} ·{" "}
                    {LANGUAGES.find((item) => item.id === language)?.label}
                  </p>
                </div>
              ) : null}
              {content ? (
                <>
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[#eef2f0] pb-5">
                    <div>
                      <div className="text-[10px] tracking-wide text-[#9aa8a5]">
                        {PLATFORMS.find((item) => item.id === platform)?.label} ·{" "}
                        {LANGUAGES.find((item) => item.id === language)?.label}
                      </div>
                      <h2 className="mt-1 max-w-2xl text-xl font-bold leading-8">
                        {content.title}
                      </h2>
                    </div>
                    <span className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-3 py-1 text-[10px] text-[#0f6b5c]">
                      {currentCompliance !== null
                        ? `合规分 ${currentCompliance.score}`
                        : content.mock
                          ? `模板评分 ${content.scores.comp}`
                          : "待合规检查"}
                    </span>
                  </div>

                  <ul className="mt-5 space-y-2 text-sm leading-7 text-[#1f2a2a]">
                    {content.bullets.map((bullet) => (
                      <li className="flex gap-2" key={bullet}>
                        <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[#c8912f]" />
                        <span>{bullet}</span>
                      </li>
                    ))}
                  </ul>

                  <p className="mt-5 whitespace-pre-line text-sm leading-7 text-[#5b6b6b]">
                    {content.description}
                  </p>

                  <div className="mt-6">
                    <h3 className="text-xs font-semibold text-[#5b6b6b]">关键词</h3>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {content.keywords.map((keyword) => (
                        <span
                          className="rounded-md border border-[#e1e9e6] bg-[#f7faf9] px-2 py-0.5 text-[11px] text-[#1f2a2a]"
                          key={keyword}
                        >
                          {keyword}
                        </span>
                      ))}
                    </div>
                  </div>

                  <div className="mt-6 grid gap-4 md:grid-cols-2">
                    <div>
                      <h3 className="text-xs font-semibold text-[#5b6b6b]">{sizeChartTitle(content.size_chart)}</h3>
                      <table className="mt-2 w-full border-collapse text-[11px]">
                        <thead>
                          <tr className="bg-[#0f6b5c] text-white">
                            <th className="px-2 py-1.5 text-left font-medium">Size</th>
                            {sizeChartColumns(content.size_chart).map((column) => (
                              <th key={column.key} className="px-2 py-1.5 text-left font-medium">
                                {column.label}
                              </th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {(content.size_chart ?? []).map((row) => (
                            <tr className="border-b border-[#eef2f0]" key={row.size}>
                              <td className="px-2 py-1.5">{row.size}</td>
                              {sizeChartColumns(content.size_chart).map((column) => (
                                <td key={column.key} className="px-2 py-1.5">
                                  {row[column.key] ?? "—"}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div className="space-y-2 text-xs leading-6 text-[#5b6b6b]">
                      <p>
                        <span className="font-semibold text-[#1f2a2a]">面料：</span>
                        {content.fabric}
                      </p>
                      <p>
                        <span className="font-semibold text-[#1f2a2a]">洗护：</span>
                        {content.care}
                      </p>
                    </div>
                  </div>

                  {generating ? (
                    <p className="mt-5 text-[10px] text-[#0f6b5c]">正在重新生成…</p>
                  ) : null}
                </>
              ) : null}
            </section>
          </div>

          <aside className="space-y-5">
            {content && !content.mock && currentCompliance ? (
              <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">合规检查 · 实时</h2>
                  <span className="text-[10px] text-[#9aa8a5]">规则 v{currentCompliance.rules_version}</span>
                </div>
                <div className="mt-4 flex items-end gap-2">
                  <span className="text-2xl font-bold text-[#0f6b5c]">{currentCompliance.score}</span>
                  <span className="pb-1 text-[10px] text-[#5b6b6b]">合规分</span>
                </div>
                <div className="mt-3 flex flex-wrap gap-1.5 text-[10px]">
                  <span className="rounded-full bg-[#fbeae6] px-2 py-1 text-[#9a2f1f]">
                    高风险 {currentCompliance.counts.high}
                  </span>
                  <span className="rounded-full bg-[#fdf1de] px-2 py-1 text-[#9a6512]">
                    待修正 {currentCompliance.counts.warn}
                  </span>
                  <span className={`rounded-full px-2 py-1 ${currentCompliance.export_allowed ? "bg-[#eaf4f0] text-[#0f6b5c]" : "bg-[#f4f6f6] text-[#5b6b6b]"}`}>
                    {currentCompliance.export_allowed ? "可导出" : "导出未通过"}
                  </span>
                </div>
                <div className="mt-4 space-y-2">
                  {currentCompliance.checks
                    .filter((item) => item.level !== "pass")
                    .slice(0, 3)
                    .map((item) => (
                      <p className="text-[10px] leading-5 text-[#5b6b6b]" key={item.rule_id}>
                        <span className="font-semibold text-[#9a6512]">{item.category}：</span>
                        {item.message}
                      </p>
                    ))}
                  {currentCompliance.counts.warn + currentCompliance.counts.high === 0 ? (
                    <p className="text-[10px] leading-5 text-[#0f6b5c]">
                      8 类规则全部通过；上架前仍需人工复核。
                    </p>
                  ) : null}
                </div>
                <Link
                  className="mt-4 inline-flex text-[10px] font-semibold text-[#0f6b5c] hover:underline"
                  href={`/products/${id}/compliance`}
                >
                  查看完整合规页 →
                </Link>
              </section>
            ) : content ? (
              <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">模板预估 · {activePreview.name}</h2>
                  <span className="text-[10px] text-[#9aa8a5]">非真实评审</span>
                </div>
                <div className="mt-4 space-y-3">
                  {SCORE_LABELS.map((item) => {
                    const value = activePreview.scores[item.key];
                    return (
                      <div key={item.key}>
                        <div className="flex items-center justify-between text-[10px] text-[#5b6b6b]">
                          <span>{item.label}</span>
                          <span className="font-semibold text-[#1f2a2a]">{value}</span>
                        </div>
                        <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[#eef2f0]">
                          <div
                            className={`h-full rounded-full ${scoreColor(value)}`}
                            style={{ width: `${value}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
                {activePreview.note ? (
                  <p className="mt-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-[10px] leading-5 text-[#9a6512]">
                    {activePreview.note}
                  </p>
                ) : null}
              </section>
            ) : null}

            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold">生成依据</h2>
                <span className="text-[10px] text-[#9aa8a5]">可追溯</span>
              </div>
              <div className="mt-3 space-y-3">
                {(content?.sources ?? []).map((source) => (
                  <div className="border-l-2 border-[#cfe0da] pl-3" key={source.code}>
                    <div className="flex items-baseline justify-between gap-2">
                      <div className="text-[10px] font-semibold text-[#0f6b5c]">
                        {source.code}
                      </div>
                      {typeof source.score === "number" ? (
                        <span className="text-[10px] tabular-nums text-[#8fa39e]">
                          cos {source.score.toFixed(2)}
                        </span>
                      ) : null}
                    </div>
                    <div className="text-xs font-medium">{source.title}</div>
                    <p className="mt-0.5 text-[10px] leading-5 text-[#5b6b6b]">
                      {source.note}
                    </p>
                  </div>
                ))}
                {!content ? (
                  <p className="text-xs text-[#9aa8a5]">生成后显示引用来源。</p>
                ) : null}
              </div>
              <div className="mt-4 flex flex-wrap gap-x-4 gap-y-1 border-t border-[#eef2f0] pt-3 text-[10px] text-[#8a9a9a]">
                <span>模型 {content?.model ?? "—"}</span>
                <span>{generation?.latency_ms ?? "—"}ms</span>
                <span>¥{generation?.cost_cny ?? "—"}</span>
                <span>{content?.mock ? "模板" : "真实生成"}</span>
              </div>
            </section>

          </aside>
        </div>
      </section>

    </div>
  );
}

// Suspense 占位：StudioView 使用 useParams，Next.js 构建要求被 Suspense 包裹。
function StudioFallback() {
  return (
    <div className="text-[#1f2a2a]">
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载内容工厂…
      </div>
    </div>
  );
}

/**
 * 向导第 3 步：内容工厂（默认导出）。
 * 只负责生成/预览文案，门禁由父页面与后端 workflow 决定；
 * 外层 Suspense 是为了让内层 StudioView 能安全使用 useParams。
 */
export default function StudioStep(props: StepProps) {
  return (
    <Suspense fallback={<StudioFallback />}>
      <StudioView {...props} />
    </Suspense>
  );
}
