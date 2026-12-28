"use client";

/**
 * 单条知识图谱训练语料标注页（/kg-data/[id]）
 *
 * 位置：语料队列点进来的核心工作页；左侧商品参考，中间原文 + 实体高亮，右侧实体/关系编辑与复核。
 * 输入：路由参数 id；`GET /kg-text-samples/{id}` 返回样本；商品/图片只用于左侧只读参考。
 * 输出：保存草稿、提交复核、复核通过/驳回；所有接口以 t128 后端契约为准。
 *
 * 依赖：useParams/useAuth、kg-text-samples API、lib/kg-data（ontology 端点过滤、
 *       前端同口径校验、文本编辑后的实体偏移修复）。
 *
 * 阅读顺序：
 * 1. 角色与权限推导（editable / canReviewThis / selfReviewBlocked）；
 * 2. 加载 effect（样本 + 商品参考）；
 * 3. 文本选择 -> 实体 -> 关系 的编辑链；
 * 4. 保存/提交/复核三个动作。
 *
 * 坑 1：实体 start/end 是字符偏移，不是像素；原文一旦被修改，旧实体会失效。
 *       本页用 reconcileEntitiesAfterTextChange 自动平移/删除受影响的实体，不留下错误 span。
 * 坑 2：负例（negative）要求 relations 为空且 note 非空；勾选负例时页面会清空关系并禁用
 *       关系编辑区，这和后端提交校验一致，避免“界面上没报错、提交时 422”。
 * 坑 3：后端只允许对 draft/rejected 保存；保存 rejected 样本会把它改回 draft 并清空
 *       reviewer/review_note。提交前页面先 PATCH 保存再 POST submit，保证提交的是最新内容。
 * 坑 4：复核员和标注员是不同账号；admin 也不能复核自己标注的样本（前端提前禁用，
 *       最终由后端 403 兜底）。
 */

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { SiteHeader } from "@/components/site-header";
import { useAuth } from "@/components/auth-provider";
import { KgDeleteDialog } from "@/components/kg-delete-dialog";
import {
  API_BASE,
  ATTRIBUTE_LABELS,
  deleteKgTextSample,
  getKgTextSample,
  getProduct,
  listProductImages,
  reviewKgTextSample,
  submitKgTextSample,
  updateKgTextSample,
  type AttributeValue,
  type KgEntity,
  type KgRelation,
  type KgTextSample,
  type Product,
  type ProductImage,
} from "@/lib/api";
import {
  KG_ENTITY_LABELS,
  KG_RELATION_LABELS,
  kgEntityTypesForGarment,
  kgEntityLabel,
  kgHighlightSegments,
  kgRelationAllows,
  kgRelationKey,
  kgRelationLabel,
  kgRelationOptionsForHead,
  kgSourceLabel,
  kgSplitLabel,
  kgStatusLabel,
  kgTeacherStyleLabel,
  nextKgEntityId,
  reconcileEntitiesAfterTextChange,
  suggestKgRelationsForEntity,
  validateKgSample,
  type KgEntityType,
} from "@/lib/kg-data";

type BusyAction = "save" | "submit" | "approve" | "reject" | "delete" | null;

const ENTITY_STYLES: Record<string, string> = {
  Product: "border-[#e7c07e] bg-[#fff5e4] text-[#7a5317]",
  Craft: "border-[#a9d3c8] bg-[#eaf6f2] text-[#0f5f53]",
  Cup: "border-[#b6cbe8] bg-[#eef4fc] text-[#2d4f7c]",
  Fabric: "border-[#c4b5e3] bg-[#f4effc] text-[#533b80]",
  Feature: "border-[#e5b3cd] bg-[#fdf0f6] text-[#7e3158]",
  Scenario: "border-[#a9d8b9] bg-[#edf8f0] text-[#23633a]",
  Fit: "border-[#f0b6b0] bg-[#fdf0ee] text-[#8a352b]",
  Gusset: "border-[#e6c08e] bg-[#fdf4e8] text-[#7d5220]",
};

const ENTITY_ACCENT: Record<string, string> = {
  Product: "border-[#c78f33]",
  Craft: "border-[#0f6b5c]",
  Cup: "border-[#4d76ad]",
  Fabric: "border-[#7b5bb0]",
  Feature: "border-[#b54880]",
  Scenario: "border-[#3d8f57]",
  Fit: "border-[#c0594d]",
  Gusset: "border-[#b8782f]",
};

function entityStyle(type: string) {
  return ENTITY_STYLES[type] ?? "border-[#d9e2e0] bg-[#f4f7f6] text-[#3b4b4a]";
}

function entityAccent(type: string) {
  return ENTITY_ACCENT[type] ?? "border-[#8a9a9a]";
}

function statusClass(status: string) {
  if (status === "draft") {
    return "border-[#d9e2e0] bg-[#f4f7f6] text-[#5b6b6b]";
  }
  if (status === "rejected") {
    return "border-[#f0c9c0] bg-[#fdf0ed] text-[#a4452e]";
  }
  if (status === "submitted") {
    return "border-[#efd3a3] bg-[#fdf1de] text-[#9a6512]";
  }
  if (status === "reviewed") {
    return "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]";
  }
  return "border-[#d9e2e0] bg-white text-[#5b6b6b]";
}

function imageSrc(url: string | null | undefined) {
  if (!url) return null;
  return url.startsWith("http") ? url : `${API_BASE}${url}`;
}

function errorMessage(err: unknown, fallback: string) {
  return err instanceof Error ? err.message : fallback;
}

function displayValue(value: string | string[] | undefined) {
  if (Array.isArray(value)) return value.join(" / ");
  return value || "—";
}

function attributeEntries(product: Product | null) {
  const attributes = product?.attributes as
    | { items?: Record<string, AttributeValue> }
    | undefined;
  const items = attributes?.items;
  if (!items) return [];
  return Object.entries(items).map(([key, item]) => ({
    key,
    label: ATTRIBUTE_LABELS[key] ?? key,
    value: displayValue(item.value),
  }));
}

