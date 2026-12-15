"use client";

/**
 * 向导第 1 步（识别）与第 2 步（确认属性）的共用视图
 *
 * 位置：products/[id]/page.tsx 在 step 1/2 时渲染；同一个组件通过 phase 切换布局。
 * 输入：phase（1=看识别结果，2=逐项确认/修改）、onAdvance(3)（确认后进第 3 步）、onRefresh（刷新父页面流程）。
 * 输出：把用户修改/确认后的属性写回后端；对外暴露 ref.confirm() 供父页面“下一步”按钮调用。
 * 依赖：lib/api 的 getProduct / recognizeProduct / updateProductAttribute / updateSizeChart / confirmProductAttributes / getAnnotationFields。
 * 阅读顺序：工具函数（类型守卫/尺码表兜底/置信度颜色）→ AttributeCard → SizeChartCard → 主视图状态与 effect → 两个 phase 的布局。
 *
 * 关键设计：
 * - 第 1 步只展示，第 2 步才允许编辑；两处共用同一份 product.attributes，避免“看到的结果”和“确认的结果”不一致。
 * - 低置信度（<80%）字段不算“已确认”，这是后端门禁的一部分，前端只做提示。
 * - 确认动作有两条路径：逐项确认（updateProductAttribute confirm）与全部确认（confirmProductAttributes）。
 */

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, forwardRef, useEffect, useImperativeHandle, useState } from "react";

import { ProductNav } from "@/components/product-nav";
import { AutoEvidenceCard } from "@/components/product-steps/auto-evidence-card";
import { SellerProfileCard } from "@/components/product-steps/seller-profile-card";
import {
  API_BASE,
  ATTRIBUTE_LABELS,
  confirmProductAttributes,
  getAnnotationFields,
  getProduct,
  recognizeProduct,
  resolveAttributeFields,
  updateProductAttribute,
  updateSizeChart,
  type AnnotationField,
  type AttributeValue,
  type AttributeField,
  type GarmentType,
  type Product,
  type Recognition,
  type SizeChartRow,
} from "@/lib/api";

// 注意：这里不再写死 8 个字段。文胸、女裤、男裤的字段集合不同，
// 字段列表统一从 resolveAttributeFields(product.garment_type, 后端字段) 派生。

// 类型守卫：Product.attributes 既可能是 Recognition（含 items），也可能是旧格式。
// 用 `"items" in value` 区分，而不是强转 —— 旧数据没有 items 时页面要能安全降级。
function isRecognition(
  value: Product["attributes"],
): value is Recognition {
  return Boolean(value && "items" in value);
}

// 尺码表兜底值：识别不会猜尺码，后端没填时页面给一份可编辑的常见区间，
// 同时明确提示“请按工厂实际数据填写”，避免默认值被误当成真实商品事实。
// 默认值按品类分开：文胸量下/上胸围，女裤/男裤量腰围/臀围，不能混用。
const DEFAULT_SIZE_CHARTS: Record<GarmentType, SizeChartRow[]> = {
  bra: [
    { size: "S", underbust: "68–72", bust: "78–82" },
    { size: "M", underbust: "73–77", bust: "83–87" },
    { size: "L", underbust: "78–82", bust: "88–92" },
    { size: "XL", underbust: "83–88", bust: "93–98" },
  ],
  women_panty: [
    { size: "S", waist: "62–66", hip: "86–90" },
    { size: "M", waist: "67–71", hip: "91–95" },
    { size: "L", waist: "72–77", hip: "96–101" },
    { size: "XL", waist: "78–84", hip: "102–108" },
  ],
  men_panty: [
    { size: "S", waist: "70–74", hip: "88–92" },
    { size: "M", waist: "75–79", hip: "93–97" },
    { size: "L", waist: "80–86", hip: "98–104" },
    { size: "XL", waist: "87–94", hip: "105–112" },
  ],
};

/** 尺码表按品类取列定义：key 是 SizeChartRow 的字段，label/placeholder 用于表头与输入框。 */
const SIZE_COLUMNS: Record<
  GarmentType,
  { key: "underbust" | "bust" | "waist" | "hip"; label: string; placeholder: string }[]
> = {
  bra: [
    { key: "underbust", label: "下胸围（cm）", placeholder: "68–72" },
    { key: "bust", label: "上胸围（cm）", placeholder: "78–82" },
  ],
  women_panty: [
    { key: "waist", label: "腰围（cm）", placeholder: "62–66" },
    { key: "hip", label: "臀围（cm）", placeholder: "86–90" },
  ],
  men_panty: [
    { key: "waist", label: "腰围（cm）", placeholder: "70–74" },
    { key: "hip", label: "臀围（cm）", placeholder: "88–92" },
  ],
};

