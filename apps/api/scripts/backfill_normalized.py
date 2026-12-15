"""历史图片回填：把已存在的商品主图/套图转成 1:1 规范化图，原图保留。

用法：
  uv run python scripts/backfill_normalized.py --dry-run
  uv run python scripts/backfill_normalized.py
"""
from __future__ import annotations

import argparse
from pathlib import Path
from uuid import uuid4

from app.config import get_settings
from app.db import SessionLocal
from app.models import Product, ProductImage
from app.services.image_normalize import normalize_square

settings = get_settings()
ROOT = Path(settings.storage_dir)


def _local_path(url: str | None) -> Path | None:
    if not url or not url.startswith("/media/"):
        return None
    return ROOT / url.removeprefix("/media/")


def _make_square(url: str) -> tuple[str, int, int]:
    path = _local_path(url)
    if path is None or not path.is_file():
        raise FileNotFoundError(url)
    content = path.read_bytes()
    normalized, width, height = normalize_square(content)
    name = f"{uuid4().hex}.jpg"
    out = ROOT / "normalized" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(normalized)
    return f"/media/normalized/{name}", width, height


def main(dry_run: bool) -> None:
    db = SessionLocal()
    try:
        changed = skipped = 0
        for product in db.query(Product).all():
            url = product.image_url
            if not url or url.startswith("/media/normalized/") or product.original_image_url:
                continue
            try:
                new_url, width, height = _make_square(url)
            except Exception as exc:  # noqa: BLE001
                skipped += 1
                print(f"skip product {product.id}: {exc}")
                continue
            print(f"product {product.id}: {url} -> {new_url} ({width}x{height})")
            if not dry_run:
                product.original_image_url = url
                product.image_url = new_url
                changed += 1

        for image in db.query(ProductImage).all():
            url = image.image_url
            if not url or url.startswith("/media/normalized/") or image.original_url:
                continue
            try:
                new_url, width, height = _make_square(url)
            except Exception as exc:  # noqa: BLE001
                skipped += 1
                print(f"skip image {image.id}: {exc}")
                continue
            print(f"image {image.id}: {url} -> {new_url} ({width}x{height})")
            if not dry_run:
                image.original_url = url
                image.image_url = new_url
                image.width_px = width
                image.height_px = height
                changed += 1

        if not dry_run:
            db.commit()
        print(f"done: changed={changed}, skipped={skipped}, dry_run={dry_run}")
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    main(args.dry_run)
