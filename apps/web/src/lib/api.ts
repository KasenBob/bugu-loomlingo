/**
 * 前端 API 访问层（唯一与后端 /api/v1 通信的地方）
 *
 * 位置：被所有页面/组件引用；封装 baseURL、token、错误格式与 401 广播。
 * 输入：各业务函数的参数（JSON 对象或 FormData）。
 * 输出：类型化的 Promise；失败时抛 ApiError（带 HTTP status）。
 * 依赖：浏览器 fetch、localStorage；NEXT_PUBLIC_API_BASE 环境变量。
 * 阅读顺序：
 *   1) API_BASE 与 token 读写；
 *   2) ApiError / detailMessage / notifyAuthRequired 三个错误处理件；
 *   3) request<T> 的统一逻辑（所有 JSON 接口都走它）；
 *   4) 按业务域阅读：产品 → workflow → 生成/合规 → 图片 → 标注 → 用户 → 翻译。
 *
 * 坑 1：带文件上传时绝对不要手动设 Content-Type: application/json，
 *       浏览器要自己生成 multipart 的 boundary，手动设置会导致后端解析失败。
 * 坑 2：NEXT_PUBLIC_ 变量在构建时内联，改 .env 后必须重启 dev server。
 * 坑 3：401 只广播事件、不在这里跳转，避免 API 层依赖路由；提示条负责引导登录。
 *
 * 边界：第 6 步只保留标准 5 图 / AI 模特 / 裤装 AI 多图编辑；旧 AI 背景、批量生成、
 *       2D 保真合成与详情页长图直链已不在前端封装内，不要从旧文档或旧代码里复制回来。
 */

/**
 * 后端地址：默认本机 FastAPI（8000），部署时用 NEXT_PUBLIC_API_BASE 覆盖。
 * 必须是浏览器可达的地址；写成 http://api:8000 这类容器内主机名，浏览器会解析失败。
 */
export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";

// token 存 localStorage：刷新/新标签页都能恢复登录。
// 代价是 XSS 可读；教学项目可接受，生产更推荐 HttpOnly Cookie。
// 改 key 会导致所有已登录用户被登出，升级时要做迁移。
const TOKEN_KEY = "bugu_token";

/**
 * SSR/预渲染时没有 window，必须提前返回 null；
 * 直接访问 localStorage 会抛 ReferenceError，这是 Next.js 最常见的服务端报错之一。
 */
export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

/**
 * 传 null 表示登出：removeItem 比 setItem("") 更干净，
 * 否则 getToken() 会返回空串，被误判成“有 token”。
 */
export function setToken(token: string | null) {
  if (typeof window === "undefined") return;
  if (token) window.localStorage.setItem(TOKEN_KEY, token);
  else window.localStorage.removeItem(TOKEN_KEY);
}

/**
 * 自定义错误保留 status：调用方可以据此区分 401（未登录）、
 * 409（状态冲突，如步骤未解锁/重复提交）等，而不是只拿到一句字符串。
 */
export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

/**
 * 单个识别属性：value 可能是单值或多值（卖点），
 * confidence 用于前端标黄低置信度，evidence 是模型给出的依据。
 */
export type AttributeValue = {
  value: string | string[];
  confidence: number;
  evidence: string;
};

/**
 * 尺码表的一行。两种品类共用同一个类型，但“必须填哪两列”由页面按
 * Product.garment_type 决定：
 * - 文胸（bra）：size/underbust/bust；
 * - 女裤（women_panty）/ 男裤（men_panty）：size/waist/hip。
 * 四个部位列都声明为可选，避免为两种品类各建一套类型；
 * 保存前的必填校验在 recognize-attributes-step 里按品类执行。
 */
export type SizeChartRow = {
  size: string;
  underbust?: string;
  bust?: string;
  waist?: string;
  hip?: string;
};

/**
 * 品类：文胸是历史默认值，女裤/男裤是后续分支。
 * 与后端 GarmentType = Literal["bra", "women_panty", "men_panty"] 一一对应，
 * 不要写中文值传给接口。
 */
export type GarmentType = "bra" | "women_panty" | "men_panty";

/** 品类下拉的展示顺序与中文名；新增品类时只改这里。 */
export const GARMENT_OPTIONS: { value: GarmentType; label: string }[] = [
  { value: "bra", label: "文胸" },
  { value: "women_panty", label: "女裤" },
  { value: "men_panty", label: "男裤" },
];

/** 把后端/旧数据可能缺失的 garment_type 兜底成 bra。 */
export function garmentLabel(value?: GarmentType | string | null): string {
  if (value === "women_panty") return "女裤";
  if (value === "men_panty") return "男裤";
  return "文胸";
}

/**
 * 目标市场（TikTok Shop 地区矩阵的 6 个市场 + 旧数据的 GLOBAL 待选）。
 * 新建样衣时选择具体市场；GLOBAL 只用于兼容旧样衣——平台规则仍会检查，
 * 但不按地区过滤（见后端 _not_applicable）。
 */
export type MarketRegion = "GLOBAL" | "ID" | "TH" | "MY" | "VN" | "PH" | "US";

/** 新建表单里的目标市场选项与默认币种（币种只作自动填充，用户仍可手动改）。 */
export const MARKET_REGION_OPTIONS: {
  value: MarketRegion;
  label: string;
  currency: string;
}[] = [
  { value: "ID", label: "印尼（ID）", currency: "IDR" },
  { value: "TH", label: "泰国（TH）", currency: "THB" },
  { value: "MY", label: "马来西亚（MY）", currency: "MYR" },
  { value: "VN", label: "越南（VN）", currency: "VND" },
  { value: "PH", label: "菲律宾（PH）", currency: "PHP" },
  { value: "US", label: "美国（US）", currency: "USD" },
];

/** 市场代码 → 中文展示；未知代码原样返回，避免新市场直接显示为空。 */
export function marketRegionLabel(region?: string | null): string {
  switch ((region ?? "GLOBAL").toUpperCase()) {
    case "ID":
      return "印尼 ID";
    case "TH":
      return "泰国 TH";
    case "MY":
      return "马来西亚 MY";
    case "VN":
      return "越南 VN";
    case "PH":
      return "菲律宾 PH";
    case "US":
      return "美国 US";
    default:
      return region && region.toUpperCase() !== "GLOBAL" ? region : "待选市场";
  }
}

/** 市场默认币种；不在列表里的 GLOBAL 留空，让用户自己填。 */
export function defaultCurrencyForRegion(region: MarketRegion): string {
  return MARKET_REGION_OPTIONS.find((item) => item.value === region)?.currency ?? "";
}

/**
 * t76 平台规则的 data_id → 中文名，用于把 skipped 原因里的“缺哪些字段”
 * 翻译成运营看得懂的话（例如 pricing.list_price → 标价）。
 * 未收录的新 data_id 会原样显示，提醒开发者补映射。
 */
export const DATA_FIELD_LABELS: Record<string, string> = {
  "content.title": "标题",
  "content.description": "描述",
  "content.bullets": "卖点",
  "content.keywords": "关键词",
  "content.fabric": "面料成分",
  "content.care": "洗护说明",
  "content.size_chart": "尺码表",
  "product.garment_type": "品类",
  "product.attributes": "商品属性",
  "product.attributes.material": "材质",
  "product.attributes.origin_country": "原产地",
  "product.attributes.imported_goods": "进口信息",
  "product.origin_country": "原产国",
  "product.imported_goods": "进口商品（Yes/No）",
  "skus.sizes": "SKU 尺码",
  "image.list": "图片列表",
  "image.width": "图片宽度",
  "image.height": "图片高度",
  "image.ocr_text": "图片文字（OCR）",
  "image.visual_analysis": "图片视觉分析",
  "video.list": "视频列表",
  "video.count": "视频数量",
  "video.size_bytes": "视频大小",
  "video.visual_analysis": "视频视觉分析",
  "pricing.currency": "币种",
  "pricing.list_price": "标价",
  "pricing.sale_price": "促销价",
  "pricing.shipping_fee": "运费",
  "pricing.tax": "税费",
  "pricing.historical_price": "历史价",
  "pricing.activity_record": "促销活动记录",
  "pricing.market_reference": "市场参考价",
  certifications: "认证/资质",
  qualifications: "资质文件",
  test_reports: "检测报告",
  award_documents: "获奖/荣誉文件",
  authorization_documents: "品牌授权文件",
  "brand.name": "品牌名称",
  "brand.authorized": "品牌授权状态",
  "brand.authorization_document": "品牌授权文件",
  "store.name": "店铺名称",
  "store.contact_links": "店铺联系方式",
  "store.contact_name": "卖家联系人",
  "store.contact_phone": "卖家联系电话",
  "store.contact_email": "卖家联系邮箱",
  "store.contact_address": "卖家联系地址",
  "store.response_time": "回复时效",
};

/** 把 data_id 数组翻译成中文标签；用于 skipped 明细与检查项提示。 */
export function dataFieldLabel(dataId: string): string {
  return DATA_FIELD_LABELS[dataId] ?? dataId;
}

