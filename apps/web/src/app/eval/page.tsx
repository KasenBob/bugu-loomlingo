"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import { getEvalSummary, type EvalSummary } from "@/lib/api";

const FIELD_LABELS: Record<string, string> = {
  category: "品类",
  cup: "杯型",
  strap: "肩带",
  lace: "花边/面料感",
  fabric: "面料",
  craft: "工艺",
  style: "风格",
  selling_points: "卖点",
};

function Metric({
  label,
  value,
  note,
  tone = "green",
}: {
  label: string;
  value: string;
  note: string;
  tone?: "green" | "gold" | "dark";
}) {
  const color =
    tone === "gold"
      ? "text-[#9a6512]"
      : tone === "dark"
        ? "text-[#0e1b21]"
        : "text-[#0f6b5c]";
  return (
    <div className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
      <p className="text-[11px] font-semibold tracking-wide text-[#5b6b6b]">
        {label}
      </p>
      <p className={`mt-2 text-2xl font-bold tracking-tight ${color}`}>{value}</p>
      <p className="mt-1 text-[11px] text-[#5b6b6b]">{note}</p>
    </div>
  );
}

export default function EvalPage() {
  const [data, setData] = useState<EvalSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getEvalSummary()
      .then((next) => {
        if (!cancelled) setData(next);
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载评测失败");
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (error) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <p className="rounded-xl border border-[#efd3a3] bg-[#fdf1de] px-4 py-3 text-sm text-[#9a6512]">
            {error}
          </p>
        </div>
      </main>
    );
  }

  if (!data) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
          正在读取评测结果…
        </div>
      </main>
    );
  }

  const { recognition, rag, compliance, performance } = data;
  const complianceTotal = compliance.tp + compliance.fp + compliance.fn + compliance.tn;

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-10">
        <p className="text-xs text-[#5b6b6b]">
          工作台 / 评测与证据
        </p>
        <div className="mt-4 flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <p className="text-xs font-semibold tracking-[0.22em] text-[#0f6b5c]">
              STEP 05 · 评测
            </p>
            <h1 className="mt-2 text-3xl font-bold tracking-tight">
              不是感觉准，是测出来的
            </h1>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-[#5b6b6b]">
              {data.dataset.cases} 条识别评测集、{data.dataset.fields} 个属性、4 类指标。
              识别为合成示例，合规为人工校准集，RAG 已接真实检索；正式版换学生真实标注集重跑。
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Link
              className="rounded-xl border border-[#cfe0da] bg-white px-4 py-2.5 text-sm font-semibold text-[#0f6b5c] transition hover:border-[#0f6b5c]"
              href="/"
            >
              回到工作台
            </Link>
            <span className="rounded-xl border border-[#efd3a3] bg-[#fdf1de] px-4 py-2.5 text-sm font-semibold text-[#9a6512]">
              评测集 {data.dataset.version} · {data.dataset.cases} 条
            </span>
          </div>
        </div>

        <div className="mt-6 rounded-xl border border-[#efd3a3] bg-[#fdf1de] px-4 py-3 text-xs leading-5 text-[#9a6512]">
          <strong>数据口径：</strong>
          识别为合成示例，用于验证评测链路；合规为 {compliance.samples} 条人工校准集（规则 {compliance.rules_version ?? "v0.2"}），
          RAG 已接 pgvector 真实检索（12 条知识块、27 条查询）。答辩前识别必须用学生真实标注集替换并重跑，
          不能把示例数字说成实测结果。
        </div>

        <div className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Metric
            label="识别准确率 · 8 属性平均"
            value={`${recognition.overall_accuracy.toFixed(1)}%`}
            note={`${data.dataset.cases} 条样本 · ${recognition.error_cases} 条至少 1 项错`}
          />
          <Metric
            label="JSON 合法率"
            value={`${recognition.json_valid.toFixed(1)}%`}
            note="Schema 校验通过比例"
            tone="gold"
          />
          <Metric
            label="RAG Hit@4"
            value={`${rag.hit_at_4.toFixed(1)}%`}
            note={`MRR ${rag.mrr.toFixed(3)} · ${rag.queries} 条查询${rag.source ? " · 真实检索" : ""}`}
          />
          <Metric
            label="合规召回"
            value={`${compliance.recall.toFixed(1)}%`}
            note={`${compliance.samples} 条样本 · 精确率 ${compliance.precision.toFixed(1)}%`}
            tone="gold"
          />
          <Metric
            label="P95 延迟"
            value={`${(performance.p95_ms / 1000).toFixed(1)}s`}
            note={`P50 ${(performance.p50_ms / 1000).toFixed(1)}s`}
            tone="dark"
          />
          <Metric
            label="单款成本"
            value={`¥${performance.avg_cost_cny.toFixed(3)}`}
            note="识别 + 生成 + 合规的示例口径"
            tone="dark"
          />
        </div>

        <div className="mt-6 grid gap-5 lg:grid-cols-[1.55fr_1fr]">
          <div className="space-y-5">
            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
              <div className="flex items-baseline justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold">8 属性准确率</h2>
                  <p className="mt-1 text-xs text-[#5b6b6b]">
                    逐属性 exact match；低于 90% 标黄，低于 85% 标红。
                  </p>
                </div>
                <span className="text-[11px] text-[#5b6b6b]">
                  低置信度召回 {recognition.low_confidence_recall.toFixed(1)}%
                </span>
              </div>
              <div className="mt-4 space-y-3">
                {recognition.per_field.map((item) => {
                  const tone =
                    item.accuracy >= 90
                      ? "bg-[#0f6b5c]"
                      : item.accuracy >= 85
                        ? "bg-[#c8912f]"
                        : "bg-[#b3412f]";
                  return (
                    <div key={item.field} className="grid grid-cols-[72px_1fr_54px] items-center gap-3">
                      <span className="text-xs text-[#5b6b6b]">
                        {FIELD_LABELS[item.field] ?? item.field}
                      </span>
                      <div className="h-2 overflow-hidden rounded-full bg-[#eef3f1]">
                        <div
                          className={`h-full rounded-full ${tone}`}
                          style={{ width: `${item.accuracy}%` }}
                        />
                      </div>
                      <span className="text-right text-xs font-semibold tabular-nums">
                        {item.accuracy.toFixed(1)}%
                      </span>
                    </div>
                  );
                })}
              </div>
            </section>

            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
              <h2 className="text-sm font-semibold">模型对比</h2>
              <p className="mt-1 text-xs text-[#5b6b6b]">
                同一批 100 条样本；相对成本以“我们”为 1.0×。
              </p>
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[560px] border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-[#d9e2e0] text-[11px] text-[#5b6b6b]">
                      <th className="py-2 pr-3 font-medium">模型</th>
                      <th className="py-2 pr-3 font-medium">准确率</th>
                      <th className="py-2 pr-3 font-medium">JSON 合法</th>
                      <th className="py-2 pr-3 font-medium">P95</th>
                      <th className="py-2 font-medium">相对成本</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.models.map((model) => (
                      <tr
                        key={model.name}
                        className={`border-b border-[#eef3f1] last:border-0 ${
                          model.ours ? "bg-[#eaf4f0]" : ""
                        }`}
                      >
                        <td className={`py-2.5 pr-3 ${model.ours ? "font-semibold text-[#0f6b5c]" : ""}`}>
                          {model.name}
                        </td>
                        <td className="py-2.5 pr-3 tabular-nums">{model.accuracy.toFixed(1)}%</td>
                        <td className="py-2.5 pr-3 tabular-nums">{model.json_valid.toFixed(1)}%</td>
                        <td className="py-2.5 pr-3 tabular-nums">{(model.p95_ms / 1000).toFixed(1)}s</td>
                        <td className="py-2.5 tabular-nums">{model.relative_cost}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
              <h2 className="text-sm font-semibold">失败案例</h2>
              <p className="mt-1 text-xs text-[#5b6b6b]">
                系统不假装全对：低置信度会标黄，下面是真实会犯的错。
              </p>
              <div className="mt-3 space-y-2">
                {data.bad_cases.map((item) => (
                  <div
                    key={`${item.id}-${item.field}`}
                    className="grid gap-2 rounded-xl border border-[#eef3f1] bg-[#f7faf9] px-3 py-2.5 text-xs sm:grid-cols-[110px_78px_1fr_1fr_56px] sm:items-center"
                  >
                    <span className="font-semibold text-[#0f6b5c]">{item.id}</span>
                    <span className="text-[#5b6b6b]">{FIELD_LABELS[item.field] ?? item.field}</span>
                    <span>
                      <span className="text-[10px] text-[#5b6b6b]">真值 </span>
                      {item.ground_truth}
                    </span>
                    <span>
                      <span className="text-[10px] text-[#5b6b6b]">预测 </span>
                      <span className="text-[#9a2f1f]">{item.prediction}</span>
                    </span>
                    <span className="text-right tabular-nums text-[#9a6512]">
                      {item.confidence.toFixed(2)}
                    </span>
                  </div>
                ))}
              </div>
            </section>
          </div>

          <div className="space-y-5">
            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
              <h2 className="text-sm font-semibold">合规混淆矩阵</h2>
              <p className="mt-1 text-xs text-[#5b6b6b]">
                {compliance.samples} 条样本：{compliance.violations} 条违规、{compliance.normals} 条正常；
                规则 {compliance.rules_version ?? "v0.2"}，精确匹配 {compliance.exact_match?.toFixed(1) ?? "-"}%。
              </p>
              <div className="mt-4 grid grid-cols-2 gap-2 text-center">
                <div className="rounded-xl bg-[#eaf4f0] p-3">
                  <p className="text-[10px] text-[#5b6b6b]">正确拦截 TP</p>
                  <p className="mt-1 text-xl font-bold text-[#0f6b5c]">{compliance.tp}</p>
                </div>
                <div className="rounded-xl bg-[#fdf1de] p-3">
                  <p className="text-[10px] text-[#5b6b6b]">误报 FP</p>
                  <p className="mt-1 text-xl font-bold text-[#9a6512]">{compliance.fp}</p>
                </div>
                <div className="rounded-xl bg-[#fbeae6] p-3">
                  <p className="text-[10px] text-[#5b6b6b]">漏网 FN</p>
                  <p className="mt-1 text-xl font-bold text-[#9a2f1f]">{compliance.fn}</p>
                </div>
                <div className="rounded-xl bg-[#f4f6f6] p-3">
                  <p className="text-[10px] text-[#5b6b6b]">正确放行 TN</p>
                  <p className="mt-1 text-xl font-bold text-[#0e1b21]">{compliance.tn}</p>
                </div>
              </div>
              <div className="mt-3 flex flex-wrap gap-1.5 text-[10px]">
                <span className="rounded-full bg-[#eaf4f0] px-2 py-1 text-[#0f6b5c]">
                  召回 {compliance.recall.toFixed(1)}%
                </span>
                <span className="rounded-full bg-[#fdf1de] px-2 py-1 text-[#9a6512]">
                  精确率 {compliance.precision.toFixed(1)}%
                </span>
                <span className="rounded-full bg-[#fbeae6] px-2 py-1 text-[#9a2f1f]">
                  误报 {compliance.false_positive_rate.toFixed(1)}%
                </span>
                <span className="rounded-full bg-[#f4f6f6] px-2 py-1 text-[#5b6b6b]">
                  红队 {compliance.red_team.blocked}/{compliance.red_team.cases}
                </span>
              </div>
            </section>

            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
              <h2 className="text-sm font-semibold">评测口径</h2>
              <ul className="mt-3 space-y-2 text-xs leading-5 text-[#5b6b6b]">
                {data.methodology.map((item) => (
                  <li key={item} className="flex gap-2">
                    <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#c8912f]" />
                    <span>{item}</span>
                  </li>
                ))}
              </ul>
            </section>

            <section className="rounded-2xl border border-[#d9e2e0] bg-[#0e1b21] p-5 text-white">
              <h2 className="text-sm font-semibold">怎么换成真实数据</h2>
              <ol className="mt-3 space-y-2 text-xs leading-5 text-[#b9c9c5]">
                <li>1. 学生按标注指南完成 100+ 条真实样衣标注。</li>
                <li>2. 替换 `scripts/build_eval.py` 里的合成数据源。</li>
                <li>3. 重跑脚本，生成新的 `results.json`。</li>
                <li>4. 页面不变，数字换成实测；把报告导出进答辩证据包。</li>
              </ol>
              <p className="mt-3 text-[10px] leading-4 text-[#8fa39e]">
                当前 {complianceTotal} 条合规样本、{data.dataset.cases} 条识别样本；版本{" "}
                {data.dataset.version}，种子 {data.dataset.seed}。
              </p>
            </section>
          </div>
        </div>

        <p className="mt-6 text-center text-[11px] text-[#8fa39e]">
          布谷织译 · 评测与证据 · 示例数据，正式报告以学生真实标注集为准
        </p>
      </div>
    </main>
  );
}
