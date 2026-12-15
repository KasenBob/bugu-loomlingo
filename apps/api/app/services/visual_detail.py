"""正面装饰 vs 背面内衬识别：给“AI 模特图”补上商品细节的保真约束。

【输入】商品主图的地址：http(s) 链接、本地绝对/相对路径，或 storage_dir 下的文件名。
【输出】一个 JSON 形状的 dict：
        {"front_details": [{type, description, location}],
         "back_only_details": [...],
         "has_front_decoration": bool, "has_front_logo": bool,
         "confidence": float, "evidence": str,
         "model": str, "latency_ms": int, "usage": {...}, "fallback": bool}。
        以及把结果拼进生成提示词的 build_model_detail_prompt()。
【外部 API】阿里云百炼 OpenAI 兼容接口（QWEN_VL_BASE_URL + /chat/completions，
        Bearer DASHSCOPE_API_KEY），默认 qwen3-vl-plus / qwen3.7-plus。
        qwen3-* 必须显式 enable_thinking=False，否则先“想”半分钟才吐 JSON。
【失败回退】没配 Key、网络/接口异常、两次 JSON 都解析失败 → analyze_details 抛
        VisualDetailError；build_model_detail_prompt 捕获后**不阻断生成**，
        改成“不做正/背面强约束，提示人工复核”，生图照常进行。
【六步位置】第 6 步「套图与导出」的 AI 模特图之前置步骤：先看清“正面该有什么、
        不该有什么”，再把结论拼进 image_edit.build_model_prompt 的场景描述里。

为什么需要这一层：
    74d 那件黑色背心，领口内侧有一排白色点状内衬——它在背面，正面本来就不该出现。
    如果直接把“保留商品所有细节”写进生图提示词，模型会把这排白点画到胸前，
    造成“商品被改款”；反过来，如果一律禁止点状装饰，又会把正面真有烫钻/印花的款
    做丢。所以必须先识别“哪些细节在正面、哪些只在背面”，再分流成两类约束。
"""

from __future__ import annotations

import base64
import io
import json
import logging
import time
from typing import Any

import httpx
from PIL import Image

from app.config import get_settings
from app.services.media import is_remote_image_allowed, resolve_media_path

logger = logging.getLogger(__name__)

# 细节类型枚举：既是模型可填的白名单，也是提示词里“保留/禁止”话术的映射键。
# 只收这五类，是因为它们才是“生成时容易被重绘/丢失”的装饰；
# 版型、杯型、面料这些结构属于 recognition.py 的 8 个属性，不在这里重复。
DETAIL_TYPES: dict[str, str] = {
    "rhinestone": "点状/烫钻装饰",
    "print": "印花图案",
    "embroidery": "刺绣",
    "lace": "蕾丝",
    "logo": "品牌标识",
}

# 会触发“正面装饰必须原样保留”开关的类型。
# logo 单独拆出去：它是品牌资产，不论是否算“装饰”都必须保留（见 build_detail_policy），
# 这样 74d 这种“正面只有 logo、白点其实在背面”的款不会被误判成“正面有装饰图案”。
DECORATION_TYPES: tuple[str, ...] = ("rhinestone", "print", "embroidery", "lace")

# 系统提示只定角色和输出纪律；判定规则放用户提示，方便以后按误判案例迭代。
SYSTEM_PROMPT = """你是内衣工厂的视觉质检助手，负责区分商品图上的“正面装饰”和“背面内衬”。
只根据图片中真正看得见的内容判断，不要脑补，不要推测看不见的背面结构。
严格输出一个 JSON 对象，不要 markdown 代码块，不要解释。"""


# 独立异常：让调用方能把“模型/网络失败”（可回退、不能阻断生图）和
# 代码 bug（应当暴露）分开处理。
class VisualDetailError(RuntimeError):
    """视觉细节识别失败（未配 Key / 网络异常 / JSON 不可用）时抛出。"""


