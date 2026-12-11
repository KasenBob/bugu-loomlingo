"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";

import { ProductStepBar } from "@/components/product-step-bar";
import { SiteHeader } from "@/components/site-header";
import ComplianceStep from "@/components/product-steps/compliance-step";
import CopyConfirmStep, {
  type CopyConfirmHandle,
} from "@/components/product-steps/copy-confirm-step";
import GalleryStep from "@/components/product-steps/gallery-step";
import RecognizeAttributesStep, {
  type RecognizeAttributesHandle,
} from "@/components/product-steps/recognize-attributes-step";
import StudioStep from "@/components/product-steps/studio-step";
import {
  getProduct,
  getProductWorkflow,
  listGenerations,
  type Generation,
  type Product,
  type ProductWorkflow,
} from "@/lib/api";
import {
  getSelectedGenerationId,
  setSelectedGenerationId as saveSelectedGenerationId,
} from "@/lib/selected-generation";

const STEP_TITLES = [
  "识别属性",
  "确认属性",
  "内容工厂",
  "合规检查",
  "文案确认",
  "套图与导出",
];

function ProductWizard() {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const router = useRouter();
  const searchParams = useSearchParams();

  const [product, setProduct] = useState<Product | null>(null);
  const [workflow, setWorkflow] = useState<ProductWorkflow | null>(null);
  const [generations, setGenerations] = useState<Generation[]>([]);
  const [selectedGenerationId, setSelectedGenerationId] = useState<string | null>(
    null,
  );
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [banner, setBanner] = useState("");
  const [confirmedJump, setConfirmedJump] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const confirmRef = useRef<CopyConfirmHandle | null>(null);
  const recognizeRef = useRef<RecognizeAttributesHandle | null>(null);

  const refresh = useCallback(async () => {
    const [nextProduct, nextWorkflow, nextGenerations] = await Promise.all([
      getProduct(id),
      getProductWorkflow(id),
      listGenerations(id),
    ]);
    setProduct(nextProduct);
    setWorkflow(nextWorkflow);
    setGenerations(nextGenerations);
    setSelectedGenerationId(getSelectedGenerationId(id));
    return nextWorkflow;
  }, [id]);

  useEffect(() => {
    let active = true;
    Promise.all([getProduct(id), getProductWorkflow(id), listGenerations(id)])
      .then(([nextProduct, nextWorkflow, nextGenerations]) => {
        if (!active) return;
        setProduct(nextProduct);
        setWorkflow(nextWorkflow);
        setGenerations(nextGenerations);
        setSelectedGenerationId(getSelectedGenerationId(id));
        setLoadError("");
      })
      .catch((err: unknown) => {
        if (active) {
          setLoadError(err instanceof Error ? err.message : "加载失败");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [id]);

  const handleRefresh = useCallback(() => {
    refresh().catch((err: unknown) => {
      setBanner(err instanceof Error ? err.message : "刷新流程状态失败");
    });
  }, [refresh]);

  const handleBlocked = useCallback(
    (message: string) => {
      setBanner(message);
      handleRefresh();
    },
    [handleRefresh],
  );

  const latestGenerationId = workflow?.latest_generation_id ?? null;
  const effectiveSelectedId = selectedGenerationId ?? latestGenerationId;
  const selectedGeneration =
    generations.find((item) => item.id === effectiveSelectedId) ??
    generations.find((item) => item.id === latestGenerationId) ??
    null;
  const selectedScore = selectedGeneration?.compliance_score ?? null;
  const selectedConfirmed = Boolean(selectedGeneration?.content_confirmed_at);

  const currentStep = workflow?.current_step ?? 1;
  // 第 4 步必须通过合规检查才能进入第 5 步；第 5 步确认后直接进入套图，
  // 第 6 步不再重复合规判定。
  const selectedCompliant =
    selectedScore !== null && selectedScore >= 100;
  const selectedNotCompliant =
    Boolean(selectedGeneration?.content) && !selectedCompliant;
  const baseMaxStep = selectedNotCompliant
    ? 4
    : selectedConfirmed
      ? 6
      : selectedCompliant
        ? 5
        : currentStep;
  const maxStep = confirmedJump ? 6 : baseMaxStep;

  const rawStep = searchParams.get("step");
  const requestedStep = /^[1-6]$/.test(rawStep ?? "") ? Number(rawStep) : 0;
  const activeStep =
    requestedStep >= 1 && requestedStep <= maxStep ? requestedStep : maxStep;

  const blockedParam = searchParams.get("blocked") === "1";
  const blockedNotice =
    blockedParam && workflow
      ? selectedNotCompliant && maxStep === 4
        ? `当前选中的文案版本未通过合规检查（${selectedScore ?? 0} 分），请回到第 4 步重新检查。`
        : workflow.steps.find((step) => step.step === maxStep + 1)
            ?.blocking_reason || "请先完成上一步流程。"
      : "";

  useEffect(() => {
    if (!workflow) return;
    if (requestedStep >= 1 && requestedStep > maxStep) {
      router.replace(`/products/${id}?step=${maxStep}&blocked=1`, {
        scroll: false,
      });
    }
  }, [id, maxStep, requestedStep, router, workflow]);

  const goTo = useCallback(
    (step: number) => {
      const target = Math.min(Math.max(1, step), maxStep);
      if (step < 6) setConfirmedJump(false);
      setBanner("");
      router.push(`/products/${id}?step=${target}`, { scroll: false });
    },
    [id, maxStep, router],
  );

  const handleAdvance = useCallback(
    async (target: number) => {
      try {
        const nextWorkflow = await refresh();
        const nextMax =
          nextWorkflow.current_step >= 5 &&
          (selectedScore ?? 100) < 100
            ? 4
            : nextWorkflow.current_step;
        const nextStep = Math.min(target, nextMax);
        setBanner("");
        router.push(`/products/${id}?step=${nextStep}`, { scroll: false });
      } catch (err: unknown) {
        setBanner(err instanceof Error ? err.message : "流程状态刷新失败");
      }
    },
    [id, refresh, router, selectedScore],
  );

  if (loading) {
    return (
      <div className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20 text-center text-sm text-[#8a9a9a]">
          正在加载样衣流程…
        </div>
      </div>
    );
  }

  if (!product || !workflow) {
    return (
      <div className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20">
          <p className="text-sm text-[#9a6512]">{loadError || "没有找到这件样衣。"}</p>
          <button
            className="mt-4 rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#0f6b5c]"
            onClick={handleRefresh}
            type="button"
          >
            重新加载
          </button>
        </div>
      </div>
    );
  }

  const nextStep =
    activeStep < maxStep
      ? workflow.steps.find((item) => item.step === activeStep + 1) ?? null
      : null;
  const isCopyConfirmStep = activeStep === 5;
  const isRecognizeStep = activeStep === 2;
  const lockedNext =
    maxStep < workflow.steps.length
      ? workflow.steps.find((item) => item.step === maxStep + 1) ?? null
      : null;
  const stepTitle = (step: number) =>
    workflow.steps.find((item) => item.step === step)?.title ??
    STEP_TITLES[step - 1] ??
    "";

  return (
    <div className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductStepBar
          activeStep={activeStep}
          maxStep={maxStep}
          onSelect={goTo}
          steps={workflow.steps}
        />

        {banner || blockedNotice ? (
          <div className="mt-4 rounded-xl border border-[#f0dfbd] bg-[#fbf3e4] px-4 py-3 text-sm leading-6 text-[#8a5a16]">
            {banner || blockedNotice}
          </div>
        ) : null}

        <div className="mt-6">
        {activeStep <= 2 ? (
            <RecognizeAttributesStep
              ref={recognizeRef}
              onAdvance={handleAdvance}
              onRefresh={handleRefresh}
              phase={activeStep === 1 ? 1 : 2}
            />
          ) : activeStep === 3 ? (
            <StudioStep onBlocked={handleBlocked} onRefresh={handleRefresh} />
          ) : activeStep === 4 ? (
            <ComplianceStep onBlocked={handleBlocked} onRefresh={handleRefresh} />
          ) : activeStep === 5 ? (
            selectedGeneration ? (
              <CopyConfirmStep
                ref={confirmRef}
                generation={selectedGeneration}
                onBlocked={(message) => {
                  if (message.includes("合规未通过")) {
                    router.replace(`/products/${id}?step=4`, { scroll: false });
                    refresh().catch(() => {
                      /* 回到第 4 步后由页面重新拉取真实分数 */
                    });
                    return;
                  }
                  setBanner(message);
                }}
                onBusyChange={setConfirming}
                onConfirmed={() => {
                  if (selectedGeneration) {
                    saveSelectedGenerationId(id, selectedGeneration.id);
                  }
                  setConfirmedJump(true);
                  router.push(`/products/${id}?step=6`, { scroll: false });
                  refresh().catch(() => {
                    /* 确认已成功；流程状态刷新失败不阻断进入套图 */
                  });
                }}
              />
            ) : (
              <div className="rounded-2xl border border-[#f0dfbd] bg-[#fbf3e4] p-8 text-sm leading-6 text-[#8a5a16]">
                当前版本没有通过合规检查，不能确认文案。请回到第 4 步修正风险项，或选择一个 100 分的版本。
              </div>
            )
          ) : (
            <GalleryStep onBlocked={handleBlocked} onRefresh={handleRefresh} />
          )}
        </div>

        <div className="mt-8 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#e1e9e6] bg-white px-4 py-3">
          <button
            className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#1f2a2a] hover:border-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-40"
            disabled={activeStep <= 1}
            onClick={() => goTo(activeStep - 1)}
            type="button"
          >
            ← 上一步
          </button>
          <div className="text-center text-xs text-[#8a9a9a]">
            <div>
              第 {activeStep} 步 / 共 {workflow.steps.length} 步
            </div>
            {nextStep ? (
              <div className="mt-1 max-w-[460px]">
                下一步「{nextStep.title}」：
                {nextStep.blocking_reason || "完成当前步骤后解锁"}
              </div>
            ) : lockedNext ? (
              <div className="mt-1 max-w-[460px]">
                下一步「{lockedNext.title}」：
                {selectedNotCompliant && lockedNext.step === 5
                  ? "当前选中的文案版本未合规"
                  : lockedNext.blocking_reason || "完成当前步骤后解锁"}
              </div>
            ) : (
              <div className="mt-1">流程已完成，可导出素材包</div>
            )}
          </div>
          <button
            className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:opacity-40"
            disabled={isCopyConfirmStep ? confirming : isRecognizeStep ? false : !nextStep}
            onClick={() => {
              if (isCopyConfirmStep) {
                confirmRef.current?.confirm();
                return;
              }
              if (isRecognizeStep) {
                recognizeRef.current?.confirm();
                return;
              }
              goTo(activeStep + 1);
            }}
            type="button"
          >
            {isCopyConfirmStep
              ? confirming
                ? "正在确认…"
                : "下一步：套图与导出"
              : isRecognizeStep
                ? "下一步：生成内容"
                : nextStep
                ? `下一步：${stepTitle(activeStep + 1)}`
                : lockedNext
                  ? "下一步（待解锁）"
                  : "已完成"}
          </button>
        </div>
      </section>
    </div>
  );
}

function WizardFallback() {
  return (
    <div className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-20 text-center text-sm text-[#8a9a9a]">
        正在加载样衣流程…
      </div>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<WizardFallback />}>
      <ProductWizard />
    </Suspense>
  );
}
