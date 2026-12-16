"use client";

/**
 * KG 自训模型离线实验页（/lab/kg-model）
 *
 * 位置：评测看板 /eval 的“KG 自训模型（离线实验）”入口，不占一级导航。
 * 输入：静态 JSON（src/lib/kg-model-data.json，由 t123 的 metrics/predictions 导出）。
 * 输出：模型卡、dev/test 指标、3 条 test 样例、错误分析与诚实边界。
 * 依赖：useAuth 做内部页面守卫、SiteHeader、next/link；不请求 API、不加载模型。
 * 阅读顺序：先看顶部“离线实验”声明，再看模型卡/数据、指标 breakdown、
 *           样例（原文高亮 + 真值/预测三元组）、错误分类、局限。
 *
 * 坑：
 *   - 这里的 0.99 级 F1 来自 150 条模板化合成小样本，不能写成生产准确率；
 *   - 关系指标是 pipeline（实体和关系都用预测），negated 不参与匹配；
 *   - 页面数据是一次性静态快照，改模型后要重新跑
 *     apps/web/scripts/export-kg-model-data.py，而不是在页面里写死新数字。
 */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { useAuth } from "@/components/auth-provider";
import { SiteHeader } from "@/components/site-header";
import kgData from "@/lib/kg-model-data.json";

type Micro = {
  precision: number;
  recall: number;
  f1: number;
  correct: number;
  predicted: number;
  gold: number;
};

type TypeMetric = Micro & { type: string; label: string };

type SplitMetrics = {
  samples: number;
  entity: Micro;
  relation: Micro;
  entityPerType: TypeMetric[];
  relationPerType: TypeMetric[];
  relationOracle?: Micro;
};

type Span = { start: number; end: number; type: string; text: string };
type Entity = Span & { matched: boolean };
type Relation = {
  head: Span;
  relation: string;
  tail: Span;
  negated: boolean;
  matched: boolean;
};
type Sample = {
  index: number;
  id: string;
  text: string;
  goldEntities: Entity[];
  predEntities: Entity[];
  goldRelations: Relation[];
  predRelations: Relation[];
  entityCorrect: boolean;
  relationCorrect: boolean;
  entityMissing: number;
  entityExtra: number;
  relationMissing: number;
  relationExtra: number;
  note: string;
};
type Weight = {
  name: string;
  path: string;
  bytes: number;
  sha256: string;
  parameters: number;
  tensors: number;
};
type ErrorCategory = {
  id: string;
  title: string;
  kind: string;
  count: string;
  examples: { sampleId: string; text: string }[];
  cause: string;
  suggestion: string;
};
type KgModelData = {
  meta: {
    experiment: string;
    title: string;
    generatedFrom: string;
    finishedAt: string;
    notice: string;
  };
  model: {
    backbone: string;
    entityTask: string;
    relationTask: string;
    device: string;
    randomSeed: number;
    trainSeconds: number;
    finishedAt: string;
    nerEpochs: number;
    relationEpochs: number;
    nerBestEpoch: number;
    relationBestEpoch: number;
    learnRate: number;
    batchSize: number;
    maxLength: number;
    weightDecay: number;
    parameters: { entity: number; relation: number; total: number };
    weightsDir: string;
    weights: Weight[];
  };
  dataset: {
    total: number;
    splits: {
      split: string;
      samples: number;
      products: number;
      synthetic: number;
      augmented: number;
      real: number;
    }[];
    splitStrategy: string;
    sourceComposition: { real: number; augmented: number; synthetic: number };
    negativesRatio: number;
  };
  metrics: {
    dev: SplitMetrics;
    test: SplitMetrics;
    selectionNote: string;
  };
  errorStats: { entityErrorRows: number; relationErrorRows: number; testRows: number };
  samples: Sample[];
  sampleCuration: string;
  errorCategories: ErrorCategory[];
  limitations: string[];
  sourceFiles: Record<string, string>;
};

const data = kgData as unknown as KgModelData;

const RELATION_LABELS: Record<string, string> = {
  HAS_CRAFT: "工艺",
  HAS_CUP: "杯型",
  HAS_FABRIC: "面料",
  HAS_FEATURE: "特征/卖点",
  HAS_FIT: "版型",
  HAS_GUSSET: "裆部/囊袋",
  SUITABLE_FOR: "适用场景",
};

