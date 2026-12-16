"use client";

/**
 * 评测看板（/eval）
 *
 * 位置：内部角色（标注员/复核员/管理员）查看 AI 质量指标；普通用户导航里没有入口。
 * 输入：/api/v1/eval/summary 的 EvalSummary。
 * 输出：识别准确率、RAG、合规混淆矩阵、模型对比、失败案例等只读图表。
 * 依赖：getEvalSummary、SiteHeader、Metric 小组件。
 * 阅读顺序：先看加载/错误/空三态，再看顶部 6 个 Metric，
 *           最后看逐属性条形图与混淆矩阵的阈值含义。
 *
 * 坑：页面明确标注“示例数据”，不要把这里的数字当成真实生产评测；
 *     混淆矩阵的 TP/FP/FN/TN 方向由后端定义，改口径时前后端要一起改。
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { SiteHeader } from "@/components/site-header";
import { getEvalSummary, type EvalSummary } from "@/lib/api";

// 评测看板是内部页面：属性标签要覆盖三类品类，否则男裤/女裤的
// waist_type/fit/gusset 会直接显示成英文 key。
const FIELD_LABELS: Record<string, string> = {
  category: "品类",
  cup: "杯型",
  strap: "肩带",
  lace: "花边/面料感",
  fabric: "面料",
  craft: "工艺",
  style: "风格",
  selling_points: "卖点",
  waist_type: "腰型",
  fit: "版型",
  gusset: "裆部",
};

// 纯展示卡片：tone 只控制数字颜色，不参与业务判断。
// 把重复的“标题+大数字+说明”抽出来，避免 6 张卡片复制粘贴。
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

/**
 * 评测页：展示示例/真实评测的汇总指标与对比结果。
 * 只读页面，数据来自 /eval/summary；mock 数据会显式标注，避免误读。
 */
export default function EvalPage() {
  const router = useRouter();
  const { user, loading: authLoading } = useAuth();
  const [data, setData] = useState<EvalSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  // 普通用户不应看到评测看板（导航已隐藏，但直接输入 URL 仍可达）；
  // 后端 /eval/summary 目前是公开只读接口，所以前端也要把入口挡住。
  const allowed = Boolean(user && user.role !== "user");

  useEffect(() => {
    if (authLoading) return;
    if (!user) {
      router.replace("/login?next=/eval");
      return;
    }
    if (user.role === "user") {
      router.replace("/my");
    }
  }, [authLoading, user, router]);

  // reloadKey 变化时重新请求；cancelled 防止旧请求覆盖新结果
  // （快速点重试时尤其容易发生）。
  useEffect(() => {
    if (!allowed) return;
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
  }, [reloadKey, allowed]);

  // 登录态未知或角色正在跳转时先给占位，避免先闪出评测数据再被踢走。
  if (authLoading || !allowed) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
          {authLoading ? "正在确认登录状态…" : "正在跳转…"}
        </div>
      </main>
    );
  }

  // 错误态整页早返回：保证用户看到明确的重试按钮，
  // 而不是一堆显示 0 的图表（那会让人误以为评测结果真的很差）。
  if (error) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[#efd3a3] bg-[#fdf1de] px-4 py-3 text-sm text-[#9a6512]">
            <span>{error}</span>
            <button
              className="rounded-md border border-[#e5c48c] bg-white px-3 py-1.5 text-xs font-medium text-[#9a6512] hover:border-[#c8912f]"
              onClick={() => {
                setError(null);
                setData(null);
                setReloadKey((key) => key + 1);
              }}
              type="button"
            >
              重试
            </button>
          </div>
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

  // 解构后模板更短；注意 data.models / data.bad_cases 仍在下面直接使用。
  const { recognition, rag, compliance, performance } = data;

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-10">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-xl font-semibold tracking-tight">评测看板</h1>
            <p className="mt-1 text-xs text-[#8a9a9a]">
              {data.dataset.cases} 条评测集 · {data.dataset.fields} 个属性 · 4 类指标
            </p>
          </div>
          <span className="rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-1.5 text-xs font-medium text-[#9a6512]">
            评测集 {data.dataset.version} · {data.dataset.cases} 条
          </span>
        </div>

        <div className="mt-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-[11px] leading-5 text-[#9a6512]">
          识别为合成示例；合规为 {compliance.samples} 条人工校准集（规则 {compliance.rules_version ?? "v0.2"}）；RAG 为真实检索。
          答辩前用学生真实标注集重跑。
        </div>

        <section className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#cfe0da] bg-[#eaf4f0] px-4 py-3">
          <div>
            <h2 className="text-sm font-semibold text-[#0f6b5c]">知识图谱 · 标注可视化</h2>
            <p className="mt-1 text-xs text-[#5b6b6b]">
              一条训练数据 = 一句话 + 实体 + 关系；用 3 个示例讲清“为什么不是 8 属性表”。
            </p>
          </div>
          <Link
            className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-xs font-medium text-white hover:bg-[#0c5a4d]"
            href="/eval/kg-annotation"
            target="_blank"
          >
            查看标注示例 ↗
          </Link>
        </section>

        {/* 离线实验入口：只做展示，不接生产。单独一张卡片提醒“小样本、未接生产”，
            避免被误当成上面的在线评测指标。 */}
        <section className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-[#efd3a3] bg-[#fdf8ee] px-4 py-3">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-semibold text-[#8a5a10]">KG 自训模型（离线实验）</h2>
              <span className="rounded-full bg-[#fdf1de] px-2 py-0.5 text-[10px] font-semibold text-[#9a6512]">
                未接生产
              </span>
            </div>
            <p className="mt-1 text-xs text-[#5b6b6b]">
              bert-base-chinese · 150 条小样本 · test 30 条；离线实体识别 + 关系分类，不参与六步流程。
            </p>
          </div>
          <Link
            className="rounded-lg bg-[#9a6512] px-4 py-2 text-xs font-medium text-white hover:bg-[#7a4f0c]"
            href="/lab/kg-model"
            target="_blank"
          >
            查看实验页 ↗
          </Link>
        </section>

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
                  // 阈值约定：≥90% 绿色、85–90% 黄色、<85% 红色。
                  // 这是产品口径，不是统计学结论；调整阈值时只改这里。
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
                <li className="flex gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#c8912f]" />
                  识别：8 属性 exact match，取逐属性平均。
                </li>
                <li className="flex gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#c8912f]" />
                  RAG：{rag.queries} 条查询，统计 Hit@4 与 MRR。
                </li>
                <li className="flex gap-2">
                  <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#c8912f]" />
                  合规：{compliance.samples} 条人工校准，规则 {compliance.rules_version ?? "v0.2"}。
                </li>
              </ul>
            </section>

          </div>
        </div>

        <p className="mt-6 text-[10px] text-[#8fa39e]">
          当前为示例数据；正式评测以学生真实标注集为准。
        </p>
      </div>
    </main>
  );
}
