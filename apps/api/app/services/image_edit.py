from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image

from app.config import get_settings

SCENES: dict[str, str] = {
    "home": "明亮、干净的东南亚居家卧室，浅色床品，柔和自然光，画面简洁",
    "commute": "现代通勤公寓玄关，浅色墙面与木地板，清晨自然光，简约干净",
    "resort": "热带度假风，白墙与绿植，明亮自然光，清爽干净",
    "studio": "浅灰色无缝摄影棚背景，柔和均匀的棚拍光，电商主图",
    "festival": "温暖克制的节日氛围，暖色灯光与简洁陈设，不喧宾夺主",
}


class ImageEditError(RuntimeError):
    """Raised when the image editing provider fails."""


def _api_base() -> str:
    settings = get_settings()
    if settings.image_api_base:
        return settings.image_api_base.rstrip("/")
    # QWEN_VL_BASE_URL is the OpenAI-compatible base; the native image API lives
    # on the same host under /api/v1.
    return settings.qwen_vl_base_url.split("/compatible-mode")[0].rstrip("/")


def _prepare_image(image_bytes: bytes, max_side: int = 1024) -> bytes:
    image = Image.open(BytesIO(image_bytes)).convert("RGB")
    image.thumbnail((max_side, max_side))
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def _post_json(url: str, body: dict[str, Any], key: str) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "X-DashScope-Async": "enable",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise ImageEditError(f"生图请求失败（{exc.code}）：{detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ImageEditError(f"生图请求超时：{exc}") from exc


def _get_json(url: str, key: str) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ImageEditError(f"生图任务查询失败：{exc}") from exc


def build_prompt(scene: str, product: Any, extra: str | None = None) -> str:
    attributes = getattr(product, "attributes", None) or {}
    items = attributes.get("items") if isinstance(attributes, dict) else {}
    facts: list[str] = []
    for key in ("category", "cup", "fabric", "craft", "lace"):
        value = (items or {}).get(key, {}).get("value")
        if value:
            facts.append(str(value))
    fact_text = "，".join(facts[:5]) or "内衣"
    scene_text = SCENES.get(scene, SCENES["home"])
    instruction = (
        f"保持图中的商品主体完全不变：{fact_text} 的蕾丝、肩带、杯型、颜色、logo 都不要修改；"
        f"只把商品背后的背景替换为：{scene_text}。"
        "商品居中、完整、边缘自然，光线与场景融合，1:1 电商主图，不要添加文字、水印、其他商品或人物。"
    )
    if extra:
        instruction += f"额外要求：{extra.strip()[:200]}"
    return instruction


def generate_background(image_bytes: bytes, prompt: str) -> bytes:
    """Call Alibaba wan2.7-image to replace the background, returning PNG bytes."""
    settings = get_settings()
    if not settings.dashscope_api_key:
        raise ImageEditError("未配置 DASHSCOPE_API_KEY，无法生成背景")

    image_b64 = base64.b64encode(_prepare_image(image_bytes)).decode("ascii")
    base = _api_base()
    create = _post_json(
        f"{base}/api/v1/services/aigc/image-generation/generation",
        {
            "model": settings.image_model,
            "input": {
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"image": f"data:image/jpeg;base64,{image_b64}"},
                            {"text": prompt},
                        ],
                    }
                ]
            },
            "parameters": {"size": "1K", "n": 1, "watermark": False},
        },
        settings.dashscope_api_key,
    )
    task_id = (create.get("output") or {}).get("task_id")
    if not task_id:
        raise ImageEditError(f"生图任务创建失败：{json.dumps(create, ensure_ascii=False)[:300]}")

    deadline = time.time() + settings.image_timeout_seconds
    while time.time() < deadline:
        result = _get_json(f"{base}/api/v1/tasks/{task_id}", settings.dashscope_api_key)
        output = result.get("output") or {}
        status = output.get("task_status")
        if status == "SUCCEEDED":
            try:
                url = output["choices"][0]["message"]["content"][0]["image"]
            except (KeyError, IndexError, TypeError) as exc:
                raise ImageEditError("生图结果缺少图片地址") from exc
            with urllib.request.urlopen(url, timeout=60) as response:
                return response.read()
        if status in {"FAILED", "CANCELED"}:
            message = output.get("message") or output.get("code") or status
            raise ImageEditError(f"生图失败：{message}")
        time.sleep(2)
    raise ImageEditError("生图超时，请稍后重试")
