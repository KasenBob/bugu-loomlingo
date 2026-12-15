"""上传图片规范化：保留原图，额外生成平台可用的 1:1 主图。

设计原则：
- 不裁掉商品主体；横图/竖图通过补背景变成正方形；
- 输出 1200×1200 JPEG，平台规则读取的是这份派生图；
- 原图仍按原扩展名保存，数据库记录 original_url 便于追溯。
"""
from __future__ import annotations

from io import BytesIO

from PIL import Image, ImageOps

SQUARE_SIZE = 1200
JPEG_QUALITY = 90


def _background(im: Image.Image) -> tuple[int, int, int]:
    """从四角取平均色作为补边背景；接近纯白时直接用纯白。"""
    rgb = im.convert("RGB")
    w, h = rgb.size
    points = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]
    vals = [rgb.getpixel(p) for p in points]
    avg = tuple(sum(v[i] for v in vals) // len(vals) for i in range(3))
    if all(v > 245 for v in avg):
        return (255, 255, 255)
    return avg  # type: ignore[return-value]


def normalize_square(content: bytes, size: int = SQUARE_SIZE) -> tuple[bytes, int, int]:
    """把任意上传图转成 1:1 JPEG，返回 (jpeg_bytes, width, height)。

    先按 EXIF 转正、转 RGB，再 contain 进正方形画布；不裁切商品。
    透明 PNG 会铺白底，避免黑底/透明边。
    """
    im = Image.open(BytesIO(content))
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA"):
        bg = Image.new("RGB", im.size, (255, 255, 255))
        alpha = im.getchannel("A")
        bg.paste(im.convert("RGB"), mask=alpha)
        im = bg
    else:
        im = im.convert("RGB")
    bg_color = _background(im)
    canvas = Image.new("RGB", (size, size), bg_color)
    im.thumbnail((size, size), Image.Resampling.LANCZOS)
    x = (size - im.width) // 2
    y = (size - im.height) // 2
    canvas.paste(im, (x, y))
    out = BytesIO()
    canvas.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue(), size, size
