"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import {
  checkCompliance,
  generateListing,
  getProduct,
  type ComplianceResult,
  type Generation,
  type Product,
  type VariantPreview,
} from "@/lib/api";

type Platform = "tiktok" | "shopee";
type Language = "en" | "id";
type Variant = "stable" | "social" | "promo";

const PLATFORMS: { id: Platform; label: string }[] = [
  { id: "tiktok", label: "TikTok Shop" },
  { id: "shopee", label: "Shopee" },
];

const LANGUAGES: { id: Language; label: string }[] = [
  { id: "en", label: "English" },
  { id: "id", label: "Bahasa Indonesia" },
];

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

function StudioView() {
  const params = useParams<{ id: string }>();
  const id = params.id;

  const [product, setProduct] = useState<Product | null>(null);
  const [platform, setPlatform] = useState<Platform>("tiktok");
  const [language, setLanguage] = useState<Language>("en");
  const [variant, setVariant] = useState<Variant>("stable");
  const [generation, setGeneration] = useState<Generation | null>(null);
  const [generationKey, setGenerationKey] = useState<string | null>(null);
  const [loadingProduct, setLoadingProduct] = useState(true);
  const [error, setError] = useState<{ key: string; message: string } | null>(null);
  const [refresh, setRefresh] = useState(0);
  const [copied, setCopied] = useState(false);
  const [compliance, setCompliance] = useState<ComplianceResult | null>(null);

  const currentKey = `${platform}:${language}:${variant}:${refresh}`;
  const generating = Boolean(
    product && product.status === "recognized" && generationKey !== currentKey,
  );

  useEffect(() => {
    let cancelled = false;
    getProduct(id)
      .then((data) => {
        if (!cancelled) setProduct(data);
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

  useEffect(() => {
    if (!product || product.status !== "recognized") return;
    let cancelled = false;
    const key = currentKey;

    generateListing(product.id, { platform, language, variant })
      .then((data) => {
        if (!cancelled) {
          setGeneration(data);
          setGenerationKey(key);
          setError(null);
          setCompliance(null);
          checkCompliance(data.id)
            .then((result) => {
              if (!cancelled) setCompliance(result);
            })
            .catch(() => {
              // 合规检查失败不阻断内容工厂；用户可进入合规页重试。
            });
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError({
            key,
            message: err instanceof Error ? err.message : "生成失败",
          });
        }
      });

    return () => {
      cancelled = true;
    };
  }, [product, currentKey, platform, language, variant]);

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1800);
    return () => window.clearTimeout(timer);
  }, [copied]);

  const content = generation?.content;
  const activeError = error?.key === currentKey ? error.message : null;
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
      setError({ key: currentKey, message: "复制失败，请手动选择文本。" });
    }
  }

  if (loadingProduct) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
          正在加载内容工厂…
        </div>
      </main>
    );
  }

  if (!product) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <p className="text-sm text-[#9a6512]">
            {error?.key === "load" ? error.message : "没有找到这件样衣。"}
          </p>
          <Link className="mt-4 inline-block text-sm font-semibold text-[#0f6b5c]" href="/upload">
            ← 返回上传
          </Link>
        </div>
      </main>
    );
  }

  if (product.status !== "recognized") {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <p className="text-sm text-[#5b6b6b]">这件样衣还没有识别结果，先生成 8 个属性。</p>
          <Link
            className="mt-4 inline-block rounded-xl bg-[#0f6b5c] px-4 py-2 text-sm font-semibold text-white"
            href={`/products/${product.id}`}
          >
            去识别
          </Link>
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />

      <section className="mx-auto max-w-6xl px-6 py-10">
        <div className="mb-6 flex flex-wrap items-center gap-2 text-xs text-[#5b6b6b]">
          <Link className="hover:text-[#0f6b5c]" href="/">
            工作台
          </Link>
          <span>/</span>
          <Link className="hover:text-[#0f6b5c]" href={`/products/${product.id}`}>
            识别结果
          </Link>
          <span>/</span>
          <span className="text-[#1f2a2a]">内容工厂</span>
        </div>

        <div className="mb-6 flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <p className="text-xs font-semibold tracking-[0.22em] text-[#0f6b5c]">
              STEP 03 · 生成
            </p>
            <h1 className="mt-2 text-3xl font-bold tracking-tight">{product.title}</h1>
            <p className="mt-2 text-sm text-[#5b6b6b]">
              同一件样衣，适配不同平台与语言；每条卖点都可追溯到知识库。
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              className="rounded-xl border border-[#cfe0da] bg-white px-4 py-2.5 text-sm font-semibold text-[#0f6b5c] transition hover:border-[#0f6b5c]"
              onClick={() => setRefresh((value) => value + 1)}
              type="button"
            >
              重新生成
            </button>
            <button
              className="rounded-xl border border-[#cfe0da] bg-white px-4 py-2.5 text-sm font-semibold text-[#0f6b5c] transition hover:border-[#0f6b5c] disabled:opacity-50"
              disabled={!content || generating}
              onClick={copyListing}
              type="button"
            >
              {copied ? "已复制" : "复制 Listing"}
            </button>
            <Link
              className="rounded-xl bg-[#c8912f] px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-[#a9771f]"
              href={`/products/${product.id}/compliance`}
            >
              去合规检查
            </Link>
          </div>
        </div>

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
            {generating ? "正在生成…" : content ? `${content.model} · ${generation?.latency_ms ?? "—"}ms` : "等待生成"}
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
                <h2 className="text-sm font-semibold">生成 3 版</h2>
                <span className="text-[10px] text-[#9aa8a5]">点选即采用，AI 评审给出取舍</span>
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
                      {compliance !== null
                        ? `合规分 ${compliance.score}`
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
                          {content.size_chart.map((row) => (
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
              ) : (
                <div className="space-y-3">
                  <div className="h-6 w-2/3 animate-pulse rounded bg-[#eef2f0]" />
                  <div className="h-4 w-full animate-pulse rounded bg-[#eef2f0]" />
                  <div className="h-4 w-5/6 animate-pulse rounded bg-[#eef2f0]" />
                  <div className="h-4 w-4/6 animate-pulse rounded bg-[#eef2f0]" />
                  <p className="pt-4 text-xs text-[#9aa8a5]">正在生成第一版内容…</p>
                </div>
              )}
            </section>
          </div>

          <aside className="space-y-5">
            {content && !content.mock && compliance ? (
              <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">合规检查 · 实时</h2>
                  <span className="text-[10px] text-[#9aa8a5]">规则 v{compliance.rules_version}</span>
                </div>
                <div className="mt-4 flex items-end gap-2">
                  <span className="text-2xl font-bold text-[#0f6b5c]">{compliance.score}</span>
                  <span className="pb-1 text-[10px] text-[#5b6b6b]">合规分</span>
                </div>
                <div className="mt-3 flex flex-wrap gap-1.5 text-[10px]">
                  <span className="rounded-full bg-[#fbeae6] px-2 py-1 text-[#9a2f1f]">
                    高风险 {compliance.counts.high}
                  </span>
                  <span className="rounded-full bg-[#fdf1de] px-2 py-1 text-[#9a6512]">
                    待修正 {compliance.counts.warn}
                  </span>
                  <span className={`rounded-full px-2 py-1 ${compliance.export_allowed ? "bg-[#eaf4f0] text-[#0f6b5c]" : "bg-[#f4f6f6] text-[#5b6b6b]"}`}>
                    {compliance.export_allowed ? "可导出" : "导出未通过"}
                  </span>
                </div>
                <div className="mt-4 space-y-2">
                  {compliance.checks
                    .filter((item) => item.level !== "pass")
                    .slice(0, 3)
                    .map((item) => (
                      <p className="text-[10px] leading-5 text-[#5b6b6b]" key={item.rule_id}>
                        <span className="font-semibold text-[#9a6512]">{item.category}：</span>
                        {item.message}
                      </p>
                    ))}
                  {compliance.counts.warn + compliance.counts.high === 0 ? (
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
            ) : (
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
            )}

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
            </section>

            <section className="rounded-2xl border border-[#e1e9e6] bg-[#0e1b21] p-5 text-white">
              <h2 className="text-sm font-semibold">这一版怎么来的</h2>
              <div className="mt-3 space-y-2 text-[11px] text-white/70">
                <p>模型：{content?.model ?? "—"}</p>
                <p>耗时：{generation?.latency_ms ?? "—"}ms · 成本：¥{generation?.cost_cny ?? "—"}</p>
                <p>平台规则：TikTok Shop / Shopee 首版模板</p>
                <p>
                  状态：
                  {content?.mock
                    ? "模板内容，接口链路已通"
                    : "DeepSeek 真实生成，合规分以检查结果为准"}
                </p>
              </div>
              <div className="mt-4 rounded-lg bg-white/10 px-3 py-2 text-[10px] leading-5 text-white/60">
                {content?.mock
                  ? "当前为模板生成，重点验证结构与交互；配置 DEEPSEEK_API_KEY 后会切换真实文案。"
                  : "当前为 DeepSeek 真实生成；上架前仍需人工复核事实、平台规则与图片授权。"}
              </div>
            </section>
          </aside>
        </div>
      </section>

      <footer className="border-t border-[#d9e2e0] py-8 text-center text-xs text-[#5b6b6b]">
        布谷织译 · 内容工厂 · 演示版
      </footer>
    </main>
  );
}

function StudioFallback() {
  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载内容工厂…
      </div>
    </main>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<StudioFallback />}>
      <StudioView />
    </Suspense>
  );
}
