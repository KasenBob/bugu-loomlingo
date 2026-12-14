"""AI 图像编辑：调用阿里云百炼 wan2.7-image 生成模特图，并做女裤保真合成。

【输入】原图字节 + 角度/版型 + 可选额外要求；合成入口另需一张 AI 正面底图。
【输出】模型生成的图片字节流：模特图是裁切后的 3:4 PNG；合成图是 768×1024 PNG。
【外部 API】DashScope 原生异步接口：
        POST {base}/api/v1/services/aigc/image-generation/generation
        创建任务 → 轮询 GET {base}/api/v1/tasks/{task_id} → 下载结果图。
        base 优先取 IMAGE_API_BASE，否则从 QWEN_VL_BASE_URL 去掉
        /compatible-mode 得到同主机的原生 API 前缀。
【失败回退】未配置 DASHSCOPE_API_KEY / 创建失败 / FAILED / 超时 / 裁切失败
        → 抛 ImageEditError（中文原因），路由层转 502；
        模特图失败不写库，已有套图不受影响。
【全躯干模特】t20 原型结论：删掉“肩膀/肩带出画”后，正面全躯干可一次成型；
        固定 1152×1536 生成，只裁顶部脸/下巴（正面 y0=150、侧身 y0=170），
        保留双肩、两条肩带、领口和下摆。侧身约 35°/65° 能转但角度不可控，
        背面/90° 需补背面参考图；商品细节会被重绘，产物只能当详情页/氛围图，
        不能替换真实主图。
【历史 2D 合成】已移除；当前第 6 步裤装走 model_edit.py 多图编辑。
        按 AI 正面底图的穿着区域做逐行圆柱投影贴回（纯 Pillow MESH）。
        只适合低/中腰、正面、结构简单的丁字/三角裤；高腰/侧拼无法用 2D
        贴图还原立体包裹，必须降级为“仅供示意”，不能替换真实主图。
【六步位置】第 6 步「套图与导出」的可选增强：没有拍摄条件时补模特图，
        失败也不影响其余五张套图。
"""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from PIL import Image

from app.config import get_settings
from app.services.visual_detail import build_model_detail_prompt

# ==================== AI 模特图：全躯干三角度 ====================
# 为什么尺寸写死 1152*1536：原型实测只有显式传这个尺寸才是 3:4；
# 传 "1K" 会得到接近 1:1 的图，后续裁切就没有稳定的顶边基准。
MODEL_SIZE = "1152*1536"
# 只裁顶部脸/下巴，不再追求“肩膀/肩带出画”：
# 全躯干图必须把双肩、两条肩带、领口、下摆完整留在画面里。
# 150/170 是 t20 原型在 1152×1536 下“刚好切掉下巴下沿”的固定落值；
# 正面用 150，两个侧身角度用 170（侧身时下巴位置略低）。
MODEL_CROP_TOP_FRONT = 150
MODEL_CROP_TOP_ANGLE = 170
MODEL_REFERENCE_HEIGHT = 1536
# 负向词只压脸/五官，不再压 neck/collarbone——全躯干允许脖子入镜。
# prompt 负责“头在画外”，裁切负责兜底去脸；负向词只是降低画脸概率。
MODEL_NEGATIVE_PROMPT = (
    "face, eyes, nose, mouth, portrait, close-up of head, cropped head"
)
# 女裤/男裤是“腰胯到大腿中部”的下半身构图，头颈肩本来就不该出现；
# 负向词把上半身、断颈、断头也一起压掉，比只压五官更贴合裤装取景。
MODEL_LOWER_NEGATIVE_PROMPT = (
    "head, face, hair, neck, shoulders, upper body, portrait, "
    "close-up of head, cropped neck, amputated head, full body"
)
# 高腰/侧拼款的结构强化话术（t47 原型结论）：
# 基础下半身 prompt 只写“保持腰头/侧缝”，模型会把高腰改画成中低腰、
# 把侧拼片省掉。这里把“腰头必须到自然腰线、两侧必须有拼片、前片是蕾丝、
# 裆布不能悬空”逐条写死，实测能把结构拉回来一部分（仍是 B 级，仅供示意）。
# 只在检测到高风险版型时追加，普通低腰款不加，避免无谓地改变画面风格。
LOWER_STRUCTURE_PROMPT = (
    "\n版型（高腰/侧拼，逐项保留）："
    "1) 腰头是宽边松紧腰头，位置在自然腰线上（肚脐上方约 3cm），"
    "必须完整露出，不能下滑成低腰/中腰；"
    "2) 正面中央是蕾丝前片，蕾丝花纹连续，不能被平纹布替代；"
    "3) 左右两侧各有一块拼接/网纱侧片，从腰头一直延伸到腿口，"
    "宽度约占身体侧面的三分之一，不要省掉；"
    "4) 前片下方是加宽裆布，裆底被身体自然遮挡，不要出现悬空布片。"
    "禁止改成低腰/中腰，禁止去掉侧拼片，禁止把蕾丝换成纯色平纹。"
)
# 结构强化时同步加负向词：把“低腰/中腰/无侧拼/纯色”这些走形结果压下去。
MODEL_LOWER_STRUCTURE_NEGATIVE = (
    MODEL_LOWER_NEGATIVE_PROMPT
    + ", low rise, mid rise, hipster, bikini, thong, missing side panels, "
    "plain fabric, lace removed, sticker"
)


