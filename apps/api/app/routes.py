from __future__ import annotations

from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import Product
from app.schemas import ProductCreate, ProductOut, UploadOut
from app.services.recognition import recognize

router = APIRouter(prefix="/api/v1")
settings = get_settings()

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@router.post("/uploads", response_model=UploadOut)
async def upload_image(file: UploadFile = File(...)) -> UploadOut:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="只支持 JPG / PNG / WebP")

    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="图片不能超过 10MB")

    filename = f"{uuid4().hex}{suffix}"
    directory = Path(settings.storage_dir)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / filename).write_bytes(content)
    return UploadOut(url=f"/media/{filename}", filename=filename)


@router.post("/products", response_model=ProductOut, status_code=201)
def create_product(payload: ProductCreate, db: Session = Depends(get_db)) -> Product:
    sku = payload.sku or f"PN-{datetime.now():%Y%m%d}-{uuid4().hex[:4].upper()}"
    product = Product(
        id=str(uuid4()),
        sku=sku,
        title=payload.title,
        image_url=payload.image_url,
        attributes={},
        status="draft",
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return product


@router.get("/products", response_model=list[ProductOut])
def list_products(db: Session = Depends(get_db)) -> list[Product]:
    return db.query(Product).order_by(Product.created_at.desc()).limit(50).all()


@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(product_id: str, db: Session = Depends(get_db)) -> Product:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    return product


@router.post("/products/{product_id}/recognize", response_model=ProductOut)
def recognize_product(product_id: str, db: Session = Depends(get_db)) -> Product:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    product.attributes = recognize(product.image_url)
    product.status = "recognized"
    db.commit()
    db.refresh(product)
    return product
