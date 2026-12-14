"""把多张商品图竖向拼成一张长图（按用户排好的顺序）。

【输入】product + images（ProductImage 列表，顺序即拼接顺序）。
【输出】一张 1200 宽、总高为各图高度之和加间距的 PNG 字节流。
【外部 API】无，本地 PIL 拼接。
【失败回退】单张图打不开（坏文件/格式不支持）跳过并继续；
        一张都加载不出来才抛 ValueError("没有可用于生成长图的图片")，
        由路由转成 422 中文提示。
【六步位置】第 6 步「套图与导出」的图片整理能力：卖家上传多张后
        可先拼长图检查顺序，再导出 ZIP。
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from app.models import Product
from app.services.detail_page import BG, W
from app.services.media import resolve_media_path as _media_path

# 统一间距：图与图、图与边缘都用 10px，长图看起来像一份连续详情页。
GAP = 10


# 读图并按 1200×2600 的框 contain：单张超高图先缩小，
# 防止 10 张 8K 长图拼出几万像素高度撑爆内存；
# OSError/ValueError（PIL 打不开）返回 None，由调用方跳过。
def _load(path: Path, width: int) -> Image.Image | None:
    """
    按目标宽度等比读入一张图片。

    参数：path —— 本地图片路径；width —— 目标宽度。
    返回：Image 或 None。
    回退：OSError/ValueError 返回 None，由调用方跳过该图。
    流程：第6步 长图拼接。
    """
    try:
        image = Image.open(path).convert("RGB")
        return ImageOps.contain(image, (width, 2600), Image.LANCZOS)
    except (OSError, ValueError):
        return None


# 拼接算法：先加载并过滤坏图 → 用"总高 + 间距"建画布 →
# 每张水平居中、垂直依次下移。背景用详情页同款 BG，边缘留白一致。
def build_ordered_long_image(product: Product, images: list[Any]) -> bytes:
    """
    把多张图按上传顺序竖向拼接成一张长图。

    参数：product —— 只用于命名/日志；images —— 图片行列表（读 image_url）。
    返回：PNG bytes。
    回退：坏图/非图片直接跳过（记 warning）；一张都读不出来抛 ValueError，
          由路由层转成 422 中文提示。
    流程：第6步 套图与导出（多图长图）。
    """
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
