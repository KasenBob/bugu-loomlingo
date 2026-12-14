"use client";

/**
 * 向导第 5 步：文案确认（对比原始文案与合规修改后文案）
 *
 * 位置：products/[id]/page.tsx 的 step===5 时渲染；页面通过 ref.confirm() 触发“确认文案”。
 * 输入：generation（含原稿与当前稿）、onConfirmed/onBlocked/onBusyChange 回调。
 * 输出：确认成功后 onConfirmed() 让页面刷新流程；失败则 onBlocked(message) 展示原因。
 * 依赖：lib/api 的 confirmGeneration、translateBatch（非中文文案需要回译成中文参考）。
 * 阅读顺序：textOf 字段归一化 → changed 差异计算 → 翻译 effect → 确认/暴露 ref → 渲染。
 *
 * 状态说明：本组件没有编辑能力，只做“只读对比 + 确认”，
 * 文案编辑发生在第 4 步合规页；这样第 5 步的确认对象永远与第 4 步看到的一致。
 */

import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useState,
} from "react";

import {
  checkCompliance,
  confirmGeneration,
  dataFieldLabel,
  marketRegionLabel,
  translateBatch,
  type ComplianceResult,
  type Generation,
  type GenerationContent,
  type Product,
} from "@/lib/api";
import { sizeChartText, sizeChartTitle } from "@/lib/size-chart";

/**
 * 向导第 5 步的 props（受控组件：数据由父页面传入，本组件不自己拉取）。
 * - generation：要确认的那一版文案（父页面按 active/session 优先级选出）。
 * - onConfirmed：用户点“确认”且后端成功后触发；父页面据此置 confirmedJump 并跳第 6 步。
 * - onBlocked：401/409 或保存失败时把错误交给父页面顶部提示条。
 * - onBusyChange：确认请求进行中通知父页面禁用“下一步”，防止重复提交。
 */
type Props = {
  generation: Generation;
  product: Product;
  onConfirmed: () => void;
  onBlocked: (message: string) => void;
  onBusyChange?: (busy: boolean) => void;
};

/**
 * 通过 ref 暴露给父页面的命令式接口。
 * 父页面底部“下一步：套图与导出”按钮调用 confirm()，
 * 这样可以复用统一的向导导航区，而不必把确认按钮塞进本组件。
 */
export type CopyConfirmHandle = {
  confirm: () => void;
};

type FieldKey = "title" | "bullets" | "description" | "keywords" | "size" | "fabric" | "care";
type TranslatableKey = Exclude<FieldKey, "size">;
type TranslationMap = Partial<Record<TranslatableKey, string>>;

const FIELD_LABELS: Record<FieldKey, string> = {
  title: "标题",
  bullets: "卖点",
  description: "描述",
  keywords: "关键词",
  size: "尺码表",
  fabric: "面料成分",
  care: "洗护",
};

// 把后端的结构化 content 归一化成展示文本：
// - bullets/keywords 是数组，需 join 成可读字符串；
// - size_chart 是对象数组，文胸/女裤/男裤字段不同，交给 sizeChartText 统一拼行。
// 这里不做任何业务判断，只负责“缺字段给空值”，避免渲染时 undefined。
function textOf(content: GenerationContent) {
  return {
    title: content.title ?? "",
    bullets: Array.isArray(content.bullets) ? content.bullets : [],
    description: content.description ?? "",
    keywords: Array.isArray(content.keywords) ? content.keywords.join("、") : "",
    size: sizeChartText(content.size_chart),
    fabric: content.fabric ?? "",
    care: content.care ?? "",
  };
}

const TRANSLATABLE_KEYS: TranslatableKey[] = [
  "title",
  "bullets",
  "description",
  "keywords",
  "fabric",
  "care",
];

