"use client";

/**
 * 向导第 4 步：合规检查与修正
 *
 * 位置：products/[id]/page.tsx 的 step===4 渲染；同时是第 5 步“确认文案”的数据来源。
 * 输入：onRefresh（合规通过后刷新父页面流程）、onBlocked（401/409 等阻断提示）。
 * 输出：把修正后的文案写回 generation，并调用 commitCompliance 推进后端合规状态；
 *       本页不再提供下载/导出按钮，只负责检查与修正，导出统一在第 6 步素材包。
 * 依赖：lib/api 的 checkCompliance / checkComplianceItem / commitCompliance / suggestComplianceFix /
 *       saveGenerationContent / translateText；lib/selected-generation 记录当前版本。
 * 阅读顺序：状态与 ref → 加载 effect → 自动合规检查 effect → 规则修正函数 → 导出 → 渲染。
 *
 * 关键设计：
 * - 合规分与 export_allowed 由后端计算，前端只展示；但每条规则的修正会走“只复检本项”来省 token。
 * - t84：TikTok 平台规则已接入硬闸门（export_allowed 是最终闸门）；本页负责解释 409 原因与人工复核 warning，
 *   真正导出按钮在第 6 步素材包页。通用 8 条全过但平台阻断时，自动保存仍要写回用户改好的通用文案。
 * - 切换文案版本会触发整篇重新检查；修正后则用 skipNextCheck 跳过整篇检查，避免覆盖刚合并的结果。
 * - 修正内容允许中文输入，保存前翻译为目标语言，避免运营被迫写英文；
 * - 第 1–5 步不出现下载/导出按钮，合规通过后统一用页面底部“下一步：文案确认”前进。
 */

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

import { ManualReviewPanel } from "@/components/product-steps/manual-review-panel";
import { ProductNav } from "@/components/product-nav";
import {
  ApiError,
  checkCompliance,
  checkComplianceItem,
  suggestComplianceFix,
  commitCompliance,
  dataFieldLabel,
  getProduct,
  listGenerations,
  marketRegionLabel,
  saveGenerationContent,
  translateText,
  type ComplianceCheck,
  type ComplianceResult,
  type Generation,
  type GenerationContent,
  type Product,
} from "@/lib/api";
import {
  getSelectedGenerationId,
  setSelectedGenerationId,
} from "@/lib/selected-generation";

// 三种规则等级的配色与中文标签；key 必须与后端 ComplianceCheck.level 对齐。
const LEVEL_STYLE: Record<
  ComplianceCheck["level"],
  { dot: string; badge: string; label: string }
> = {
  pass: {
    dot: "bg-[#0f6b5c]",
    badge: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]",
    label: "通过",
  },
  warn: {
    dot: "bg-[#c8912f]",
    badge: "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]",
    label: "需修改",
  },
  high: {
    dot: "bg-[#b3412f]",
    badge: "border-[#ecc5bd] bg-[#fbeae6] text-[#9a2f1f]",
    label: "高风险",
  },
};

// ---- t95：OCR / 视觉证据来源 -------------------------------------------------
// 平台规则结果里没有逐条 evidence_source 字段，前端只能根据第 2 步写入的
// product.ocr_text / product.visual_analysis 推导“AI / 人工 / 缺失”。
// 这里的集合必须与后端 tiktok.rules.json 的 requires_data 对齐：
//   - image.visual_analysis → IMAGE-005/006/007/008、IP-001
//   - image.ocr_text        → CLAIM-EFFICACY-001/003、ABSOLUTE-001/002、IP-001、IP-003
// 新增依赖这两个 data_id 的规则时，要同步补到对应集合，否则页面会少显示来源徽章。
const VISUAL_EVIDENCE_RULES = new Set([
  "TIKTOK-IMAGE-005",
  "TIKTOK-IMAGE-006",
  "TIKTOK-IMAGE-007",
  "TIKTOK-IMAGE-008",
  "TIKTOK-IP-001",
]);
const OCR_EVIDENCE_RULES = new Set([
  "TIKTOK-CLAIM-EFFICACY-001",
  "TIKTOK-CLAIM-EFFICACY-003",
  "TIKTOK-ABSOLUTE-001",
  "TIKTOK-ABSOLUTE-002",
  "TIKTOK-IP-001",
  "TIKTOK-IP-003",
]);

type EvidenceBadge = {
  label: string;
  tone: "ai" | "manual" | "missing" | "low";
  hint: string;
};

const EVIDENCE_BADGE_CLASS: Record<EvidenceBadge["tone"], string> = {
  ai: "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]",
  manual: "border-[#c9d7e8] bg-[#eef4fb] text-[#2f5d8a]",
  missing: "border-[#ecc5bd] bg-[#fbeae6] text-[#9a2f1f]",
  low: "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]",
};

// 自动证据是否“可用”的阈值 0.65 必须与后端 auto_evidence.AUTO_EVIDENCE_MIN_CONFIDENCE 一致。
function visualEvidenceState(visual: Record<string, unknown> | null): {
  hasAi: boolean;
  confidence: number;
  usable: boolean;
  autoOcr: string;
} {
  const hasAi = visual?.source === "ai";
  const confidence =
    typeof visual?.confidence === "number" ? visual.confidence : 0;
  const usable = hasAi && visual?.usable !== false && confidence >= 0.65;
  const autoOcr =
    typeof visual?.ocr_text === "string" ? visual.ocr_text.trim() : "";
  return { hasAi, confidence, usable, autoOcr };
}

function visualEvidenceBadge(
  state: ReturnType<typeof visualEvidenceState>,
): EvidenceBadge {
  if (!state.hasAi) {
    return {
      label: "缺失",
      tone: "missing",
      hint: "尚未进行 AI 视觉分析；该规则按未判定/人工复核处理，不视为通过。",
    };
  }
  const pct = Math.round(state.confidence * 100);
  if (!state.usable) {
    return {
      label: `AI 低置信 ${pct}% · 需人工复核`,
      tone: "low",
      hint: "置信度低于 65% 或结果不可用，平台规则不会将其当作自动通过。",
    };
  }
  return {
    label: `AI 提取 ${pct}%`,
    tone: "ai",
    hint: "来自第 2 步自动视觉分析，置信度已达到阈值。",
  };
}

function ocrEvidenceBadge(
  effectiveOcr: string,
  state: ReturnType<typeof visualEvidenceState>,
): EvidenceBadge {
  if (!effectiveOcr) {
    return {
      label: "缺失",
      tone: "missing",
      hint: "未提供 OCR 文字；依赖 OCR 的规则会按未判定/人工复核处理，不视为通过。",
    };
  }
  const isAuto = Boolean(state.autoOcr) && effectiveOcr === state.autoOcr;
  if (isAuto && state.usable) {
    const pct = Math.round(state.confidence * 100);
    return {
      label: `AI 提取 ${pct}%`,
      tone: "ai",
      hint: "来自第 2 步自动 OCR 结果，且置信度已达到阈值。",
    };
  }
  if (isAuto) {
    const pct = Math.round(state.confidence * 100);
    return {
      label: `AI 低置信 ${pct}% · 需人工复核`,
      tone: "low",
      hint: "OCR 来自低置信/不可用的 AI 结果，平台规则不会当作自动通过。",
    };
  }
  return {
    label: "人工填写",
    tone: "manual",
    hint: "来自商品资料中的人工 OCR 文本（手工值优先于 AI 自动结果）。",
  };
}

// ---- t82：平台 skipped 三分类 -------------------------------------------
// t81 后端给 rules_skipped_details 增加了 manual_fields / field_reasons /
// missing_field_labels。页面据此把“未判定”拆成三类（都不是通过）：
//   - 人工复核：缺少的是无法自动获取的字段（OCR/视觉分析/店铺信息/历史价等）；
//   - 缺数据（可补）：缺少的是可以通过补齐商品字段/价格等自动数据解决的信息；
//   - 未实现：规则类型后端还没实现自动判定，已转人工复核。
// 分类只影响展示与文案，不改变后端 skipped 语义，也不进入通用 8 条导出闸门。
type SkippedDetail = NonNullable<ComplianceResult["rules_skipped_details"]>[number];
type SkippedKind = "manual" | "missing" | "unimplemented";

function skippedKindOf(detail: SkippedDetail): SkippedKind {
  if (detail.reason === "rule_not_implemented") return "unimplemented";
  const manualFields = detail.manual_fields ?? [];
  const fieldReasons = detail.field_reasons ?? {};
  // 兼容只返回 field_reasons 的旧响应：只要任一字段原因含“人工”，就归人工复核。
  if (
    manualFields.length > 0 ||
    Object.values(fieldReasons).some((reason) => reason.includes("人工"))
  ) {
    return "manual";
  }
  return "missing";
}

const SKIPPED_KIND_META: Record<
  SkippedKind,
  { label: string; hint: string; badge: string; panel: string }
> = {
  manual: {
    label: "人工复核",
    hint: "字段无法自动获取，当前为人工未提供；请补录或人工复核，不是通过。",
    badge: "border-[#e6c27a] bg-[#fdf1de] text-[#8a5a0a]",
    panel: "border-[#efd3a3] bg-[#fff8ec]",
  },
  missing: {
    label: "缺数据（可补）",
    hint: "补齐商品数据并重新生成文案后平台规则才会重新评估，当前不是通过。",
    badge: "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]",
    panel: "border-[#f0ddb9] bg-[#fffaf1]",
  },
  unimplemented: {
    label: "未实现",
    hint: "后端尚未实现该类型规则的自动判定，已转人工复核，不是通过。",
    badge: "border-[#efd3a3] bg-[#fdf6e9] text-[#9a6512]",
    panel: "border-[#f0ddb9] bg-[#fffaf1]",
  },
};

// 展示顺序：人工复核最需要运营注意，其次缺数据，最后未实现。
const SKIPPED_KIND_ORDER: SkippedKind[] = ["manual", "missing", "unimplemented"];

// 后端 platform 是机器值，页面只做展示映射；未知值原样显示，便于排查新平台。
const PLATFORM_LABELS: Record<string, string> = {
  tiktok: "TikTok Shop",
  shopee: "Shopee",
  lazada: "Lazada",
  generic: "通用规则",
};

