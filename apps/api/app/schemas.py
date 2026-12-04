from datetime import datetime
from typing import Any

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