@dataclass(frozen=True)
class ModelShot:
    """固定三张全躯干模特图的“角度配方”。

    key 用于落盘文件名与前端识别；label 用于部分失败时的中文 warning；
    angle 决定 prompt 里的转身角度（0 为正面，35/65 为近似侧身）；
    crop_top 是 1152×1536 原图上的固定顶边，只裁脸/下巴。
    """
    key: str
    label: str
    angle: int
    crop_top: int


# 顺序即接口返回顺序，也是图库里的追加顺序：正面→35°→65°。
# 不把 angle/crop_top 暴露给前端：角度和裁切是原型验证过的固定配方，
# 让用户改只会得到不可控的侧身和脖子/下巴断口。
MODEL_SHOTS: tuple[ModelShot, ...] = (
    ModelShot("front", "正面全躯干", 0, MODEL_CROP_TOP_FRONT),
    ModelShot("angle35", "侧身约 35°", 35, MODEL_CROP_TOP_ANGLE),
    ModelShot("angle65", "侧身约 65°", 65, MODEL_CROP_TOP_ANGLE),
)

# 裤装只拍腰腹到大腿中部，不裁顶（crop_top=0）：
# 腰头就在画面上沿，任何固定顶边裁切都会把腰头切掉；
# “不出现头/颈”交给 prompt + 负向词，成品再由人工复核。
MODEL_SHOTS_LOWER: tuple[ModelShot, ...] = (
    ModelShot("front", "正面腰胯", 0, 0),
    ModelShot("angle35", "侧身约 35°", 35, 0),
    ModelShot("angle65", "侧身约 65°", 65, 0),
)


def model_shots_for(garment_type: str = "bra") -> tuple[ModelShot, ...]:
    """按品类返回三角度配方：文胸=全躯干，裤装=腰胯/大腿。

    参数：garment_type —— bra / women_panty / men_panty（男裤先复用下半身配方）。
    返回：tuple[ModelShot, ...]，顺序固定正面→35°→65°。
    回退：未知品类按文胸处理，避免老数据/脏值导致接口不可用。
    """
    if garment_type in {"women_panty", "men_panty"}:
        return MODEL_SHOTS_LOWER
    return MODEL_SHOTS


@dataclass(frozen=True)
class ModelShotResult:
    """单张模特图的生成结果：成功时 data 有值，失败时 error 有中文原因。"""
    shot: ModelShot
    data: bytes | None
    error: str | None


