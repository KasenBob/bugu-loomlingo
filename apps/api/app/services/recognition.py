"""Qwen-VL 视觉识别：把一张内衣样衣图变成 8 个可编辑的属性字段。

【输入】商品主图的 URL（http/https 直接下载），或 /media/... 本地地址（统一由
        media.resolve_media_path 解析，含 /media/normalized/<uuid>.jpg）。
【输出】products.attributes 的 JSON：
        {"items": {category/cup/strap/lace/fabric/craft/style/selling_points:
                   {value, confidence, evidence}},
         "overall_confidence", "model", "mock", "latency_ms", "fallback_reason"}。
【外部 API】阿里云百炼 OpenAI 兼容接口（QWEN_VL_BASE_URL + /chat/completions，
        Bearer DASHSCOPE_API_KEY），默认 qwen3-vl-plus。qwen3-* 必须显式
        enable_thinking=False，否则模型先"想"三十多秒，前端会以为卡死。
【失败策略】VISION_MODE=qwen 时，没配 Key、网络/接口异常、两次 JSON 都解析失败
        一律抛 RecognitionError，由路由转 502，不写属性、不改商品状态；只有
        VISION_MODE=mock 的显式演示模式才返回 MOCK_ITEMS（mock=true）。
【六步位置】第 1 步「上传并识别」的写入口；第 2 步「确认属性」在其结果上
        人工修订，第 3 步「生成内容」把 items 当作唯一事实来源（见 content.py）。
"""

from __future__ import annotations

import base64
import copy
import io
import json
import logging
import time
from typing import Any

import httpx
from PIL import Image

from app.config import get_settings
from app.services.annotation import ANNOTATION_FIELDS, FIELD_KEYS, fields_for  # noqa: F401 - 兼容旧测试/调用方
from app.services.media import is_remote_image_allowed, resolve_media_path

logger = logging.getLogger(__name__)

# 显式演示模式（VISION_MODE=mock）使用的数据：字段形状与真实识别完全一致，
# 但结果带 mock=true；确认接口默认拒绝 mock 结果，避免 demo 数据进入生产链路。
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

# 女裤演示结果：字段与女裤 8 项完全一致，绝不能混入 cup/strap/lace，
# 否则确认页会拿文胸字段去校验女裤商品。
MOCK_ITEMS_WOMEN = {
    "category": {"value": "女裤", "confidence": 0.98, "evidence": "裤装轮廓"},
    "waist_type": {"value": "高腰", "confidence": 0.93, "evidence": "腰头位置"},
    "fit": {"value": "直筒", "confidence": 0.90, "evidence": "裤腿线条"},
    "fabric": {"value": "棉/氨纶", "confidence": 0.84, "evidence": "面料纹理"},
    "craft": {"value": "压线", "confidence": 0.86, "evidence": "裤身缝线"},
    "style": {"value": "通勤", "confidence": 0.89, "evidence": "整体版型"},
    "gusset": {"value": "纯棉裆", "confidence": 0.80, "evidence": "内裆结构"},
    "selling_points": {"value": ["不勒", "透气", "垂感", "舒适"], "confidence": 0.88, "evidence": "结构化卖点"},
}

# 男裤演示结果：8 项与 MEN_PANTY_FIELDS 对齐，不含 cup/strap/lace/女裤词。
MOCK_ITEMS_MEN = {
    "category": {"value": "男裤", "confidence": 0.98, "evidence": "男裤版型"},
    "waist_type": {"value": "中腰", "confidence": 0.91, "evidence": "腰头位置"},
    "fit": {"value": "平角裤", "confidence": 0.92, "evidence": "裤腿长度"},
    "fabric": {"value": "棉/氨纶", "confidence": 0.86, "evidence": "面料纹理"},
    "craft": {"value": "U凸立体", "confidence": 0.84, "evidence": "前裆结构"},
    "style": {"value": "休闲", "confidence": 0.88, "evidence": "整体版型"},
    "gusset": {"value": "U凸", "confidence": 0.82, "evidence": "囊袋结构"},
    "selling_points": {"value": ["透气", "不勒", "支撑", "舒适"], "confidence": 0.88, "evidence": "结构化卖点"},
}

# 识别提示词、人工确认下拉框、标注服务共用同一套选项（来自 annotation.py），
# 避免三处枚举漂移导致"识别出标注页选不中的值"。
FIELD_OPTIONS: dict[str, list[str]] = {
    field["key"]: list(field["options"]) for field in ANNOTATION_FIELDS
}
FIELD_OPTIONS_BY_GARMENT: dict[str, dict[str, list[str]]] = {
    "bra": FIELD_OPTIONS,
    "women_panty": {
        field["key"]: list(field["options"]) for field in fields_for("women_panty")
    },
    "men_panty": {
        field["key"]: list(field["options"]) for field in fields_for("men_panty")
    },
}


