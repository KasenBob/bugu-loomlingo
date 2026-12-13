"""AI 换背景：调用阿里云百炼 wan2.7-image，把商品抠在原地、只换背景。

【输入】原图字节 + 场景 key（home/commute/resort/studio/festival）+ 可选额外要求。
【输出】模型生成的 PNG 字节流（1:1 电商主图）。
【外部 API】DashScope 原生异步接口：
        POST {base}/api/v1/services/aigc/image-generation/generation
        创建任务 → 轮询 GET {base}/api/v1/tasks/{task_id} → 下载结果图。
        base 优先取 IMAGE_API_BASE，否则从 QWEN_VL_BASE_URL 去掉
        /compatible-mode 得到同主机的原生 API 前缀。
【失败回退】未配置 DASHSCOPE_API_KEY / 创建失败 / FAILED / 超时
        → 抛 ImageEditError（中文原因），路由层转 502；
        前端保留原图，不阻塞套图与导出主流程。
【六步位置】第 6 步「套图与导出」的可选增强：没有拍摄场景时补一张
        场景图，失败也不影响其余五张套图。
"""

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

# 五个场景的中文描述直接进提示词：东南亚居家、通勤玄关、热带度假、
# 纯色影棚、节日氛围。描述里强调"明亮/简洁/不喧宾夺主"，
# 是为了防止模型把背景做得比商品还抢眼。
SCENES: dict[str, str] = {
    "home": "明亮、干净的东南亚居家卧室，浅色床品，柔和自然光，画面简洁",
    "commute": "现代通勤公寓玄关，浅色墙面与木地板，清晨自然光，简约干净",
    "resort": "热带度假风，白墙与绿植，明亮自然光，清爽干净",
    "studio": "浅灰色无缝摄影棚背景，柔和均匀的棚拍光，电商主图",
    "festival": "温暖克制的节日氛围，暖色灯光与简洁陈设，不喧宾夺主",
}


# 生图专用异常：路由层据此返回 502 + 中文提示，
# 与合规/识别的错误区分开，前端可以只提示"换背景失败"。
class ImageEditError(RuntimeError):
    """AI 换背景服务失败时抛出；路由层转为 502/400，前端只提示“换背景失败”。"""


# 地址推导：IMAGE_API_BASE 显式配置优先；否则从 OpenAI 兼容地址
# （.../compatible-mode/v1）剥出主机，再拼原生 /api/v1——
# 同一个百炼 Key 同时服务识别与生图，少一个配置项。
def _api_base() -> str:
    """
    取百炼（DashScope）API 根地址，去掉只给 OpenAI 兼容层用的后缀。

    参数：无（读 settings.dashscope_base_url）。
    返回：str，如 https://dashscope.aliyuncs.com。
    回退：不抛异常，配置缺省时有默认值。
    流程：第6步 AI 换背景。
    """
    settings = get_settings()
    if settings.image_api_base:
        return settings.image_api_base.rstrip("/")
    # QWEN_VL_BASE_URL is the OpenAI-compatible base; the native image API lives
    # on the same host under /api/v1.
    return settings.qwen_vl_base_url.split("/compatible-mode")[0].rstrip("/")


# 上传前预处理：长边缩到 1024、JPEG 质量 90。
# 太大浪费带宽和等待时间，太小蕾丝纹理糊掉，1024 是折中。
def _prepare_image(image_bytes: bytes, max_side: int = 1024) -> bytes:
    """
    给输入图做尺寸预处理：限制最长边并转 JPEG 字节。

    参数：image_bytes —— 原始图片字节；max_side —— 最长边上限。
    返回：bytes，压缩后的图。
    回退：解码失败抛 ValueError，由路由层转 422；正常路径不吞异常。
    流程：第6步 AI 换背景（请求体不能太大）。
    """
    image = Image.open(BytesIO(image_bytes)).convert("RGB")
    image.thumbnail((max_side, max_side))
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


# 创建任务请求：X-DashScope-Async: enable 告诉百炼这是异步任务，
# 立即返回 task_id 而不是等图；60 秒超时；HTTPError 截 500 字原文，
# 便于区分"Key 错/模型名错/参数错"；网络错误转中文提示。
def _post_json(url: str, body: dict[str, Any], key: str) -> dict[str, Any]:
    """
    带鉴权 POST JSON 到百炼接口，并校验业务错误码。

    参数：url —— 完整地址；body —— 请求体；key —— DASHSCOPE_API_KEY。
    返回：dict，响应 JSON。
    回退：非 200 或响应带 code/message 抛 ImageEditError（带上游原文）。
    流程：第6步 AI 换背景（创建异步任务）。
    """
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


# 查询任务状态：30 秒超时（轮询请求本身很轻），失败也转中文。
def _get_json(url: str, key: str) -> dict[str, Any]:
    """
    带鉴权 GET 百炼接口（轮询任务状态用）。

    参数：url —— 完整地址；key —— API Key。
    返回：dict，响应 JSON。
    回退：网络错误/非 200 抛 ImageEditError，由 generate_background 统一收口。
    流程：第6步 AI 换背景（轮询任务）。
    """
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ImageEditError(f"生图任务查询失败：{exc}") from exc


# 提示词的核心是"只换背景、不换商品"：列出 category/cup/fabric/craft/lace
# 五个属性，明确蕾丝、肩带、杯型、颜色、logo 都不能变；
# 再约束构图（居中、完整、1:1）和禁止项（文字/水印/其他商品/人物）。
# 没有这些约束，模型很容易顺手"美化"商品，导致图和实物不一致。
def build_prompt(scene: str, product: Any, extra: str | None = None) -> str:
    """
    拼"只换背景、不动商品"的生图提示词。

    参数：scene —— 场景 key（SCENES 里的影棚/咖啡店等）；product —— 商品事实；
          extra —— 运营补充描述（可空）。
    返回：str，中文提示词：保留商品主体与卖点文字，替换背景与光线。
    回退：纯字符串拼装，未知场景回落到"简洁影棚"。
    流程：第6步 AI 换背景。
    """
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


# 异步任务三步：创建 → 2 秒轮询 → 下载图片。
# 循环上界用 settings.image_timeout_seconds，避免无限等待；
# SUCCEEDED 时取 choices[0].message.content[0].image 并下载；
# FAILED/CANCELED 立即报错（不重试，换背景失败通常重试也没用）；
# 超时给"请稍后重试"而不是堆栈，前端可直接展示。
def generate_background(image_bytes: bytes, prompt: str) -> bytes:
    """
    调用万相（wan2.7-image）异步生图，把商品背景换成提示词描述的场景。

    参数：image_bytes —— 商品图；prompt —— build_prompt 的结果。
    返回：bytes，生成图（下载后的 PNG/JPEG 原始字节）。
    回退：创建失败/轮询超时（image_timeout_seconds）/任务 FAILED 都抛 ImageEditError，
          由路由层转 502，前端提示"可换一张图或稍后重试"，不影响其他五张套图。
    流程：第6步 AI 换背景（可选增强，不阻塞导出）。
    """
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
