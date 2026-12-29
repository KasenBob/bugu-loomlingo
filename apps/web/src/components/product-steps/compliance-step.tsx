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
 * - 合规 2.0：本页只做通用 8 条预检；高风险（high）阻断，待修正（warn）仅提示不阻断，
 *   导出前由第 6 步弹窗确认已知晓。平台规则/人工复核记录迁到独立的“平台参考”页，仅供参考。
 * - 切换文案版本会触发整篇重新检查；修正后则用 skipNextCheck 跳过整篇检查，避免覆盖刚合并的结果。
 * - 修正内容允许中文输入，保存前翻译为目标语言，避免运营被迫写英文；
 * - 第 1–5 步不出现下载/导出按钮，合规通过后统一用页面底部“下一步：文案确认”前进。
 */

import Link from "next/link";
import { useParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";

import { ProductNav } from "@/components/product-nav";
import {
  ApiError,
  checkCompliance,
  checkComplianceItem,
  suggestComplianceFix,
  commitCompliance,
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
  const warnings = compliance?.counts.warn ?? 0;
  const highs = compliance?.counts.high ?? 0;
  const score = compliance?.score ?? 0;
  const displayScore = compliance ? score : "—";
  const displayCount = compliance ? activeChecks.length : "—";
  // 合规 2.0：export_allowed 只由通用 8 条的高风险决定；
  // warn 是“待修正提示”，不阻断导出，导出前由第 6 步弹窗让用户确认已知晓。
  const exportAllowed = compliance?.export_allowed ?? false;
  const genericPassed = Boolean(compliance) && highs === 0;
  const productRegion = product?.market_region ?? "GLOBAL";
  const checkedRegion = compliance?.market_region ?? productRegion;
  // generation 带市场快照：老样衣的目标市场改过之后，旧版本仍按旧市场检查，
  // 这里明确提示不一致，并引导重新生成文案（新快照）而不是误以为重新检查即可。
  const regionMismatch = Boolean(compliance && checkedRegion !== productRegion);
  // 平台规则 2.0 起仅作为“平台参考”入口的次级页面，不参与本页展示与导出闸门。
  const platformReferenceHref = `/products/${id}/platform-ref?generation=${generation?.id ?? ""}`;

  // 自动保存修正后的文案：
  // - 通用 8 条没有高风险（genericPassed，允许仍有 warn）时写 sessionStorage 与服务端，避免保存半成品；
  // - 不能只看全部 pass：warn 不阻断导出，若拦住保存，用户刚改好的文案会丢；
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

  // 单条规则复检后，把它合并回整篇结果：
  // counts 重新统计，score 用固定公式（warn 扣 6、high 扣 15）。
  // 本地合并只用于 checks 展示：export_allowed 按通用高风险数重算（high=0 即可导出），
  // 与后端 2.0 契约一致；平台参考字段保留但不参与这里的闸门。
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
      // 合规 2.0：本地复检合并时，导出闸门只看通用高风险数；
      // 平台参考结果仍保留在后端字段里，不影响这里的判定。
      export_allowed: counts.high === 0,
      warnings: checks.filter((item) => item.level === "warn"),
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
        ? product?.origin_country?.trim()
          ? `原产地：${product.origin_country.trim()}。`
          : "中国广东普宁制造。"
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
          <span>内容合规预检</span>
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
                <h2 className="text-sm font-semibold">内容合规预检</h2>
                <p className="mt-1 text-[10px] text-[#5b6b6b]">
                  通用 8 条 · 规则版本 {compliance.rules_version} · 目标市场{" "}
                  {marketRegionLabel(checkedRegion)} · 检查于{" "}
                  {new Date(compliance.checked_at).toLocaleString("zh-CN")}
                </p>
              </div>
              <span
                className={`rounded-full px-2 py-0.5 text-[9px] font-semibold text-white ${
                  exportAllowed ? "bg-[#0f6b5c]" : "bg-[#b3412f]"
                }`}
              >
                {exportAllowed
                  ? warnings > 0
                    ? "可导出 · 有待修正提示"
                    : "可导出"
                  : `不可导出 · ${highs} 项高风险`}
              </span>
            </div>
            <div className="mt-3 grid gap-3 md:grid-cols-[1fr_auto] md:items-center">
              <div className="rounded-xl border border-[#cfe0da] bg-[#f4faf7] px-4 py-3">
                <p className="text-xs font-semibold text-[#0f6b5c]">
                  通用合规 · {displayScore} 分
                  <span className="ml-2 text-[10px] font-normal text-[#5b6b6b]">
                    高风险 {highs} · 待修正 {warnings}
                  </span>
                </p>
                <p className="mt-1 text-[10px] leading-5 text-[#5b6b6b]">
                  导出闸门只看通用 8 条：高风险为 0 即可继续；待修正项只作为警告，导出前需要在第 6 步确认“已知晓”。
                </p>
              </div>
              {generation ? (
                <Link
                  className="rounded-lg border border-[#d9e2e0] bg-white px-3 py-2 text-center text-[11px] font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                  href={platformReferenceHref}
                >
                  平台参考（仅供参考）→
                </Link>
              ) : null}
            </div>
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
                  : exportAllowed
                    ? warnings > 0
                      ? "可继续 · 有待修正提示"
                      : "合规通过"
                    : `还有 ${highs} 项高风险待修正`}
              </h2>
              <p className="mt-2 text-xs leading-6 text-[#5b6b6b]">
                {!compliance
                  ? "按右侧提示修正后，分数与预览会同步更新。"
                  : exportAllowed
                    ? warnings > 0
                      ? "通用 8 条没有高风险项；待修正项仅作为警告，不阻断导出。导出前会弹窗列出警告，确认已知晓后即可继续。"
                      : "无高风险项，可以继续下一步文案确认并导出素材包。"
                    : "按右侧提示修正高风险项后，分数与预览会同步更新；高风险为 0 才能导出。"}
              </p>
              <div className="mt-4 flex items-center justify-center gap-4 border-t border-[#eef2f0] pt-4 text-[10px] text-[#5b6b6b]">
                <span>人工审核约 30 分钟</span>
                <span>AI 语义判定</span>
              </div>
              <p className="mt-3 text-[10px] text-[#9aa8a5]">
                内容合规预检基于通用 8 条规则；平台规则仅供参考，不参与导出闸门。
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
                  <div className="text-xl font-bold text-[#b3412f]">{compliance ? highs : "—"}</div>
                  <div className="text-[10px] text-[#5b6b6b]">高风险（阻断）</div>
                </div>
                <div className="rounded-lg bg-[#f7faf9] px-2 py-3">
                  <div className="text-xl font-bold text-[#c8912f]">{compliance ? warnings : "—"}</div>
                  <div className="text-[10px] text-[#5b6b6b]">待修正（提示）</div>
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

            <section className="rounded-2xl border border-[#e1e9e6] bg-[#0e1b21] p-6 text-white">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold">导出闸门（通用 8 条）</h2>
                  <p className="mt-1 text-[10px] text-white/60">
                    高风险 {compliance ? highs : "—"} · 待修正 {compliance ? warnings : "—"} · 合规分 {displayScore}
                  </p>
                </div>
                <span
                  className={`rounded-full px-3 py-1 text-[10px] font-semibold ${
                    exportAllowed ? "bg-[#0f6b5c] text-white" : "bg-white/10 text-white/60"
                  }`}
                >
                  {exportAllowed ? "可导出" : "不可导出"}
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
                导出闸门只看通用 8 条的高风险项；待修正项仅提示、不阻断，文案确认时需确认已知晓。平台规则仅供参考，不参与此闸门。
              </p>
            </section>

            {generation ? (
              <section className="rounded-2xl border border-[#e1e9e6] bg-white p-5">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="text-sm font-semibold">平台参考</h2>
                  <span className="text-[10px] text-[#9aa8a5]">仅供参考</span>
                </div>
                <p className="mt-2 text-[10px] leading-5 text-[#5b6b6b]">
                  平台规则、来源与日期集中到独立参考页；仅供参考，不参与导出闸门，不代表平台审核结果。
                </p>
                <Link
                  className="mt-3 inline-flex rounded-lg border border-[#d9e2e0] bg-[#f7faf9] px-3 py-1.5 text-[11px] font-medium text-[#0f6b5c] hover:border-[#0f6b5c]"
                  href={platformReferenceHref}
                >
                  查看平台参考
                </Link>
              </section>
            ) : null}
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
