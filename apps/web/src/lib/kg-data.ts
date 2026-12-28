/**
 * 知识图谱训练语料的纯前端规则与工具。
 *
 * 位置：`/kg-data` 列表页与 `/kg-data/[id]` 标注页共用；不依赖 React/DOM，
 * 因此可以直接被 Node 的 `--experimental-strip-types` 最小检查脚本 import。
 *
 * 这里的 ontology 常量镜像 `apps/api/app/data/kg/ontology.json` 的 training_only 标签层
 * （实体 10 类、关系 9 类）与 `t128` 后端允许的头尾端点。
 * 为什么前端要镜像一份：后端提交时才校验，编辑器需要即时过滤“这个头实体能连哪些关系、
 * 尾实体能选哪些类型”。如果以后 ontology 变更，必须同步这里与后端；页面上的报错只是
 * 提前提示，最终仍以后端 422 校验为准。
 *
 * 阅读顺序：
 * 1. 类型与标签常量；
 * 2. 关系端点过滤（实体下拉/关系下拉的联动）；
 * 3. validateKgSample（保存/提交的校验，前端与后端规则对齐）；
 * 4. 文本编辑后实体偏移的自动修复、高亮切片。
 */

import type {
  KgEntity,
  KgRelation,
  KgSampleStatus,
  KgSplit,
  KgTeacherStyle,
} from "./api";

export const KG_ENTITY_TYPES = [
  "Product",
  "Craft",
  "Cup",
  "Strap",
  "Fabric",
  "Trim",
  "Feature",
  "Scenario",
  "Fit",
  "Gusset",
] as const;

export type KgEntityType = (typeof KG_ENTITY_TYPES)[number];

/**
 * 各品类的实体类型白名单：语料标注页只能出现当前品类真实存在的属性，
 * 防止男士内裤出现 Cup/Strap/Trim 这类文胸专属类型。
 * 该映射是 ontology 的品类投影，后端提交校验也会使用同一规则。
 */
export const KG_ENTITY_TYPES_BY_GARMENT: Record<string, readonly KgEntityType[]> = {
  bra: ["Product", "Craft", "Cup", "Strap", "Fabric", "Trim", "Feature", "Scenario"],
  women_panty: ["Product", "Craft", "Fit", "Fabric", "Feature", "Scenario", "Gusset"],
  men_panty: ["Product", "Craft", "Fit", "Fabric", "Feature", "Scenario", "Gusset"],
};

export function kgEntityTypesForGarment(garmentType?: string | null): readonly KgEntityType[] {
  return KG_ENTITY_TYPES_BY_GARMENT[garmentType ?? ""] ?? KG_ENTITY_TYPES;
}

export const KG_RELATION_TYPES = [
  "HAS_CRAFT",
  "HAS_CUP",
  "HAS_STRAP",
  "HAS_FABRIC",
  "HAS_TRIM",
  "HAS_FEATURE",
  "HAS_FIT",
  "HAS_GUSSET",
  "SUITABLE_FOR",
] as const;

export type KgRelationType = (typeof KG_RELATION_TYPES)[number];

/** 实体类型的中文展示名；与 `apps/api/app/data/kg/ontology.json` 的 training_only 层一致。 */
export const KG_ENTITY_LABELS: Record<KgEntityType, string> = {
  Product: "商品/品类",
  Craft: "工艺",
  Cup: "杯型",
  Strap: "肩带",
  Fabric: "面料",
  Trim: "花边/边饰",
  Feature: "特征/卖点",
  Scenario: "适用场景",
  Fit: "版型",
  Gusset: "裆部/囊袋",
};

/** 关系类型的展示名。页面上同时显示中文名和英文代码，方便学生对照 ontology。 */
export const KG_RELATION_LABELS: Record<KgRelationType, string> = {
  HAS_CRAFT: "工艺",
  HAS_CUP: "杯型",
  HAS_STRAP: "肩带",
  HAS_FABRIC: "面料",
  HAS_TRIM: "花边/边饰",
  HAS_FEATURE: "特征/卖点",
  HAS_FIT: "版型",
  HAS_GUSSET: "裆部/囊袋",
  SUITABLE_FOR: "适用场景",
};

/**
 * 关系允许的端点类型（来自 ontology training_only 契约）。
 * 例：HAS_FEATURE 的头可以是 Product 或 Craft，尾必须是 Feature；
 * SUITABLE_FOR 只能是 Product -> Scenario。
 */
