"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useRef, useState } from "react";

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

type Platform = "tiktok" | "shopee" | "lazada";
type Language = "en" | "id" | "th" | "zh";
type Variant = "stable" | "social" | "promo";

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

function generationStage(value: number) {
  if (value < 30) return "读取商品属性";
  if (value < 58) return "检索知识库";
  if (value < 86) return "生成文案";
  return "合规预检";
}

type StepProps = {
  onRefresh?: () => void;
  onBlocked?: (message: string) => void;
};

function StudioView({ onRefresh, onBlocked }: StepProps) {
  const params = useParams<{ id: string }>();
  const id = params.id;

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

  const comboKey = `${platform}:${language}`;
  const generation = generations[comboKey] ?? null;

  useEffect(() => {
    let cancelled = false;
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
      `Size: ${content.size_chart
        .map((row) => `${row.size} ${row.underbust}/${row.bust}`)
        .join(" | ")}`,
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
          <Link className="mt-4 inline-block text-sm font-semibold text-[#0f6b5c]" href="/upload">
            ← 返回上传
          </Link>
        </div>
      </div>
    );
  }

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
          title={product.title}
          sku={product.sku}
          status={product.status}
          actions={
            <>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                disabled={generating}
                onClick={() => void runGenerate()}
                type="button"
              >
                {generating ? "生成中…" : content ? "重新生成" : "生成文案"}
              </button>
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
                      <h3 className="text-xs font-semibold text-[#5b6b6b]">尺码表（cm）</h3>
                      <table className="mt-2 w-full border-collapse text-[11px]">
                        <thead>
                          <tr className="bg-[#0f6b5c] text-white">
                            <th className="px-2 py-1.5 text-left font-medium">Size</th>
                            <th className="px-2 py-1.5 text-left font-medium">Underbust</th>
                            <th className="px-2 py-1.5 text-left font-medium">Bust</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(content.size_chart ?? []).map((row) => (
                            <tr className="border-b border-[#eef2f0]" key={row.size}>
                              <td className="px-2 py-1.5">{row.size}</td>
                              <td className="px-2 py-1.5">{row.underbust}</td>
                              <td className="px-2 py-1.5">{row.bust}</td>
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

function StudioFallback() {
  return (
    <div className="text-[#1f2a2a]">
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载内容工厂…
      </div>
    </div>
  );
}

export default function StudioStep(props: StepProps) {
  return (
    <Suspense fallback={<StudioFallback />}>
      <StudioView {...props} />
    </Suspense>
  );
}
