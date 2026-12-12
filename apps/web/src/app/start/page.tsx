"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";

import { useAuth } from "@/components/auth-provider";
import { NewProductUpload } from "@/components/new-product-upload";
import { ProductStepBar } from "@/components/product-step-bar";
import { SiteHeader } from "@/components/site-header";
import type { WorkflowStep } from "@/lib/api";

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

export default function StartPage() {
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

  return (
    <main className="min-h-screen bg-[#f4f7f6] text-[#1f2a2a]">
      <SiteHeader />
      <section className="mx-auto max-w-6xl px-6 py-8">
        <ProductStepBar
          activeStep={1}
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
          <NewProductUpload
            onDone={(productId, nextStep) => {
              router.replace(`/products/${productId}?step=${nextStep}`);
            }}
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