/**
 * AI 模特取景形态：文胸看上半身，女裤/男裤看下半身腰胯/腿部。
 * 男裤独立成 lower_body_men：后端已按 men_panty 出男模三角度，
 * 文案与角标都和女裤分开，避免把“女模”提示套到男裤。
 */
export type ModelPresentation = "upper_body" | "lower_body_women" | "lower_body_men";

/** 按品类决定模特取景；未知品类一律按文胸上半身，避免把女裤文案套到老数据上。 */
export function modelPresentationFor(
  value?: GarmentType | string | null,
): ModelPresentation {
  if (value === "women_panty") return "lower_body_women";
  if (value === "men_panty") return "lower_body_men";
  return "upper_body";
}

/**
 * mock=true 表示当前是离线/示例模型结果；fallback_reason 说明降级原因，
 * 前端应如实展示，避免把示例结果当成真实 AI 输出。
 */
export type Recognition = {
  mock: boolean;
  items: Record<string, AttributeValue>;
  model: string;
  image_url?: string;
  latency_ms: number;
  overall_confidence: number;
  fallback_reason?: string;
};

/**
 * status 用联合类型列出已知值，同时保留 `| string`：
 * 后端新增状态时前端仍能编译，但展示层必须做好兜底（见各页 STATUS 映射）。
 */
export type Product = {
  id: string;
  sku: string;
  title: string;
  image_url: string | null;
  original_image_url?: string | null;
  status: "draft" | "recognized" | "confirmed" | "annotated" | string;
  attributes: Recognition | Record<string, never>;
  /** 品类；老数据/老响应没有该字段时页面按 bra 兜底。 */
  garment_type?: GarmentType;
  /** 目标市场；旧数据缺省时按 GLOBAL（待选）展示。 */
  market_region?: MarketRegion | string;
  /** 数据用途：workflow=六步生图，annotation=标注数据集。 */
  dataset_type?: "workflow" | "annotation";
  /** t76 平台数据源字段：缺省/空值表示“未提供”，合规会把它算进 skipped。 */
  brand?: string | null;
  brand_authorized?: boolean | null;
  brand_authorization_document?: string | null;
  price?: number | null;
  sale_price?: number | null;
  shipping_fee?: number | null;
  tax?: number | null;
  currency?: string | null;
  certifications?: unknown;
  ocr_text?: string | null;
  visual_analysis?: Record<string, unknown> | null;
  /** t88 卖家资料 / 原产地 / 价格与活动：null 或空表示“未提供”，合规会按 skipped 展示。 */
  contact_name?: string | null;
  contact_phone?: string | null;
  contact_email?: string | null;
  contact_address?: string | null;
  response_time?: string | null;
  origin_country?: string | null;
  imported_goods?: "Yes" | "No" | null;
  price_history?: { date: string; price: number }[] | null;
  market_reference_price?: number | null;
  activity_record?: Record<string, unknown> | null;
  active_generation_id?: string | null;
  created_at: string;
};

/**
 * 8 个固定属性的中文名。顺序与后端识别字段一致；
 * 页面只负责展示，不要在各处重复写“品类/杯型”等文案。
 */
export const ATTRIBUTE_LABELS: Record<string, string> = {
  category: "品类",
  cup: "杯型",
  strap: "肩带",
  lace: "花边",
  waist_type: "腰型",
  fit: "版型",
  gusset: "裆部",
  fabric: "面料",
  craft: "工艺",
  style: "风格",
  selling_points: "卖点",
};

/** 单个属性的定义：key 用于接口，label/options 用于表单展示。 */
export type AttributeField = {
  key: string;
  label: string;
  options: string[];
};

/**
 * 三种品类的 8 个属性字段。这是“后端字段契约”的前端镜像：
 * - 文胸：品类/杯型/肩带/花边/面料/工艺/风格/卖点；
 * - 女裤/男裤：品类/腰型/版型/面料/工艺/风格/裆部/卖点（没有 cup/strap/lace）；
 * - 男裤：品类/腰型/版型/面料/工艺/风格/囊袋/卖点（没有 cup/strap/lace）。
 *
 * 正常情况下字段与候选值应优先用 GET /annotations/fields?garment_type=...
 * 的返回值；这里的定义用于两处兜底：
 * 1) 后端还没升级/请求失败时，页面仍能按品类展示正确字段；
 * 2) 保证展示顺序稳定（后端字段顺序变化不影响页面）。
 * options 只在后端字段缺失时使用，避免和标注规范长期分叉。
 */
const ATTRIBUTE_FIELDS_BY_GARMENT: Record<GarmentType, AttributeField[]> = {
  bra: [
    { key: "category", label: "品类", options: ["文胸", "内裤", "套装", "背心", "其他"] },
    { key: "cup", label: "杯型", options: ["1/2 杯", "3/4 杯", "全罩杯", "无钢圈", "其他"] },
    { key: "strap", label: "肩带", options: ["固定", "可拆卸", "交叉", "无肩带", "其他"] },
    { key: "lace", label: "花边", options: ["无痕冰丝", "蕾丝", "网纱", "光面", "其他"] },
    { key: "fabric", label: "面料", options: ["锦纶/氨纶", "棉/氨纶", "莫代尔", "蕾丝/网纱", "其他"] },
    { key: "craft", label: "工艺", options: ["果冻条", "无钢圈", "无感标签", "果冻条+无钢圈", "其他"] },
    { key: "style", label: "风格", options: ["通勤", "少女", "运动", "性感", "无痕", "其他"] },
    { key: "selling_points", label: "卖点", options: ["聚拢", "不勒", "透气", "无痕", "防滑", "舒适"] },
  ],
  women_panty: [
    { key: "category", label: "品类", options: ["女裤", "其他"] },
    { key: "waist_type", label: "腰型", options: ["高腰", "中腰", "低腰", "其他"] },
    { key: "fit", label: "版型", options: ["三角裤", "平角裤", "丁字裤", "修身", "直筒", "阔腿", "锥形", "其他"] },
    { key: "fabric", label: "面料", options: ["棉/氨纶", "锦纶/氨纶", "莫代尔", "蕾丝/网纱", "西装面料", "牛仔", "其他"] },
    { key: "craft", label: "工艺", options: ["无痕裁剪", "包边", "压线", "蕾丝拼接", "口袋", "其他"] },
    { key: "style", label: "风格", options: ["通勤", "休闲", "运动", "度假", "其他"] },
    { key: "gusset", label: "内裆", options: ["纯棉裆", "棉裆", "网眼裆", "无痕裆", "其他"] },
    { key: "selling_points", label: "卖点", options: ["不勒", "透气", "无痕", "垂感", "舒适", "百搭"] },
  ],
  men_panty: [
    { key: "category", label: "品类", options: ["男裤", "其他"] },
    { key: "waist_type", label: "腰型", options: ["中腰", "低腰", "高腰", "其他"] },
    { key: "fit", label: "版型", options: ["平角裤", "三角裤", "运动", "宽松", "其他"] },
    { key: "fabric", label: "面料", options: ["棉/氨纶", "锦纶/氨纶", "莫代尔", "冰丝", "其他"] },
    { key: "craft", label: "工艺", options: ["无痕裁剪", "包边", "压线", "U凸立体", "其他"] },
    { key: "style", label: "风格", options: ["通勤", "休闲", "运动", "居家", "其他"] },
    { key: "gusset", label: "囊袋/内裆", options: ["囊袋", "U凸", "纯棉裆", "其他"] },
    { key: "selling_points", label: "卖点", options: ["透气", "不勒", "无痕", "支撑", "舒适", "百搭"] },
  ],
};

/**
 * 合并“后端下发的字段”和本地兜底定义：
 * - 字段集合与顺序以本地定义为准（页面布局稳定）；
 * - label 用本地的中文名（与任务文案一致，如“裆部”）；
 * - options 优先用后端返回值，后端没下发该字段时才用本地候选。
 */
export function resolveAttributeFields(
  garmentType: GarmentType,
  remote: AnnotationField[] = [],
): AttributeField[] {
  const remoteByKey = new Map(remote.map((field) => [field.key, field]));
  return ATTRIBUTE_FIELDS_BY_GARMENT[garmentType].map((field) => ({
    ...field,
    options: remoteByKey.get(field.key)?.options ?? field.options,
  }));
}

// 401 统一广播自定义事件，由 components/auth-required-notice.tsx 监听。
// 这样 API 层不需要 import React/路由，也不会在登录页重复弹提示。
// 只处理 401：403 是“已登录但无权限”，不应引导去登录。
function notifyAuthRequired(status: number) {
  if (status !== 401 || typeof window === "undefined") return;
  window.dispatchEvent(new Event("bugu:unauthorized"));
}

// FastAPI 的 detail 有三种常见形态：
// 1) 字符串；2) 对象 { message }；3) 422 校验错误数组 [{ msg }]。
// 统一抽取成一句可展示的中文，避免前端把 [object Object] 直接渲染给用户。
function detailMessage(detail: unknown, fallback: string): string {
  if (typeof detail === "string" && detail.trim()) return detail;
  if (detail && typeof detail === "object" && "message" in detail) {
    const message = (detail as { message?: unknown }).message;
    if (typeof message === "string" && message.trim()) return message;
  }
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { msg?: unknown } | undefined;
    if (first && typeof first.msg === "string") return first.msg;
  }
  return fallback;
}

