/**
 * 知识图谱语料前端规则的最小可执行检查（无测试框架依赖）。
 *
 * 运行：
 *   node --experimental-strip-types --no-warnings scripts/check-kg-data.mjs
 *
 * 覆盖：ontology 端点过滤、提交校验、原文修改后的实体偏移修复、高亮切片。
 * 这些规则和后端 t128 校验同口径；这里只验证纯函数，不启动浏览器/后端。
 */
import assert from "node:assert/strict";

import {
  KG_TEACHER_STYLE_KEYS,
  kgEntityTypesForGarment,
  kgHighlightSegments,
  kgRelationAllows,
  kgRelationKey,
  kgRelationOptionsForHead,
  kgSourceLabel,
  kgTailTypesForRelation,
  kgTeacherStyleLabel,
  nextKgEntityId,
  reconcileEntitiesAfterTextChange,
  suggestKgRelationsForEntity,
  validateKgSample,
} from "../src/lib/kg-data.ts";

// 1) 关系端点过滤：HAS_FEATURE 支持 Product/Craft -> Feature；SUITABLE_FOR 仅 Product -> Scenario。
assert.equal(kgRelationAllows("HAS_FEATURE", "Product", "Feature"), true);
assert.equal(kgRelationAllows("HAS_FEATURE", "Craft", "Feature"), true);
assert.equal(kgRelationAllows("HAS_FEATURE", "Product", "Craft"), false);
assert.equal(kgRelationAllows("SUITABLE_FOR", "Product", "Scenario"), true);
assert.equal(kgRelationAllows("SUITABLE_FOR", "Craft", "Scenario"), false);
assert.deepEqual(kgRelationOptionsForHead("Craft"), ["HAS_FEATURE"]);
assert.deepEqual([...kgEntityTypesForGarment("men_panty")], [
  "Product", "Craft", "Fit", "Fabric", "Feature", "Scenario", "Gusset",
]);
assert.equal(kgEntityTypesForGarment("bra").includes("Cup"), true);
assert.equal(kgEntityTypesForGarment("bra").includes("Strap"), true);
assert.equal(kgEntityTypesForGarment("bra").includes("Trim"), true);
assert.equal(kgEntityTypesForGarment("men_panty").includes("Cup"), false);
assert.equal(kgEntityTypesForGarment("men_panty").includes("Strap"), false);
assert.equal(kgEntityTypesForGarment("men_panty").includes("Trim"), false);
assert.deepEqual(kgRelationOptionsForHead("Product", "men_panty"), [
  "HAS_CRAFT", "HAS_FABRIC", "HAS_FEATURE", "HAS_FIT", "HAS_GUSSET", "SUITABLE_FOR",
]);
assert.equal(kgRelationOptionsForHead("Product", "bra").includes("HAS_FIT"), false);
// 2.1) 自动关系建议：按品类+实体类型连接，Feature 优先靠近的 Craft。
{
  const product = { id: "e1", type: "Product", text: "文胸", start: 0, end: 2 };
  const cup = { id: "e2", type: "Cup", text: "3/4杯", start: 2, end: 6 };
  const cupAuto = suggestKgRelationsForEntity(
    [product, cup],
    [],
    "e2",
    "文胸3/4杯",
    "bra",
  );
  assert.deepEqual(cupAuto, [{ head: "e1", relation: "HAS_CUP", tail: "e2" }]);
  assert.equal(cupAuto.map(kgRelationKey)[0], "e1|HAS_CUP|e2");

  const productLate = suggestKgRelationsForEntity(
    [product, cup],
    [],
    "e1",
    "文胸3/4杯",
    "bra",
  );
  assert.deepEqual(productLate, [{ head: "e1", relation: "HAS_CUP", tail: "e2" }]);

  const craftFeatureText = "文胸果冻条支撑";
  const feat = { id: "e3", type: "Feature", text: "支撑", start: 5, end: 7 };
  const craft = { id: "e2", type: "Craft", text: "果冻条", start: 2, end: 5 };
  const featAuto = suggestKgRelationsForEntity(
    [product, craft, feat],
    [],
    "e3",
    craftFeatureText,
    "bra",
  );
  assert.deepEqual(featAuto, [{ head: "e2", relation: "HAS_FEATURE", tail: "e3" }]);

  const generalFeatureText = "文胸透气";
  const generalFeature = { id: "e3", type: "Feature", text: "透气", start: 2, end: 4 };
  const generalAuto = suggestKgRelationsForEntity(
    [product, generalFeature],
    [],
    "e3",
    generalFeatureText,
    "bra",
  );
  assert.deepEqual(generalAuto, [{ head: "e1", relation: "HAS_FEATURE", tail: "e3" }]);

  const menCup = suggestKgRelationsForEntity(
    [product, cup],
    [],
    "e2",
    "男士内裤3/4杯",
    "men_panty",
  );
  assert.deepEqual(menCup, []);
}

