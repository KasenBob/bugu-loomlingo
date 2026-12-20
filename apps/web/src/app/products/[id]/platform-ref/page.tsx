"use client";

/**
 * 次级页面：平台参考（合规 2.0）
 *
 * 位置：第 4 步合规页/第 5 步的“平台参考”链接；不在六步主流程内。
 * 输入：params.id（样衣 id）、?generation=文案版本 id（可选）。
 * 输出：只读展示平台规则明细、来源/日期/地区、参考分与人工复核记录。
 * 依赖：getProduct、listGenerations、checkCompliance、ManualReviewPanel、ProductNav。
 * 阅读顺序：权限守卫 → 加载商品与文案版本 → 拉取 checkCompliance → 渲染参考信息。
 *
 * 为什么这样写：
 * - 后端合规 2.0 把平台规则降级为 reference_only：不参与导出闸门、异常也不阻断。
 *   所以这里不能用 platform_score 或 platform_checks 决定任何“能否导出”的事；
 *   所有状态文案都强调“仅供参考，不代表平台审核结果”。
 * - 页面仍复用 checkCompliance 而不是新增接口，保证规则版本、来源、skipped、
 *   人工复核记录与主流程看到的是同一份快照。
 * - 人工复核面板保留在参考页：它是留痕记录，不再阻断导出；缺失/未实现也不影响通用闸门。
 */
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { ProductNav } from "@/components/product-nav";
import { SiteHeader } from "@/components/site-header";
import { ProductAccessNotice } from "@/components/product-access-notice";
import { ManualReviewPanel } from "@/components/product-steps/manual-review-panel";
import {
  checkCompliance,
  getProduct,
  listGenerations,
  marketRegionLabel,
  type ComplianceCheck,
  type ComplianceResult,
  type Generation,
  type Product,
} from "@/lib/api";
import { canUseProductWizard } from "@/lib/product-access";

const PLATFORM_LABELS: Record<string, string> = {
  tiktok: "TikTok Shop",
  shopee: "Shopee",
  lazada: "Lazada",
  generic: "通用规则",
};

function platformLabel(platform: string | undefined | null): string {
  if (!platform) return "通用规则";
  return PLATFORM_LABELS[platform] ?? platform;
}

const LEVEL_STYLE: Record<ComplianceCheck["level"], { badge: string; label: string }> = {
  pass: { badge: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]", label: "通过" },
  warn: { badge: "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]", label: "需修改" },
  high: { badge: "border-[#ecc5bd] bg-[#fbeae6] text-[#9a2f1f]", label: "高风险" },
};