# 判定规则逐条对应一个真实误判：
# 1) 把“透过领口看到的里层”当正面 → 74d 白点被画到胸前；
# 2) 把“logo”当装饰 → 触发“保留图案数量”约束，模型反而去重绘 logo；
# 3) 拿不准时猜正面 → 生成时凭空多出装饰，比少画更伤商品信任。
def _build_prompt() -> str:
    """
    拼“正面装饰 vs 背面内衬”的识别提示词。

    参数：无（规则与输出格式都写死在本模块，便于评审时对照修改）。
    返回：str，中文提示词 + JSON 输出模板。
    回退：纯字符串拼装，不抛异常。
    流程：第 6 步 AI 模特图之前置（细节识别）。
    """
    types = "/".join(DETAIL_TYPES)
    return f"""只看这张商品图，判断哪些装饰属于正面（前片可见），哪些只属于背面/内衬（正面不应出现）。

定义：
1. 正面细节：前片上能直接看到的装饰，位置包括杯面、鸡心、侧比前段、肩带正面、下摆前片。
2. 背面内衬：只在后片、里层，或必须透过领口/袖口开口才看到的装饰。例如运动背心领口内侧
   贴着后片的一排白色点状物，属于背面内衬，不是正面装饰。
3. 拿不准时归到 back_only_details：宁可正面不生成，也不要凭空添加；并在 evidence 说明原因。

输出 JSON（不要 markdown）：
{{
  "front_details": [{{"type": "lace", "description": "杯面花卉蕾丝", "location": "两个杯面"}}],
  "back_only_details": [{{"type": "rhinestone", "description": "白色点状内衬", "location": "领口内侧后片"}}],
  "has_front_decoration": false,
  "confidence": 0.8,
  "evidence": "白点只在领口开口内侧，前片无同款装饰"
}}

规则：
1. type 只能是 {types} 之一。
2. description 写 6–20 字的图案/工艺特征（颜色、形状、数量感），不要写“很好看”这类评价。
3. location 写清位置：杯面/鸡心/侧比/肩带/下摆/领口内侧/后片。
4. has_front_decoration 只统计点状、印花、刺绣、蕾丝这四类；logo 只放进 front_details（type=logo），
   不参与该布尔值。
5. 前后片都可能有同款装饰时，正面那部分必须进 front_details，不要因为“背面也有”就整条丢掉。
6. confidence 是 0–1 小数；只有正面看得清给 0.7 以上，靠推理判断给 0.5–0.6。
7. evidence 用 12–30 字说明判断依据，必须来自图片本身。
8. 只输出 JSON。"""


# 图片转 data URL：http 直接下载（30s 超时），本地路径统一走
# media.resolve_media_path——/media/normalized/<uuid>.jpg 与 assets/ 相对路径都能解析。
# 透明 PNG 铺白底再转 JPEG：否则透明通道会变黑，模型会把黑边当深色装饰。
def _image_to_data_url(image_url: str | None) -> str:
    """
    把图片地址转成 base64 data URL，并压缩到模型友好的尺寸。

    参数：image_url —— http(s) 链接、本地路径或 storage_dir 文件名。
    返回：str，"data:image/jpeg;base64,..."。
    回退：地址为空、文件不存在、下载/解码失败都抛 VisualDetailError（中文原因）；
          图片先缩到最长边 1280、JPEG q86，控制请求体大小。
    流程：第 6 步 AI 模特图之前置（细节识别）。
    """
    if not image_url:
        raise VisualDetailError("商品没有图片，无法识别正面/背面细节")

    if image_url.startswith(("http://", "https://")):
        if not is_remote_image_allowed(image_url):
            raise VisualDetailError(
                "远程图片地址未授权：请先上传到本站；如需放行请在 ALLOWED_IMAGE_HOSTS 配置白名单"
            )
        try:
            response = httpx.get(image_url, timeout=30)
            response.raise_for_status()
            raw = response.content
        except Exception as exc:  # 统一转成可回退的中文错误
            raise VisualDetailError(f"图片下载失败：{exc}") from exc
    else:
        candidate = resolve_media_path(image_url)
        if candidate is None:
            raise VisualDetailError(f"图片不存在：{image_url}")
        raw = candidate.read_bytes()

    try:
        image = Image.open(io.BytesIO(raw))
    except Exception as exc:  # 解码失败同样属于可回退错误
        raise VisualDetailError(f"图片解码失败：{exc}") from exc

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