// 实体类型只影响展示颜色/短标签，不参与任何业务判断。
// 使用完整 Tailwind 类名字符串，避免动态拼接导致构建时扫不到样式。
const ENTITY_STYLES: Record<string, { short: string; mark: string; chip: string }> = {
  Product: {
    short: "品类",
    mark: "border-[#b9dcd2] bg-[#e6f3ee] text-[#0c4d43]",
    chip: "bg-[#e6f3ee] text-[#0c4d43]",
  },
  Craft: {
    short: "工艺",
    mark: "border-[#edd7ad] bg-[#fbf1dd] text-[#8a5a10]",
    chip: "bg-[#fbf1dd] text-[#8a5a10]",
  },
  Cup: {
    short: "杯型",
    mark: "border-[#f0c9d3] bg-[#fbe9ee] text-[#8f2f4b]",
    chip: "bg-[#fbe9ee] text-[#8f2f4b]",
  },
  Fabric: {
    short: "面料",
    mark: "border-[#c8d7f0] bg-[#eaf0fb] text-[#2e4f8a]",
    chip: "bg-[#eaf0fb] text-[#2e4f8a]",
  },
  Feature: {
    short: "卖点",
    mark: "border-[#d9c8ec] bg-[#f2ebfa] text-[#5d3a84]",
    chip: "bg-[#f2ebfa] text-[#5d3a84]",
  },
  Scenario: {
    short: "场景",
    mark: "border-[#bfe0e5] bg-[#e6f5f7] text-[#1f6068]",
    chip: "bg-[#e6f5f7] text-[#1f6068]",
  },
  Fit: {
    short: "版型",
    mark: "border-[#f0cbb3] bg-[#fbece0] text-[#8a4a1c]",
    chip: "bg-[#fbece0] text-[#8a4a1c]",
  },
  Gusset: {
    short: "裆部",
    mark: "border-[#e7c7d5] bg-[#f8e9f0] text-[#7e3b5c]",
    chip: "bg-[#f8e9f0] text-[#7e3b5c]",
  },
};

const FALLBACK_ENTITY_STYLE = {
  short: "实体",
  mark: "border-[#d9e2e0] bg-[#f4f7f6] text-[#1f2a2a]",
  chip: "bg-[#f4f7f6] text-[#1f2a2a]",
};

function fmt4(value: number): string {
  return value.toFixed(4);
}

