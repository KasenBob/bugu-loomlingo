"""Recognition service.

`VISION_MODE=mock` keeps the vertical slice runnable without credentials.
`VISION_MODE=qwen` calls DashScope's OpenAI-compatible Qwen-VL endpoint and
falls back to the deterministic mock if the call fails.
"""

from __future__ import annotations

import base64
import copy
import io
import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from app.config import get_settings
from app.services.annotation import ANNOTATION_FIELDS, FIELD_KEYS

logger = logging.getLogger(__name__)

MOCK_ITEMS: dict[str, dict[str, Any]] = {
    "category": {"value": "文胸", "confidence": 0.98, "evidence": "杯型轮廓"},
    "cup": {"value": "3/4 杯", "confidence": 0.95, "evidence": "杯面覆盖范围"},
    "strap": {"value": "可拆卸", "confidence": 0.74, "evidence": "肩带扣"},
    "lace": {"value": "无痕冰丝", "confidence": 0.86, "evidence": "面料光泽"},
    "fabric": {"value": "锦纶 82% / 氨纶 18%", "confidence": 0.89, "evidence": "洗标/工艺单"},
    "craft": {"value": "果冻条 / 无钢圈 / 无感标签", "confidence": 0.94, "evidence": "工艺结构"},
    "style": {"value": "通勤 / 无痕", "confidence": 0.91, "evidence": "整体版型"},
    "selling_points": {"value": ["聚拢", "不勒", "透气", "无痕"], "confidence": 0.90, "evidence": "结构化卖点"},
}

FIELD_OPTIONS: dict[str, list[str]] = {
    field["key"]: list(field["options"]) for field in ANNOTATION_FIELDS
}

SYSTEM_PROMPT = """你是普宁内衣工厂的视觉质检与商品信息抽取助手。
只根据图片中可见的内容判断，不要脑补图片里没有的信息。
严格输出一个 JSON 对象，不要 markdown 代码块，不要解释。"""


class RecognitionError(RuntimeError):
    """Raised when the vision model call or its JSON output cannot be used."""


def _build_prompt() -> str:
    field_lines = "\n".join(
        f'- "{key}": 可选值 {"/".join(FIELD_OPTIONS[key])}'
        for key in FIELD_KEYS
    )
    return f"""请从这张内衣平铺图/商品图中抽取 8 个属性，输出 JSON。

字段与可选值：
{field_lines}

输出格式（每个字段都必须有 value / confidence / evidence）：
{{
  "category": {{"value": "文胸", "confidence": 0.95, "evidence": "杯型轮廓"}},
  "cup": {{"value": "3/4 杯", "confidence": 0.9, "evidence": "杯面覆盖范围"}},
  "strap": {{"value": "可拆卸", "confidence": 0.7, "evidence": "肩带扣"}},
  "lace": {{"value": "无痕冰丝", "confidence": 0.85, "evidence": "面料光泽"}},
  "fabric": {{"value": "锦纶/氨纶", "confidence": 0.8, "evidence": "洗标/纹理"}},
  "craft": {{"value": "果冻条", "confidence": 0.8, "evidence": "工艺结构"}},
  "style": {{"value": "通勤", "confidence": 0.8, "evidence": "整体版型"}},
  "selling_points": {{"value": ["聚拢", "不勒"], "confidence": 0.8, "evidence": "结构化卖点"}}
}}

规则：
1. value 必须从对应字段的可选值里选；拿不准就选“其他”，不要猜。
2. confidence 是 0–1 的小数；看不清就给 0.5–0.6。
3. evidence 用 6–12 个字说明图中依据，必须来自图片本身。
4. selling_points.value 是数组，选 1–4 个，每个都要有可见结构支撑。
5. 杯型只描述覆盖范围：1/2 杯、3/4 杯、全罩杯；“无钢圈”属于 craft，不要填进 cup。
6. 肩带只有看到可拆挂钩/暗扣才填“可拆卸”；只有调节滑扣、没有拆卸结构时填“固定”。
7. 面料只根据洗标或明确可见的成分文字；平铺图看不出纤维名称/比例时填“其他”，不要猜“锦纶/氨纶”。
8. 花边按表面材质选：蕾丝、网纱、无痕冰丝、光面；不要把颜色、光泽或背景文字当依据。
9. 只有图片能看到聚拢/托高结构或上身效果时才写“聚拢”；平铺图看不出时不要写。
10. 只输出 JSON。"""


def _image_to_data_url(image_url: str | None) -> str:
    if not image_url:
        raise RecognitionError("样衣没有图片")

    if image_url.startswith(("http://", "https://")):
        response = httpx.get(image_url, timeout=30)
        response.raise_for_status()
        raw = response.content
    else:
        settings = get_settings()
        filename = Path(image_url).name
        path = Path(settings.storage_dir) / filename
        if not path.exists():
            raise RecognitionError(f"图片不存在：{path}")
        raw = path.read_bytes()

    image = Image.open(io.BytesIO(raw))
    if image.mode in ("RGBA", "LA"):
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image, mask=image.split()[-1])
        image = background
    else:
        image = image.convert("RGB")

    image.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=86, optimize=True)
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def _extract_message_content(body: dict[str, Any]) -> str:
    choices = body.get("choices") or []
    if not choices:
        raise RecognitionError("模型没有返回 choices")
    content = choices[0].get("message", {}).get("content", "")
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part)
            for part in content
        )
    if not isinstance(content, str) or not content.strip():
        raise RecognitionError("模型返回内容为空")
    return content