# 生图专用异常：路由层据此返回 502 + 中文提示，
# 与合规/识别的错误区分开，前端可以只提示“图像生成失败”。
class ImageEditError(RuntimeError):
    """AI 生图（模特图/商品合成）失败时抛出；路由层转 502 并保留已有图片。"""


# 地址推导：IMAGE_API_BASE 显式配置优先；否则从 OpenAI 兼容地址
# （.../compatible-mode/v1）剥出主机，再拼原生 /api/v1——
# 同一个百炼 Key 同时服务识别与生图，少一个配置项。
def _api_base() -> str:
    """
    取百炼（DashScope）API 根地址，去掉只给 OpenAI 兼容层用的后缀。

    参数：无（读 settings.dashscope_base_url）。
    返回：str，如 https://dashscope.aliyuncs.com。
    回退：不抛异常，配置缺省时有默认值。
    流程：第6步 AI 模特图（及实验合成）。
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
    流程：第6步 AI 模特图（请求体不能太大）。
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
    流程：第6步 AI 模特图（创建异步任务）。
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
    回退：网络错误/非 200 抛 ImageEditError，由调用方统一收口。
    流程：第6步 AI 模特图（轮询任务）。
    """
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ImageEditError(f"生图任务查询失败：{exc}") from exc


def _build_lower_body_prompt(
    angle: int, extra: str | None, garment_type: str, *, structure: bool = False
) -> str:
    """女裤/男裤的腰胯构图提示词。

    和文胸全躯干不同：裤装不需要肩膀、肩带、领口，反而必须把
    腰头、裆部、侧缝、已有口袋、花边/logo 完整留在画面里；头颈肩一律不出现，
    从源头上避免“断颈/半张脸”。

    structure=True 时再追加 LOWER_STRUCTURE_PROMPT：只有高腰/侧拼等
    2D 合成高风险版型才需要“腰头高度/侧拼片/裆布”逐条约束，普通低腰款
    保持旧 prompt，避免多出来的要求改变画面风格。
    """
    is_men = garment_type == "men_panty"
    model_word = "男模" if is_men else "女模"
    if angle <= 0:
        pose = "模特正面站立，双手自然垂在身体两侧，不要插兜、不要把手放在腰侧，重心均匀。"
    elif angle < 50:
        pose = (
            f"模特身体绕垂直轴旋转约 {angle} 度侧身（四分之三侧身），"
            "一条腿微微向前，胯部自然放松；双手自然垂在身体两侧，不要插兜、不要撑裤身。"
        )
    else:
        pose = (
            f"模特身体绕垂直轴旋转约 {angle} 度侧身，接近侧面但不要完全转到 90 度，"
            "腰头与侧缝保持完整可见；双手自然垂在身体两侧，不要插兜、不要撑裤身。"
        )
    base = (
        "只使用参考图里的真实商品，把它穿在真人" + model_word + "的腰胯与大腿上，"
        "生成 3:4 竖版电商“腰胯到大腿中部”裤装模特图。\n"
        "商品保真：保持参考图裤子的款式、颜色、腰头、裆部、侧缝、"
        "花边/蕾丝、可辨认的 logo/纹理不变；口袋只在参考图已有时保留，"
        "参考图没有口袋时绝对不要新增口袋、侧袋或鼓包；不得改款、改色、改纹理、加装饰。\n"
        "取景（最重要）：画面上边缘从腰头上方 5–10 cm 开始，下边缘到大腿中部；"
        "画面里只出现腰、腹、胯、大腿和自然垂下的手/前臂；"
        "绝对不要出现头部、脸、下巴、脖子、肩膀、上臂，不要断颈/断头/半张脸，"
        "不要拍到膝盖以下。裤身两侧必须平整贴合，不得出现口袋鼓包、侧袋、外翻或撑起的布料。\n"
        f"{pose}\n"
        "浅灰色无缝摄影棚背景，柔和均匀棚拍光；不要文字、水印、边框。"
    )
    if extra:
        base += f"\n额外要求：{extra.strip()[:300]}"
    if structure:
        # 高腰/侧拼款再追加结构条款；放在“额外要求”之后，优先级高于运营描述。
        base += LOWER_STRUCTURE_PROMPT
    return base