// 提取需要翻译的 6 个字段（尺码表是数字，不翻译）。
// 数组先 join 成换行文本，保证 source 与展示一致，也方便去重。
function translationSource(fields: ReturnType<typeof textOf>): Record<TranslatableKey, string> {
  return {
    title: fields.title,
    bullets: fields.bullets.join("\n"),
    description: fields.description,
    keywords: fields.keywords,
    fabric: fields.fabric,
    care: fields.care,
  };
}

const CopyConfirmStep = forwardRef<CopyConfirmHandle, Props>(function CopyConfirmStep(
  { generation, product, onConfirmed, onBlocked, onBusyChange },
  ref,
) {
  const [translating, setTranslating] = useState(false);
  const [translationProgress, setTranslationProgress] = useState(0);
  const [translationError, setTranslationError] = useState("");
  const [translationPartial, setTranslationPartial] = useState("");
  const [translations, setTranslations] = useState<{
    original: TranslationMap;
    current: TranslationMap;
  }>({ original: {}, current: {} });
  // t90：文案确认页展示“引用市场 / 规则版本 / 卖家资料 / 人工复核状态”。
  // 这里重新调用合规检查是为了取得当前 generation 的规则版本与人工确认记录；
  // 不展示“平台通过/分数”结论，避免把第 5 步当成第二个合规页。
  const [compliance, setCompliance] = useState<ComplianceResult | null>(null);
  const [complianceLoading, setComplianceLoading] = useState(false);
  const [complianceError, setComplianceError] = useState("");
  const original = useMemo(
    () => textOf(generation.original_content ?? generation.content),
    [generation],
  );
  const current = useMemo(() => textOf(generation.content), [generation]);
  // 用 JSON.stringify 比较“原稿 vs 当前稿”每个字段：
  // 对象/数组直接 === 比较永远为 false，字符串化才能判断内容是否真的变了。
  // 变更字段用于两处：顶部“共修改 N 处”与字段黄色高亮。
  const changed = useMemo(() => {
    const keys: FieldKey[] = ["title", "bullets", "description", "keywords", "size", "fabric", "care"];
    const result: Record<string, boolean> = {};
    for (const key of keys) {
      result[key] = JSON.stringify(original[key]) !== JSON.stringify(current[key]);
    }
    return result;
  }, [original, current]);
  const changedLabels = (Object.keys(changed) as FieldKey[])
    .filter((key) => changed[key])
    .map((key) => FIELD_LABELS[key]);

  useEffect(() => {
    // 拉取当前版本的规则版本与人工复核记录；用 active 防止卸载后 setState。
    // 先让出当前任务再 setState，避免 react-hooks/set-state-in-effect 报级联渲染。
    let active = true;
    Promise.resolve()
      .then(() => {
        if (!active) return null;
        setComplianceLoading(true);
        setComplianceError("");
        return checkCompliance(generation.id);
      })
      .then((result) => {
        if (result && active) setCompliance(result);
      })
      .catch((err: unknown) => {
        if (active) {
          setComplianceError(err instanceof Error ? err.message : "合规信息加载失败");
        }
      })
      .finally(() => {
        if (active) setComplianceLoading(false);
      });
    return () => {
      active = false;
    };
  }, [generation.id]);

  useEffect(() => {
    // 翻译是异步且可能很慢的，effect 必须用 active 标志防止“卸载后 setState”。
    // 先把原稿和当前稿的所有字段合并去重再批量翻译：
    // 1) 减少请求条数；2) 原稿与修改稿共享同一份译文，对比时不会因翻译差异误报。
    // 返回顺序与 unique 一一对应，用 Map 回填到每个字段。
    let active = true;
    const originalSource = translationSource(original);
    const currentSource = translationSource(current);
    const values = TRANSLATABLE_KEYS.flatMap((key) => [
      originalSource[key],
      currentSource[key],
    ])
      .map((value) => value.trim())
      .filter(Boolean);
    const unique = Array.from(new Set(values));

    if (generation.language === "zh" || unique.length === 0) {
      return;
    }

    Promise.resolve()
      .then(() => {
        if (!active) return null;
        setTranslating(true);
        setTranslationError("");
        setTranslationPartial("");
        setTranslationProgress(0);
        return translateBatch(unique, "zh");
      })
      .then((result) => {
        if (!result) return;
        if (!active) return;
        const bySource = new Map(
          unique.map((text, index) => [text, result.translations[index] ?? ""]),
        );
        const mapOf = (source: Record<TranslatableKey, string>): TranslationMap =>
          Object.fromEntries(
            TRANSLATABLE_KEYS.map((key) => [key, bySource.get(source[key].trim()) ?? ""]),
          );
        setTranslations({
          original: mapOf(originalSource),
          current: mapOf(currentSource),
        });
        const failed = result.failed ?? result.translations.filter((item) => !item).length;
        if (failed >= unique.length) {
          setTranslationError("中文翻译暂不可用，请稍后重试");
        } else if (failed > 0) {
          setTranslationPartial(`有 ${failed} 条翻译失败，未翻译字段以“—”显示，可稍后重试。`);
        }
      })
      .catch((err: unknown) => {
        if (active) {
          setTranslationError(err instanceof Error ? err.message : "中文翻译暂不可用");
        }
      })
      .finally(() => {
        if (active) setTranslating(false);
      });

    return () => {
      active = false;
    };
  }, [generation.id, generation.language, original, current]);

  const effectiveTranslations =
    generation.language === "zh"
      ? { original: translationSource(original), current: translationSource(current) }
      : translations;
  const showTranslating = generation.language !== "zh" && translating;
  const isTikTok = generation.platform === "tiktok";
  const marketText = marketRegionLabel(compliance?.market_region ?? product.market_region);
  const rulesVersion = compliance?.rules_version ?? (complianceLoading ? "检查中…" : "—");
  const multiMaterialWarning = (compliance?.platform_checks ?? []).find(
    (check) => check.rule_id === "TIKTOK-COMPOSITION-003" && check.level === "warn",
  );
  // 只展示“当前目标市场/规则版本仍要求人工复核”的确认记录：
  // 切换市场或规则重算后，manual_reviews 里可能还留着上一次检查的旧规则记录，
  // 例如 TH 确认过 IMAGE-005，切到 US 后当前 manual_review_rule_ids 为空。
  // 不按当前 manual_review_rule_ids 过滤，会让卖家误以为当前市场也已经人工确认。
  const manualRuleIds = compliance?.manual_review_rule_ids ?? [];
  const manualReviews = (compliance?.manual_reviews ?? []).filter((review) =>
    manualRuleIds.includes(review.rule_id),
  );
  const manualPending = compliance?.manual_review_pending_rule_ids ?? [];
  const confirmedReviewCount = manualReviews.filter(
    (review) => review.status === "confirmed",
  ).length;
  const sellerFields: { label: string; value: string }[] = [
    { label: "联系人", value: product.contact_name || "未提供" },
    { label: "电话", value: product.contact_phone || "未提供" },
    { label: "邮箱", value: product.contact_email || "未提供" },
    { label: "地址", value: product.contact_address || "未提供" },
    { label: "响应时间", value: product.response_time || "未提供" },
    { label: "原产国", value: product.origin_country || "未提供" },
    {
      label: "进口商品",
      value:
        product.imported_goods === "Yes"
          ? "是（本地进口）"
          : product.imported_goods === "No"
            ? "否（本地生产）"
            : "未提供",
    },
  ];
  const confirmedAt = (value?: string | null) => {
    if (!value) return "—";
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN");
  };

  useEffect(() => {
    // 翻译真实进度不可得，用“趋近 90%”的缓动进度条安抚等待；
    // 90% 封顶，等接口返回后组件整体切换状态。
    if (!translating) return;
    const timer = setInterval(() => {
      setTranslationProgress((current) => {
        if (current >= 90) return 90;
        return Math.min(90, current + Math.max(2, Math.round((90 - current) / 8)));
      });
    }, 320);
    return () => clearInterval(timer);
  }, [translating]);

  // 中文参考区：非中文文案由 translateBatch 回译，
  // 三种状态（翻译中/失败/成功）互斥展示，失败也不会挡住确认操作。
  function translationBlock(title: string, map: TranslationMap) {
    return (
      <div className="mt-4 rounded-lg border border-dashed border-[#d9c39a] bg-[#fffaf0] p-3">
        <p className="text-[11px] font-semibold tracking-[0.12em] text-[#8a5a16]">
          {title}
        </p>
        {showTranslating ? (
          <p className="mt-1 text-xs text-[#8a9a9a]">正在翻译成中文…</p>
        ) : translationError ? (
          <p className="mt-1 text-xs text-[#b42318]">{translationError}</p>
        ) : (
          <div className="mt-2 space-y-2 text-xs leading-5 text-[#4f5f5f]">
            <p><span className="text-[#8a9a9a]">标题：</span>{map.title || "—"}</p>
            <p className="whitespace-pre-wrap"><span className="text-[#8a9a9a]">卖点：</span>{map.bullets || "—"}</p>
            <p className="whitespace-pre-wrap"><span className="text-[#8a9a9a]">描述：</span>{map.description || "—"}</p>
            <p><span className="text-[#8a9a9a]">关键词：</span>{map.keywords || "—"}</p>
            <p><span className="text-[#8a9a9a]">面料/洗护：</span>{map.fabric || "—"} · {map.care || "—"}</p>
          </div>
        )}
      </div>
    );
  }

  // 确认动作只有一步：confirmGeneration(id)。
  // 失败时把后端 detail 交给 onBlocked，由父页面决定提示条样式；
  // finally 一定复位 busy，防止异常后“下一步”永久禁用。
  const handleConfirm = useCallback(async () => {
    onBusyChange?.(true);
    try {
      await confirmGeneration(generation.id);
      onConfirmed();
    } catch (err: unknown) {
      onBlocked(err instanceof Error ? err.message : "确认文案失败");
    } finally {
      onBusyChange?.(false);
    }
  }, [generation.id, onBusyChange, onConfirmed, onBlocked]);

  // 把 handleConfirm 暴露给父页面 ref；只在 handleConfirm 变化时重建句柄。
  useImperativeHandle(ref, () => ({ confirm: handleConfirm }), [handleConfirm]);

  // 单个字段的只读展示：发生变化的字段用黄色底提示；
  // 数组字段（卖点）渲染成有序列表，其余按纯文本保留换行。
  const field = (key: FieldKey, value: string | string[], isList = false) => (
    <div
      className={`rounded-lg border px-3 py-2 text-sm leading-6 ${
        changed[key]
          ? "border-[#efd3a3] bg-[#fdf6e8]"
          : "border-[#e8efed] bg-[#f7faf9]"
      }`}
    >
      {isList ? (
        <ul className="space-y-1">
          {(value as string[]).map((item, index) => (
            <li key={`${key}-${index}`} className="flex gap-2">
              <span className="text-[#8a9a9a]">{index + 1}.</span>
              <span>{item}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="whitespace-pre-wrap">{value as string}</p>
      )}
    </div>
  );

  return (
    <div className="space-y-5">
      <div className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
        <p className="text-xs font-medium tracking-[0.18em] text-[#c8912f]">STEP 05 · 文案确认</p>
        <h2 className="mt-2 text-xl font-semibold text-[#1f2a2a]">确认对外文案</h2>
        <p className="mt-1 text-sm leading-6 text-[#5b6b6b]">
          对照原始文案与合规修改后的文案。
        </p>
        {changedLabels.length > 0 ? (
          <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
            <span className="text-[#8a9a9a]">共修改 {changedLabels.length} 处：</span>
            {changedLabels.map((label) => (
              <span key={label} className="rounded-full border border-[#efd3a3] bg-[#fdf6e8] px-2 py-0.5 text-[#8a5a16]">
                {label}
              </span>
            ))}
          </div>
        ) : null}
      </div>

      <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
        <h3 className="text-sm font-semibold text-[#1f2a2a]">
          文案引用信息（目标市场 / 规则版本 / 卖家资料 / 人工复核）
        </h3>
        {complianceError ? (
          <p className="mt-2 text-xs text-[#b42318]">合规信息加载失败：{complianceError}</p>
        ) : null}
        <div className="mt-3 flex flex-wrap gap-2 text-xs">
          <span className="rounded-full border border-[#d9e2e0] bg-[#f7faf9] px-2.5 py-1 text-[#1f2a2a]">
            目标市场：{marketText}
          </span>
          <span className="rounded-full border border-[#d9e2e0] bg-[#f7faf9] px-2.5 py-1 text-[#1f2a2a]">
            规则版本：{rulesVersion}
          </span>
          <span className="rounded-full border border-[#d9e2e0] bg-[#f7faf9] px-2.5 py-1 text-[#1f2a2a]">
            平台：{generation.platform}
          </span>
        </div>
        <div className="mt-4">
          <p className="text-xs font-medium text-[#5b6b6b]">卖家资料（随 listing / 素材包导出；缺失显示“未提供”）</p>
          <div className="mt-2 grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4">
            {sellerFields.map((item) => (
              <div
                className="rounded-lg border border-[#e8efed] bg-[#f7faf9] px-3 py-2"
                key={item.label}
              >
                <div className="text-[#8a9a9a]">{item.label}</div>
                <div className="mt-0.5 break-words text-[#1f2a2a]">{item.value}</div>
              </div>
            ))}
          </div>
        </div>
        {multiMaterialWarning ? (
          <div className="mt-4 rounded-lg border border-[#f0dfbd] bg-[#fbf3e4] px-4 py-3 text-xs leading-5 text-[#8a5a16]">
            <div className="font-semibold">多材质提示（TIKTOK-COMPOSITION-003）</div>
            <p className="mt-1">{multiMaterialWarning.message}</p>
            {multiMaterialWarning.suggestion ? (
              <p className="mt-1">建议：{multiMaterialWarning.suggestion}</p>
            ) : null}
          </div>
        ) : null}
        {isTikTok ? (
          <div className="mt-4 rounded-lg border border-[#e1e9e6] bg-[#f7faf9] px-4 py-3 text-xs leading-5">
            <div className="font-semibold text-[#1f2a2a]">人工复核确认</div>
            {compliance?.manual_review_required ? (
              compliance.manual_review_confirmed ? (
                <p className="mt-1 text-[#0f6b5c]">
                  全部人工复核项已确认（{confirmedReviewCount} 条），可进入第 6 步导出；导出仍会附带人工复核 warning。
                </p>
              ) : (
                <p className="mt-1 text-[#8a5a16]">
                  仍有 {manualPending.length} 条人工复核规则待确认
                  {manualPending.length > 0 ? `：${manualPending.join("、")}` : ""}。请回到第 4 步逐条确认，否则导出会被 409 拒绝。
                </p>
              )
            ) : (
              <p className="mt-1 text-[#5b6b6b]">
                {complianceLoading ? "正在读取人工复核状态…" : "当前版本没有人工复核项，无需人工确认。"}
              </p>
            )}
            {manualReviews.length > 0 ? (
              <div className="mt-2 space-y-1">
                {manualReviews.map((review) => {
                  // t93：撤销/驳回后记录仍在 manual_reviews 中（status 不再是 confirmed），
                  // 文案确认页不能把历史上确认过、当前已撤销的记录说成“已确认”。
                  const statusLabel =
                    review.status === "revoked"
                      ? "已撤销 · 待重新确认"
                      : review.status === "rejected"
                        ? "已驳回 · 待重新确认"
                        : "已确认";
                  return (
                    <div className="rounded border border-[#e1e9e6] bg-white px-2.5 py-2" key={review.id}>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-[#1f2a2a]">{review.rule_id}</span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] ${
                            review.status === "confirmed"
                              ? "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]"
                              : "border-[#efd3a3] bg-[#fdf1de] text-[#8a5a16]"
                          }`}
                        >
                          {statusLabel}
                        </span>
                        <span className="text-[#5b6b6b]">
                          确认人：{review.confirmed_by || "—"} · 确认时间：{confirmedAt(review.confirmed_at)}
                        </span>
                      </div>
                      <div className="mt-1 text-[#5b6b6b]">
                        确认字段：
                        {review.fields.length > 0
                          ? review.fields.map((field) => `${dataFieldLabel(field)}（${field}）`).join("、")
                          : "—"}
                      </div>
                      {review.note ? (
                        <div className="mt-1 text-[#5b6b6b]">确认备注：{review.note}</div>
                      ) : null}
                      {review.revoked_at || review.revoked_by || review.review_note ? (
                        <div className="mt-1 text-[#8a5a16]">
                          最近撤销/驳回记录：操作人 {review.revoked_by || "—"} · 时间{" "}
                          {confirmedAt(review.revoked_at)}
                          {review.review_note ? ` · 原因：${review.review_note}` : ""}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            ) : null}
          </div>
        ) : null}
      </section>

      {translationPartial ? (
        <div className="rounded-xl border border-[#f0dfbd] bg-[#fbf3e4] px-4 py-2.5 text-xs text-[#8a5a16]">
          {translationPartial}
        </div>
      ) : null}

      {showTranslating ? (
        <div className="rounded-2xl border border-[#e1e9e6] bg-white px-5 py-3">
          <div className="flex items-center justify-between text-xs text-[#5b6b6b]">
            <span>正在翻译中英文案…</span>
            <span className="tabular-nums text-[#0f6b5c]">{translationProgress}%</span>
          </div>
          <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-[#eaf1ef]">
            <div
              className="h-full rounded-full bg-[#0f6b5c] transition-all duration-300"
              style={{ width: `${translationProgress}%` }}
            />
          </div>
        </div>
      ) : null}

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
          <h3 className="text-sm font-semibold text-[#1f2a2a]">原始文案</h3>
          <div className="mt-4 space-y-3">
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">标题</p>
              {field("title", original.title)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">卖点</p>
              {field("bullets", original.bullets, true)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">描述</p>
              {field("description", original.description)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">关键词</p>
              {field("keywords", original.keywords)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">
                {sizeChartTitle(generation.content.size_chart)}
              </p>
              {field("size", original.size)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">面料成分</p>
              {field("fabric", original.fabric)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">洗护</p>
              {field("care", original.care)}
            </div>
          </div>
          {translationBlock("中文参考 · 原始文案", effectiveTranslations.original)}
        </section>

        <section className="rounded-2xl border border-[#b9d9cf] bg-white p-5">
          <h3 className="text-sm font-semibold text-[#0f6b5c]">合规修改后（将用于套图）</h3>
          <p className="mt-1 text-xs text-[#8a9a9a]">黄色底为发生变化的字段</p>
          <div className="mt-4 space-y-3">
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">标题</p>
              {field("title", current.title)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">卖点</p>
              {field("bullets", current.bullets, true)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">描述</p>
              {field("description", current.description)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">关键词</p>
              {field("keywords", current.keywords)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">
                {sizeChartTitle(generation.content.size_chart)}
              </p>
              {field("size", current.size)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">面料成分</p>
              {field("fabric", current.fabric)}
            </div>
            <div>
              <p className="mb-1 text-xs font-medium text-[#8a9a9a]">洗护</p>
              {field("care", current.care)}
            </div>
          </div>
          {translationBlock("中文参考 · 修改后文案", effectiveTranslations.current)}
        </section>
      </div>

    </div>
  );
});

/**
 * 向导第 5 步：文案确认（默认导出）。
 * 外层 Suspense 包住使用 useParams 的视图，满足 Next 16 的构建约束。
 */
export default CopyConfirmStep;