export const KG_RELATION_ENDPOINTS: Record<
  KgRelationType,
  { from: readonly KgEntityType[]; to: readonly KgEntityType[] }
> = {
  HAS_CRAFT: { from: ["Product"], to: ["Craft"] },
  HAS_CUP: { from: ["Product"], to: ["Cup"] },
  HAS_STRAP: { from: ["Product"], to: ["Strap"] },
  HAS_FABRIC: { from: ["Product"], to: ["Fabric"] },
  HAS_TRIM: { from: ["Product"], to: ["Trim"] },
  HAS_FEATURE: { from: ["Product", "Craft"], to: ["Feature"] },
  HAS_FIT: { from: ["Product"], to: ["Fit"] },
  HAS_GUSSET: { from: ["Product"], to: ["Gusset"] },
  SUITABLE_FOR: { from: ["Product"], to: ["Scenario"] },
};

const KG_RELATION_FOR_ENTITY_TYPE: Partial<Record<KgEntityType, KgRelationType>> = {
  Craft: "HAS_CRAFT",
  Cup: "HAS_CUP",
  Strap: "HAS_STRAP",
  Fabric: "HAS_FABRIC",
  Trim: "HAS_TRIM",
  Fit: "HAS_FIT",
  Gusset: "HAS_GUSSET",
  Scenario: "SUITABLE_FOR",
};

const KG_CLAUSE_SEPARATORS = /[，。；、！？,.;!?]/;

export function kgRelationKey(relation: Pick<KgRelation, "head" | "relation" | "tail">): string {
  return `${relation.head}|${relation.relation}|${relation.tail}`;
}

function nearestCraftForFeature(
  text: string,
  feature: KgEntity,
  crafts: readonly KgEntity[],
): KgEntity | null {
  let best: { craft: KgEntity; distance: number } | null = null;
  let tied = false;
  for (const craft of crafts) {
    let between = "";
    if (feature.start >= craft.end) {
      between = text.slice(craft.end, feature.start);
    } else if (craft.start >= feature.end) {
      between = text.slice(feature.end, craft.start);
    } else {
      continue;
    }
    // 只把同一分句内、距离很近的“工艺→卖点”自动连起来；跨逗号/句号不猜。
    if (between.length > 8 || KG_CLAUSE_SEPARATORS.test(between)) continue;
    const distance = between.length;
    if (!best || distance < best.distance) {
      best = { craft, distance };
      tied = false;
    } else if (distance === best.distance) {
      tied = true;
    }
  }
  return best && !tied ? best.craft : null;
}

/**
 * 添加实体后自动补充“确定关系”。
 *
 * - 非 Feature：按实体类型映射到 Product 的固定关系（Cup→HAS_CUP 等）；
 * - Feature：优先挂到同一分句内最近的 Craft（如“果冻条支撑”），否则挂到唯一 Product；
 * - 有多个 Product、多个等距 Craft 或没有唯一 Product 时不猜，交给人工；
 * - 不处理“无关系负例”，由页面在 negative=true 时直接跳过。
 */
export function suggestKgRelationsForEntity(
  entities: readonly KgEntity[],
  relations: readonly KgRelation[],
  newEntityId: string,
  text: string,
  garmentType?: string | null,
): KgRelation[] {
  const newEntity = entities.find((entity) => entity.id === newEntityId);
  if (!newEntity) return [];
  const products = entities.filter((entity) => entity.type === "Product");
  const crafts = entities.filter((entity) => entity.type === "Craft");
  const existing = new Set(relations.map(kgRelationKey));
  const out: KgRelation[] = [];

  function add(head: KgEntity, relation: KgRelationType, tail: KgEntity) {
    if (
      !kgRelationOptionsForHead(head.type, garmentType).includes(relation) ||
      !kgRelationAllows(relation, head.type, tail.type)
    ) {
      return;
    }
    const item: KgRelation = { head: head.id, relation, tail: tail.id };
    const key = kgRelationKey(item);
    if (existing.has(key) || out.some((candidate) => kgRelationKey(candidate) === key)) return;
    out.push(item);
  }

  function addFor(entity: KgEntity) {
    if (entity.type === "Feature") {
      const craft = nearestCraftForFeature(text, entity, crafts);
      if (craft) {
        add(craft, "HAS_FEATURE", entity);
      } else if (products.length === 1) {
        add(products[0], "HAS_FEATURE", entity);
      }
      return;
    }
    const relation = isKgEntityType(entity.type)
      ? KG_RELATION_FOR_ENTITY_TYPE[entity.type]
      : undefined;
    if (relation && products.length === 1) {
      add(products[0], relation, entity);
    }
  }

  if (newEntity.type === "Product") {
    // 后补 Product 时，把之前已添加的实体一次性接上；已有多个 Product 则不猜。
    if (products.length !== 1) return [];
    for (const entity of entities) {
      if (entity.id !== newEntity.id) addFor(entity);
    }
  } else {
    addFor(newEntity);
  }
  return out;
}

