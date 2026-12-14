"use client";

/**
 * 标注流程两步条（client component）
 *
 * 位置：/label/upload（第 1 步）与 /label（第 2 步）顶部。
 * 输入：activeStep（1 | 2）。
 * 输出：两步导航链接；已完成步骤显示对勾。
 * 依赖：next/link。
 * 阅读顺序：先看 STEPS 常量，再看 active/completed 的推导。
 *
 * 坑：这里只是导航，不做权限/门禁；真正的提交门禁在 /label/[id] 页面里
 *     （8 项填完才能提交、提交后锁定）。
 */

import Link from "next/link";

type Props = {
  activeStep: 1 | 2;
  /** 第 1 步“上传图片”是否可点。复核员没有上传权限，传 false 时步骤条只做展示。 */
  canUpload?: boolean;
};

const STEPS = [
  {
    step: 1,
    title: "上传图片",
    hint: "选择样衣图，创建标注任务",
    href: "/label/upload",
  },
  {
    step: 2,
    title: "标注队列",
    hint: "8 属性标注、提交与复核",
    href: "/label",
  },
] as const;

/**
 * 标注流程步骤条：只读展示当前处于哪一步（上传/标注/复核）。
 * 没有 onSelect：标注流程不允许随意跳步，完成状态由后端数据决定。
 */
export function LabelStepBar({ activeStep, canUpload = true }: Props) {
  return (
    <div className="rounded-2xl border border-[#e1e9e6] bg-white px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[11px] font-semibold tracking-[0.18em] text-[#c8912f]">
          标注流程
        </p>
        <p className="text-[11px] text-[#8a9a9a]">第 {activeStep} 步 / 共 2 步</p>
      </div>

      <ol className="mt-3 grid gap-2 sm:grid-cols-2">
        {STEPS.map((item) => {
          const active = item.step === activeStep;
          const completed = item.step < activeStep;
          // 复核员能看队列但不能上传：第 1 步不渲染成链接，
          // 避免点进去只看到“复核员无需上传”的只读页（t65 P2-4）。
          const clickable = item.step !== 1 || canUpload;
          const cardClass = `flex items-center gap-2.5 rounded-xl border px-3 py-2.5 transition ${
            active
              ? "border-[#0f6b5c] bg-[#eaf4f0]"
              : completed
                ? "border-[#d9e2e0] bg-white hover:border-[#0f6b5c]"
                : "border-[#eef2f0] bg-[#f7faf9]"
          }`;
          const content = (
            <>
              <span
                className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold ${
                  active
                    ? "bg-[#0f6b5c] text-white"
                    : completed
                      ? "bg-[#cfe0da] text-[#0f6b5c]"
                      : "bg-[#eef2f0] text-[#8a9a9a]"
                }`}
              >
                {completed ? "✓" : item.step}
              </span>
              <span className="min-w-0">
                <span
                  className={`block text-xs font-medium ${
                    active ? "text-[#1f2a2a]" : "text-[#5b6b6b]"
                  }`}
                >
                  {item.title}
                </span>
                <span className="mt-0.5 block truncate text-[10px] text-[#8a9a9a]">
                  {active ? "进行中 · " : ""}
                  {item.hint}
                </span>
              </span>
            </>
          );
          return (
            <li key={item.step}>
              {clickable ? (
                <Link
                  aria-current={active ? "step" : undefined}
                  className={cardClass}
                  href={item.href}
                >
                  {content}
                </Link>
              ) : (
                <div aria-disabled="true" className={cardClass}>
                  {content}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