// 容错解析：后端 size_chart 可能是任意 JSON。
// 按品类逐行校验“尺码 + 该品类两列”都存在才保留，否则整表回退到该品类的默认值。
// 注意：老文胸数据里没有 waist/hip，女裤/男裤数据里没有 underbust/bust，
// 所以不能对四个列做统一校验，否则会把正常数据整表丢掉。
function readSizeChart(product: Product): SizeChartRow[] {
  const garmentType: GarmentType = product.garment_type ?? "bra";
  const defaults = DEFAULT_SIZE_CHARTS[garmentType];
  const columns = SIZE_COLUMNS[garmentType].map((column) => column.key);
  const raw = (product.attributes as { size_chart?: unknown }).size_chart;
  if (!Array.isArray(raw)) return defaults;
  const rows = raw.flatMap((row) => {
    if (!row || typeof row !== "object") return [];
    const item = row as Record<string, unknown>;
    const size = String(item.size ?? "").trim();
    const values = columns.map((key) => String(item[key] ?? "").trim());
    if (!size || values.some((value) => !value)) return [];
    return [
      {
        size,
        ...Object.fromEntries(columns.map((key, index) => [key, values[index]])),
      } as SizeChartRow,
    ];
  });
  return rows.length ? rows : defaults;
}

// 判断商品是否已经持久化过一份“合法”的尺码表。
// 只检查数组存在且每行都有当前品类需要的两列；真正的业务校验仍交给后端 PATCH。
// 为什么需要：第 2 步看到的默认表只是前端兜底，没落库时内容生成会回落到后端的默认表，
// 造成“第 2 步 67–71，长图却是 66–70”的商品事实错误。
function hasPersistedSizeChart(product: Product): boolean {
  const garmentType: GarmentType = product.garment_type ?? "bra";
  const columns = SIZE_COLUMNS[garmentType].map((column) => column.key);
  const raw = (product.attributes as { size_chart?: unknown }).size_chart;
  if (!Array.isArray(raw) || raw.length === 0) return false;
  return raw.every((row) => {
    if (!row || typeof row !== "object") return false;
    const item = row as Record<string, unknown>;
    return Boolean(String(item.size ?? "").trim()) &&
      columns.every((key) => Boolean(String(item[key] ?? "").trim()));
  });
}

// 置信度分三档配色：<80% 橙色（待确认）、80–90% 浅绿、≥90% 深绿。
function confidenceClass(confidence: number) {
  if (confidence < 0.8) return "bg-[#c8912f]";
  if (confidence < 0.9) return "bg-[#7aa99e]";
  return "bg-[#0f6b5c]";
}

