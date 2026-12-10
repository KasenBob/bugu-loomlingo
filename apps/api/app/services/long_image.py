from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from app.models import Product
from app.services.detail_page import BG, W, _media_path

GAP = 10


def _load(path: Path, width: int) -> Image.Image | None:
    try:
        image = Image.open(path).convert("RGB")
        return ImageOps.contain(image, (width, 2600), Image.LANCZOS)
    except (OSError, ValueError):
        return None


def build_ordered_long_image(product: Product, images: list[Any]) -> bytes:
    loaded: list[Image.Image] = []
    for item in images:
        path = _media_path(getattr(item, "image_url", None))
        if not path:
            continue
        image = _load(path, W)
        if image:
            loaded.append(image)
    if not loaded:
        raise ValueError("没有可用于生成长图的图片")

    height = sum(image.height for image in loaded) + GAP * (len(loaded) + 1)
    canvas = Image.new("RGB", (W, height), BG)
    y = GAP
    for image in loaded:
        x = (W - image.width) // 2
        canvas.paste(image, (x, y))
        y += image.height + GAP

    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