# 兼容两种 content：字符串，或 qwen-vl 的 [{type:text, text:...}] 分段列表。
def _extract_message_content(body: dict[str, Any]) -> str:
    """
    从 Qwen 响应中取出正文文本。

    参数：body —— chat/completions 响应 JSON。
    返回：str，模型正文。
    回退：没有 choices 或正文为空抛 VisualDetailError（由调用方重试/回退）。
    流程：第 6 步 AI 模特图之前置（细节识别）。
    """
    choices = body.get("choices") or []
    if not choices:
        raise VisualDetailError("模型没有返回 choices")
    content = choices[0].get("message", {}).get("content", "")
    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part)
            for part in content
        )
    if not isinstance(content, str) or not content.strip():
        raise VisualDetailError("模型返回内容为空")
    return content


# 模型经常裹 ```json 围栏或加一句“结果如下”；解析层要比提示词更宽容：
# 先剥围栏，再截第一个 { 到最后一个 }，能解析就解析，不行才抛错重试。
def _parse_json(content: str) -> dict[str, Any]:
    """
    从模型回复里解析 JSON 对象（剥围栏 + 截首尾大括号）。

    参数：content —— 模型正文。
    返回：dict。
    回退：找不到大括号或解析失败抛 VisualDetailError，交给重试逻辑再试一次。
    流程：第 6 步 AI 模特图之前置（细节识别）。
    """
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise VisualDetailError("模型输出里找不到 JSON 对象")
    try:
        payload = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise VisualDetailError(f"模型 JSON 解析失败：{exc}") from exc
    if not isinstance(payload, dict):
        raise VisualDetailError("模型输出不是 JSON 对象")
    return payload


# 归一化的四件事，都是为了“脏输出也能安全进提示词”：
# - type 不在白名单 → 归 other 并丢弃（宁可少一条约束，也不让乱码进 prompt）；
# - description/location 截断，避免长文本把提示词撑爆；
# - has_front_decoration **由我们重算**，不信模型自报（模型常把 logo 算成装饰）；
# - confidence 缺失按 0.5 并夹到 0–1。
def _normalize_detail(raw: Any) -> dict[str, str] | None:
    """
    把单条细节归一成 {type, description, location}；类型非法返回 None。

    参数：raw —— 模型给出的一条细节（可能是字符串或 dict）。
    返回：dict 或 None（类型不在白名单时丢弃）。
    回退：不抛异常，字段缺失用兜底文案。
    流程：第 6 步 AI 模特图之前置（细节识别）。
    """
    if isinstance(raw, str):
        raw = {"type": "rhinestone", "description": raw}
    if not isinstance(raw, dict):
        return None
    detail_type = str(raw.get("type", "")).strip().lower()
    if detail_type not in DETAIL_TYPES:
        return None
    description = str(raw.get("description") or "").strip()[:80] or DETAIL_TYPES[detail_type]
    location = str(raw.get("location") or "").strip()[:40] or "位置未说明"
    return {"type": detail_type, "description": description, "location": location}


def _normalize(payload: dict[str, Any]) -> dict[str, Any]:
    """
    把模型 JSON 归一成固定结构，并重算 has_front_decoration / has_front_logo。

    参数：payload —— 模型输出的 JSON 对象。
    返回：dict：front_details、back_only_details、两个布尔、confidence、evidence。
    回退：列表缺失按空处理；confidence 夹到 0–1；evidence 截 120 字。
    流程：第 6 步 AI 模特图之前置（细节识别）。
    """
    front_raw = payload.get("front_details") or []
    back_raw = payload.get("back_only_details") or []
    front = [item for item in (_normalize_detail(x) for x in front_raw) if item]
    back = [item for item in (_normalize_detail(x) for x in back_raw) if item]

    # 同一细节不能同时算正面和背面：正面列表优先（用户已看过正面图）。
    front_keys = {(item["type"], item["description"]) for item in front}
    back = [item for item in back if (item["type"], item["description"]) not in front_keys]

    try:
        confidence = float(payload.get("confidence", 0.5))
    except (TypeError, ValueError):
        confidence = 0.5

    evidence = payload.get("evidence")
    if not isinstance(evidence, str) or not evidence.strip():
        evidence = "模型未给出依据"

    return {
        "front_details": front,
        "back_only_details": back,
        "has_front_decoration": any(item["type"] in DECORATION_TYPES for item in front),
        "has_front_logo": any(item["type"] == "logo" for item in front),
        "confidence": round(max(0.0, min(1.0, confidence)), 4),
        "evidence": evidence.strip()[:120],
    }


