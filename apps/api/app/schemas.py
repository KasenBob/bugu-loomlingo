from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class HealthResponse(BaseModel):
    status: str
    app: str
    env: str
    version: str
    database: str


class UploadOut(BaseModel):
    url: str
    filename: str


class ProductCreate(BaseModel):
    sku: str | None = Field(default=None, max_length=64)
    title: str = Field(default="未命名样衣", min_length=1, max_length=200)
    image_url: str | None = Field(default=None, max_length=500)


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    sku: str
    title: str
    image_url: str | None
    status: str
    attributes: dict[str, Any]
    owner_id: str | None = None
    active_generation_id: str | None = None
    created_at: datetime


class ActiveGenerationUpdate(BaseModel):
    generation_id: str | None = None


class WorkflowStepOut(BaseModel):
    step: int
    key: str
    title: str
    status: Literal["completed", "current", "locked"]
    locked: bool
    completed: bool
    blocking_reason: str | None = None


class ProductWorkflowOut(BaseModel):
    product_id: str
    product_status: str
    current_step: int
    steps: list[WorkflowStepOut]
    latest_generation_id: str | None
    active_generation_id: str | None
    generation_count: int
    compliance_score: int | None
    images_count: int
    blocking_reason: str | None


class BackgroundGenerateRequest(BaseModel):
    scene: Literal["home", "commute", "resort", "studio", "festival"] = "home"
    prompt: str | None = Field(default=None, max_length=200)


class ProductImageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    image_url: str
    filename: str
    kind: str
    source: str
    sort_order: int
    created_at: datetime


class SizeChartRow(BaseModel):
    size: str = Field(min_length=1, max_length=20)
    underbust: str = Field(min_length=1, max_length=40)
    bust: str = Field(min_length=1, max_length=40)


class SizeChartUpdate(BaseModel):
    rows: list[SizeChartRow] = Field(min_length=1, max_length=12)


class AttributeUpdate(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    value: str | list[str] | None = None
    confirm: bool = False


class GenerateRequest(BaseModel):
    platform: Literal["tiktok", "shopee", "lazada"] = "tiktok"
    language: Literal["en", "id", "th", "zh"] = "en"
    variant: Literal["stable", "social", "promo"] = "stable"


class GenerationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    platform: str
    language: str
    variant: str
    content: dict[str, Any]
    original_content: dict[str, Any] | None = None
    content_confirmed_at: datetime | None = None
    compliance_score: int | None
    cost_cny: float | None
    latency_ms: int | None
    created_at: datetime


class ComplianceCheck(BaseModel):
    rule_id: str
    category: str
    level: Literal["pass", "warn", "high"]
    message: str
    suggestion: str
    location: str


class ComplianceFixSuggestionRequest(BaseModel):
    message: str = ""
    suggestion: str = ""


class ComplianceFixSuggestion(BaseModel):
    rule_id: str
    text: str = ""
    fabric: str = ""
    care: str = ""
    model: str = "fallback"
    mock: bool = True


class ComplianceCommit(BaseModel):
    # Kept for the existing frontend contract, but never used as the verdict.
    checks: list[ComplianceCheck] = Field(default_factory=list)
    # Optional copy edit; the server recomputes compliance after applying it.
    content: dict[str, Any] | None = None
    # When set, only this rule is re-judged; the rest reuse the last full
    # server result stored on the generation.
    rule_id: str | None = None


class ExportRequest(BaseModel):
    content: dict[str, Any] | None = None


class ImageSetRequest(BaseModel):
    content: dict[str, Any] | None = None
    generation_id: str | None = None


class BatchGenerateRequest(BaseModel):
    force: bool = False


class BatchGenerationError(BaseModel):
    platform: str
    language: str
    message: str


class BatchGenerationOut(BaseModel):
    items: list["GenerationOut"]
    errors: list[BatchGenerationError]


class ContentUpdate(BaseModel):
    content: dict[str, Any]


class ImageOrderUpdate(BaseModel):
    image_ids: list[str]


class ComplianceOut(BaseModel):
    generation_id: str
    score: int
    export_allowed: bool
    counts: dict[str, int]
    checks: list[ComplianceCheck]
    rules_version: str
    checked_at: datetime


class AnnotationSave(BaseModel):
    labels: dict[str, str] = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=1000)


class AnnotationSubmit(AnnotationSave):
    pass


class AnnotationReview(BaseModel):
    decision: Literal["reviewed", "rejected"] = "reviewed"
    note: str | None = Field(default=None, max_length=1000)


class AnnotationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    labels: dict[str, str]
    status: str
    labeler: str
    labeler_id: str | None = None
    reviewer: str | None
    reviewer_id: str | None = None
    notes: str | None
    review_note: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AnnotationQueueItem(BaseModel):
    product: ProductOut
    annotation: AnnotationOut | None
    progress: int


class AnnotationStats(BaseModel):
    total: int
    pending: int
    draft: int
    submitted: int
    reviewed: int


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    display_name: str
    role: str
    is_active: bool
    created_at: datetime


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    role: Literal["admin", "labeler", "reviewer", "user"] = "labeler"


class RegisterRequest(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=6, max_length=128)


class UserUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    password: str | None = Field(default=None, min_length=6, max_length=128)
    role: Literal["admin", "labeler", "reviewer", "user"] | None = None
    is_active: bool | None = None


class TranslateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=3000)
    target_language: Literal["en", "id", "th", "zh"] = "en"


class TranslateOut(BaseModel):
    text: str
    target_language: str
    model: str
    mock: bool = False


class TranslateBatchRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=20)
    target_language: Literal["en", "id", "th", "zh"] = "zh"


class TranslateBatchOut(BaseModel):
    translations: list[str]
    target_language: str
    model: str
    mock: bool = False
    failed: int = 0