function pct(value: number, digits = 2): string {
  return `${(value * 100).toFixed(digits)}%`;
}

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024 * 1024) {
    return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GiB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

function MetricCard({
  label,
  value,
  note,
  tag,
  tone = "green",
}: {
  label: string;
  value: string;
  note: string;
  tag: string;
  tone?: "green" | "amber" | "dark";
}) {
  const color =
    tone === "amber"
      ? "text-[#9a6512]"
      : tone === "dark"
        ? "text-[#0e1b21]"
        : "text-[#0f6b5c]";
  const tagClass =
    tone === "amber"
      ? "bg-[#fdf1de] text-[#9a6512]"
      : tone === "dark"
        ? "bg-[#eef2f1] text-[#4b5b5b]"
        : "bg-[#eaf4f0] text-[#0f6b5c]";
  return (
    <div className="min-w-0 rounded-2xl border border-[#e1e9e6] bg-white p-4 sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[11px] font-semibold tracking-wide text-[#5b6b6b]">{label}</p>
        <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${tagClass}`}>
          {tag}
        </span>
      </div>
      <p className={`mt-2 text-2xl font-bold tracking-tight tabular-nums ${color}`}>{value}</p>
      <p className="mt-1 text-[11px] leading-5 text-[#5b6b6b]">{note}</p>
    </div>
  );
}

function Fact({
  label,
  value,
  note,
}: {
  label: string;
  value: ReactNode;
  note?: string;
}) {
  return (
    <div className="min-w-0 rounded-xl border border-[#eef3f1] bg-[#f7faf9] px-3 py-2.5">
      <dt className="text-[10px] text-[#8a9a9a]">{label}</dt>
      <dd className="mt-1 break-words text-xs font-semibold leading-5 text-[#1f2a2a]">
        {value}
      </dd>
      {note ? <dd className="mt-0.5 break-words text-[10px] leading-4 text-[#8a9a9a]">{note}</dd> : null}
    </div>
  );
}

function TypeBreakdown({ title, rows }: { title: string; rows: TypeMetric[] }) {
  return (
    <div className="mt-4 first:mt-0">
      <h4 className="text-[11px] font-semibold text-[#5b6b6b]">{title}</h4>
      <div className="mt-2 space-y-2.5">
        {rows.map((row) => {
          const width = Math.max(0, Math.min(1, row.f1)) * 100;
          const barColor = row.f1 >= 0.99 ? "bg-[#0f6b5c]" : row.f1 >= 0.97 ? "bg-[#c8912f]" : "bg-[#b3412f]";
          return (
            <div className="min-w-0" key={row.type}>
              <div className="flex items-center justify-between gap-2">
                <span className="min-w-0 break-words text-xs text-[#1f2a2a]">
                  {row.label}
                  <span className="ml-1.5 font-mono text-[10px] text-[#8a9a9a]">{row.type}</span>
                </span>
                <span className="shrink-0 text-xs font-semibold tabular-nums">{fmt4(row.f1)}</span>
              </div>
              <div className="mt-1 flex items-center gap-2">
                <div className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-[#eef3f1]">
                  <div
                    className={`h-full rounded-full ${barColor}`}
                    style={{ width: `${width}%` }}
                  />
                </div>
                <span className="shrink-0 text-[10px] tabular-nums text-[#5b6b6b]">
                  P {row.precision.toFixed(3)} · R {row.recall.toFixed(3)}
                </span>
              </div>
              <p className="mt-0.5 text-[10px] text-[#8a9a9a]">
                命中 {row.correct} / 真值 {row.gold} / 预测 {row.predicted}
              </p>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function SplitPanel({
  title,
  subtitle,
  split,
  badge,
}: {
  title: string;
  subtitle: string;
  split: SplitMetrics;
  badge: string;
}) {
  return (
    <section className="min-w-0 rounded-2xl border border-[#e1e9e6] bg-white p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold">{title}</h3>
          <p className="mt-1 text-[11px] leading-5 text-[#5b6b6b]">{subtitle}</p>
        </div>
        <span className="shrink-0 rounded-full bg-[#eaf4f0] px-2 py-1 text-[10px] font-semibold text-[#0f6b5c]">
          {badge}
        </span>
      </div>
      <div className="mt-4 grid gap-5 sm:grid-cols-2 lg:grid-cols-1 xl:grid-cols-2">
        <TypeBreakdown title="实体类型（8 类）" rows={split.entityPerType} />
        <TypeBreakdown title="关系类型（7 类 · pipeline）" rows={split.relationPerType} />
      </div>
    </section>
  );
}

/**
 * 用预测实体切分原文并高亮。先按 start 排序，跳过重叠区间，
 * 防止模型输出交叉实体时把 React 子节点切乱。
 */
function HighlightedText({ text, entities }: { text: string; entities: Entity[] }) {
  const ordered = [...entities].sort((a, b) => a.start - b.start || b.end - a.end);
  const pieces: ReactNode[] = [];
  let cursor = 0;
  for (const entity of ordered) {
    const start = Math.max(0, Math.min(text.length, entity.start));
    const end = Math.max(start, Math.min(text.length, entity.end));
    if (start < cursor) continue;
    if (start > cursor) {
      pieces.push(<span key={`text-${cursor}`}>{text.slice(cursor, start)}</span>);
    }
    const style = ENTITY_STYLES[entity.type] ?? FALLBACK_ENTITY_STYLE;
    pieces.push(
      <mark
        className={`mx-0.5 inline rounded-md border px-1 py-0.5 text-[0.95em] font-medium leading-6 ${style.mark} ${
          entity.matched ? "" : "ring-2 ring-[#b3412f]/40"
        }`}
        key={`entity-${entity.start}-${entity.end}-${entity.type}`}
        title={
          entity.matched
            ? `${entity.text} · ${entity.type}（匹配真值）`
            : `${entity.text} · ${entity.type}（误检：真值中不存在）`
        }
      >
        {entity.text}
        <span className="ml-1 align-super text-[9px] font-semibold opacity-80">{style.short}</span>
      </mark>,
    );
    cursor = end;
  }
  if (cursor < text.length) {
    pieces.push(<span key={`text-${cursor}`}>{text.slice(cursor)}</span>);
  }
  return <p className="break-words">{pieces}</p>;
}

function RelationList({
  title,
  rows,
  tone,
}: {
  title: string;
  rows: Relation[];
  tone: "gold" | "pred";
}) {
  return (
    <div className="min-w-0">
      <div className="flex items-center justify-between gap-2">
        <h4 className="text-xs font-semibold text-[#1f2a2a]">{title}</h4>
        <span className="text-[10px] text-[#8a9a9a]">{rows.length} 条</span>
      </div>
      <div className="mt-2 space-y-1.5">
        {rows.length === 0 ? (
          <p className="rounded-lg border border-dashed border-[#d9e2e0] px-3 py-2 text-[11px] text-[#8a9a9a]">
            无关系（负例）
          </p>
        ) : null}
        {rows.map((row, index) => (
          <div
            className={`flex min-w-0 gap-2 rounded-lg border px-2.5 py-2 ${
              row.matched
                ? "border-[#d7e8e2] bg-[#f4faf8]"
                : "border-[#f1c4ba] bg-[#fdf3f1]"
            }`}
            key={`${tone}-${row.head.start}-${row.tail.start}-${row.relation}-${index}`}
          >
            <span
              aria-label={row.matched ? "匹配" : "不匹配"}
              className={`shrink-0 text-xs font-bold ${row.matched ? "text-[#0f6b5c]" : "text-[#b3412f]"}`}
            >
              {row.matched ? "✓" : "✗"}
            </span>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-x-1 gap-y-0.5 text-xs leading-5">
                <span className="break-words font-medium">{row.head.text}</span>
                <span className="text-[#8a9a9a]">—</span>
                <span className="rounded-full bg-white px-1.5 py-0.5 text-[10px] font-medium text-[#5b6b6b]">
                  {RELATION_LABELS[row.relation] ?? row.relation}
                </span>
                <span className="text-[#8a9a9a]">→</span>
                <span className="break-words font-medium">{row.tail.text}</span>
                {row.negated ? (
                  <span className="rounded-full bg-[#fbeae6] px-1.5 py-0.5 text-[10px] font-medium text-[#9a2f1f]">
                    否定 negated
                  </span>
                ) : null}
              </div>
              <p className="mt-0.5 break-all font-mono text-[10px] text-[#8a9a9a]">
                {row.relation}
                {row.negated ? " · negated=true" : ""}
              </p>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function SampleCard({ sample }: { sample: Sample }) {
  const allCorrect = sample.entityCorrect && sample.relationCorrect;
  const extraEntities = sample.predEntities.filter((entity) => !entity.matched);
  const missingEntities = sample.goldEntities.filter((entity) => !entity.matched);
  return (
    <article
      className={`min-w-0 rounded-2xl border bg-white p-4 sm:p-5 ${
        allCorrect ? "border-[#d7e8e2]" : "border-[#f1c4ba]"
      }`}
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="rounded-full bg-[#eaf4f0] px-2 py-0.5 text-[10px] font-semibold text-[#0f6b5c]">
              样例 {sample.index}
            </span>
            <code className="break-all text-[11px] text-[#5b6b6b]">{sample.id}</code>
          </div>
          <p className="mt-1.5 break-words text-xs leading-5 text-[#5b6b6b]">{sample.note}</p>
        </div>
        <span
          className={`shrink-0 rounded-full px-2.5 py-1 text-[10px] font-semibold ${
            allCorrect
              ? "bg-[#eaf4f0] text-[#0f6b5c]"
              : "bg-[#fbeae6] text-[#9a2f1f]"
          }`}
        >
          {allCorrect ? "实体 / 关系全对" : "有错误"}
        </span>
      </header>

      <div className="mt-3 rounded-xl bg-[#f7faf9] p-3 text-sm leading-8 text-[#1f2a2a] sm:p-4">
        <p className="mb-1.5 text-[10px] text-[#8a9a9a]">原文（模型预测实体高亮；红色描边表示误检）</p>
        <HighlightedText entities={sample.predEntities} text={sample.text} />
      </div>

      <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] leading-5">
        <span className={sample.entityCorrect ? "text-[#0f6b5c]" : "text-[#9a2f1f]"}>
          实体 {sample.entityCorrect ? "✓" : "✗"}：真值 {sample.goldEntities.length} · 预测{" "}
          {sample.predEntities.length} · 多检 {sample.entityExtra} · 漏检 {sample.entityMissing}
        </span>
        <span className={sample.relationCorrect ? "text-[#0f6b5c]" : "text-[#9a2f1f]"}>
          关系 {sample.relationCorrect ? "✓" : "✗"}：真值 {sample.goldRelations.length} · 预测{" "}
          {sample.predRelations.length} · 多检 {sample.relationExtra} · 漏检 {sample.relationMissing}
        </span>
      </div>
      {extraEntities.length > 0 || missingEntities.length > 0 ? (
        <p className="mt-1 break-words text-[11px] leading-5 text-[#9a2f1f]">
          {extraEntities.length > 0 ? (
            <>
              误检实体：
              {extraEntities.map((entity) => `${entity.text}（${entity.type}）`).join("、")}
            </>
          ) : null}
          {extraEntities.length > 0 && missingEntities.length > 0 ? "；" : ""}
          {missingEntities.length > 0 ? (
            <>
              漏检实体：
              {missingEntities.map((entity) => `${entity.text}（${entity.type}）`).join("、")}
            </>
          ) : null}
        </p>
      ) : null}

      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <RelationList rows={sample.goldRelations} title="真实三元组" tone="gold" />
        <RelationList rows={sample.predRelations} title="预测三元组" tone="pred" />
      </div>
    </article>
  );
}

export default function KgModelLabPage() {
  const router = useRouter();
  const { user, loading: authLoading } = useAuth();
  const allowed = Boolean(user && user.role !== "user");

  useEffect(() => {
    if (authLoading) return;
    if (!user) {
      router.replace("/login?next=/lab/kg-model");
      return;
    }
    if (user.role === "user") {
      router.replace("/my");
    }
  }, [authLoading, user, router]);

  // 与 /eval 一样：先确认登录/角色，再渲染内容，避免普通用户闪看到实验数字。
  if (authLoading || !allowed) {
    return (
      <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-4 py-16 text-sm text-[#5b6b6b] sm:px-6">
          {authLoading ? "正在确认登录状态…" : "正在跳转…"}
        </div>
      </main>
    );
  }

  const { model, dataset, metrics, errorStats, samples } = data;
  const { real, augmented, synthetic } = dataset.sourceComposition;
  const totalSource = real + augmented + synthetic;
  const testSplit = dataset.splits.find((item) => item.split === "test");

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-4 py-7 sm:px-6 sm:py-10">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-[10px] font-semibold tracking-[0.16em] text-[#0f6b5c]">
              KNOWLEDGE GRAPH · OFFLINE EXPERIMENT
            </p>
            <h1 className="mt-1 text-xl font-semibold tracking-tight sm:text-2xl">
              KG 自训模型（离线实验）
            </h1>
            <p className="mt-1 max-w-2xl break-words text-xs leading-5 text-[#5b6b6b]">
              中文 BERT 实体识别 + 关系分类的离线可行性验证。页面只展示静态快照，
              不接六步流程、生产 API，也不调用模型。
            </p>
          </div>
          <Link
            className="shrink-0 rounded-lg border border-[#d9e2e0] bg-white px-3 py-2 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
            href="/eval"
          >
            ← 返回评测看板
          </Link>
        </div>

        <div className="mt-3 flex flex-wrap gap-1.5 text-[10px] font-semibold">
          <span className="rounded-full bg-[#fdf1de] px-2.5 py-1 text-[#9a6512]">离线实验</span>
          <span className="rounded-full bg-[#fdf1de] px-2.5 py-1 text-[#9a6512]">未接生产</span>
          <span className="rounded-full bg-[#fdf1de] px-2.5 py-1 text-[#9a6512]">150 条小数据</span>
          <span className="rounded-full bg-[#fbeae6] px-2.5 py-1 text-[#9a2f1f]">不代表生产指标</span>
          <span className="rounded-full bg-[#eaf4f0] px-2.5 py-1 text-[#0f6b5c]">
            静态 JSON · 构建不加载模型
          </span>
        </div>

        <div className="mt-4 rounded-2xl border border-[#efd3a3] bg-[#fdf1de] p-4 text-xs leading-6 text-[#8a5a10] sm:p-5">
          <p className="font-semibold text-[#7a4f0c]">
            读这页之前先看：这是离线实验，数字不代表生产效果
          </p>
          <ul className="mt-2 grid gap-x-6 gap-y-1 sm:grid-cols-2">
            <li>· 未接入六步流程、生产 API 或 build_triples 产线</li>
            <li>
              · 仅 {dataset.total} 条小样本：real {real} / augmented {augmented} / synthetic {synthetic}
              （合成 {pct(synthetic / totalSource)}）
            </li>
            <li>
              · test {testSplit?.samples ?? metrics.test.samples} 条已冻结，不用于训练或选模
            </li>
            <li>· 0.99 级分数来自模板化合成句，不能当作线上准确率承诺</li>
          </ul>
          <p className="mt-2 break-words text-[11px] text-[#8a5a10]">{data.meta.notice}</p>
        </div>

        <section className="mt-5 grid min-w-0 gap-4 lg:grid-cols-[1.2fr_0.8fr]">
          <div className="min-w-0 rounded-2xl border border-[#e1e9e6] bg-white p-4 sm:p-5">
            <h2 className="text-sm font-semibold">模型卡</h2>
            <p className="mt-1 text-[11px] leading-5 text-[#5b6b6b]">
              实体与关系是两个独立模型；指标来自 t123 本机训练的这一批产物。
            </p>
            <dl className="mt-4 grid gap-2.5 sm:grid-cols-2">
              <Fact label="底座模型" value={model.backbone} note="HuggingFace 本地缓存；非生产服务" />
              <Fact
                label="训练日期（完成时间）"
                value={model.finishedAt}
                note="本机时间；同批生成 metrics 与 predictions"
              />
              <Fact
                label="实体模型参数量"
                value={`${model.parameters.entity.toLocaleString("en-US")}`}
                note="由 ner/model.safetensors 头统计（199 个张量）"
              />
              <Fact
                label="关系模型参数量"
                value={`${model.parameters.relation.toLocaleString("en-US")}`}
                note="由 relation/model.safetensors 头统计（201 个张量）"
              />
              <Fact
                label="训练耗时"
                value={`${model.trainSeconds.toFixed(2)} 秒（约 ${(model.trainSeconds / 60).toFixed(1)} 分钟）`}
                note="含最终 test 推理"
              />
              <Fact label="训练设备 / 种子" value={`${model.device} · seed ${model.randomSeed}`} />
              <Fact
                label="最佳 epoch（按 dev micro F1）"
                value={`NER ${model.nerBestEpoch}/${model.nerEpochs} · 关系 ${model.relationBestEpoch}/${model.relationEpochs}`}
              />
              <Fact
                label="超参数"
                value={`lr ${model.learnRate} · batch ${model.batchSize} · max_len ${model.maxLength}`}
                note={`weight_decay ${model.weightDecay} · ${model.entityTask} / ${model.relationTask}`}
              />
            </dl>
          </div>

          <div className="min-w-0 space-y-4">
            <div className="min-w-0 rounded-2xl border border-[#e1e9e6] bg-white p-4 sm:p-5">
              <h2 className="text-sm font-semibold">数据切分与来源</h2>
              <div className="mt-3 grid grid-cols-3 gap-2">
                {dataset.splits.map((item) => (
                  <div className="rounded-xl bg-[#f7faf9] px-2 py-2.5 text-center" key={item.split}>
                    <p className="text-[10px] uppercase tracking-wide text-[#8a9a9a]">{item.split}</p>
                    <p className="mt-1 text-lg font-bold tabular-nums text-[#0f6b5c]">{item.samples}</p>
                    <p className="text-[10px] text-[#5b6b6b]">{item.products} 个商品</p>
                  </div>
                ))}
              </div>
              <p className="mt-2 break-words text-[11px] leading-5 text-[#5b6b6b]">
                {dataset.splitStrategy}。test 来源：real {testSplit?.real ?? 0} / augmented{" "}
                {testSplit?.augmented ?? 0} / synthetic {testSplit?.synthetic ?? 0}；全量来源 real {pct(real / totalSource)} / augmented{" "}
                {pct(augmented / totalSource)} / synthetic {pct(synthetic / totalSource)}。
              </p>
            </div>

            <div className="min-w-0 rounded-2xl border border-[#e1e9e6] bg-white p-4 sm:p-5">
              <h2 className="text-sm font-semibold">权重路径与大小</h2>
              <div className="mt-3 space-y-2.5">
                {model.weights.map((weight) => (
                  <div className="min-w-0 rounded-xl border border-[#eef3f1] bg-[#f7faf9] px-3 py-2.5" key={weight.path}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs font-semibold">{weight.name}</span>
                      <span className="text-[10px] tabular-nums text-[#5b6b6b]">
                        {formatBytes(weight.bytes)} · {weight.bytes.toLocaleString("en-US")} B
                      </span>
                    </div>
                    <p className="mt-1 break-all font-mono text-[10px] leading-4 text-[#5b6b6b]">
                      {weight.path}
                    </p>
                    <p className="mt-1 break-all font-mono text-[10px] leading-4 text-[#8a9a9a]">
                      sha256 {weight.sha256.slice(0, 12)}…{weight.sha256.slice(-8)}
                    </p>
                  </div>
                ))}
              </div>
              <p className="mt-2 text-[10px] leading-4 text-[#8a9a9a]">
                <span className="break-all font-mono">{model.weightsDir}</span>；权重不进 Git，页面只读静态 JSON。
              </p>
            </div>
          </div>
        </section>

        <section className="mt-5">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold">评测指标</h2>
              <p className="mt-1 break-words text-xs leading-5 text-[#5b6b6b]">
                dev 用于选最佳 epoch，test 只评估一次；关系指标是 pipeline（实体和关系都用预测）。
              </p>
            </div>
            <span className="rounded-full bg-[#f4f7f6] px-2.5 py-1 text-[10px] text-[#5b6b6b]">
              test {metrics.test.samples} 条 · dev {metrics.dev.samples} 条
            </span>
          </div>
          <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard
              label="test 实体 micro F1"
              tag="TEST"
              tone="green"
              value={fmt4(metrics.test.entity.f1)}
              note={`P ${fmt4(metrics.test.entity.precision)} · R ${fmt4(metrics.test.entity.recall)} · 命中 ${metrics.test.entity.correct}/${metrics.test.entity.gold}`}
            />
            <MetricCard
              label="test 关系 micro F1"
              tag="TEST · pipeline"
              tone="green"
              value={fmt4(metrics.test.relation.f1)}
              note={`P ${fmt4(metrics.test.relation.precision)} · R ${fmt4(metrics.test.relation.recall)} · 命中 ${metrics.test.relation.correct}/${metrics.test.relation.gold}`}
            />
            <MetricCard
              label="dev 实体 micro F1"
              tag="DEV · 选模"
              tone="amber"
              value={fmt4(metrics.dev.entity.f1)}
              note={`P ${fmt4(metrics.dev.entity.precision)} · R ${fmt4(metrics.dev.entity.recall)} · 用于选 NER epoch`}
            />
            <MetricCard
              label="dev 关系 micro F1"
              tag="DEV · 选模"
              tone="amber"
              value={fmt4(metrics.dev.relation.f1)}
              note={`P ${fmt4(metrics.dev.relation.precision)} · R ${fmt4(metrics.dev.relation.recall)} · 用于选关系 epoch`}
            />
          </div>
          <div className="mt-3 grid gap-3 lg:grid-cols-2">
            <div className="min-w-0 rounded-2xl border border-[#e1e9e6] bg-white p-4 text-[11px] leading-5 text-[#5b6b6b]">
              <h3 className="text-xs font-semibold text-[#1f2a2a]">读指标时要注意口径</h3>
              <ul className="mt-2 space-y-1.5">
                <li>· test 实体：{metrics.test.entity.correct} / 预测 {metrics.test.entity.predicted} / 真值 {metrics.test.entity.gold}，按 span+type 精确匹配；</li>
                <li>
                  · test 关系：{metrics.test.relation.correct} / 预测 {metrics.test.relation.predicted} / 真值 {metrics.test.relation.gold}，用的是预测实体（pipeline），
                  不是 oracle；
                </li>
                <li>
                  · 关系 oracle-entity 诊断：{fmt4(metrics.test.relationOracle?.f1 ?? 0)}（{metrics.test.relationOracle?.correct ?? 0}/{metrics.test.relationOracle?.gold ?? 0}），
                  仅用于定位实体误差与关系误差；
                </li>
                <li>· 关系匹配不单独评估 negated；否定标记只在样例的真值里展示。</li>
              </ul>
            </div>
            <div className="min-w-0 rounded-2xl border border-[#e1e9e6] bg-white p-4 text-[11px] leading-5 text-[#5b6b6b]">
              <h3 className="text-xs font-semibold text-[#1f2a1a]">选模与测试集隔离</h3>
              <p className="mt-2 break-words">{metrics.selectionNote}</p>
              <p className="mt-2 break-words">
                本页从 predictions_test.jsonl 取样例展示；该文件只用于展示/评估，不参与训练或选模。负例比例{" "}
                {pct(dataset.negativesRatio, 1)}（{dataset.negativesRatio * 100}%）。
              </p>
            </div>
          </div>

          <div className="mt-3 grid gap-4 lg:grid-cols-2">
            <SplitPanel
              badge="筛选依据"
              split={metrics.dev}
              subtitle={`dev · ${metrics.dev.samples} 条样本；实体 ${fmt4(metrics.dev.entity.f1)} / 关系 ${fmt4(metrics.dev.relation.f1)}`}
              title="dev 按类型 breakdown"
            />
            <SplitPanel
              badge="最终评估"
              split={metrics.test}
              subtitle={`test · ${metrics.test.samples} 条样本；实体 ${fmt4(metrics.test.entity.f1)} / 关系 ${fmt4(metrics.test.relation.f1)}`}
              title="test 按类型 breakdown"
            />
          </div>
        </section>

        <section className="mt-6">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold">3 条 test 样例：真值 vs 预测</h2>
              <p className="mt-1 break-words text-xs leading-5 text-[#5b6b6b]">{data.sampleCuration}</p>
            </div>
            <span className="rounded-full bg-[#fbeae6] px-2.5 py-1 text-[10px] font-semibold text-[#9a2f1f]">
              {errorStats.testRows} 条 test 中：实体错 {errorStats.entityErrorRows} 条 · 关系错 {errorStats.relationErrorRows} 条
            </span>
          </div>
          <p className="mt-2 break-words rounded-xl border border-[#e1e9e6] bg-white px-3 py-2 text-[11px] leading-5 text-[#5b6b6b]">
            匹配口径：实体按 <code>span + type</code>；关系按 <code>head/tail span+type + relation</code>（与 t123 指标一致，negated 不参与匹配）。红色描边/红框/✗ = 与真值不一致。
          </p>
          <div className="mt-4 space-y-4">
            {samples.map((sample) => (
              <SampleCard key={sample.id} sample={sample} />
            ))}
          </div>
        </section>

        <section className="mt-6">
          <div className="flex flex-wrap items-end justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold">错误分析</h2>
              <p className="mt-1 break-words text-xs leading-5 text-[#5b6b6b]">
                从 test 的 {errorStats.testRows} 条预测里归纳 4 类问题；每类都给真实样本与可执行建议。
              </p>
            </div>
            <span className="rounded-full bg-[#fdf1de] px-2.5 py-1 text-[10px] text-[#9a6512]">
              错误归因是启发式人工整理
            </span>
          </div>
          <div className="mt-4 grid gap-3 lg:grid-cols-2">
            {data.errorCategories.map((category) => (
              <article
                className="min-w-0 rounded-2xl border border-[#e1e9e6] bg-white p-4 sm:p-5"
                key={category.id}
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <h3 className="min-w-0 break-words text-sm font-semibold">{category.title}</h3>
                  <span className="shrink-0 rounded-full bg-[#fbeae6] px-2 py-0.5 text-[10px] font-semibold text-[#9a2f1f]">
                    {category.kind} · {category.count}
                  </span>
                </div>
                <ul className="mt-3 space-y-1.5">
                  {category.examples.map((example, index) => (
                    <li
                      className="break-words rounded-lg bg-[#f7faf9] px-2.5 py-2 text-[11px] leading-5 text-[#3d4a4a]"
                      key={`${category.id}-${example.sampleId}-${index}`}
                    >
                      <code className="mr-1.5 text-[10px] text-[#0f6b5c]">{example.sampleId}</code>
                      {example.text}
                    </li>
                  ))}
                </ul>
                <p className="mt-3 break-words text-[11px] leading-5 text-[#5b6b6b]">
                  <span className="font-semibold text-[#1f2a2a]">原因：</span>
                  {category.cause}
                </p>
                <p className="mt-1.5 break-words text-[11px] leading-5 text-[#5b6b6b]">
                  <span className="font-semibold text-[#1f2a2a]">建议：</span>
                  {category.suggestion}
                </p>
              </article>
            ))}
          </div>
        </section>

        <section className="mt-6 rounded-2xl border border-[#e1e9e6] bg-white p-4 sm:p-5">
          <h2 className="text-sm font-semibold">边界与诚实声明</h2>
          <ul className="mt-3 grid gap-2 text-xs leading-6 text-[#5b6b6b] sm:grid-cols-2">
            {data.limitations.map((item) => (
              <li className="flex min-w-0 gap-2" key={item}>
                <span className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-[#c8912f]" />
                <span className="min-w-0 break-words">{item}</span>
              </li>
            ))}
          </ul>
        </section>

        <footer className="mt-5 flex flex-wrap items-start justify-between gap-2 text-[10px] leading-5 text-[#8a9a9a]">
          <span className="min-w-0 break-all">
            静态数据：{data.sourceFiles.metrics} + {data.sourceFiles.predictions}（30 行）；由{" "}
            <code>apps/web/scripts/export-kg-model-data.py</code> 生成，页面/构建不调用模型。
          </span>
          <span className="shrink-0">{data.meta.experiment} · {data.meta.finishedAt}</span>
        </footer>
      </div>
    </main>
  );
}
