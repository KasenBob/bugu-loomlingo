"""六步流程的派生状态（不新增表，全部从现有数据算出来）。

【输入】product 行 + db 会话（需要查 generations / product_images）。
【输出】ProductWorkflowOut：current_step、每步 status（completed/current/
        locked）与 blocking_reason、latest/active generation id、合规分、图片数。
【外部 API】无。
【失败回退】没有任何新表或迁移：老数据直接可读；active_generation_id
        悬空或指向别的商品时视为无效而不是"猜一个"，避免前端展示错版本。
【六步位置】全局：前端进度条、各写接口的 409 前置校验、导出按钮的解锁
        条件都以这里的派生结果为准（合规 2.0：第 4 步只要求无通用高风险项）。
"""

from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Generation, Product, ProductImage
from app.schemas import ProductWorkflowOut, WorkflowStepOut

# 六步的中文标题：只给界面展示用。
STEP_TITLES = {
    1: "上传并识别",
    2: "确认属性",
    3: "生成内容",
    4: "合规检查",
    5: "文案确认",
    6: "套图与导出",
}

# 与标题一一对应的稳定 key：前端路由、埋点、日志都按 key 走，
# 不要按中文标题匹配，标题以后会改。
STEP_KEYS = {
    1: "recognize",
    2: "confirm_attributes",
    3: "generate_content",
    4: "compliance",
    5: "copy_confirm",
    6: "assets",
}

# 每一步被锁时的可执行提示（"请先……"），由后端统一给，
# 避免每个页面各写一套文案、口径不一致。
STEP_BLOCKING_REASONS = {
    1: "请先上传样衣并完成识别",
    2: "请先确认全部属性",
    3: "请先生成内容",
    4: "请先完成合规检查并处理高风险项",
    5: "请先确认对外文案",
    6: "请先生成套图或上传图片",
}

# 视为"属性已确认"的状态：annotated 是历史状态，保留兼容，
# 否则老商品会突然从第 3 步退回第 2 步。
CONFIRMED_STATUSES = frozenset({"confirmed", "annotated"})


# 判断"识别是否产出过 8 项属性"：只看 items 是否存在，
# 不要求每项都有值——第 2 步本来就是让用户补空值的。
def has_recognized_attributes(product: Product) -> bool:
    """
    判断识别是否产出了 8 项属性（只认 attributes.items 是否存在）。

    参数：product —— 商品 ORM 对象，读取 attributes JSON。
    返回：bool；items 非空为 True，老数据没有 attributes 时 False。
    回退：不抛异常，缺字段一律按"未识别"处理，让第 1 步保持未完成。
    流程：第2步 属性确认（第1步的状态判断也复用它）。
    """
    attributes = product.attributes or {}
    return isinstance(attributes, dict) and bool(attributes.get("items"))


def mock_attributes_error(product: Product) -> str | None:
    """演示识别（attributes.mock=true）的兜底拦截说明；None 表示允许继续。

    确认接口已有 t113 的 409 门禁；但历史数据或脚本可能绕过确认，
    生成/导出闸门也要再查一遍，否则 mock 属性会被拿去生成并导出看似真实的文案。
    与确认接口共用 settings.allow_mock_confirm：离线演示需显式开启才放行。
    """
    attrs = product.attributes or {}
    if (
        isinstance(attrs, dict)
        and attrs.get("mock") is True
        and not get_settings().allow_mock_confirm
    ):
        return (
            "当前属性来自演示识别（mock），不能生成或导出内容，请重新识别；"
            "演示模式需显式开启 ALLOW_MOCK_CONFIRM"
        )
    return None


# 第 3 步的 409 前置校验：先要求识别完成，再要求属性确认。
# 返回可读中文原因而不是布尔值，路由层直接把它塞进 HTTPException。
def generation_ready_error(product: Product) -> str | None:
    """
    生成内容前的前置校验，返回可直接展示的中文 409 原因。

    参数：product —— 当前商品，检查识别结果与 status。
    返回：str | None；None 表示可以生成，否则是"请先……"提示。
    回退：不抛异常，调用方把返回值原样放进 HTTP 409 的 detail。
    流程：第3步 生成内容（防止跳过识别/确认）。
    """
    if not has_recognized_attributes(product):
        return "请先完成识别，确认全部属性后再生成内容"
    mock_reason = mock_attributes_error(product)
    if mock_reason:
        return mock_reason
    if product.status not in CONFIRMED_STATUSES:
        return "请先确认全部属性，再生成内容"
    return None


# "最新一版"按 created_at + id 双排序：同一秒创建的记录靠 id 兜底，
# 否则分页/刷新时最新版的判断会抖动。
def _latest_generation(db: Session, product_id: str) -> Generation | None:
    """
    取该商品最新的一条 generation（按 created_at、id 倒序）。

    参数：db —— 只读会话；product_id —— 商品 id。
    返回：Generation | None，没有生成记录时返回 None。
    回退：无异常路径，空表即 None。
    流程：第3~5步 的"最新版本"来源。
    """
    return (
        db.query(Generation)
        .filter(Generation.product_id == product_id)
        .order_by(Generation.created_at.desc(), Generation.id.desc())
        .first()
    )