function KgDataDetailView() {
  const params = useParams<{ id: string }>();
  const sampleId = params.id;
  const router = useRouter();
  const { user, loading: authLoading, canReview } = useAuth();
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const messageRef = useRef<HTMLDivElement>(null);

  const [sample, setSample] = useState<KgTextSample | null>(null);
  const [product, setProduct] = useState<Product | null>(null);
  const [images, setImages] = useState<ProductImage[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [reloadKey, setReloadKey] = useState(0);

  const [text, setText] = useState("");
  const [entities, setEntities] = useState<KgEntity[]>([]);
  const [relations, setRelations] = useState<KgRelation[]>([]);
  const [autoRelationKeys, setAutoRelationKeys] = useState<string[]>([]);
  const [negative, setNegative] = useState(false);
  const [note, setNote] = useState("");
  const [reviewNote, setReviewNote] = useState("");

  const [selection, setSelection] = useState<{ start: number; end: number } | null>(null);
  const [entityType, setEntityType] = useState<KgEntityType>("Product");
  const [headId, setHeadId] = useState("");
  const [relationType, setRelationType] = useState("");
  const [tailId, setTailId] = useState("");

  const [localError, setLocalError] = useState("");
  const [notice, setNotice] = useState("");
  const [busyAction, setBusyAction] = useState<BusyAction>(null);
  const busy = busyAction !== null;
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteError, setDeleteError] = useState("");

  // 用样本回填表单；保存/提交/复核后都用后端返回值同步，避免界面状态与 DB 漂移。
  const syncFromSample = useCallback((next: KgTextSample) => {
    setSample(next);
    setText(next.text ?? "");
    setEntities(next.entities ?? []);
    setRelations(next.relations ?? []);
    setAutoRelationKeys([]);
    setNegative(Boolean(next.negative));
    setNote(next.note ?? "");
    setReviewNote(next.review_note ?? "");
    setSelection(null);
    setHeadId("");
    setRelationType("");
    setTailId("");
  }, []);

  // 未登录回登录页（带 next 保留回跳）；普通用户送回 /my。效果和加载 effect 都以 authLoading 为先。
  useEffect(() => {
    if (authLoading) return;
    if (!user) {
      router.replace(`/login?next=${encodeURIComponent(`/kg-data/${sampleId}`)}`);
      return;
    }
    if (user.role === "user") {
      router.replace("/my");
    }
  }, [authLoading, user, sampleId, router]);

  // 角色通过后才拉样本和商品参考，避免 reviewer 看不到的样本被提前请求。
  useEffect(() => {
    if (authLoading || !user || user.role === "user") return;
    let cancelled = false;

    async function load() {
      try {
        const nextSample = await getKgTextSample(sampleId);
        if (cancelled) return;
        syncFromSample(nextSample);

        const [productResult, imageResult] = await Promise.allSettled([
          getProduct(nextSample.product_id),
          listProductImages(nextSample.product_id),
        ]);
        if (cancelled) return;
        if (productResult.status === "fulfilled") {
          setProduct(productResult.value);
        }
        if (imageResult.status === "fulfilled") {
          setImages(imageResult.value);
        }
        setLoading(false);
      } catch (err) {
        if (cancelled) return;
        setLoadError(errorMessage(err, "加载训练语料失败"));
        setLoading(false);
      }
    }

    void load();
    return () => {
      cancelled = true;
    };
  }, [sampleId, authLoading, user, syncFromSample, reloadKey]);

  // 品类来自已加载商品；未加载时 sample.category 作为兜底。
  const garmentType = product?.garment_type ?? sample?.category ?? "";
  const allowedEntityTypes = useMemo(
    () => kgEntityTypesForGarment(garmentType),
    [garmentType],
  );

  // 校验/操作错误统一显示在表单顶部；错误出现时滚动到可见位置，避免在底部点提交后看不到原因。
  useEffect(() => {
    if (localError) {
      messageRef.current?.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }, [localError]);

  const editableStatus = sample?.status === "draft" || sample?.status === "rejected";
  const canEdit =
    !!sample &&
    !!user &&
    editableStatus &&
    (user.role === "admin" ||
      (user.role === "labeler" && sample.labeler_id === user.id));
  const isOwnSample = !!sample && !!user && sample.labeler_id === user.id;
  const selfReviewBlocked =
    !!sample && !!user && canReview && sample.status === "submitted" && isOwnSample;
  const canReviewThis =
    !!sample && !!user && canReview && sample.status === "submitted" && !isOwnSample;
  const canDeleteSample =
    !!sample &&
    !!user &&
    (user.role === "admin" ||
      (user.role === "labeler" &&
        sample.labeler_id === user.id &&
        editableStatus));

  const sortedEntities = useMemo(
    () => [...entities].sort((a, b) => a.start - b.start || a.end - b.end),
    [entities],
  );
  const entityMap = useMemo(
    () => new Map(entities.map((entity) => [entity.id, entity])),
    [entities],
  );
  const highlightSegments = useMemo(
    () => kgHighlightSegments(text, entities),
    [text, entities],
  );
  const effectiveEntityType = allowedEntityTypes.includes(entityType)
    ? entityType
    : "Product";
  const headEntity = headId ? (entityMap.get(headId) ?? null) : null;
  const relationOptions = headEntity
    ? kgRelationOptionsForHead(headEntity.type, garmentType)
    : [];
  const tailOptions =
    headEntity && relationType
      ? sortedEntities.filter(
          (entity) =>
            entity.id !== headEntity.id &&
            kgRelationAllows(relationType, headEntity.type, entity.type),
        )
      : [];
  const attributeRows = useMemo(() => attributeEntries(product), [product]);
  const productImages = useMemo(() => {
    const urls = images.map((image) => image.image_url).filter(Boolean);
    if (product?.image_url && !urls.includes(product.image_url)) {
      urls.unshift(product.image_url);
    }
    return urls.map(imageSrc).filter((url): url is string => Boolean(url));
  }, [images, product]);

  function captureSelection() {
    if (!canEdit) return;
    const element = textareaRef.current;
    if (!element) return;
    const start = element.selectionStart ?? 0;
    const end = element.selectionEnd ?? 0;
    setSelection(start < end ? { start, end } : null);
  }

  function handleTextChange(nextText: string) {
    if (!canEdit) return;
    const reconciled = reconcileEntitiesAfterTextChange(
      text,
      nextText,
      entities,
      relations,
    );
    setText(nextText);
    setEntities(reconciled.entities);
    setRelations(reconciled.relations);
    setSelection(null);
    setNotice("");
    setLocalError("");
    if (reconciled.removed > 0) {
      setLocalError(
        `原文修改后，${reconciled.removed} 个实体因跨过修改区域被移除，请重新选择并添加。`,
      );
    }
    if (headId && !reconciled.entities.some((entity) => entity.id === headId)) {
      setHeadId("");
      setRelationType("");
      setTailId("");
    } else if (tailId && !reconciled.entities.some((entity) => entity.id === tailId)) {
      setTailId("");
    }
  }

  function addEntity() {
    if (!canEdit) return;
    if (!selection) {
      setLocalError("请先在原文中拖选一段文字，再点击“添加选中实体”。");
      return;
    }
    let { start, end } = selection;
    // 选区首尾的空白不纳入实体，避免把空格算进 span；原文切片仍严格按 [start, end)。
    while (start < end && /\s/.test(text[start])) start += 1;
    while (end > start && /\s/.test(text[end - 1])) end -= 1;
    if (start >= end) {
      setLocalError("选中的内容为空或只有空白字符，请重新选择。");
      return;
    }
    if (entities.some((entity) => start < entity.end && end > entity.start)) {
      setLocalError("实体不能重叠，请重新选择不重叠的文字。");
      return;
    }
    const entityText = text.slice(start, end);
    if (!entityText) {
      setLocalError("选区已失效，请重新选择原文。");
      return;
    }
    const nextEntity: KgEntity = {
      id: nextKgEntityId(entities),
      type: effectiveEntityType,
      text: entityText,
      start,
      end,
    };
    const nextEntities = [...entities, nextEntity].sort((a, b) => a.start - b.start);
    const existingKeys = new Set(relations.map(kgRelationKey));
    const suggestions = negative
      ? []
      : suggestKgRelationsForEntity(
          nextEntities,
          relations,
          nextEntity.id,
          text,
          garmentType,
        );
    const added = suggestions.filter((relation) => !existingKeys.has(kgRelationKey(relation)));
    setEntities(nextEntities);
    setRelations([...relations, ...added]);
    if (added.length > 0) {
      setAutoRelationKeys((keys) => [
        ...new Set([...keys, ...added.map(kgRelationKey)]),
      ]);
      setNotice(
        `已根据品类和实体类型自动补充 ${added.length} 条关系，请核对；可手动删除或修改。`,
      );
    } else {
      setNotice("");
    }
    setSelection(null);
    setLocalError("");
  }

  function removeEntity(entityId: string) {
    if (!canEdit) return;
    const nextEntities = entities.filter((entity) => entity.id !== entityId);
    const nextRelations = relations.filter(
      (relation) => relation.head !== entityId && relation.tail !== entityId,
    );
    setEntities(nextEntities);
    setRelations(nextRelations);
    setAutoRelationKeys((keys) =>
      keys.filter((key) => nextRelations.some((relation) => kgRelationKey(relation) === key)),
    );
    if (headId === entityId) {
      setHeadId("");
      setRelationType("");
      setTailId("");
    } else if (tailId === entityId) {
      setTailId("");
    }
    setLocalError("");
    setNotice("");
  }

  function handleHeadChange(nextHeadId: string) {
    setHeadId(nextHeadId);
    setRelationType("");
    setTailId("");
    setLocalError("");
  }

  function handleRelationChange(nextRelation: string) {
    setRelationType(nextRelation);
    setTailId("");
    setLocalError("");
  }

  function handleNegativeChange(checked: boolean) {
    if (!canEdit) return;
    setNegative(checked);
    setLocalError("");
    setNotice("");
    if (checked) {
      // 负例语义就是“没有关系”；不清空的话提交必然被后端 422 拒绝。
      const removed = relations.length;
      setRelations([]);
      setAutoRelationKeys([]);
      setHeadId("");
      setRelationType("");
      setTailId("");
      if (removed > 0) {
        setNotice(`已切换为无关系负例，原有 ${removed} 条关系已清空。`);
      }
    }
  }

  function addRelation() {
    if (!canEdit) return;
    if (negative) {
      setLocalError("当前是无关系负例，不能添加关系；如需添加请先取消勾选负例。");
      return;
    }
    const head = entityMap.get(headId);
    const tail = entityMap.get(tailId);
    if (!head || !tail || !relationType) {
      setLocalError("请依次选择头实体、关系类型和尾实体。");
      return;
    }
    if (!kgRelationAllows(relationType, head.type, tail.type)) {
      setLocalError("该关系不允许连接这两个实体类型，请重新选择。");
      return;
    }
    if (
      relations.some(
        (relation) =>
          relation.head === head.id &&
          relation.relation === relationType &&
          relation.tail === tail.id,
      )
    ) {
      setLocalError("这条关系已经存在，无需重复添加。");
      return;
    }
    const nextRelation = { head: head.id, relation: relationType, tail: tail.id };
    setRelations([...relations, nextRelation]);
    setAutoRelationKeys((keys) => keys.filter((key) => key !== kgRelationKey(nextRelation)));
    setRelationType("");
    setTailId("");
    setLocalError("");
    setNotice("");
  }

  function removeRelation(index: number) {
    if (!canEdit) return;
    const removed = relations[index];
    setRelations(relations.filter((_, relationIndex) => relationIndex !== index));
    if (removed) {
      setAutoRelationKeys((keys) => keys.filter((key) => key !== kgRelationKey(removed)));
    }
    setLocalError("");
    setNotice("");
  }

  async function handleSave() {
    if (!sample || busy) return;
    const problem = validateKgSample(
      { text, entities, relations, negative, note },
      "draft",
      garmentType,
    );
    if (problem) {
      setLocalError(problem);
      return;
    }
    const wasRejected = sample.status === "rejected";
    setBusyAction("save");
    setLocalError("");
    setNotice("");
    try {
      const saved = await updateKgTextSample(sample.id, {
        text,
        entities,
        relations,
        negative,
        note,
      });
      syncFromSample(saved);
      setNotice(
        wasRejected
          ? "已保存为草稿，原复核记录已清空；修改完成后可重新提交复核。"
          : "草稿已保存。",
      );
    } catch (err) {
      setLocalError(errorMessage(err, "保存草稿失败"));
    } finally {
      setBusyAction(null);
    }
  }

  async function handleSubmit() {
    if (!sample || busy) return;
    const problem = validateKgSample(
      { text, entities, relations, negative, note },
      "submit",
      garmentType,
    );
    if (problem) {
      setLocalError(problem);
      return;
    }
    setBusyAction("submit");
    setLocalError("");
    setNotice("");
    try {
      // 提交接口不接收表单体，必须先保存当前内容；rejected 样本保存后后端回到 draft。
      const saved = await updateKgTextSample(sample.id, {
        text,
        entities,
        relations,
        negative,
        note,
      });
      syncFromSample(saved);
      const submitted = await submitKgTextSample(sample.id);
      syncFromSample(submitted);
      setNotice("已提交，等待复核。复核期间内容只读。");
    } catch (err) {
      setLocalError(errorMessage(err, "提交失败"));
    } finally {
      setBusyAction(null);
    }
  }

  async function handleReview(decision: "approved" | "rejected") {
    if (!sample || busy) return;
    if (decision === "rejected" && !reviewNote.trim()) {
      setLocalError("驳回时必须填写原因，标注员会看到这段备注。");
      return;
    }
    setBusyAction(decision === "approved" ? "approve" : "reject");
    setLocalError("");
    setNotice("");
    try {
      const updated = await reviewKgTextSample(sample.id, {
        decision,
        note: reviewNote.trim() || undefined,
      });
      syncFromSample(updated);
      setNotice(
        decision === "approved"
          ? "复核已通过，样本已进入“已复核”，可被管理员导出。"
          : "已驳回，标注员修改后可重新提交复核。",
      );
    } catch (err) {
      setLocalError(errorMessage(err, "复核失败"));
    } finally {
      setBusyAction(null);
    }
  }

  async function handleDelete() {
    if (!sample || busy) return;
    setBusyAction("delete");
    setDeleteError("");
    try {
      await deleteKgTextSample(sample.id);
      setDeleteOpen(false);
      // 用 replace 返回队列：避免浏览器回退时重新打开已被删除的详情。
      router.replace("/kg-data");
    } catch (err) {
      // 403/404 detail 为中文，保留在弹窗中让用户知道没有删成功。
      setDeleteError(errorMessage(err, "删除训练语料失败"));
    } finally {
      setBusyAction(null);
    }
  }

  if (authLoading || (loading && !sample)) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">加载中…</div>
      </main>
    );
  }

  if (!user) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <h1 className="text-xl font-bold">请先登录</h1>
          <Link
            className="mt-4 inline-block text-sm text-[#0f6b5c] hover:underline"
            href={`/login?next=${encodeURIComponent(`/kg-data/${sampleId}`)}`}
          >
            去登录 →
          </Link>
        </div>
      </main>
    );
  }

  if (user.role === "user") {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <h1 className="text-xl font-bold">普通用户无法访问训练语料</h1>
          <p className="mt-2 text-sm text-[#5b6b6b]">
            正在返回
            <Link className="mx-1 text-[#0f6b5c] hover:underline" href="/my">
              我的记录
            </Link>
            …
          </p>
        </div>
      </main>
    );
  }

  if (loadError || !sample) {
    return (
      <main className="min-h-screen bg-[#f2f5f6]">
        <SiteHeader />
        <div className="mx-auto max-w-6xl px-6 py-16">
          <h1 className="text-xl font-bold">训练语料加载失败</h1>
          <p className="mt-2 text-sm text-[#a4452e]">
            {loadError || "未找到这条训练语料。"}
          </p>
          <p className="mt-3 text-xs leading-5 text-[#8a9a9a]">
            复核员只能查看已提交/已复核的语料；草稿和已驳回样本不可见。
          </p>
          <div className="mt-6 flex flex-wrap items-center gap-4">
            <button
              className="rounded-lg bg-[#0f6b5c] px-4 py-2 text-sm font-medium text-white hover:bg-[#0c5a4d]"
              onClick={() => {
                setLoading(true);
                setLoadError("");
                setProduct(null);
                setImages([]);
                setReloadKey((key) => key + 1);
              }}
              type="button"
            >
              重试
            </button>
            <Link className="text-sm text-[#0f6b5c] hover:underline" href="/kg-data">
              ← 返回语料队列
            </Link>
          </div>
        </div>
      </main>
    );
  }

  const labelerName =
    sample.labeler_display_name || sample.labeler_username || "—";
  const reviewerName =
    sample.reviewer_display_name || sample.reviewer_username || "—";
  const productCategory = garmentType;
  const canShowFooter = canEdit || canReviewThis || Boolean(localError) || Boolean(notice);
  const categoryText =
    productCategory === "bra"
      ? "文胸"
      : productCategory === "women_panty"
        ? "女裤"
        : productCategory === "men_panty"
          ? "男裤"
          : productCategory || "—";

  return (
    <main className="min-h-screen bg-[#f2f5f6]">
      <SiteHeader />
      <div className="mx-auto max-w-6xl px-6 py-8">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <Link
              className="text-xs text-[#8a9a9a] hover:text-[#0f6b5c]"
              href="/kg-data"
            >
              ← 返回语料队列
            </Link>
            <p className="mt-3 text-[11px] font-semibold tracking-[0.18em] text-[#8a9a9a]">
              KNOWLEDGE GRAPH · CORPUS ANNOTATION
            </p>
            <h1 className="mt-2 break-words text-2xl font-bold tracking-tight text-[#173b36]">
              {product?.title || "训练语料标注"}
            </h1>
            <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-[#5b6b6b]">
              <span
                className={`rounded-md border px-2 py-0.5 text-[11px] font-medium ${statusClass(sample.status)}`}
              >
                {kgStatusLabel(sample.status)}
              </span>
              <span className="rounded-md border border-[#d9e2e0] bg-white px-2 py-0.5 text-[11px]">
                品类：{categoryText}
              </span>
              <span className="rounded-md border border-[#d9e2e0] bg-white px-2 py-0.5 text-[11px]">
                标注员：{labelerName}
              </span>
              {sample.reviewer_id || sample.reviewer_display_name || sample.reviewer_username ? (
                <span className="rounded-md border border-[#d9e2e0] bg-white px-2 py-0.5 text-[11px]">
                  复核员：{reviewerName}
                </span>
              ) : null}
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-2 text-[11px] text-[#5b6b6b]">
            <span className="rounded-md border border-[#cfe0da] bg-[#eaf4f0] px-2 py-1 text-[#0f6b5c]">
              split：{kgSplitLabel(sample.split)}（只读）
            </span>
            <span
              className={`rounded-md border px-2 py-1 ${
                sample.source === "teacher_synthetic"
                  ? "border-[#d9c6f0] bg-[#f4effc] text-[#5b3b84]"
                  : "border-[#cfe0da] bg-[#eaf4f0] text-[#0f6b5c]"
              }`}
            >
              来源：{kgSourceLabel(sample.source)}
            </span>
            {sample.style ? (
              <span className="rounded-md border border-[#efd3a3] bg-[#fdf1de] px-2 py-1 text-[#9a6512]">
                风格：{kgTeacherStyleLabel(sample.style)}
              </span>
            ) : null}
            {canDeleteSample ? (
              <button
                className="rounded-md border border-[#f0c9c0] bg-white px-2 py-1 text-[11px] font-medium text-[#a4452e] hover:bg-[#fdf0ed] disabled:cursor-not-allowed disabled:opacity-50"
                disabled={busy}
                onClick={() => {
                  setDeleteError("");
                  setDeleteOpen(true);
                }}
                type="button"
              >
                删除语料
              </button>
            ) : null}
          </div>
        </div>
        {sample.annotation_id ? (
          <p className="mt-2 break-all text-[11px] text-[#8a9a9a]">
            来源标注（annotation_id）：{sample.annotation_id}
            {sample.teacher_model ? ` · 教师模型：${sample.teacher_model}` : ""}
            {sample.source === "teacher_synthetic"
              ? " · 教师合成语料，仍需人工复核，不代表真实手写语料"
              : ""}
          </p>
        ) : null}

        {/* 桌面端三栏：左商品参考（只读）、中原文标注、右实体/关系；窄屏自动单栏堆叠。 */}
        <div className="mt-6 grid gap-5 lg:grid-cols-[230px_minmax(0,1fr)_minmax(0,1fr)]">
          {/* 左侧：商品图片/属性参考，只读。目的是给标注员核对商品事实，而不是把属性直接抄成实体。 */}
          <aside className="min-w-0">
            <div className="rounded-2xl border border-[#d9e2e0] bg-white p-4">
              <div className="flex items-baseline justify-between gap-2">
                <h2 className="text-sm font-semibold text-[#173b36]">商品参考</h2>
                <span className="text-[10px] text-[#8a9a9a]">只读</span>
              </div>
              <p className="mt-1 text-[11px] leading-5 text-[#8a9a9a]">
                图片与结构化属性来自商品档案，仅供核对；实体必须从标注原文中选取。
              </p>

              {loading && !product ? (
                <div className="mt-4 h-48 animate-pulse rounded-xl bg-[#eef2f0]" />
              ) : productImages.length > 0 ? (
                <div className="mt-4">
                  <img
                    alt={product?.title || "商品图片"}
                    className="aspect-square w-full rounded-xl border border-[#eef2f0] bg-[#f7faf9] object-contain"
                    src={productImages[0]}
                  />
                  {productImages.length > 1 ? (
                    <div className="mt-2 grid grid-cols-3 gap-2">
                      {productImages.slice(1, 7).map((src, index) => (
                        <img
                          alt={`商品图 ${index + 2}`}
                          className="aspect-square w-full rounded-lg border border-[#eef2f0] bg-[#f7faf9] object-cover"
                          key={src}
                          src={src}
                        />
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : (
                <div className="mt-4 flex aspect-square items-center justify-center rounded-xl border border-dashed border-[#d9e2e0] text-xs text-[#8a9a9a]">
                  {product ? "暂无商品图片" : "商品参考加载失败"}
                </div>
              )}

              {product ? (
                <>
                  <h3 className="mt-4 line-clamp-2 text-sm font-semibold leading-5 text-[#173b36]">
                    {product.title}
                  </h3>
                  <p className="mt-1 text-[11px] text-[#8a9a9a]">
                    {product.sku} · {categoryText}
                  </p>
                  <dl className="mt-3 space-y-2 border-t border-[#eef2f0] pt-3">
                    {attributeRows.length > 0 ? (
                      attributeRows.map((row) => (
                        <div className="flex items-start justify-between gap-3 text-xs" key={row.key}>
                          <dt className="shrink-0 text-[#8a9a9a]">{row.label}</dt>
                          <dd className="min-w-0 break-words text-right text-[#3b4b4a]">
                            {row.value}
                          </dd>
                        </div>
                      ))
                    ) : (
                      <p className="text-[11px] text-[#8a9a9a]">暂无结构化属性数据。</p>
                    )}
                  </dl>
                </>
              ) : (
                <p className="mt-3 text-xs text-[#8a9a9a]">
                  商品资料暂时不可用，不影响语料编辑。
                </p>
              )}
            </div>
          </aside>

          {/* 中间：原文输入与高亮预览。 */}
          <section className="min-w-0 rounded-2xl border border-[#d9e2e0] bg-white p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="text-base font-bold text-[#173b36]">标注原文</h2>
                <p className="mt-1 text-xs leading-5 text-[#8a9a9a]">
                  先在原文中拖选片段，再选择实体类型添加；关系 = 头实体 → 关系类型 → 尾实体，
                  类型仅来自 ontology 的 training_only 标签层。
                </p>
              </div>
              {!canEdit ? (
                <span className="rounded-md border border-[#d9e2e0] bg-[#f4f7f6] px-2 py-1 text-[11px] text-[#5b6b6b]">
                  只读视图
                </span>
              ) : null}
            </div>

            {sample.status === "rejected" ? (
              <div className="mt-4 rounded-xl border border-[#f0c9c0] bg-[#fdf0ed] px-4 py-3 text-sm text-[#a4452e]">
                <div className="font-medium">复核已驳回，待修改后重新提交。</div>
                <p className="mt-1 text-xs leading-5">
                  驳回原因：{sample.review_note || "（复核员未填写备注）"}
                </p>
                {(sample.reviewer_display_name || sample.reviewer_username) && (
                  <p className="mt-1 text-[11px] opacity-80">
                    复核员：{reviewerName}
                    {sample.reviewed_at ? ` · ${sample.reviewed_at}` : ""}
                  </p>
                )}
              </div>
            ) : sample.status === "reviewed" ? (
              <div className="mt-4 rounded-xl border border-[#cfe0da] bg-[#eaf4f0] px-4 py-3 text-sm text-[#0f6b5c]">
                <div className="font-medium">复核已通过，样本进入已复核。</div>
                {sample.review_note ? (
                  <p className="mt-1 text-xs leading-5">复核备注：{sample.review_note}</p>
                ) : null}
                {(sample.reviewer_display_name || sample.reviewer_username) && (
                  <p className="mt-1 text-[11px] opacity-80">
                    复核员：{reviewerName}
                    {sample.reviewed_at ? ` · ${sample.reviewed_at}` : ""}
                  </p>
                )}
              </div>
            ) : sample.status === "submitted" ? (
              <div className="mt-4 rounded-xl border border-[#efd3a3] bg-[#fffaf0] px-4 py-3 text-sm text-[#9a6512]">
                已提交，等待复核。复核期间内容只读。
              </div>
            ) : null}

            {selfReviewBlocked ? (
              <div className="mt-3 rounded-xl border border-[#efd3a3] bg-[#fffaf0] px-4 py-3 text-xs leading-5 text-[#9a6512]">
                不能复核自己标注的样本：当前账号既是标注员又是复核角色，请由其他复核员处理。
              </div>
            ) : null}

            <div
              className={`mt-4 rounded-xl px-4 py-3 text-sm ${
                localError
                  ? "border border-[#f0c9c0] bg-[#fdf0ed] text-[#a4452e]"
                  : "hidden"
              }`}
              ref={messageRef}
              role={localError ? "alert" : undefined}
            >
              {localError}
            </div>
            {notice ? (
              <div className="mt-3 rounded-xl border border-[#cfe0da] bg-[#eaf4f0] px-4 py-3 text-sm text-[#0f6b5c]">
                {notice}
              </div>
            ) : null}

            <label className="mt-4 block text-xs font-medium text-[#5b6b6b]" htmlFor="kg-text">
              原文
              <span className="ml-1 font-normal text-[#8a9a9a]">
                （真实商品描述；提交需 20–300 字，草稿可先保存）
              </span>
            </label>
            <textarea
              className={`mt-1 w-full rounded-xl border px-3 py-2.5 text-sm leading-7 outline-none transition ${
                text.length > 300
                  ? "border-[#d58c7d] focus:border-[#a4452e]"
                  : "border-[#d9e2e0] focus:border-[#0f6b5c]"
              } ${canEdit ? "bg-white" : "bg-[#f7faf9] text-[#3b4b4a]"}`}
              id="kg-text"
              onSelect={captureSelection}
              onChange={(event) => handleTextChange(event.target.value)}
              placeholder="例如：无钢圈3/4杯文胸，锦纶82%氨纶18%，果冻条支撑，适合通勤。"
              readOnly={!canEdit}
              ref={textareaRef}
              rows={5}
              value={text}
            />
            <div className="mt-1 flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <span
                className={
                  text.length > 300
                    ? "text-[#a4452e]"
                    : canEdit && text.length < 20
                      ? "text-[#9a6512]"
                      : "text-[#8a9a9a]"
                }
              >
                实时字数：{text.length}/300
                {canEdit && text.length < 20 ? "（提交至少 20 字）" : ""}
              </span>
              {canEdit ? (
                <span className="text-[#8a9a9a]">
                  当前选中：
                  {selection
                    ? `「${text.slice(selection.start, selection.end)}」 [${selection.start}, ${selection.end})`
                    : "未选择"}
                </span>
              ) : null}
            </div>

            <div className="mt-3">
              <div className="text-[11px] font-medium text-[#5b6b6b]">实体高亮预览</div>
              {text ? (
                <div className="mt-1 whitespace-pre-wrap break-words rounded-xl border border-[#e3eae8] bg-[#fafcfc] px-4 py-3 text-sm leading-8 text-[#3b4b4a]">
                  {highlightSegments.map((segment, index) =>
                    segment.entity ? (
                      <span
                        className={`rounded-md border px-0.5 ${entityStyle(segment.entity.type)} ${entityAccent(segment.entity.type)}`}
                        key={`${segment.entity.id}-${index}`}
                        title={`${kgEntityLabel(segment.entity.type)} (${segment.entity.type}) · [${segment.entity.start}, ${segment.entity.end})`}
                      >
                        {segment.text}
                        <sup className="ml-0.5 text-[9px] font-normal opacity-70">
                          {kgEntityLabel(segment.entity.type)}
                        </sup>
                      </span>
                    ) : (
                      <span key={`text-${index}`}>{segment.text}</span>
                    ),
                  )}
                </div>
              ) : (
                <p className="mt-1 rounded-xl border border-dashed border-[#d9e2e0] px-4 py-4 text-xs text-[#8a9a9a]">
                  还没有原文；填写后这里会显示实体高亮。
                </p>
              )}
            </div>
          </section>

          {/* 右侧：实体与关系列表、备注和保存/复核操作。 */}
          <section className="min-w-0 rounded-2xl border border-[#d9e2e0] bg-white p-5">
            <div>
              <h2 className="text-base font-bold text-[#173b36]">实体与关系</h2>
              <p className="mt-1 text-xs leading-5 text-[#8a9a9a]">
                先添加实体，再选择头实体、关系类型和尾实体建立关系；负例只需保留实体并勾选“无关系负例”。
              </p>
            </div>
            <div className="mt-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-[#173b36]">
                  实体（{entities.length}）
                </h3>
                {canEdit ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <select
                      aria-label="实体类型"
                      className="rounded-lg border border-[#d9e2e0] bg-white px-2 py-1.5 text-xs outline-none focus:border-[#0f6b5c]"
                      onChange={(event) =>
                        setEntityType(event.target.value as KgEntityType)
                      }
                      value={effectiveEntityType}
                    >
                      {allowedEntityTypes.map((type) => (
                        <option key={type} value={type}>
                          {KG_ENTITY_LABELS[type]}（{type}）
                        </option>
                      ))}
                    </select>
                    <button
                      className="rounded-lg bg-[#0f6b5c] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:opacity-45"
                      disabled={!selection}
                      onClick={addEntity}
                      type="button"
                    >
                      添加选中实体
                    </button>
                  </div>
                ) : null}
              </div>
              {canEdit ? (
                <p className="mt-1 text-[11px] leading-5 text-[#8a9a9a]">
                  在原文中拖选一段文字（首尾空白会自动去掉），再点“添加选中实体”；
                  实体不能重叠，修改原文时页面会尽量平移已有实体。
                </p>
              ) : null}
              {sortedEntities.length === 0 ? (
                <p className="mt-2 rounded-xl border border-dashed border-[#d9e2e0] px-3 py-3 text-xs text-[#8a9a9a]">
                  {canEdit
                    ? "还没有实体。从原文中选中一段文字开始标注。"
                    : "这条语料还没有实体。"}
                </p>
              ) : (
                <ul className="mt-2 space-y-2">
                  {sortedEntities.map((entity) => (
                    <li
                      className="flex flex-wrap items-center gap-2 rounded-lg border border-[#e3eae8] px-3 py-2 text-xs"
                      key={entity.id}
                    >
                      <span
                        className={`rounded-md border px-1.5 py-0.5 text-[10px] font-medium ${entityStyle(entity.type)}`}
                      >
                        {kgEntityLabel(entity.type)}{" "}
                        <span className="font-mono opacity-70">{entity.type}</span>
                      </span>
                      <span className="break-words font-medium text-[#173b36]">
                        {entity.text}
                      </span>
                      <span className="text-[11px] text-[#8a9a9a]">
                        [{entity.start}, {entity.end}) · {entity.id}
                      </span>
                      {canEdit ? (
                        <button
                          className="ml-auto rounded-md border border-[#f0c9c0] px-2 py-0.5 text-[11px] text-[#a4452e] hover:bg-[#fdf0ed]"
                          onClick={() => removeEntity(entity.id)}
                          type="button"
                        >
                          删除
                        </button>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="mt-5 border-t border-[#eef2f0] pt-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-[#173b36]">
                  关系（{relations.length}）
                </h3>
                <label className="inline-flex items-center gap-2 text-xs text-[#5b6b6b]">
                  <input
                    checked={negative}
                    className="h-4 w-4 accent-[#0f6b5c]"
                    disabled={!canEdit}
                    onChange={(event) => handleNegativeChange(event.target.checked)}
                    type="checkbox"
                  />
                  无关系负例
                </label>
              </div>
              {negative ? (
                <p className="mt-2 rounded-lg border border-[#efd3a3] bg-[#fffaf0] px-3 py-2 text-[11px] leading-5 text-[#9a6512]">
                  已勾选无关系负例：关系编辑已禁用，提交时“标注员备注”必填；负例仍至少需要 1 个实体。
                </p>
              ) : null}

              {canEdit ? (
                <div className="mt-3 grid min-w-0 gap-2 sm:grid-cols-2">
                  <select
                    aria-label="头实体"
                    className="min-w-0 rounded-lg border border-[#d9e2e0] bg-white px-2 py-2 text-xs outline-none focus:border-[#0f6b5c] disabled:bg-[#f4f7f6] disabled:text-[#8a9a9a]"
                    disabled={negative || sortedEntities.length === 0}
                    onChange={(event) => handleHeadChange(event.target.value)}
                    value={headId}
                  >
                    <option value="">选择头实体</option>
                    {sortedEntities.map((entity) => (
                      <option key={entity.id} value={entity.id}>
                        {entity.text}（{kgEntityLabel(entity.type)}）
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label="关系类型"
                    className="min-w-0 rounded-lg border border-[#d9e2e0] bg-white px-2 py-2 text-xs outline-none focus:border-[#0f6b5c] disabled:bg-[#f4f7f6] disabled:text-[#8a9a9a]"
                    disabled={negative || !headEntity}
                    onChange={(event) => handleRelationChange(event.target.value)}
                    value={relationType}
                  >
                    <option value="">选择关系</option>
                    {relationOptions.map((relation) => (
                      <option key={relation} value={relation}>
                        {KG_RELATION_LABELS[relation]}（{relation}）
                      </option>
                    ))}
                  </select>
                  <select
                    aria-label="尾实体"
                    className="min-w-0 rounded-lg border border-[#d9e2e0] bg-white px-2 py-2 text-xs outline-none focus:border-[#0f6b5c] disabled:bg-[#f4f7f6] disabled:text-[#8a9a9a]"
                    disabled={negative || !relationType}
                    onChange={(event) => setTailId(event.target.value)}
                    value={tailId}
                  >
                    <option value="">选择尾实体</option>
                    {tailOptions.map((entity) => (
                      <option key={entity.id} value={entity.id}>
                        {entity.text}（{kgEntityLabel(entity.type)}）
                      </option>
                    ))}
                  </select>
                  <button
                    className="rounded-lg border border-[#0f6b5c] px-3 py-2 text-xs font-medium text-[#0f6b5c] hover:bg-[#eaf4f0] disabled:cursor-not-allowed disabled:border-[#d9e2e0] disabled:text-[#8a9a9a]"
                    disabled={negative || !headId || !relationType || !tailId}
                    onClick={addRelation}
                    type="button"
                  >
                    添加关系
                  </button>
                </div>
              ) : null}
              {canEdit && !negative && headEntity && relationOptions.length === 0 ? (
                <p className="mt-1 text-[11px] text-[#9a6512]">
                  该实体类型不能作为任何关系的头实体。
                </p>
              ) : null}
              {canEdit && !negative && relationType && tailOptions.length === 0 ? (
                <p className="mt-1 text-[11px] text-[#9a6512]">
                  当前头实体/关系类型下没有可选的尾实体；请先添加对应类型的实体。
                </p>
              ) : null}

              {relations.length === 0 ? (
                <p className="mt-2 rounded-xl border border-dashed border-[#d9e2e0] px-3 py-3 text-xs text-[#8a9a9a]">
                  {negative ? "负例不包含任何关系。" : "还没有关系。"}
                </p>
              ) : (
                <ul className="mt-2 space-y-2">
                  {relations.map((relation, index) => {
                    const head = entityMap.get(relation.head);
                    const tail = entityMap.get(relation.tail);
                    return (
                      <li
                        className="flex flex-wrap items-center gap-2 rounded-lg border border-[#e3eae8] px-3 py-2 text-xs"
                        key={`${relation.head}-${relation.relation}-${relation.tail}-${index}`}
                      >
                        <span className="font-medium text-[#173b36]">
                          {head?.text ?? relation.head}
                        </span>
                        <span className="rounded-md bg-[#f4f7f6] px-1.5 py-0.5 text-[11px] text-[#5b6b6b]">
                          {kgRelationLabel(relation.relation)} · {relation.relation}
                        </span>
                        <span className="text-[#8a9a9a]">→</span>
                        <span className="font-medium text-[#173b36]">
                          {tail?.text ?? relation.tail}
                        </span>
                        {autoRelationKeys.includes(kgRelationKey(relation)) ? (
                          <span className="rounded-md bg-[#fff3df] px-1.5 py-0.5 text-[10px] text-[#9a6512]">
                            自动补充
                          </span>
                        ) : null}
                        {canEdit ? (
                          <button
                            className="ml-auto rounded-md border border-[#f0c9c0] px-2 py-0.5 text-[11px] text-[#a4452e] hover:bg-[#fdf0ed]"
                            onClick={() => removeRelation(index)}
                            type="button"
                          >
                            删除
                          </button>
                        ) : null}
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>

            <div className="mt-5 border-t border-[#eef2f0] pt-4">
              <label className="block text-xs font-medium text-[#5b6b6b]" htmlFor="kg-note">
                标注员备注
                <span className="ml-1 font-normal text-[#8a9a9a]">
                  {negative ? "（负例必填）" : "（选填）"}
                </span>
              </label>
              <textarea
                className={`mt-1 w-full rounded-xl border border-[#d9e2e0] px-3 py-2 text-sm leading-6 outline-none focus:border-[#0f6b5c] ${
                  canEdit ? "bg-white" : "bg-[#f7faf9] text-[#3b4b4a]"
                }`}
                id="kg-note"
                maxLength={1000}
                onChange={(event) => {
                  setNote(event.target.value);
                  setNotice("");
                }}
                placeholder={
                  negative
                    ? "必填：说明为什么这是无关系负例（例如：句子只描述颜色，没有可抽取的实体关系）。"
                    : "可选：记录歧义、口径或需要复核员注意的地方。"
                }
                readOnly={!canEdit}
                rows={2}
                value={note}
              />
            </div>

            {canShowFooter ? (
              <div className="mt-5 border-t border-[#eef2f0] pt-4">
                {localError ? (
                  <div className="mb-3 rounded-lg border border-[#f0c9c0] bg-[#fdf0ed] px-3 py-2 text-xs leading-5 text-[#a4452e]">
                    {localError}
                  </div>
                ) : null}
                {notice ? (
                  <div className="mb-3 rounded-lg border border-[#cfe0da] bg-[#eaf4f0] px-3 py-2 text-xs leading-5 text-[#0f6b5c]">
                    {notice}
                  </div>
                ) : null}

                {canEdit ? (
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <p className="max-w-md text-[11px] leading-5 text-[#8a9a9a]">
                      {sample.status === "rejected"
                        ? "修改后可先保存草稿（会清除上次驳回记录），再单击“提交复核”。"
                        : "提交前会先保存当前编辑；提交后内容只读，需等待复核员处理。"}
                    </p>
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        className="rounded-lg border border-[#d9e2e0] px-3 py-1.5 text-sm text-[#5b6b6b] hover:bg-[#f4f7f6] disabled:cursor-not-allowed disabled:opacity-50"
                        disabled={busy}
                        onClick={() => void handleSave()}
                        type="button"
                      >
                        {busyAction === "save" ? "保存中…" : "保存草稿"}
                      </button>
                      <button
                        className="rounded-lg bg-[#0f6b5c] px-4 py-1.5 text-sm font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:opacity-50"
                        disabled={busy}
                        onClick={() => void handleSubmit()}
                        type="button"
                      >
                        {busyAction === "submit" ? "提交中…" : "提交复核"}
                      </button>
                    </div>
                  </div>
                ) : null}

                {canReviewThis ? (
                  <div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <h3 className="text-sm font-semibold text-[#173b36]">复核</h3>
                      <span className="text-[11px] text-[#8a9a9a]">
                        通过可选填备注；驳回必须填写原因
                      </span>
                    </div>
                    <label className="mt-2 block text-xs text-[#5b6b6b]" htmlFor="kg-review-note">
                      复核备注
                    </label>
                    <textarea
                      className="mt-1 w-full rounded-xl border border-[#d9e2e0] px-3 py-2 text-sm leading-6 outline-none focus:border-[#0f6b5c]"
                      disabled={busy}
                      id="kg-review-note"
                      maxLength={1000}
                      onChange={(event) => {
                        setReviewNote(event.target.value);
                        setLocalError("");
                      }}
                      placeholder="通过：可选填写确认意见；驳回：必须写明需要修改的具体问题。"
                      rows={2}
                      value={reviewNote}
                    />
                    <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
                      <button
                        className="rounded-lg border border-[#f0c9c0] px-3 py-1.5 text-sm text-[#a4452e] hover:bg-[#fdf0ed] disabled:cursor-not-allowed disabled:opacity-50"
                        disabled={busy}
                        onClick={() => void handleReview("rejected")}
                        type="button"
                      >
                        {busyAction === "reject" ? "驳回中…" : "驳回"}
                      </button>
                      <button
                        className="rounded-lg bg-[#0f6b5c] px-4 py-1.5 text-sm font-medium text-white hover:bg-[#0c5a4d] disabled:cursor-not-allowed disabled:opacity-50"
                        disabled={busy}
                        onClick={() => void handleReview("approved")}
                        type="button"
                      >
                        {busyAction === "approve" ? "通过中…" : "通过"}
                      </button>
                    </div>
                  </div>
                ) : null}
              </div>
            ) : null}
          </section>
        </div>
      </div>

      <KgDeleteDialog
        deleting={busyAction === "delete"}
        error={deleteError}
        onCancel={() => {
          if (busyAction === "delete") return;
          setDeleteOpen(false);
          setDeleteError("");
        }}
        onConfirm={() => void handleDelete()}
        open={deleteOpen}
        targetLabel={text.trim() || sample.id}
      />
    </main>
  );
}

export default function KgDataDetailPage() {
  return (
    <Suspense
      fallback={
        <main className="min-h-screen bg-[#f2f5f6]">
          <SiteHeader />
          <div className="mx-auto max-w-6xl px-6 py-16 text-sm text-[#5b6b6b]">加载中…</div>
        </main>
      }
    >
      <KgDataDetailView />
    </Suspense>
  );
}