assert.match(
  validateKgSample(
    {
      text: "长".repeat(20),
      entities: [{ id: "e1", type: "Cup", text: "长", start: 0, end: 1 }],
      relations: [],
      negative: false,
      note: "",
    },
    "submit",
    "men_panty",
  ) ?? "",
  /不适用于当前品类/,
);
assert.deepEqual([...kgTailTypesForRelation("HAS_FEATURE")], ["Feature"]);

const text = "本款平角内裤采用U凸囊袋，面料为锦纶82%氨纶18%。";
const entities = [
  { id: "e1", type: "Product", text: "内裤", start: 4, end: 6 },
  { id: "e2", type: "Fit", text: "平角", start: 2, end: 4 },
  { id: "e3", type: "Gusset", text: "U凸囊袋", start: 8, end: 12 },
  { id: "e4", type: "Fabric", text: "锦纶82%", start: 16, end: 21 },
];
const relations = [
  { head: "e1", relation: "HAS_FIT", tail: "e2" },
  { head: "e1", relation: "HAS_GUSSET", tail: "e3" },
  { head: "e1", relation: "HAS_FABRIC", tail: "e4" },
];

// 2) 草稿只查长度；提交按 t128 契约校验。
assert.equal(validateKgSample({ text: "", entities: [], relations: [], negative: false, note: "" }, "draft"), null);
assert.match(
  validateKgSample({ text: "长".repeat(301), entities: [], relations: [], negative: false, note: "" }, "draft") ?? "",
  /最多 300/,
);
assert.match(
  validateKgSample({ text: "太短了", entities: [], relations: [], negative: false, note: "" }, "submit") ?? "",
  /20–300/,
);
const draft = { text, entities, relations, negative: false, note: "" };
assert.equal(validateKgSample(draft, "submit"), null);
assert.match(
  validateKgSample(
    { ...draft, entities: [{ ...entities[0], start: 0, end: 2 }] },
    "submit",
  ) ?? "",
  /与原文位置不一致/,
);
assert.match(
  validateKgSample(
    {
      ...draft,
      entities: [entities[0], { ...entities[0], id: "e9", start: 5, end: 7, text: "裤采" }],
    },
    "submit",
  ) ?? "",
  /重叠/,
);
assert.match(
  validateKgSample(
    { ...draft, negative: true, relations, note: "无关系" },
    "submit",
  ) ?? "",
  /负例不能包含关系/,
);
assert.match(
  validateKgSample(
    { ...draft, negative: true, relations: [], note: " " },
    "submit",
  ) ?? "",
  /必须.*备注/,
);
assert.match(
  validateKgSample(
    { ...draft, relations: [{ ...relations[2], relation: "SUITABLE_FOR" }] },
    "submit",
  ) ?? "",
  /不允许连接/,
);

// 3) 原文编辑：前缀内不动、后缀内平移、跨修改区的实体删除并清理关系。
const shifted = reconcileEntitiesAfterTextChange(
  text,
  "本款平角内裤采用U凸囊袋，面料为锦纶82%氨纶18%，柔软亲肤。",
  entities,
  relations,
);
assert.equal(shifted.entities.length, 4);
assert.equal(shifted.removed, 0);

const crossed = reconcileEntitiesAfterTextChange(
  text,
  "本款直筒内裤采用U凸囊袋，面料为锦纶82%氨纶18%。",
  entities,
  relations,
);
assert.equal(crossed.entities.some((entity) => entity.id === "e2"), false);
assert.equal(crossed.entities.some((entity) => entity.id === "e3"), true);
assert.equal(crossed.relations.some((relation) => relation.head === "e2" || relation.tail === "e2"), false);
assert.ok(crossed.removed >= 1);

// 4) 高亮切片不丢原文、不与实体重叠；id 生成可复用空洞。
const segments = kgHighlightSegments(text, entities);
assert.equal(segments.map((segment) => segment.text).join(""), text);
assert.equal(segments.filter((segment) => segment.entity).length, 4);
assert.equal(nextKgEntityId(entities), "e5");

// 5) t134 教师合成语料的来源/风格标签：默认三种风格顺序固定，未知来源原样展示不冒充。
assert.deepEqual([...KG_TEACHER_STYLE_KEYS], [
  "listing_short",
  "detail_long",
  "buyer_colloquial",
]);
assert.equal(kgSourceLabel("real"), "真实语料");
assert.equal(kgSourceLabel("teacher_synthetic"), "教师合成");
assert.equal(kgSourceLabel("mystery"), "mystery");
assert.equal(kgTeacherStyleLabel("listing_short"), "短标题");
assert.equal(kgTeacherStyleLabel("detail_long"), "详情长描述");
assert.equal(kgTeacherStyleLabel("buyer_colloquial"), "口语评价");

console.log("check-kg-data: all assertions passed");