// 所有 JSON 接口的统一入口，做了五件事：
// 1) FormData 不设 Content-Type（浏览器生成 boundary）；
// 2) 自动附加 Bearer token；
// 3) credentials: "include" 允许后端下发 Cookie（双保险）；
// 4) 先读 text 再尝试 JSON —— 204/空响应/纯文本错误都能处理；
// 5) 非 2xx 广播 401 并抛出带 status 的 ApiError。
// 坑：不要用 res.json() 直接解析，空 body 会抛 SyntaxError，掩盖真正的 HTTP 错误。
async function request<T>(
  path: string,
  init?: RequestInit,
  options?: { silent401?: boolean },
): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers,
    credentials: "include",
  });
  const text = await res.text();
  let data: unknown = null;

  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }

  if (!res.ok) {
    if (!options?.silent401) notifyAuthRequired(res.status);
    const detail =
      typeof data === "object" && data && "detail" in data
        ? detailMessage((data as { detail: unknown }).detail, `请求失败（HTTP ${res.status}）`)
        : `请求失败（HTTP ${res.status}）`;
    throw new ApiError(detail, res.status);
  }

  return data as T;
}

/**
 * 健康检查：工作台首页用来显示 API/数据库是否可用。
 */
export function getHealth() {
  return request<{ status: string; database: string }>("/api/v1/health");
}

/**
 * 通用图片上传，返回后端可访问的相对 URL（如 /uploads/xxx.jpg）。
 * 注意 body 必须是 FormData，request 会自动跳过 JSON Content-Type。
 */
export function uploadImage(file: File) {
  const body = new FormData();
  body.append("file", file);
  return request<{ url: string; original_url?: string; filename: string; width?: number; height?: number }>("/api/v1/uploads", {
    method: "POST",
    body,
  });
}

/**
 * 创建样衣任务：title 来自文件名，image_url 是 uploadImage 的返回值。
 */