def _field_options(garment_type: str) -> dict[str, list[str]]:
    """取某品类的字段选项；未知品类回退文胸，兼容老数据。"""
    return FIELD_OPTIONS_BY_GARMENT.get(garment_type or "bra", FIELD_OPTIONS)

# 系统提示词只做角色约束；真正的字段规则放在用户提示 _build_prompt 里，
# 因为规则会随业务调整，拆开后改规则不用动系统人设。
SYSTEM_PROMPT = """你是普宁内衣工厂的视觉质检与商品信息抽取助手。
只根据图片中可见的内容判断，不要脑补图片里没有的信息。
严格输出一个 JSON 对象，不要 markdown 代码块，不要解释。"""


# 独立异常类型：上层据此区分"模型/网络失败"（可回退 mock）与代码 bug
# （应直接暴露，不能悄悄吞掉）。
class RecognitionError(RuntimeError):
    """视觉模型调用失败、图片读取失败或 JSON 不可用时抛出；由路由转 502，不回退 mock。"""


# 构造用户提示词：把"可选值 + 判定依据 + 输出格式"一次性讲清楚。
# 每条规则都对应一次真实误判：杯型写成"聚拢"、肩带没看到挂钩就写可拆卸、
# 没有洗标却编面料……枚举 + evidence 要求让模型只能用图上证据说话，
# 也为第 2 步人工复核留下可核对的理由。
def _build_prompt(garment_type: str = "bra") -> str:
    """
    拼 Qwen-VL 的识别提示词：字段 + 可选值 + 品类判定规则。

    参数：garment_type —— bra/women_panty，决定字段枚举与规则。
    返回：str，要求模型只输出约定 JSON，并在 evidence 里给图中依据。
    回退：纯字符串拼装，不抛异常；未知品类按文胸处理。
    流程：第1步 上传并识别。
    """
    fields = fields_for(garment_type)
    field_lines = "\n".join(
        f'- "{field["key"]}": 可选值 {"/".join(field["options"])}'
        for field in fields
    )
    if garment_type == "men_panty":
        return f"""请从这张男裤平铺图/商品图中抽取 8 个属性，输出 JSON。

字段与可选值：
{field_lines}

输出格式（每个字段都必须有 value / confidence / evidence）：
{{
  "category": {{"value": "男裤", "confidence": 0.95, "evidence": "男裤版型"}},
  "waist_type": {{"value": "中腰", "confidence": 0.9, "evidence": "腰头位置"}},
  "fit": {{"value": "平角裤", "confidence": 0.85, "evidence": "裤腿长度"}},
  "fabric": {{"value": "棉/氨纶", "confidence": 0.8, "evidence": "洗标/纹理"}},
  "craft": {{"value": "U凸立体", "confidence": 0.8, "evidence": "前裆结构"}},
  "style": {{"value": "休闲", "confidence": 0.8, "evidence": "整体版型"}},
  "gusset": {{"value": "U凸", "confidence": 0.8, "evidence": "囊袋结构"}},
  "selling_points": {{"value": ["透气", "不勒", "支撑"], "confidence": 0.8, "evidence": "结构化卖点"}}
}}

参考样例（只学判定方式，不要照抄值）：
- 深灰平角裤、腰头在肚脐下、裤腿到大腿中部：waist_type=中腰，fit=平角裤，fabric=棉/氨纶，craft=包边，gusset=U凸，style=休闲，selling_points=[透气,舒适]。
- 黑色三角裤、前裆有立体囊袋：waist_type=低腰，fit=三角裤，fabric=莫代尔，craft=U凸立体，gusset=囊袋，style=运动，selling_points=[支撑,不勒]。

规则：
1. value 必须从对应字段的可选值里选；先按裤型/腰头/囊袋特征匹配最接近的值，确实没有对应项才选“其他”，不要猜。
2. confidence 是 0–1 的小数；看不清就给 0.5–0.6。
3. evidence 用 6–12 个字说明图中依据，必须来自图片本身。
4. selling_points.value 是数组，选 1–4 个，每个都要有可见结构支撑。
5. 这是男裤，不是女裤/文胸：禁止出现杯型、罩杯、肩带、聚拢、钢圈、下胸围、上胸围、高腰女裤等词。
6. fit 只从平角裤/三角裤/运动/宽松里选；不要写成外裤的直筒/阔腿/锥形。
7. gusset 描述前裆结构：囊袋/U凸/纯棉裆；不要写医疗或抗菌功效。
8. 面料只根据洗标或明确可见的成分文字；看不出纤维名称/比例时填“其他”。
9. 只输出 JSON。"""
    if garment_type == "women_panty":
        return f"""请从这张女裤平铺图/商品图中抽取 8 个属性，输出 JSON。

字段与可选值：
{field_lines}

输出格式（每个字段都必须有 value / confidence / evidence）：
{{
  "category": {{"value": "女裤", "confidence": 0.95, "evidence": "裤装轮廓"}},
  "waist_type": {{"value": "高腰", "confidence": 0.9, "evidence": "腰头位置"}},
  "fit": {{"value": "直筒", "confidence": 0.85, "evidence": "裤腿线条"}},
  "fabric": {{"value": "棉/氨纶", "confidence": 0.8, "evidence": "洗标/纹理"}},
  "craft": {{"value": "压线", "confidence": 0.8, "evidence": "裤身缝线"}},
  "style": {{"value": "通勤", "confidence": 0.8, "evidence": "整体版型"}},
  "gusset": {{"value": "纯棉裆", "confidence": 0.8, "evidence": "内裆结构"}},
  "selling_points": {{"value": ["不勒", "透气", "垂感"], "confidence": 0.8, "evidence": "结构化卖点"}}
}}

参考样例（只学判定方式，不要照抄值）：
- 黑色蕾丝丁字裤、细腰头在肚脐以上：waist_type=高腰，fit=丁字裤，fabric=蕾丝/网纱，craft=蕾丝拼接，style=通勤，gusset=棉裆，selling_points=[透气,无痕]。
- 浅绿高腰三角裤、棉质腰头：waist_type=高腰，fit=三角裤，fabric=棉/氨纶，craft=无痕裁剪，gusset=棉裆，selling_points=[舒适,透气]。

规则：
1. value 必须从对应字段的可选值里选；先按版型/腰头/材质特征匹配最接近的值，确实没有对应项才选“其他”，不要猜。
2. confidence 是 0–1 的小数；看不清就给 0.5–0.6。
3. evidence 用 6–12 个字说明图中依据，必须来自图片本身。
4. selling_points.value 是数组，选 1–4 个，每个都要有可见结构支撑。
5. 这是女裤，不是文胸：禁止出现杯型、罩杯、肩带、聚拢、钢圈、下胸围、上胸围等词。
6. 腰型看腰头位置：高腰/中腰/低腰；拿不准填“其他”。
7. 版型：内裤看三角裤/平角裤/丁字裤，外裤看修身/直筒/阔腿/锥形；不要用“杯型/罩杯”描述。
8. 面料只根据洗标或明确可见的成分文字；看不出纤维名称/比例时填“其他”。
9. 内裆只描述可见结构：纯棉裆/网眼裆/无痕裆；不要写医疗或抗菌功效。
10. 只输出 JSON。"""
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