def build_model_prompt(
    angle: int,
    extra: str | None = None,
    garment_type: str = "bra",
    *,
    structure: bool = False,
) -> str:
    """
    拼“AI 模特图”的提示词：文胸=全躯干，女裤/男裤=腰胯到大腿中部。

    参数：
        angle —— 0=正面；35/65=绕垂直轴的近似侧身角度；
        extra —— 运营补充描述（可空，最多截 300 字）；
        garment_type —— bra/women_panty/men_panty；裤装走下半身构图。
    返回：
        str，中文提示词；同一品类三张共用取景约束，只有姿态句不同。
    说明：
        文胸沿用 t20 原型：正面全躯干可靠，35°/65° 为近似角度。
        裤装按 t30 需求只保留腰腹到大腿中部，画面内不出现头/脸/颈/肩；
        prompt 负责构图，最终仍需人工复核腰头、裆部、侧缝和花边/logo。
    """
    if garment_type in {"women_panty", "men_panty"}:
        return _build_lower_body_prompt(angle, extra, garment_type, structure=structure)
    if angle <= 0:
        pose = "模特正面站立，肩膀自然放松，两侧手臂自然垂在身侧。"
    elif angle < 50:
        pose = (
            f"模特身体绕垂直轴旋转约 {angle} 度侧身（四分之三侧身）："
            "一侧肩膀朝向镜头、另一侧略微后退，仍能同时看到两侧肩膀轮廓。"
        )
    else:
        pose = (
            f"模特身体绕垂直轴旋转约 {angle} 度侧身：一侧肩膀明显朝向镜头、"
            "另一侧后退，接近侧身但不要完全转到 90 度。"
        )
    base = (
        "只使用参考图里的真实商品，把它穿戴在真人模特身上，"
        "生成 3:4 竖版电商“全躯干”上身图。\n"
        "商品保真：保持参考图商品的款式、颜色、宽肩带、领口形状、一体式模杯、下摆，"
        "以及可辨认的 logo/纹理不变；不得改款、改色、改纹理、加装饰。\n"
        "取景（最重要）：完整躯干——双肩、左右两条肩带全部入镜，领口完整可见，"
        "下摆完整可见并且下摆以下露出一段腰腹；头部在画面之外，"
        "最多只到下巴以上就裁掉，绝对不要出现脸。\n"
        f"{pose}\n"
        "浅灰色无缝摄影棚背景，柔和均匀棚拍光；不要文字、水印、边框。"
    )
    if extra:
        base += f"\n额外要求：{extra.strip()[:300]}"
    return base


