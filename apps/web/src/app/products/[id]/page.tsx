"use client";

/**
 * 样衣六步向导（/products/[id]）—— 前端最核心的编排页
 *
 * 位置：所有产品步骤组件的容器；工作台/列表/我的记录最终都指向这里。
 * 输入：路由参数 id；?step= 指定想看的步骤；?blocked=1 表示曾被门禁拦截。
 * 输出：按 activeStep 渲染识别/内容工厂/合规/文案确认/套图组件；
 *       顶部步骤条 + 底部上一步/下一步。
 * 依赖：useParams、useSearchParams、Suspense、getProduct/getProductWorkflow/
 *       listGenerations、五个步骤组件、selected-generation。
 * 阅读顺序：
 *   1) refresh 与首次加载 effect（三份数据一起拉）；
 *   2) maxStep / requestedStep / activeStep 的门禁计算；
 *   3) goTo 与 handleAdvance 的跳转差异；
 *   4) 底部按钮如何把“下一步”委托给子组件（ref）。
 *
 * 坑 1：useSearchParams 在 Next 16 预渲染时必须处于 Suspense 内，
 *       所以默认导出用 Suspense 包住 ProductWizard。
 * 坑 2：服务端 active_generation_id 是唯一事实来源；sessionStorage 只是兼容回退。
 * 坑 3：确认文案成功后 workflow 还没刷新，用 confirmedJump 临时放开第 6 步，
 *       否则会出现“确认成功却被门禁弹回第 5 步”的闪烁。
 */

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";

import { ProductAccessNotice } from "@/components/product-access-notice";
import { useAuth } from "@/components/auth-provider";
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
import { canUseProductWizard } from "@/lib/product-access";
import {
  getSelectedGenerationId,
  setSelectedGenerationId as saveSelectedGenerationId,
} from "@/lib/selected-generation";