def _parse_json(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text.removeprefix("json")
        text = text.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise RecognitionError("模型输出里找不到 JSON 对象")
    try:
        payload = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise RecognitionError(f"模型 JSON 解析失败：{exc}") from exc
    if not isinstance(payload, dict):
        raise RecognitionError("模型输出不是 JSON 对象")
    return payload


def _normalize_items(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    source = payload.get("items") or payload.get("attributes") or payload
    if not isinstance(source, dict):
        raise RecognitionError("模型输出缺少属性对象")

    items: dict[str, dict[str, Any]] = {}
    for key in FIELD_KEYS:
        raw = source.get(key)
        if isinstance(raw, str):
            raw = {"value": raw}
        if not isinstance(raw, dict):
            raw = {}

        value = raw.get("value")
        options = FIELD_OPTIONS[key]
        if key == "selling_points":
            if isinstance(value, str):
                value = [part.strip() for part in value.replace("，", ",").split(",")]
            if not isinstance(value, list):
                value = []
            value = [str(item).strip() for item in value if str(item).strip()]
            value = [item for item in value if item in options][:4] or ["舒适"]
        else:
            value = str(value).strip() if value is not None else ""
            if value not in options:
                value = "其他"

        try:
            confidence = float(raw.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        confidence = max(0.0, min(1.0, confidence))

        evidence = raw.get("evidence", "")
        if not isinstance(evidence, str) or not evidence.strip():
            evidence = "图片可见特征"

        items[key] = {
            "value": value,
            "confidence": round(confidence, 4),
            "evidence": evidence.strip()[:80],
        }

    return items


def _result(
    *,
    image_url: str | None,
    items: dict[str, dict[str, Any]],
    model: str,
    mock: bool,
    latency_ms: int,
    usage: dict[str, Any] | None = None,
    overall_confidence: float | None = None,
) -> dict[str, Any]:
    overall = overall_confidence
    if overall is None:
        overall = sum(item["confidence"] for item in items.values()) / len(items)
    return {
        "items": items,
        "overall_confidence": round(overall, 4),
        "model": model,
        "mock": mock,
        "image_url": image_url,
        "latency_ms": latency_ms,
        "usage": usage or {},
    }


def _mock_result(image_url: str | None) -> dict[str, Any]:
    return _result(
        image_url=image_url,
        items=copy.deepcopy(MOCK_ITEMS),
        model="mock-v0",
        mock=True,
        latency_ms=1200,
        overall_confidence=0.932,
    )


def recognize_with_qwen(image_url: str | None) -> dict[str, Any]:
    settings = get_settings()
    if not settings.dashscope_api_key.strip():
        raise RecognitionError("DASHSCOPE_API_KEY 未配置")

    data_url = _image_to_data_url(image_url)
    url = settings.qwen_vl_base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.dashscope_api_key}",
        "Content-Type": "application/json",
    }
    body = {
        "model": settings.qwen_vl_model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_url}},
                    {"type": "text", "text": _build_prompt()},
                ],
            },
        ],
        "temperature": 0.1,
    }
    # Qwen3 系列默认带 thinking，会把 3 秒的识别拖到 30–40 秒；
    # 识别是结构化抽取，不需要长推理，显式关闭。
    if settings.qwen_vl_model.lower().startswith("qwen3"):
        body["enable_thinking"] = False

    started = time.perf_counter()
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            response = httpx.post(
                url,
                headers=headers,
                json=body,
                timeout=settings.vision_timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            content = _extract_message_content(payload)
            items = _normalize_items(_parse_json(content))
            return _result(
                image_url=image_url,
                items=items,
                model=settings.qwen_vl_model,
                mock=False,
                latency_ms=int((time.perf_counter() - started) * 1000),
                usage=payload.get("usage") or {},
            )
        except Exception as exc:  # noqa: BLE001 - retry once, then fall back
            last_error = exc
            logger.warning("Qwen-VL attempt %s failed: %s", attempt + 1, exc)
            if attempt == 0:
                body["messages"][1]["content"][1]["text"] = (
                    _build_prompt() + "\n\n上一次输出不是合法 JSON。只输出 JSON 对象。"
                )

    raise RecognitionError(f"Qwen-VL 调用失败：{last_error}") from last_error


def recognize(image_url: str | None) -> dict[str, Any]:
    settings = get_settings()
    if settings.vision_mode.strip().lower() == "qwen":
        try:
            return recognize_with_qwen(image_url)
        except Exception as exc:  # noqa: BLE001 - demo must keep running
            logger.warning("Qwen-VL failed, falling back to mock: %s", exc)
            result = _mock_result(image_url)
            result["fallback_reason"] = str(exc)[:300]
            return result
    return _mock_result(image_url)
