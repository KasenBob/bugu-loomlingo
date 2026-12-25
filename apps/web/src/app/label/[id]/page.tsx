"use client";

/**
 * 单件样衣标注页（/label/[id]）
 *
 * 位置：标注队列点进来的核心工作页；左侧图片/规范，右侧 8 属性标注 + 3 个选填结构化字段与复核。
 * 输入：路由参数 id；/annotations/{id} 返回 product + annotation + progress。
 * 输出：保存草稿、提交标注、复核通过/驳回、管理员删除。
 * 依赖：useParams、useAuth、getAnnotation/getAnnotationFields、save/submit/review。
 * 阅读顺序：先看两个 effect（角色门禁、加载任务），再看 editable/canReviewThis
 *           两个权限推导，最后看保存/提交/复核三个动作。
 *
 * 坑 1：editable 与 canReviewThis 是本页最复杂的布尔逻辑，改权限规则时只改这两处；
 *       尤其“不能复核自己标注的任务”是业务硬约束，不能只靠按钮禁用。
 * 坑 2：后端 /annotations/fields 现在返回 8 个必填属性 + 3 个 optional 字段；
 *       progress 和“提交”门禁只能数必填 8 项，选填字段不能把进度顶到 11/8。
 * 坑 3：复核页右上角必须显示 annotation.labeler_display_name/labeler（原标注员），
 *       不能再用当前登录用户 user.display_name 冒充标注者。
 */

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import { useAuth } from "@/components/auth-provider";
import {
  ApiError,
  API_BASE,
  deleteProduct,
  generateCorpusFromAnnotation,
  getAnnotation,
  getAnnotationFields,
  listKgTextSamples,
  reviewAnnotation,
  saveAnnotation,
  submitAnnotation,
  type AnnotationField,
  type AnnotationRecord,
  type KgGenerateFailure,
  type KgTeacherStyle,
  type KgTextSample,
  type Product,
} from "@/lib/api";
import {
  KG_TEACHER_STYLES,
  KG_TEACHER_STYLE_KEYS,
  kgStatusLabel,
  kgTeacherStyleLabel,
} from "@/lib/kg-data";

// 后端图片可能是相对路径（/uploads/...）或绝对 URL，统一补全。
function imageSrc(url: string | null) {
  if (!url) return null;
  return url.startsWith("http") ? url : `${API_BASE}${url}`;
}

// 卖点用 " / " 拼接存储（与后端约定一致）。
// 用 split 而不是 JSON：后端 labels 是 Record<string,string>，天然只能存字符串。
function splitPoints(value: string | undefined) {
  return value ? value.split(" / ").filter(Boolean) : [];
}

// 与后端 OPTIONAL_ANNOTATION_FIELDS 对应的固定 key；即使后端下发顺序变化也能稳定剥离空值。
const OPTIONAL_KEYS = ["material_composition", "care_instructions", "size_range"] as const;

/** 成分合计校验：和 API 同口径，允许 98%–102% 的四舍五入误差。 */
function materialPercentError(value: string): string {
  const nums = [...value.matchAll(/(\d+(?:\.\d+)?)\s*%/g)].map((m) => Number(m[1]));
  if (!nums.length) return "";
  const total = nums.reduce((sum, n) => sum + n, 0);
  if (total < 98 || total > 102) {
    return `材质成分百分比合计需为 100%（允许 98%–102%），当前为 ${Number(total.toFixed(1))}%`;
  }
  return "";
}

const OPTIONAL_PLACEHOLDERS: Record<string, string> = {
  material_composition: "如：锦纶82%/氨纶18%",
  care_instructions: "如：手洗、不可漂白、阴凉处晾干",
  size_range: "如：S-XL",
};

function optionalHint(field: AnnotationField) {
  if (field.key === "material_composition") {
    return "填了必须包含数字百分比（如 82%/18%）；不填写请留空。";
  }
  if (field.key === "care_instructions") {
    return "选填；填了不能为空，与下方备注分开保存。";
  }
  if (field.key === "size_range") {
    return "选填；填了不能为空，例如 S-XL / 均码。";
  }
  return field.optional ? "选填，不填写请留空。" : "";
}

