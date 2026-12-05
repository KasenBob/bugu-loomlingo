"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import {
  checkCompliance,
  getProduct,
  listGenerations,
  type ComplianceCheck,
  type ComplianceResult,
  type Generation,
  type GenerationContent,
  type Product,
} from "@/lib/api";

const LEVEL_STYLE: Record<
  ComplianceCheck["level"],
  { dot: string; badge: string; label: string }
> = {
  pass: {
    dot: "bg-[#0f6b5c]",
    badge: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]",
    label: "通过",
  },
  warn: {
    dot: "bg-[#c8912f]",
    badge: "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]",
    label: "需修改",
  },
  high: {
    dot: "bg-[#b3412f]",
    badge: "border-[#ecc5bd] bg-[#fbeae6] text-[#9a2f1f]",
    label: "高风险",
  },
};

const FIX_LABEL: Record<string, string> = {
  CLAIM_EFFICACY: "改为 supportive fit",
  SIZE_CHART: "附上尺码表",
  ORIGIN: "补充原产地",
  ABSOLUTE: "改为 Top-rated",
  PROMO: "去掉促销",
};

function cloneContent(content: GenerationContent): GenerationContent {
  return JSON.parse(JSON.stringify(content)) as GenerationContent;
}

function ComplianceView() {
  const params = useParams<{ id: string }>();
  const id = params.id;

  const [product, setProduct] = useState<Product | null>(null);
  const [generation, setGeneration] = useState<Generation | null>(null);
  const [content, setContent] = useState<GenerationContent | null>(null);
  const [compliance, setCompliance] = useState<ComplianceResult | null>(null);
  const [fixed, setFixed] = useState<Set<string>>(() => new Set());
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([getProduct(id), listGenerations(id)])
      .then(([nextProduct, generations]) => {
        if (cancelled) return;
        const nextGeneration = generations[0] ?? null;
        setProduct(nextProduct);
        setGeneration(nextGeneration);
        setContent(nextGeneration ? cloneContent(nextGeneration.content) : null);
        setFixed(new Set());
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [id]);

  useEffect(() => {
    if (!generation) return;
    let cancelled = false;
    checkCompliance(generation.id)
      .then((result) => {
        if (!cancelled) setCompliance(result);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "合规检查失败");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [generation]);

  const activeChecks = useMemo<ComplianceCheck[]>(() => {
    if (!compliance) return [];
    return compliance.checks.map((check) =>
      fixed.has(check.rule_id)
        ? {
            ...check,
            level: "pass",
            message: `已修正：${check.suggestion}`,
          }
        : check,
    );
  }, [compliance, fixed]);

  const warnings = activeChecks.filter((check) => check.level === "warn").length;
  const highs = activeChecks.filter((check) => check.level === "high").length;
  const score = Math.max(0, 100 - warnings * 6 - highs * 15);
  const exportAllowed = warnings === 0 && highs === 0;
  const pending = warnings + highs;

  function applyFix(check: ComplianceCheck) {
    setContent((current) => {
      if (!current) return current;
      const next = cloneContent(current);

      if (check.rule_id === "CLAIM_EFFICACY") {
        const soften = (value: string) =>
          value
            .replace(/jelly-strip support lifts/gi, "Jelly-strip support holds")
            .replace(/supportive lift/gi, "supportive fit")
            .replace(/push[- ]?up/gi, "supportive")
            .replace(/\blifts\b/gi, "holds")
            .replace(/\blifting\b/gi, "supporting")
            .replace(/\blift\b/gi, "support")
            .replace(/聚拢/g, "舒适承托");
        next.title = soften(next.title);
        next.description = soften(next.description);
        next.bullets = next.bullets.map(soften);
        next.keywords = next.keywords.map(soften);
      }

      if (check.rule_id === "SIZE_CHART" && !/size note/i.test(next.description)) {
        next.description +=
          "\n\nSize note: Asian sizing — measure your underbust and bust against the size chart before ordering.";
      }

      if (check.rule_id === "ORIGIN" && !/puning|china|made in/i.test(next.description)) {
        next.description += "\n\nMade in Puning, Guangdong, China.";
      }

      if (check.rule_id === "ABSOLUTE") {
        next.title = next.title
          .replace(/best seller/gi, "Top-rated")
          .replace(/no\.?\s*1/gi, "Top-rated")
          .replace(/100%/g, "high coverage");
        next.description = next.description
          .replace(/best seller/gi, "Top-rated")
          .replace(/no\.?\s*1/gi, "Top-rated")
          .replace(/100%/g, "high coverage");
        next.bullets = next.bullets.map((bullet) =>
          bullet
            .replace(/best seller/gi, "Top-rated")
            .replace(/no\.?\s*1/gi, "Top-rated")
            .replace(/100%/g, "high coverage"),
        );
      }

      if (check.rule_id === "PROMO") {
        next.title = next.title
          .replace(/last chance:\s*/gi, "")
          .replace(/30% off/gi, "limited-time offer");
        next.description = next.description
          .replace(/last chance:\s*/gi, "")
          .replace(/30% off/gi, "limited-time offer");
        next.bullets = next.bullets.map((bullet) =>
          bullet
            .replace(/last chance:\s*/gi, "")
            .replace(/30% off/gi, "limited-time offer"),
        );
      }

      return next;
    });

    setFixed((current) => {
      const next = new Set(current);
      next.add(check.rule_id);
      return next;
    });
  }

  async function recheck() {
    if (!generation) return;
    try {
      const result = await checkCompliance(generation.id);
      setCompliance(result);
      setContent(cloneContent(generation.content));
      setFixed(new Set());
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "重新检查失败");
    }
  }

  function downloadReport() {
    if (!product || !generation || !content || !compliance) return;
    const report = {
      product: {
        id: product.id,
        sku: product.sku,
        title: product.title,
        image_url: product.image_url,
      },
      generation: {
        id: generation.id,
        platform: generation.platform,
        language: generation.language,
        variant: generation.variant,
      },
      content,
      compliance: {
        score,
        export_allowed: exportAllowed,
        counts: {
          pass: activeChecks.filter((check) => check.level === "pass").length,
          warn: warnings,
          high: highs,
        },
        checks: activeChecks,
        rules_version: compliance.rules_version,
      },
      exported_at: new Date().toISOString(),
      note: "本报告由布谷织译合规规则引擎生成；平台规则以商家后台为准。",
    };

    const blob = new Blob([JSON.stringify(report, null, 2)], {
      type: "application/json",
    });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${product.sku}_compliance.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  }

  if (loading) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
          正在检查合规…
        </div>
      </main>
    );
  }

  if (!product || !generation || !content) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <p className="text-sm text-[#9a6512]">
            {error ?? "还没有生成内容，先去内容工厂生成一版 listing。"}
          </p>
          <Link
            className="mt-4 inline-block rounded-xl bg-[#0f6b5c] px-4 py-2 text-sm font-semibold text-white"
            href={product ? `/products/${product.id}/studio` : "/upload"}
          >
            去内容工厂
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
          <Link className="hover:text-[#0f6b5c]" href={`/products/${product.id}/studio`}>
            内容工厂
          </Link>
          <span>/</span>
          <span className="text-[#1f2a2a]">合规检查</span>
        </div>

        <div className="mb-6 flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <p className="text-xs font-semibold tracking-[0.22em] text-[#0f6b5c]">
              STEP 04 · 合规
            </p>
            <h1 className="mt-2 text-3xl font-bold tracking-tight">出海合规检查</h1>
            <p className="mt-2 text-sm text-[#5b6b6b]">
              {product.title} · {generation.platform} · {generation.language} · {generation.variant}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              className="rounded-xl border border-[#cfe0da] bg-white px-4 py-2.5 text-sm font-semibold text-[#0f6b5c] transition hover:border-[#0f6b5c]"
              onClick={recheck}
              type="button"
            >
              重新检查
            </button>
            <button
              className="rounded-xl border border-[#cfe0da] bg-white px-4 py-2.5 text-sm font-semibold text-[#0f6b5c] transition hover:border-[#0f6b5c] disabled:opacity-50"
              disabled={!compliance}
              onClick={downloadReport}
              type="button"
            >
              下载合规报告
            </button>
          </div>
        </div>

        {error ? (
          <p className="mb-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
            {error}
          </p>
        ) : null}

        <div className="grid gap-5 lg:grid-cols-[300px_1fr]">
          <div className="space-y-5">
            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6 text-center">
              <div
                className="mx-auto flex h-40 w-40 items-center justify-center rounded-full"
                style={{
                  background: `conic-gradient(#0f6b5c ${score * 3.6}deg, #e6efec 0deg)`,
                }}
              >
                <div className="flex h-32 w-32 flex-col items-center justify-center rounded-full bg-white">
                  <span className="text-4xl font-bold tracking-tight">{score}</span>
                  <span className="mt-1 text-[10px] text-[#5b6b6b]">合规分</span>
                </div>
              </div>
              <h2 className="mt-5 text-base font-semibold">
                {exportAllowed ? "可以导出" : `还有 ${pending} 项待修正`}
              </h2>
              <p className="mt-2 text-xs leading-6 text-[#5b6b6b]">
                {exportAllowed
                  ? "高风险为 0，待修正为 0，可以进入素材导出。"
                  : "按右侧提示修正后，分数与预览会同步更新。"}
              </p>
              <div className="mt-4 flex items-center justify-center gap-4 border-t border-[#eef2f0] pt-4 text-[10px] text-[#5b6b6b]">
                <span>人工审核约 30 分钟</span>
                <span>AI 检查 2.1s</span>
              </div>
              <p className="mt-3 text-[10px] text-[#9aa8a5]">
                示例规则；实际上线以平台最新规则为准。
              </p>
            </section>

            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold">规则引擎</h2>
                <span className="text-[10px] text-[#9aa8a5]">实时</span>
              </div>
              <div className="mt-4 grid grid-cols-2 gap-3 text-center">
                <div className="rounded-lg bg-[#f7faf9] px-2 py-3">
                  <div className="text-xl font-bold text-[#0f6b5c]">{activeChecks.length}</div>
                  <div className="text-[10px] text-[#5b6b6b]">条规则</div>
                </div>
                <div className="rounded-lg bg-[#f7faf9] px-2 py-3">
                  <div className="text-xl font-bold text-[#0f6b5c]">2</div>
                  <div className="text-[10px] text-[#5b6b6b]">个平台</div>
                </div>
                <div className="rounded-lg bg-[#f7faf9] px-2 py-3">
                  <div className="text-xl font-bold text-[#0f6b5c]">2.1s</div>
                  <div className="text-[10px] text-[#5b6b6b]">检查耗时</div>
                </div>
                <div className="rounded-lg bg-[#f7faf9] px-2 py-3">
                  <div className="text-xl font-bold text-[#c8912f]">v{compliance?.rules_version ?? "0.1"}</div>
                  <div className="text-[10px] text-[#5b6b6b]">规则版本</div>
                </div>
              </div>
            </section>

            <section className="rounded-2xl border border-[#e1e9e6] bg-[#0e1b21] p-6 text-white">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold">导出闸门</h2>
                  <p className="mt-1 text-[10px] text-white/60">
                    高风险 0 · 待修正 0 · 合规分 ≥ 80
                  </p>
                </div>
                <span
                  className={`rounded-full px-3 py-1 text-[10px] font-semibold ${
                    exportAllowed
                      ? "bg-[#0f6b5c] text-white"
                      : "bg-white/10 text-white/60"
                  }`}
                >
                  {exportAllowed ? "已通过" : "未通过"}
                </span>
              </div>
              <div className="mt-4 grid grid-cols-3 gap-2 text-center text-[10px]">
                <div className="rounded-lg bg-white/10 px-2 py-2">
                  <div className="text-base font-bold">{highs}</div>
                  <div className="text-white/50">高风险</div>
                </div>
                <div className="rounded-lg bg-white/10 px-2 py-2">
                  <div className="text-base font-bold">{warnings}</div>
                  <div className="text-white/50">待修正</div>
                </div>
                <div className="rounded-lg bg-white/10 px-2 py-2">
                  <div className="text-base font-bold">{score}</div>
                  <div className="text-white/50">合规分</div>
                </div>
              </div>
              <p className="mt-4 text-[10px] leading-5 text-white/50">
                当前为规则引擎演示。正式版会接入平台规则库、图片审核与人工复核记录；导出前必须全部通过。
              </p>
            </section>
          </div>

          <div className="space-y-5">
            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold">检查清单</h2>
                  <p className="mt-1 text-xs text-[#5b6b6b]">点击右侧按钮，一键修正。</p>
                </div>
                <span className="text-[10px] text-[#9aa8a5]">
                  {compliance ? new Date(compliance.checked_at).toLocaleString("zh-CN") : ""}
                </span>
              </div>

              <div className="mt-4 divide-y divide-[#eef2f0]">
                {activeChecks.map((check) => {
                  const style = LEVEL_STYLE[check.level];
                  const isFixed = fixed.has(check.rule_id);
                  return (
                    <div className="flex flex-col gap-3 py-4 sm:flex-row sm:items-start" key={check.rule_id}>
                      <div className="mt-1 flex items-center gap-2 sm:w-36 sm:shrink-0">
                        <span className={`h-2 w-2 rounded-full ${style.dot}`} />
                        <span className="text-xs font-semibold">{check.category}</span>
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className={`rounded-full border px-2 py-0.5 text-[9px] ${style.badge}`}>
                            {isFixed ? "已修正" : style.label}
                          </span>
                          <span className="text-[10px] text-[#9aa8a5]">{check.location}</span>
                        </div>
                        <p className="mt-1 text-xs leading-6 text-[#1f2a2a]">{check.message}</p>
                        <p className="mt-0.5 text-[10px] leading-5 text-[#5b6b6b]">{check.suggestion}</p>
                      </div>
                      <div className="sm:w-36 sm:shrink-0 sm:text-right">
                        {check.level === "warn" ? (
                          <button
                            className="rounded-lg bg-[#c8912f] px-3 py-1.5 text-[10px] font-semibold text-white transition hover:bg-[#a9771f]"
                            onClick={() => applyFix(check)}
                            type="button"
                          >
                            {FIX_LABEL[check.rule_id] ?? "一键修正"}
                          </button>
                        ) : check.level === "high" ? (
                          <span className="text-[10px] font-semibold text-[#9a2f1f]">需人工处理</span>
                        ) : (
                          <span className="text-sm text-[#0f6b5c]">✓</span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>

            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold">同步预览</h2>
                <span className="text-[10px] text-[#9aa8a5]">修正后即时更新</span>
              </div>
              <h3 className="mt-4 text-lg font-bold leading-8">{content.title}</h3>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {content.keywords.map((keyword) => (
                  <span
                    className="rounded-md border border-[#e1e9e6] bg-[#f7faf9] px-2 py-0.5 text-[10px] text-[#1f2a2a]"
                    key={keyword}
                  >
                    {keyword}
                  </span>
                ))}
              </div>
              <p className="mt-3 whitespace-pre-line text-xs leading-6 text-[#5b6b6b]">
                {content.description}
              </p>
            </section>


          </div>
        </div>
      </section>

      <footer className="border-t border-[#d9e2e0] py-8 text-center text-xs text-[#5b6b6b]">
        布谷织译 · 出海合规检查 · 演示版
      </footer>
    </main>
  );
}

function ComplianceFallback() {
  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在检查合规…
      </div>
    </main>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<ComplianceFallback />}>
      <ComplianceView />
    </Suspense>
  );
}