export function createProduct(input: {
  title: string;
  image_url: string;
  /** 用户原图地址；image_url 是系统规范化后的 1:1 展示图。 */
  original_image_url?: string;
  /** 不传时后端按 bra 处理；女裤/男裤必须显式传 women_panty / men_panty。 */
  garment_type?: GarmentType;
  /** 目标市场：不传后端按 GLOBAL（待选），新建表单默认传 ID。 */
  market_region?: MarketRegion;
  /** 数据用途：工作台默认 workflow；标注上传必须传 annotation。 */
  dataset_type?: "workflow" | "annotation";
  /** 以下均为可选的平台数据源；不传 = 未采集，平台规则会据此 skipped，而不是伪造通过。 */
  brand?: string;
  brand_authorized?: boolean;
  brand_authorization_document?: string;
  price?: number;
  sale_price?: number;
  shipping_fee?: number;
  tax?: number;
  currency?: string;
  certifications?: string[];
  ocr_text?: string;
  /** t88 卖家联系信息（IP-003 联系字段；空=未提供，不伪造通过）。 */
  contact_name?: string;
  contact_phone?: string;
  contact_email?: string;
  contact_address?: string;
  response_time?: string;
  /** 原产地与进口商：imported_goods 只接受 "Yes" / "No"。 */
  origin_country?: string;
  imported_goods?: "Yes" | "No";
  /** 价格历史/市场参考价/活动记录：无值时不传，有值后对应规则才真正参与判定。 */
  price_history?: { date: string; price: number }[];
  market_reference_price?: number;
  activity_record?: Record<string, unknown>;
}) {
  return request<Product>("/api/v1/products", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * 六步流程的稳定 key（后端用它判断门禁），title 只是展示文案。
 * 前端不要用 step 数字硬编码业务含义，优先用 key。
 */
type WorkflowStepKey =
  | "recognize"
  | "confirm_attributes"
  | "generate_content"
  | "compliance"
  | "copy_confirm"
  | "assets";

/**
 * 六步流程里的一个步骤快照（后端算好，前端只展示）。
 * 关键字段：step 序号、key 稳定标识、title 展示名、locked/completed 状态、
 * blocking_reason 锁定原因（父页面用它在“下一步”处解释为什么不能点）。
 */
export type WorkflowStep = {
  step: number;
  key: WorkflowStepKey | string;
  title: string;
  status: "completed" | "current" | "locked";
  locked: boolean;
  completed: boolean;
  blocking_reason: string | null;
};

/**
 * 服务端计算的流程快照：current_step 是门禁唯一事实来源，
 * steps[].blocking_reason 用于告诉用户“下一步为什么锁着”。
 * active_generation_id 决定第 4–6 步操作哪一版文案。
 */
export type ProductWorkflow = {
  product_id: string;
  product_status: string;
  current_step: number;
  steps: WorkflowStep[];
  latest_generation_id: string | null;
  active_generation_id: string | null;
  generation_count: number;
  compliance_score: number | null;
  images_count: number;
  blocking_reason: string;
};

/**
 * 拉取流程状态；进入向导页、每次完成一步后都要重新调用。
 */
export function getProductWorkflow(productId: string) {
  return request<ProductWorkflow>(
    `/api/v1/products/${productId}/workflow`,
  );
}

/**
 * 切换“当前文案版本”：合规、文案确认、套图都跟着它走。
 * 传 null 表示取消选择（回退到最新版本）。
 */
export function setActiveGeneration(
  productId: string,
  generationId: string | null,
) {
  return request<Product>(`/api/v1/products/${productId}/active-generation`, {
    method: "PATCH",
    body: JSON.stringify({ generation_id: generationId }),
  });
}

/**
 * 列表接口：后端按当前用户权限过滤（普通用户只看自己的）。
 */
export function listProducts(limit = 500) {
  const safeLimit = Math.max(1, Math.min(limit, 500));
  return request<Product[]>(`/api/v1/products?limit=${safeLimit}`);
}

/**
 * 单件详情：标题、主图、识别属性、状态。
 */
export function getProduct(id: string) {
  return request<Product>(`/api/v1/products/${id}`);
}

/**
 * t88 局部更新商品资料（PATCH /products/{id}）。
 * 只传要改的字段；显式传 null 表示清空为“未提供”，未传字段保持原值。
 * 卖家联系信息、原产地/进口商、价格历史/市场参考价/活动记录都走这个接口。
 */
export type ProductUpdateInput = Partial<{
  title: string;
  market_region: MarketRegion;
  brand: string | null;
  brand_authorized: boolean | null;
  brand_authorization_document: string | null;
  price: number | null;
  sale_price: number | null;
  shipping_fee: number | null;
  tax: number | null;
  currency: string | null;
  certifications: unknown;
  ocr_text: string | null;
  contact_name: string | null;
  contact_phone: string | null;
  contact_email: string | null;
  contact_address: string | null;
  response_time: string | null;
  origin_country: string | null;
  imported_goods: "Yes" | "No" | null;
  price_history: { date: string; price: number }[] | null;
  market_reference_price: number | null;
  activity_record: Record<string, unknown> | null;
}>;

export function updateProduct(
  productId: string,
  input: ProductUpdateInput,
) {
  return request<Product>(`/api/v1/products/${productId}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

/**
 * 第 2 步“确认属性”：把识别结果落库为 confirmed，解锁内容生成。
 */
export function confirmProductAttributes(productId: string) {
  return request<Product>(`/api/v1/products/${productId}/confirm`, {
    method: "POST",
  });
}

/**
 * 尺码表是结构化数组而不是文本，保存时整体覆盖。
 */
export function updateSizeChart(productId: string, rows: SizeChartRow[]) {
  return request<Product>(`/api/v1/products/${productId}/size-chart`, {
    method: "PATCH",
    body: JSON.stringify({ rows }),
  });
}

/**
 * 单属性修改：confirm=true 表示人工确认过该字段（用于置信度/门禁统计）。
 */
export function updateProductAttribute(
  productId: string,
  key: string,
  input: { value?: string | string[]; confirm?: boolean },
) {
  return request<Product>(`/api/v1/products/${productId}/attributes`, {
    method: "PATCH",
    body: JSON.stringify({ key, ...input }),
  });
}

/**
 * 删除不复用 request：后端成功可能返回 204 空 body，且失败格式不统一。
 * 这里单独解析 detail，保证“有业务记录不能删”等提示能原样展示。
 */
export async function deleteProduct(id: string): Promise<void> {
  const headers: HeadersInit = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(`${API_BASE}/api/v1/products/${id}`, {
    method: "DELETE",
    headers,
    credentials: "include",
  });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const detail = payload?.detail;
    throw new Error(
      typeof detail === "string" ? detail : detail?.message ?? `删除失败（HTTP ${response.status}）`,
    );
  }
}

/**
 * 触发 AI 识别（同步接口）：耗时较长，前端要自己维护进度条与超时提示。
 */
export function recognizeProduct(id: string) {
  return request<Product>(`/api/v1/products/${id}/recognize`, {
    method: "POST",
  });
}


/**
 * 三个文案变体的四维评分（合规/可读/关键词/文化适配），仅用于展示对比。
 */
type VariantScores = {
  comp: number;
  read: number;
  kw: number;
  culture: number;
};

/**
 * 文案变体预览（stable/social/promo 三选一在右侧卡片展示）。
 * 关键字段：id 变体标识、name/tag 展示名、title 标题、scores 四维评分、note 说明。
 */
export type VariantPreview = {
  id: "stable" | "social" | "promo" | string;
  name: string;
  tag: string;
  title: string;
  scores: VariantScores;
  note: string;
};

/**
 * 生成时引用的 RAG 知识来源，用于向运营解释“这句话的依据是什么”。
 * 关键字段：code 来源编号、title 标题、note 摘要、score 相关度、category 分类、doc_id 文档 id。
 */
type Source = {
  code: string;
  title: string;
  note: string;
  score?: number;
  category?: string;
  doc_id?: string;
  source?: string;
};

/**
 * 产品图片库中的一张图（主图/卖点图/面料图/尺码图/场景图/用户上传）。
 * 关键字段：kind 图片类型、source 来源（generated/upload）、sort_order 顺序、image_url 可访问地址。
 */
export type ProductImage = {
  id: string;
  product_id: string;
  image_url: string;
  original_url?: string | null;
  filename: string;
  kind: "main" | "selling" | "material" | "size" | "scene" | "upload" | string;
  source: "generated" | "upload" | string;
  sort_order: number;
  created_at: string;
};

/**
 * 一版 Listing 的结构化正文，也是第 5 步 diff 的比较对象。
 * 关键字段：title/bullets/description/keywords 文案主体，size_chart/fabric/care 商品信息，
 * scores 四维评分，variant_previews 变体预览，sources 引用来源，model/mock 生成模型与是否示例数据。
 */
export type GenerationContent = {
  title: string;
  bullets: string[];
  description: string;
  keywords: string[];
  /** 文胸行是 underbust/bust，女裤/男裤行是 waist/hip；不要写死列名。 */
  size_chart: { size: string; underbust?: string; bust?: string; waist?: string; hip?: string }[];
  fabric: string;
  care: string;
  scores: VariantScores;
  variant_previews: VariantPreview[];
  sources: Source[];
  model: string;
  mock: boolean;
  platform: string;
  language: string;
  variant: string;
};

/**
 * 一次文案生成记录：content 是当前版本，original_content 是合规修改前快照，
 * 两者都保留才能在第 5 步做 diff。content_confirmed_at 非空表示文案已确认。
 */
export type Generation = {
  id: string;
  product_id: string;
  platform: string;
  language: string;
  variant: string;
  content: GenerationContent;
  original_content: GenerationContent | null;
  content_confirmed_at: string | null;
  compliance_score: number | null;
  cost_cny: number | null;
  latency_ms: number | null;
  created_at: string;
};

/**
 * 单条生成：平台/语言/变体由第 3 步选择。
 * 注意：后端仍保留 `POST /api/v1/products/{id}/generations/batch`（固定 12 条），
 * 但第 3 步只按需生成单条，前端不再封装批量，避免误调用产生多余费用。
 */
export function generateListing(
  id: string,
  input: { platform: string; language: string; variant: string },
) {
  return request<Generation>(`/api/v1/products/${id}/generate`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * 合规规则等级：pass 通过、warn 建议修改、high 必须修改。
 * 合规 2.0 起只有 high 会阻断导出；warn 只作为导出前需要用户知晓的提示。
 */
type ComplianceLevel = "pass" | "warn" | "high";

/**
 * 一条命中的合规规则。
 * 关键字段：rule_id 规则标识、category 分类、level 等级、message 命中说明、
 * suggestion 修改建议、location 命中字段（如 title/description）。
 */
export type ComplianceCheck = {
  rule_id: string;
  category: string;
  level: ComplianceLevel;
  message: string;
  suggestion: string;
  location: string;
  /** TikTok 平台规则才有来源字段；通用 8 条保持无这些字段。 */
  platform?: string;
  source_url?: string;
  source_title?: string;
  effective_date?: string;
  confidence?: string;
  /** t76：地区不适用（false）或缺数据跳过（skipped=true）时，页面不能显示成“通过”。 */
  applicable?: boolean;
  skipped?: boolean;
  missing_fields?: string[];
};

/**
 * 一条平台规则来源；同一份官方页面可能覆盖多条规则，
 * rule_ids 让页面可以回答“这条来源支撑了哪些检查”。
 */
export type ComplianceRuleSource = {
  source_url: string;
  source_title: string;
  effective_date: string;
  confidence: string;
  platform: string;
  rule_ids: string[];
};

/**
 * 合规结果：score + 通用 checks 用于展示，export_allowed 是唯一导出闸门。
 *
 * 合规 2.0（t162 后端契约）：
 * - export_allowed 只看通用 8 条里的高风险（counts.high === 0）；
 * - warn 不阻断导出，而是随响应进入 warnings，文案确认时由用户确认“已知晓”；
 * - 平台规则（platform_checks / platform_score / manual_review_* 等）改为
 *   reference_only 的参考数据，异常也不会改变通用闸门，页面只在“平台参考”展示；
 * - 人工复核记录仍保留在 manual_reviews 中，作为参考留痕，不再阻断主流程。
 */
export type ComplianceResult = {
  generation_id: string;
  score: number;
  export_allowed: boolean;
  counts: { pass: number; warn: number; high: number };
  checks: ComplianceCheck[];
  /** t162：通用 warn 列表（不阻断导出，文案确认时需确认已知晓）；缺省时回退到 checks 里的 warn。 */
  warnings?: ComplianceCheck[];
  /** t162：true 表示平台规则仅供参考，不参与导出闸门。 */
  reference_only?: boolean;
  rules_version: string;
  checked_at: string;
  platform?: string;
  engine_version?: string | null;
  platform_fallback?: boolean;
  rule_sources?: ComplianceRuleSource[];
  rules_applied?: string[];
  rules_skipped?: string[];
  /**
   * 结构化 skipped 原因（t76/t81）：缺哪个字段 / 规则尚未实现 / 哪些字段只能人工提供。
   * 合规页据此把“未判定”分成缺数据（可补）、人工复核、未实现三类，
   * 三类都不是通过，也不影响通用 8 条导出闸门。
   */
  rules_skipped_details?: {
    rule_id: string;
    platform: string;
    market_region: string;
    /** missing_data | rule_not_implemented（后端可扩展，未知值原样展示）。 */
    reason: string;
    missing_fields: string[];
    /** t81：data_id → 中文字段名；缺省时前端用 dataFieldLabel 兜底。 */
    missing_field_labels?: Record<string, string>;
    /** t81：其中无法自动获取、必须人工补录/复核的 data_id 列表。 */
    manual_fields?: string[];
    /** t81：data_id → 中文原因（人工未提供 / 字段未提供或尚未自动采集）。 */
    field_reasons?: Record<string, string>;
    detail: string;
  }[];
  /** 当前市场不适用的规则 id：不进 checks，也不是通过。 */
  rules_not_applicable?: string[];
  /** 本次检查采用的目标市场（generation 快照优先，其次 product）。 */
  market_region?: string;
  platform_checks?: ComplianceCheck[];
  platform_score?: number | null;
  /** t84：平台规则单独是否通过（TikTok 硬闸门）；非 TikTok 为 null。 */
  platform_export_allowed?: boolean | null;
  /** t84：平台 skipped 总数（未判定，不算通过）。 */
  platform_skipped?: number;
  /** t84：是否存在必须人工确认的 skipped；仅 manual 类，不阻断导出。 */
  manual_review_required?: boolean;
  /** t84：需要人工复核的 data_id 列表（如 image.visual_analysis、store.name）。 */
  manual_fields?: string[];
  /** t84：因人工复核字段被跳过的平台规则 id 列表。 */
  manual_review_rule_ids?: string[];
  /** t84：人工复核 warning 全文；前端不能靠响应头跨域读取，必须展示这个字段。 */
  manual_review_warning?: string | null;
  /** t84：因缺数据/未实现而阻断导出的平台规则 id（TikTok 导出 409 原因之一）。 */
  platform_blocking_skipped?: string[];
  /** t88：TikTok 未选目标市场时的中文前置错误；此时平台规则不运行、导出 409。 */
  platform_error?: string | null;
  /** t88：true 表示需要先引导用户选择目标市场。 */
  market_region_required?: boolean;
  /** t89：已提交的人工复核确认记录（含确认人、确认时间、字段、备注）。 */
  manual_reviews?: ManualReview[];
  /** t89：所有 manual-only skipped 是否都已确认；仅人工类时需为 true 才能导出。 */
  manual_review_confirmed?: boolean;
  /** t89：尚未确认的 manual-only 规则 id；非空时导出会被 409 拒绝。 */
  manual_review_pending_rule_ids?: string[];
};

/**
 * 人工复核确认记录（t89）。
 * 确认只豁免 manual-only skipped，不代表规则变“通过”，也不改变合规分。
 */
export type ManualReview = {
  id: string;
  generation_id: string;
  rule_id: string;
  fields: string[];
  note: string | null;
  confirmed_by: string;
  confirmed_by_id?: string | null;
  confirmed_at?: string | null;
  /**
   * t93：确认状态。confirmed 才被导出闸门认可；revoked/rejected 都会回到“待确认”，
   * 重复确认会覆盖为 confirmed，同时保留最近一次撤销/驳回审计字段。
   */
  status: string;
  /** t93：最近一次撤销/驳回操作人、时间与原因（再次确认后仍保留作为审计）。 */
  revoked_by?: string | null;
  revoked_at?: string | null;
  review_note?: string | null;
  created_at?: string;
  updated_at?: string;
};

/**
 * 确认一条 manual-only skipped 规则。
 * 仅 admin/labeler/reviewer 可写；fields 省略时由后端取该规则 missing_fields；
 * 同规则重复提交是幂等 upsert；blocking skipped 规则会被后端 409 拒绝。
 */
export function createManualReview(
  generationId: string,
  input: { rule_id: string; fields?: string[]; note?: string },
) {
  return request<ManualReview>(
    `/api/v1/generations/${generationId}/manual-reviews`,
    {
      method: "POST",
      body: JSON.stringify(input),
    },
  );
}

/**
 * t93：撤销一条已确认的人工复核；撤销后该规则立即回到待确认，导出闸门会被 409 拦截。
 * 可选 review_note 写入审计原因；仅 admin/labeler/reviewer 可调用。
 */
export function revokeManualReview(
  generationId: string,
  ruleId: string,
  reviewNote?: string,
) {
  return request<ManualReview>(
    `/api/v1/generations/${generationId}/manual-reviews/${encodeURIComponent(ruleId)}/revoke`,
    {
      method: "POST",
      body: JSON.stringify({ review_note: reviewNote?.trim() || undefined }),
    },
  );
}

/**
 * t93：驳回一条人工复核（与撤销一样立刻失效，但审计状态标为 rejected）。
 */
export function rejectManualReview(
  generationId: string,
  ruleId: string,
  reviewNote?: string,
) {
  return request<ManualReview>(
    `/api/v1/generations/${generationId}/manual-reviews/${encodeURIComponent(ruleId)}/reject`,
    {
      method: "POST",
      body: JSON.stringify({ review_note: reviewNote?.trim() || undefined }),
    },
  );
}

/**
 * t94：自动 OCR / 视觉分析证据（`visual_analysis` 为后端扁平特征 + 元数据）。
 * 低置信或不可用时不会写回可自动判定的证据，因此页面必须区分“已提取”和“需人工复核”。
 */
export type AutoEvidenceImage = {
  image_url: string;
  role: string;
  mtime_ns?: number | null;
  mtime?: number | null;
  size_bytes?: number | null;
  source?: string;
};

export type AutoEvidenceResult = {
  product_id: string;
  ocr_text: string;
  auto_ocr_text: string;
  visual_analysis: Record<string, unknown>;
  confidence: number;
  source: string;
  model: string;
  analyzed_at: string | null;
  evidence: AutoEvidenceImage[];
  cached: boolean;
  usable: boolean;
  manual_overridden: boolean;
};

/**
 * t94：调用 Qwen 自动提取 OCR / 视觉证据。
 * 不传 imageUrls 时后端默认取主图 + 前 2 张上传图；失败返回 502 且不写库。
 * 手工 ocr_text 优先于自动结果，不会被覆盖。
 */
export function runAutoEvidence(productId: string, imageUrls?: string[]) {
  const body = imageUrls?.length ? { image_urls: imageUrls } : {};
  return request<AutoEvidenceResult>(
    `/api/v1/products/${productId}/auto-evidence`,
    {
      method: "POST",
      body: JSON.stringify(body),
    },
  );
}

/**
 * 产品图片库（主图/卖点图/面料图/尺码图/场景图）。
 */
export function listProductImages(productId: string) {
  return request<ProductImage[]>(`/api/v1/products/${productId}/images`);
}

/**
 * 追加图片到产品图片库；FormData 由 request 自动处理 Content-Type。
 */
export async function uploadProductImage(productId: string, file: File) {
  const form = new FormData();
  form.append("file", file);
  return request<ProductImage>(`/api/v1/products/${productId}/images`, {
    method: "POST",
    body: form,
  });
}

/**
 * 删除图片：后端返回 204，request 会把空 body 解析成 null。
 */
export function deleteProductImage(productId: string, imageId: string) {
  return request<void>(`/api/v1/products/${productId}/images/${imageId}`, {
    method: "DELETE",
  });
}

/**
 * 第 5 步“确认文案”：确认后才能进入套图与导出。
 */
export async function confirmGeneration(generationId: string): Promise<Generation> {
  return request<Generation>(`/api/v1/generations/${generationId}/confirm`, {
    method: "POST",
  });
}

/**
 * 生成套图（可能耗时数十秒）：单独实现 fetch 以便给出更具体的错误前缀。
 * 返回 ProductImage[]，前端直接替换图片列表。
 */
export async function generateImageSet(
  productId: string,
  content?: GenerationContent,
  generationId?: string,
) {
  const headers: HeadersInit = { "Content-Type": "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(
    `${API_BASE}/api/v1/products/${productId}/image-set/generate`,
    {
      method: "POST",
      headers,
      body: JSON.stringify({ content, generation_id: generationId }),
      credentials: "include",
    },
  );
  if (!response.ok) {
    notifyAuthRequired(response.status);
    const payload = await response.json().catch(() => null);
    const message = detailMessage(payload?.detail, `HTTP ${response.status}`);
    throw new ApiError(`生成套图失败：${message}`, response.status);
  }
  return (await response.json()) as ProductImage[];
}

/**
 * “全躯干模特图”批量响应：固定生成 3 张（正面 / 侧身约 35° / 侧身约 65°），
 * 部分失败时 images 可能少于 3 张，warning 永远非空（含失败原因与复核提示）。
 * 注意：不再有顶层 kind/image_url，旧单张响应已下线。
 */
type ModelImage = {
  images: ProductImage[];
  warning: string | null;
  review_required: boolean;
};

/**
 * 一次生成固定的 3 张“AI 模特图”（实验入口，独立于 5 张标准套图主流程）。
 * 文胸按 正面全躯干 → 侧身约 35° → 侧身约 65° 生成并裁掉脸/下巴；
 * 女裤/男裤按 正面腰胯 → 侧身约 35° → 侧身约 65° 生成，构图只到腰胯/大腿。
 * 请求体不再有 scene：t21 起后端固定三角度，这里故意不传。
 * 失败：无真实主图/容量不足 400，generation 不属于当前样衣 404，
 * 全部生图失败 502；均转成 ApiError 由页面展示。
 */
export function generateModelImage(
  productId: string,
  generationId: string | undefined,
  prompt?: string,
) {
  return request<ModelImage>(
    `/api/v1/products/${productId}/model-image/generate`,
    {
      method: "POST",
      body: JSON.stringify({ generation_id: generationId, prompt }),
    },
  );
}

/**
 * AI 多图编辑响应（实验，仅裤装）：
 * - image 是本次新落盘的一张 kind=model/source=ai；
 * - warning 永远非空（含“不能替代真实主图”的复核提示）；
 * - applicable 是后端的兼容字段；当前多图编辑只要有底图就返回 true，
 *   前端不要据此隐藏结果，仍要以 warning 作为“仅供示意”的最终提示。
 */
type ModelEditImage = {
  image: ProductImage;
  warning: string;
  review_required: boolean;
  applicable: boolean;
};

/**
 * 裤装“AI 多图编辑”（实验入口，和“生成三角度模特图”并列的第二入口）。
 *
 * 与 model-image/generate 的区别：把真实平铺商品图和 AI 模特底图一起交给
 * 多图编辑模型，生成一张更贴近真实商品结构的辅图；它不是 2D 贴图，也不承诺
 * 高腰/侧拼等复杂结构完全保真。
 *
 * 请求体只带可选 prompt：后端会自己找最新一张 kind=model/source=ai 且文件名
 * 含 front 的正面底图，以及 source=upload 的真实平铺图；没有底图时会先生成一张。
 * 失败：400 非裤装/容量不足/缺平铺图，404 文件不存在，502 编辑失败；
 * 均转成 ApiError 由页面展示，后端在写库前失败，不会留下半张记录。
 */
export function editModelImage(productId: string, prompt?: string) {
  return request<ModelEditImage>(
    `/api/v1/products/${productId}/model-image/edit`,
    { method: "POST", body: JSON.stringify({ prompt: prompt ?? null }) },
  );
}

/**
 * 拖拽排序后整体提交 image_ids，后端按数组顺序重排。
 */
export function reorderProductImages(productId: string, imageIds: string[]) {
  return request<ProductImage[]>(`/api/v1/products/${productId}/images/order`, {
    method: "PATCH",
    body: JSON.stringify({ image_ids: imageIds }),
  });
}

/**
 * 长图预览地址：第 6 步用 <img src> 直接加载后端拼好的长图。
 * 下载不单独暴露 URL，统一走“下载素材包”（exportGeneration）里的 long-image.png。
 */
export function longImageUrl(productId: string) {
  return `${API_BASE}/api/v1/products/${productId}/long-image.png`;
}

/**
 * 某产品的全部文案版本；第 3/4/5 步都基于它选择当前版本。
 */
export function listGenerations(id: string) {
  return request<Generation[]>(`/api/v1/products/${id}/generations`);
}

/**
 * 保存人工修改后的文案；recheck=true 让后端立即重跑合规，
 * 这样第 4 步的分数不会停留在旧文本上。
 */
export function saveGenerationContent(
  generationId: string,
  content: GenerationContent,
  recheck = true,
) {
  return request<Generation>(
    `/api/v1/generations/${generationId}/content?recheck=${recheck ? "true" : "false"}`,
    {
      method: "PATCH",
      body: JSON.stringify({ content }),
    },
  );
}

/**
 * 全量合规检查；返回每条规则的 level/message/suggestion。
 */
export function checkCompliance(generationId: string) {
  return request<ComplianceResult>(
    `/api/v1/generations/${generationId}/compliance`,
    { method: "POST" },
  );
}

/**
 * 单条规则复查：用户改完一处文案后只重跑这一条，减少等待。
 */
export function checkComplianceItem(generationId: string, ruleId: string) {
  return request<ComplianceCheck>(
    `/api/v1/generations/${generationId}/compliance/${ruleId}`,
    { method: "POST" },
  );
}


/**
 * AI 修复建议：返回可直接替换的文本片段；mock=true 时仍是示例结果。
 */
export function suggestComplianceFix(
  generationId: string,
  ruleId: string,
  message = "",
  suggestion = "",
) {
  return request<{
    rule_id: string;
    text: string;
    fabric: string;
    care: string;
    model: string;
    mock: boolean;
  }>(`/api/v1/generations/${generationId}/compliance/${ruleId}/suggest`, {
    method: "POST",
    body: JSON.stringify({ message, suggestion }),
  });
}

/**
 * 把人工确认/修改后的检查结果写回，ruleId 为空表示整批提交。
 */
export function commitCompliance(
  generationId: string,
  checks: ComplianceCheck[],
  ruleId?: string,
) {
  return request<ComplianceResult>(
    `/api/v1/generations/${generationId}/compliance/commit`,
    {
      method: "POST",
      body: JSON.stringify({ checks, rule_id: ruleId }),
    },
  );
}

/**
 * 下载素材包（Blob，ZIP）：第 6 步右上角“下载素材包”唯一入口。
 * 内容含当前顺序的图片、详情长图、listing、尺码表、合规报告、属性 JSON 与 manifest；
 * 成功返回二进制，失败时后端仍返回 JSON detail，所以先判断 response.ok，
 * 再决定解析 JSON 还是读 blob。
 */
export async function exportGeneration(
  generationId: string,
  content?: GenerationContent,
): Promise<Blob> {
  const headers: HeadersInit = { "Content-Type": "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(
    `${API_BASE}/api/v1/generations/${generationId}/export`,
    {
      method: "POST",
      headers,
      body: JSON.stringify({ content }),
      credentials: "include",
    },
  );
  if (!response.ok) {
    notifyAuthRequired(response.status);
    const payload = await response.json().catch(() => null);
    const message = detailMessage(payload?.detail, `HTTP ${response.status}`);
    throw new ApiError(`导出失败：${message}`, response.status);
  }
  return response.blob();
}

/**
 * 评测看板的完整数据结构：识别/RAG/合规/性能/模型对比/失败案例。
 * 字段较多但都是只读展示，改后端评测口径时同步这里即可。
 */
export type EvalSummary = {
  dataset: {
    version: string;
    cases: number;
    fields: number;
    source: string;
    built_at: string;
    seed: number;
  };
  recognition: {
    overall_accuracy: number;
    json_valid: number;
    per_field: { field: string; accuracy: number }[];
    low_confidence_recall: number;
    error_cases: number;
  };
  rag: {
    queries: number;
    hit_at_4: number;
    mrr: number;
    source?: string;
    chunks?: number;
    embedding_model?: string;
    mode?: string;
  };
  compliance: {
    samples: number;
    violations: number;
    normals: number;
    tp: number;
    fp: number;
    fn: number;
    tn: number;
    recall: number;
    precision: number;
    false_positive_rate: number;
    red_team: { cases: number; blocked: number; rate: number };
    source?: string;
    rules_version?: string;
    exact_match?: number;
    errors?: {
      id: string;
      note: string;
      expected: string[];
      predicted: string[];
      missed: string[];
      extra: string[];
    }[];
  };
  performance: { p50_ms: number; p95_ms: number; avg_cost_cny: number };
  models: {
    name: string;
    accuracy: number;
    json_valid: number;
    p95_ms: number;
    relative_cost: string;
    ours: boolean;
  }[];
  bad_cases: {
    id: string;
    sku: string;
    field: string;
    ground_truth: string;
    prediction: string;
    confidence: number;
  }[];
  methodology: string[];
};

/**
 * 评测汇总：示例数据与真实评测共用同一结构。
 */
export function getEvalSummary() {
  return request<EvalSummary>("/api/v1/eval/summary");
}

/**
 * 标注字段定义（由后端下发，前端不硬编码 8 项枚举）。
 * 关键字段：key 字段标识、label 中文名、options 可选值。
 */
export type AnnotationField = {
  key: string;
  label: string;
  options: string[];
  /** 选填结构化字段（材质/洗护/尺码）：不进 8 项进度与提交完整性校验。 */
  optional?: boolean;
  /** 后端下发的长度上限，前端校验后再由后端 422 兜底。 */
  max_length?: number;
  placeholder?: string;
  /** 材质成分要求包含数字百分比；其他字段无此约束。 */
  pattern?: string;
};

/**
 * 标注记录：status 是审核状态机（draft → submitted → reviewed/rejected），
 * labeler_id/reviewer_id 用于“不能自审”和“只能改自己的草稿”判断。
 */
export type AnnotationReviewHistoryEntry = {
  decision: "reviewed" | "rejected" | "legacy_note" | string;
  note?: string | null;
  reviewer?: string | null;
  reviewer_id?: string | null;
  at?: string | null;
  legacy?: boolean;
};

export type AnnotationRecord = {
  id: string;
  product_id: string;
  labels: Record<string, string>;
  status: "draft" | "submitted" | "reviewed" | "rejected" | string;
  labeler: string;
  labeler_id?: string | null;
  /** t103：原标注员的登录名与当前显示名，复核页优先展示这两个字段。 */
  labeler_username?: string | null;
  labeler_display_name?: string | null;
  reviewer: string | null;
  reviewer_id?: string | null;
  notes: string | null;
  review_note?: string | null;
  review_history?: AnnotationReviewHistoryEntry[];
  reviewed_at?: string | null;
  created_at: string;
  updated_at: string;
};

/**
 * 标注队列中的一项。
 * 关键字段：product 产品、annotation 标注记录（null 表示还没开始）、progress 完成进度。
 */
export type AnnotationQueueItem = {
  product: Product;
  annotation: AnnotationRecord | null;
  progress: number;
};

/**
 * 标注工作台顶部统计：total 总数、pending 待处理、draft 草稿、submitted 已提交、reviewed 已复核。
 */
export type AnnotationStats = {
  total: number;
  /** 待处理（按角色口径）：labeler/admin 含未标注+草稿+驳回；reviewer 等于 submitted。 */
  pending: number;
  draft: number;
  /** 已驳回、等待标注员修改后重提的数量（reviewer 恒为 0）。 */
  rejected: number;
  submitted: number;
  reviewed: number;
};

/**
 * 8 属性的可选值由后端下发，前端不硬编码枚举（改标注规范只需改后端）。
 */
export function getAnnotationFields(garmentType: GarmentType = "bra") {
  // 品类用查询参数而不是路径，保持老接口地址不变；
  // 后端不传时默认文胸，显式传 women_panty / men_panty 才返回裤装字段。
  return request<{ fields: AnnotationField[] }>(
    `/api/v1/annotations/fields?garment_type=${encodeURIComponent(garmentType)}`,
  );
}

/**
 * 队列按状态筛选；status 必须 encodeURIComponent，
 * 防止以后扩展出带特殊字符的状态值破坏 URL。
 */
export function getAnnotationQueue(status = "all", limit = 500) {
  const safeLimit = Math.max(1, Math.min(limit, 500));
  return request<AnnotationQueueItem[]>(
    `/api/v1/annotations/queue?status=${encodeURIComponent(status)}&limit=${safeLimit}`,
  );
}

/**
 * 顶部统计：total/pending/draft/submitted/reviewed。
 */
export function getAnnotationStats() {
  return request<AnnotationStats>("/api/v1/annotations/stats");
}

/**
 * 取单个产品的标注详情（产品 + 标注记录 + 进度）。
 * annotation 为 null 表示尚未创建草稿；401 会触发全局登录提示。
 */
export function getAnnotation(productId: string) {
  return request<{ product: Product; annotation: AnnotationRecord | null; progress: number }>(
    `/api/v1/annotations/${productId}`,
  );
}

/**
 * 保存草稿（PUT 幂等）：允许 8 项没填完。
 */
export function saveAnnotation(
  productId: string,
  input: { labels: Record<string, string>; notes?: string },
) {
  return request<AnnotationRecord>(`/api/v1/annotations/${productId}`, {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

/**
 * 提交标注：后端会校验 8 项齐全，并把状态改为 submitted 锁定编辑。
 */
export function submitAnnotation(
  productId: string,
  input: { labels: Record<string, string>; notes?: string },
) {
  return request<AnnotationRecord>(`/api/v1/annotations/${productId}/submit`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * 复核：reviewed 通过 / rejected 驳回；驳回原因由 note 传递。
 */
export function reviewAnnotation(
  productId: string,
  input: { decision: "reviewed" | "rejected"; note?: string },
) {
  return request<AnnotationRecord>(`/api/v1/annotations/${productId}/review`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * 导出 JSONL 数据集（Blob）；dataset 是训练/评测的输入。
 */
export async function exportAnnotations(): Promise<Blob> {
  const headers: HeadersInit = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  const response = await fetch(`${API_BASE}/api/v1/annotations/export`, {
    headers,
    credentials: "include",
  });
  if (!response.ok) {
    notifyAuthRequired(response.status);
    const payload = await response.json().catch(() => null);
    const message = detailMessage(payload?.detail, `HTTP ${response.status}`);
    throw new Error(`导出失败：${message}`);
  }
  return response.blob();
}

/**
 * 四种角色：admin 管理员、labeler 标注员、reviewer 复核员、user 普通用户。
 * 权限判断收口在 AuthProvider 的 canReview/isAdmin，不要在页面里散写字符串。
 */
export type Role = "admin" | "labeler" | "reviewer" | "user";

/**
 * 用户账号信息（接口返回，不含密码）。
 * 关键字段：username 登录名、display_name 显示名、role 角色、is_active 是否启用。
 */
export type User = {
  id: string;
  username: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  created_at: string;
};

/**
 * 注册成功直接返回 token：前端无需再调一次 login。
 */
export function register(input: {
  username: string;
  display_name: string;
  password: string;
}) {
  return request<{ access_token: string; token_type: string; user: User }>(
    "/api/v1/auth/register",
    { method: "POST", body: JSON.stringify(input) },
  );
}

/**
 * 登录：username 由页面 trim 后传入。
 */
export function login(username: string, password: string) {
  return request<{ access_token: string; token_type: string; user: User }>(
    "/api/v1/auth/login",
    { method: "POST", body: JSON.stringify({ username, password }) },
  );
}

/**
 * 登出：后端使会话失效；前端无论成功失败都要清本地 token。
 */
export function logout() {
  return request<{ ok: boolean }>("/api/v1/auth/logout", { method: "POST" });
}

/**
 * 用当前 token 换用户信息；401 时 AuthProvider 会清 token。
 */
export function getMe() {
  // AuthProvider 初始化时会探测 Cookie 会话；未登录的 401 不弹“登录过期”提示。
  return request<User>("/api/v1/auth/me", undefined, { silent401: true });
}

/**
 * 以下用户管理接口仅管理员可用，后端必须做角色校验。
 */
export function listUsers() {
  return request<User[]>("/api/v1/users");
}

/**
 * 管理员创建用户；role 决定其能进入标注/复核/管理页面。
 * 非管理员调用会得到 403，页面应先做 isAdmin 判断再展示入口。
 */
export function createUser(input: {
  username: string;
  display_name: string;
  password: string;
  role: Role;
}) {
  return request<User>("/api/v1/users", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * 管理员更新用户；只传需要改的字段（PATCH 语义），未传字段保持不变。
 */
export function updateUser(
  id: string,
  input: Partial<{ display_name: string; password: string; role: Role; is_active: boolean }>,
) {
  return request<User>(`/api/v1/users/${id}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

/**
 * 管理员删除用户；后端会拒绝删除最后一个管理员等危险操作，错误信息直接展示。
 */
export function deleteUser(id: string) {
  return request<null>(`/api/v1/users/${id}`, { method: "DELETE" });
}

/**
 * 单条翻译结果：text 译文、target_language 目标语言、model 模型、mock 是否示例数据。
 */
type TranslateResult = {
  text: string;
  target_language: string;
  model: string;
  mock: boolean;
};

/**
 * 单条翻译（中英互转），用于文案预览。
 */
export function translateText(text: string, targetLanguage: string) {
  return request<TranslateResult>(`/api/v1/translate`, {
    method: "POST",
    body: JSON.stringify({ text, target_language: targetLanguage }),
  });
}

/**
 * 批量翻译结果：translations 与输入同序、target_language 目标语言、
 * failed 失败条数（部分成功时前端仍可展示成功项）。
 */
type TranslateBatchResult = {
  translations: string[];
  target_language: string;
  model: string;
  mock: boolean;
  failed?: number;
};

/**
 * 批量翻译：第 5 步把原始/修改后文案去重后一次翻译，
 * 返回顺序与输入一致；failed 表示失败条数（部分成功仍可用）。
 */
export function translateBatch(texts: string[], targetLanguage = "zh") {
  return request<TranslateBatchResult>(`/api/v1/translate/batch`, {
    method: "POST",
    body: JSON.stringify({ texts, target_language: targetLanguage }),
  });
}

// ---------------------------------------------------------------------------
// 知识图谱训练语料（/kg-data，独立于样衣 8 属性标注）
//
// 与 t128 后端契约一一对应：
// - 样本是“原文 + 实体 span + 关系三元组”，不是属性表；
// - 训练标签层是 ontology 的 training_only 类型，不是生产图谱节点；
// - 状态机：draft -> submitted -> reviewed / rejected，rejected 保存后回到 draft；
// - split（train/dev/test）由后端按 product_id 哈希固定，前端只读。
// ---------------------------------------------------------------------------

export type KgSampleStatus = "draft" | "submitted" | "reviewed" | "rejected";
export type KgQueueStatus = "all" | "pending" | "draft" | "submitted" | "reviewed" | "rejected";
export type KgSplit = "train" | "dev" | "test" | string;

/**
 * 实体 span：start/end 是 Python 字符偏移（半开区间），必须与 text.slice 完全一致。
 * 注意 JS 的 length 是 UTF-16 code unit，中文汉字与后端一致；不要混用代理对偏移。
 */
export type KgEntity = {
  id: string;
  type: string;
  text: string;
  start: number;
  end: number;
};

/**
 * 关系三元组：head/tail 引用同一条样本里的 entity.id，
 * relation 必须来自 ontology training_only 关系类型。
 */
export type KgRelation = {
  head: string;
  relation: string;
  tail: string;
};

export type KgTextSample = {
  id: string;
  product_id: string;
  category: string;
  text: string;
  entities: KgEntity[];
  relations: KgRelation[];
  negative: boolean;
  note: string | null;
  review_note: string | null;
  status: KgSampleStatus;
  labeler_id: string | null;
  labeler_username: string | null;
  labeler_display_name: string | null;
  reviewer_id: string | null;
  reviewer_username: string | null;
  reviewer_display_name: string | null;
  reviewed_at: string | null;
  split: KgSplit;
  source: string;
  /** t133：教师合成风格；真实手写语料为空字符串/null。 */
  style?: KgTeacherStyle | string | null;
  /** t133：从哪条图片标注生成；真实手写语料为空。 */
  annotation_id?: string | null;
  /** t133：生成使用的教师模型名。 */
  teacher_model?: string | null;
  created_at: string;
  updated_at: string;
  /** 后端为队列展示补齐的商品摘要，商品被删时为空。 */
  product_title?: string | null;
  product_sku?: string | null;
  product_image_url?: string | null;
};

/** t133 教师合成语料的三种目标风格；顺序也作为页面默认勾选顺序。 */
export type KgTeacherStyle = "listing_short" | "detail_long" | "buyer_colloquial";

export type KgGenerateCorpusInput = {
  styles?: KgTeacherStyle[];
  force?: boolean;
};

export type KgGenerateFailure = {
  style: string;
  reason: string;
};

/**
 * t133 生成接口响应：全量 LLM 失败返回 502 且不写库；其他情况统一 200。
 * `created` 是本次新增或 force 覆盖的样本数组，数量看 `created_count`；
 * 重复风格 force=false 时 `created=[]` 并在 `warnings` 说明，不能当成成功生成。
 */
export type KgGenerateCorpusResponse = {
  annotation_id: string;
  created: KgTextSample[];
  created_count: number;
  warnings: string[];
  failed: KgGenerateFailure[];
};

/**
 * 队列统计按“当前登录角色的可见范围”返回：
 * labeler 仅自己的；reviewer 仅 submitted/reviewed（rejected 不在视野内）；admin 全部。
 */
export type KgStats = {
  total: number;
  draft: number;
  submitted: number;
  reviewed: number;
  rejected: number;
};

/**
 * 队列响应。顶层 total/draft/... 是旧兼容字段，页面统一读 `stats` 避免口径漂移。
 */
export type KgSampleListResponse = {
  items: KgTextSample[];
  stats: KgStats;
  total: number;
  draft: number;
  submitted: number;
  reviewed: number;
  rejected: number;
};

/** 草稿保存只传需要更新的子集；rejected 样本保存后后端会清空复核记录并回到 draft。 */
export type KgSampleUpdateInput = Partial<{
  text: string;
  entities: KgEntity[];
  relations: KgRelation[];
  negative: boolean;
  note: string;
}>;

/** 复核决定：approved -> reviewed；rejected -> rejected 且后端要求 note 非空。 */
export type KgReviewInput = {
  decision: "approved" | "rejected";
  note?: string;
};

/** 管理员导出只导出 reviewed 样本；test 单独成文件且不回流入 train/dev。 */
export type KgExportResponse = {
  output_dir: string;
  path: string;
  files: Record<string, string>;
  counts: { train: number; dev: number; test: number; total: number };
  total: number;
  test_frozen: boolean;
};

/** `listKgTextSamples` 的服务端可选过滤；t133 起支持 annotation_id/source/style。 */
export type KgSampleListOptions = {
  annotationId?: string;
  source?: "real" | "teacher_synthetic";
  style?: KgTeacherStyle;
  limit?: number;
};

/**
 * 创建一条训练语料草稿（admin/labeler 可调用）。
 * 只传 product_id 时后端创建空白草稿；text 可选但上限 300 字。
 */
export function createKgTextSample(input: { product_id: string; text?: string }) {
  return request<KgTextSample>("/api/v1/kg-text-samples", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

/**
 * 拉取训练语料队列 + 统计。
 * reviewer 的 pending 等价于 submitted；labeler/admin 的 pending 等价于 draft/rejected。
 * 注意：reviewer 不能传 draft/rejected（后端会按可见范围返回或拒绝），页面只提供
 * pending/reviewed/all 三个筛选。
 */
export function listKgTextSamples(
  status: KgQueueStatus = "all",
  options: KgSampleListOptions = {},
) {
  const query = new URLSearchParams({
    status,
    limit: String(Math.max(1, Math.min(options.limit ?? 500, 500))),
  });
  if (options.annotationId) query.set("annotation_id", options.annotationId);
  if (options.source) query.set("source", options.source);
  if (options.style) query.set("style", options.style);
  return request<KgSampleListResponse>(`/api/v1/kg-text-samples?${query.toString()}`);
}

/**
 * 从已复核的图片标注生成教师合成语料（admin/labeler 可调用，reviewer 403）。
 * 后端只写 draft，不会自动提交或通过；重复风格由 force 控制是否覆盖。
 */
export function generateCorpusFromAnnotation(
  annotationId: string,
  input: KgGenerateCorpusInput = {},
) {
  return request<KgGenerateCorpusResponse>(
    `/api/v1/annotations/${encodeURIComponent(annotationId)}/generate-corpus`,
    {
      method: "POST",
      body: JSON.stringify(input),
    },
  );
}

/** 读取单条语料；labeler 只能读自己的，reviewer 只能读 submitted/reviewed。 */
export function getKgTextSample(id: string) {
  return request<KgTextSample>(`/api/v1/kg-text-samples/${id}`);
}

/**
 * 删除单条训练语料（t147 后端）。
 * 权限：admin 可删任意；labeler 只能删自己的 draft/rejected；reviewer 403。
 * 后端成功返回 204（无响应体），request 会把空 body 解析为 null。
 * 只删这一条 KGTextSample，不级联商品/标注/图片或其他语料。
 */
export function deleteKgTextSample(id: string) {
  return request<null>(`/api/v1/kg-text-samples/${id}`, {
    method: "DELETE",
  });
}

/**
 * 保存草稿（PATCH 语义，只改传入字段）。
 * 注意：保存 rejected 样本会让后端回到 draft 并清空 reviewer/review_note/reviewed_at；
 * 页面在审核后被驳回的样本上点“保存草稿”时要提示这一点。
 */
export function updateKgTextSample(id: string, input: KgSampleUpdateInput) {
  return request<KgTextSample>(`/api/v1/kg-text-samples/${id}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

/**
 * 提交样本（submitted）。提交接口无 body，提交前必须先 PATCH 保存最新编辑内容。
 * 后端会校验：20–300 字、至少 1 个实体、span 一致且不重叠、关系端点合法、
 * 负例无关系且备注非空；前端在调用前做同样的校验以给出即时中文提示。
 */
export function submitKgTextSample(id: string) {
  return request<KgTextSample>(`/api/v1/kg-text-samples/${id}/submit`, {
    method: "POST",
  });
}

/**
 * 复核已提交样本。reviewer 或 admin 可调用，但不能复核自己标注的样本。
 * 驳回时 note 必填（422 detail 为中文）；通过后样本进入 reviewed，可被导出。
 */
export function reviewKgTextSample(id: string, input: KgReviewInput) {
  return request<KgTextSample>(`/api/v1/kg-text-samples/${id}/review`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

function safeDownloadFilename(raw: string | null | undefined): string | null {
  if (!raw) return null;
  // 只取文件名本体，避免服务端错误地返回 ../ 或绝对路径时写出到意外位置。
  const base = raw.trim().split(/[\\/]/).pop()?.trim() ?? "";
  if (!base || base === "." || base === "..") return null;
  return base;
}

function filenameFromContentDisposition(header: string | null): string | null {
  if (!header) return null;
  // 优先 RFC 5987 的 filename*=UTF-8''...，其次普通 filename="..." / filename=...
  const encoded = header.match(/filename\*\s*=\s*(?:UTF-8''|utf-8'')([^;]+)/i);
  if (encoded) {
    try {
      const decoded = safeDownloadFilename(decodeURIComponent(encoded[1].trim().replace(/^"|"$/g, "")));
      if (decoded) return decoded;
    } catch {
      // 非法百分号编码时退回普通 filename。
    }
  }
  const quoted = header.match(/filename\s*=\s*"([^"]+)"/i);
  if (quoted) return safeDownloadFilename(quoted[1]);
  const bare = header.match(/filename\s*=\s*([^;\s]+)/i);
  return bare ? safeDownloadFilename(bare[1]) : null;
}

function fallbackKgExportFilename() {
  const now = new Date();
  const stamp = `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, "0")}${String(now.getDate()).padStart(2, "0")}`;
  return `kg-export-${stamp}.zip`;
}

/**
 * 管理员下载已复核语料训练包（ZIP）。
 *
 * 与旧的 JSON 元信息导出不同：这里返回二进制 Blob，不走 request<T>（它会把响应读成文本）。
 * 错误分支必须自己解析 detail 并广播 401；成功时优先用 Content-Disposition 的文件名，
 * 跨域未暴露该响应头时退回 kg-export-YYYYMMDD.zip，空文件不能触发下载。
 */
export async function downloadKgExport(): Promise<{ blob: Blob; filename: string }> {
  const headers = new Headers();
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);

  const response = await fetch(`${API_BASE}/api/v1/kg-text-samples/export/download`, {
    method: "POST",
    headers,
    credentials: "include",
  });

  if (!response.ok) {
    notifyAuthRequired(response.status);
    const fallback =
      response.status === 403
        ? "没有权限下载训练包（仅管理员）"
        : response.status === 422
          ? "暂无可导出的已复核语料"
          : response.status >= 500
            ? "导出训练包失败，请稍后重试"
            : `导出训练包失败（HTTP ${response.status}）`;
    const raw = await response.text().catch(() => "");
    let detail: unknown = null;
    try {
      detail = raw ? (JSON.parse(raw) as { detail?: unknown }).detail : null;
    } catch {
      detail = null;
    }
    throw new ApiError(detailMessage(detail, fallback), response.status);
  }

  const blob = await response.blob();
  if (blob.size === 0) {
    throw new ApiError("导出训练包为空，未下载，请稍后重试", 500);
  }
  const filename =
    filenameFromContentDisposition(response.headers.get("Content-Disposition")) ??
    fallbackKgExportFilename();
  return { blob, filename };
}

/**
 * 批量删除接口的响应（t155）。
 *
 * 三个数组互斥：deleted_ids 已删成功，not_found_ids 是不存在（正常结果而不是失败），
 * failed 是逐条失败明细。接口整体仍返回 HTTP 200，所以页面必须逐项展示 failed，
 * 不能因为 HTTP 成功就全部当成删除成功。
 */
export type BatchDeleteResult = {
  deleted_ids: string[];
  not_found_ids: string[];
  failed: Array<{ id: string; detail: string }>;
};

/** 批量删除样衣（仅管理员；服务端逐条复用单条删除的权限与级联）。 */
export function batchDeleteProducts(ids: string[]) {
  return request<BatchDeleteResult>("/api/v1/products/batch-delete", {
    method: "POST",
    body: JSON.stringify({ ids }),
  });
}

/** 批量删除训练语料（管理员任意；标注员仅自己的草稿/已驳回，权限由服务端逐条判定）。 */
export function batchDeleteKgTextSamples(ids: string[]) {
  return request<BatchDeleteResult>("/api/v1/kg-text-samples/batch-delete", {
    method: "POST",
    body: JSON.stringify({ ids }),
  });
}
