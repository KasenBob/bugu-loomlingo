export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";

const TOKEN_KEY = "bugu_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (typeof window === "undefined") return;
  if (token) window.localStorage.setItem(TOKEN_KEY, token);
  else window.localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export type AttributeValue = {
  value: string | string[];
  confidence: number;
  evidence: string;
};

export type SizeChartRow = {
  size: string;
  underbust: string;
  bust: string;
};

export type Recognition = {
  mock: boolean;
  items: Record<string, AttributeValue>;
  model: string;
  image_url?: string;
  latency_ms: number;
  overall_confidence: number;
  fallback_reason?: string;
};

export type Product = {
  id: string;
  sku: string;
  title: string;
  image_url: string | null;
  status: "draft" | "recognized" | "confirmed" | "annotated" | string;
  attributes: Recognition | Record<string, never>;
  active_generation_id?: string | null;
  created_at: string;
};

export const ATTRIBUTE_LABELS: Record<string, string> = {
  category: "品类",
  cup: "杯型",
  strap: "肩带",
  lace: "花边",
  fabric: "面料",
  craft: "工艺",
  style: "风格",
  selling_points: "卖点",
};

function notifyAuthRequired(status: number) {
  if (status !== 401 || typeof window === "undefined") return;
  window.dispatchEvent(new Event("bugu:unauthorized"));
}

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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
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
    notifyAuthRequired(res.status);
    const detail =
      typeof data === "object" && data && "detail" in data
        ? detailMessage((data as { detail: unknown }).detail, `请求失败（HTTP ${res.status}）`)
        : `请求失败（HTTP ${res.status}）`;
    throw new ApiError(detail, res.status);
  }

  return data as T;
}

export function getHealth() {
  return request<{ status: string; database: string }>("/api/v1/health");
}

export function uploadImage(file: File) {
  const body = new FormData();
  body.append("file", file);
  return request<{ url: string; filename: string }>("/api/v1/uploads", {
    method: "POST",
    body,
  });
}

