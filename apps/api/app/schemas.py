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
    created_at: datetime


class GenerateRequest(BaseModel):
    platform: Literal["tiktok", "shopee"] = "tiktok"
    language: Literal["en", "id"] = "en"
    variant: Literal["stable", "social", "promo"] = "stable"


class GenerationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    platform: str
    language: str
    variant: str
    content: dict[str, Any]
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


class ExportRequest(BaseModel):
    content: dict[str, Any] | None = None


class ComplianceOut(BaseModel):
    generation_id: str
    score: int
    export_allowed: bool
    counts: dict[str, int]
    checks: list[ComplianceCheck]
    rules_version: str
    checked_at: datetime


class AnnotationSave(BaseModel):
    labeler: str = Field(min_length=1, max_length=64)
    labels: dict[str, str] = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=1000)


class AnnotationSubmit(AnnotationSave):
    pass


class AnnotationReview(BaseModel):
    reviewer: str = Field(min_length=1, max_length=64)


class AnnotationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    labels: dict[str, str]
    status: str
    labeler: str
    reviewer: str | None
    notes: str | None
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