function platformLabel(platform: string | undefined | null): string {
  if (!platform) return "通用规则";
  return PLATFORM_LABELS[platform] ?? platform;
}

// 深拷贝：后续修正会直接改对象字段，不能污染 React state 里的原对象。
// structuredClone 在旧浏览器/部分环境不可用，JSON 往返对纯文本结构足够。
function cloneContent(content: GenerationContent): GenerationContent {
  return JSON.parse(JSON.stringify(content)) as GenerationContent;
}

const FABRIC_TERMS: Array<[RegExp, string]> = [
  [/锦纶/g, "Nylon"],
  [/氨纶/g, "Spandex"],
  [/涤纶/g, "Polyester"],
  [/莫代尔/g, "Modal"],
  [/莱赛尔/g, "Lyocell"],
  [/棉/g, "Cotton"],
];

function productFabric(product: Product | null): string | null {
  const attributes = product?.attributes as
    | { items?: Record<string, { value?: unknown }> }
    | undefined;
  const value = attributes?.items?.fabric?.value;
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map(String).join(" / ");
  return null;
}

// 成分修正的默认值策略：
// 1) 优先用商品属性里的面料（中文纤维名转英文，且必须含百分比）；
// 2) 否则用当前文案里的 fabric（同样要求百分比）；
// 3) 都没有时给一个明确的示例值，保证用户能直接改。
function fabricForFix(
  product: Product | null,
  current: GenerationContent,
): string {
  const raw = productFabric(product);
  if (raw && raw.includes("%")) {
    return FABRIC_TERMS.reduce(
      (value, [pattern, replacement]) => value.replace(pattern, replacement),
      raw,
    );
  }
  if (current.fabric.includes("%")) return current.fabric;
  return "Nylon 82% / Spandex 18%";
}

/**
 * 向导第 4 步的 props。
 * - onRefresh：合规检查/修正提交后同步父页面 workflow 与门禁。
 * - onBlocked：401/409（如上游属性未确认）时由父页面统一提示。
 */
type StepProps = {
  onRefresh?: () => void;
  onBlocked?: (message: string) => void;
};