export const KG_STATUS_LABELS: Record<KgSampleStatus, string> = {
  draft: "草稿",
  submitted: "已提交",
  reviewed: "已复核",
  rejected: "已驳回",
};

export function kgStatusLabel(status: string): string {
  return KG_STATUS_LABELS[status as KgSampleStatus] ?? status;
}

/** 教师生成语料的三种风格；value 是 t133 后端风格枚举，label 是页面展示。 */
export const KG_TEACHER_STYLES: ReadonlyArray<{
  key: KgTeacherStyle;
  label: string;
  description: string;
}> = [
  {
    key: "listing_short",
    label: "短标题",
    description: "商品短标题，适合列表/搜索场景，简洁概括品类与核心属性。",
  },
  {
    key: "detail_long",
    label: "详情长描述",
    description: "详情页长描述，完整说明 8 属性事实与使用场景。",
  },
  {
    key: "buyer_colloquial",
    label: "口语评价",
    description: "买家口吻的口语评价，仍只使用已标注事实，不新增卖点。",
  },
];

export const KG_TEACHER_STYLE_KEYS: readonly KgTeacherStyle[] =
  KG_TEACHER_STYLES.map((style) => style.key);

export function kgTeacherStyleLabel(style?: string | null): string {
  if (!style) return "";
  return (
    KG_TEACHER_STYLES.find((item) => item.key === style)?.label ?? style
  );
}

/** 来源标签：真实手写语料 / 教师合成语料（未知值原样展示，避免静默误标）。 */
export function kgSourceLabel(source?: string | null): string {
  if (!source || source === "real") return "真实语料";
  if (source === "teacher_synthetic") return "教师合成";
  return source;
}

export function kgSplitLabel(split: KgSplit): string {
  if (split === "train") return "训练集 train";
  if (split === "dev") return "验证集 dev";
  if (split === "test") return "测试集 test";
  return split || "未分配";
}

export function isKgEntityType(value: string): value is KgEntityType {
  return (KG_ENTITY_TYPES as readonly string[]).includes(value);
}

export function isKgRelationType(value: string): value is KgRelationType {
  return (KG_RELATION_TYPES as readonly string[]).includes(value);
}

export function kgEntityLabel(type: string): string {
  return isKgEntityType(type) ? KG_ENTITY_LABELS[type] : type;
}

export function kgRelationLabel(type: string): string {
  return isKgRelationType(type) ? KG_RELATION_LABELS[type] : type;
}

/**
 * 某个头实体类型允许的关系类型列表。
 * 页面在“头实体 -> 关系类型”联动时用它，避免用户先选了 Product 的 HAS_FEATURE
 * 再回头换成 Craft（其实 Craft 也支持 HAS_FEATURE），而 Cup/Feature 等头类型
 * 根本不该出现任何关系选项。
 */
export function kgRelationOptionsForHead(
  headType: string,
  garmentType?: string | null,
): KgRelationType[] {
  if (!isKgEntityType(headType)) return [];
  const allowedEntityTypes = kgEntityTypesForGarment(garmentType);
  return KG_RELATION_TYPES.filter(
    (relation) =>
      KG_RELATION_ENDPOINTS[relation].from.includes(headType) &&
      KG_RELATION_ENDPOINTS[relation].to.every((type) => allowedEntityTypes.includes(type)),
  );
}

/** 某条关系允许的尾实体类型（页面用它与 switch/select 的候选做交集）。 */
export function kgTailTypesForRelation(relation: string): readonly KgEntityType[] {
  if (!isKgRelationType(relation)) return [];
  return KG_RELATION_ENDPOINTS[relation].to;
}

/** 校验一条关系是否符合 ontology 的头尾类型约束。 */
export function kgRelationAllows(
  relation: string,
  headType: string,
  tailType: string,
): boolean {
  if (!isKgRelationType(relation) || !isKgEntityType(headType) || !isKgEntityType(tailType)) {
    return false;
  }
  const endpoints = KG_RELATION_ENDPOINTS[relation];
  return endpoints.from.includes(headType) && endpoints.to.includes(tailType);
}