function PlatformReferenceView() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const requestedGeneration = searchParams.get("generation");
  const id = params.id;
  const { user, loading: authLoading } = useAuth();
  const canUseWizard = canUseProductWizard(user?.role);

  const [product, setProduct] = useState<Product | null>(null);
  const [generation, setGeneration] = useState<Generation | null>(null);
  const [compliance, setCompliance] = useState<ComplianceResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (authLoading || !user || !canUseWizard) return;
    let cancelled = false;
    // 先让出当前任务再 setState，避免 react-hooks/set-state-in-effect 把同步 setState 判成级联渲染。
    Promise.resolve()
      .then(() => {
        if (cancelled) return null;
        setLoading(true);
        setError(null);
        return null;
      })
      .then(() => Promise.all([getProduct(id), listGenerations(id)]))
      .then(([nextProduct, generations]) => {
        if (cancelled) return;
        const preferredId =
          requestedGeneration ?? nextProduct.active_generation_id ?? generations[0]?.id ?? null;
        const nextGeneration =
          generations.find((item) => item.id === preferredId) ?? generations[0] ?? null;
        setProduct(nextProduct);
        setGeneration(nextGeneration);
        if (!nextGeneration) setError("当前样衣还没有生成文案，平台参考暂无内容。");
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载平台参考失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [id, requestedGeneration, authLoading, user, canUseWizard]);

  useEffect(() => {
    if (!generation) return;
    let cancelled = false;
    Promise.resolve()
      .then(() => {
        if (cancelled) return null;
        setChecking(true);
        setCompliance(null);
        return checkCompliance(generation.id);
      })
      .then((result) => {
        if (!cancelled) setCompliance(result);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          // 合规 2.0：平台参考异常不会阻断导出；这里只提示参考数据未加载。
          setError(err instanceof Error ? err.message : "平台参考数据加载失败");
        }
      })
      .finally(() => {
        if (!cancelled) setChecking(false);
      });
    return () => {
      cancelled = true;
    };
  }, [generation]);

  if (authLoading) {
    return (
      <div className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <section className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">正在加载…</section>
      </div>
    );
  }
  if (!user) {
    return (
      <div className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <ProductAccessNotice nextPath={`/products/${id}/platform-ref`} mode="login" />
      </div>
    );
  }
  if (!canUseWizard) {
    return (
      <div className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <ProductAccessNotice mode="reviewer" nextPath={`/products/${id}/platform-ref`} />
      </div>
    );
  }

  const checks = compliance?.platform_checks ?? [];
  const skipped = compliance?.rules_skipped_details ?? [];
  const notApplicable = compliance?.rules_not_applicable ?? [];
  const sources = compliance?.rule_sources ?? [];
  const hasPlatformReference = Boolean(
    compliance && (checks.length > 0 || skipped.length > 0 || notApplicable.length > 0 || sources.length > 0),
  );
  const referenceRegion = compliance?.market_region ?? product?.market_region ?? "GLOBAL";

  return (
    <div className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductNav
          garmentType={product?.garment_type ?? "bra"}
          title={product?.title ?? ""}
          sku={product?.sku ?? ""}
          status={product?.status ?? ""}
          marketRegion={product?.market_region}
          actions={
            <Link
              className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
              href={`/products/${id}?step=4`}
            >
              ← 返回内容合规预检
            </Link>
          }
        />

        <div className="mb-4 rounded-xl border border-[#efd3a3] bg-[#fdf6e9] px-4 py-3 text-xs leading-6 text-[#8a5a0a]">
          <b>平台参考（仅供参考）</b>：平台规则、来源与参考分仅用于了解平台要求，
          <b>不参与导出闸门，不代表平台审核结果</b>。内容能否导出只看第 4 步通用 8 条的高风险项。
        </div>

        <div className="mb-4 flex flex-wrap items-center gap-2 text-[11px] text-[#8a9a9a]">
          <span>平台参考</span>
          <span>·</span>
          <span>{platformLabel(compliance?.platform ?? generation?.platform)}</span>
          <span>·</span>
          <span>目标市场 {marketRegionLabel(referenceRegion)}</span>
          {compliance?.rules_version ? (
            <>
              <span>·</span>
              <span title={compliance.rules_version}>{compliance.rules_version}</span>
            </>
          ) : null}
          {compliance?.checked_at ? (
            <>
              <span>·</span>
              <span>检查于 {new Date(compliance.checked_at).toLocaleString("zh-CN")}</span>
            </>
          ) : null}
        </div>

        {error ? (
          <div className="mb-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
            {error}
          </div>
        ) : null}

        {loading || checking ? (
          <div className="rounded-2xl border border-[#e1e9e6] bg-white px-4 py-6 text-sm text-[#5b6b6b]">
            正在读取平台参考数据…
          </div>
        ) : compliance ? (
          <>
            <section className="mb-4 grid gap-4 md:grid-cols-3">
              <div className="rounded-2xl border border-[#e1e9e6] bg-white p-4">
                <p className="text-xs font-semibold">参考分</p>
                <p className="mt-2 text-3xl font-bold text-[#0f6b5c]">
                  {compliance.platform_score ?? "—"}
                  <span className="ml-1 text-xs font-normal text-[#5b6b6b]">分</span>
                </p>
                <p className="mt-1 text-[10px] text-[#5b6b6b]">仅参考，不参与导出闸门。</p>
              </div>
              <div className="rounded-2xl border border-[#e1e9e6] bg-white p-4">
                <p className="text-xs font-semibold">已判 / 未判定</p>
                <p className="mt-2 text-lg font-bold">
                  {compliance.rules_applied?.length ?? checks.length} / {compliance.platform_skipped ?? compliance.rules_skipped?.length ?? 0}
                </p>
                <p className="mt-1 text-[10px] text-[#5b6b6b]">未判定不等于通过，仅作参考记录。</p>
              </div>
              <div className="rounded-2xl border border-[#e1e9e6] bg-white p-4">
                <p className="text-xs font-semibold">说明</p>
                <p className="mt-2 text-[11px] leading-5 text-[#5b6b6b]">
                  平台规则异常、缺数据或未实现都不影响通用 8 条导出闸门；导出前只需确认通用 warn。
                </p>
              </div>
            </section>

            {compliance.platform_error ? (
              <div className="mb-4 rounded-xl border border-[#efd3a3] bg-[#fdf6e9] px-4 py-3 text-[11px] leading-5 text-[#9a6512]">
                平台参考提示：{compliance.platform_error}（不影响导出闸门）
              </div>
            ) : null}

            {!hasPlatformReference ? (
              <section className="mb-4 rounded-2xl border border-[#e1e9e6] bg-white px-4 py-5 text-xs leading-6 text-[#5b6b6b]">
                当前平台没有可展示的平台参考规则，通用 8 条导出闸门不受影响。
              </section>
            ) : null}

            {checks.length > 0 ? (
              <section className="mb-4 rounded-2xl border border-[#e1e9e6] bg-white p-5">
                <h2 className="text-sm font-semibold">平台规则明细（参考）</h2>
                <div className="mt-3 divide-y divide-[#eef2f0]">
                  {checks.map((check) => {
                    const style = check.applicable === false
                      ? { badge: "border-[#d9e2e0] bg-[#f4f7f6] text-[#5b6b6b]", label: "本市场不适用" }
                      : check.skipped
                        ? { badge: "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]", label: "未判定" }
                        : LEVEL_STYLE[check.level];
                    return (
                      <div className="py-3" key={check.rule_id}>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-xs font-semibold">{check.category}</span>
                          <span className="text-[9px] text-[#9aa8a5]">{check.rule_id}</span>
                          <span className={`rounded-full border px-2 py-0.5 text-[9px] ${style.badge}`}>
                            {style.label}
                          </span>
                          {check.source_url ? (
                            <a
                              className="text-[9px] text-[#0f6b5c] hover:underline"
                              href={check.source_url}
                              rel="noopener noreferrer"
                              target="_blank"
                            >
                              来源：{check.source_title || check.source_url} ↗
                            </a>
                          ) : null}
                          {check.effective_date ? (
                            <span className="text-[9px] text-[#9aa8a5]">生效 {check.effective_date}</span>
                          ) : null}
                        </div>
                        <p className="mt-1 text-[11px] leading-5">{check.message}</p>
                        {check.suggestion ? (
                          <p className="text-[10px] leading-5 text-[#5b6b6b]">{check.suggestion}</p>
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              </section>
            ) : null}

            {skipped.length > 0 ? (
              <section className="mb-4 rounded-2xl border border-[#efd3a3] bg-[#fdf6e9] px-4 py-3 text-[10px] leading-5 text-[#9a6512]">
                <h2 className="text-xs font-semibold">未判定规则（skipped · 不计为通过）</h2>
                <ul className="mt-2 space-y-1">
                  {skipped.map((detail) => (
                    <li key={`${detail.rule_id}-${detail.reason}`}>
                      <b>{detail.rule_id}</b>（{marketRegionLabel(detail.market_region)}）：{detail.detail}
                      {detail.missing_fields?.length ? `；缺少字段：${detail.missing_fields.join("、")}` : ""}
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}

            {notApplicable.length > 0 ? (
              <section className="mb-4 rounded-2xl border border-[#d9e2e0] bg-[#f7faf9] px-4 py-3 text-[10px] leading-5 text-[#5b6b6b]">
                <b>本市场不适用规则（不计分，也不算通过）：</b>
                <span className="break-all">{notApplicable.join("、")}</span>
              </section>
            ) : null}

            {sources.length > 0 ? (
              <section className="mb-4 rounded-2xl border border-[#e1e9e6] bg-white p-5">
                <h2 className="text-sm font-semibold">规则来源</h2>
                <div className="mt-3 space-y-2">
                  {sources.map((source) => (
                    <div className="border-b border-[#eef2f0] pb-2 last:border-0" key={source.source_url}>
                      <a
                        className="text-[11px] font-medium leading-5 text-[#0f6b5c] hover:underline"
                        href={source.source_url}
                        rel="noopener noreferrer"
                        target="_blank"
                      >
                        {source.source_title}
                      </a>
                      <p className="mt-0.5 text-[10px] text-[#8a9a9a]">
                        {platformLabel(source.platform)} · 生效 {source.effective_date || "未标注"} · 覆盖{" "}
                        {source.rule_ids.length} 条规则
                      </p>
                    </div>
                  ))}
                </div>
              </section>
            ) : null}

            {generation && (compliance.manual_review_required || (compliance.manual_reviews?.length ?? 0) > 0) ? (
              <section className="mb-4 rounded-2xl border border-[#e1e9e6] bg-white p-5">
                <ManualReviewPanel
                  compliance={compliance}
                  generationId={generation.id}
                  onRefreshed={(fresh) => setCompliance(fresh)}
                />
                <p className="mt-2 text-[10px] leading-5 text-[#5b6b6b]">
                  人工复核记录仅作为平台参考留痕，不影响通用 8 条导出闸门。
                </p>
              </section>
            ) : null}

            <div className="flex flex-wrap gap-2">
              <Link
                className="rounded-lg bg-[#0f6b5c] px-3 py-1.5 text-[11px] font-semibold text-white hover:bg-[#0c5a4d]"
                href={`/products/${id}?step=4`}
              >
                返回内容合规预检
              </Link>
              <Link
                className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-[11px] font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                href={`/products/${id}?step=6`}
              >
                去套图与导出
              </Link>
            </div>
          </>
        ) : null}
      </section>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">正在加载…</div>}>
      <PlatformReferenceView />
    </Suspense>
  );
}