// 仅用于服务端 steps 缺少标题时的兜底文案；正常应以 workflow.steps 为准。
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
  const { user, loading: authLoading } = useAuth();
  // 六步向导的角色白名单：admin/labeler/user（与后端内容编辑角色一致）；
  // reviewer 只做标注复核/评测，直接展示说明而不发起任何业务请求。
  const canUseWizard = canUseProductWizard(user?.role);

  const [product, setProduct] = useState<Product | null>(null);
  const [workflow, setWorkflow] = useState<ProductWorkflow | null>(null);
  const [generations, setGenerations] = useState<Generation[]>([]);
  const [selectedGenerationId, setSelectedGenerationId] = useState<string | null>(
    null,
  );
  const [loading, setLoading] = useState(true);
  // 整页错误态“重新加载”的请求中标记：按钮文案/禁用态与错误文案一起提供可见反馈。
  const [reloading, setReloading] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [banner, setBanner] = useState("");
  const [confirmedJump, setConfirmedJump] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const confirmRef = useRef<CopyConfirmHandle | null>(null);
  const recognizeRef = useRef<RecognizeAttributesHandle | null>(null);

  // 三份数据必须一起刷新：product（标题/图片）、workflow（门禁）、generations（文案版本）。
  // 用 Promise.all 保证它们来自同一时刻，避免门禁与列表短暂不一致。
  // 注意：刷新 workflow 时如果还没到第 6 步，要撤销 confirmedJump，
  // 否则用户后退后第 6 步仍然显示为解锁。
  const refresh = useCallback(async () => {
    const [nextProduct, nextWorkflow, nextGenerations] = await Promise.all([
      getProduct(id),
      getProductWorkflow(id),
      listGenerations(id),
    ]);
    setProduct(nextProduct);
    setWorkflow(nextWorkflow);
    if (nextWorkflow.current_step < 6) setConfirmedJump(false);
    setGenerations(nextGenerations);
    setSelectedGenerationId(
      nextWorkflow.active_generation_id ?? getSelectedGenerationId(id),
    );
    return nextWorkflow;
  }, [id]);

  // 首次加载：与 refresh 逻辑相同，但多了一个 active 标记。
  // 之所以不直接调用 refresh，是因为这里要自己控制 loading/错误态，
  // 而 refresh 被底部“重新加载”和步骤回调复用，失败时走 banner 而不是整页错误。
  // 依赖只有 id：切换样衣时重新拉全部数据。
  useEffect(() => {
    // 登录态未恢复或角色不允许时，不预拉 product/workflow/generations：
    // 旧实现挂载即 Promise.all，未登录直达或 reviewer 也能拿到业务读数据（F-02）。
    if (authLoading || !user || !canUseWizard) return;
    let active = true;
    Promise.all([getProduct(id), getProductWorkflow(id), listGenerations(id)])
      .then(([nextProduct, nextWorkflow, nextGenerations]) => {
        if (!active) return;
        setProduct(nextProduct);
        setWorkflow(nextWorkflow);
        setGenerations(nextGenerations);
        setSelectedGenerationId(
          nextWorkflow.active_generation_id ?? getSelectedGenerationId(id),
        );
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
  }, [id, authLoading, user, canUseWizard]);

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
  // 选择优先级：服务端 active_generation_id > sessionStorage > 最新一条。
  // 服务端字段能跨设备/刷新恢复；sessionStorage 只覆盖“刚生成但还没设为 active”的瞬间。
  const activeGenerationId = workflow?.active_generation_id ?? null;
  const effectiveSelectedId =
    activeGenerationId ?? selectedGenerationId ?? latestGenerationId;
  const selectedGeneration =
    generations.find((item) => item.id === effectiveSelectedId) ??
    generations.find((item) => item.id === latestGenerationId) ??
    null;

  const currentStep = workflow?.current_step ?? 1;
  // 门禁的唯一来源是 workflow.current_step（服务端算好的）。
  // confirmedJump 是“确认接口已成功、workflow 还没返回”的乐观补丁：
  // 只在确认回调里置 true，刷新到 current_step>=6 后自动失效。
  const maxStep = confirmedJump ? Math.max(currentStep, 6) : currentStep;

  // 只接受 1–6 的整数；非法/缺省用 0 表示“没指定”。
  // 不能直接把字符串转 Number 后使用：""、null、越界值都要过滤。
  const rawStep = searchParams.get("step");
  const requestedStep = /^[1-6]$/.test(rawStep ?? "") ? Number(rawStep) : 0;
  // 用户想看的步骤必须落在 [1, maxStep] 内：
  // 想跳第 6 步但只解锁到第 3 步时，实际停留第 3 步。
  // 这样即使用户手改 URL，也无法绕过门禁渲染后面步骤。
  const activeStep =
    requestedStep >= 1 && requestedStep <= maxStep ? requestedStep : maxStep;

  // ?blocked=1 时显示“下一步为什么锁着”：从 workflow.steps 里找 maxStep+1 的
  // blocking_reason（例如“合规通过后解锁”），比一句笼统的“请先完成上一步”更有指导性。
  const blockedParam = searchParams.get("blocked") === "1";
  const blockedNotice =
    blockedParam && workflow
      ? workflow.steps.find((step) => step.step === maxStep + 1)
          ?.blocking_reason || "请先完成上一步流程。"
      : "";

  // URL 纠正：如果 ?step= 超过当前 maxStep，用 replace 改写成合法值并带上 blocked=1。
  // 用 replace 而不是 push，避免用户点“返回”又被重定向回来，形成历史死循环。
  useEffect(() => {
    if (!workflow) return;
    if (requestedStep >= 1 && requestedStep > maxStep) {
      router.replace(`/products/${id}?step=${maxStep}&blocked=1`, {
        scroll: false,
      });
    }
  }, [id, maxStep, requestedStep, router, workflow]);

  // 步骤条/上一步的跳转：先 clamp 到 [1, maxStep]。
  // 往后退时清 confirmedJump，保证第 6 步重新受服务端门禁约束。
  // push 会留下历史记录，用户可以用浏览器返回在步骤间来回。
  const goTo = useCallback(
    (step: number) => {
      const target = Math.min(Math.max(1, step), maxStep);
      if (step < 6) setConfirmedJump(false);
      setBanner("");
      router.push(`/products/${id}?step=${target}`, { scroll: false });
    },
    [id, maxStep, router],
  );

  // 子组件完成后调用：先刷新 workflow，再按“目标步骤”和“服务端实际步骤”取较小值跳转。
  // 为什么要重新读服务端？因为组件本地的成功状态可能早于后端事务提交；
  // 以服务端 current_step 为准，避免跳到一个其实还没解锁的步骤。
  const handleAdvance = useCallback(
    async (target: number) => {
      try {
        const nextWorkflow = await refresh();
        const nextStep = Math.min(target, nextWorkflow.current_step);
        setBanner("");
        router.push(`/products/${id}?step=${nextStep}`, { scroll: false });
      } catch (err: unknown) {
        setBanner(err instanceof Error ? err.message : "流程状态刷新失败");
      }
    },
    [id, refresh, router],
  );

  // 先做会话/角色门禁，再渲染业务 loading：三个状态互斥，避免登录页闪现或
  // 未授权用户停在不结束的“正在加载样衣流程…”。
  if (authLoading) {
    return <WizardFallback />;
  }

  if (!user) {
    const query = searchParams.toString();
    const nextPath = `/products/${id}${query ? `?${query}` : ""}`;
    return (
      <div className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <ProductAccessNotice
          message="请先登录后继续样衣流程。"
          mode="login"
          nextPath={nextPath}
        />
      </div>
    );
  }

  if (!canUseWizard) {
    return (
      <div className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <ProductAccessNotice mode="reviewer" nextPath={`/products/${id}`} />
      </div>
    );
  }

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
          <p aria-live="polite" className="text-sm text-[#9a6512]">
            {loadError || "没有找到这件样衣。"}
          </p>
          <button
            className="mt-4 rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-sm text-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-60"
            disabled={reloading}
            onClick={() => {
              if (reloading) return;
              // 整页错误态下没有 banner 可展示：
              // 1) 点击后立刻置 reloading，按钮变“正在重新加载…”并禁用；
              // 2) 失败把新错误写回 loadError（错误文案在上方 aria-live 区域更新）；
              // 3) 成功才清空 loadError，随后 refresh() 写入的 product/workflow 会渲染正常页面。
              // 旧实现只写隐藏 banner，且成功前不置 loading，用户完全看不出点击是否生效。
              setReloading(true);
              refresh()
                .then(() => {
                  setLoadError("");
                })
                .catch((err: unknown) => {
                  setLoadError(err instanceof Error ? err.message : "加载失败");
                })
                .finally(() => {
                  setReloading(false);
                });
            }}
            type="button"
          >
            {reloading ? "正在重新加载…" : "重新加载"}
          </button>
          {reloading ? (
            <p className="mt-2 text-xs text-[#8a9a9a]" role="status">
              正在重新加载样衣流程…
            </p>
          ) : null}
        </div>
      </div>
    );
  }

  // nextStep 只在“当前步骤之后还有已解锁步骤”时存在；
  // 没有 nextStep 但仍有 lockedNext，说明下一步被门禁挡住（按钮显示“待解锁”）。
  const nextStep =
    activeStep < maxStep
      ? workflow.steps.find((item) => item.step === activeStep + 1) ?? null
      : null;
  // 第 2 步（确认属性）与第 5 步（文案确认）的“下一步”不是简单 goTo，
  // 而是要调用子组件暴露的 ref.confirm()，让子组件先校验/保存，再回调 onAdvance。
  // 其余步骤的下一步只是切换视图。
  const isCopyConfirmStep = activeStep === 5;
  const isRecognizeStep = activeStep === 2;
  const lockedNext =
    maxStep < workflow.steps.length
      ? workflow.steps.find((item) => item.step === maxStep + 1) ?? null
      : null;
  const stepTitle = (step: number) =>
    step === 1
      ? "上传图片"
      : workflow.steps.find((item) => item.step === step)?.title ??
        STEP_TITLES[step - 1] ??
        "";

  return (
    <div className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductStepBar
          activeStep={activeStep}
          garmentType={product?.garment_type ?? "bra"}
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
        {/* 步骤 → 组件的映射：
                    1–2 共用 RecognizeAttributesStep（phase 区分“上传/识别”与“确认属性”）；
                    3 内容工厂、4 合规、5 文案确认、6 套图导出。
                    注意第 5 步如果还没有 generation，会显示提示而不是渲染组件。 */}
        {activeStep <= 2 ? (
            /* 第 1–2 步：识别（phase=1）/ 确认属性（phase=2），同一个组件复用 */
            <RecognizeAttributesStep
              ref={recognizeRef}
              onAdvance={handleAdvance}
              onRefresh={handleRefresh}
              phase={activeStep === 1 ? 1 : 2}
            />
          ) : activeStep === 3 ? (
            /* 第 3 步：内容工厂（生成/切换文案版本） */
            <StudioStep onBlocked={handleBlocked} onRefresh={handleRefresh} />
          ) : activeStep === 4 ? (
            /* 第 4 步：合规检查与修正 */
            <ComplianceStep onBlocked={handleBlocked} onRefresh={handleRefresh} />
          ) : activeStep === 5 ? (
            /* 第 5 步：文案确认；还没有 generation 时只显示提示，不渲染组件 */
            selectedGeneration ? (
              <CopyConfirmStep
                ref={confirmRef}
                generation={selectedGeneration}
                product={product}
                onBlocked={setBanner}
                onBusyChange={setConfirming}
                onConfirmed={() => {
                  if (selectedGeneration) {
                    saveSelectedGenerationId(id, selectedGeneration.id);
                  }
                  setConfirmedJump(true);
                  router.push(`/products/${id}?step=6`, { scroll: false });
                  refresh()
                    .then((nextWorkflow) => {
                      if (nextWorkflow.current_step < 6) setConfirmedJump(false);
                    })
                    .catch(() => {
                      /* 确认已成功；流程状态刷新失败不阻断进入套图 */
                    });
                }}
              />
            ) : (
              <div className="rounded-2xl border border-[#f0dfbd] bg-[#fbf3e4] p-8 text-sm leading-6 text-[#8a5a16]">
                还没有生成文案，请先完成第 3 步。
              </div>
            )
          ) : (
            /* 第 6 步：套图与导出 */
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
                {nextStep.blocking_reason || "当前已解锁，可继续下一步"}
              </div>
            ) : lockedNext ? (
              <div className="mt-1 max-w-[460px]">
                下一步「{lockedNext.title}」：
                {lockedNext.blocking_reason || "完成当前步骤后解锁"}
              </div>
            ) : (
              <div className="mt-1">流程已完成，可导出素材包</div>
            )}
          </div>
          <button
            className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:opacity-40"
            disabled={
              isCopyConfirmStep
                ? confirming || !selectedGeneration
                : isRecognizeStep
                  ? false
                  : !nextStep
            }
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

/**
 * 向导页入口（默认导出）：只做 Suspense 包裹，真正的逻辑在 WizardPage。
 * useSearchParams 会让页面在预渲染时变成动态的，Next 16 要求它处于 Suspense 边界内，
 * 否则 build 报 “useSearchParams() should be wrapped in a suspense boundary”；
 * 开发模式往往不报错，学生很容易到 pnpm build 才发现。
 */
export default function Page() {
  return (
    <Suspense fallback={<WizardFallback />}>
      <ProductWizard />
    </Suspense>
  );
}
