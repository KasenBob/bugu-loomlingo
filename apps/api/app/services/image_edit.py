"""AI 图像编辑：调用阿里云百炼 wan2.7-image，做“换背景”和“全躯干模特图”两件事。

【输入】原图字节 + 场景/角度 + 可选额外要求。
【输出】模型生成的图片字节流：换背景是 1:1 主图；模特图是裁切后的 3:4 PNG。
【外部 API】DashScope 原生异步接口：
        POST {base}/api/v1/services/aigc/image-generation/generation
        创建任务 → 轮询 GET {base}/api/v1/tasks/{task_id} → 下载结果图。
        base 优先取 IMAGE_API_BASE，否则从 QWEN_VL_BASE_URL 去掉
        /compatible-mode 得到同主机的原生 API 前缀。
【失败回退】未配置 DASHSCOPE_API_KEY / 创建失败 / FAILED / 超时 / 裁切失败
        → 抛 ImageEditError（中文原因），路由层转 502；
        换背景失败保留原图；模特图失败不写库，已有套图不受影响。
【全躯干模特】t20 原型结论：删掉“肩膀/肩带出画”后，正面全躯干可一次成型；
        固定 1152×1536 生成，只裁顶部脸/下巴（正面 y0=150、侧身 y0=170），
        保留双肩、两条肩带、领口和下摆。侧身约 35°/65° 能转但角度不可控，
        背面/90° 需补背面参考图；商品细节会被重绘，产物只能当详情页/氛围图，
        不能替换真实主图。
【商品保真合成】t36/t37 实验：不重新生成商品，而是把真实平铺图抠图后，
        按 AI 正面底图的穿着区域做逐行圆柱投影贴回（纯 Pillow MESH）。
        只适合低/中腰、正面、结构简单的丁字/三角裤；高腰/侧拼无法用 2D
        贴图还原立体包裹，必须降级为“仅供示意”，不能替换真实主图。
【六步位置】第 6 步「套图与导出」的可选增强：没有拍摄场景时补一张
        场景图/模特图，失败也不影响其余五张套图。
"""

from __future__ import annotations

import base64
import json
import math
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps, ImageStat

from app.config import get_settings
from app.services.visual_detail import build_model_detail_prompt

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


# 合成专用异常：和 AI 生图分开，路由层同样转 502，但提示词不同。
# 为什么单独一个类：合成失败通常是“抠图/定位失败”，不是上游模型/网络问题，
# 路由层要能给出可操作的提示（换一张平铺图/重新生成底图），而不是笼统的“生成失败”。
class CompositeImageError(RuntimeError):
    """商品保真合成失败（抠图/定位/尺寸异常）时抛出；路由层转 502。"""


