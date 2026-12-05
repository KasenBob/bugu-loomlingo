from __future__ import annotations

from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import Generation, Product
from app.schemas import (
    ComplianceOut,
    ExportRequest,
    GenerateRequest,
    GenerationOut,
    ProductCreate,
    ProductOut,
    UploadOut,
)
from app.services.compliance import check_listing
from app.eval.service import get_eval_summary
from app.services.content import build_listing
from app.services.export import build_export
from app.services.recognition import recognize
from app.services.retrieval import retrieve_for_product, search_knowledge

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


@router.post(
    "/products/{product_id}/generate",
    response_model=GenerationOut,
    status_code=201,
)
def generate_listing(
    product_id: str,
    payload: GenerateRequest,
    db: Session = Depends(get_db),
) -> Generation:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    attributes = product.attributes or {}
    if not isinstance(attributes, dict) or "items" not in attributes:
        raise HTTPException(status_code=409, detail="请先完成识别，再生成内容")

    sources, rag = retrieve_for_product(product, db=db)
    content = build_listing(
        product,
        payload.platform,
        payload.language,
        payload.variant,
        sources=sources or None,
        rag=rag,
    )
    generation = Generation(
        id=str(uuid4()),
        product_id=product.id,
        platform=payload.platform,
        language=payload.language,
        variant=payload.variant,
        content=content,
        compliance_score=content["scores"]["comp"],
        cost_cny=0.42,
        latency_ms=1840,
    )
    db.add(generation)
    db.commit()
    db.refresh(generation)
    return generation


@router.get("/products/{product_id}/generations", response_model=list[GenerationOut])
def list_generations(
    product_id: str,
    db: Session = Depends(get_db),
) -> list[Generation]:
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    return (
        db.query(Generation)
        .filter(Generation.product_id == product_id)
        .order_by(Generation.created_at.desc())
        .limit(20)
        .all()
    )


@router.post("/generations/{generation_id}/compliance", response_model=ComplianceOut)
def check_generation(
    generation_id: str,
    db: Session = Depends(get_db),
) -> dict:
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")

    result = check_listing(generation)
    generation.compliance_score = result["score"]
    db.commit()
    db.refresh(generation)
    return result


@router.post("/generations/{generation_id}/export")
def export_generation(
    generation_id: str,
    payload: ExportRequest | None = None,
    db: Session = Depends(get_db),
) -> Response:
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    product = generation.product
    content = payload.content if payload and payload.content else generation.content
    snapshot = Generation(
        id=generation.id,
        product_id=generation.product_id,
        platform=generation.platform,
        language=generation.language,
        variant=generation.variant,
        content=content,
        compliance_score=generation.compliance_score,
        cost_cny=generation.cost_cny,
        latency_ms=generation.latency_ms,
        created_at=generation.created_at,
    )
    data, filename = build_export(snapshot, product)
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Files": "listing,size_chart,compliance,attributes,images,manifest",
        },
    )


@router.get("/eval/summary")
def eval_summary() -> dict:
    return get_eval_summary()


@router.get("/knowledge/search")
def knowledge_search(q: str, limit: int = 4, db: Session = Depends(get_db)) -> dict:
    results = search_knowledge(q, limit=limit, db=db)
    return {"query": q, "count": len(results), "results": results}