export function createProduct(input: { title: string; image_url: string }) {
  return request<Product>("/api/v1/products", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export type WorkflowStepKey =
  | "recognize"
  | "confirm_attributes"
  | "generate_content"
  | "compliance"
  | "copy_confirm"
  | "assets";

export type WorkflowStep = {
  step: number;
  key: WorkflowStepKey | string;
  title: string;
  status: "completed" | "current" | "locked";
  locked: boolean;
  completed: boolean;
  blocking_reason: string | null;
};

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

export function getProductWorkflow(productId: string) {
  return request<ProductWorkflow>(
    `/api/v1/products/${productId}/workflow`,
  );
}

export function setActiveGeneration(
  productId: string,
  generationId: string | null,
) {
  return request<Product>(`/api/v1/products/${productId}/active-generation`, {
    method: "PATCH",
    body: JSON.stringify({ generation_id: generationId }),
  });
}

export function listProducts() {
  return request<Product[]>("/api/v1/products");
}

export function getProduct(id: string) {
  return request<Product>(`/api/v1/products/${id}`);
}

export function confirmProductAttributes(productId: string) {
  return request<Product>(`/api/v1/products/${productId}/confirm`, {
    method: "POST",
  });
}

export function updateSizeChart(productId: string, rows: SizeChartRow[]) {
  return request<Product>(`/api/v1/products/${productId}/size-chart`, {
    method: "PATCH",
    body: JSON.stringify({ rows }),
  });
}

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

export function recognizeProduct(id: string) {
  return request<Product>(`/api/v1/products/${id}/recognize`, {
    method: "POST",
  });
}


export type VariantScores = {
  comp: number;
  read: number;
  kw: number;
  culture: number;
};

export type VariantPreview = {
  id: "stable" | "social" | "promo" | string;
  name: string;
  tag: string;
  title: string;
  scores: VariantScores;
  note: string;
};

export type Source = {
  code: string;
  title: string;
  note: string;
  score?: number;
  category?: string;
  doc_id?: string;
  source?: string;
};

export type ProductImage = {
  id: string;
  product_id: string;
  image_url: string;
  filename: string;
  kind: "main" | "selling" | "material" | "size" | "scene" | "upload" | string;
  source: "generated" | "upload" | string;
  sort_order: number;
  created_at: string;
};

export type GenerationContent = {
  title: string;
  bullets: string[];
  description: string;
  keywords: string[];
  size_chart: { size: string; underbust: string; bust: string }[];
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

export async function generateBatch(
  productId: string,
  force = false,
): Promise<{ items: Generation[]; errors: { platform: string; language: string; message: string }[] }> {
  return request<{ items: Generation[]; errors: { platform: string; language: string; message: string }[] }>(
    `/api/v1/products/${productId}/generations/batch`,
    {
      method: "POST",
      body: JSON.stringify({ force }),
    },
  );
}

export function generateListing(
  id: string,
  input: { platform: string; language: string; variant: string },
) {
  return request<Generation>(`/api/v1/products/${id}/generate`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export type ComplianceLevel = "pass" | "warn" | "high";

export type ComplianceCheck = {
  rule_id: string;
  category: string;
  level: ComplianceLevel;
  message: string;
  suggestion: string;
  location: string;
};

export type ComplianceResult = {
  generation_id: string;
  score: number;
  export_allowed: boolean;
  counts: { pass: number; warn: number; high: number };
  checks: ComplianceCheck[];
  rules_version: string;
  checked_at: string;
};

export function listProductImages(productId: string) {
  return request<ProductImage[]>(`/api/v1/products/${productId}/images`);
}

export async function uploadProductImage(productId: string, file: File) {
  const form = new FormData();
  form.append("file", file);
  return request<ProductImage>(`/api/v1/products/${productId}/images`, {
    method: "POST",
    body: form,
  });
}

export function deleteProductImage(productId: string, imageId: string) {
  return request<void>(`/api/v1/products/${productId}/images/${imageId}`, {
    method: "DELETE",
  });
}

export async function confirmGeneration(generationId: string): Promise<Generation> {
  return request<Generation>(`/api/v1/generations/${generationId}/confirm`, {
    method: "POST",
  });
}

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

export function imageSetExportUrl(productId: string) {
  return `${API_BASE}/api/v1/products/${productId}/images/export`;
}

export function reorderProductImages(productId: string, imageIds: string[]) {
  return request<ProductImage[]>(`/api/v1/products/${productId}/images/order`, {
    method: "PATCH",
    body: JSON.stringify({ image_ids: imageIds }),
  });
}

export function longImageUrl(productId: string) {
  return `${API_BASE}/api/v1/products/${productId}/long-image.png`;
}

export function detailPageUrl(generationId: string) {
  return `${API_BASE}/api/v1/generations/${generationId}/detail-page.png`;
}

export function listGenerations(id: string) {
  return request<Generation[]>(`/api/v1/products/${id}/generations`);
}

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

export function checkCompliance(generationId: string) {
  return request<ComplianceResult>(
    `/api/v1/generations/${generationId}/compliance`,
    { method: "POST" },
  );
}

export function checkComplianceItem(generationId: string, ruleId: string) {
  return request<ComplianceCheck>(
    `/api/v1/generations/${generationId}/compliance/${ruleId}`,
    { method: "POST" },
  );
}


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

export function getEvalSummary() {
  return request<EvalSummary>("/api/v1/eval/summary");
}

export type AnnotationField = {
  key: string;
  label: string;
  options: string[];
};

export type AnnotationRecord = {
  id: string;
  product_id: string;
  labels: Record<string, string>;
  status: "draft" | "submitted" | "reviewed" | "rejected" | string;
  labeler: string;
  labeler_id?: string | null;
  reviewer: string | null;
  reviewer_id?: string | null;
  notes: string | null;
  review_note?: string | null;
  reviewed_at?: string | null;
  created_at: string;
  updated_at: string;
};

export type AnnotationQueueItem = {
  product: Product;
  annotation: AnnotationRecord | null;
  progress: number;
};

export type AnnotationStats = {
  total: number;
  pending: number;
  draft: number;
  submitted: number;
  reviewed: number;
};

export function getAnnotationFields() {
  return request<{ fields: AnnotationField[] }>("/api/v1/annotations/fields");
}

export function getAnnotationQueue(status = "all") {
  return request<AnnotationQueueItem[]>(
    `/api/v1/annotations/queue?status=${encodeURIComponent(status)}`,
  );
}

export function getAnnotationStats() {
  return request<AnnotationStats>("/api/v1/annotations/stats");
}

export function getAnnotation(productId: string) {
  return request<{ product: Product; annotation: AnnotationRecord | null; progress: number }>(
    `/api/v1/annotations/${productId}`,
  );
}

export function saveAnnotation(
  productId: string,
  input: { labels: Record<string, string>; notes?: string },
) {
  return request<AnnotationRecord>(`/api/v1/annotations/${productId}`, {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function submitAnnotation(
  productId: string,
  input: { labels: Record<string, string>; notes?: string },
) {
  return request<AnnotationRecord>(`/api/v1/annotations/${productId}/submit`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function reviewAnnotation(
  productId: string,
  input: { decision: "reviewed" | "rejected"; note?: string },
) {
  return request<AnnotationRecord>(`/api/v1/annotations/${productId}/review`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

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

export type Role = "admin" | "labeler" | "reviewer" | "user";

export type User = {
  id: string;
  username: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  created_at: string;
};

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

export function login(username: string, password: string) {
  return request<{ access_token: string; token_type: string; user: User }>(
    "/api/v1/auth/login",
    { method: "POST", body: JSON.stringify({ username, password }) },
  );
}

export function logout() {
  return request<{ ok: boolean }>("/api/v1/auth/logout", { method: "POST" });
}

export function getMe() {
  return request<User>("/api/v1/auth/me");
}

export function listUsers() {
  return request<User[]>("/api/v1/users");
}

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

export function updateUser(
  id: string,
  input: Partial<{ display_name: string; password: string; role: Role; is_active: boolean }>,
) {
  return request<User>(`/api/v1/users/${id}`, {
    method: "PATCH",
    body: JSON.stringify(input),
  });
}

export function deleteUser(id: string) {
  return request<null>(`/api/v1/users/${id}`, { method: "DELETE" });
}

export type TranslateResult = {
  text: string;
  target_language: string;
  model: string;
  mock: boolean;
};

export function translateText(text: string, targetLanguage: string) {
  return request<TranslateResult>(`/api/v1/translate`, {
    method: "POST",
    body: JSON.stringify({ text, target_language: targetLanguage }),
  });
}

export type TranslateBatchResult = {
  translations: string[];
  target_language: string;
  model: string;
  mock: boolean;
  failed?: number;
};

export function translateBatch(texts: string[], targetLanguage = "zh") {
  return request<TranslateBatchResult>(`/api/v1/translate/batch`, {
    method: "POST",
    body: JSON.stringify({ texts, target_language: targetLanguage }),
  });
}

export type BackgroundScene = "home" | "commute" | "resort" | "studio" | "festival";

export function generateBackground(
  productId: string,
  scene: BackgroundScene,
  prompt?: string,
) {
  return request<ProductImage>(`/api/v1/products/${productId}/backgrounds/generate`, {
    method: "POST",
    body: JSON.stringify({ scene, prompt }),
  });
}