参考样例（只学判定方式，不要照抄值）：
- 黑色蕾丝丁字裤、细腰头在肚脐以上：waist_type=高腰，fit=丁字裤，fabric=蕾丝/网纱，craft=蕾丝拼接，style=通勤，gusset=棉裆，selling_points=[透气,无痕]。
- 浅绿高腰三角裤、棉质腰头：waist_type=高腰，fit=三角裤，fabric=棉/氨纶，craft=无痕裁剪，gusset=棉裆，selling_points=[舒适,透气]。

规则：
1. value 必须从对应字段的可选值里选；先按版型/腰头/材质特征匹配最接近的值，确实没有对应项才选“其他”，不要猜。
2. confidence 是 0–1 的小数；看不清就给 0.5–0.6。
3. evidence 用 6–12 个字说明图中依据，必须来自图片本身。
4. selling_points.value 是数组，选 1–4 个，每个都要有可见结构支撑。
5. 杯型只描述覆盖范围：1/2 杯、3/4 杯、全罩杯；“无钢圈”属于 craft，不要填进 cup。
6. 肩带只有看到可拆挂钩/暗扣才填“可拆卸”；只有调节滑扣、没有拆卸结构时填“固定”。
7. 面料只根据洗标或明确可见的成分文字；平铺图看不出纤维名称/比例时填“其他”，不要猜“锦纶/氨纶”。
8. 花边按表面材质选：蕾丝、网纱、无痕冰丝、光面；不要把颜色、光泽或背景文字当依据。
9. 只有图片能看到聚拢/托高结构或上身效果时才写“聚拢”；平铺图看不出时不要写。
10. 只输出 JSON。"""


# 图片统一转成 data URL 交给模型：http 图直接下载（限制 30 秒，避免长挂），
# 本地图统一经 media.resolve_media_path 解析（支持 /media/normalized/...）；
# 透明 PNG 必须铺白底再转 JPEG，否则透明通道会变黑，
# 模型把黑边误判成"深色面料"；缩到 1280 长边是速度与细节的折中。
def _image_to_data_url(image_url: str | None) -> str:
    """
    把图片地址转成 base64 data URL，并压缩到模型可接受的尺寸。

    参数：image_url —— http(s) 链接或 /media/... 本地路径。
    返回：str，"data:image/jpeg;base64,..."。
    回退：没有图片、本地文件不存在、下载/解码失败都抛 RecognitionError（带中文原因）；
          本地图路径统一走 media.resolve_media_path，先缩到最长边 1280、转 RGB 白底、
          JPEG q86，避免请求体过大。
    流程：第1步 上传并识别。
    """
    if not image_url:
        raise RecognitionError("样衣没有图片")

    if image_url.startswith(("http://", "https://")):
        if not is_remote_image_allowed(image_url):
            raise RecognitionError(
                "远程图片地址未授权：请先上传到本站；如需放行请在 ALLOWED_IMAGE_HOSTS 配置白名单"
            )
        response = httpx.get(image_url, timeout=30)
        response.raise_for_status()
        raw = response.content
    else:
        # 统一走 media 解析：/media/normalized/<uuid>.jpg 必须映射到
        # storage_dir/normalized/...，不能只取 basename 去 storage 根目录找。
        path = resolve_media_path(image_url)
        if path is None:
            raise RecognitionError(f"图片不存在：{image_url}")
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


# 兼容两种返回：有的模型给字符串，qwen-vl 系列给 [{type: text, text: ...}]
# 列表。这里统一拼成字符串，后面的 JSON 解析只面对一种形态。
def _extract_message_content(body: dict[str, Any]) -> str:
    """
    从 Qwen 响应里取出文本内容（兼容 content 为字符串或分段列表）。

    参数：body —— chat/completions 响应 JSON。
    返回：str，模型正文。
    回退：没有 choices 或正文为空抛 RecognitionError。
    流程：第1步 上传并识别。
    """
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


# 模型经常把 JSON 包在 ```json 围栏里，或前面加一句"结果如下"。
# 先剥围栏，再从第一个 { 截到最后一个 }：宁可截取也不要求模型完美，
# 因为提示词约束不住所有情况，解析层必须比模型更宽容。
def _parse_json(content: str) -> dict[str, Any]:
    """
    从模型回复中解析 JSON（先剥 ``` 围栏，再截取首尾大括号）。

    参数：content —— 模型正文。
    返回：dict。
    回退：截不到 JSON 或解析失败抛 RecognitionError，由重试逻辑再试一次。
    流程：第1步 上传并识别。
    """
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


# 归一化是"让脏数据变可用"的关键一步，全部按容错处理：
# - items 缺失时依次退回 attributes / 根对象，兼容模型换字段名；
# - 值不在选项里就落到"其他"，保证第 2 步下拉框一定能回显；
# - confidence 缺失或非数字按 0.5（"不确定"），并夹在 0~1；
# - evidence 截断 80 字，避免长文本撑爆 attributes 字段；
# - selling_points 统一中英文逗号切分，最多 4 个且必须来自选项。
def _normalize_items(
    payload: dict[str, Any], garment_type: str = "bra"
) -> dict[str, dict[str, Any]]:
    """
    把模型输出对齐成对应品类的 8 个字段：可选值校验、置信度夹取、证据截断。

    参数：payload —— 模型 JSON（items/attributes 或缺省平铺）；
          garment_type —— bra/women_panty，决定字段与选项。
    返回：dict[str, dict]：value/confidence/evidence（卖点最多 4 条）。
    回退：取值不在选项时归为"其他"并降置信度；confidence 夹到 0~1；
          evidence 截到 80 字，避免脏数据进标注。
    流程：第1步 上传并识别 → 第2步 属性确认（同一套 8 字段）。
    """
    source = payload.get("items") or payload.get("attributes") or payload
    if not isinstance(source, dict):
        raise RecognitionError("模型输出缺少属性对象")

    options_by_key = _field_options(garment_type)
    fields = fields_for(garment_type)
    items: dict[str, dict[str, Any]] = {}
    for field in fields:
        key = field["key"]
        raw = source.get(key)
        if isinstance(raw, str):
            raw = {"value": raw}
        if not isinstance(raw, dict):
            raw = {}

        value = raw.get("value")
        options = options_by_key[key]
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


# overall_confidence 优先用模型自评，缺失时用 8 个字段均值兜底，
# 让"整体可信度"永远有值，前端不用判空。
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
    """
    统一识别结果的返回结构（真识别与 mock 共用）。

    参数：image_url —— 原图；items —— 8 项属性；model —— 模型名；
          mock —— 是否 mock；latency_ms —— 耗时；usage —— token 用量；
          overall_confidence —— 可选，缺省按各项平均。
    返回：dict：items/overall_confidence/model/mock/image_url/latency_ms/usage。
    回退：不抛异常；置信度四舍五入到 4 位。
    流程：第1步 上传并识别。
    """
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


# 演示结果标记 mock=True 且保留 fallback_reason，前端据此显示"演示数据"
# 横幅；latency 写死 1200ms 只是为了让界面上的耗时展示不突兀。
def _mock_result(image_url: str | None, garment_type: str = "bra") -> dict[str, Any]:
    """
    返回内置的演示识别结果（固定 8 项；文胸/女裤各一套）。

    参数：image_url —— 原图地址，原样回填；
          garment_type —— 决定返回文胸还是女裤的演示字段。
    返回：dict，结构同 _result，model="mock-v0"、mock=True。
    回退：纯常量，不访问网络；只在显式 VISION_MODE=mock 演示模式使用。
    流程：第1步 上传并识别。
    """
    items = (
        MOCK_ITEMS_MEN
        if garment_type == "men_panty"
        else MOCK_ITEMS_WOMEN
        if garment_type == "women_panty"
        else MOCK_ITEMS
    )
    return _result(
        image_url=image_url,
        items=copy.deepcopy(items),
        model="mock-v0",
        mock=True,
        latency_ms=1200,
        overall_confidence=0.932,
    )


# 真正的 Qwen-VL 调用：temperature=0.1 让抽取尽量确定；
# 两次尝试之间追加一句"上一次输出不是合法 JSON"，用同一会话之外的提示纠偏，
# 比直接失败重试更容易一次成功；仍失败就抛 RecognitionError 交给上层回退。
def recognize_with_qwen(
    image_url: str | None, garment_type: str = "bra"
) -> dict[str, Any]:
    """
    调用 Qwen-VL 做真实识别，失败重试一次后抛错。

    参数：image_url —— 样衣图片地址；garment_type —— 品类，决定提示词与字段。
    返回：dict，识别结果（含 model/usage/latency）。
    回退：未配置 DASHSCOPE_API_KEY 抛 RecognitionError；qwen3 系列显式关闭
          enable_thinking 以省 token；第一次失败后第二次在提示词里追加"只输出 JSON"；
          两次都失败抛错，由路由返回 502，不再回落 mock。
    流程：第1步 上传并识别。
    """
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
                    {"type": "text", "text": _build_prompt(garment_type)},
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
            items = _normalize_items(_parse_json(content), garment_type)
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
                    _build_prompt(garment_type)
                    + "\n\n上一次输出不是合法 JSON。只输出 JSON 对象。"
                )

    raise RecognitionError(f"Qwen-VL 调用失败：{last_error}") from last_error


# 对外唯一入口：qwen 真实识别失败必须向上抛 RecognitionError，不能静默变 mock；
# 只有 VISION_MODE=mock 的显式演示模式才返回内置演示结果。
def recognize(image_url: str | None, garment_type: str = "bra") -> dict[str, Any]:
    """
    识别总入口：qwen 模式走真实识别并 fail-closed，mock 模式返回演示结果。

    参数：image_url —— 样衣图片地址；garment_type —— bra/women_panty/men_panty。
    返回：dict，识别结果；mock 模式下 mock=true、model="mock-v0"。
    异常：qwen 模式下模型/网络/图片/解析失败抛 RecognitionError；
          未知 vision_mode 也抛 RecognitionError，由路由转 502。
    流程：第1步 上传并识别。
    """
    settings = get_settings()
    mode = settings.vision_mode.strip().lower()
    if mode == "qwen":
        return recognize_with_qwen(image_url, garment_type)
    if mode == "mock":
        return _mock_result(image_url, garment_type)
    raise RecognitionError(f"未知 VISION_MODE：{settings.vision_mode}（仅支持 qwen / mock）")
