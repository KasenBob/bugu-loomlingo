"""多图编辑：把真实平铺商品图“穿”到 AI 模特底图上。

和 services/image_edit.py 的区别：
- image_edit 是“生成一张模特图”，商品由模型重新画；
- 本模块是“商品图 + 模特底图”两图编辑，商品作为参考图输入，
  更接近保真，但仍不是像素级合成，必须人工复核。

当前只作为第 6 步女裤/男裤的实验辅图入口，不替代真实主图。
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path

from PIL import Image

from app.config import get_settings


class ModelEditError(RuntimeError):
    """多图编辑失败，消息可直接展示给前端。"""


def _key() -> str:
    key = get_settings().dashscope_api_key
    if not key:
        raise ModelEditError("未配置 DASHSCOPE_API_KEY，无法调用多图编辑")
    return key


def _api_base() -> str:
    settings = get_settings()
    return (settings.image_api_base or settings.qwen_vl_base_url.split("/compatible-mode")[0]).rstrip("/")


def _image_data_url(data: bytes) -> str:
    """压缩到适合上传的 JPEG，再转 data URL。"""
    try:
        image = Image.open(BytesIO(data)).convert("RGB")
    except Exception as exc:  # noqa: BLE001
        raise ModelEditError("商品图/底图不是有效图片") from exc
    image.thumbnail((900, 1200))
    buffer = BytesIO()
    image.save(buffer, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def _download(url: str) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            return response.read()
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ModelEditError("多图编辑结果下载失败") from exc


def edit_model_image(
    source_image: bytes,
    base_image: bytes,
    garment_type: str,
    extra_prompt: str | None = None,
) -> bytes:
    """两图编辑：source 商品图 + base 模特底图，返回 768×1024 PNG。

    参数:
        source_image: 真实平铺商品图字节；
        base_image: 已生成的 AI 下半身模特底图字节；
        garment_type: women_panty / men_panty / bra；
        extra_prompt: 可选补充要求。
    返回:
        PNG 字节（3:4，768×1024）。
    异常:
        ModelEditError，由路由转 502；不在这里写库。
    """
    if garment_type in {"women_panty", "men_panty"}:
        garment = "内裤"
        structure = "腰头高度、侧片/蕾丝花纹、裆部结构、裤腿开口和颜色"
    else:
        garment = "文胸"
        structure = "杯型、肩带、蕾丝/花边、下围和颜色"

    prompt = (
        f"图1是真实的{garment}平铺商品图，图2是AI模特底图。"
        f"请把图1的{garment}准确穿到图2模特身上，严格保留{structure}，"
        "不要改变商品版型、不要新增图案、不要改变颜色。"
        "保持图2模特的姿势、肤色、光影和背景，画面为3:4竖图。"
    )
    if extra_prompt:
        prompt += f"补充要求：{extra_prompt}"

    body = {
        "model": get_settings().image_model_pro or "wan2.7-image-pro",
        "input": {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"image": _image_data_url(source_image)},
                        {"image": _image_data_url(base_image)},
                        {"text": prompt},
                    ],
                }
            ]
        },
        "parameters": {"n": 1, "size": "768*1024", "watermark": False},
    }
    url = f"{_api_base()}/api/v1/services/aigc/multimodal-generation/generation"
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {_key()}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise ModelEditError(f"多图编辑失败（{exc.code}）：{detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ModelEditError("多图编辑请求超时") from exc

    try:
        content = payload["output"]["choices"][0]["message"]["content"]
        image_url = next(item["image"] for item in content if item.get("image"))
    except (KeyError, IndexError, TypeError, StopIteration) as exc:
        raise ModelEditError("多图编辑未返回图片") from exc

    data = _download(image_url)
    # 统一转成 768×1024 的 PNG，避免不同上游返回 webp/jpg。
    image = Image.open(BytesIO(data)).convert("RGB")
    image = image.resize((768, 1024), Image.LANCZOS)
    out = BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def find_base_model_image(images: list) -> bytes | None:
    """从 product.images 中取一张已有的 AI 正面模特底图字节。

    只接受 kind=model/source=ai 且文件名含 front 的图；没有就返回 None，
    由路由决定是否先现场生成一张正面底图。
    """
    for item in images:
        if (
            getattr(item, "kind", None) == "model"
            and getattr(item, "source", None) == "ai"
            and "front" in (getattr(item, "filename", "") or "")
        ):
            path = Path(get_settings().storage_dir) / "models" / item.product_id / Path(item.image_url).name
            if path.is_file():
                return path.read_bytes()
    return None