export type KgSampleDraft = {
  text: string;
  entities: readonly KgEntity[];
  relations: readonly KgRelation[];
  negative: boolean;
  note: string;
};

export type KgValidationMode = "draft" | "submit";

/**
 * 校验训练语料草稿。
 *
 * - mode="draft"：只检查 text 不超过 300 字；草稿允许半成品（空文本、无实体、
 *   关系未填完），与后端 PATCH 的宽松语义一致。
 * - mode="submit"：与 t128 提交接口保持同一套规则：
 *   1) text 20–300 字；
 *   2) 至少 1 个实体，实体类型来自 training_only，span 不越界/不重叠且与原文切片一致；
 *   3) 关系引用存在的实体、关系类型合法、端点类型符合 ontology；
 *   4) negative=true 时 relations 必须为空且 note 非空。
 *
 * 注意：实体“不重叠”是后端硬校验；编辑器在添加实体时也会阻止重叠，这里再兜底，
 * 防止用户通过删除/编辑原文留下脏数据。返回 null 表示通过，否则返回中文提示。
 */
export function validateKgSample(
  draft: KgSampleDraft,
  mode: KgValidationMode = "submit",
  garmentType?: string | null,
): string | null {
  const text = draft.text ?? "";

  if (text.length > 300) {
    return `原文最多 300 字（当前 ${text.length} 字），请删减后再保存。`;
  }
  if (mode === "draft") return null;

  if (text.length < 20) {
    return `提交时原文需为 20–300 字（当前 ${text.length} 字）。`;
  }

  const entities = draft.entities ?? [];
  const allowedEntityTypes = garmentType
    ? kgEntityTypesForGarment(garmentType)
    : KG_ENTITY_TYPES;
  if (entities.length === 0) {
    return "提交时至少需要标注 1 个实体。";
  }

  const byId = new Map<string, KgEntity>();
  for (const entity of entities) {
    if (!entity.id || !entity.type || !entity.text) {
      return "存在字段不完整的实体，请删除后重新选择添加。";
    }
    if (!isKgEntityType(entity.type)) {
      return `实体类型「${entity.type}」不在 ontology training_only 中。`;
    }
    if (!allowedEntityTypes.includes(entity.type)) {
      return `实体类型「${entity.type}」不适用于当前品类。`;
    }
    if (
      !Number.isInteger(entity.start) ||
      !Number.isInteger(entity.end) ||
      entity.start < 0 ||
      entity.end > text.length ||
      entity.start >= entity.end
    ) {
      return `实体「${entity.text}」的起止位置无效，请删除后重新选择。`;
    }
    if (text.slice(entity.start, entity.end) !== entity.text) {
      return `实体「${entity.text}」与原文位置不一致，请删除后重新选择。`;
    }
    if (byId.has(entity.id)) {
      return `实体 id「${entity.id}」重复，请删除后重新添加。`;
    }
    byId.set(entity.id, entity);
  }

  const sorted = [...entities].sort((a, b) => a.start - b.start || a.end - b.end);
  for (let i = 1; i < sorted.length; i += 1) {
    const prev = sorted[i - 1];
    const current = sorted[i];
    if (current.start < prev.end) {
      return `实体「${prev.text}」与「${current.text}」重叠，请删除其中一个。`;
    }
  }

  const relations = draft.relations ?? [];
  if (draft.negative && relations.length > 0) {
    return "无关系负例不能包含关系，请先删除关系或取消勾选负例。";
  }
  if (draft.negative && !draft.note.trim()) {
    return "无关系负例必须在“标注员备注”中说明原因。";
  }

  for (const relation of relations) {
    const head = byId.get(relation.head);
    const tail = byId.get(relation.tail);
    if (!head || !tail) {
      return "关系引用了不存在的实体，请删除后重新选择。";
    }
    if (!isKgRelationType(relation.relation)) {
      return `关系类型「${relation.relation}」不在 ontology training_only 中。`;
    }
    if (relation.head === relation.tail) {
      return "关系的头实体和尾实体不能是同一个实体。";
    }
    if (
      garmentType &&
      !kgRelationOptionsForHead(head.type, garmentType).includes(relation.relation)
    ) {
      return `关系类型「${relation.relation}」不适用于当前品类。`;
    }
    if (!kgRelationAllows(relation.relation, head.type, tail.type)) {
      return `关系 ${relation.relation} 不允许连接 ${kgEntityLabel(head.type)} → ${kgEntityLabel(tail.type)}。`;
    }
  }

  return null;
}

