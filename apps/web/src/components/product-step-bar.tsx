"use client";

import type { WorkflowStep } from "@/lib/api";

type Props = {
  steps: WorkflowStep[];
  activeStep: number;
  maxStep: number;
  onSelect: (step: number) => void;
};

const STATUS_LABEL: Record<string, string> = {
  completed: "已完成",
  current: "进行中",
  next: "下一步",
  locked: "待解锁",
};

export function ProductStepBar({ steps, activeStep, maxStep, onSelect }: Props) {
  return (
    <div className="rounded-2xl border border-[#e1e9e6] bg-white px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[11px] font-semibold tracking-[0.18em] text-[#c8912f]">
          样衣流程
        </p>
        <p className="text-[11px] text-[#8a9a9a]">
          第 {activeStep} 步 / 共 {steps.length} 步
        </p>
      </div>

      <ol className="mt-3 grid gap-2 sm:grid-cols-6">
        {steps.map((item) => {
          // 第 1 步统一显示为“上传图片”（服务端历史标题仍可能是“上传并识别”）。
          const title = item.step === 1 ? "上传图片" : item.title;
          const isActive = item.step === activeStep;
          const reachable = item.step <= maxStep;
          const beyondMax = item.step > maxStep;
          const completed = !beyondMax && (item.completed || item.step < maxStep);
          const isCurrent = !isActive && !completed && item.step === maxStep;
          const state = isActive
            ? "current"
            : isCurrent
              ? "next"
              : completed
                ? "completed"
                : "locked";
          return (
            <li className="min-w-0" key={item.step}>
              <button
                aria-current={isActive ? "step" : undefined}
                className={`flex w-full min-w-0 items-center gap-2 rounded-xl border px-2.5 py-2 text-left transition disabled:cursor-not-allowed ${
                  isActive || isCurrent
                    ? "border-[#0f6b5c] bg-[#eaf4f0]"
                    : completed
                      ? "border-[#d9e2e0] bg-white hover:border-[#0f6b5c]"
                      : "border-[#eef2f0] bg-[#f7faf9] opacity-70"
                }`}
                disabled={!reachable || isActive}
                onClick={() => onSelect(item.step)}
                type="button"
              >
                <span
                  className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold ${
                    isActive
                      ? "bg-[#0f6b5c] text-white"
                      : completed
                        ? "bg-[#cfe0da] text-[#0f6b5c]"
                        : "bg-[#eef2f0] text-[#8a9a9a]"
                  }`}
                >
                  {completed && !isActive ? "✓" : item.step}
                </span>
                <span className="min-w-0">
                  <span
                    className={`block truncate text-xs font-medium ${
                      isActive || completed ? "text-[#1f2a2a]" : "text-[#8a9a9a]"
                    }`}
                  >
                    {title}
                  </span>
                  <span
                    className={`block text-[10px] ${
                      isActive ? "text-[#0f6b5c]" : "text-[#8a9a9a]"
                    }`}
                  >
                    {STATUS_LABEL[state] ?? state}
                  </span>
                </span>
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