function LabelDetailView() {
  // 动态路由参数；下面所有请求都依赖 productId，参数变化会重新拉数据。
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const productId = params.id;
  const { user, loading: authLoading, canReview, isAdmin } = useAuth();
  const [product, setProduct] = useState<Product | null>(null);
  const [annotation, setAnnotation] = useState<AnnotationRecord | null>(null);
  const [fields, setFields] = useState<AnnotationField[]>([]);
  const [labels, setLabels] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState("");
  const [reviewNote, setReviewNote] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  // t134：已复核标注 → 教师合成多风格语料。以下状态只服务生成面板/弹窗。
  const [corpusOpen, setCorpusOpen] = useState(false);
  const [corpusStyles, setCorpusStyles] = useState<KgTeacherStyle[]>([
    ...KG_TEACHER_STYLE_KEYS,
  ]);
  const [corpusForce, setCorpusForce] = useState(false);
  const [corpusExisting, setCorpusExisting] = useState<KgTextSample[]>([]);
  const [corpusExistingLoading, setCorpusExistingLoading] = useState(true);
  const [corpusExistingError, setCorpusExistingError] = useState("");
  const [corpusGenerating, setCorpusGenerating] = useState(false);
  const [corpusError, setCorpusError] = useState("");
  const [corpusResult, setCorpusResult] = useState<{
    createdCount: number;
    warnings: string[];
    failed: KgGenerateFailure[];
  } | null>(null);

  // 普通用户没有标注权限；等 authLoading 结束再判断，避免刷新时误跳。
  useEffect(() => {
    if (!authLoading && user?.role === "user") {
      router.replace("/my");
    }
  }, [authLoading, user, router]);

  // 先拉“任务详情”，再用商品自己的 garment_type 拉“字段定义”：前者给数据，
  // 后者决定渲染哪些下拉框。不能直接 getAnnotationFields() 走默认值 "bra"，
  // 否则男裤/女裤会显示成文胸的 8 个属性（杯型/肩带/花边）。
  // 后端返回的 labels 作为本地表单初值；之后以本地草稿为准，保存时再整体提交。
  // cancelled 防止快速切换任务时旧响应覆盖新任务。
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const detail = await getAnnotation(productId);
        if (cancelled) return;
        setProduct(detail.product);
        setAnnotation(detail.annotation);
        setLabels(detail.annotation?.labels ?? {});
        setNotes(detail.annotation?.notes ?? "");
        const fieldData = await getAnnotationFields(
          detail.product.garment_type ?? "bra",
        );
        if (cancelled) return;
        setFields(fieldData.fields);
      } catch (err: unknown) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载标注任务失败");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [productId]);

  // 复核员可能在标签员页面打开期间驳回/通过；标签员切回页面时只刷新
  // annotation 状态，不覆盖本地正在编辑的 labels/notes，避免丢失未保存输入。
  useEffect(() => {
    if (!user) return;
    let cancelled = false;
    const refreshStatus = async () => {
      if (document.hidden) return;
      try {
        const detail = await getAnnotation(productId);
        if (cancelled) return;
        setAnnotation(detail.annotation);
      } catch {
        // 状态刷新失败时保留当前页面，下一次 focus/visibility 会再试。
      }
    };
    window.addEventListener("focus", refreshStatus);
    window.addEventListener("pageshow", refreshStatus);
    document.addEventListener("visibilitychange", refreshStatus);
    return () => {
      cancelled = true;
      window.removeEventListener("focus", refreshStatus);
      window.removeEventListener("pageshow", refreshStatus);
      document.removeEventListener("visibilitychange", refreshStatus);
    };
  }, [productId, user]);

  // 后端下发的字段包含 3 个 optional 结构化字段（材质/洗护/尺码）。
  // 进度和提交门禁只算 8 个必填属性；选填字段不计入 8 项，避免进度出现 11/8。
  const requiredFields = fields.filter((field) => !field.optional);
  const optionalFields = fields.filter((field) => field.optional);
  // 注意 selling_points 是多选，但已有值时仍只算 1 项，与后端口径一致。
  const missingRequiredLabels = requiredFields
    .filter((field) => !labels[field.key]?.trim())
    .map((field) => field.label);
  const progress = requiredFields.filter((field) => labels[field.key]?.trim()).length;
  const status = annotation?.status ?? "draft";
  // 只有 labeler/admin 能从已复核图片标注生成语料；reviewer 不触发生成。
  const canGenerateCorpus =
    status === "reviewed" &&
    (user?.role === "labeler" || isAdmin);

  // 进入已复核页面时回显“这个 annotation 已有哪几种风格”：
  // 用后端 annotation_id/source 过滤，避免拉全量后再猜；返回结果再按字段过滤一次，
  // 兼容 t133 列表筛选参数尚未上线的中间态，也不会把别人的语料算进来。
  useEffect(() => {
    if (!canGenerateCorpus || !annotation?.id) return;
    let cancelled = false;
    listKgTextSamples("all", {
      annotationId: annotation.id,
      source: "teacher_synthetic",
      limit: 200,
    })
      .then((res) => {
        if (cancelled) return;
        setCorpusExistingError("");
        setCorpusExisting(
          (res.items ?? []).filter(
            (sample) =>
              sample.annotation_id === annotation.id &&
              sample.source === "teacher_synthetic",
          ),
        );
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setCorpusExistingError(
            err instanceof Error ? err.message : "加载已生成语料失败",
          );
        }
      })
      .finally(() => {
        if (!cancelled) setCorpusExistingLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [canGenerateCorpus, annotation?.id]);

  // 修改任意字段时清空顶部提示，避免“已保存”文案在用户继续编辑后仍然显示。
  function setField(key: string, value: string) {
    setLabels((current) => ({ ...current, [key]: value }));
    setMessage("");
  }

  // 多选卖点：在 " / " 分隔的字符串上做增删，再序列化回去。
  // 不要直接 push 到数组 state，否则提交时还要再转换一次。
  function togglePoint(point: string) {
    const current = splitPoints(labels.selling_points);
    const next = current.includes(point)
      ? current.filter((item) => item !== point)
      : [...current, point];
    setField("selling_points", next.join(" / "));
  }

  // 前端先做与后端一致的中文校验，422 仍作为最终兜底：
  // - 选填字段“没填”= 不传 key（或传空串），一旦传了非空原值就必须 trim 后非空；
  // - 材质成分必须包含数字百分比（\d+\s*%）；
  // - 长度不超过后端下发的 max_length。
  function validateStructuredFields(): string {
    for (const field of optionalFields) {
      const raw = labels[field.key];
      if (raw === undefined || raw === "") continue;
      const value = raw.trim();
      if (!value) return `${field.label}不能为空`;
      if (field.max_length && value.length > field.max_length) {
        return `${field.label}最多 ${field.max_length} 个字符`;
      }
      if (field.pattern) {
        try {
          if (!new RegExp(field.pattern).test(value)) {
            return `${field.label}需包含数字百分比，如：锦纶82%/氨纶18%`;
          }
        } catch {
          // 后端 pattern 异常时不阻塞用户；最终由后端 422 兜底。
        }
      }
      if (field.key === "material_composition") {
        const sumError = materialPercentError(value);
        if (sumError) return sumError;
      }
    }
    // 即使后端旧版本没带 optional/pattern 字段，也按固定 key 做一遍兜底校验。
    const material = labels.material_composition;
    if (material !== undefined && material !== "") {
      const value = material.trim();
      if (!value) return "材质成分不能为空";
      if (value.length > 200) return "材质成分最多 200 个字符";
      if (!/\d+\s*%/.test(value)) {
        return "材质成分需包含数字百分比，如：锦纶82%/氨纶18%";
      }
      const sumError = materialPercentError(value);
      if (sumError) return sumError;
    }
    const care = labels.care_instructions;
    if (care !== undefined && care !== "") {
      const value = care.trim();
      if (!value) return "洗护说明不能为空";
      if (value.length > 500) return "洗护说明最多 500 个字符";
    }
    const size = labels.size_range;
    if (size !== undefined && size !== "") {
      const value = size.trim();
      if (!value) return "尺码范围不能为空";
      if (value.length > 64) return "尺码范围最多 64 个字符";
    }
    return "";
  }

  // 提交给后端的 labels：8 个必填属性原样传；3 个选填字段空值不传 key，
  // 非空则 trim 后传。这样后端“填了必须非空”的校验不会被空字符串误触发。
  function buildPayloadLabels(): Record<string, string> {
    const next: Record<string, string> = { ...labels };
    for (const key of OPTIONAL_KEYS) {
      const raw = next[key];
      if (raw === undefined) continue;
      const value = raw.trim();
      if (value === "") delete next[key];
      else next[key] = value;
    }
    return next;
  }


  // 保存草稿：不校验 8 项是否填完，允许半成品；
  // 成功后用后端返回值回填 annotation（status 可能从 rejected 变 draft）。
  async function handleSave() {
    const validationError = validateStructuredFields();
    if (validationError) {
      setMessage("");
      setError(validationError);
      return;
    }
    setSaving(true);
    setError("");
    try {
      const saved = await saveAnnotation(productId, { labels: buildPayloadLabels(), notes });
      setAnnotation(saved);
      setMessage("草稿已保存");
    } catch (err) {
      setMessage("");
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  // 提交才要求 8 项齐全（按钮 disabled + 后端校验双保险）。
  // submitting 与 saving 同时置位：防止提交过程中又点保存造成两个并发写。
  async function handleSubmit() {
    if (submitting) return;
    const validationError = validateStructuredFields();
    if (validationError) {
      setMessage("");
      setError(validationError);
      return;
    }
    setSubmitting(true);
    setSaving(true);
    setError("");
    try {
      const saved = await submitAnnotation(productId, { labels: buildPayloadLabels(), notes });
      setAnnotation(saved);
      setMessage("已提交，等待复核");
    } catch (err) {
      setMessage("");
      setError(err instanceof Error ? err.message : "提交失败");
    } finally {
      setSubmitting(false);
      setSaving(false);
    }
  }

  // 复核动作：reviewed 进入评测集，rejected 退回标注员。
  // 驳回必须带原因（按钮层面已禁用空备注，后端还会再校验一次）。
  async function handleReview(decision: "reviewed" | "rejected") {
    setSaving(true);
    setError("");
    try {
      const saved = await reviewAnnotation(productId, {
        decision,
        note: reviewNote || undefined,
      });
      setAnnotation(saved);
      if (decision === "reviewed") {
        setCorpusExistingLoading(true);
        setCorpusExistingError("");
      }
      setMessage(decision === "reviewed" ? "复核通过，可用于评测" : "已驳回，标注员可修改后重新提交");
    } catch (err) {
      setMessage("");
      setError(err instanceof Error ? err.message : "复核失败");
    } finally {
      setSaving(false);
    }
  }

  // t134：已有风格只有在 force=true 时才重新进入可提交列表；
  // 否则即便 checkbox state 仍是“全选”，也不会悄悄覆盖已有草稿。
  function selectedCorpusStyles(): KgTeacherStyle[] {
    return corpusStyles.filter((style) => {
      const exists = corpusExisting.some((sample) => sample.style === style);
      return corpusForce || !exists;
    });
  }

  async function reloadCorpusExisting(annotationId: string) {
    setCorpusExistingLoading(true);
    setCorpusExistingError("");
    try {
      const res = await listKgTextSamples("all", {
        annotationId,
        source: "teacher_synthetic",
        limit: 200,
      });
      setCorpusExisting(
        (res.items ?? []).filter(
          (sample) =>
            sample.annotation_id === annotationId &&
            sample.source === "teacher_synthetic",
        ),
      );
    } catch (err: unknown) {
      setCorpusExistingError(
        err instanceof Error ? err.message : "加载已生成语料失败",
      );
    } finally {
      setCorpusExistingLoading(false);
    }
  }

  function openCorpusModal() {
    setCorpusOpen(true);
    setCorpusStyles([...KG_TEACHER_STYLE_KEYS]);
    setCorpusForce(false);
    setCorpusError("");
    setCorpusResult(null);
    if (annotation) void reloadCorpusExisting(annotation.id);
  }

  function closeCorpusModal() {
    if (corpusGenerating) return;
    setCorpusOpen(false);
  }

  async function handleGenerateCorpus() {
    if (!annotation || corpusGenerating) return;
    const styles = selectedCorpusStyles();
    if (styles.length === 0) {
      setCorpusError("没有可生成的风格：已有风格默认跳过，需要重做请勾选“强制重新生成”。");
      return;
    }
    setCorpusGenerating(true);
    setCorpusError("");
    setCorpusResult(null);
    try {
      const res = await generateCorpusFromAnnotation(annotation.id, {
        styles,
        force: corpusForce,
      });
      const createdList = res.created ?? [];
      const createdCount = res.created_count ?? createdList.length;
      const warnings = res.warnings ?? [];
      const failed = res.failed ?? [];
      setCorpusResult({ createdCount, warnings, failed });
      if (createdCount > 0) {
        setMessage(`已生成 ${createdCount} 条教师合成草稿，待复核`);
      }
      if (createdCount === 0) {
        if (failed.length > 0) {
          setCorpusError(
            `未生成草稿：${failed
              .map((item) => `${kgTeacherStyleLabel(item.style)}（${item.reason}）`)
              .join("；")}`,
          );
        } else if (warnings.length > 0) {
          setCorpusError(`未生成新草稿：${warnings.join("；")}`);
        } else {
          setCorpusError("未生成任何草稿，请稍后重试。");
        }
      } else if (failed.length > 0) {
        setCorpusError(
          `部分风格生成失败：${failed
            .map((item) => `${kgTeacherStyleLabel(item.style)}（${item.reason}）`)
            .join("；")}`,
        );
      }
      await reloadCorpusExisting(annotation.id);
    } catch (err: unknown) {
      setCorpusResult(null);
      if (err instanceof ApiError) {
        if (err.status === 502) {
          setCorpusError(
            `生成服务暂时失败（502）：${err.message || "教师模型未返回结果"}；本次未生成任何草稿，请稍后重试。`,
          );
        } else {
          setCorpusError(err.message || "生成语料失败");
        }
      } else {
        setCorpusError("生成请求失败，未确认生成任何草稿，请稍后重试。");
      }
    } finally {
      setCorpusGenerating(false);
    }
  }

  if (loading || authLoading) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20 text-sm text-[#5b6b6b]">加载中...</div>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <h1 className="text-xl font-bold">请先登录</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">请用老师分配的账号登录后再标注或复核。</p>
          <Link
            className="mt-6 inline-block text-sm text-[#0f6b5c] hover:underline"
            href={`/login?next=${encodeURIComponent(`/label/${productId}`)}`}
          >
            去登录 →
          </Link>
        </div>
      </main>
    );
  }

  if (!product) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-20">
          <p className="text-sm text-[#9a6512]">{error || "找不到这件样衣"}</p>
          <Link
            className="mt-4 inline-block text-sm text-[#0f6b5c] hover:underline"
            href="/label"
          >
            ← 返回标注队列
          </Link>
        </div>
      </main>
    );
  }

  const src = imageSrc(product.image_url);
  // 原标注员来自 annotation.labeler_display_name / labeler_username（t103）；
  // 老数据只有 labeler 快照时兜底。复核页绝不能把当前复核员当成标注员显示。
  const labelerDisplay = annotation
    ? annotation.labeler_display_name ||
      annotation.labeler ||
      annotation.labeler_username ||
      "—"
    : "尚未标注";
  // 可编辑条件（全部满足）：
  // 1) 状态不是 submitted/reviewed（已提交/已复核都锁定）；
  // 2) 复核员默认不能编辑（管理员例外）；
  // 3) 没有标注人，或标注人就是自己，或自己是管理员。
  // 这样既保护他人草稿，也给管理员留了纠错入口。
  const editable =
    status !== "submitted" &&
    status !== "reviewed" &&
    (user.role !== "reviewer" || isAdmin) &&
    (annotation?.labeler_id == null || annotation.labeler_id === user.id || isAdmin);
  // 可复核条件：有复核权限 + 状态是 submitted + 不是自己标注的。
  // “不能自审”是标注质量的关键约束；只靠前端不够，后端 review 接口也必须拒绝。
  const canReviewThis =
    canReview &&
    status === "submitted" &&
    annotation?.labeler_id !== user.id;

  async function handleDelete() {
    const current = product;
    if (!current) return;
    if (
      !window.confirm(
        `确定删除「${current.title}」？\n\n图片、标注和生成记录会一起删除，且不可恢复。`,
      )
    ) {
      return;
    }
    setDeleting(true);
    setError("");
    try {
      await deleteProduct(current.id);
      router.push("/label");
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
      setDeleting(false);
    }
  }

  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-8">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2 text-[10px] tracking-wide text-[#5b6b6b]">
              <Link className="hover:text-[#0f6b5c]" href="/label">
                标注工作台
              </Link>
              <span>/</span>
              <span>{product.sku}</span>
            </div>
            <h1 className="mt-2 text-2xl font-bold tracking-tight">{product.title}</h1>
          </div>
          <div className="flex items-center gap-2">
            {isAdmin ? (
              <button
                className="rounded-lg border border-[#f0c9c0] bg-white px-3 py-1.5 text-[11px] font-medium text-[#a4452e] hover:bg-[#fdf0ed] disabled:opacity-60"
                disabled={deleting}
                onClick={() => void handleDelete()}
                type="button"
              >
                {deleting ? "删除中…" : "删除样衣"}
              </button>
            ) : null}
            <span className="rounded-full border border-[#d9e2e0] bg-white px-3 py-1 text-[10px] text-[#5b6b6b]">
              {status === "submitted"
                ? "已提交"
                : status === "reviewed"
                  ? "已复核"
                  : `进度 ${progress}/8`}
            </span>
            <span
              className={`rounded-full border px-3 py-1 text-[10px] font-medium ${
                status === "reviewed"
                  ? "border-[#cfe0da] bg-[#e8f1ee] text-[#0f6b5c]"
                  : status === "submitted"
                    ? "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]"
                    : status === "rejected"
                      ? "border-[#f0c9c0] bg-[#fdf0ed] text-[#a4452e]"
                      : "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]"
              }`}
            >
              {status === "reviewed"
                ? "已复核"
                : status === "submitted"
                  ? "已提交"
                  : status === "rejected"
                    ? "已驳回"
                    : "待标注"}
            </span>
          </div>
        </div>

        {error ? (
          <div className="mt-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-4 py-3 text-xs text-[#9a6512]">
            {error}
          </div>
        ) : null}
        {message ? (
          <div className="mt-4 rounded-lg border border-[#cfe0da] bg-[#eaf4f0] px-4 py-3 text-xs text-[#0f6b5c]">
            {message}
          </div>
        ) : null}

        <div className="mt-6 grid gap-6 lg:grid-cols-[0.8fr_1.2fr]">
          <section className="lg:sticky lg:top-6 lg:self-start">
            <div className="overflow-hidden rounded-2xl border border-[#e1e9e6] bg-white">
              <div className="aspect-[3/4] bg-[#f7faf9]">
                {src ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img alt={product.title} className="h-full w-full object-contain" src={src} />
                ) : (
                  <div className="flex h-full items-center justify-center text-xs text-[#9aa8a5]">
                    暂无图片
                  </div>
                )}
              </div>
              <div className="border-t border-[#e1e9e6] p-4 text-xs text-[#5b6b6b]">
                <div className="flex justify-between gap-3">
                  <span>款号</span>
                  <span className="font-mono text-[#1f2a2a]">{product.sku}</span>
                </div>
                <div className="mt-2 flex justify-between gap-3">
                  <span>状态</span>
                  <span>
                    {status === "reviewed"
                      ? "已复核"
                      : status === "submitted"
                        ? "已提交"
                        : status === "rejected"
                          ? "已驳回"
                          : "草稿"}
                  </span>
                </div>
              </div>
            </div>

            <div className="mt-4 rounded-xl border border-[#e1e9e6] bg-white p-4">
              <h2 className="text-xs font-semibold">标注规范</h2>
              <ul className="mt-2 space-y-1.5 text-[11px] leading-5 text-[#5b6b6b]">
                <li>· 以图片可见为准，不凭想象补属性。</li>
                <li>· 看不清的选“其他”，并在备注写原因。</li>
                <li>· 卖点可多选，用“/”分隔。</li>
                <li>· 提交前 8 项必须全部填写。</li>
              </ul>
            </div>
          </section>

          <section className="rounded-2xl border border-[#e1e9e6] bg-white p-6">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold">8 属性标注</h2>
                <p className="mt-1 text-[11px] text-[#5b6b6b]">
                  选择最接近的允许值；不确定时选“其他”并备注。下方另有 3 项选填结构化字段。
                </p>
              </div>
              <div className="rounded-md border border-[#d9e2e0] bg-[#f7faf9] px-2.5 py-1 text-right text-xs text-[#5b6b6b]">
                <div>
                  原标注员：{labelerDisplay}
                  {annotation?.labeler_username ? `（@${annotation.labeler_username}）` : ""}
                </div>
                <div className="mt-0.5 text-[10px] text-[#8a9a9a]">
                  当前登录：{user.display_name}
                  {user.role === "reviewer" ? " · 复核员" : ""}
                </div>
              </div>
            </div>

            {annotation ? (
              <div className="mt-4 rounded-lg border border-[#e1e9e6] bg-[#f7faf9] px-3 py-2 text-[11px] text-[#5b6b6b]">
                <div className="flex flex-wrap gap-x-4 gap-y-1">
                  <span>原标注员：{labelerDisplay}</span>
                  <span>
                    最近更新（保存/重提）：
                    {annotation.updated_at?.slice(0, 16).replace("T", " ") || "—"}
                  </span>
                  {annotation.reviewer ? <span>复核人：{annotation.reviewer}</span> : null}
                  {annotation.reviewed_at ? (
                    <span>
                      复核时间：{annotation.reviewed_at.slice(0, 16).replace("T", " ")}
                    </span>
                  ) : null}
                </div>
                {status === "rejected" ? (
                  <div className="mt-2 rounded-md border border-[#f0c9c0] bg-[#fdf0ed] px-2.5 py-2 text-[#a4452e]">
                    <div className="font-medium">
                      已驳回 · 待修改
                      {annotation.review_note
                        ? `；驳回原因：${annotation.review_note}`
                        : "（复核未填写原因）"}
                    </div>
                    <div className="mt-0.5">
                      请标注员按驳回原因修改后重新提交；重新提交后本页状态会回到“已提交”，复核员按最新内容复核。
                    </div>
                  </div>
                ) : null}
                {status === "submitted" ? (
                  <div className="mt-2 text-[#0f6b5c]">
                    已提交，等待复核。复核员请核对上方“原标注员”与当前内容；若为驳回后修改重提，以本次更新时间和最新字段为准。
                  </div>
                ) : null}
              </div>
            ) : null}

            <div className="mt-5 grid gap-4 sm:grid-cols-2">
              {requiredFields.map((field) => (
                <div key={field.key}>
                  <label className="text-[10px] font-medium tracking-wide text-[#5b6b6b]">
                    {field.label}
                  </label>
                  {field.key === "selling_points" ? (
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {field.options.map((option) => {
                        const active = splitPoints(labels.selling_points).includes(option);
                        return (
                          <button
                            className={`rounded-md border px-2.5 py-1.5 text-xs ${
                              active
                                ? "border-[#0f6b5c] bg-[#eaf4f0] text-[#0f6b5c]"
                                : "border-[#d9e2e0] bg-white text-[#5b6b6b]"
                            }`}
                            disabled={!editable}
                            key={option}
                            onClick={() => togglePoint(option)}
                            type="button"
                          >
                            {option}
                          </button>
                        );
                      })}
                    </div>
                  ) : (
                    <select
                      className="mt-1.5 w-full rounded-md border border-[#d9e2e0] bg-white px-3 py-2 text-xs outline-none focus:border-[#0f6b5c] disabled:bg-[#f7faf9] disabled:text-[#8a9a9a]"
                      disabled={!editable}
                      onChange={(event) => setField(field.key, event.target.value)}
                      value={labels[field.key] ?? ""}
                    >
                      <option value="">请选择</option>
                      {field.options.map((option) => (
                        <option key={option} value={option}>
                          {option}
                        </option>
                      ))}
                    </select>
                  )}
                </div>
              ))}
            </div>

            {/* 选填结构化字段：与 8 属性、备注分开保存，写进 labels 的独立 key。 */}
            {optionalFields.length > 0 ? (
              <div className="mt-5 rounded-xl border border-[#e1e9e6] bg-[#f7faf9] p-4">
                <h3 className="text-xs font-semibold">结构化补充字段（选填）</h3>
                <p className="mt-1 text-[11px] text-[#5b6b6b]">
                  材质成分、洗护说明、尺码范围会作为 labels 的独立字段保存并随复核数据一并导出，与下方“备注”分开。
                </p>
                <div className="mt-3 grid gap-4 sm:grid-cols-2">
                  {optionalFields.map((field) => {
                    const value = labels[field.key] ?? "";
                    const multiline = field.key === "care_instructions";
                    return (
                      <div className={multiline ? "sm:col-span-2" : ""} key={field.key}>
                        <label className="text-[10px] font-medium tracking-wide text-[#5b6b6b]">
                          {field.label}（选填）
                        </label>
                        {multiline ? (
                          <textarea
                            className="mt-1.5 w-full rounded-md border border-[#d9e2e0] bg-white px-3 py-2 text-xs outline-none focus:border-[#0f6b5c] disabled:bg-[#f7faf9] disabled:text-[#8a9a9a]"
                            disabled={!editable}
                            maxLength={field.max_length}
                            onChange={(event) => setField(field.key, event.target.value)}
                            placeholder={
                              field.placeholder ||
                              OPTIONAL_PLACEHOLDERS[field.key] ||
                              "选填"
                            }
                            rows={2}
                            value={value}
                          />
                        ) : (
                          <input
                            className="mt-1.5 w-full rounded-md border border-[#d9e2e0] bg-white px-3 py-2 text-xs outline-none focus:border-[#0f6b5c] disabled:bg-[#f7faf9] disabled:text-[#8a9a9a]"
                            disabled={!editable}
                            maxLength={field.max_length}
                            onChange={(event) => setField(field.key, event.target.value)}
                            placeholder={
                              field.placeholder ||
                              OPTIONAL_PLACEHOLDERS[field.key] ||
                              "选填"
                            }
                            type="text"
                            value={value}
                          />
                        )}
                        <p className="mt-1 text-[10px] text-[#8a9a9a]">{optionalHint(field)}</p>
                      </div>
                    );
                  })}
                </div>
              </div>
            ) : null}

            <div className="mt-5">
              <label className="text-[10px] font-medium tracking-wide text-[#5b6b6b]">
                备注（可选）
              </label>
              <textarea
                className="mt-1.5 w-full rounded-md border border-[#d9e2e0] px-3 py-2 text-xs outline-none focus:border-[#0f6b5c] disabled:bg-[#f7faf9]"
                disabled={!editable}
                onChange={(event) => setNotes(event.target.value)}
                placeholder="例如：肩带扣看不清，按可拆卸处理；图片来自 2026 秋季样衣。"
                rows={3}
                value={notes}
              />
            </div>

            {editable ? (
              <div className="mt-6 flex flex-wrap items-center gap-3 border-t border-[#e1e9e6] pt-5">
                <button
                  className="rounded-lg border border-[#d9e2e0] bg-white px-5 py-2.5 text-sm font-medium text-[#0f6b5c] disabled:opacity-50"
                  disabled={saving}
                  onClick={() => void handleSave()}
                  type="button"
                >
                  {saving ? "保存中..." : "保存草稿"}
                </button>
                <button
                  className="rounded-lg bg-[#0f6b5c] px-5 py-2.5 text-sm font-medium text-white disabled:cursor-not-allowed disabled:opacity-50"
                  disabled={saving || submitting || progress < 8}
                  onClick={() => void handleSubmit()}
                  type="button"
                >
                  {submitting ? "提交中…" : "提交标注"}
                </button>
                <span className="text-[11px] text-[#9aa8a5]">
                  {progress < 8
                    ? `还差 ${8 - progress} 项：${missingRequiredLabels.join("、")}`
                    : "8 项已齐"}
                </span>
              </div>
            ) : !canReviewThis ? (
              <div className="mt-6 border-t border-[#e1e9e6] pt-5 text-xs text-[#5b6b6b]">
                {status === "submitted"
                  ? "已提交，等待复核；复核前不能再改。"
                  : status === "reviewed"
                    ? "已复核，标注已锁定。"
                    : "当前账号没有编辑权限。"}
              </div>
            ) : null}

            {canReviewThis ? (
              <div className="mt-5 rounded-xl border border-[#cfe0da] bg-[#f7faf9] p-4">
                <h3 className="text-xs font-semibold">复核</h3>
                <p className="mt-1 text-[11px] text-[#5b6b6b]">
                  复核通过后，这条标注才进入评测/训练数据集。驳回必须写原因。
                </p>
                <textarea
                  className="mt-3 w-full rounded-md border border-[#d9e2e0] px-3 py-2 text-xs outline-none focus:border-[#0f6b5c]"
                  onChange={(event) => setReviewNote(event.target.value)}
                  placeholder="复核意见（驳回时必填）"
                  rows={2}
                  value={reviewNote}
                />
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <button
                    className="rounded-lg border border-[#0f6b5c] px-4 py-1.5 text-xs font-medium text-[#0f6b5c] disabled:opacity-50"
                    disabled={saving}
                    onClick={() => void handleReview("reviewed")}
                    type="button"
                  >
                    复核通过
                  </button>
                  <button
                    className="rounded-lg border border-[#d9a08e] px-4 py-1.5 text-xs font-medium text-[#a4452e] disabled:opacity-50"
                    disabled={saving || !reviewNote.trim()}
                    onClick={() => void handleReview("rejected")}
                    type="button"
                  >
                    驳回
                  </button>
                </div>
              </div>
            ) : null}

            {annotation?.review_note ? (
              <div className="mt-4 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-[11px] text-[#9a6512]">
                复核意见（驳回原因）：{annotation.review_note}
              </div>
            ) : null}

            {annotation?.review_history?.length ? (
              <div className="mt-4 rounded-lg border border-[#d9e2e0] bg-[#f7faf9] px-3 py-2 text-[11px] text-[#5b6b6b]">
                <div className="font-medium text-[#0f6b5c]">
                  复核历史（最近 {Math.min(annotation.review_history.length, 6)} 条）
                </div>
                <div className="mt-1 space-y-1">
                  {annotation.review_history
                    .slice(-6)
                    .reverse()
                    .map((item, index) => (
                      <div key={`${item.at ?? "history"}-${index}`} className="flex flex-wrap gap-x-3 gap-y-0.5">
                        <span className="font-medium text-[#173b36]">
                          {item.decision === "reviewed"
                            ? "复核通过"
                            : item.decision === "rejected"
                              ? "驳回"
                              : "历史备注"}
                        </span>
                        <span>{item.reviewer || "—"}</span>
                        <span>
                          {item.at
                            ? item.at.slice(0, 16).replace("T", " ")
                            : "—"}
                        </span>
                        {item.note ? <span>：{item.note}</span> : null}
                      </div>
                    ))}
                </div>
              </div>
            ) : null}

            {canGenerateCorpus && annotation ? (
              <div className="mt-5 rounded-xl border border-[#d9c6f0] bg-[#faf7ff] p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h3 className="text-xs font-semibold text-[#4a3168]">训练语料（教师合成）</h3>
                    <p className="mt-1 text-[11px] leading-5 text-[#5b6b6b]">
                      从这条已复核标注生成短标题 / 详情长描述 / 口语评价 3 种风格草稿。
                      它们会标记为“教师合成（teacher_synthetic）”，不冒充真实手写，进入语料队列后仍需提交并由复核员审核。
                    </p>
                  </div>
                  <button
                    className="rounded-lg bg-[#5b3b84] px-4 py-2 text-xs font-medium text-white disabled:opacity-50"
                    disabled={corpusGenerating || saving}
                    onClick={openCorpusModal}
                    type="button"
                  >
                    生成训练语料
                  </button>
                </div>
                <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px] text-[#5b6b6b]">
                  {corpusExistingLoading ? (
                    <span>正在检查已生成风格…</span>
                  ) : corpusExistingError ? (
                    <>
                      <span className="text-[#a4452e]">
                        已生成风格检查失败：{corpusExistingError}
                      </span>
                      <button
                        className="rounded-md border border-[#d9e2e0] bg-white px-2 py-1 text-[10px] text-[#0f6b5c] disabled:opacity-50"
                        disabled={corpusExistingLoading}
                        onClick={() => void reloadCorpusExisting(annotation.id)}
                        type="button"
                      >
                        重试
                      </button>
                    </>
                  ) : corpusExisting.length > 0 ? (
                    <>
                      <span>已生成风格：</span>
                      {KG_TEACHER_STYLES.filter((style) =>
                        corpusExisting.some((sample) => sample.style === style.key),
                      ).map((style) => (
                        <span
                          className="rounded-md border border-[#d9c6f0] bg-white px-2 py-1 text-[10px] text-[#5b3b84]"
                          key={style.key}
                        >
                          {style.label} · {kgStatusLabel(
                            corpusExisting.find((sample) => sample.style === style.key)?.status ?? "draft",
                          )}
                        </span>
                      ))}
                    </>
                  ) : (
                    <span>尚未生成教师合成草稿。</span>
                  )}
                </div>
              </div>
            ) : null}

            <div className="mt-6">
              <Link className="text-xs text-[#0f6b5c] hover:underline" href="/label">
                ← 返回标注队列
              </Link>
            </div>
          </section>
        </div>
      </div>

      {corpusOpen && canGenerateCorpus && annotation ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#0b1f1c]/40 p-4"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) closeCorpusModal();
          }}
        >
          <div
            aria-label="生成训练语料"
            aria-modal="true"
            className="max-h-[90vh] w-full max-w-xl overflow-y-auto rounded-2xl bg-white p-5 shadow-xl"
            role="dialog"
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="text-base font-bold">生成训练语料</h2>
                <p className="mt-1 text-[11px] leading-5 text-[#5b6b6b]">
                  来源标注：<span className="break-all">{annotation.id}</span>
                  <br />
                  这是教师合成语料（teacher_synthetic），不是真实手写；生成后仍需人工核对、提交与复核。
                </p>
              </div>
              <button
                aria-label="关闭"
                className="text-lg leading-none text-[#8a9a9a] disabled:opacity-40"
                disabled={corpusGenerating}
                onClick={closeCorpusModal}
                type="button"
              >
                ×
              </button>
            </div>

            <div className="mt-4 space-y-2">
              {KG_TEACHER_STYLES.map((style) => {
                const existing = corpusExisting.find((sample) => sample.style === style.key);
                const disabled = corpusGenerating || Boolean(existing && !corpusForce);
                const checked =
                  corpusStyles.includes(style.key) && (!existing || corpusForce);
                return (
                  <label
                    className={`flex items-start gap-3 rounded-xl border p-3 ${
                      disabled
                        ? "border-[#e1e9e6] bg-[#f7faf9] text-[#8a9a9a]"
                        : "border-[#d9e2e0] bg-white"
                    }`}
                    key={style.key}
                  >
                    <input
                      checked={checked}
                      className="mt-0.5 h-3.5 w-3.5 accent-[#5b3b84]"
                      disabled={disabled}
                      onChange={(event) => {
                        setCorpusStyles((current) => {
                          if (event.target.checked) {
                            return current.includes(style.key)
                              ? current
                              : [...current, style.key];
                          }
                          return current.filter((item) => item !== style.key);
                        });
                        setCorpusError("");
                        setCorpusResult(null);
                      }}
                      type="checkbox"
                    />
                    <span className="min-w-0">
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className="text-xs font-medium text-[#173b36]">{style.label}</span>
                        <span className="font-mono text-[10px] text-[#8a9a9a]">{style.key}</span>
                        {existing ? (
                          <span className="rounded-md border border-[#d9c6f0] bg-[#f4effc] px-1.5 py-0.5 text-[10px] text-[#5b3b84]">
                            已生成 · {kgStatusLabel(existing.status)}
                          </span>
                        ) : null}
                      </span>
                      <span className="mt-1 block text-[11px] leading-5 text-[#5b6b6b]">
                        {style.description}
                      </span>
                    </span>
                  </label>
                );
              })}
            </div>

            {corpusExisting.length > 0 ? (
              <label className="mt-3 flex items-start gap-2 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-[11px] text-[#9a6512]">
                <input
                  checked={corpusForce}
                  className="mt-0.5 h-3.5 w-3.5"
                  disabled={corpusGenerating}
                  onChange={(event) => {
                    setCorpusForce(event.target.checked);
                    setCorpusError("");
                    setCorpusResult(null);
                  }}
                  type="checkbox"
                />
                <span>
                  强制重新生成已有风格（会覆盖原草稿，保留样本 id 并重置为草稿，之后仍需重新提交/复核）
                </span>
              </label>
            ) : null}

            {corpusExistingLoading ? (
              <p className="mt-3 text-[11px] text-[#8a9a9a]">正在检查已生成风格…</p>
            ) : null}
            {corpusExistingError ? (
              <div className="mt-3 flex flex-wrap items-center gap-2 rounded-lg border border-[#efd3a3] bg-[#fdf1de] px-3 py-2 text-[11px] text-[#9a6512]">
                <span>已生成风格检查失败：{corpusExistingError}</span>
                <button
                  className="rounded-md border border-[#d9e2e0] bg-white px-2 py-1 text-[10px] text-[#0f6b5c] disabled:opacity-50"
                  disabled={corpusExistingLoading}
                  onClick={() => void reloadCorpusExisting(annotation.id)}
                  type="button"
                >
                  重试
                </button>
              </div>
            ) : null}

            {corpusResult && corpusResult.createdCount > 0 ? (
              <div className="mt-3 rounded-lg border border-[#cfe0da] bg-[#eaf4f0] px-3 py-3 text-[11px] text-[#0f6b5c]">
                <p className="font-medium">
                  已生成 {corpusResult.createdCount} 条草稿，待复核
                </p>
                <p className="mt-1 leading-5">
                  来源已标记为“教师合成（teacher_synthetic）”，不会冒充真实手写；草稿已进入语料队列的“待处理”状态，仍需提交并由复核员审核。
                </p>
                {corpusResult.warnings.length > 0 ? (
                  <p className="mt-1 leading-5 text-[#9a6512]">
                    提示：{corpusResult.warnings.join("；")}
                  </p>
                ) : null}
                <Link
                  className="mt-2 inline-block font-medium underline"
                  href="/kg-data"
                >
                  去语料队列 →
                </Link>
              </div>
            ) : null}

            {corpusError ? (
              <div
                className="mt-3 rounded-lg border border-[#f0c9c0] bg-[#fdf0ed] px-3 py-2 text-[11px] leading-5 text-[#a4452e]"
                role="alert"
              >
                {corpusError}
              </div>
            ) : null}

            <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-[#e1e9e6] pt-4">
              <span className="text-[10px] text-[#8a9a9a]">
                默认全选 3 种风格；已有风格默认跳过，可用“强制重新生成”覆盖。
              </span>
              <div className="flex items-center gap-2">
                <button
                  className="rounded-lg border border-[#d9e2e0] bg-white px-4 py-2 text-xs text-[#5b6b6b] disabled:opacity-50"
                  disabled={corpusGenerating}
                  onClick={closeCorpusModal}
                  type="button"
                >
                  取消
                </button>
                <button
                  className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-xs font-medium text-white disabled:cursor-not-allowed disabled:opacity-50"
                  disabled={corpusGenerating || selectedCorpusStyles().length === 0}
                  onClick={() => void handleGenerateCorpus()}
                  type="button"
                >
                  {corpusGenerating
                    ? "生成中…"
                    : selectedCorpusStyles().length > 0
                      ? `生成 ${selectedCorpusStyles().length} 种风格草稿`
                      : "已有风格已生成"}
                </button>
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </main>
  );
}


function LabelFallback() {
  return (
    <main className="min-h-screen bg-[#f2f5f6] text-[#1f2a2a]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">
        正在加载标注任务…
      </div>
    </main>
  );
}

/**
 * 标注详情页入口：只做 Suspense 包裹，真正逻辑在内部视图。
 * Next 16 预渲染 /label/[id] 时，useParams 读取路由段属于动态 API，
 * 没有 Suspense 边界会在 build 阶段报错；fallback 同时作为首屏加载提示。
 */
export default function Page() {
  return (
    <Suspense fallback={<LabelFallback />}>
      <LabelDetailView />
    </Suspense>
  );
}