def _border_color(image: Image.Image) -> tuple[int, int, int]:
    """取图片四边像素的中位数作为背景色估计。

    为什么不用左上角单点：平铺图常有阴影/渐变，单点可能是脏点；
    四边中位数对白底、浅灰底都稳定，且不依赖商品颜色。
    """
    width, height = image.size
    pixels = image.load()
    samples: list[tuple[int, int, int]] = []
    step = max(1, min(width, height) // 40)
    for x in range(0, width, step):
        samples.append(pixels[x, 0])
        samples.append(pixels[x, height - 1])
    for y in range(0, height, step):
        samples.append(pixels[0, y])
        samples.append(pixels[width - 1, y])
    return tuple(
        int(sorted(sample[channel] for sample in samples)[len(samples) // 2])
        for channel in range(3)
    )


def _rows_of(mask: Image.Image, box: tuple[int, int, int, int]) -> dict[int, tuple[int, int]]:
    """逐行找掩码的最左/最右像素，返回 {y: (x0, x1)}。

    用 1px 高的 crop + getbbox 代替逐像素扫描，Pillow 的 C 实现比 Python
    双层循环快一个数量级；宽/窄行由 min_width 过滤，避免噪点把行宽带偏。
    """
    left, top, right, bottom = box
    rows: dict[int, tuple[int, int]] = {}
    for y in range(top, bottom):
        row_box = mask.crop((left, y, right, y + 1)).getbbox()
        if row_box and row_box[2] - row_box[0] >= 4:
            rows[y] = (left + row_box[0], left + row_box[2] - 1)
    return rows


def _rows_of_main_run(
    mask: Image.Image, box: tuple[int, int, int, int]
) -> dict[int, tuple[int, int]]:
    """逐行只取“商品主体 run”的左右界，忽略与主体分离的细挂绳。

    与 _rows_of 的 min/max 不同：底图模特腰侧可能自带一根细挂绳/侧边线，
    min/max 会把它算进腰头端点，贴图后变成翅膀。这里先按行找连通 run，
    合并 3px 内小缝，再丢掉宽度不到本行最大 run 15% 的细 run。
    商品左右两片蕾丝通常都 >15%，会被保留；1–2cm 的挂绳会被丢掉。
    """
    left, top, right, bottom = box
    rows: dict[int, tuple[int, int]] = {}
    for y in range(top, bottom):
        runs: list[tuple[int, int]] = []
        start: int | None = None
        for x in range(left, right):
            if mask.getpixel((x, y)) > 0:
                if start is None:
                    start = x
            elif start is not None:
                runs.append((start, x - 1))
                start = None
        if start is not None:
            runs.append((start, right - 1))
        if not runs:
            continue
        merged: list[tuple[int, int]] = []
        for run_left, run_right in runs:
            if merged and run_left - merged[-1][1] <= 3:
                merged[-1] = (merged[-1][0], run_right)
            else:
                merged.append((run_left, run_right))
        max_width = max(r - l for l, r in merged)
        kept = [(l, r) for l, r in merged if r - l >= max(4, max_width * 0.15)]
        if kept:
            rows[y] = (kept[0][0], kept[-1][1])
    return rows


def _smooth_rows(
    rows: dict[int, tuple[int, int]], window: int = 7
) -> dict[int, tuple[int, int]]:
    """对逐行左右边界做中值平滑，去掉单行噪点/镂空造成的锯齿。"""
    ordered = sorted(rows)
    smoothed: dict[int, tuple[int, int]] = {}
    half = window // 2
    for index, y in enumerate(ordered):
        segment = [rows[key] for key in ordered[max(0, index - half) : index + half + 1]]
        smoothed[y] = (
            int(sorted(item[0] for item in segment)[len(segment) // 2]),
            int(sorted(item[1] for item in segment)[len(segment) // 2]),
        )
    return smoothed


def _main_row_band(
    rows: dict[int, tuple[int, int]], ratio: float = 0.12
) -> dict[int, tuple[int, int]]:
    """只保留商品主体的连续行带，切掉顶部/底部细长残片。

    为什么需要：平铺图边缘的挂绳、衣架夹、阴影会把 alpha 拉出一两条
    很窄的“竖线”；如果直接按 bbox 做行映射，这些细线会被拉成翅膀/垂片。
    做法：以最大行宽为基准，保留宽度 >= ratio 倍的行，再取这些行的
    最小/最大 y 作为主带；主带内即使有镂空行也保留，避免蕾丝断行。
    """
    if not rows:
        return {}
    max_width = max(right - left for left, right in rows.values())
    if max_width <= 0:
        return {}
    keep = [
        y
        for y, (left, right) in rows.items()
        if right - left >= max_width * ratio
    ]
    if not keep:
        return rows
    top, bottom = min(keep), max(keep)
    return {y: rows[y] for y in rows if top <= y <= bottom}


def _body_spans(base: Image.Image) -> dict[int, tuple[int, int]]:
    """逐行找“身体主体”的左右边界，用于把商品裁进身体剪影。

    为什么不用整张图的前景 bbox：手臂/背景阴影可能和躯干同色，bbox 会把
    手臂也算进去，腰头就会被拉到手臂外侧形成“翅膀”。这里每行只取
    包含画面中心的连续前景段（躯干/腿），手臂在两侧通常是独立段，会被排除。
    """
    image = base.convert("RGB")
    background = _border_color(image)
    difference = ImageChops.difference(
        image, Image.new("RGB", image.size, background)
    ).convert("L")
    body = difference.point(lambda value: 255 if value > 18 else 0)
    width, height = body.size
    pixels = body.load()
    spans: dict[int, tuple[int, int]] = {}
    center = width // 2
    for y in range(height):
        runs: list[tuple[int, int]] = []
        start: int | None = None
        for x in range(width):
            if pixels[x, y] > 0:
                if start is None:
                    start = x
            elif start is not None:
                runs.append((start, x - 1))
                start = None
        if start is not None:
            runs.append((start, width - 1))
        if not runs:
            continue
        # 皮肤高光/蕾丝网眼会在身体内部造成 1–2px 的“背景色”缝；
        # 先合并小缝，否则“包含中心的连续段”会缩成一条窄缝，反而把商品裁窄。
        merged: list[tuple[int, int]] = []
        for left, right in runs:
            if merged and left - merged[-1][1] <= 6:
                merged[-1] = (merged[-1][0], right)
            else:
                merged.append((left, right))
        runs = merged
        # 优先取包含中心的段；中心落在镂空处时取最长段。
        chosen = max(runs, key=lambda item: item[1] - item[0])
        for left, right in runs:
            if left <= center <= right:
                chosen = (left, right)
                break
        if chosen[1] - chosen[0] >= width * 0.05:
            spans[y] = chosen
    return spans


def _clamp_target_rows(
    rows: dict[int, tuple[int, int]],
    base: Image.Image,
) -> dict[int, tuple[int, int]]:
    """把目标行宽裁进身体剪影，并限制在胯宽范围内。

    两层约束：
    1. 身体剪影：每行只允许落在躯干/腿的连续段内（留 3px 羽化余量）；
    2. 胯宽：以商品最宽行作为胯宽，所有行左右端点不得超过它 5%。
    这样即使底图定位把阴影/手臂算进 mask，也不会再出现腰头外翘的翅膀。
    """
    body = _body_spans(base)
    clamped: dict[int, tuple[int, int]] = {}
    for y, (left, right) in rows.items():
        span = body.get(y)
        if span:
            # 向身体内部再让 2%：腰头端点经常正好压在手臂/胯部阴影上，
            # 不让这一步会在腰头两侧留下一个“小翅膀”状蕾丝角。
            inset = int((span[1] - span[0]) * 0.045)
            left = max(left, span[0] + inset)
            right = min(right, span[1] - inset)
        if right - left >= 4:
            clamped[y] = (left, right)
    if not clamped:
        return rows
    hip_y = max(clamped, key=lambda key: clamped[key][1] - clamped[key][0])
    hip_left, hip_right = clamped[hip_y]
    hip_center = (hip_left + hip_right) / 2
    hip_half = max(1.0, (hip_right - hip_left) / 2 * 0.94)
    return {
        y: (
            max(left, int(hip_center - hip_half)),
            min(right, int(hip_center + hip_half)),
        )
        for y, (left, right) in clamped.items()
    }


def _largest_component(
    mask: Image.Image, seed: tuple[int, int]
) -> Image.Image:
    """从种子点做 4 邻域泛洪，只保留与种子相连的掩码区域。

    为什么不用“最大连通域”：Pillow 没有现成实现，数连通域要写 BFS；
    合成场景里商品一定在画面中部，从商品中心附近取种子更简单、更稳。
    """
    component = mask.copy()
    ImageDraw.floodfill(component, seed, 128, thresh=0)
    return component.point(lambda value: 255 if value == 128 else 0)


def _seed_from_bbox(
    mask: Image.Image, box: tuple[int, int, int, int]
) -> tuple[int, int] | None:
    """在掩码 bbox 的中间行找一个真实前景像素作为泛洪种子。

    中间行可能被镂空/分割成多段，所以从中间向两侧扫描第一个前景点，
    而不是直接取 bbox 中心（蕾丝/网纱中心经常是透的）。
    """
    left, top, right, bottom = box
    middle = (top + bottom) // 2
    row = mask.crop((left, middle, right, middle + 1))
    row_box = row.getbbox()
    if not row_box:
        return None
    x0, x1 = left + row_box[0], left + row_box[2] - 1
    center = (x0 + x1) // 2
    pixels = mask.load()
    for offset in range(max(1, (x1 - x0) // 2) + 1):
        for x in (center - offset, center + offset):
            if left <= x <= right and pixels[x, middle] > 0:
                return x, middle
    return None


def _cutout_product(image: Image.Image) -> tuple[Image.Image, Image.Image]:
    """把白底/浅色底的平铺商品抠成 RGBA（RGB + 软 alpha）。

    参数：image —— 用户上传的真实平铺图（RGB）。
    返回：(rgb, alpha)；alpha 是 L 模式，0 表示背景，255 表示商品主体。
    异常：商品与背景几乎同色、找不到主体时抛 CompositeImageError。
    为什么用“与背景色的亮度差”而不是固定白底：
        上传图可能是浅灰/米白底，固定 255 会把整张图判成商品；
        先估四边背景色，再做差，能适配不同影棚底色。
    """
    source = image.convert("RGB")
    background = _border_color(source)
    difference = ImageChops.difference(
        source, Image.new("RGB", source.size, background)
    ).convert("L")
    # 10 以下视为背景噪声（JPEG 压缩/布面细毛），再线性放大到 0–255；
    # 商品边缘保留软过渡，合成时用 alpha 羽化，不会出现硬白边。
    alpha = difference.point(lambda value: 0 if value < 10 else min(255, (value - 10) * 6))
    alpha = alpha.filter(ImageFilter.MedianFilter(3))
    binary = alpha.point(lambda value: 255 if value > 36 else 0)
    box = binary.getbbox()
    if not box:
        raise CompositeImageError("无法从商品图中抠出主体，请换一张纯色底的正面平铺图")
    # 主体面积太小说明只抠到阴影/Logo 碎片；太大说明背景和商品同色。
    area = (box[2] - box[0]) * (box[3] - box[1])
    if area < source.width * source.height * 0.01:
        raise CompositeImageError("商品主体太小，请上传完整的正面平铺图")
    seed = _seed_from_bbox(binary, box)
    if seed is None:
        raise CompositeImageError("商品主体定位失败，请换一张纯色底的正面平铺图")
    component = _largest_component(binary, seed)
    alpha = ImageChops.multiply(alpha, component)
    return source, alpha


def _target_region(
    base: Image.Image, product_color: tuple[int, int, int]
) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """在 AI 底图里找“当前穿着的商品区域”，返回掩码和 bbox。

    参数：base —— 已裁成 3:4 的 AI 模特底图；product_color —— 真实商品主色。
    返回：(mask, bbox)；mask 为 L 模式，bbox 为 (left, top, right, bottom)。
    异常：定位不到/区域异常时抛 CompositeImageError。
    为什么同时排除“背景色”：
        浅色商品（如橄榄绿）和灰色影棚背景的 RGB 距离可能很小，
        只按商品色匹配会把整块背景选中；先减掉四边背景色，再按商品色匹配，
        能把“商品 vs 背景”分开。
    """
    image = base.convert("RGB")
    width, height = image.size
    background = _border_color(image)
    background_diff = ImageChops.difference(
        image, Image.new("RGB", image.size, background)
    ).convert("L")
    product_diff = ImageChops.difference(
        image, Image.new("RGB", image.size, product_color)
    ).convert("L")
    # 商品色距离 < 58 且明显不是背景（与背景差 > 18）。
    # 58 是 4733 黑蕾丝/4734 浅橄榄两组真实图的折中；再小会漏掉高光，
    # 再大会把皮肤/阴影并进来。
    close = product_diff.point(lambda value: 255 if value < 50 else 0)
    # 深色商品额外排除“暖色皮肤阴影”：黑色布料 R≈G≈B，皮肤/手臂阴影
    # 通常 R 明显大于 B；不加这一步，腰侧阴影会被当成商品，贴图后变成翅膀。
    if max(product_color) < 120:
        red, _green, blue = image.split()
        neutral = ImageChops.difference(red, blue).point(
            lambda value: 255 if value < 18 else 0
        )
        close = ImageChops.multiply(close, neutral)
    not_background = background_diff.point(lambda value: 255 if value > 18 else 0)
    mask = ImageChops.multiply(close, not_background)
    mask = mask.filter(ImageFilter.MedianFilter(5))
    # 只在下半身 ROI 找：上 15% 是腰腹/背景，下 22% 是大腿/背景；
    # 左右各留 6% 防止手臂/背景边缘被当成商品。
    mask.paste(0, (0, 0, width, int(height * 0.15)))
    mask.paste(0, (0, int(height * 0.70), width, height))
    mask.paste(0, (0, 0, int(width * 0.06), height))
    mask.paste(0, (int(width * 0.94), 0, width, height))
    box = mask.getbbox()
    if not box:
        raise CompositeImageError("底图中未找到商品区域，请先重新生成一张正面模特图")
    seed = _seed_from_bbox(mask, box)
    if seed is None:
        raise CompositeImageError("底图商品区域定位失败，请重新生成正面模特图")
    mask = _largest_component(mask, seed)
    # 先腐蚀再膨胀（形态学开运算），去掉底图自带的细挂绳/侧边细线。
    # 这些细线若留在 mask 里，会被当成腰头端点拉成“翅膀”；
    # 5px 核只吃掉 1–2px 细线，不会伤到 3cm 以上的蕾丝/腿围花边。
    mask = mask.filter(ImageFilter.MinFilter(15)).filter(ImageFilter.MaxFilter(15))
    # 再闭运算填掉商品内部的小镂空/高光洞：这些洞如果留在 mask 里，
    # 贴图时底图原本的深蓝商品会从洞里透出来，形成一块块“偏色补丁”。
    mask = mask.filter(ImageFilter.MaxFilter(21)).filter(ImageFilter.MinFilter(21))
    # 再把每一行商品左右端点之间填实：底图商品的亮面/阴影会让 mask
    # 出现大块内部空洞，贴图后底图原本的深蓝布料会从洞里透出来。
    # 只填“同一行最大连续段内部”，不会把腿/背景并进来。
    filled = Image.new("L", mask.size, 0)
    draw = ImageDraw.Draw(filled)
    for y in range(height):
        row_box = mask.crop((0, y, width, y + 1)).getbbox()
        if row_box:
            draw.line([(row_box[0], y), (row_box[2] - 1, y)], fill=255)
    mask = filled
    box = mask.getbbox()
    if not box:
        raise CompositeImageError("底图商品区域定位失败，请重新生成正面模特图")
    region_area = (box[2] - box[0]) * (box[3] - box[1])
    if region_area < width * height * 0.02:
        raise CompositeImageError("底图商品区域过小，无法合成")
    if (box[2] - box[0]) > width * 0.9 and (box[3] - box[1]) > height * 0.55:
        raise CompositeImageError("底图商品区域异常（可能把背景当成商品），请重新生成正面模特图")
    # 边缘羽化 1.2px，避免贴图边缘出现硬切线。
    return mask.filter(ImageFilter.GaussianBlur(1.2)), box


def _warp_product(
    rgb: Image.Image,
    alpha: Image.Image,
    target_rows: dict[int, tuple[int, int]],
    source_rows: dict[int, tuple[int, int]],
    size: tuple[int, int],
) -> Image.Image:
    """把平铺商品按目标行宽做圆柱投影，返回与底图同尺寸的 RGBA 图层。

    几何：平面图逐行线性拉伸会显得侧翼过宽；用 arcsin 把目标行的 u∈[-1,1]
    映射到源行的 s=arcsin(u)/(π/2)，中心展宽、两侧压缩，近似布料绕体。
    实现：Pillow MESH 把每个小四边形贴到目标四边形，避免 Python 逐像素循环。
    """
    target_ys = sorted(target_rows)
    source_ys = sorted(source_rows)
    if not target_ys or not source_ys:
        raise CompositeImageError("商品行宽数据为空，无法合成")
    target_top, target_bottom = target_ys[0], target_ys[-1]
    source_top, source_bottom = source_ys[0], source_ys[-1]

    def source_row_for(target_y: int) -> tuple[int, int]:
        # 垂直方向线性映射：底图腰头到裆部的行区间，对应平铺图商品的行区间。
        ratio = (target_y - target_top) / max(1, target_bottom - target_top)
        source_y = round(source_top + ratio * (source_bottom - source_top))
        source_y = min(max(source_y, source_top), source_bottom)
        # 平铺图可能有断行（腰带/镂空），取最近的有效行，避免空洞。
        nearest = min(source_ys, key=lambda value: abs(value - source_y))
        return source_rows[nearest]

    def source_x(
        target_x: int,
        target_left: int,
        target_right: int,
        source_left: int,
        source_right: int,
    ) -> int:
        # 目标行内归一化 u，再 arcsin 映射到源行：中心展宽、两侧压缩。
        target_center = (target_left + target_right) / 2
        target_half = max(1.0, (target_right - target_left) / 2)
        source_center = (source_left + source_right) / 2
        source_half = max(1.0, (source_right - source_left) / 2)
        u = max(-1.0, min(1.0, (target_x - target_center) / target_half))
        return round(source_center + math.asin(u) / (math.pi / 2) * source_half)

    mesh: list[
        tuple[
            tuple[int, int, int, int],
            tuple[int, int, int, int, int, int, int, int],
        ]
    ] = []
    columns = 16
    step = max(1, len(target_ys) // 48)
    for index in range(0, len(target_ys) - 1, step):
        top_y = target_ys[index]
        bottom_y = target_ys[min(index + step, len(target_ys) - 1)]
        if bottom_y <= top_y:
            continue
        top_left, top_right = target_rows[top_y]
        bottom_left, bottom_right = target_rows[bottom_y]
        source_top_row = source_row_for(top_y)
        source_bottom_row = source_row_for(bottom_y)
        ratio_top = (top_y - target_top) / max(1, target_bottom - target_top)
        ratio_bottom = (bottom_y - target_top) / max(1, target_bottom - target_top)
        source_top_y = round(source_top + ratio_top * (source_bottom - source_top))
        source_bottom_y = round(source_top + ratio_bottom * (source_bottom - source_top))
        for column in range(columns):
            top_x0 = top_left + (top_right - top_left) * column / columns
            top_x1 = top_left + (top_right - top_left) * (column + 1) / columns
            bottom_x0 = bottom_left + (bottom_right - bottom_left) * column / columns
            bottom_x1 = bottom_left + (bottom_right - bottom_left) * (column + 1) / columns
            source_top_x0 = source_x(int(top_x0), top_left, top_right, *source_top_row)
            source_top_x1 = source_x(int(top_x1), top_left, top_right, *source_top_row)
            source_bottom_x0 = source_x(
                int(bottom_x0), bottom_left, bottom_right, *source_bottom_row
            )
            source_bottom_x1 = source_x(
                int(bottom_x1), bottom_left, bottom_right, *source_bottom_row
            )
            # 高腰/侧拼款经身体剪影裁剪后，个别行可能只剩 1–2px；
            # MESH 的零宽四边形会让 Pillow 除零，直接跳过这一格。
            if (
                int(top_x1) <= int(top_x0)
                or int(bottom_x1) <= int(bottom_x0)
                or source_top_x1 <= source_top_x0
                or source_bottom_x1 <= source_bottom_x0
            ):
                continue
            # quad 顺序：左上、左下、右下、右上（Pillow MESH 约定）。
            mesh.append(
                (
                    (int(top_x0), top_y, int(top_x1), bottom_y),
                    (
                        source_top_x0,
                        source_top_y,
                        source_bottom_x0,
                        source_bottom_y,
                        source_bottom_x1,
                        source_bottom_y,
                        source_top_x1,
                        source_top_y,
                    ),
                )
            )
    rgba = rgb.convert("RGBA")
    rgba.putalpha(alpha)
    try:
        return rgba.transform(
            size, Image.Transform.MESH, mesh, resample=Image.Resampling.BILINEAR
        )
    except (ValueError, TypeError) as exc:
        raise CompositeImageError(f"商品贴合变换失败：{exc}") from exc


def compose_model_image(
    product_image: bytes,
    model_image: bytes,
    *,
    output_size: tuple[int, int] = (768, 1024),
) -> bytes:
    """把真实平铺商品合成到 AI 模特底图上，输出 3:4 PNG。

    参数：
        product_image —— 用户上传的真实平铺图字节；
        model_image —— 已生成的 AI 模特正面图字节（腰胯构图）；
        output_size —— 输出尺寸，默认 768×1024（3:4）。
    返回：PNG bytes。
    异常：CompositeImageError（抠图/定位/变换/编码失败），路由层转 502；
         本函数不写数据库、不写文件，成功返回字节后才由路由落盘。
    说明：
        这是 t36 原型的工程化收敛：只服务“正面平铺 + 低/中腰/丁字类简单款”，
        高腰/侧拼款仍可产出，但版型会失真，路由层必须标“仅供示意”。
    """
    try:
        source = Image.open(BytesIO(product_image))
        base = Image.open(BytesIO(model_image))
    except Exception as exc:  # Pillow 的异常类型很多，统一转可读错误
        raise CompositeImageError("商品图或底图无法读取，请重新上传/生成") from exc
    try:
        rgb, alpha = _cutout_product(source)
        # 底图统一裁成 3:4；先裁再定位，保证目标行宽和最终输出坐标系一致。
        base = ImageOps.fit(base.convert("RGB"), output_size, method=Image.Resampling.LANCZOS)
        product_color = tuple(
            int(value)
            for value in ImageStat.Stat(rgb, alpha.point(lambda v: 255 if v > 128 else 0)).median
        )
        # 黑蕾丝在棚拍图里常带一点蓝/紫反光；贴到肤色底图上会被放大成
        # 一块块偏蓝补丁。深色商品向灰度拉 65%，只改色相不改明暗纹理。
        if max(product_color) < 120:
            gray = ImageOps.grayscale(rgb).convert("RGB")
            rgb = Image.blend(rgb, gray, 0.65)
            product_color = tuple(
                int(value)
                for value in ImageStat.Stat(
                    rgb, alpha.point(lambda v: 255 if v > 128 else 0)
                ).median
            )
        target_mask, target_box = _target_region(base, product_color)
        source_box = alpha.getbbox()
        if not source_box:
            raise CompositeImageError("商品主体为空，无法合成")
        # 平铺图切掉顶部挂绳/底部阴影形成的细行，只保留商品主体行带；
        # 目标区域先按行宽去掉腰头上方的阴影/翅膀，再裁进身体剪影和胯宽。
        source_rows = _main_row_band(_rows_of(alpha, source_box), ratio=0.02)
        # 平铺图最底部常带一小截挂绳/包装线；直接映射会成为裆下垂片。
        # 只裁掉 bbox 底部 4%（约 30px），保留裆布本体。
        source_bottom_cut = source_box[3] - int((source_box[3] - source_box[1]) * 0.06)
        source_rows = {y: row for y, row in source_rows.items() if y <= source_bottom_cut}
        target_rows = _main_row_band(
            _smooth_rows(_rows_of_main_run(target_mask, target_box), window=51),
            ratio=0.20,
        )
        target_rows = _clamp_target_rows(target_rows, base)
        # 腰头最上沿/裆底最下沿各让 2–3%：底图偶尔自带细挂绳或包装线，
        # 它们与主体相连、形态学开运算不一定能吃干净；让掉最边缘几行
        # 只会少 1–2cm 花边，不会破坏腰头/腿围结构。
        if target_rows:
            top_trim = min(target_rows) + int(base.height * 0.025)
            bottom_trim = max(target_rows) - int(base.height * 0.03)
            target_rows = {
                y: row
                for y, row in target_rows.items()
                if top_trim <= y <= bottom_trim
            }
        if len(source_rows) < 8 or len(target_rows) < 8:
            raise CompositeImageError("商品或底图行宽数据不足，无法合成")
        layer = _warp_product(rgb, alpha, target_rows, source_rows, output_size)
        layer_alpha = ImageChops.multiply(layer.getchannel("A"), target_mask)
        # 贴图完成后再做一次开运算：腰头端点可能被源图尖角拉出一个
        # 横向“小翅膀”，它和主体只连一条细颈，21px 核可以剪掉；
        # 商品主体/蕾丝大面不会被剪断。
        layer_alpha = layer_alpha.filter(ImageFilter.MinFilter(21)).filter(
            ImageFilter.MaxFilter(21)
        )
        # 源图是黑蕾丝时，半透明区域会透出底图原本的深蓝商品色，看起来偏蓝。
        # 把 alpha 中段稍微抬高（不碰全透明孔洞），让真实布料盖住底图底色，
        # 同时保留蕾丝镂空；这是“颜色约束”，不是简单调色。
        layer_alpha = layer_alpha.point(
            # 源图实体像素直接盖满，只有真正的镂空孔洞保留透明；
            # 这样底图自带的深蓝商品色不会从半透明蕾丝里透出来。
            lambda value: 255 if value > 32 else value
        )
        layer.putalpha(layer_alpha)
        output = Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")
        buffer = BytesIO()
        output.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()
    except CompositeImageError:
        raise
    except Exception as exc:  # 合成失败不能把 500 抛给前端
        raise CompositeImageError(f"商品合成失败：{type(exc).__name__}") from exc


# 生图专用异常：路由层据此返回 502 + 中文提示，
# 与合规/识别的错误区分开，前端可以只提示“图像生成失败”。
class ImageEditError(RuntimeError):
    """AI 生图（换背景/全躯干模特）失败时抛出；路由层转 502 并保留已有图片。"""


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


def _build_lower_body_prompt(
    angle: int, extra: str | None, garment_type: str, *, structure: bool = False
) -> str:
    """女裤/男裤的腰胯构图提示词。

    和文胸全躯干不同：裤装不需要肩膀、肩带、领口，反而必须把
    腰头、裆部、侧缝、口袋、花边/logo 完整留在画面里；头颈肩一律不出现，
    从源头上避免“断颈/半张脸”。

    structure=True 时再追加 LOWER_STRUCTURE_PROMPT：只有高腰/侧拼等
    2D 合成高风险版型才需要“腰头高度/侧拼片/裆布”逐条约束，普通低腰款
    保持旧 prompt，避免多出来的要求改变画面风格。
    """
    is_men = garment_type == "men_panty"
    model_word = "男模" if is_men else "女模"
    if angle <= 0:
        pose = "模特正面站立，双手自然放在腰侧或插兜，重心均匀。"
    elif angle < 50:
        pose = (
            f"模特身体绕垂直轴旋转约 {angle} 度侧身（四分之三侧身），"
            "一条腿微微向前，胯部自然放松。"
        )
    else:
        pose = (
            f"模特身体绕垂直轴旋转约 {angle} 度侧身，接近侧面但不要完全转到 90 度，"
            "腰头与侧缝保持完整可见。"
        )
    base = (
        "只使用参考图里的真实商品，把它穿在真人" + model_word + "的腰胯与大腿上，"
        "生成 3:4 竖版电商“腰胯到大腿中部”裤装模特图。\n"
        "商品保真：保持参考图裤子的款式、颜色、腰头、裆部、侧缝、口袋、"
        "花边/蕾丝、可辨认的 logo/纹理不变；不得改款、改色、改纹理、加装饰。\n"
        "取景（最重要）：画面上边缘从腰头上方 5–10 cm 开始，下边缘到大腿中部；"
        "画面里只出现腰、腹、胯、大腿和自然垂下的手/前臂；"
        "绝对不要出现头部、脸、下巴、脖子、肩膀、上臂，不要断颈/断头/半张脸，"
        "不要拍到膝盖以下。\n"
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
# FAILED/CANCELED 立即报错（不重试，换背景失败通常重试也没用）；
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
        size —— 百炼尺寸串，背景用 "1K"，模特图用 "1152*1536"；
        negative_prompt —— 可选负向词，仅部分尺寸/模型支持；
        max_side —— 上传前参考图最长边，背景 1024、模特图 1280。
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


def generate_background(image_bytes: bytes, prompt: str) -> bytes:
    """
    调用万相（wan2.7-image）异步生图，把商品背景换成提示词描述的场景。

    参数：image_bytes —— 商品图；prompt —— build_prompt 的结果。
    返回：bytes，生成图（下载后的 PNG/JPEG 原始字节，1:1）。
    回退：创建失败/轮询超时（image_timeout_seconds）/任务 FAILED 都抛 ImageEditError，
          由路由层转 502，前端提示"可换一张图或稍后重试"，不影响其他五张套图。
    流程：第6步 AI 换背景（可选增强，不阻塞导出）。
    """
    return _generate_raw(image_bytes, prompt, size="1K", max_side=1024)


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