# 回退结果与成功结果同形（只是 fallback=True、置信度 0），
# 这样 build_model_detail_prompt 不需要写两套分支，前端也只需读一个字段。
def _fallback_result(reason: str, *, model: str = "none", latency_ms: int = 0) -> dict[str, Any]:
    """
    构造“识别失败”的回退结果（同结构，fallback=True）。

    参数：reason —— 中文失败原因；model —— 尝试过的模型名；latency_ms —— 耗时。
    返回：dict，front/back 列表为空、置信度 0。
    回退：纯常量构造，不抛异常。
    流程：第 6 步 AI 模特图之前置（用于不阻断生成的降级）。
    """
    return {
        "front_details": [],
        "back_only_details": [],
        "has_front_decoration": False,
        "has_front_logo": False,
        "confidence": 0.0,
        "evidence": reason[:120],
        "model": model,
        "latency_ms": latency_ms,
        "usage": {},
        "fallback": True,
        "fallback_reason": reason,
    }


# 真正的模型调用：temperature=0 让判断尽量稳定；
# 两次尝试之间追加“上一次不是合法 JSON”，比原样重试更容易纠偏。
def analyze_details(
    image_url: str | None,
    *,
    model: str | None = None,
    timeout: int | None = None,
) -> dict[str, Any]:
    """
    调用 Qwen-VL 分析商品图，区分正面装饰与背面内衬。

    参数：
        image_url —— 商品图地址（http/本地路径/storage 文件名）；
        model —— 可选覆盖模型名（默认取 settings.qwen_vl_model）；
        timeout —— 可选覆盖超时秒数（默认 settings.vision_timeout_seconds）。
    返回：
        dict：front_details、back_only_details、has_front_decoration、has_front_logo、
              confidence、evidence、model、latency_ms、usage、fallback。
    回退：
        未配 DASHSCOPE_API_KEY、网络/接口异常、两次 JSON 都解析失败 →
        抛 VisualDetailError（**本函数不吞错**，由 build_model_detail_prompt 决定降级）。
    流程：第 6 步 AI 模特图之前置（细节识别）。
    """
    settings = get_settings()
    if not settings.dashscope_api_key.strip():
        raise VisualDetailError("DASHSCOPE_API_KEY 未配置")

    data_url = _image_to_data_url(image_url)
    model_name = model or settings.qwen_vl_model
    url = settings.qwen_vl_base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.dashscope_api_key}",
        "Content-Type": "application/json",
    }
    body: dict[str, Any] = {
        "model": model_name,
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
        "temperature": 0,
    }
    # qwen3 系列默认开思考：细节判断题不需要长推理，关掉能把 20–40s 压到几秒。
    if model_name.lower().startswith("qwen3"):
        body["enable_thinking"] = False

    started = time.perf_counter()
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            response = httpx.post(
                url,
                headers=headers,
                json=body,
                timeout=timeout or settings.vision_timeout_seconds,
            )
            response.raise_for_status()
            payload = response.json()
            normalized = _normalize(_parse_json(_extract_message_content(payload)))
            return {
                **normalized,
                "model": model_name,
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "usage": payload.get("usage") or {},
                "fallback": False,
            }
        except Exception as exc:  # noqa: BLE001 - 第一次失败要重试，统一收口
            last_error = exc
            logger.warning("视觉细节识别第 %s 次失败：%s", attempt + 1, exc)
            if attempt == 0:
                body["messages"][1]["content"][1]["text"] = (
                    _build_prompt() + "\n\n上一次输出不是合法 JSON。只输出 JSON 对象。"
                )

    raise VisualDetailError(f"视觉细节识别失败：{last_error}") from last_error


# 与 recognition.recognize 的回退哲学一致：识别是“增强”，不是“前置条件”。
# 失败就给空结果 + fallback=True，让上层继续走“不做强约束”的路径。
def analyze_details_safe(image_url: str | None) -> dict[str, Any]:
    """
    调用 analyze_details，任何异常都降级成回退结果。

    参数：image_url —— 商品图地址。
    返回：dict，同 analyze_details，失败时 fallback=True 且带 fallback_reason。
    回退：捕获所有异常（含未配 Key），绝不向上抛，保证生图不被阻断。
    流程：第 6 步 AI 模特图之前置（细节识别）。
    """
    settings = get_settings()
    try:
        return analyze_details(image_url)
    except Exception as exc:  # noqa: BLE001 - 增强能力失败不能阻断主流程
        logger.warning("视觉细节识别降级：%s", exc)
        return _fallback_result(str(exc)[:200], model=settings.qwen_vl_model)


