"use client";

import Link from "next/link";

type Props = {
  activeStep: 1 | 2;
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

export function LabelStepBar({ activeStep }: Props) {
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
          return (
            <li key={item.step}>
              <Link
                aria-current={active ? "step" : undefined}
                className={`flex items-center gap-2.5 rounded-xl border px-3 py-2.5 transition ${
                  active
                    ? "border-[#0f6b5c] bg-[#eaf4f0]"
                    : completed
                      ? "border-[#d9e2e0] bg-white hover:border-[#0f6b5c]"
                      : "border-[#eef2f0] bg-[#f7faf9]"
                }`}
                href={item.href}
              >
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
              </Link>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