// 视图主体。注意：本组件不直接决定“能否进入下一步”，
// 门禁由后端 workflow 计算，父页面每次 onRefresh 后重新拉取。
function ComplianceView({ onRefresh, onBlocked }: StepProps) {
  const params = useParams<{ id: string }>();
  const id = params.id;

  // 这一组 state 覆盖：产品、当前文案版本、可编辑副本、合规结果、
  // 两个模态框（成分修正 / 任意规则修正）以及各自的错误与建议加载状态。
  const [product, setProduct] = useState<Product | null>(null);
  const [generation, setGeneration] = useState<Generation | null>(null);
  const [content, setContent] = useState<GenerationContent | null>(null);
  const [compliance, setCompliance] = useState<ComplianceResult | null>(null);
  const [savingFix, setSavingFix] = useState(false);
  const [loading, setLoading] = useState(true);
  const [checking, setChecking] = useState(false);
  const [checkFailed, setCheckFailed] = useState(false);
  const [checkProgress, setCheckProgress] = useState(0);
  const [checkStage, setCheckStage] = useState("读取文案与尺码表");
  const checkTimers = useRef<number[]>([]);
  const checkHideTimer = useRef<number | null>(null);
  const skipNextCheck = useRef(false);

  function clearCheckTimers() {
    checkTimers.current.forEach((timer) => window.clearTimeout(timer));
    checkTimers.current = [];
    if (checkHideTimer.current) {
      window.clearTimeout(checkHideTimer.current);
      checkHideTimer.current = null;
    }
  }

  // 假进度：合规检查是同步接口，前端按阶段文案推进到 88%，
  // 真正完成时由 finishProgress 补到 100% 并延迟 500ms 收起。
  // checkTimers/checkHideTimer 都存 ref，组件卸载或重新开始时要全部清掉，防止旧定时器串台。
  function startProgress(stage: string) {
    clearCheckTimers();
    setChecking(true);
    setCheckProgress(6);
    setCheckStage(stage);
    checkTimers.current = [
      window.setTimeout(() => {
        setCheckProgress(32);
        setCheckStage("AI 逐项语义判定");
      }, 600),
      window.setTimeout(() => {
        setCheckProgress(64);
        setCheckStage("核对尺码/原产地/功效");
      }, 2400),
      window.setTimeout(() => {
        setCheckProgress(88);
        setCheckStage("汇总风险与修改建议");
      }, 5000),
    ];
  }

  // 收尾：清掉阶段定时器 → 100% → 500ms 后隐藏进度条。
  // 若期间又开始了新的检查，clearCheckTimers 会先清掉这个隐藏定时器。
  function finishProgress() {
    clearCheckTimers();
    setCheckProgress(100);
    setCheckStage("检查完成");
    checkHideTimer.current = window.setTimeout(() => {
      setChecking(false);
      setCheckProgress(0);
    }, 500);
  }
  const [error, setError] = useState<string | null>(null);
  const [compositionEditor, setCompositionEditor] = useState<{
    fabric: string;
    care: string;
  } | null>(null);
  const [compositionError, setCompositionError] = useState<string | null>(null);
  const [fixDialog, setFixDialog] = useState<{
    check: ComplianceCheck;
    text: string;
  } | null>(null);
  const [fixDialogError, setFixDialogError] = useState<string | null>(null);
  const [fixSuggesting, setFixSuggesting] = useState(false);
  const [compositionSuggesting, setCompositionSuggesting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    // 首次加载：产品与文案列表并发。
    // 选择当前版本的优先级：服务端 active_generation_id > sessionStorage 记录 > 列表第一条。
    // 选定后写回 sessionStorage，保证第 5 步/套图页看到同一版本。
    Promise.all([getProduct(id), listGenerations(id)])
      .then(([nextProduct, generations]) => {
        if (cancelled) return;
        const preferredId =
          nextProduct.active_generation_id ??
          getSelectedGenerationId(nextProduct.id);
        const nextGeneration =
          generations.find((item) => item.id === preferredId) ??
          generations[0] ??
          null;
        setProduct(nextProduct);
        setGeneration(nextGeneration);
        setContent(nextGeneration ? cloneContent(nextGeneration.content) : null);
        if (nextGeneration) {
          setSelectedGenerationId(nextProduct.id, nextGeneration.id);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载失败");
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
    // 自动整篇检查：generation 变化（切换版本/首次加载）时触发。
    // 两个细节：
    // - skipNextCheck：修正单条规则后我们已经手动合并了结果，不应再整篇覆盖；
    // - cancelled + timers 清理：切换版本时旧请求的结果不能写进新版本的状态。
    // 409 通常表示上游门禁未满足（如未确认属性），通过 onBlocked 让父页面提示。
    if (!generation) return;
    if (skipNextCheck.current) {
      skipNextCheck.current = false;
      return;
    }
    let cancelled = false;
    // 换版本/重建后必须先把旧版本的结果清掉：否则检查期间会继续展示
    // 上一版的 skipped/通过明细，看起来像“新市场已经被判通过”。
    setCompliance(null);
    setChecking(true);
    setCheckFailed(false);
    setCheckProgress(6);
    setCheckStage("读取文案与尺码表");
    const timers = [
      window.setTimeout(() => {
        if (!cancelled) {
          setCheckProgress(32);
          setCheckStage("AI 逐项语义判定");
        }
      }, 600),
      window.setTimeout(() => {
        if (!cancelled) {
          setCheckProgress(64);
          setCheckStage("核对尺码/原产地/功效");
        }
      }, 2400),
      window.setTimeout(() => {
        if (!cancelled) {
          setCheckProgress(88);
          setCheckStage("汇总风险与修改建议");
        }
      }, 5000),
    ];
    checkCompliance(generation.id)
      .then((result) => {
        if (!cancelled) {
          setCheckFailed(false);
          setCompliance(result);
          if (result.export_allowed) onRefresh?.();
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          if (err instanceof ApiError && err.status === 409) {
            onBlocked?.(err.message);
          }
          setCheckFailed(true);
          setError(err instanceof Error ? err.message : "合规检查失败");
        }
      })
      .finally(() => {
        if (cancelled) return;
        timers.forEach((timer) => window.clearTimeout(timer));
        setCheckProgress(100);
        setCheckStage("检查完成");
        checkHideTimer.current = window.setTimeout(() => {
          setChecking(false);
          setCheckProgress(0);
        }, 500);
      });
    return () => {
      cancelled = true;
      timers.forEach((timer) => window.clearTimeout(timer));
    };
  }, [generation, onRefresh, onBlocked]);

  // 展示用派生值；未检查完成时用 0/— 占位，避免闪出错误数字。
  const activeChecks = compliance?.checks ?? [];
  const platformChecks = compliance?.platform_checks ?? [];
  const platformSources = compliance?.rule_sources ?? [];
  const warnings = compliance?.counts.warn ?? 0;
  const highs = compliance?.counts.high ?? 0;
  const score = compliance?.score ?? 0;
  const displayScore = compliance ? score : "—";
  const displayCount = compliance ? activeChecks.length : "—";
  // t84：export_allowed 是后端最终闸门（非 TikTok 只看通用；TikTok 还要求平台规则通过）。
  // 不能再把平台规则当“附加提示”，否则通用 100 分时页面会误显示“可导出”，实际导出返回 409。
  const exportAllowed = compliance?.export_allowed ?? false;
  const isTikTok = generation?.platform === "tiktok";
  const platformScore = compliance?.platform_score ?? null;
  const platformSkipped = compliance?.rules_skipped?.length ?? 0;
  const platformApplied = compliance?.rules_applied?.length ?? platformChecks.length;
  // 通用 8 条是否全过：自动保存必须看它，不能看 export_allowed（TikTok 可能被平台规则单独阻断）。
  const genericPassed = Boolean(compliance) && warnings === 0 && highs === 0;
  // 平台未通过/阻断 skipped/人工复核字段都直接取后端字段，不靠分数推断：
  // 平台分可能很高但同时存在“缺数据/未实现”类 skipped，必须按后端字段展示阻断原因。
  const platformBlockingSkipped = compliance?.platform_blocking_skipped ?? [];
  const platformFailedChecks = platformChecks.filter(
    (check) => check.level === "warn" || check.level === "high",
  );
  const platformFallback = Boolean(compliance?.platform_fallback);
  // t88：未选目标市场时后端返回 platform_error，平台规则不会运行，导出一定 409；
  // 这不是“待检查”，必须作为平台阻断/前置错误展示，不能让用户误以为等一等就好。
  const platformError = compliance?.platform_error ?? null;
  // t89：只有“缺数据/未实现/平台规则失败/规则未加载”才是硬阻断；
  // 纯 manual-only skipped 走人工确认，不再把 platform_export_allowed===false 一律当硬阻断。
  const platformBlocked =
    isTikTok &&
    Boolean(compliance) &&
    (platformFallback ||
      Boolean(platformError) ||
      platformBlockingSkipped.length > 0 ||
      platformFailedChecks.length > 0);
  const manualReviewRequired = Boolean(compliance?.manual_review_required);
  const manualFields = compliance?.manual_fields ?? [];
  const manualReviewRuleIds = compliance?.manual_review_rule_ids ?? [];
  const manualReviewPendingRuleIds = compliance?.manual_review_pending_rule_ids ?? [];
  const manualReviewConfirmed = compliance?.manual_review_confirmed === true;
  // 仅人工复核类 skipped：平台自动规则通过，但还有规则未逐条确认 → 导出仍 409。
  // 标注为“待人工确认”，页面与第 6 步都用它区分“平台未通过”和“等人确认”。
  const manualReviewPending =
    isTikTok &&
    Boolean(compliance) &&
    !platformBlocked &&
    manualReviewRuleIds.length > 0 &&
    (!manualReviewConfirmed || manualReviewPendingRuleIds.length > 0);
  // 后端一定给 manual_review_warning；这里保留兜底拼接，避免旧响应时 warning 空白。
  const manualReviewWarning =
    compliance?.manual_review_warning ??
    (manualReviewRequired
      ? `人工复核项未自动验证：${manualFields.join("、")}（需人工确认；导出仅代表通用 8 条与平台可自动判定规则通过）。`
      : "");
  // t89：多材质未分层时 COMPOSITION-003 是 warn；单独给出醒目提示，
  // 避免淹没在平台规则明细里，同时提示“不是通过、不影响通用 8 条”。
  const compositionWarning = platformChecks.find(
    (check) => check.rule_id === "TIKTOK-COMPOSITION-003" && check.level === "warn",
  );
  const platformState:
    | "pending"
    | "blocked"
    | "manual"
    | "manual-confirmed"
    | "pass" = !isTikTok
    ? "pending"
    : !compliance
      ? "pending"
      : platformBlocked
        ? "blocked"
        : manualReviewPending
          ? "manual"
          : manualReviewRequired
            ? "manual-confirmed"
            : "pass";
  const currentPlatform = platformLabel(compliance?.platform ?? generation?.platform);
  // t76：skipped 原因与“本市场不适用”的规则 id。两者都不是通过，
  // 所以不能从 platformChecks 的“通过”徽章推断，必须单独展示。
  const skippedDetails = compliance?.rules_skipped_details ?? [];
  const notApplicableRules = compliance?.rules_not_applicable ?? [];
  // 阻断 skipped 的完整原因（缺哪些 data_id、为什么人工未提供）在 rules_skipped_details 里；
  // platform_blocking_skipped 只有 rule_id，所以要按 rule_id 关联明细，避免只显示一串编号。
  const blockingSkippedDetails = platformBlockingSkipped.map((ruleId) => ({
    ruleId,
    detail: skippedDetails.find((item) => item.rule_id === ruleId),
  }));
  // t82：把 skipped 明细按后端 manual_fields/reason 分成三类，供汇总与分组展示。
  const skippedGroups = SKIPPED_KIND_ORDER.map((kind) => ({
    kind,
    meta: SKIPPED_KIND_META[kind],
    items: skippedDetails.filter((detail) => skippedKindOf(detail) === kind),
  }));
  const skippedKindCounts: Record<SkippedKind, number> = {
    manual: skippedGroups[0].items.length,
    missing: skippedGroups[1].items.length,
    unimplemented: skippedGroups[2].items.length,
  };
  const productRegion = product?.market_region ?? "GLOBAL";
  const checkedRegion = compliance?.market_region ?? productRegion;
  // generation 带市场快照：老样衣的目标市场改过之后，旧版本仍按旧市场检查，
  // 这里明确提示不一致，并引导重新生成文案（新快照）而不是误以为重新检查即可。
  const regionMismatch = Boolean(compliance && checkedRegion !== productRegion);
  // t95：OCR/视觉规则的证据来源派生值。缺失或低置信只展示“未判定/需人工复核”，
  // 不改变后端 level，也不影响通用 8 条导出闸门。
  const evidenceVisual =
    product?.visual_analysis && typeof product.visual_analysis === "object"
      ? product.visual_analysis
      : null;
  const visualEvidence = visualEvidenceState(evidenceVisual);
  const effectiveOcrText = (product?.ocr_text ?? "").trim();

  // 自动保存修正后的文案：
  // - 仅在通用 8 条全过（genericPassed）时写 sessionStorage 与服务端，避免保存半成品；
  // - t84：不能等 export_allowed——TikTok 平台阻断时它一直是 false，
  //   若也拦住保存，用户刚改好的通用修正文案会丢，下一次检查仍看到旧文案；
  // - savedContentRef 记录已保存的 generationId，防止每次渲染重复 PATCH；
  // - sessionStorage 供第 6 步套图页读取“合规修正后的正文”，服务端保存失败时清除标记以便重试。
  const savedContentRef = useRef<string | null>(null);

  useEffect(() => {
    if (!product || !generation || !content || !genericPassed) return;
    window.sessionStorage.setItem(
      `bugu:compliance:${product.id}`,
      JSON.stringify({ generationId: generation.id, content }),
    );
    if (savedContentRef.current === generation.id) return;
    savedContentRef.current = generation.id;
    saveGenerationContent(generation.id, content).catch(() => {
      savedContentRef.current = null;
    });
  }, [content, genericPassed, generation, product]);
  const pending = warnings + highs;

  // 单条规则复检后，把它合并回整篇结果：
  // counts 重新统计，score 用固定公式（warn 扣 6、high 扣 15）。
  // 本地合并只用于 checks 展示，真正闸门以 commitCompliance 返回的完整结果为准，
  // 因此保留原 export_allowed，避免 TikTok 平台阻断时被本地误改成 true。
  function mergeCheck(prev: ComplianceResult, updated: ComplianceCheck): ComplianceResult {
    const checks = prev.checks.map((item) =>
      item.rule_id === updated.rule_id ? updated : item,
    );
    const counts = checks.reduce(
      (acc, item) => {
        acc[item.level] += 1;
        return acc;
      },
      { pass: 0, warn: 0, high: 0 } as Record<ComplianceCheck["level"], number>,
    );
    return {
      ...prev,
      checks,
      counts,
      score: Math.max(0, 100 - counts.warn * 6 - counts.high * 15),
      export_allowed: prev.export_allowed,
      checked_at: new Date().toISOString(),
    };
  }

  // 判断文本是否含中文：只有“目标语言不是中文 + 输入是中文”时才需要翻译，
  // 否则直接把原文写回，省一次模型调用。
  const CHINESE = /[\u4e00-\u9fff]/;

  // 每条规则的确定性兜底文案：AI 建议失败时仍有一个可编辑的起点。
  // rule_id 与后端规则一一对应；没匹配到就返回空串，让用户自己写。
  function defaultFixText(check: ComplianceCheck) {
    // 裤装（女裤/男裤）尺码表都量腰围/臀围；文胸才用下胸围/上胸围。
    const isPants =
      product?.garment_type === "women_panty" || product?.garment_type === "men_panty";
    return check.rule_id === "SIZE_CHART"
      ? isPants
        ? "亚洲尺码，购买前请测量腰围和臀围（cm），并按尺码表选择。"
        : "亚洲尺码，购买前请测量下胸围和上胸围（cm），并按尺码表选择。"
      : check.rule_id === "ORIGIN"
        ? "中国广东普宁制造。"
        : check.rule_id === "CLAIM_EFFICACY"
          ? "舒适承托，日常穿着不勒不闷。"
          : check.rule_id === "ABSOLUTE"
            ? "普宁工厂直供，品质稳定。"
            : check.rule_id === "PROMO"
              ? "常规款，长期在售。"
              : "";
  }

  // 打开修正框时先展示兜底文案，再异步请求 AI 建议覆盖。
  // 用 rule_id 校验回填对象仍是当前规则，防止用户快速切换规则时建议串台。
  // 建议失败静默保留兜底文案 —— 运营仍可手改，不阻塞流程。
  async function openFixDialog(check: ComplianceCheck) {
    if (!generation) return;
    setFixDialogError(null);
    setFixDialog({ check, text: defaultFixText(check) });
    setFixSuggesting(true);
    try {
      const suggestion = await suggestComplianceFix(
        generation.id,
        check.rule_id,
        check.message,
        check.suggestion,
      );
      setFixDialog((current) =>
        current && current.check.rule_id === check.rule_id
          ? { ...current, text: suggestion.text || current.text }
          : current,
      );
    } catch {
      // Keep the deterministic default; the operator can still edit it.
    } finally {
      setFixSuggesting(false);
    }
  }

  // 中文→目标语言翻译；非中文或目标就是中文时短路。
  // 返回 trim 后的文本，调用方负责把它写进 content。
  async function toTargetLanguage(text: string) {
    if (!generation || !text.trim()) return text.trim();
    if (generation.language === "zh" || !CHINESE.test(text)) return text.trim();
    const result = await translateText(text, generation.language);
    return result.text.trim();
  }

  function appendDescription(next: GenerationContent, text: string) {
    const value = text.trim();
    if (!value) return;
    if (!next.description.includes(value)) {
      next.description += `\n\n${value}`;
    }
  }

  function softenClaim(next: GenerationContent) {
    const soften = (value: string) =>
      value
        .replace(/jelly-strip support lifts/gi, "Jelly-strip support holds")
        .replace(/supportive lift/gi, "supportive fit")
        .replace(/push[- ]?up/gi, "supportive")
        .replace(/\blifts\b/gi, "holds")
        .replace(/\blifting\b/gi, "supporting")
        .replace(/\blift\b/gi, "support")
        .replace(/聚拢/g, "舒适承托");
    next.title = soften(next.title);
    next.description = soften(next.description);
    next.bullets = next.bullets.map(soften);
    next.keywords = next.keywords.map(soften);
  }

  function removeAbsolute(next: GenerationContent) {
    const clean = (value: string) =>
      value
        .replace(/best seller/gi, "Top-rated")
        .replace(/no\.?\s*1/gi, "Top-rated")
        .replace(/100%/g, "high coverage");
    next.title = clean(next.title);
    next.description = clean(next.description);
    next.bullets = next.bullets.map(clean);
  }

  function removePromo(next: GenerationContent) {
    const clean = (value: string) =>
      value
        .replace(/last chance:\s*/gi, "")
        .replace(/30% off/gi, "limited-time offer");
    next.title = clean(next.title);
    next.description = clean(next.description);
    next.bullets = next.bullets.map(clean);
  }

  // 把“用户填写的修正”应用到整篇文案：
  // - 功效类：把 lift/push-up/聚拢 等绝对化措辞换成保守表达；
  // - 绝对化用语：best seller/no.1/100% 替换；
  // - 促销类：去掉 last chance/30% off；
  // 最后把翻译后的修正文本追加到 description，确保修正内容真的进入正文。
  function applyRuleFix(
    current: GenerationContent,
    check: ComplianceCheck,
    translated: string,
  ) {
    const next = cloneContent(current);
    if (check.rule_id === "CLAIM_EFFICACY") softenClaim(next);
    if (check.rule_id === "ABSOLUTE") removeAbsolute(next);
    if (check.rule_id === "PROMO") removePromo(next);
    appendDescription(next, translated);
    return next;
  }

  // 单条规则修正的完整链路（顺序不能乱）：
  // 1) 翻译用户输入；
  // 2) saveGenerationContent(..., false) 保存但不重新触发合规；
  // 3) skipNextCheck=true 阻止上面的自动检查覆盖；
  // 4) checkComplianceItem 只复检本项；
  // 5) mergeCheck 合并 + commitCompliance 落库；
  // 6) onRefresh 让父页面更新 workflow。
  // 若复检仍未通过，保留弹窗并提示具体原因，用户可继续改。
  async function saveFixDialog() {
    if (!fixDialog || !generation || !content) return;
    const raw = fixDialog.text.trim();
    if (!raw) {
      setFixDialogError("请填写修正内容。");
      return;
    }
    const check = fixDialog.check;
    setSavingFix(true);
    setFixDialogError(null);
    startProgress("翻译修正内容");
    try {
      const translated = await toTargetLanguage(raw);
      const next = applyRuleFix(content, check, translated);
      const saved = await saveGenerationContent(generation.id, next, false);
      setCheckStage("只复检本项");
      skipNextCheck.current = true;
      setGeneration(saved);
      setContent(cloneContent(saved.content));
      const updated = await checkComplianceItem(generation.id, check.rule_id);
      if (!compliance) throw new Error("合规结果尚未加载，请先重新检查");
      const merged = mergeCheck(compliance, updated);
      const committed = await commitCompliance(
        generation.id,
        merged.checks,
        check.rule_id,
      );
      setCompliance(committed);
      if (product) setSelectedGenerationId(product.id, generation.id);
      setGeneration((prev) =>
        prev ? { ...prev, compliance_score: committed.score } : prev,
      );
      onRefresh?.();
      if (updated && updated.level !== "pass") {
        setFixDialogError(`已保存，但该规则仍未通过：${updated.message}`);
        return;
      }
      setFixDialog(null);
    } catch (err: unknown) {
      setFixDialogError(err instanceof Error ? err.message : "保存失败");
    } finally {
      finishProgress();
      setSavingFix(false);
    }
  }

  // 成分/洗护专用弹窗：默认值来自商品属性或当前文案，AI 建议失败时保留默认值。
  async function openCompositionFix() {
    if (!content || !generation) return;
    setCompositionError(null);
    setCompositionEditor({
      fabric: fabricForFix(product, content),
      care:
        content.care.trim() ||
        "Hand wash cold · Do not bleach · Line dry",
    });
    setCompositionSuggesting(true);
    try {
      const suggestion = await suggestComplianceFix(
        generation.id,
        "COMPOSITION",
        "缺少成分比例或洗护说明。",
        "补充纤维名称与百分比，并写清洗护方式。",
      );
      setCompositionEditor((current) =>
        current
          ? {
              fabric: suggestion.fabric || current.fabric,
              care: suggestion.care || current.care,
            }
          : current,
      );
    } catch {
      // Keep the existing values.
    } finally {
      setCompositionSuggesting(false);
    }
  }

  // 成分修正与单条规则类似，但多两步校验：
  // - 成分必须含百分比（\d+%）；
  // - 洗护不能为空；
  // 通过后才保存 → 只复检 COMPOSITION → 合并提交。
  async function saveCompositionFix() {
    if (!compositionEditor || !generation || !content) return;
    setSavingFix(true);
    setCompositionError(null);
    startProgress("翻译成分与洗护");
    try {
      const [fabric, care] = await Promise.all([
        toTargetLanguage(compositionEditor.fabric),
        toTargetLanguage(compositionEditor.care),
      ]);
      if (!/\d+\s*%/.test(fabric)) {
        setCompositionError("成分需要包含纤维百分比，例如 Nylon 82% / Spandex 18%。");
        return;
      }
      if (!care) {
        setCompositionError("请填写洗护说明。");
        return;
      }
      const next = cloneContent(content);
      next.fabric = fabric;
      next.care = care;
      const saved = await saveGenerationContent(generation.id, next, false);
      setCheckStage("只复检本项");
      skipNextCheck.current = true;
      setGeneration(saved);
      setContent(cloneContent(saved.content));
      const updated = await checkComplianceItem(generation.id, "COMPOSITION");
      if (!compliance) throw new Error("合规结果尚未加载，请先重新检查");
      const merged = mergeCheck(compliance, updated);
      const committed = await commitCompliance(
        generation.id,
        merged.checks,
        "COMPOSITION",
      );
      setCompliance(committed);
      if (product) setSelectedGenerationId(product.id, generation.id);
      setGeneration((prev) =>
        prev ? { ...prev, compliance_score: committed.score } : prev,
      );
      onRefresh?.();
      if (updated && updated.level !== "pass") {
        setCompositionError(`已保存，但成分/洗护仍未通过：${updated.message}`);
        return;
      }
      setCompositionEditor(null);
    } catch (err: unknown) {
      setCompositionError(err instanceof Error ? err.message : "保存失败");
    } finally {
      finishProgress();
      setSavingFix(false);
    }
  }

  // 手动“重新检查”：整篇重跑，成功后替换 compliance；
  // 409 交给 onBlocked，失败时保留旧结果并显示错误（checkFailed 控制“重试检查”按钮）。
  async function recheck() {
    if (!generation || checking) return;
    setError("");
    setCheckFailed(false);
    startProgress("重新读取文案");
    try {
      const result = await checkCompliance(generation.id);
      setCompliance(result);
    } catch (err: unknown) {
      if (err instanceof ApiError && err.status === 409) {
        onBlocked?.(err.message);
      }
      setCheckFailed(true);
      setError(err instanceof Error ? err.message : "重新检查失败");
    } finally {
      finishProgress();
    }
  }

  if (loading) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
          正在检查合规…
        </div>
      </div>
    );
  }

  if (!product || !generation || !content) {
    return (
      <div className="text-[#1f2a2a]">
        <div className="mx-auto max-w-6xl px-6 py-16">
          <p className="text-sm text-[#9a6512]">
            {error ?? "还没有生成内容，先去内容工厂生成一版 listing。"}
          </p>
          <Link
            className="mt-4 inline-block rounded-xl bg-[#0f6b5c] px-4 py-2 text-sm font-semibold text-white"
            href={product ? `/products/${product.id}?step=3` : "/upload"}
          >
            去内容工厂
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="text-[#1f2a2a]">

      <section className="mx-auto max-w-6xl px-6 py-10">
        <ProductNav
          garmentType={product.garment_type ?? "bra"}
          title={product.title}
          sku={product.sku}
          status={product.status}
          marketRegion={product.market_region}
          actions={
            <>
              <button
                className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-1.5 text-xs font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                disabled={checking}
                onClick={recheck}
                type="button"
              >
                {checking ? "检查中…" : "重新检查"}
              </button>
            </>
          }
        />

        <div className="mb-4 flex flex-wrap items-center gap-2 text-[11px] text-[#8a9a9a]">
          <span>{currentPlatform}</span>
          <span>·</span>
          <span>目标市场 {marketRegionLabel(checkedRegion)}</span>
          <span>·</span>
          <span>{generation.language}</span>
          <span>·</span>
          <span>{generation.variant}</span>
          {compliance ? (
            <>
              <span>·</span>
              <span title={compliance.rules_version}>{compliance.rules_version}</span>
            </>
          ) : null}
        </div>

        {checking ? (
          <div className="mb-4 rounded-xl border border-[#d9e2e0] bg-white px-4 py-3">
            <div className="flex items-center justify-between text-[11px]">
              <span className="font-medium text-[#0f6b5c]">{checkStage}</span>
              <span className="tabular-nums text-[#5b6b6b]">{checkProgress}%</span>
            </div>
            <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-[#e6eeeb]">
              <div
                className="h-full rounded-full bg-[#0f6b5c] transition-all duration-500"
                style={{ width: `${checkProgress}%` }}
              />
            </div>
          </div>
        ) : null}

        {regionMismatch ? (
          <div className="mb-4 rounded-lg border border-[#efd3a3] bg-[#fdf6e9] px-3 py-2 text-[11px] leading-5 text-[#9a6512]">
            本次合规结果按 <b>{marketRegionLabel(checkedRegion)}</b> 市场检查，但样衣目标市场是{" "}
            <b>{marketRegionLabel(productRegion)}</b>。合规会沿用文案版本生成时的市场快照，请在内容工厂“重新生成”一版文案后再检查（重新检查不会改变旧版本的快照）。
          </div>
        ) : null}

        {error ? (
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
            <span>{error}</span>
            {checkFailed ? (
              <button
                className="rounded-md border border-[#e5c48c] bg-white px-2.5 py-1 text-[11px] font-medium text-[#9a6512] hover:border-[#c8912f]"
                onClick={recheck}
                type="button"
              >
                重试检查
              </button>
            ) : null}
          </div>
        ) : null}

        {compliance ? (
          <section className="mb-4 rounded-2xl border border-[#e1e9e6] bg-white p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold">合规结论</h2>
                <p className="mt-1 text-[10px] text-[#5b6b6b]">
                  规则版本 {compliance.rules_version} · 目标市场{" "}
                  {marketRegionLabel(checkedRegion)} · 检查于{" "}
                  {new Date(compliance.checked_at).toLocaleString("zh-CN")}
                </p>
              </div>
              <span className="rounded-full border border-[#d9e2e0] bg-[#f7faf9] px-2 py-0.5 text-[10px] text-[#5b6b6b]">
                {currentPlatform}
              </span>
            </div>
            <div className="mt-3 grid gap-3 md:grid-cols-2">
              <div className="rounded-xl border border-[#cfe0da] bg-[#f4faf7] px-4 py-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-[#0f6b5c]">通用合规</span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[9px] font-semibold text-white ${
                      exportAllowed
                        ? "bg-[#0f6b5c]"
                        : isTikTok && genericPassed
                          ? "bg-[#c8912f]"
                          : "bg-[#b3412f]"
                    }`}
                  >
                    {exportAllowed
                      ? "可导出"
                      : isTikTok && genericPassed
                        ? platformBlocked
                          ? "平台阻断"
                          : manualReviewPending
                            ? "待人工确认"
                            : "平台阻断"
                        : "不可导出"}
                  </span>
                </div>
                <p className="mt-1 text-lg font-bold text-[#0f6b5c]">{displayScore} 分</p>
                <p className="mt-1 text-[10px] leading-5 text-[#5b6b6b]">
                  {isTikTok
                    ? "通用 8 条是基础闸门；TikTok 还要求平台规则通过且无阻断 skipped 才能导出，见下方“导出闸门”。"
                    : "导出闸门只看通用 8 条规则；下方平台规则是附加报告，不改变此分数。"}
                </p>
              </div>
              <div
                className={`rounded-xl border px-4 py-3 ${
                  isTikTok && platformState === "blocked"
                    ? "border-[#ecc5bd] bg-[#fbeae6]"
                    : isTikTok &&
                        (platformState === "manual" || platformState === "manual-confirmed")
                      ? "border-[#efd3a3] bg-[#fdf6e9]"
                      : "border-[#d9e2e0] bg-[#f7faf9]"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold">
                    {isTikTok ? `${currentPlatform} 平台规则（参与导出闸门）` : "平台规则"}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[9px] font-semibold ${
                      isTikTok
                        ? platformState === "blocked"
                          ? "bg-[#b3412f] text-white"
                          : platformState === "manual" || platformState === "manual-confirmed"
                            ? "bg-[#c8912f] text-white"
                            : platformState === "pass"
                              ? "bg-[#0f6b5c] text-white"
                              : "bg-[#e6eeeb] text-[#5b6b6b]"
                        : "bg-[#e6eeeb] text-[#5b6b6b]"
                    }`}
                  >
                    {isTikTok
                      ? platformState === "blocked"
                        ? "未通过"
                        : platformState === "manual"
                          ? "待人工确认"
                          : platformState === "manual-confirmed"
                            ? "人工复核已确认"
                            : platformState === "pass"
                            ? "已通过"
                            : "待检查"
                      : "待接入"}
                  </span>
                </div>
                {isTikTok ? (
                  <>
                    <p className="mt-1 text-lg font-bold">
                      {platformScore ?? "—"} 分
                      <span className="ml-2 text-[10px] font-normal text-[#5b6b6b]">
                        已判 {platformApplied} 项 · 未判定 {platformSkipped} 项
                      </span>
                    </p>
                    <p className="mt-1 text-[10px] leading-5 text-[#5b6b6b]">
                      {platformState === "blocked"
                        ? platformError
                          ? `TikTok 平台规则尚未运行：${platformError}（请先选择目标市场/重新生成文案后再检查）。`
                          : `导出闸门未通过：${platformBlockingSkipped.length} 项阻断 skipped、${platformFailedChecks.length} 项平台规则未通过，原因见下方“导出闸门”。`
                        : platformState === "manual"
                          ? `平台自动判定已通过；还有 ${manualReviewRuleIds.length} 项人工复核待确认，逐条确认前导出会被 409 拒绝（见下方“人工复核确认”）。`
                          : platformState === "manual-confirmed"
                            ? "平台自动判定已通过；人工复核项已全部确认，可导出并附带 warning（见下方）。"
                            : platformState === "pass"
                              ? "平台规则已通过：无未通过项、无阻断 skipped，可导出。"
                              : "正在等待平台规则检查结果。"}
                    </p>
                  </>
                ) : (
                  <p className="mt-1 text-[10px] leading-5 text-[#5b6b6b]">
                    通用规则（平台官方规则待接入）。当前展示的是通用 8 条规则。
                  </p>
                )}
              </div>
            </div>
          </section>
        ) : null}

        {isTikTok && compliance ? (
          <section className="mb-4 rounded-2xl border border-[#e1e9e6] bg-white p-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold">导出闸门：TikTok 平台规则（t84 硬闸门 + t89 人工确认）</h2>
                <p className="mt-1 text-[10px] leading-5 text-[#5b6b6b]">
                  后端导出接口会重新校验通用 8 条、平台规则与人工确认记录；以下为会被 409 拒绝的原因与人工复核提示。
                  目标市场 {marketRegionLabel(checkedRegion)} · 规则版本 {compliance.rules_version}
                </p>
              </div>
              <span
                className={`rounded-full px-2 py-0.5 text-[9px] font-semibold text-white ${
                  exportAllowed
                    ? manualReviewRequired
                      ? "bg-[#c8912f]"
                      : "bg-[#0f6b5c]"
                    : "bg-[#b3412f]"
                }`}
              >
                {exportAllowed
                  ? manualReviewRequired
                    ? "可导出 · 已确认人工复核"
                    : "可导出"
                  : manualReviewPending && genericPassed
                    ? "待人工确认 · 导出将被 409 拒绝"
                    : "导出将被 409 拒绝"}
              </span>
            </div>

            {!exportAllowed ? (
              <div className="mt-3 rounded-xl border border-[#ecc5bd] bg-[#fbeae6] px-4 py-3 text-[10px] leading-5 text-[#7a2a1e]">
                <p className="text-xs font-semibold">平台未通过 / 阻断 skipped 的原因</p>
                <ul className="mt-1 list-disc space-y-1 pl-4">
                  {platformError ? (
                    <li>
                      <b>平台规则未运行：</b>
                      {platformError}（未选目标市场 / 规则数据未加载时无法做平台合规判定，导出会被 409 拒绝）。
                    </li>
                  ) : null}
                  {platformFallback ? (
                    <li>TikTok 平台规则数据未加载，无法完成平台合规检查（platform_fallback=true）。</li>
                  ) : null}
                  {!genericPassed ? (
                    <li>
                      通用规则仍有 {pending} 项未通过（高风险 {highs} · 待修正 {warnings}），需先在上方检查清单修正。
                    </li>
                  ) : null}
                  {platformFailedChecks.map((check) => (
                    <li key={check.rule_id}>
                      <b>{check.rule_id}</b>（{LEVEL_STYLE[check.level].label} / {check.level}）：{check.message}
                    </li>
                  ))}
                  {blockingSkippedDetails.map(({ ruleId, detail }) => (
                    <li key={ruleId}>
                      <b>{ruleId}</b>（blocking skipped）：
                      {detail?.missing_fields?.length
                        ? `缺少数据 ${detail.missing_fields
                            .map(
                              (field) =>
                                `${detail.missing_field_labels?.[field] ?? dataFieldLabel(field)}（${field}）`,
                            )
                            .join("、")}`
                        : "未列出缺失字段（见下方平台规则明细）"}
                      {detail?.detail ? `；${detail.detail}` : ""}
                    </li>
                  ))}
                  {platformBlockingSkipped.length > 0 &&
                  blockingSkippedDetails.every((item) => !item.detail) ? (
                    <li>阻断 skipped：{platformBlockingSkipped.join("、")}</li>
                  ) : null}
                  {manualReviewPending ? (
                    <li>
                      <b>人工复核未全部确认：</b>
                      {(manualReviewPendingRuleIds.length > 0
                        ? manualReviewPendingRuleIds
                        : manualReviewRuleIds
                      ).join("、")}
                      。仅“人工复核类 skipped”需逐条勾选确认后才能导出；确认不改变合规分，也不代表规则自动通过。
                    </li>
                  ) : null}
                </ul>
              </div>
            ) : (
              <div className="mt-3 rounded-xl border border-[#cfe0da] bg-[#f4faf7] px-4 py-3 text-[10px] leading-5 text-[#0f6b5c]">
                {manualReviewRequired
                  ? "平台规则与人工复核确认均已通过：无未通过项、无阻断 skipped、人工复核项已全部确认，可以导出素材包（导出附带 warning）。"
                  : "平台规则已通过：无未通过项、无阻断 skipped，可以导出素材包。"}
              </div>
            )}

            {compositionWarning ? (
              <div className="mt-3 rounded-xl border border-[#efd3a3] bg-[#fffaf1] px-4 py-3 text-[10px] leading-5 text-[#8a5a0a]">
                <p className="text-xs font-semibold">多材质提示（TIKTOK-COMPOSITION-003 · 需修改）</p>
                <p className="mt-1">{compositionWarning.message}</p>
                {compositionWarning.suggestion ? (
                  <p className="mt-0.5 text-[#5b6b6b]">{compositionWarning.suggestion}</p>
                ) : null}
              </div>
            ) : null}

            {manualReviewRequired ? (
              <div className="mt-3 rounded-xl border border-[#efd3a3] bg-[#fdf6e9] px-4 py-3 text-[10px] leading-5 text-[#8a5a0a]">
                <p className="text-xs font-semibold">
                  {manualReviewPending
                    ? "人工复核 warning（未自动验证；逐条确认前导出会被 409 拒绝）"
                    : manualReviewConfirmed
                      ? "人工复核 warning（已全部确认；导出会附带 warning）"
                      : "人工复核 warning（不阻断导出，但未自动验证，需人工确认）"}
                </p>
                <p className="mt-1">{manualReviewWarning}</p>
                {manualFields.length > 0 ? (
                  <div className="mt-2">
                    <span className="font-medium">manual_fields：</span>
                    <span className="flex flex-wrap gap-1">
                      {manualFields.map((field) => (
                        <span
                          className="inline-flex items-center gap-1 rounded border border-[#efd3a3] bg-white px-1.5 py-0.5 text-[9px]"
                          key={field}
                          title={field}
                        >
                          {dataFieldLabel(field)}
                          <span className="text-[#9a6512]">（{field}）</span>
                        </span>
                      ))}
                    </span>
                  </div>
                ) : null}
                {manualReviewRuleIds.length > 0 ? (
                  <div className="mt-2">
                    <span className="font-medium">manual_review_rule_ids：</span>
                    <span className="break-all">{manualReviewRuleIds.join("、")}</span>
                  </div>
                ) : null}
              </div>
            ) : null}

            {generation ? (
              <ManualReviewPanel
                compliance={compliance}
                generationId={generation.id}
                onRefreshed={(fresh) => {
                  setCompliance(fresh);
                  onRefresh?.();
                }}
              />
            ) : null}
          </section>
        ) : null}

        <div className="grid gap-5 lg:grid-cols-[300px_1fr]">
          <div className="space-y-5">
            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6 text-center">
              <div
                className="mx-auto flex h-40 w-40 items-center justify-center rounded-full"
                style={{
                  background: `conic-gradient(#0f6b5c ${score * 3.6}deg, #e6efec 0deg)`,
                }}
              >
                <div className="flex h-32 w-32 flex-col items-center justify-center rounded-full bg-white">
                  <span className="text-4xl font-bold tracking-tight">{displayScore}</span>
                  <span className="mt-1 text-[10px] text-[#5b6b6b]">合规分</span>
                </div>
              </div>
              <h2 className="mt-5 text-base font-semibold">
                {!compliance
                  ? checkFailed
                    ? "检查失败"
                    : checking
                      ? "正在检查…"
                      : "等待检查"
                  : isTikTok
                    ? exportAllowed
                      ? manualReviewRequired
                        ? "可导出（人工复核已确认）"
                        : "合规通过"
                      : manualReviewPending
                        ? "待人工确认"
                        : genericPassed
                          ? "平台规则阻断导出"
                          : `还有 ${pending} 项待修正`
                    : exportAllowed
                      ? "合规通过"
                      : `还有 ${pending} 项待修正`}
              </h2>
              <p className="mt-2 text-xs leading-6 text-[#5b6b6b]">
                {!compliance
                  ? "按右侧提示修正后，分数与预览会同步更新。"
                  : isTikTok
                    ? exportAllowed
                      ? manualReviewRequired
                        ? "通用 8 条与平台自动规则已通过；人工复核项已全部确认，导出将附带人工复核 warning。"
                        : "通用 8 条与 TikTok 平台规则全部通过，可以进入下一步并导出素材包。"
                      : manualReviewPending
                        ? "通用 8 条与平台自动规则已通过；仅人工复核项待逐条确认，确认前导出仍会被后端以 409 拒绝（见下方“人工复核确认”）。"
                        : genericPassed
                          ? "通用 8 条已通过（100 分），但 TikTok 平台规则未通过，导出会被后端以 409 拒绝；请查看下方“导出闸门”原因。"
                          : "按右侧提示修正后，分数与预览会同步更新；通用通过后平台规则才能一起通过。"
                    : exportAllowed
                      ? "高风险为 0，待修正为 0，可以进入下一步文案确认。"
                      : "按右侧提示修正后，分数与预览会同步更新。"}
              </p>
              <div className="mt-4 flex items-center justify-center gap-4 border-t border-[#eef2f0] pt-4 text-[10px] text-[#5b6b6b]">
                <span>人工审核约 30 分钟</span>
                <span>AI 语义判定</span>
              </div>
              <p className="mt-3 text-[10px] text-[#9aa8a5]">
                {isTikTok
                  ? "导出需通用 8 条与 TikTok 平台规则同时通过；人工复核项会要求人工确认，导出时附带 warning。"
                  : "导出以通用合规分为准。"}
              </p>
            </section>

            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold">规则引擎</h2>
                <span className="text-[10px] text-[#9aa8a5]">实时</span>
              </div>
              <div className="mt-4 grid grid-cols-2 gap-3 text-center">
                <div className="rounded-lg bg-[#f7faf9] px-2 py-3">
                  <div className="text-xl font-bold text-[#0f6b5c]">{displayCount}</div>
                  <div className="text-[10px] text-[#5b6b6b]">通用规则</div>
                </div>
                <div className="rounded-lg bg-[#f7faf9] px-2 py-3">
                  <div className="text-xl font-bold text-[#0f6b5c]">
                    {isTikTok ? platformChecks.length : "—"}
                  </div>
                  <div className="text-[10px] text-[#5b6b6b]">平台规则</div>
                </div>
                <div className="rounded-lg bg-[#f7faf9] px-2 py-3">
                  <div className="text-xl font-bold text-[#0f6b5c]">AI</div>
                  <div className="text-[10px] text-[#5b6b6b]">检查耗时</div>
                </div>
                <div className="rounded-lg bg-[#f7faf9] px-2 py-3">
                  <div
                    className="truncate text-[11px] font-bold text-[#c8912f]"
                    title={compliance ? compliance.rules_version : undefined}
                  >
                    {compliance ? compliance.rules_version : "—"}
                  </div>
                  <div className="text-[10px] text-[#5b6b6b]">规则版本</div>
                </div>
              </div>
            </section>

            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold">规则来源</h2>
                <span className="text-[10px] text-[#9aa8a5]">
                  {isTikTok ? `${platformSources.length} 个页面` : "待接入"}
                </span>
              </div>
              {isTikTok ? (
                platformSources.length ? (
                  <div className="mt-3 max-h-56 space-y-3 overflow-auto pr-1">
                    {platformSources.map((source) => (
                      <div key={source.source_url} className="border-b border-[#eef2f0] pb-2 last:border-0">
                        <a
                          className="line-clamp-2 text-[11px] font-medium leading-5 text-[#0f6b5c] hover:underline"
                          href={source.source_url}
                          rel="noopener noreferrer"
                          target="_blank"
                          title={source.source_title}
                        >
                          {source.source_title}
                        </a>
                        <p className="mt-0.5 text-[10px] text-[#8a9a9a]">
                          生效 {source.effective_date || "未标注"} · 覆盖 {source.rule_ids.length} 条规则
                        </p>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="mt-3 text-[10px] leading-5 text-[#5b6b6b]">本次检查没有返回规则来源。</p>
                )
              ) : (
                <p className="mt-3 text-[10px] leading-5 text-[#5b6b6b]">
                  通用规则（平台官方规则待接入）。
                </p>
              )}
            </section>

            <section className="rounded-2xl border border-[#e1e9e6] bg-[#0e1b21] p-6 text-white">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold">
                    {isTikTok ? "导出闸门（通用 + 平台）" : "合规闸门"}
                  </h2>
                  <p className="mt-1 text-[10px] text-white/60">
                    高风险 {compliance ? highs : "—"} · 待修正 {compliance ? warnings : "—"} · 合规分 {displayScore}
                  </p>
                </div>
                <span
                  className={`rounded-full px-3 py-1 text-[10px] font-semibold ${
                    exportAllowed
                      ? "bg-[#0f6b5c] text-white"
                      : "bg-white/10 text-white/60"
                  }`}
                >
                  {isTikTok
                    ? exportAllowed
                      ? "可导出"
                      : "不可导出"
                    : exportAllowed
                      ? "已通过"
                      : "未通过"}
                </span>
              </div>
              <div className="mt-4 grid grid-cols-3 gap-2 text-center text-[10px]">
                <div className="rounded-lg bg-white/10 px-2 py-2">
                  <div className="text-base font-bold">{compliance ? highs : "—"}</div>
                  <div className="text-white/50">高风险</div>
                </div>
                <div className="rounded-lg bg-white/10 px-2 py-2">
                  <div className="text-base font-bold">{compliance ? warnings : "—"}</div>
                  <div className="text-white/50">待修正</div>
                </div>
                <div className="rounded-lg bg-white/10 px-2 py-2">
                  <div className="text-base font-bold">{displayScore}</div>
                  <div className="text-white/50">合规分</div>
                </div>
              </div>
              <p className="mt-4 text-[10px] leading-5 text-white/50">
                {isTikTok
                  ? "TikTok 导出闸门：通用 8 条全部通过 + 平台规则无未通过项 + 无阻断 skipped；人工复核类不阻断，但导出时需人工确认。"
                  : "导出闸门只看通用合规分；高风险项需人工处理。平台规则当前为附加提示，不参与此闸门。"}
              </p>
            </section>
          </div>

          <div className="space-y-5">
            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold">检查清单</h2>
                  <p className="mt-1 text-xs text-[#5b6b6b]">点击右侧按钮编辑，支持中文输入自动翻译。</p>
                </div>
                <span className="text-[10px] text-[#9aa8a5]">
                  {compliance ? new Date(compliance.checked_at).toLocaleString("zh-CN") : ""}
                </span>
              </div>

              <div className="mt-4 divide-y divide-[#eef2f0]">
                {activeChecks.map((check) => {
                  const style = LEVEL_STYLE[check.level];
                  return (
                    <div className="flex flex-col gap-3 py-4 sm:flex-row sm:items-start" key={check.rule_id}>
                      <div className="mt-1 flex items-center gap-2 sm:w-36 sm:shrink-0">
                        <span className={`h-2 w-2 rounded-full ${style.dot}`} />
                        <span className="text-xs font-semibold">{check.category}</span>
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className={`rounded-full border px-2 py-0.5 text-[9px] ${style.badge}`}>
                            {style.label}
                          </span>
                          <span className="rounded-full border border-[#d9e2e0] bg-[#f7faf9] px-2 py-0.5 text-[9px] text-[#5b6b6b]">
                            通用规则
                          </span>
                          <span className="text-[10px] text-[#9aa8a5]">{check.location}</span>
                        </div>
                        <p className="mt-1 text-xs leading-6 text-[#1f2a2a]">{check.message}</p>
                        <p className="mt-0.5 text-[10px] leading-5 text-[#5b6b6b]">{check.suggestion}</p>
                      </div>
                      <div className="sm:w-36 sm:shrink-0 sm:text-right">
                        {check.level !== "pass" ? (
                          <button
                            className={`rounded-lg px-3 py-1.5 text-[10px] font-semibold text-white transition ${
                              check.level === "high"
                                ? "bg-[#b3412f] hover:bg-[#943426]"
                                : "bg-[#c8912f] hover:bg-[#a9771f]"
                            }`}
                            onClick={() =>
                              check.rule_id === "COMPOSITION"
                                ? openCompositionFix()
                                : openFixDialog(check)
                            }
                            type="button"
                          >
                            {check.rule_id === "COMPOSITION"
                              ? "编辑成分/洗护"
                              : "编辑并翻译"}
                          </button>
                        ) : (
                          <span className="text-sm text-[#0f6b5c]">✓</span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>

            {isTikTok ? (
              <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-semibold">TikTok 平台规则明细（参与导出闸门）</h2>
                    <p className="mt-1 text-[10px] leading-5 text-[#5b6b6b]">
                      已判 {platformApplied} 项 · 未判定 {platformSkipped} 项；未判定不是通过：人工复核需确认，缺数据/未实现会阻断导出（409）。
                      OCR / IMAGE / IP 规则还会标出证据来源：AI 提取（含置信度）、人工填写或缺失；低置信/缺失不会计为通过。
                    </p>
                  </div>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[9px] font-semibold text-white ${
                      platformState === "blocked"
                        ? "bg-[#b3412f]"
                        : platformState === "manual"
                          ? "bg-[#c8912f]"
                          : platformState === "pass"
                            ? "bg-[#0f6b5c]"
                            : "bg-[#c8912f]"
                    }`}
                  >
                    {platformState === "blocked"
                      ? "平台规则未通过"
                      : platformState === "manual"
                        ? "人工复核待确认（导出被 409 拒绝）"
                        : platformState === "manual-confirmed"
                          ? "人工复核已确认（可导出）"
                          : platformState === "pass"
                            ? "平台规则已通过"
                            : "平台规则待检查"}
                  </span>
                </div>

                <div className="mt-4 divide-y divide-[#eef2f0]">
                  {platformChecks.map((check) => {
                    const levelStyle = LEVEL_STYLE[check.level];
                    // 防御性处理：后端契约允许 platform_checks 中出现 skipped/不适用项，
                    // 即使 level 仍是 pass，也不能显示成“通过”。
                    const isNotApplicable = check.applicable === false;
                    const isSkipped = check.skipped === true;
                    const style = isNotApplicable
                      ? { dot: "bg-[#9aa8a5]", badge: "border-[#d9e2e0] bg-[#f4f7f6] text-[#5b6b6b]", label: "本市场不适用" }
                      : isSkipped
                        ? { dot: "bg-[#c8912f]", badge: "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]", label: "未判定（skipped）" }
                        : levelStyle;
                    return (
                      <div className="flex flex-col gap-2 py-3 sm:flex-row sm:items-start" key={check.rule_id}>
                        <div className="flex items-center gap-2 sm:w-40 sm:shrink-0">
                          <span className={`h-2 w-2 rounded-full ${style.dot}`} />
                          <span className="text-xs font-semibold">{check.category}</span>
                          <span className="text-[9px] text-[#9aa8a5]">{check.rule_id}</span>
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className={`rounded-full border px-2 py-0.5 text-[9px] ${style.badge}`}>
                              {style.label}
                            </span>
                            <span className="rounded-full border border-[#d9e2e0] bg-[#f7faf9] px-2 py-0.5 text-[9px] text-[#5b6b6b]">
                              {platformLabel(check.platform)}
                            </span>
                            {check.source_url ? (
                              <a
                                className="inline-block max-w-[280px] truncate rounded border border-[#d9e2e0] bg-white px-1.5 py-0.5 align-bottom text-[9px] text-[#0f6b5c] hover:underline"
                                href={check.source_url}
                                rel="noopener noreferrer"
                                target="_blank"
                                title={check.source_title || check.source_url}
                              >
                                来源：{check.source_title || check.source_url} ↗
                              </a>
                            ) : (
                              <span className="text-[9px] text-[#9aa8a5]">来源未标注</span>
                            )}
                            {check.effective_date ? (
                              <span className="text-[9px] text-[#9aa8a5]">生效 {check.effective_date}</span>
                            ) : null}
                            {VISUAL_EVIDENCE_RULES.has(check.rule_id) ? (
                              (() => {
                                const badge = visualEvidenceBadge(visualEvidence);
                                return (
                                  <span
                                    className={`rounded-full border px-2 py-0.5 text-[9px] ${EVIDENCE_BADGE_CLASS[badge.tone]}`}
                                    title={badge.hint}
                                  >
                                    视觉证据：{badge.label}
                                  </span>
                                );
                              })()
                            ) : null}
                            {OCR_EVIDENCE_RULES.has(check.rule_id) ? (
                              (() => {
                                const badge = ocrEvidenceBadge(
                                  effectiveOcrText,
                                  visualEvidence,
                                );
                                return (
                                  <span
                                    className={`rounded-full border px-2 py-0.5 text-[9px] ${EVIDENCE_BADGE_CLASS[badge.tone]}`}
                                    title={badge.hint}
                                  >
                                    OCR 证据：{badge.label}
                                  </span>
                                );
                              })()
                            ) : null}
                          </div>
                          <p className="mt-1 text-xs leading-5 text-[#1f2a2a]">{check.message}</p>
                          <p className="text-[10px] leading-5 text-[#5b6b6b]">{check.suggestion}</p>
                        </div>
                      </div>
                    );
                  })}
                </div>

                {(skippedDetails.length > 0 || notApplicableRules.length > 0) ? (
                  <div className="mt-4 space-y-3 border-t border-[#eef2f0] pt-4">
                    {skippedDetails.length > 0 ? (
                      <div className="space-y-3 rounded-xl border border-[#efd3a3] bg-[#fdf6e9] px-4 py-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-[#9a6512]">
                            未判定规则（skipped · 不计为通过）
                          </span>
                          <span className="text-[10px] text-[#9a6512]">
                            共 {skippedDetails.length} 项
                          </span>
                        </div>
                        <p className="text-[10px] leading-5 text-[#9a6512]">
                          按 {marketRegionLabel(compliance?.market_region ?? checkedRegion)}{" "}
                          市场跳过，分为“缺数据（可补）/ 人工复核 / 未实现”三类，三类都不是通过。
                          人工复核类不阻断 TikTok 导出，但导出时需人工确认并带 warning；缺数据/未实现类会阻断导出（409）。
                        </p>
                        <div className="flex flex-wrap items-center gap-1.5 text-[9px]">
                          {skippedGroups.map((group) => (
                            <span
                              className={`rounded-full border px-2 py-0.5 ${group.meta.badge}`}
                              key={group.kind}
                            >
                              {group.meta.label} {skippedKindCounts[group.kind]} 项
                            </span>
                          ))}
                        </div>
                        {skippedGroups
                          .filter((group) => group.items.length > 0)
                          .map((group) => (
                            <div
                              className={`rounded-lg border px-3 py-2 ${group.meta.panel}`}
                              key={group.kind}
                            >
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span
                                  className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${group.meta.badge}`}
                                >
                                  {group.meta.label} · {group.items.length} 项
                                </span>
                                <span className="text-[10px] leading-5 text-[#7a5a1a]">
                                  {group.meta.hint}
                                </span>
                              </div>
                              <ul className="mt-2 space-y-2">
                                {group.items.map((detail) => {
                                  const fieldLabels = detail.missing_field_labels ?? {};
                                  const manualFields = new Set(detail.manual_fields ?? []);
                                  const fieldReasons = detail.field_reasons ?? {};
                                  const fields = detail.missing_fields ?? [];
                                  return (
                                    <li
                                      className="rounded-lg border border-[#f0ddb9] bg-white/70 px-3 py-2"
                                      key={`${detail.rule_id}-${detail.reason}`}
                                    >
                                      <div className="flex flex-wrap items-center gap-1.5">
                                        <span className="text-[11px] font-semibold text-[#1f2a2a]">
                                          {detail.rule_id}
                                        </span>
                                        <span className="rounded-full border border-[#d9e2e0] bg-[#f7faf9] px-1.5 py-0.5 text-[9px] text-[#5b6b6b]">
                                          {marketRegionLabel(detail.market_region)}
                                        </span>
                                        <span
                                          className={`rounded-full border px-1.5 py-0.5 text-[9px] ${group.meta.badge}`}
                                        >
                                          {group.meta.label}
                                        </span>
                                      </div>
                                      {fields.length > 0 ? (
                                        <div className="mt-1 flex flex-wrap items-center gap-1">
                                          <span className="text-[10px] text-[#5b6b6b]">缺少字段：</span>
                                          {fields.map((field) => {
                                            const reason = fieldReasons[field] ?? "";
                                            const isManual =
                                              manualFields.has(field) || reason.includes("人工");
                                            return (
                                              <span
                                                className="inline-flex items-center gap-1 rounded border border-[#e1e9e6] bg-white px-1.5 py-0.5 text-[9px] text-[#5b6b6b]"
                                                key={field}
                                                title={reason || field}
                                              >
                                                {fieldLabels[field] ?? dataFieldLabel(field)}
                                                {isManual ? (
                                                  <span className="rounded bg-[#fdf1de] px-1 text-[8px] text-[#9a6512]">
                                                    人工未提供
                                                  </span>
                                                ) : null}
                                              </span>
                                            );
                                          })}
                                        </div>
                                      ) : null}
                                      {detail.detail ? (
                                        <p className="mt-1 text-[10px] leading-5 text-[#5b6b6b]">
                                          {detail.detail}
                                        </p>
                                      ) : null}
                                    </li>
                                  );
                                })}
                              </ul>
                            </div>
                          ))}
                      </div>
                    ) : null}
                    {notApplicableRules.length > 0 ? (
                      <div className="rounded-xl border border-[#d9e2e0] bg-[#f7faf9] px-4 py-3 text-[10px] leading-5 text-[#5b6b6b]">
                        <span className="text-xs font-semibold text-[#1f2a2a]">
                          本市场不适用规则（不计分，也不算通过）：
                        </span>
                        <span className="ml-1 break-all">{notApplicableRules.join("、")}</span>
                      </div>
                    ) : null}
                  </div>
                ) : null}

                {/* t82：把“哪些数据自动来、哪些只能人工给”说清楚，避免运营以为
                    skipped 是系统漏判，也避免把人工未提供误当成通过。 */}
                <div className="mt-4 rounded-xl border border-[#d9e2e0] bg-[#f7faf9] px-4 py-3 text-[10px] leading-5 text-[#5b6b6b]">
                  <span className="text-xs font-semibold text-[#1f2a2a]">
                    数据来源说明（自动 / 人工）
                  </span>
                  <ul className="mt-1 list-disc space-y-0.5 pl-4">
                    <li>
                      <span className="font-medium text-[#1f2a2a]">自动读取：</span>
                      图片宽高（上传/生成图片时由服务端写入）；商品品类与属性（第 2 步识别或人工确认后写入）；
                      新建样衣或第 2 步填写的价格、币种、品牌授权、认证、OCR 文字、卖家联系信息、原产地/进口商品、
                      价格历史、市场参考价与活动记录（t88 起落入商品资料）；
                      图片 OCR / 视觉特征（t94 起由 Qwen 在第 2 步自动提取，置信度 ≥65% 且可用时作为 AI 证据）。
                    </li>
                    <li>
                      <span className="font-medium text-[#1f2a2a]">人工复核：</span>
                      图片视觉分析未提取、置信度低于 65%、自动 OCR 失败或不可用时，相关字段按“缺失/人工复核”处理，
                      不计为通过；此时可在第 2 步手工填写 OCR 或重跑 AI 提取，也可在第 4 步逐条勾选人工确认
                      （缺数据/未实现仍会 409 阻断）。店铺名称/联系方式、历史价/市场参考价/活动记录等仍按人工字段处理；视频视觉分析当前未自动提取。
                    </li>
                  </ul>
                </div>
              </section>
            ) : null}

            <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h2 className="text-sm font-semibold">同步预览</h2>
                <span className="text-[10px] text-[#9aa8a5]">修正后即时更新</span>
              </div>
              <h3 className="mt-4 text-lg font-bold leading-8">{content.title}</h3>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {content.keywords.map((keyword) => (
                  <span
                    className="rounded-md border border-[#e1e9e6] bg-[#f7faf9] px-2 py-0.5 text-[10px] text-[#1f2a2a]"
                    key={keyword}
                  >
                    {keyword}
                  </span>
                ))}
              </div>
              <p className="mt-3 whitespace-pre-line text-xs leading-6 text-[#5b6b6b]">
                {content.description}
              </p>
              <p className="mt-3 border-t border-[#eef2f0] pt-3 text-[10px] leading-5 text-[#5b6b6b]">
                成分：{content.fabric} · 洗护：{content.care}
              </p>
            </section>


          </div>
        </div>
      </section>

      {compositionEditor ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#0e1b21]/40 px-4"
          onClick={() => setCompositionEditor(null)}
        >
          <div
            className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 className="text-base font-semibold">补充成分与洗护</h2>
                <p className="mt-1 text-xs leading-5 text-[#5b6b6b]">
                  可输入中文，保存时自动翻译为 <b>{generation?.language ?? "en"}</b>；请按洗标或检测报告填写。
                </p>
              </div>
              <button
                className="text-xs text-[#5b6b6b] hover:text-[#1f2a2a]"
                onClick={() => setCompositionEditor(null)}
                type="button"
              >
                关闭
              </button>
            </div>

            {compositionError ? (
              <p className="mt-4 rounded-lg bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
                {compositionError}
              </p>
            ) : null}
            {savingFix ? (
              <div className="mt-4 rounded-lg border border-[#d9e2e0] bg-[#f7faf9] px-3 py-2">
                <div className="flex items-center justify-between text-[10px] text-[#5b6b6b]">
                  <span>{checkStage}</span>
                  <span className="tabular-nums">{checkProgress}%</span>
                </div>
                <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-[#e6eeeb]">
                  <div
                    className="h-full rounded-full bg-[#0f6b5c] transition-all duration-500"
                    style={{ width: `${checkProgress}%` }}
                  />
                </div>
              </div>
            ) : null}

            {compositionSuggesting ? (
              <p className="mt-4 rounded-lg border border-[#d9e2e0] bg-[#f7faf9] px-3 py-2 text-[10px] text-[#5b6b6b]">
                AI 正在根据商品属性生成中文成分与洗护建议…
              </p>
            ) : null}
            <label className="mt-4 block text-xs font-medium text-[#1f2a2a]">
              成分（含百分比）
              <input
                className="mt-1.5 w-full rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
                onChange={(event) =>
                  setCompositionEditor((current) =>
                    current ? { ...current, fabric: event.target.value } : current,
                  )
                }
                disabled={compositionSuggesting}
                placeholder="Nylon 82% / Spandex 18%"
                value={compositionEditor.fabric}
              />
            </label>

            <label className="mt-4 block text-xs font-medium text-[#1f2a2a]">
              洗护说明
              <textarea
                className="mt-1.5 w-full rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm outline-none focus:border-[#0f6b5c]"
                onChange={(event) =>
                  setCompositionEditor((current) =>
                    current ? { ...current, care: event.target.value } : current,
                  )
                }
                disabled={compositionSuggesting}
                placeholder="Hand wash cold · Do not bleach · Line dry"
                rows={3}
                value={compositionEditor.care}
              />
            </label>

            <div className="mt-5 flex justify-end gap-2">
              <button
                className="rounded-lg border border-[#d9e2e0] px-4 py-2 text-xs text-[#5b6b6b]"
                onClick={() => setCompositionEditor(null)}
                type="button"
              >
                取消
              </button>
              <button
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-xs font-semibold text-white hover:bg-[#0c5a4d] disabled:opacity-50"
                disabled={savingFix || compositionSuggesting}
                onClick={saveCompositionFix}
                type="button"
              >
                {savingFix ? "翻译并重检…" : "翻译并保存"}
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {fixDialog ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#0e1b21]/40 px-4"
          onClick={() => setFixDialog(null)}
        >
          <div
            className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 className="text-base font-semibold">{fixDialog.check.category}</h2>
                <p className="mt-1 text-xs leading-5 text-[#5b6b6b]">
                  直接用中文写修正内容即可，保存时会自动翻译为
                  <span className="mx-1 rounded bg-[#eaf4f0] px-1.5 py-0.5 font-semibold text-[#0f6b5c]">
                    {generation?.language ?? "en"}
                  </span>
                  并重跑合规。
                </p>
              </div>
              <button
                className="text-xs text-[#5b6b6b] hover:text-[#1f2a2a]"
                onClick={() => setFixDialog(null)}
                type="button"
              >
                关闭
              </button>
            </div>

            {fixDialogError ? (
              <p className="mt-4 rounded-lg bg-[#fdf1de] px-3 py-2 text-xs text-[#9a6512]">
                {fixDialogError}
              </p>
            ) : null}
            {savingFix ? (
              <div className="mt-4 rounded-lg border border-[#d9e2e0] bg-[#f7faf9] px-3 py-2">
                <div className="flex items-center justify-between text-[10px] text-[#5b6b6b]">
                  <span>{checkStage}</span>
                  <span className="tabular-nums">{checkProgress}%</span>
                </div>
                <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-[#e6eeeb]">
                  <div
                    className="h-full rounded-full bg-[#0f6b5c] transition-all duration-500"
                    style={{ width: `${checkProgress}%` }}
                  />
                </div>
              </div>
            ) : null}

            {fixSuggesting ? (
              <p className="mt-4 rounded-lg border border-[#d9e2e0] bg-[#f7faf9] px-3 py-2 text-[10px] text-[#5b6b6b]">
                AI 正在根据商品属性生成中文建议，确认后可直接保存…
              </p>
            ) : null}
            <label className="mt-4 block text-xs font-medium text-[#1f2a2a]">
              修正内容（可输入中文）
              <textarea
                disabled={fixSuggesting || savingFix}
                className="mt-1.5 w-full rounded-lg border border-[#d9e2e0] px-3 py-2 text-sm leading-6 outline-none focus:border-[#0f6b5c]"
                onChange={(event) =>
                  setFixDialog((current) =>
                    current ? { ...current, text: event.target.value } : current,
                  )
                }
                placeholder={fixDialog.check.suggestion}
                rows={4}
                value={fixDialog.text}
              />
            </label>
            <p className="mt-2 text-[10px] leading-5 text-[#8a9a9a]">
              保存后会写入当前 listing 并重跑这条规则；若译文仍触发规则，会提示你调整措辞。
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <button
                className="rounded-lg border border-[#d9e2e0] px-4 py-2 text-xs text-[#5b6b6b]"
                onClick={() => setFixDialog(null)}
                type="button"
              >
                取消
              </button>
              <button
                className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-xs font-semibold text-white hover:bg-[#0c5a4d] disabled:opacity-50"
                disabled={savingFix || fixSuggesting}
                onClick={saveFixDialog}
                type="button"
              >
                {savingFix ? "翻译并重检…" : "翻译并保存"}
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}

// Suspense 占位：ComplianceView 内用 useParams，Next.js 要求这类客户端组件被 Suspense 包裹。
function ComplianceFallback() {
  return (
    <div className="text-[#1f2a2a]">
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在检查合规…
      </div>
    </div>
  );
}

/**
 * 向导第 4 步：合规检查与修正（默认导出）。
 * 外层 Suspense 包住使用 useParams 的 ComplianceView，满足 Next 16 的构建约束。
 */
export default function ComplianceStep(props: StepProps) {
  return (
    <Suspense fallback={<ComplianceFallback />}>
      <ComplianceView {...props} />
    </Suspense>
  );
}