def crop_model_image(data: bytes, crop_top: int = MODEL_CROP_TOP_FRONT) -> bytes:
    """
    把 1152×1536 的模特原图从指定顶边裁成严格 3:4。

    参数：
        data —— 图像模型返回的原始图片字节；
        crop_top —— 参考高度 1536 下的顶边像素；默认 150（正面全躯干），
                    侧身角度传 170（侧身时下巴位置略低）。
    返回：
        bytes，PNG；y0=150 对应 1040×1386，y0=170 对应 1024×1366。
    异常：
        ImageEditError：返回内容不是图片，或尺寸小到无法裁切。
    为什么只裁脸/下巴：
        t20 原型证明，全躯干图的商品信息（双肩、两条肩带、领口、下摆）
        必须全部留在画面里；旧版把顶边压到锁骨下沿会裁掉肩线，是伪限制。
        150/170 是 1152×1536 下“刚好切掉下巴下沿”的固定落值，不再写
        “肩膀/肩带出画”；其他尺寸按同一比例缩放，保持相对位置。
        crop_top 仍会随每次生成的脸高浮动 10–20px，所以成品要人工复核。
    """
    try:
        image = Image.open(BytesIO(data)).convert("RGB")
    except Exception as exc:  # Pillow 的异常类型随版本变化，统一转业务异常
        raise ImageEditError("模特图裁切失败：模型返回的不是有效图片") from exc

    width, height = image.size
    if width < 8 or height < 8:
        raise ImageEditError("模特图裁切失败：生成图尺寸过小")

    # 先按参考高度换算顶边，再保证裁切框不超出原图；宽图时以高度为准，
    # 窄图时以宽度为准，最后水平居中。这样即便模型偶发返回非 3:4 也能兜底。
    y0 = round(height * crop_top / MODEL_REFERENCE_HEIGHT)
    y0 = min(max(y0, 0), height - 4)
    crop_h = height - y0
    crop_w = round(crop_h * 3 / 4)
    if crop_w > width:
        crop_w = width
        crop_h = min(height, round(crop_w * 4 / 3))
        y0 = max(0, height - crop_h)
    x0 = (width - crop_w) // 2
    cropped = image.crop((x0, y0, x0 + crop_w, y0 + crop_h))

    buffer = BytesIO()
    cropped.save(buffer, format="PNG")
    return buffer.getvalue()


# 异步任务三步：创建 → 2 秒轮询 → 下载图片。
# 循环上界用 settings.image_timeout_seconds，避免无限等待；
# SUCCEEDED 时取 choices[0].message.content[0].image 并下载；
# FAILED/CANCELED 立即报错（不重试，模特图失败通常重试也没用）；
# 超时给"请稍后重试"而不是堆栈，前端可直接展示。
def _generate_raw(
    image_bytes: bytes,
    prompt: str,
    *,
    size: str,
    negative_prompt: str | None = None,
    max_side: int = 1024,
) -> bytes:
    """
    调 wan2.7-image 跑一次异步图像编辑，返回下载到的原始字节。

    参数：
        image_bytes —— 参考图（真实商品图）；prompt —— 完整提示词；
        size —— 百炼尺寸串，模特图用 "1152*1536"；
        negative_prompt —— 可选负向词，仅部分尺寸/模型支持；
        max_side —— 上传前参考图最长边，模特图 1280。
    返回：
        bytes，未裁切的模型输出图。
    异常：
        ImageEditError：未配置 Key、创建失败、任务 FAILED/CANCELED、超时、结果缺图。
    """
    settings = get_settings()
    if not settings.dashscope_api_key:
        raise ImageEditError("未配置 DASHSCOPE_API_KEY，无法生成图片")

    try:
        prepared = _prepare_image(image_bytes, max_side)
    except (OSError, ValueError) as exc:
        # 参考图本身损坏/格式不支持时，三张都会失败；收口成业务异常，
        # 由路由层决定是整批 502 还是部分成功。
        raise ImageEditError("参考图无法读取，请重新上传样衣主图") from exc
    image_b64 = base64.b64encode(prepared).decode("ascii")
    base = _api_base()
    parameters: dict[str, Any] = {"size": size, "n": 1, "watermark": False}
    if negative_prompt:
        parameters["negative_prompt"] = negative_prompt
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
            "parameters": parameters,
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
            try:
                with urllib.request.urlopen(url, timeout=60) as response:
                    return response.read()
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                raise ImageEditError(f"生成图下载失败：{exc}") from exc
        if status in {"FAILED", "CANCELED"}:
            message = output.get("message") or output.get("code") or status
            raise ImageEditError(f"生图失败：{message}")
        time.sleep(2)
    raise ImageEditError("生图超时，请稍后重试")