/** 生成一个在当前样本内唯一的实体 id（e1、e2……）；删除实体时一并清理引用它的关系。 */
export function nextKgEntityId(entities: readonly KgEntity[]): string {
  const used = new Set(entities.map((entity) => entity.id));
  let index = 1;
  while (used.has(`e${index}`)) index += 1;
  return `e${index}`;
}

export type ReconcileResult = {
  entities: KgEntity[];
  relations: KgRelation[];
  removed: number;
};

/**
 * 原文被编辑后自动调整已有实体偏移。
 *
 * 为什么需要：start/end 是原文偏移，用户改了一个字，后面的实体如果不平移，
 * 提交时就会与 `text.slice(start,end)` 不一致。完全重标又太麻烦。
 *
 * 做法：求出新旧文本的公共前缀长度 p 与公共后缀长度 s：
 * - 完全落在公共前缀里的实体（end <= p）不动；
 * - 完全落在公共后缀里的实体（start >= oldText.length - s）整体平移 delta；
 * - 跨越修改区域的实体无法保持语义，删除，并返回 removed 数量让页面提示重标。
 * 关系里引用被删实体的三元组同步删除。
 *
 * 注意：这是启发式修复，只保证偏移一致，不判断语义是否仍然成立；
 * 若用户在实体内部插入文字（比如把“无钢圈”改成“无钢圈设计”），整个实体会被删掉，
 * 这是有意选择——宁可让用户重标，也不要留下错误的 span。
 */
export function reconcileEntitiesAfterTextChange(
  oldText: string,
  newText: string,
  entities: readonly KgEntity[],
  relations: readonly KgRelation[],
): ReconcileResult {
  if (oldText === newText) {
    return { entities: [...entities], relations: [...relations], removed: 0 };
  }

  let prefix = 0;
  while (
    prefix < oldText.length &&
    prefix < newText.length &&
    oldText[prefix] === newText[prefix]
  ) {
    prefix += 1;
  }

  let suffix = 0;
  while (
    suffix < oldText.length - prefix &&
    suffix < newText.length - prefix &&
    oldText[oldText.length - 1 - suffix] === newText[newText.length - 1 - suffix]
  ) {
    suffix += 1;
  }

  const suffixStart = oldText.length - suffix;
  const delta = newText.length - oldText.length;
  const nextEntities: KgEntity[] = [];
  let removed = 0;

  for (const entity of entities) {
    if (entity.end <= prefix) {
      nextEntities.push(entity);
    } else if (entity.start >= suffixStart) {
      nextEntities.push({
        ...entity,
        start: entity.start + delta,
        end: entity.end + delta,
      });
    } else {
      removed += 1;
    }
  }

  nextEntities.sort((a, b) => a.start - b.start);
  const keptIds = new Set(nextEntities.map((entity) => entity.id));
  const nextRelations = relations.filter(
    (relation) => keptIds.has(relation.head) && keptIds.has(relation.tail),
  );

  return { entities: nextEntities, relations: nextRelations, removed };
}

export type KgHighlightSegment = {
  text: string;
  entity?: KgEntity;
};

/**
 * 把原文切成“普通文本 / 实体”片段，供高亮预览渲染。
 * 只跳过非法或重叠的实体（不让 UI 崩），保留真实文本不丢字；
 * 正常情况下实体来自编辑器，偏移已经被 reconcile 维护为合法且不重叠。
 */
export function kgHighlightSegments(
  text: string,
  entities: readonly KgEntity[],
): KgHighlightSegment[] {
  if (!text) return [];
  const valid = entities
    .filter(
      (entity) =>
        Number.isInteger(entity.start) &&
        Number.isInteger(entity.end) &&
        entity.start >= 0 &&
        entity.end <= text.length &&
        entity.start < entity.end &&
        text.slice(entity.start, entity.end) === entity.text,
    )
    .sort((a, b) => a.start - b.start || a.end - b.end);

  const segments: KgHighlightSegment[] = [];
  let cursor = 0;
  for (const entity of valid) {
    if (entity.start < cursor) continue;
    if (entity.start > cursor) {
      segments.push({ text: text.slice(cursor, entity.start) });
    }
    segments.push({ text: text.slice(entity.start, entity.end), entity });
    cursor = entity.end;
  }
  if (cursor < text.length) {
    segments.push({ text: text.slice(cursor) });
  }
  return segments;
}
