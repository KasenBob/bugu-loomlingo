export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";

export type AttributeValue = {
  value: string | string[];
  confidence: number;
  evidence: string;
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
  status: "draft" | "recognized" | string;
  attributes: Recognition | Record<string, never>;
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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  const text = await res.text();
  let data: unknown = null;

  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }

  if (!res.ok) {
    const detail =
      typeof data === "object" && data && "detail" in data
        ? String((data as { detail: unknown }).detail)
        : `请求失败（HTTP ${res.status}）`;
    throw new Error(detail);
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

export function getProduct(id: string) {
  return request<Product>(`/api/v1/products/${id}`);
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
  compliance_score: number | null;
  cost_cny: number | null;
  latency_ms: number | null;
  created_at: string;
};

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

export function listGenerations(id: string) {
  return request<Generation[]>(`/api/v1/products/${id}/generations`);
}

export function checkCompliance(generationId: string) {
  return request<ComplianceResult>(
    `/api/v1/generations/${generationId}/compliance`,
    { method: "POST" },
  );
}


export async function exportGeneration(
  generationId: string,
  content?: GenerationContent,
): Promise<Blob> {
  const response = await fetch(
    `${API_BASE}/api/v1/generations/${generationId}/export`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content }),
    },
  );
  if (!response.ok) {
    throw new Error(`导出失败（HTTP ${response.status}）`);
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
  status: "draft" | "submitted" | "reviewed" | string;
  labeler: string;
  reviewer: string | null;
  notes: string | null;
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
  input: { labeler: string; labels: Record<string, string>; notes?: string },
) {
  return request<AnnotationRecord>(`/api/v1/annotations/${productId}`, {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export function submitAnnotation(
  productId: string,
  input: { labeler: string; labels: Record<string, string>; notes?: string },
) {
  return request<AnnotationRecord>(`/api/v1/annotations/${productId}/submit`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function reviewAnnotation(productId: string, reviewer: string) {
  return request<AnnotationRecord>(`/api/v1/annotations/${productId}/review`, {
    method: "POST",
    body: JSON.stringify({ reviewer }),
  });
}

export const ANNOTATION_EXPORT_URL = `${API_BASE}/api/v1/annotations/export`;