def _model_prompt(
    shot: ModelShot,
    extra_prompt: str | None,
    detail_analysis: dict[str, Any] | None,
    garment_type: str = "bra",
    *,
    structure: bool = False,
) -> str:
    """
    拼单张模特图的完整 prompt：构图/姿态 + 视觉识别出的正面/背面细节约束。

    参数：
        shot —— 当前角度配方（只取 angle）；
        extra_prompt —— 运营补充描述，可为空；
        detail_analysis —— analyze_details_safe 的结果；为空或 fallback 时不加强约束；
        structure —— 高腰/侧拼等高风险版型为 True，追加腰头高度/侧拼/裆布条款。
    返回：
        str，可直接交给 _generate_raw 的提示词。
    回退：
        detail_analysis 为 None/fallback → 返回旧的 build_model_prompt 结果，
        保持“识别失败不阻断生成”的契约。
    """
    base = build_model_prompt(
        shot.angle, extra_prompt, garment_type, structure=structure
    )
    if not detail_analysis or detail_analysis.get("fallback"):
        return base
    # 复用 visual_detail 的统一话术：front_details 保留、back_only 禁止进正面、
    # logo 单独保留、前后同款只保留前片。analysis 已由路由算好，这里不再重复调模型。
    return build_model_detail_prompt(
        {"image_url": None}, base, analysis=detail_analysis
    )


def generate_model_images(
    image_bytes: bytes,
    extra_prompt: str | None = None,
    *,
    detail_analysis: dict[str, Any] | None = None,
    garment_type: str = "bra",
    structure: bool = False,
) -> list[ModelShotResult]:
    """
    一次顺序生成固定三张“全躯干三角度”模特图，单张失败不影响其余两张。

    参数：
        image_bytes —— 真实商品主图（上传图，不是 AI 生成的套图）；
        extra_prompt —— 可选运营补充描述，会拼进三张的 prompt（最多 300 字）；
        detail_analysis —— 已识别好的正面/背面细节；由路由在生成前调用一次
                           analyze_details_safe 得到，三张复用，避免每张重复识别。
        structure —— 高腰/侧拼等高风险版型为 True：prompt 追加结构条款，
                     负向词额外压 low rise/missing side panels（t47 原型）。
    返回：
        list[ModelShotResult]，顺序固定为 正面→约 35°→约 65°；
        每项成功带 3:4 PNG 字节，失败带中文 error。
    异常：
        本函数不因单张失败抛出；只有调用方传了完全无法读取的参考图时，
        三张都会各自返回 error，由路由层汇总成 502。
    为什么不让服务层直接抛：
        接口要求“成功几张返回几张”，把逐张结果交回路由层，
        路由才能先落盘成功项，再用 warning 告诉前端哪张失败及原因。
    """
    results: list[ModelShotResult] = []
    shots = model_shots_for(garment_type)
    negative_prompt = MODEL_NEGATIVE_PROMPT
    if garment_type in {"women_panty", "men_panty"}:
        negative_prompt = (
            MODEL_LOWER_STRUCTURE_NEGATIVE if structure else MODEL_LOWER_NEGATIVE_PROMPT
        )
    for shot in shots:
        try:
            raw = _generate_raw(
                image_bytes,
                _model_prompt(
                    shot, extra_prompt, detail_analysis, garment_type, structure=structure
                ),
                size=MODEL_SIZE,
                negative_prompt=negative_prompt,
                max_side=1280,
            )
            results.append(
                ModelShotResult(shot, crop_model_image(raw, shot.crop_top), None)
            )
        except ImageEditError as exc:
            # 单张失败只记录原因，继续下一张；不能整批 500。
            results.append(ModelShotResult(shot, None, str(exc)))
        except Exception as exc:  # noqa: BLE001 - 单张未知异常也不能拖垮整批
            # 网络库/Pillow 之外还可能冒出解析异常；对实验接口来说，
            # 把它降级成“这张失败”比整批 500 更符合契约。
            results.append(
                ModelShotResult(shot, None, f"生成失败：{type(exc).__name__}")
            )
    return results
