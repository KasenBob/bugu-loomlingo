"use client";

/**
 * 六步产品流程条（client component）
 *
 * 位置：/products/[id] 向导页顶部；由服务端 workflow 数据驱动。
 * 输入：steps（WorkflowStep[]）、activeStep、maxStep、onSelect。
 * 输出：可点击的步骤条；已解锁步骤可跳转，未解锁步骤禁用。
 * 依赖：lib/api.ts 的 WorkflowStep 类型。
 * 阅读顺序：先看 reachable/completed/isCurrent 的推导，再看按钮 disabled 条件。
 *
 * 坑：不要直接拿 item.status 渲染。服务端返回的 status 可能滞后于 maxStep
 *     （例如刚确认完、workflow 还没刷新），所以这里以 maxStep 为准重新推导，
 *     否则会出现“明明能点却是灰色”的短暂错位。
 */

import { garmentLabel, type GarmentType, type WorkflowStep } from "@/lib/api";

/**
 * 六步进度条的 props。
 * - steps：后端 workflow.steps（含 title/status/locked/blocking_reason）。
 * - activeStep：当前展示的步骤（已被父页面 clamp 到 1..maxStep）。
 * - maxStep：服务端允许到达的最大步骤；只有 <= maxStep 的步骤可点击。
 * - onSelect：点击已解锁步骤时触发，父页面据此改 ?step= 并刷新门禁。
 */
type Props = {
  steps: WorkflowStep[];
  activeStep: number;
  maxStep: number;
  /** 品类标签；不传时按文胸显示，老页面无需同步改调用。 */
  garmentType?: GarmentType;
  onSelect: (step: number) => void;
};

const STATUS_LABEL: Record<string, string> = {
  completed: "已完成",
  current: "进行中",
  next: "下一步",
  locked: "待解锁",
};

/**
 * 六步流程进度条（受控展示组件，不自己请求数据）。
 * 步骤状态完全来自后端 steps；点击某步只是“请求跳转”，
 * 真正能否进入由父页面按 maxStep 与 workflow 再判断。
 */
export function ProductStepBar({
  steps,
  activeStep,
  maxStep,
  garmentType = "bra",
  onSelect,
}: Props) {
  return (
    <div className="rounded-2xl border border-[#e1e9e6] bg-white px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="flex items-center gap-2 text-[11px] font-semibold tracking-[0.18em] text-[#c8912f]">
          样衣流程
          <span className="rounded-full border border-[#d9c9a3] bg-[#fbf7ec] px-2 py-0.5 text-[9px] font-medium tracking-normal text-[#8a5a16]">
            {garmentLabel(garmentType)}
          </span>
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
          // 门禁只认 maxStep：step < maxStep 视为已完成，step === maxStep 是“当前可到达”，
          // step > maxStep 一律锁定。item.completed 仅作为补充信号，
          // 因为它是服务端快照，可能比用户刚完成的操作慢一拍。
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
                // 已激活的步骤也禁用：点击当前步骤没有意义，还能避免重复 push 历史记录。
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