# 提示词话术统一在这里生成，方便测试逐条断言，也方便以后加类型时只改一处。
# 顺序有意义：先“禁止背面细节进正面”，再“保留正面装饰”，最后“保留 logo”，
# 与生图 prompt 的约束强度递减顺序一致。
def build_detail_policy(analysis: dict[str, Any]) -> list[str]:
    """
    把识别结果翻译成生图提示词里的细节约束行。

    参数：analysis —— analyze_details / analyze_details_safe 的返回。
    返回：list[str]，可直接用 "- " 拼进提示词的中文约束。
    回退：analysis 缺失或 fallback=True 时返回“不做强约束、人工复核”一条。
    流程：第 6 步 AI 模特图之前置（prompt 分流）。
    """
    if not analysis or analysis.get("fallback"):
        return [
            (
                "本次未能识别正面/背面细节：不做正/背面强约束，生成后请人工复核"
                "正面装饰是否丢失、是否凭空新增。"
            )
        ]

    lines: list[str] = []
    back_types = {item["type"] for item in analysis.get("back_only_details", [])}
    front_types = {
        item["type"]
        for item in analysis.get("front_details", [])
        if item["type"] in DECORATION_TYPES
    }
    # 只在背面出现的类型：整类禁止出现在正面。
    for detail_type in sorted(back_types - front_types):
        label = DETAIL_TYPES.get(detail_type, "背面细节")
        lines.append(
            f"正面不要出现{label}：这类细节只存在于背面/内衬，正面画面里不得新增或补画。"
        )
    # 前后片都有同款（如黑色背心正面有烫钻、领口内侧也有点状内衬）：
    # 不能整类禁止，否则会把正面真装饰也删掉；改成“只保留前片已有的”。
    for detail_type in sorted(back_types & front_types):
        label = DETAIL_TYPES.get(detail_type, "细节")
        lines.append(
            f"正面只保留前片已有的{label}；领口内侧/后片的同类{label}不得出现在正面画面中。"
        )

    if analysis.get("has_front_decoration"):
        label = "、".join(DETAIL_TYPES[t] for t in sorted(front_types)) or "正面装饰"
        lines.append(
            f"保留正面{label}的图案、位置、数量，不得新增、删除或重绘。"
        )

    if analysis.get("has_front_logo"):
        lines.append("保留正面品牌标识（logo）的字样、位置与大小，不得改写或重绘。")

    if not lines:
        lines.append("正面无可见装饰：不要凭空添加点状、印花、刺绣或蕾丝。")
    return lines


# 对外主入口：生图侧只需要“场景描述 + 商品”，细节约束由本函数补齐。
# product 只要求有 image_url 属性（ORM 行或测试里的简单对象都行），
# 这样服务层不依赖具体 schema，也不改 routes/DB。
def build_model_detail_prompt(
    product: Any,
    scene_prompt: str,
    *,
    analysis: dict[str, Any] | None = None,
) -> str:
    """
    拼“场景描述 + 细节约束”的生成提示词；识别失败只降级、不报错。

    参数：
        product —— 商品对象（读取其 image_url）；也可传 dict；
        scene_prompt —— 场景/构图描述（由调用方拼好的英文/中文场景提示）；
        analysis —— 可选，已识别好的细节结果（测试/批量生成时复用，避免重复调用）。
    返回：
        str：原场景描述 + “细节约束（视觉识别：模型名，置信度 x.xx）”小节。
    回退：
        analysis 为空时现场调用 analyze_details_safe；任何失败都走 fallback，
        提示词里写“不做正/背面强约束，人工复核”，**保证生成不被阻断**。
    流程：第 6 步 AI 模特图之前置（把识别结果拼进 prompt）。
    """
    if analysis is None:
        image_url = (
            product.get("image_url") if isinstance(product, dict) else getattr(product, "image_url", None)
        )
        analysis = analyze_details_safe(image_url)

    policy = build_detail_policy(analysis)
    model_name = analysis.get("model") or "unknown"
    confidence = float(analysis.get("confidence") or 0.0)
    header = f"细节约束（视觉识别：{model_name}，置信度 {confidence:.2f}）"
    return scene_prompt.strip() + "\n\n" + header + "：\n" + "\n".join(
        f"- {line}" for line in policy
    )
