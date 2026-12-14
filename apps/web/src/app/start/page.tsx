"use client";

/**
 * 新建样衣页（/start，第 1 步）
 *
 * 位置：工作台“新建样衣”入口；上传成功后跳到 /products/[id]?step=2。
 * 输入：无路由参数；依赖 AuthProvider 的登录态。
 * 输出：上传组件 NewProductUpload + 静态步骤条 + 登录引导。
 * 依赖：NewProductUpload、ProductStepBar、useAuth、useRouter。
 * 阅读顺序：先看 loading/未登录两个早返回，再看 START_STEPS 只是“示意门禁”，
 *           最后看 onDone 如何决定跳到第 1 步还是第 2 步。
 *
 * 坑：真正的六步门禁不在这里，而在 /products/[id] 由服务端 workflow 计算；
 *     这里写死 START_STEPS 只是为了让上传页也有流程条，别把它当成权限来源。
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { NewProductUpload } from "@/components/new-product-upload";
import { ProductStepBar } from "@/components/product-step-bar";
import { SiteHeader } from "@/components/site-header";
import type { GarmentType, WorkflowStep } from "@/lib/api";

// 静态步骤条：上传页还没有 productId，拿不到服务端 workflow，
// 因此先展示“第 1 步进行中、其余锁定”的固定快照。
const START_STEPS: WorkflowStep[] = [
  {
    step: 1,
    key: "recognize",
    title: "上传图片",
    status: "current",
    locked: false,
    completed: false,
    blocking_reason: null,
  },
  {
    step: 2,
    key: "confirm_attributes",
    title: "确认属性",
    status: "locked",
    locked: true,
    completed: false,
    blocking_reason: "上传并识别后解锁",
  },
  {
    step: 3,
    key: "generate_content",
    title: "生成内容",
    status: "locked",
    locked: true,
    completed: false,
    blocking_reason: "确认属性后解锁",
  },
  {
    step: 4,
    key: "compliance",
    title: "合规检查",
    status: "locked",
    locked: true,
    completed: false,
    blocking_reason: "生成内容后解锁",
  },
  {
    step: 5,
    key: "copy_confirm",
    title: "文案确认",
    status: "locked",
    locked: true,
    completed: false,
    blocking_reason: "合规通过后解锁",
  },
  {
    step: 6,
    key: "assets",
    title: "套图与导出",
    status: "locked",
    locked: true,
    completed: false,
    blocking_reason: "文案确认后解锁",
  },
];

/**
 * 新建样衣页：上传图片 → 创建产品 → 触发识别 → 跳转向导。
 * 识别失败时带 productId 进入第 1 步重试，避免重复创建产品。
 */
export default function StartPage() {
  // 上传前还没有 Product，步骤条先用本地选择的品类；创建成功后详情页会用服务端 garment_type 覆盖。
  const [garmentType, setGarmentType] = useState<GarmentType>("bra");
  // 三种状态必须分开处理：loading（还在查会话）不能当成未登录，
  // 否则刷新 /start 会闪一下登录页；只有 loading=false 且 user=null 才引导登录。
  const { user, loading } = useAuth();
  const router = useRouter();

  if (loading) {
    return (
      <main className="min-h-screen bg-[#f4f7f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20 text-center text-sm text-[#8a9a9a]">
          正在检查登录状态…
        </div>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20">
          <h1 className="text-xl font-semibold">请先登录再上传样衣</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">
            上传和识别会保存到你的记录；登录后回到第 1 步继续。
          </p>
          <Link
            className="mt-6 inline-flex rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
            href="/login?next=%2Fstart"
          >
            去登录 →
          </Link>
        </div>
      </main>
    );
  }

  // 复核员只有只读/复核权限，后端 require_uploader 会拒绝上传请求；
  // 前端不要再展示上传表单，否则用户填完才吃 403。
  if (user.role === "reviewer") {
    return (
      <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20">
          <h1 className="text-xl font-semibold">复核员无需上传样衣</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">
            请到标注队列处理待复核任务；新建样衣仅对普通用户、标注员和管理员开放。
          </p>
          <Link
            className="mt-6 inline-flex rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
            href="/label"
          >
            进入标注队列 →
          </Link>
        </div>
      </main>
    );
  }

  return (
    <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
      <SiteHeader />
      <section className="mx-auto max-w-6xl px-6 py-8">
        <ProductStepBar
          activeStep={1}
          garmentType={garmentType}
          maxStep={1}
          onSelect={() => undefined}
          steps={START_STEPS}
        />

        <div className="mt-6 flex flex-wrap items-end justify-between gap-3">
          <div>
            <div className="text-[11px] font-semibold tracking-[0.16em] text-[#c8912f]">
              STEP 01 · 上传图片
            </div>
            <h1 className="mt-1 text-2xl font-semibold tracking-tight">上传样衣图片</h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[#5b6b6b]">
              选择或拖入样衣图片，系统会创建样衣任务并自动识别 8 个属性；识别完成后自动进入第
              2 步确认属性。
            </p>
          </div>
          <Link className="text-xs text-[#5b6b6b] hover:text-[#0f6b5c]" href="/products">
            查看已有任务 →
          </Link>
        </div>

        <div className="mt-5">
          {/* onDone 的 nextStep 可能是 1 或 2：
                      识别失败时回第 1 步（产品已创建，可重试识别），成功才进第 2 步。
                      用 router.replace 而不是 push，避免用户点“返回”又回到上传页重复建任务。 */}
          <NewProductUpload
            onDone={(productId, nextStep) => {
              router.replace(`/products/${productId}?step=${nextStep}`);
            }}
            onGarmentChange={setGarmentType}
          />
        </div>

        <div className="mt-5 rounded-xl border border-[#e1e9e6] bg-white px-4 py-3 text-xs leading-6 text-[#5b6b6b]">
          下一步「确认属性」：上传并识别后自动解锁；如果识别中断，会先进入这件样衣的第 1
          步，可重新识别后继续。
        </div>
      </section>
    </main>
  );
}