# 当前生效版本：显式指定优先，未指定回落最新版。
# 悬空 id（外键 ON DELETE SET NULL 之前删除的）或跨商品 id 一律返回 None，
# 宁可让第 3 步显示"未生成"，也不把别的商品的文案当成本商品的。
def resolve_active_generation(db: Session, product: Product) -> Generation | None:
    """
    解析商品"当前生效"的文案版本。

    参数：db —— 会话；product —— 商品，读取 active_generation_id。
    返回：Generation | None；未设置 active 时回退最新一条；悬空或属于别的商品
          时返回 None（视为无效）。
    回退：不猜别的版本——宁可让前端提示"请重新生成"，也不展示错数据。
    流程：第3~5步 展示、合规、导出的统一入口。
    """
    if product.active_generation_id is None:
        return _latest_generation(db, product.id)
    generation = db.get(Generation, product.active_generation_id)
    if generation is None or generation.product_id != product.id:
        return None
    return generation


# 版本数与图片数：前端版本切换器、第 6 步解锁都要用。
def _generation_count(db: Session, product_id: str) -> int:
    """
    统计该商品已生成过多少版文案。

    参数：db —— 会话；product_id —— 商品 id。
    返回：int，至少 0。
    回退：无异常路径，空表返回 0。
    流程：第3步 生成内容（版本数展示）。
    """
    return int(
        db.query(func.count(Generation.id))
        .filter(Generation.product_id == product_id)
        .scalar()
        or 0
    )


# 图片数 = 商品图片表行数，第 6 步要求至少一张（套图或上传）。
def _images_count(db: Session, product_id: str) -> int:
    """
    统计该商品名下的图片行数（原图、套图、生成图都算）。

    参数：db —— 会话；product_id —— 商品 id。
    返回：int，至少 0。
    回退：无异常路径，空表返回 0。
    流程：第6步 套图与导出（>0 才算这一步完成）。
    """
    return int(
        db.query(func.count(ProductImage.id))
        .filter(ProductImage.product_id == product_id)
        .scalar()
        or 0
    )


# 合规 2.0：只有通用高风险(high)阻断流程；warn 提醒但可继续。
def _compliance_passed(latest: Generation | None) -> bool:
    """
    判断最近一版文案是否通过合规（无通用 high）。

    参数：latest —— 最近一版 generation，可为 None。
    返回：bool；未检查过（score 为 None）返回 False；有 checks 时按是否存在
          level=high 判断（warn 可放行）；旧数据 checks 为空时兼容按 score>=100。
    回退：不重新计算，只读存量 checks/score。
    流程：第4步 合规检查（它的完成状态决定第5步是否解锁）。
    """
    if latest is None or latest.compliance_score is None:
        return False
    checks = latest.compliance_checks or []
    if checks:
        return not any(item.get("level") == "high" for item in checks)
    return latest.compliance_score >= 100


# 状态机全部用"已完成的前置条件"推导，六个布尔值逐个与前面的与：
# step1 有识别结果；step2 属性确认；step3 有生效版本；
# step4 无通用高风险；step5 文案确认；step6 有图片。
# current_step = 第一个未完成的步骤（全完成时停在 6），
# 未完成步骤给 blocking_reason，已完成步骤的 blocking_reason 必须为 None，
# 否则前端会在绿色对勾旁边显示红字。
def build_product_workflow(db: Session, product: Product) -> ProductWorkflowOut:
    """
    把六步完成情况从现有数据派生出来，供前端进度条和各写接口共用。

    参数：db —— 会话；product —— 商品（读 status/attributes/active_generation_id）。
    返回：ProductWorkflowOut：current_step、每步 status（completed/current/locked）
          与 blocking_reason、latest/active 版本 id、合规分、图片数。
    回退：不写库、不抛异常；数据缺失时停在最早未完成的步骤，绝不跳步。
    流程：全局（第1~6步）——409 文案、按钮解锁、导出入口都以这里为准。
    """
    latest = _latest_generation(db, product.id)
    active = resolve_active_generation(db, product)
    generation_count = _generation_count(db, product.id)
    images_count = _images_count(db, product.id)

    step1 = (
        product.status == "recognized"
        or product.status in CONFIRMED_STATUSES
        or has_recognized_attributes(product)
    )
    step2 = (
        step1
        and product.status in CONFIRMED_STATUSES
        and has_recognized_attributes(product)
    )
    step3 = step2 and active is not None
    step4 = step3 and _compliance_passed(active)
    step5 = step4 and active is not None and active.content_confirmed_at is not None
    step6 = step5 and images_count > 0
    completed = [step1, step2, step3, step4, step5, step6]

    current_step = next(
        (number for number, done in enumerate(completed, start=1) if not done),
        6,
    )
    fully_completed = all(completed)
    blocking_reason = None if fully_completed else STEP_BLOCKING_REASONS[current_step]

    steps = [
        WorkflowStepOut(
            step=number,
            key=STEP_KEYS[number],
            title=STEP_TITLES[number],
            status=(
                "completed"
                if done
                else ("current" if number == current_step else "locked")
            ),
            locked=not done and number != current_step,
            completed=done,
            blocking_reason=None if done else blocking_reason,
        )
        for number, done in enumerate(completed, start=1)
    ]

    return ProductWorkflowOut(
        product_id=product.id,
        product_status=product.status,
        current_step=current_step,
        steps=steps,
        latest_generation_id=latest.id if latest else None,
        active_generation_id=active.id if active else None,
        generation_count=generation_count,
        compliance_score=active.compliance_score if active else None,
        images_count=images_count,
        blocking_reason=blocking_reason,
    )