// 单个属性卡片：展示值、置信度、依据，并提供“修改/确认无误”。
// value 允许是字符串或数组（卖点），所以统一用 values 数组渲染。
function AttributeCard({
  name,
  item,
  options,
  onSave,
  onConfirm,
}: {
  name: string;
  item: AttributeValue;
  options: string[];
  onSave: (key: string, value: string | string[]) => Promise<void>;
  onConfirm: (key: string) => Promise<void>;
}) {
  const low = item.confidence < 0.8;
  const values = Array.isArray(item.value) ? item.value : [item.value];
  // draft 用“ / ”拼接多值，用户可读；保存时再按分隔符拆回数组。
  // datalist 的候选来自标注字段配置，但允许自由输入（AI 识别不一定命中枚举）。
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(values.join(" / "));
  const [busy, setBusy] = useState(false);

  // 保存草稿：按 / 、 , ， 四种分隔符拆分并 trim。
  // 只有 selling_points 保留多值，其余属性取第一个值 —— 与后端字段类型一致。
  // onSave 抛错时不会执行 setEditing(false)，用户输入不会丢。
  async function save() {
    const parts = draft
      .split(/[\/、,，]/)
      .map((part) => part.trim())
      .filter(Boolean);
    if (!parts.length) return;
    setBusy(true);
    try {
      await onSave(name, name === "selling_points" ? parts : parts[0]);
      setEditing(false);
    } finally {
      setBusy(false);
    }
  }

  // 逐项确认：只把该字段标记为人工确认，不修改 value。
  // 低置信度字段必须走这里（或先修改）才能计入“全部确认”。
  async function confirm() {
    setBusy(true);
    try {
      await onConfirm(name);
    } finally {
      setBusy(false);
    }
  }

  return (
    <article
      className={`rounded-xl border bg-white p-4 ${
        low ? "border-[#efd3a3]" : "border-[#e1e9e6]"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="text-[10px] tracking-wide text-[#5b6b6b]">
            {ATTRIBUTE_LABELS[name] ?? name}
          </div>
          {editing ? (
            <div className="mt-1">
              <input
                autoFocus
                className="w-full rounded-md border border-[#cfe0da] bg-white px-2 py-1.5 text-sm outline-none focus:border-[#0f6b5c]"
                list={`attr-options-${name}`}
                onChange={(event) => setDraft(event.target.value)}
                value={draft}
              />
              <datalist id={`attr-options-${name}`}>
                {options.map((option) => (
                  <option key={option} value={option} />
                ))}
              </datalist>
              <p className="mt-1 text-[10px] text-[#9aa8a5]">
                {name === "selling_points"
                  ? "多个卖点用 / 分隔，例如：不勒 / 透气 / 舒适"
                  : "可直接输入，或从候选中选择"}
              </p>
            </div>
          ) : (
            <div className="mt-1 flex flex-wrap gap-1">
              {values.map((value) => (
                <span
                  className="rounded-md bg-[#f7faf9] px-2 py-0.5 text-sm font-medium text-[#1f2a2a]"
                  key={value}
                >
                  {value}
                </span>
              ))}
            </div>
          )}
        </div>
        <div className="text-right">
          <div
            className={`text-xs font-semibold ${
              low ? "text-[#9a6512]" : "text-[#0f6b5c]"
            }`}
          >
            {Math.round(item.confidence * 100)}%
          </div>
          {low ? (
            <span className="mt-1 inline-block rounded-full border border-[#efd3a3] bg-[#fdf1de] px-2 py-0.5 text-[9px] text-[#9a6512]">
              待确认
            </span>
          ) : null}
        </div>
      </div>
      <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-[#eef2f0]">
        <div
          className={`h-full rounded-full ${confidenceClass(item.confidence)}`}
          style={{ width: `${Math.round(item.confidence * 100)}%` }}
        />
      </div>
      <p className="mt-2 text-[10px] leading-5 text-[#9aa8a5]">
        依据：{item.evidence}
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {editing ? (
          <>
            <button
              className="rounded-md bg-[#0f6b5c] px-2.5 py-1 text-[10px] font-medium text-white disabled:opacity-50"
              disabled={busy}
              onClick={save}
              type="button"
            >
              {busy ? "保存中…" : "保存"}
            </button>
            <button
              className="rounded-md border border-[#d9e2e0] bg-white px-2.5 py-1 text-[10px] text-[#5b6b6b] disabled:opacity-50"
              disabled={busy}
              onClick={() => setEditing(false)}
              type="button"
            >
              取消
            </button>
          </>
        ) : (
          <>
            <button
              className="rounded-md border border-[#d9e2e0] bg-white px-2.5 py-1 text-[10px] text-[#0f6b5c] hover:border-[#0f6b5c]"
              onClick={() => {
                setDraft(values.join(" / "));
                setEditing(true);
              }}
              type="button"
            >
              修改
            </button>
            {low ? (
              <button
                className="rounded-md border border-[#efd3a3] bg-[#fdf1de] px-2.5 py-1 text-[10px] text-[#9a6512] hover:border-[#c8912f] disabled:opacity-50"
                disabled={busy}
                onClick={confirm}
                type="button"
              >
                {busy ? "确认中…" : "确认无误"}
              </button>
            ) : null}
          </>
        )}
      </div>
    </article>
  );
}

// 尺码表编辑器：1–12 行，保存前要求每行“尺码 + 该品类两列”都非空。
// 尺码是商品事实，AI 不参与；这里只做人工录入与校验。
// 文胸列：下胸围/上胸围；女裤/男裤列：腰围/臀围——由 columns 决定，组件本身不判断品类。
function SizeChartCard({
  rows,
  columns,
  onSave,
}: {
  rows: SizeChartRow[];
  columns: { key: "underbust" | "bust" | "waist" | "hip"; label: string; placeholder: string }[];
  onSave: (rows: SizeChartRow[]) => Promise<void>;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<SizeChartRow[]>(rows);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function updateRow(index: number, key: keyof SizeChartRow, value: string) {
    setDraft((current) =>
      current.map((row, i) => (i === index ? { ...row, [key]: value } : row)),
    );
  }

  function addRow() {
    if (draft.length >= 12) return;
    // 新行只带品类对应的列，避免把另一品类的字段（如 bust）写进裤装表。
    setDraft((current) => [
      ...current,
      {
        size: "",
        ...Object.fromEntries(columns.map((column) => [column.key, ""])),
      } as SizeChartRow,
    ]);
  }

  function removeRow(index: number) {
    if (draft.length <= 1) return;
    setDraft((current) => current.filter((_, i) => i !== index));
  }

  // 保存前整体 trim 并校验：任一行缺列就整表拒绝，
  // 避免把半填的行写进 Listing/合规检查。
  // 只提交当前品类需要的列：多余的 key 会被后端按 garment_type 拒绝或忽略。
  async function save() {
    const clean = draft.map((row) => ({
      size: row.size.trim(),
      ...Object.fromEntries(
        columns.map((column) => [column.key, String(row[column.key] ?? "").trim()]),
      ),
    })) as SizeChartRow[];
    if (
      !clean.length ||
      clean.some(
        (row) =>
          !row.size ||
          columns.some((column) => !String(row[column.key] ?? "").trim()),
      )
    ) {
      setError(
        `每一行的尺码、${columns.map((column) => column.label).join("、")}都要填写。`,
      );
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await onSave(clean);
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="mt-5 rounded-2xl border border-[#e1e9e6] bg-white p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold">尺码表</h2>
          <p className="mt-1 text-[10px] text-[#5b6b6b]">
            商品事实，会写进 Listing、合规检查和导出包。识别不会猜尺码，请按工厂实际数据填写；
            点“保存尺码表”或确认属性时会写入后端，刷新后仍保留。
          </p>
        </div>
        {!editing ? (
          <button
            className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
            onClick={() => {
              setDraft(rows);
              setError(null);
              setEditing(true);
            }}
            type="button"
          >
            修改尺码表
          </button>
        ) : null}
      </div>

      {error ? (
        <p className="mt-3 rounded-lg bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
          {error}
        </p>
      ) : null}

      <div className="mt-4 overflow-x-auto">
        <table className="w-full min-w-[520px] border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-[#d9e2e0] bg-[#eef5f2] text-[10px] text-[#5b6b6b]">
              <th className="px-3 py-2 font-medium">尺码</th>
              {columns.map((column) => (
                <th className="px-3 py-2 font-medium" key={column.key}>
                  {column.label}
                </th>
              ))}
              {editing ? <th className="w-12 px-3 py-2" /> : null}
            </tr>
          </thead>
          <tbody>
            {draft.map((row, index) => (
              <tr className="border-b border-[#eef2f0] last:border-0" key={index}>
                <td className="px-3 py-2">
                  {editing ? (
                    <input
                      className="w-16 rounded-md border border-[#d9e2e0] px-2 py-1 text-xs outline-none focus:border-[#0f6b5c]"
                      onChange={(event) => updateRow(index, "size", event.target.value)}
                      placeholder="S"
                      value={row.size}
                    />
                  ) : (
                    <span className="font-semibold">{row.size}</span>
                  )}
                </td>
                {columns.map((column) => (
                  <td className="px-3 py-2" key={column.key}>
                    {editing ? (
                      <input
                        className="w-28 rounded-md border border-[#d9e2e0] px-2 py-1 text-xs outline-none focus:border-[#0f6b5c]"
                        onChange={(event) =>
                          updateRow(index, column.key, event.target.value)
                        }
                        placeholder={column.placeholder}
                        value={row[column.key] ?? ""}
                      />
                    ) : (
                      row[column.key]
                    )}
                  </td>
                ))}
                {editing ? (
                  <td className="px-3 py-2 text-right">
                    <button
                      className="text-[10px] text-[#b25b4b] hover:underline disabled:opacity-40"
                      disabled={draft.length <= 1}
                      onClick={() => removeRow(index)}
                      type="button"
                    >
                      删除
                    </button>
                  </td>
                ) : null}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {editing ? (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
          <button
            className="text-xs font-medium text-[#0f6b5c] hover:underline disabled:opacity-40"
            disabled={draft.length >= 12}
            onClick={addRow}
            type="button"
          >
            + 增加一行
          </button>
          <div className="flex gap-2">
            <button
              className="rounded-lg border border-[#d9e2e0] px-3 py-1.5 text-xs text-[#5b6b6b]"
              onClick={() => {
                setDraft(rows);
                setError(null);
                setEditing(false);
              }}
              type="button"
            >
              取消
            </button>
            <button
              className="rounded-lg bg-[#0f6b5c] px-4 py-1.5 text-xs font-medium text-white disabled:opacity-60"
              disabled={saving}
              onClick={save}
              type="button"
            >
              {saving ? "保存中…" : "保存尺码表"}
            </button>
          </div>
        </div>
      ) : null}
    </section>
  );
}

/**
 * 向导第 1/2 步的 props：同一个组件用 phase 复用两种形态。
 * - phase：1 = 上传/识别结果；2 = 可编辑的属性确认。
 * - onAdvance：第 1 步“下一步”成功后把目标步骤（2 或 3）交给父页面做路由与门禁。
 * - onRefresh：识别/确认成功后让父页面重新拉 workflow，刷新步骤条与门禁。
 */
type StepProps = {
  phase: 1 | 2;
  onAdvance?: (target: number) => void;
  onRefresh?: () => void;
};

/**
 * 通过 ref 暴露给父页面的命令式接口。
 * 父页面底部的“下一步”按钮调用 confirm()，由组件内部先保存属性、再提交确认。
 */
export type RecognizeAttributesHandle = {
  confirm: () => void;
};

// 真正的视图组件：useParams 在客户端组件里可用（页面已包 Suspense）。
const ProductView = forwardRef<RecognizeAttributesHandle, StepProps>(
  function ProductView({ phase, onAdvance, onRefresh }, ref) {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const [product, setProduct] = useState<Product | null>(null);
  const [loading, setLoading] = useState(true);
  const [recognizing, setRecognizing] = useState(false);
  const [recognizeProgress, setRecognizeProgress] = useState(0);
  // loadError 只描述“首次拉取产品失败”（此时没有 product，只能显示错误页）；
  // error 专用于“已有 product 之后的识别/操作失败”，两者不能共用一个状态，
  // 否则识别失败会被当成整页加载失败，把属性编辑区和重试入口一起替换掉（F-04）。
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attributeError, setAttributeError] = useState<string | null>(null);
  const [sizeChartError, setSizeChartError] = useState<string | null>(null);
  const [fields, setFields] = useState<AnnotationField[]>([]);
  const [confirming, setConfirming] = useState(false);
  // t95：重新识别后旧 visual_analysis 可能还在本地 product 中（后端只排队后台重算），
  // 用独立标记让自动证据卡先隐藏旧结果，等用户/后台重跑成功后再恢复显示。
  const [evidenceInvalidated, setEvidenceInvalidated] = useState(false);

  useEffect(() => {
    let cancelled = false;

    // 首次加载只拉产品本身；识别结果就在 product.attributes 里。
    // cancelled 标志避免快速切换产品时旧请求覆盖新数据。
    getProduct(id)
      .then((data) => {
        if (!cancelled) {
          setProduct(data);
          setLoadError(null);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setLoadError(err instanceof Error ? err.message : "加载失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [id]);

  useEffect(() => {
    // 标注字段候选值是“锦上添花”：失败就退化为空候选，不影响识别结果展示。
    getAnnotationFields(product?.garment_type ?? "bra")
      .then((data) => setFields(data.fields))
      .catch(() => setFields([]));
  }, [product?.garment_type]);

  useEffect(() => {
    // 识别进度是模拟的（同步 HTTP 无法上报真实进度），封顶 93%，
    // 成功后由 onRecognize 补到 100%；清理函数防止定时器泄漏。
    if (!recognizing) return;
    const timer = window.setInterval(() => {
      setRecognizeProgress((value) => Math.min(93, value + 3));
    }, 450);
    return () => window.clearInterval(timer);
  }, [recognizing]);

  // 修改单个属性：成功后用后端返回值整体替换 product（含最新 workflow 字段）。
  // 失败时设置页面级错误并 rethrow，让 AttributeCard 停留在编辑态。
  async function onSaveAttribute(key: string, value: string | string[]) {
    if (!product) return;
    setAttributeError(null);
    try {
      const updated = await updateProductAttribute(product.id, key, { value });
      setProduct(updated);
    } catch (err) {
      setAttributeError(err instanceof Error ? err.message : "保存失败");
      throw err;
    }
  }

  // 逐项确认：只传 confirm: true，不改 value。
  async function onConfirmAttribute(key: string) {
    if (!product) return;
    setAttributeError(null);
    try {
      const updated = await updateProductAttribute(product.id, key, {
        confirm: true,
      });
      setProduct(updated);
    } catch (err) {
      setAttributeError(err instanceof Error ? err.message : "确认失败");
      throw err;
    }
  }

  // 全部确认前先在前端检查 pendingCount：
  // 有低置信度或缺失字段就提示逐项处理，避免白跑一次 409。
  // 成功后 onAdvance(3) 进入内容生成；409 由父页面统一提示。
  async function onConfirmAll() {
    if (!product || confirming) return;
    if (pendingCount > 0) {
      setAttributeError(`还有 ${pendingCount} 项待确认，请逐项确认或修改。`);
      return;
    }
    setAttributeError(null);
    setConfirming(true);
    try {
      // 双向兜底（与 t33 后端约定）：确认属性即确认“当前这张尺码表”是商品事实。
      // 如果用户没点过“保存尺码表”、attributes 里还没有合法 size_chart，
      // 先把当前可见表 PATCH 落库，再 confirm；否则内容生成会读后端默认表，
      // 出现第 2 步与 Listing/长图/CSV 尺码不一致的 P1。
      // 已有合法 size_chart 时不覆盖，避免把用户已经保存的值改回默认值。
      if (!hasPersistedSizeChart(product)) {
        const saved = await updateSizeChart(product.id, readSizeChart(product));
        setProduct(saved);
      }
      await confirmProductAttributes(product.id);
      onAdvance?.(3);
    } catch (err) {
      setAttributeError(err instanceof Error ? err.message : "确认失败");
    } finally {
      setConfirming(false);
    }
  }

  // 暴露 confirm 给父页面的“下一步”；句柄随 onConfirmAll 重建。
  useImperativeHandle(ref, () => ({ confirm: onConfirmAll }));

  // 尺码表保存：后端返回更新后的 product，直接替换本地状态。
  async function onSaveSizeChart(rows: SizeChartRow[]) {
    if (!product) return;
    setSizeChartError(null);
    try {
      const updated = await updateSizeChart(product.id, rows);
      setProduct(updated);
    } catch (err) {
      setSizeChartError(err instanceof Error ? err.message : "尺码表保存失败");
      throw err;
    }
  }

  // 同步识别：设置进度、调用接口、用返回值替换 product，并让父页面刷新流程。
  // 识别失败只写入 error 并在属性编辑区上方显示错误条 + “重试识别”按钮，
  // 不会把用户踢出页面（loadError 与 error 已分离）。
  async function onRecognize() {
    if (!product || recognizing) return;
    try {
      setRecognizing(true);
      setRecognizeProgress(8);
      setError(null);
      const updated = await recognizeProduct(product.id);
      setProduct(updated);
      setEvidenceInvalidated(true);
      onRefresh?.();
      setRecognizeProgress(100);
      await new Promise((resolve) => window.setTimeout(resolve, 320));
    } catch (err) {
      setError(err instanceof Error ? err.message : "识别失败");
    } finally {
      setRecognizing(false);
    }
  }

  if (loading) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
          正在加载识别结果…
        </div>
      </div>
    );
  }

  if (!product) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-16">
          <p className="text-sm text-[#9a6512]">
            {loadError ?? "没有找到这件样衣。"}
          </p>
          <Link
            className="mt-4 inline-block text-sm font-semibold text-[#0f6b5c]"
            href="/start"
          >
            ← 返回上传
          </Link>
        </div>
      </div>
    );
  }

  // 从这里开始是渲染派生值：
  // ordered 保证 8 个标准属性按固定顺序展示，extra 是后端多返回的字段（也展示在最后）。
  const recognition = isRecognition(product.attributes)
    ? product.attributes
    : null;
  const items = recognition?.items ?? {};
  const garmentType: GarmentType = product.garment_type ?? "bra";
  const attributeFields: AttributeField[] = resolveAttributeFields(
    garmentType,
    fields,
  );
  const attrKeys = attributeFields.map((field) => field.key);
  const ordered = attrKeys.filter((key) => items[key]);
  const extra = Object.keys(items).filter((key) => !attrKeys.includes(key));
  const overall = recognition?.overall_confidence ?? 0;
  const lowCount = Object.values(items).filter(
    (item) => item.confidence < 0.8,
  ).length;
  const missingCount = attrKeys.filter((key) => !items[key]).length;
  const pendingCount = lowCount + missingCount;
  const sizeColumns = SIZE_COLUMNS[garmentType];
  const attrCount = attrKeys.length;
  const confirmed = product.status === "confirmed";

  return (
    <div className="text-[#1f2a2a]">
      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductNav
          garmentType={garmentType}
          title={product.title}
          sku={product.sku}
          status={product.status}
          marketRegion={product.market_region}
          actions={
            <button
              className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c] disabled:cursor-not-allowed disabled:opacity-60"
              disabled={recognizing}
              onClick={onRecognize}
              type="button"
            >
              {recognizing ? "识别中…" : phase === 1 ? "重新识别" : "重新识别属性"}
            </button>
          }
        />

        {error ? (
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
            <span>{error}</span>
            <button
              className="rounded-md border border-[#e5c48c] bg-white px-2.5 py-1 text-[11px] font-medium text-[#9a6512] hover:border-[#c8912f] disabled:opacity-60"
              disabled={recognizing}
              onClick={onRecognize}
              type="button"
            >
              {recognizing ? "识别中…" : "重试识别"}
            </button>
          </div>
        ) : null}

        {attributeError ? (
          <p className="mb-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
            {attributeError}
          </p>
        ) : null}

        {recognizing ? (
          <div className="mb-4 rounded-xl border border-[#d8e6e1] bg-white px-4 py-3">
            <div className="flex items-center justify-between text-xs text-[#5b6b6b]">
              <span>正在识别 {attrCount} 个属性，请稍候…</span>
              <span className="font-semibold text-[#0f6b5c]">{recognizeProgress}%</span>
            </div>
            <div className="mt-2 h-2 overflow-hidden rounded-full bg-[#eef2f0]">
              <div
                className="h-full rounded-full bg-[#0f6b5c] transition-[width] duration-500"
                style={{ width: `${recognizeProgress}%` }}
              />
            </div>
          </div>
        ) : null}

        {phase === 1 ? (
          <div className="grid gap-5 lg:grid-cols-[1.05fr_1fr]">
            <section className="overflow-hidden rounded-2xl border border-[#e1e9e6] bg-white">
              <div className="flex min-h-[420px] items-center justify-center bg-[#f7faf9]">
                {product.image_url ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    alt={product.title}
                    className="max-h-[520px] w-full object-contain"
                    src={
                      product.image_url.startsWith("http")
                        ? product.image_url
                        : `${API_BASE}${product.image_url}`
                    }
                  />
                ) : (
                  <span className="text-xs text-[#9aa8a5]">暂无图片，请回到上传页补充</span>
                )}
              </div>
              <div className="flex items-center justify-between border-t border-[#eef2f0] px-4 py-3">
                <span className="text-[10px] text-[#5b6b6b]">
                  {recognition?.model ?? "尚未识别"}
                </span>
                <span className="text-[10px] text-[#5b6b6b]">
                  {recognition ? `${recognition.latency_ms}ms` : "—"}
                </span>
              </div>
            </section>

            <section className="space-y-5">
              <div className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold">识别质量</h2>
                  <span className="text-xs font-semibold text-[#0f6b5c]">
                    {recognition ? `${Math.round(overall * 100)}%` : "—"}
                  </span>
                </div>
                <div className="mt-3 h-2 overflow-hidden rounded-full bg-[#eef2f0]">
                  <div
                    className="h-full rounded-full bg-[#0f6b5c]"
                    style={{ width: `${Math.round(overall * 100)}%` }}
                  />
                </div>
                <p className="mt-2 text-[10px] text-[#8a9a9a]">
                  {recognition
                    ? lowCount > 0
                      ? `${lowCount} 个字段低于 80%，下一步可逐项修改或确认。`
                      : "全部字段高于 80%，下一步确认后即可生成内容。"
                    : "尚未识别。"}
                </p>
              </div>

              <div className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
                {recognition && ordered.length > 0 ? (
                  <>
                    <h2 className="text-sm font-semibold">识别完成</h2>
                    <p className="mt-2 text-xs leading-6 text-[#5b6b6b]">
                      共识别 {ordered.length + extra.length} 个属性，其中 {lowCount} 项置信度低于
                      80%。识别结果已保存，可以进入第 2 步确认属性。
                    </p>
                    <p className="mt-3 text-[10px] text-[#8a9a9a]">
                      {recognition.mock
                        ? recognition.fallback_reason
                          ? `识别服务已回退：${recognition.fallback_reason}`
                          : "当前为示例识别结果。"
                        : "识别结果已保存。"}
                    </p>
                  </>
                ) : (
                  <div className="rounded-xl border border-dashed border-[#cfe0da] bg-[#f7faf9] px-5 py-10 text-center">
                    <p className="text-sm text-[#5b6b6b]">这件样衣还没有识别结果。</p>
                    <button
                      className="mt-4 rounded-xl bg-[#0f6b5c] px-4 py-2 text-sm font-semibold text-white disabled:opacity-60"
                      disabled={recognizing}
                      onClick={onRecognize}
                      type="button"
                    >
                      {recognizing ? "识别中…" : "开始识别"}
                    </button>
                  </div>
                )}
              </div>
            </section>
          </div>
        ) : (
          <>
            <div className="grid gap-5 lg:grid-cols-[0.7fr_1.6fr]">
              <section className="overflow-hidden rounded-2xl border border-[#e1e9e6] bg-white">
                <div className="flex min-h-[280px] items-center justify-center bg-[#f7faf9]">
                  {product.image_url ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      alt={product.title}
                      className="max-h-[360px] w-full object-contain"
                      src={
                        product.image_url.startsWith("http")
                          ? product.image_url
                          : `${API_BASE}${product.image_url}`
                      }
                    />
                  ) : (
                    <span className="text-xs text-[#9aa8a5]">暂无图片</span>
                  )}
                </div>
                <div className="border-t border-[#eef2f0] px-4 py-3 text-[10px] text-[#5b6b6b]">
                  当前识别模型：{recognition?.model ?? "尚未识别"}
                </div>
              </section>

              <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <h2 className="text-sm font-semibold">结构化标签</h2>
                  <span className="rounded-full border border-[#cfe0da] bg-[#eaf4f0] px-3 py-1 text-[10px] text-[#0f6b5c]">
                    {recognition ? `${ordered.length + extra.length} 个属性` : "尚未识别"}
                  </span>
                </div>

                {recognition && ordered.length > 0 ? (
                  <div className="mt-4 grid gap-3 sm:grid-cols-2">
                    {[...ordered, ...extra].map((key) => (
                      <AttributeCard
                        item={items[key]}
                        key={key}
                        name={key}
                        onConfirm={onConfirmAttribute}
                        onSave={onSaveAttribute}
                        options={fields.find((field) => field.key === key)?.options ?? []}
                      />
                    ))}
                  </div>
                ) : (
                  <div className="mt-6 rounded-xl border border-dashed border-[#cfe0da] bg-[#f7faf9] px-5 py-10 text-center">
                    <p className="text-sm text-[#5b6b6b]">这件样衣还没有识别结果，请先完成第 1 步。</p>
                  </div>
                )}

                <p className="mt-4 text-[10px] text-[#8a9a9a]">
                  逐项点“确认无误”或“修改”；所有属性确认后才能进入第 3 步生成内容。
                </p>
              </section>
            </div>

            {recognition && ordered.length > 0 ? (
              <SizeChartCard
                columns={sizeColumns}
                onSave={onSaveSizeChart}
                rows={readSizeChart(product)}
              />
            ) : null}

            {sizeChartError ? (
              <p className="mt-3 rounded-lg bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
                {sizeChartError}
              </p>
            ) : null}

            {/* t90：把 t88 新增的卖家联系/原产地/价格活动字段放到第 2 步可编辑；
                key=product.id 保证切换商品时重新初始化草稿，不在 effect 里 setState。 */}
            {phase === 2 ? (
              <>
                <SellerProfileCard key={product.id} product={product} onSaved={setProduct} />
                {/* t95：自动 OCR/视觉证据放在卖家资料卡之后；重新识别时 invalidated=true，
                    卡片会隐藏过期结果并提示“重新 AI 提取”。 */}
                <AutoEvidenceCard
                  key={`auto-evidence-${product.id}`}
                  invalidated={evidenceInvalidated}
                  onInvalidatedChange={setEvidenceInvalidated}
                  onUpdated={setProduct}
                  product={product}
                />
              </>
            ) : null}

            {recognition && ordered.length > 0 ? (
              <div className="mt-5 flex flex-col gap-3 rounded-2xl border border-[#e1e9e6] bg-white p-5 lg:flex-row lg:items-center lg:justify-between">
                <div>
                  <p className="text-sm font-semibold text-[#1f2a2a]">
                    {confirmed ? "属性已确认，可以生成文案" : "先确认属性，再生成文案"}
                  </p>
                  <p className="mt-1 text-xs text-[#5b6b6b]">
                    {confirmed
                      ? `${attrCount} 个属性已锁定；第 3 步会使用这份属性生成第一版内容。`
                      : pendingCount > 0
                        ? `还有 ${pendingCount} 项待确认。逐项点“确认无误”或“修改”，全部通过后再进入下一步。`
                        : `${attrCount} 个属性都已达到 80% 以上，可以确认并进入内容生成。`}
                  </p>
                </div>
                <span className={`inline-flex items-center justify-center rounded-xl border px-5 py-2.5 text-sm font-semibold ${
                  confirmed
                    ? "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]"
                    : pendingCount > 0
                      ? "border-[#f0dfbd] bg-[#fbf3e4] text-[#8a5a16]"
                      : "border-[#cfe0da] bg-white text-[#0f6b5c]"
                }`}>
                  {confirmed
                    ? "已确认，可进入第 3 步"
                    : pendingCount > 0
                      ? `还有 ${pendingCount} 项待确认`
                      : "属性已确认，可进入第 3 步"}
                </span>
              </div>
            ) : null}
          </>
        )}
      </section>
    </div>
  );
});

function ProductFallback() {
  return (
    <div className="text-[#1f2a2a]">
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载识别结果…
      </div>
    </div>
  );
}

// Suspense 边界：ProductView 内部用 useParams/useSearchParams，
// Next.js 构建时会要求这类组件被 Suspense 包裹，否则静态导出报错。
function RecognizeAttributesStepInner(
  props: StepProps,
  ref: React.ForwardedRef<RecognizeAttributesHandle>,
) {
  return (
    <Suspense fallback={<ProductFallback />}>
      <ProductView ref={ref} {...props} />
    </Suspense>
  );
}

const RecognizeAttributesStep = forwardRef<
  RecognizeAttributesHandle,
  StepProps
>(RecognizeAttributesStepInner);

/**
 * 向导第 1/2 步组件（默认导出）。
 * 外层只负责 Suspense 包裹：内层 ProductView 使用 useParams，
 * Next 16 在构建时要求这类客户端组件处于 Suspense 边界内。
 */
export default RecognizeAttributesStep;
