"""业务路由总入口：样衣/图片、识别、文案生成、合规、套图/长图、标注、评测。

【职责】
把 HTTP 请求翻译成“角色与归属校验 + services 调用 + 数据库读写”；
本文件不实现识别/生成/合规/绘图算法，算法都在 services/ 里。

【被谁调用】
main.py `app.include_router(router)`，统一前缀 /api/v1；
前端 apps/web 的 api 客户端、tests/ 的接口测试。

【关键数据流】
请求 → 依赖注入（get_db / get_current_user / require_roles）
→ 归属与状态校验 → services（recognize/generate/assess/build_image_set…）
→ ORM 写入 → commit → response_model 序列化；
图片类请求先落盘到 storage_dir，再把 `/media/<name>` 写进数据库。

【路由地图】
通用：POST /translate、/translate/batch、/uploads
产品与图片：GET/POST /products/{id}/images、
POST /products/{id}/image-set/generate、
POST /products/{id}/model-image/generate（实验：全躯干正面/35°/65°）、
POST /products/{id}/model-image/edit（实验：真实商品图+AI 底图多图编辑）、
PATCH /products/{id}/images/order、
GET /products/{id}/long-image.png、GET /products/{id}/images/export
样衣：POST/GET /products、GET/DELETE /products/{id}、GET /products/{id}/workflow、
PATCH /products/{id}/active-generation、/attributes、/size-chart、
POST /products/{id}/confirm、POST /products/{id}/recognize
生成：POST /products/{id}/generate、/generations/batch、
GET /products/{id}/generations、GET /generations/{id}/detail-page.png、
PATCH /generations/{id}/content、POST /generations/{id}/confirm
合规与导出：POST /generations/{id}/compliance、/compliance/commit、
/compliance/{rule_id}、/compliance/{rule_id}/suggest、POST /generations/{id}/export
评测：GET /eval/summary、GET /knowledge/search
标注：GET /annotations/fields、/stats、/queue、/export、
GET/PUT/POST /annotations/{product_id}、POST /annotations/{product_id}/submit、/review

【角色矩阵】
匿名：评测、知识库等只读展示；商品、图片、长图、详情页、生成历史均要求登录；
登录用户：标注读取/保存/提交；
内容写（admin/labeler/user）：识别、生成、合规、套图、文案导出；
仅 admin：删除样衣；标注复核：reviewer/admin。
为什么 reviewer 不在内容写角色里：复核是独立质量门，避免既当运动员又当裁判。

【状态机】
Product.status：draft（刚建）→ recognized（已识别）→ confirmed（属性已确认）；
提交标注时置为 annotated（标注旁路，不参与六步主流程）。
Generation：生成后可改稿；content_confirmed_at 为空=未确认；改文案会清空确认。
active_generation_id：用户显式选中的当前版本；套图、确认、导出、工作流都以它为准，
为空时 resolve_active_generation 回退到最新一版。

【404 / 409 / 401 / 403 语义】
401：未登录或凭证失效；403：已登录但角色不够、账号停用、自我操作保护；
404：资源不存在，或“无权知道存在”（他人样衣/生成记录统一 404，防枚举）；
409：业务前置未满足（未识别、未确认、未过合规、版本不是 active、重复提交）。

【事务边界】
写接口在业务校验全部通过后 commit。
- 普通生成/套图：先把文件写入 storage_dir，再 commit；commit 失败 rollback
  并删除本次新文件（套图还会保留旧套图，不会出现“新记录没了、旧图也没了”）。
- model-image/generate：先锁样衣行并按 +3 预检 20 张，再顺序生成/裁切 3 张；
  单张失败只写 warning，成功几张落盘几张；三张全失败才 502，已有套图不动。
- model-image/edit：先锁样衣行按 +1 预检 20 张，多图编辑成功后才
  落盘 + commit；合成失败 502 不写库，已有套图/长图链路都不受影响。
- 删除类先 commit 再删文件（数据库为准）；批量生成用独立 Session，主请求只汇总结果。

【分页/排序】列表用固定上限（50/20/100/200）而非游标分页，演示场景足够；
套图按 sort_order：上传图从 0 开始，AI 套图从 5 开始，长图/zip 都按此顺序。

【六步位置】完整承载第 1–6 步与标注/评测旁路；步骤派生在 services/workflow.py。
"""
from __future__ import annotations

import hashlib
import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Response,
    UploadFile,
)
from fastapi.responses import JSONResponse
from PIL import Image
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_roles
from app.config import get_settings
from app.db import SessionLocal, get_db
from app.eval.service import get_eval_summary
from app.models import (
    Annotation,
    ComplianceManualReview,
    Generation,
    Product,
    ProductImage,
    User,
)
from app.schemas import (
    ActiveGenerationUpdate,
    AnnotationOut,
    AnnotationQueueItem,
    AnnotationReview,
    AnnotationSave,
    AnnotationStats,
    AnnotationSubmit,
    AttributeUpdate,
    AutoEvidenceOut,
    AutoEvidenceRequest,
    BatchDeleteFailure,
    BatchDeleteOut,
    BatchDeleteRequest,
    BatchGenerateRequest,
    BatchGenerationError,
    BatchGenerationOut,
    ComplianceCheck,
    ComplianceCommit,
    ComplianceFixSuggestion,
    ComplianceFixSuggestionRequest,
    ComplianceOut,
    ContentUpdate,
    ExportRequest,
    GenerateRequest,
    GenerationOut,
    ImageOrderUpdate,
    ImageSetRequest,
    ManualReviewAction,
    ManualReviewCreate,
    ManualReviewOut,
    ModelDetailPolicy,
    ModelEditOut,
    ModelImageOut,
    ModelImageRequest,
    PlatformComplianceCheck,
    ProductCreate,
    ProductImageOut,
    ProductOut,
    ProductUpdate,
    ProductWorkflowOut,
    SizeChartUpdate,
    TranslateBatchOut,
    TranslateBatchRequest,
    TranslateOut,
    TranslateRequest,
    UploadOut,
)
from app.services import visual_detail
from app.services.annotation import (
    AnnotationPermissionError,
    annotation_fields_for,
    fields_for,
    normalize_labels,
    progress,
    submitted_jsonl,
    upsert_annotation,
    validate_for_submit,
    validate_option_values,
    validate_structured_fields,
)
from app.services.auto_evidence import (
    AutoEvidenceError,
    auto_analyze_product,
    run_auto_evidence_for_product,
)
from app.services.compliance_llm import (
    RULE_SPECS,
    assess_compliance,
    assess_single,
    score_checks,
)
from app.services.content import (
    DEFAULT_MEN_SIZE_CHART,
    DEFAULT_SIZE_CHART,
    DEFAULT_WOMEN_SIZE_CHART,
    build_listing,
)
from app.services.detail_page import build_detail_page
from app.services.export import build_export, build_image_set_export
from app.services.image_edit import (
    generate_model_images,
    model_shots_for,
)
from app.services.image_normalize import normalize_square
from app.services.image_set import build_image_set
from app.services.llm import CopyGenerationError, suggest_compliance_fix, translate_text
from app.services.long_image import build_ordered_long_image
from app.services.media import resolve_media_path
from app.services.model_edit import ModelEditError, edit_model_image
from app.services.platform_rules import (
    evaluate_platform_rules,
    is_platform_rule,
    platform_rule_ids,
)
from app.services.rate_limit import check_ai_rate_limit
from app.services.recognition import RecognitionError, recognize
from app.services.retrieval import retrieve_for_product, search_knowledge
from app.services.workflow import (
    build_product_workflow,
    generation_ready_error,
    mock_attributes_error,
    resolve_active_generation,
)

logger = logging.getLogger(__name__)


def _size_chart_columns(garment_type: str) -> tuple[str, str]:
    """返回该品类尺码表需要的两个量体列：裤装腰围/臀围，文胸下胸围/胸围。"""
    return (
        ("waist", "hip")
        if garment_type in {"women_panty", "men_panty"}
        else ("underbust", "bust")
    )


def _has_complete_size_chart(product: Product) -> bool:
    """判断 Product.attributes 里是否已有至少一行完整尺码表。

    只要求“尺码 + 当前品类两列”齐全；半张表（如只有尺码没腰围）视为没有，
    由调用方补默认表，避免生成内容时悄悄回落默认值造成前后不一致。
    """
    attrs = product.attributes if isinstance(product.attributes, dict) else {}
    rows = attrs.get("size_chart")
    if not isinstance(rows, list):
        return False
    keys = ("size", *_size_chart_columns(getattr(product, "garment_type", "bra")))
    for row in rows:
        if not isinstance(row, dict):
            continue
        if all(str(row.get(key, "")).strip() for key in keys):
            return True
    return False


def _ensure_size_chart(product: Product) -> bool:
    """没有合法尺码表时写入该品类默认表；已有用户数据绝不覆盖。

    返回是否写入了默认表，调用方负责 commit。确认属性与生成内容前都调用，
    保证“第 2 步看到的表 / 生成内容 / 长图 / CSV”读的是同一份持久化数据。
    """
    if _has_complete_size_chart(product):
        return False
    garment_type = getattr(product, "garment_type", "bra")
    default = (
        DEFAULT_MEN_SIZE_CHART
        if garment_type == "men_panty"
        else DEFAULT_WOMEN_SIZE_CHART
        if garment_type == "women_panty"
        else DEFAULT_SIZE_CHART
    )
    attrs = dict(product.attributes or {})
    attrs["size_chart"] = [dict(row) for row in default]
    product.attributes = attrs
    return True


router = APIRouter(prefix="/api/v1")
settings = get_settings()

# 白名单只决定“允许尝试解码”，真正的图片校验在 _validate_image；
# 像素上限防解压炸弹，10MB 上限防大文件占满请求体。
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000

# 角色矩阵：内容写 = 管理员/标注员/卖家；复核员只做标注复核，不写内容。
# require_uploader 与 require_content_editor 当前取值相同，分开命名是为了
# 以后可以单独收紧“上传图片”的权限而不影响文案生成。
CONTENT_WRITE_ROLES = ("admin", "labeler", "user")
require_content_editor = require_roles(*CONTENT_WRITE_ROLES)
require_uploader = require_roles("admin", "labeler", "user")
# t89：人工复核确认与标注复核同权限，普通卖家不能自己确认平台规则。
require_manual_reviewer = require_roles("admin", "labeler", "reviewer")


def _assert_product_access(product: Product | None, user: User | None) -> None:
    """普通卖家只能访问自己的样衣。

    为什么用 404 而不是 403：403 等于告诉对方“这个 id 存在但不给你看”，
    可以被用来枚举他人样衣；统一 404 让“不存在”和“无权限”不可区分。
    管理员/标注员/复核员不受 owner 限制，便于代运营和标注。
    """
    if product is None:
        return
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录")
    if user.role == "user" and product.owner_id != user.id:
        raise HTTPException(status_code=404, detail="样衣不存在")


def _product_for_user(product: Product, user: User | None) -> ProductOut:
    """按角色脱敏卖家联系方式：labeler/reviewer 只需要看样衣与合规事实。"""
    data = ProductOut.model_validate(product)
    if user is not None and user.role in {"labeler", "reviewer"}:
        data.contact_name = None
        data.contact_phone = None
        data.contact_email = None
        data.contact_address = None
    return data


def _assert_generation_access(
    generation: Generation | None, user: User | None
) -> None:
    """生成记录的归属校验：普通卖家只能访问自己样衣下的文案。

    参数:
        generation: 已查出的 ORM 记录（不会为 None，调用方先判 404）；
        user: 当前用户，可为 None（匿名）。
    """
    if generation is None:
        return
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录")
    if user.role != "user":
        return
    product = generation.product
    if product is None or product.owner_id != user.id:
        raise HTTPException(status_code=404, detail="生成记录不存在")


# ==================== 生成文案就绪闸门（t115） ====================
STALE_FACTS_HASH = "stale"


def _product_facts_hash(product: Product) -> str:
    """商品事实指纹：标题 + 品类 + attributes（含尺码/面料/洗护）。

    只纳入会进入文案/尺码表/导出的事实，不纳入卖家联系方式/价格等
    可由平台规则单独重判的字段；这些字段的变化走规则重检，不等同于
    “文案里的尺码与商品不一致”。
    """
    facts = {
        "title": product.title or "",
        "garment_type": getattr(product, "garment_type", "bra") or "bra",
        "attributes": product.attributes or {},
    }
    encoded = json.dumps(facts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _generation_content_hash(content: dict | None) -> str:
    """当前文案内容的指纹；合规快照以它为准判断“报告是否还是这一版”。

    只哈希 generation.content 本身（标题/描述/卖点/尺码/面料等），
    不包含模型/成本/时间等元数据；中文与键顺序通过 sort_keys 稳定化，
    确保同一个 dict 在任何进程/请求里得到同一 hash。
    """
    encoded = json.dumps(
        content or {}, sort_keys=True, ensure_ascii=False, default=str
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _normalize_compliance_snapshot(
    generation: Generation, result: dict
) -> tuple[dict, datetime]:
    """把 assess_compliance 的结果整理成可 JSONB 落库的完整快照。

    参数:
        generation: 结论所属的生成版本；
        result: 合规服务返回的报告（真实报告含 counts/warnings/checked_at，
            测试替身可能省略部分字段）。
    返回:
        (report, checked_at)：report 中 checked_at 统一为 ISO 字符串，
        便于 JSONB 序列化；checked_at 为带时区的 datetime 供列存储。
    回退:
        缺失的 counts/warnings/export_allowed 从 checks 推导；它们只是同一份
        checks 的汇总，不重新跑规则，因此仍保持“同一合规结果”。
    """
    checks = [dict(item) for item in (result.get("checks") or [])]
    counts = result.get("counts")
    if not isinstance(counts, dict):
        counts = {"pass": 0, "warn": 0, "high": 0}
        for item in checks:
            level = item.get("level")
            if level in counts:
                counts[level] += 1
    warnings = result.get("warnings")
    if warnings is None:
        warnings = [dict(item) for item in checks if item.get("level") == "warn"]
    checked_value = result.get("checked_at")
    if isinstance(checked_value, datetime):
        checked_at = checked_value
    elif isinstance(checked_value, str):
        try:
            checked_at = datetime.fromisoformat(checked_value)
        except ValueError:
            checked_at = datetime.now(UTC)
    else:
        checked_at = datetime.now(UTC)
    if checked_at.tzinfo is None:
        checked_at = checked_at.replace(tzinfo=UTC)
    report = dict(result)
    report.update(
        {
            "generation_id": generation.id,
            "score": int(result.get("score") or 0),
            "export_allowed": counts.get("high", 0) == 0,
            "counts": counts,
            "checks": checks,
            "warnings": warnings,
            "checked_at": checked_at.isoformat(),
        }
    )
    return report, checked_at


def _store_generation_compliance(generation: Generation, result: dict) -> None:
    """把一次 assess_compliance 结果连同内容 hash/检查时间/完整报告写回版本。

    所有会改变合规结论的入口（检查、提交、改稿、闸门补检）都必须经由这里，
    避免只更新 score/checks 而留下“报告对应旧正文”的半状态。
    """
    report, checked_at = _normalize_compliance_snapshot(generation, result)
    generation.compliance_score = report["score"]
    generation.compliance_checks = report["checks"]
    generation.compliance_report = report
    generation.compliance_checked_at = checked_at
    generation.compliance_content_hash = _generation_content_hash(generation.content)


def _compliance_snapshot_is_current(generation: Generation) -> bool:
    """判断已保存的合规快照是否可直接复用。

    必须同时满足：有完整报告与检查时间、记录的内容 hash 等于当前正文、
    报告属于当前 generation、报告的 checks/score 与版本上的冗余列一致。
    缺任一项都视为缺失/过期，由调用方重新 assess 并落库；不会回退到
    另一套本地规则重算。
    """
    report = generation.compliance_report
    if not isinstance(report, dict):
        return False
    if generation.compliance_checks is None or generation.compliance_checked_at is None:
        return False
    if generation.compliance_content_hash != _generation_content_hash(generation.content):
        return False
    if report.get("generation_id") != generation.id:
        return False
    if not report.get("checked_at"):
        return False
    if report.get("checks") != generation.compliance_checks:
        return False
    return report.get("score") == generation.compliance_score


def _ensure_generation_compliance(db: Session, generation: Generation) -> dict:
    """闸门复用的唯一合规入口：快照有效就读取，缺失/过期才重跑 assess。

    为什么在闸门里补检并 commit：旧数据、改稿后 recheck=false、或合规列被
    人工/迁移改动时，版本上可能只有旧分甚至没有明细；如果各入口各自决定
    “要不要算”，就会再次出现检查弹窗与导出报告不一致。这里统一落库，
    后续确认/套图/长图/模特/导出拿到的是同一份报告。
    """
    if not _compliance_snapshot_is_current(generation):
        result = assess_compliance(generation)
        _store_generation_compliance(generation, result)
        db.commit()
        db.refresh(generation)
    return generation.compliance_report or {}


def _revoke_manual_reviews(generation: Generation, reason: str) -> None:
    """内容/商品事实变化后，旧的人工复核确认立即作废（保留审计字段）。"""
    reviews = (
        generation.manual_reviews
        if generation.manual_reviews is not None
        else []
    )
    for review in reviews:
        if review.status == "confirmed":
            review.status = "revoked"
            review.revoked_by = "system:content-changed"
            review.revoked_at = datetime.now(UTC)
            review.review_note = reason


def _invalidate_generation_content(generation: Generation) -> None:
    """改稿：旧确认、旧合规分/明细、旧人工复核全部失效。

    不在这里重算；调用方会在同一事务里重新 assess，避免出现
    “旧分仍可被确认/导出”的中间态。
    """
    generation.content_confirmed_at = None
    generation.compliance_score = None
    generation.compliance_checks = None
    generation.compliance_content_hash = None
    generation.compliance_checked_at = None
    generation.compliance_report = None
    _revoke_manual_reviews(generation, "文案已修改，原人工复核确认失效，请重新确认")


def _mark_generations_stale(db: Session, product: Product, reason: str) -> None:
    """商品事实（属性/尺码/标题/品类）变化后，让该商品所有旧文案失效。"""
    generations = (
        db.query(Generation).filter(Generation.product_id == product.id).all()
    )
    for generation in generations:
        generation.content_confirmed_at = None
        generation.compliance_score = None
        generation.compliance_checks = None
        generation.compliance_content_hash = None
        generation.compliance_checked_at = None
        generation.compliance_report = None
        generation.facts_hash = STALE_FACTS_HASH
        _revoke_manual_reviews(generation, reason)


def _build_platform_report(
    db: Session, generation: Generation, content: dict
) -> dict:
    """计算 TikTok 平台参考报告（不参与导出/流程闸门）。

    evaluate_platform_rules 只负责规则；人工确认状态在这里用 ORM 记录覆盖，
    供“平台参考”页面/导出 manifest 展示。报告永远 reference_only=True，
    其 platform_export_allowed 只是平台口径参考，绝不改通用 export_allowed。
    """
    product = generation.product
    snapshot = Generation(
        id=generation.id,
        product_id=generation.product_id,
        platform=generation.platform,
        language=generation.language,
        variant=generation.variant,
        market_region=(
            generation.market_region
            or getattr(product, "market_region", None)
            or "GLOBAL"
        ),
        content=content,
        compliance_score=generation.compliance_score,
        cost_cny=generation.cost_cny,
        latency_ms=generation.latency_ms,
        created_at=generation.created_at,
    )
    snapshot.product = product
    reviews = (
        db.query(ComplianceManualReview)
        .filter(ComplianceManualReview.generation_id == generation.id)
        .all()
    )
    snapshot.manual_reviews = reviews
    platform_report = evaluate_platform_rules(snapshot)
    required_manual_ids = list(platform_report.get("manual_review_rule_ids") or [])
    confirmed_ids = {
        review.rule_id
        for review in reviews
        if review.status == "confirmed"
    }
    platform_report["manual_review_confirmed"] = not required_manual_ids or set(
        required_manual_ids
    ) <= confirmed_ids
    platform_report["manual_review_pending_rule_ids"] = [
        rule_id for rule_id in required_manual_ids if rule_id not in confirmed_ids
    ]
    platform_report["manual_reviews"] = [
        {
            "id": review.id,
            "generation_id": review.generation_id,
            "rule_id": review.rule_id,
            "fields": list(review.fields or []),
            "note": review.note,
            "confirmed_by": review.confirmed_by,
            "confirmed_by_id": review.confirmed_by_id,
            "confirmed_at": (
                review.confirmed_at.isoformat() if review.confirmed_at else None
            ),
            "status": review.status,
            "revoked_by": review.revoked_by,
            "revoked_at": (
                review.revoked_at.isoformat() if review.revoked_at else None
            ),
            "review_note": review.review_note,
        }
        for review in reviews
        if review.status == "confirmed"
    ]
    platform_report["reference_only"] = True
    return platform_report


def require_generation_ready(
    db: Session,
    product: Product,
    generation: Generation | None = None,
    *,
    action: str = "image-set",
    require_confirmed: bool = True,
    content: dict | None = None,
) -> Generation:
    """所有“使用文案产物”的入口共用的就绪闸门。

    合规 2.0 校验顺序：active 版本 → 商品事实指纹（stale）→ 人工确认 →
    读取/补检当前正文的合规快照 → 通用合规无高风险项（high==0；warn 可放行）。
    快照缺失或内容 hash 不一致时调用同一个 assess_compliance 并落库，绝不
    回退到另一套本地 check_listing。TikTok 平台规则仅作参考，本闸门不读取、
    不阻断。
    图片套图、AI 模特图、产品套图导出、ZIP/文本导出都只调用这里。

    异常:
        404 由调用方先查资源；409 为任一前置条件未满足（中文可读原因）。
    """
    mock_reason = mock_attributes_error(product)
    if mock_reason:
        raise HTTPException(status_code=409, detail=mock_reason)
    active = resolve_active_generation(db, product)
    if active is None:
        raise HTTPException(status_code=409, detail="请先生成宣传内容")
    if generation is not None and generation.id != active.id:
        if action == "export":
            detail = "只能导出当前文案版本，请先切换版本"
        elif action == "confirm":
            detail = "只能确认当前文案版本，请先切换版本"
        elif action == "long-image":
            detail = "只能为当前文案版本生成长图，请先切换版本"
        else:
            detail = "只能为当前文案版本生成套图，请先切换版本"
        raise HTTPException(status_code=409, detail=detail)
    target = generation if generation is not None else active
    if target.facts_hash == STALE_FACTS_HASH or (
        target.facts_hash is not None
        and target.facts_hash != _product_facts_hash(product)
    ):
        raise HTTPException(
            status_code=409,
            detail="商品信息已变更，当前文案已失效（stale），请重新生成文案并确认",
        )
    if content is not None and content != target.content:
        # 导出 payload 覆盖正文视为一次改稿：旧确认/旧合规快照立即失效。
        # 先落正文再走确认闸门，未重新确认的覆盖稿不能带着旧报告导出。
        target.content = content
        _invalidate_generation_content(target)
    if require_confirmed and target.content_confirmed_at is None:
        detail = "请先确认对外文案后再导出" if action == "export" else "请先确认对外文案"
        raise HTTPException(status_code=409, detail=detail)
    _ensure_generation_compliance(db, target)
    checks = target.compliance_checks or []
    if any(item.get("level") == "high" for item in checks):
        # 合规 2.0：只有 high 是红线；warn 只展示不阻断。
        detail = (
            "当前合规存在高风险项，请先修复后再导出"
            if action == "export"
            else "当前文案存在合规高风险项，请先处理后再继续"
        )
        raise HTTPException(status_code=409, detail=detail)
    return target


def _validate_image(content: bytes) -> tuple[int, int]:
    """用 Pillow 真正解码一次图片，校验“内容确实是图片且不太大”，并返回宽高。

    为什么不能只看扩展名：改后缀的 HTML/压缩包也能叫 .jpg，Pillow 解码会失败；
    为什么限制像素：40MP 的图解码会吃掉数百 MB 内存，是廉价的 DoS 面。
    返回的宽高会在落 ProductImage 时写入 width_px/height_px，平台规则据此
    判断最小尺寸/方图；缺宽高的历史图片不会被猜成合格。

    返回:
        (width, height)：Pillow 报告的真实像素尺寸。

    异常:
        HTTPException(400)：不是有效图片；
        HTTPException(400)：宽×高超过 MAX_IMAGE_PIXELS。
    """
    try:
        with Image.open(BytesIO(content)) as image:
            width, height = image.size
            image.verify()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="文件内容不是有效图片") from exc
    if width * height > MAX_IMAGE_PIXELS:
        raise HTTPException(status_code=400, detail="图片像素过大，请压缩后再上传")
    return width, height



# ==================== 通用：翻译 / 上传 ====================
@router.post("/translate/batch", response_model=TranslateBatchOut)
def translate_batch(
    payload: TranslateBatchRequest,
    _: User = Depends(get_current_user),
) -> TranslateBatchOut:
    """批量翻译（最多 20 条），用线程池并发调用翻译服务。

    为什么用线程池：翻译是网络 I/O，串行 20 条会让前端等十几秒；
    单条失败只记空串并计数 failed，不让整批 500。
    返回 translations 与输入等长，前端可按位置回填。
    需要登录：翻译会消耗模型额度，不能匿名调用。
    """
    if any(len(text) > 3000 for text in payload.texts):
        raise HTTPException(status_code=422, detail="单条翻译文本不能超过 3000 字")
    def translate_one(text: str) -> tuple[str, str] | None:
        """翻译单条文本：成功返回 (译文, 模型名)，失败返回 None 由调用方统计 failed。

        保留每条的模型名：批量里可能既有模型翻译也有本地直通/失败，
        统一写 model="batch"、mock=False 会掩盖“其实没调模型”的降级情况。
        """
        try:
            return translate_text(text, payload.target_language)
        except CopyGenerationError:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(translate_one, payload.texts))
    translations = [item[0] if item else "" for item in results]
    failed = sum(1 for item in results if item is None or not item[0])
    models = {item[1] for item in results if item is not None and item[1] != "local"}
    model = next(iter(models)) if models else "local"
    return TranslateBatchOut(
        translations=translations,
        target_language=payload.target_language,
        model=model,
        mock=not models,
        failed=failed,
    )


@router.post("/translate", response_model=TranslateOut)
def translate(
    payload: TranslateRequest,
    _: User = Depends(get_current_user),
) -> TranslateOut:
    """单条翻译；翻译服务失败时返回 502，由前端提示稍后重试。

    model=="local" 表示走本地模板（未配置 DeepSeek Key 时的兜底），
    此时 mock=True，前端应提示“机器翻译草稿”。
    需要登录：翻译会消耗模型额度，不能匿名调用。
    """
    try:
        text, model = translate_text(payload.text, payload.target_language)
    except CopyGenerationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return TranslateOut(
        text=text,
        target_language=payload.target_language,
        model=model,
        mock=model == "local",
    )


@router.post("/uploads", response_model=UploadOut)
def upload_image(
    file: UploadFile = File(...),
    _user: User = Depends(require_uploader),
) -> UploadOut:
    """上传图片：校验扩展名、大小，再生成随机文件名落盘。

    安全考虑：文件名用 uuid 而不是用户原名，避免路径穿越和覆盖；
    先 read(MAX+1) 再判断，能识别“声明很小实际很大”的流；
    真正的内容校验交给后续 _validate_image 或 Pillow。

    异常:
        400：扩展名不在白名单；413：超过 10MB。
    返回:
        UploadOut：url 可直接用于 <img src> 或写入样衣 image_url。
    """
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="只支持 JPG / PNG / WebP")

    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="图片不能超过 10MB")
    _validate_image(content)

    filename = f"{uuid4().hex}{suffix}"
    directory = Path(settings.storage_dir)
    directory.mkdir(parents=True, exist_ok=True)
    # 原图按原格式保留；另存一份 1:1 规范化图作为 image_url 使用。
    (directory / filename).write_bytes(content)
    normalized, width, height = normalize_square(content)
    normalized_name = f"{uuid4().hex}.jpg"
    normalized_dir = directory / "normalized"
    normalized_dir.mkdir(parents=True, exist_ok=True)
    (normalized_dir / normalized_name).write_bytes(normalized)
    return UploadOut(
        url=f"/media/normalized/{normalized_name}",
        original_url=f"/media/{filename}",
        filename=filename,
        width=width,
        height=height,
    )



# ==================== 产品与图片：上传、套图、长图、导出 ====================
@router.get("/products/{product_id}/images", response_model=list[ProductImageOut])
def list_product_images(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[ProductImage]:
    """读取某样衣的套图，按 sort_order、创建时间排序。

    商品数据含卖家资料与图片，统一要求登录；普通卖家仍受
    _assert_product_access 限制，看不到他人样衣。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    return (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )


@router.post(
    "/products/{product_id}/images", response_model=ProductImageOut, status_code=201
)
def add_product_image(
    product_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> ProductImage:
    """手工追加一张套图（不经过 AI 生成）。

    顺序：先写文件，再插数据库；commit 失败时 rollback 并删除刚写的文件，
    避免磁盘留下数据库不知道的孤儿文件。
    上限 20 张是产品约束，防止长图/zip 过大。

    异常:
        404 样衣不存在；400 文件无效/超过 20 张；413 文件过大。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="只支持 JPG / PNG / WebP")
    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="图片不能超过 10MB")
    width, height = _validate_image(content)
    rows = db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    if len(rows) >= 20:
        raise HTTPException(status_code=400, detail="单款套图最多 20 张")
    next_order = max((item.sort_order for item in rows), default=-1) + 1

    directory = Path(settings.storage_dir) / "sets" / product_id
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}{suffix}"
    target = directory / filename
    target.write_bytes(content)
    normalized, nwidth, nheight = normalize_square(content)
    normalized_name = f"{uuid4().hex}.jpg"
    normalized_dir = directory / "normalized"
    normalized_dir.mkdir(parents=True, exist_ok=True)
    (normalized_dir / normalized_name).write_bytes(normalized)
    image = ProductImage(
        id=str(uuid4()),
        product_id=product_id,
        image_url=f"/media/sets/{product_id}/normalized/{normalized_name}",
        original_url=f"/media/sets/{product_id}/{filename}",
        filename=file.filename or filename,
        kind="upload",
        source="upload",
        sort_order=next_order,
        width_px=nwidth,
        height_px=nheight,
    )
    db.add(image)
    try:
        db.commit()
    except Exception:
        # 插入失败时回滚数据库并删除刚写的文件，避免磁盘留下数据库不认识的文件。
        db.rollback()
        target.unlink(missing_ok=True)
        raise
    db.refresh(image)
    return image


def _persist_model_images(
    db: Session, product_id: str, shots: list[tuple[str, bytes]]
) -> list[ProductImage]:
    """一次落盘并插入多张 AI 模特图，整个批次只提交一次。

    调用方必须已经持有样衣行锁并完成容量校验；本函数不再单独 commit 每张图，
    避免锁在插入第一张后被提前释放。任一张写盘/入库失败时，回滚事务并删除
    本次已写文件，不留下数据库不认识的孤儿图。
    """
    directory = Path(settings.storage_dir) / "models" / product_id
    directory.mkdir(parents=True, exist_ok=True)
    rows = db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    next_order = max((item.sort_order for item in rows), default=-1) + 1
    written: list[Path] = []
    images: list[ProductImage] = []
    try:
        for offset, (shot_key, data) in enumerate(shots):
            filename = f"{uuid4().hex}.png"
            target = directory / filename
            target.write_bytes(data)
            written.append(target)
            with Image.open(BytesIO(data)) as rendered:
                width, height = rendered.size
            image = ProductImage(
                id=str(uuid4()),
                product_id=product_id,
                image_url=f"/media/models/{product_id}/{filename}",
                filename=f"ai-model-{shot_key}.png",
                kind="model",
                source="ai",
                sort_order=next_order + offset,
                width_px=width,
                height_px=height,
            )
            db.add(image)
            images.append(image)
        db.commit()
        for image in images:
            db.refresh(image)
        return images
    except Exception:
        db.rollback()
        for target in written:
            target.unlink(missing_ok=True)
        raise


def _persist_model_image(
    db: Session, product_id: str, shot_key: str, data: bytes
) -> ProductImage:
    """单张兼容包装；实际仍走批量落盘/单次提交。"""
    return _persist_model_images(db, product_id, [(shot_key, data)])[0]

# 实验入口：不并入 5 张标准套图主流程，也不替换真实主图。
# t20 结论：正面全躯干可靠；35°/65° 侧身能转但角度不可控，需要多采样人工挑；
# 90°/背面必须补背面参考图，本次不生成。接口强制 review_required=True。
MODEL_REVIEW_WARNING = (
    "侧身角度为模型近似值，可能需多生成一次人工挑选；"
    "背面/90° 需补背面参考图，本次不生成。"
)
MODEL_LOWER_REVIEW_WARNING = (
    "裤装为腰胯/大腿中部构图（画面无头/脸/颈/肩），"
    "请人工复核腰头、裆部、侧缝、花边/logo 是否保留、是否被重绘。"
)
MODEL_DETAIL_FALLBACK_WARNING = "装饰归属未识别，需人工复核。"
MODEL_FRONT_DETAIL_WARNING = "正面装饰需人工比对是否保留/是否新增。"
# 高腰/侧拼款的 AI 模特图只说“结构可能走形”，不能说“保真”：
# t47 原型里即使追加了结构条款，腰头仍会被画到肚脐下方，裤型也会变成高叉，
# 所以这类图只能当氛围图/详情页辅助图，不能替换真实主图或当规格图用。
MODEL_STRUCTURE_REVIEW_WARNING = (
    "该款为高腰/侧拼版型：AI 模特图的腰头高度、侧拼片宽度可能走形，"
    "仅作氛围图，不能作为主图或规格图；请人工比对腰头位置与两侧拼片。"
)


def analyze_details_safe(image_url: str | None) -> dict[str, Any]:
    """
    路由层的视觉细节识别入口：包一层模块调用，方便测试替换。

    参数：image_url —— 主图路径/URL。
    返回：visual_detail.analyze_details_safe 的 dict（失败时 fallback=True）。
    为什么包一层：单测可以 patch app.routes.analyze_details_safe，
    也可以在 visual_detail 模块内 patch analyze_details，两种方式都生效。
    """
    return visual_detail.analyze_details_safe(image_url)


def _detail_policy_summary(analysis: dict[str, Any]) -> ModelDetailPolicy:
    """
    把视觉识别的完整结果压缩成响应里的 detail_policy 摘要。

    参数：analysis —— analyze_details_safe 的返回（可能是 fallback）。
    返回：ModelDetailPolicy，只保留布尔开关、背面类型 key、置信度。
    回退：字段缺失/类型异常按空值处理，保证生图响应不被识别结果拖垮。
    """
    back_only_types = sorted(
        {
            str(item.get("type"))
            for item in analysis.get("back_only_details") or []
            if isinstance(item, dict) and item.get("type")
        }
    )
    return ModelDetailPolicy(
        has_front_decoration=bool(analysis.get("has_front_decoration")),
        has_front_logo=bool(analysis.get("has_front_logo")),
        back_only_types=back_only_types,
        confidence=float(analysis.get("confidence") or 0.0),
    )


def _detail_warning(analysis: dict[str, Any]) -> str:
    """
    按识别结果追加人工复核提示；识别失败/低置信/正面有装饰时不能静默。

    参数：analysis —— analyze_details_safe 的返回。
    返回：str，空串表示无需追加；否则是拼在角度 warning 后面的中文提示。
    """
    if analysis.get("fallback"):
        return MODEL_DETAIL_FALLBACK_WARNING
    confidence = float(analysis.get("confidence") or 0.0)
    if analysis.get("has_front_decoration") or confidence < 0.7:
        return MODEL_FRONT_DETAIL_WARNING
    return ""


def _structure_warning(product: Product) -> tuple[str, bool]:
    """判断女裤是否属于“高腰/侧拼”等 2D 合成高风险版型。

    参数：product —— 已确认归属的样衣。
    返回：(warning, applicable)；
        applicable=False 表示暂不支持合成，路由直接返回 422，不生成、不写库、不占容量。
    为什么从标题+属性一起判断：
        老数据/手工建款不一定填齐 attributes.items，标题里常直接写“高腰”；
        两侧都看，避免漏标后静默把失真图当正式图。
    """
    attributes = product.attributes if isinstance(product.attributes, dict) else {}
    items = attributes.get("items")
    values = items.values() if isinstance(items, dict) else []
    evidence = " ".join(
        [product.title or "", *(str(value) for value in values if value)]
    )
    risky = any(
        term in evidence for term in ("高腰", "侧拼", "拼接", "塑形", "收腹", "束腰")
    )
    if risky:
        message = (
            "该款可能不适用合成（高腰/侧拼等版型），仅供示意；"
            "实验合成，商品结构需人工复核，不能替换真实主图。"
        )
        return message, False
    message = (
        "实验合成，商品结构需人工复核；高腰/侧拼款可能失真，"
        "只能作为详情页/氛围图，不能替换真实主图。"
    )
    return message, True


@router.post(
    "/products/{product_id}/model-image/generate",
    response_model=ModelImageOut,
    status_code=201,
)
def generate_product_model_image(
    product_id: str,
    payload: ModelImageRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> ModelImageOut:
    """一次生成固定 3 张“AI 模特图”（正面/约 35°/约 65°）。

    文胸为全躯干构图；女裤/男裤为腰胯到大腿中部的下半身构图，
    画面内不出现头/脸/颈/肩。品类由 product.garment_type 决定。

    参数:
        product_id: 样衣 id；
        payload.generation_id: 可选文案版本，只校验归属，不影响画面；
        payload.prompt: 可选补充描述（最多 300 字），会拼进三张 prompt。
        请求体不再声明 scene；旧客户端多传的 scene 会被 Pydantic 忽略。

    原图选择:
        优先用户上传的真实商品图（source=upload），没有上传行时回退到
        product.image_url；绝不拿 AI 生成的套图当参考，避免二次生成继续漂移。

    视觉细节:
        生成前只调用一次 analyze_details_safe(主图路径)，把正面装饰/背面内衬
        结论同时用于三张 prompt；识别失败走 fallback（旧 prompt + warning），
        绝不阻断生图。三张复用同一份 analysis，不重复调用视觉模型。

    事务与容量:
        先对样衣行加锁，按“现有图 + 3”预检 20 张上限，再顺序调用图像模型。
        每张成功图单独落盘并 commit；单张失败只记 warning，不整批 500。
        三张全失败才返回 502；失败项不写数据库，已有套图与真实主图都不动。

    异常:
        400 没有真实主图/剩余容量不足 3 张；404 样衣、指定文案或主图文件不存在；
        502 三张全部失败（含未配置 Key/超时/裁切失败）。
        视觉细节识别异常不会出现在这里：analyze_details_safe 内部已降级。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    check_ai_rate_limit(user, "model-image", limit=10)

    generation = None
    if payload and payload.generation_id:
        generation = db.get(Generation, payload.generation_id)
        if not generation or generation.product_id != product_id:
            raise HTTPException(status_code=404, detail="指定的文案不存在")
    # 模特图同样是第 5 步产物：必须先有当前 active、已确认、合规通过的文案。
    require_generation_ready(db, product, generation, action="image-set")

    extra_prompt = payload.prompt if payload else None

    # 预先做一次无锁容量检查，避免明显超限还去调 AI。
    # 真正的容量防越界在 AI 完成后、短事务里重新加锁校验。
    count = (
        db.query(func.count(ProductImage.id))
        .filter(ProductImage.product_id == product_id)
        .scalar()
        or 0
    )
    # 按 +3 预检而不是“生成几张算几张”：宁可 400，也不让第 1、2 张写进去后
    # 第 3 张才发现超限，留下半批数据。
    shots = model_shots_for(product.garment_type)
    if count + len(shots) > 20:
        raise HTTPException(
            status_code=400,
            detail=(
                f"套图最多 20 张（含 {len(shots)} 张 AI 模特图），"
                "请先删除一些图片"
            ),
        )

    rows = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )
    source = next((row for row in rows if row.source == "upload"), None)
    source_url = source.image_url if source else None
    if not source_url:
        source_url = product.image_url
    if not source_url:
        raise HTTPException(status_code=400, detail="请先上传真实样衣主图")
    path = resolve_media_path(source_url)
    if path is None:
        raise HTTPException(status_code=404, detail="真实样衣主图文件不存在")

    # 细节识别放在容量/主图校验之后、生成之前：只调一次，三张 prompt 复用；
    # 容量不足或没有主图时不该浪费一次视觉模型调用。
    try:
        detail_analysis = analyze_details_safe(str(path))
    except Exception as exc:  # noqa: BLE001 - 识别是增强，任何异常都不能阻断生图
        logger.warning("视觉细节识别入口异常，按 fallback 继续生成：%s", exc)
        detail_analysis = {
            "front_details": [],
            "back_only_details": [],
            "has_front_decoration": False,
            "has_front_logo": False,
            "confidence": 0.0,
            "fallback": True,
            "fallback_reason": str(exc)[:200],
        }
    # 高腰/侧拼款复用同一套结构风险判定（避免两处口径漂移）：
    # applicable=False 表示 2D 合成会破形，AI 三图同样只能把结构“拉回一部分”，
    # 因此这里给 prompt 追加腰头/侧拼/裆布条款，并在 warning 里降级成“氛围图”。
    garment_type = product.garment_type
    _, composite_applicable = _structure_warning(product)
    structure = garment_type == "women_panty" and not composite_applicable
    # 进入外部 AI 调用前释放当前请求的数据库连接/事务。
    # 生图可能 30–120 秒，不能让它一直占用连接池或持有样衣行锁。
    db.close()
    results = generate_model_images(
        path.read_bytes(),
        extra_prompt,
        detail_analysis=detail_analysis,
        garment_type=garment_type,
        structure=structure,
    )
    succeeded = [item for item in results if item.data is not None]
    failed = [item for item in results if item.error is not None]
    if not succeeded:
        # 三张全失败：没有可交付的图，直接 502；写库前失败，不会留下半批行。
        details = "；".join(
            f"{item.shot.label}：{item.error}" for item in failed
        )
        raise HTTPException(status_code=502, detail=f"AI 模特图生成失败：{details}")

    # AI 完成后再开短事务：重新锁样衣行、重新核对容量，批量插入并一次提交。
    # 如果等待期间别的请求已经加图，这里会返回 400，而不是越过 20 张上限。
    post_db = SessionLocal()
    try:
        locked = post_db.execute(
            select(Product).where(Product.id == product_id).with_for_update()
        ).scalar_one_or_none()
        if locked is None:
            raise HTTPException(status_code=404, detail="样衣不存在")
        post_count = (
            post_db.query(func.count(ProductImage.id))
            .filter(ProductImage.product_id == product_id)
            .scalar()
            or 0
        )
        if post_count + len(succeeded) > 20:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"套图最多 20 张（含 {len(shots)} 张 AI 模特图），"
                    "请先删除一些图片"
                ),
            )
        images = _persist_model_images(
            post_db,
            product_id,
            [(item.shot.key, item.data) for item in succeeded if item.data is not None],
        )
        image_payloads = [ProductImageOut.model_validate(image) for image in images]
    finally:
        post_db.close()
    # 角度 warning 始终保留；细节识别失败/正面有装饰/低置信时再追加人工复核。
    detail_warning = _detail_warning(detail_analysis)
    base_warning = (
        MODEL_LOWER_REVIEW_WARNING
        if garment_type in {"women_panty", "men_panty"}
        else MODEL_REVIEW_WARNING
    )
    # 结构提示只是“尽量保住”，不能让前端把它当保真图：warning 只能做加法。
    structure_warning = MODEL_STRUCTURE_REVIEW_WARNING if structure else ""
    warning = f"{base_warning}{detail_warning}{structure_warning}"
    if failed:
        # 部分成功仍返回 201：前端展示成功图，同时用 warning 告知哪张失败。
        details = "；".join(
            f"{item.shot.label}：{item.error}" for item in failed
        )
        warning = (
            f"部分 AI 模特图生成失败（{len(failed)}/{len(results)}）：{details}。"
            f"已返回 {len(images)} 张成功图；{warning}"
        )
    return ModelImageOut(
        images=image_payloads,
        warning=warning,
        review_required=True,
        detail_policy=_detail_policy_summary(detail_analysis),
    )


@router.post(
    "/products/{product_id}/model-image/edit",
    response_model=ModelEditOut,
    status_code=201,
)
def edit_product_model_image(
    product_id: str,
    payload: ModelImageRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> ModelEditOut | JSONResponse:
    """多图编辑：真实商品图 + AI 模特底图，生成一张实验辅图。

    把真实商品图和模特底图一起交给
    wan2.7-image-pro 做多图编辑；高腰/侧拼也能出图，但仍可能简化侧片/花纹。
    没有正面底图时现场生成一张正面底图，再编辑；只把最终编辑图写入 20 张容量。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    if product.garment_type not in {"women_panty", "men_panty"}:
        raise HTTPException(status_code=400, detail="AI 多图编辑目前只支持裤装")
    check_ai_rate_limit(user, "model-edit", limit=5)

    generation = None
    if payload and payload.generation_id:
        generation = db.get(Generation, payload.generation_id)
        if not generation or generation.product_id != product_id:
            raise HTTPException(status_code=404, detail="指定的文案不存在")
    require_generation_ready(db, product, generation, action="image-set")

    # 与三图生成一致：这里只做无锁预检，AI 完成后再短事务加锁复核。
    count = (
        db.query(func.count(ProductImage.id))
        .filter(ProductImage.product_id == product_id)
        .scalar()
        or 0
    )
    if count + 1 > 20:
        raise HTTPException(status_code=400, detail="套图最多 20 张，请先删除一些图片")

    rows = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )
    source_row = next((row for row in rows if row.source == "upload"), None)
    source_url = source_row.image_url if source_row else None
    if not source_url:
        source_url = product.image_url
    if not source_url:
        raise HTTPException(status_code=400, detail="请先上传真实平铺商品图")
    source_path = resolve_media_path(source_url)
    if source_path is None:
        raise HTTPException(status_code=404, detail="真实平铺商品图文件不存在")
    source_bytes = source_path.read_bytes()

    base_row = next(
        (
            row
            for row in reversed(rows)
            if row.kind == "model"
            and row.source == "ai"
            and "front" in (row.filename or "")
        ),
        None,
    )
    base_bytes: bytes | None = None
    if base_row:
        base_path = resolve_media_path(base_row.image_url)
        if base_path is not None:
            base_bytes = base_path.read_bytes()

    garment_type = product.garment_type
    # 释放请求连接/事务后再进入可能几十秒的 AI 调用。
    db.close()

    if base_bytes is None:
        # 现场生成一张正面底图，只用于本次编辑，不占容量；失败直接 502。
        try:
            generated = generate_model_images(
                source_bytes, garment_type=garment_type, structure=True
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("多图编辑底图生成失败")
            raise HTTPException(status_code=502, detail="生成模特底图失败，请稍后重试") from exc
        front = next((item for item in generated if item.data), None)
        if not front or front.data is None:
            raise HTTPException(status_code=502, detail="生成模特底图失败，请稍后重试")
        base_bytes = front.data

    try:
        data = edit_model_image(
            source_bytes,
            base_bytes,
            garment_type,
            payload.prompt if payload else None,
        )
    except ModelEditError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        logger.exception("多图编辑失败")
        raise HTTPException(status_code=502, detail="AI 多图编辑失败，请稍后重试") from exc

    post_db = SessionLocal()
    try:
        locked = post_db.execute(
            select(Product).where(Product.id == product_id).with_for_update()
        ).scalar_one_or_none()
        if locked is None:
            raise HTTPException(status_code=404, detail="样衣不存在")
        post_count = (
            post_db.query(func.count(ProductImage.id))
            .filter(ProductImage.product_id == product_id)
            .scalar()
            or 0
        )
        if post_count + 1 > 20:
            raise HTTPException(
                status_code=400, detail="套图最多 20 张，请先删除一些图片"
            )
        image = _persist_model_images(post_db, product_id, [("edit", data)])[0]
        image_payload = ProductImageOut.model_validate(image)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("多图编辑图片保存失败")
        raise HTTPException(status_code=502, detail="编辑图保存失败，请稍后重试") from exc
    finally:
        post_db.close()

    return ModelEditOut(
        image=image_payload,
        warning=(
            "实验多图编辑：商品结构/颜色/蕾丝细节仍需人工复核；"
            "高腰/侧拼可能被简化，只能作为详情页/氛围图，不能替代真实主图。"
        ),
        review_required=True,
        applicable=True,
    )


@router.delete("/products/{product_id}/images/{image_id}", status_code=204)
def delete_product_image(
    product_id: str,
    image_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Response:
    """删除一张套图：先删数据库行并 commit，再删磁盘文件。

    为什么先 commit：数据库是事实来源；文件删失败最多留下垃圾，
    反过来“文件删了但事务回滚”会让页面出现坏图。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    image = db.get(ProductImage, image_id)
    if not image or image.product_id != product_id:
        raise HTTPException(status_code=404, detail="图片不存在")
    target = resolve_media_path(image.image_url)
    db.delete(image)
    db.commit()
    if target is not None:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
    return Response(status_code=204)


@router.post(
    "/products/{product_id}/image-set/generate", response_model=list[ProductImageOut]
)
def generate_image_set(
    product_id: str,
    payload: ImageSetRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> list[ProductImage]:
    """为当前已确认、无通用合规高风险的文案生成 5 张 AI 套图（不生成 AI 背景）。

    第 6 步已收敛为“5 张标准套图 + 独立长图/导出”；组合背景入口
    ``/image-set/generate-with-background`` 已下线，本端点不读取 scene。
    前置校验顺序（都返回 409，告诉前端该先做哪一步）:
    1. 有 active 文案；2. 指定版本就是 active；3. 文案已确认；
    4. 通用合规无 high（warn 可放行；TikTok 平台规则仅作参考，不参与阻断）。
    并发：对 product 行加 FOR UPDATE，防止两个请求各自保留一套生成图；
    渲染：先在内存生成全部图片，成功后才删旧行——失败不会毁掉已有套图；
    写盘：新文件落盘 → 插新行 → 删旧 generated 行 → 上传图后移到 5 之后；
    失败：rollback 并删除本次新写的文件；commit 成功后才删旧文件。

    异常:
        404 样衣/指定文案不存在；409 前置步骤未完成；400 套图总数将超过 20。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)
    requested = None
    if payload and payload.generation_id:
        requested = db.get(Generation, payload.generation_id)
        if not requested or requested.product_id != product_id:
            raise HTTPException(status_code=404, detail="指定的文案不存在")

    generation = require_generation_ready(db, product, requested, action="image-set")
    content = generation.content
    snapshot = Generation(
        id=generation.id,
        product_id=generation.product_id,
        platform=generation.platform,
        language=generation.language,
        variant=generation.variant,
        market_region=(
            generation.market_region
            or getattr(generation.product, "market_region", None)
            or "GLOBAL"
        ),
        content=content,
        compliance_score=generation.compliance_score,
        cost_cny=generation.cost_cny,
        latency_ms=generation.latency_ms,
        created_at=generation.created_at,
    )
    # 对样衣行加锁串行化“重新生成套图”：否则两个请求会各自保留一套生成图，
    # 最终出现重复套图或旧行删不干净。
    db.execute(select(Product.id).where(Product.id == product_id).with_for_update())
    upload_rows = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id, ProductImage.source == "upload")
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )
    uploads = len(upload_rows)
    if uploads + 5 > 20:
        raise HTTPException(
            status_code=400, detail="套图最多 20 张，请先删除一些已上传图片"
        )

    generated_rows = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id, ProductImage.source == "generated")
        .all()
    )

    # 先在内存渲染完整新套图，再动旧行/旧文件：中途失败不能把用户原有套图毁掉。
    rendered = list(build_image_set(snapshot, product))

    directory = Path(settings.storage_dir) / "sets" / product_id
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    old_paths = [
        path
        for row in generated_rows
        if (path := resolve_media_path(row.image_url)) is not None
    ]
    created: list[ProductImage] = []
    try:
        for index, (kind, data) in enumerate(rendered):
            filename = f"generated-{kind}-{uuid4().hex[:8]}.png"
            target = directory / filename
            target.write_bytes(data)
            written.append(target)
            with Image.open(BytesIO(data)) as rendered:
                width, height = rendered.size
            image = ProductImage(
                id=str(uuid4()),
                product_id=product_id,
                image_url=f"/media/sets/{product_id}/{filename}",
                filename=f"{kind}.png",
                kind=kind,
                source="generated",
                sort_order=index,
                width_px=width,
                height_px=height,
            )
            db.add(image)
            created.append(image)
        for row in generated_rows:
            db.delete(row)
        for index, image in enumerate(upload_rows):
            image.sort_order = 5 + index
        db.commit()
    except Exception:
        db.rollback()
        for target in written:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    # 旧文件只在数据库替换事务提交成功后才删：回滚时旧记录仍需指向旧文件。
    for target in old_paths:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
    for image in created:
        db.refresh(image)
    return created


@router.patch(
    "/products/{product_id}/images/order", response_model=list[ProductImageOut]
)
def reorder_product_images(
    product_id: str,
    payload: ImageOrderUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> list[ProductImage]:
    """按前端拖拽结果重排全部套图。

    要求 image_ids 恰好是当前全部图片（长度和集合都相等）：
    只传部分 id 会让未传的图片 sort_order 撞车，长图顺序变得不确定。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)
    rows = db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    by_id = {image.id: image for image in rows}
    if len(payload.image_ids) != len(rows) or set(payload.image_ids) != set(by_id):
        raise HTTPException(status_code=400, detail="图片顺序必须包含当前全部套图")
    for index, image_id in enumerate(payload.image_ids):
        by_id[image_id].sort_order = index
    db.commit()
    return sorted(rows, key=lambda image: image.sort_order)


@router.get("/products/{product_id}/long-image.png")
def get_ordered_long_image(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """按 sort_order 把套图拼成一张长图（PNG）；必须先通过统一文案闸门。

    没有图片时返回 409 而不是空图：前端可提示“先上传或生成套图”；
    Cache-Control: no-store 防止浏览器缓存旧长图（套图会变）。
    长图可能被直接用作投放素材，因此这里也要求当前 active 文案已确认、
    商品事实未 stale、通用合规无 high（warn 可放行）；未确认稿返回 409。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    require_generation_ready(db, product, action="long-image")
    images = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )
    if not images:
        raise HTTPException(status_code=409, detail="还没有套图，请先生成或上传图片")
    try:
        png = build_ordered_long_image(product, images)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return Response(
        content=png,
        media_type="image/png",
        headers={
            "Content-Disposition": f'inline; filename="long-{product.sku}.png"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/products/{product_id}/images/export")
def export_product_images(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """导出套图 zip（含长图与 manifest）；需登录且有该样衣访问权。

    仍要求文案已确认：导出物要带去平台投放，未确认稿不应流出；
    长图生成失败时回退到详情页拼图，保证导出不因单张图失败而整体失败。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    generation = require_generation_ready(db, product, action="image-set")
    images = [
        image
        for image in db.query(ProductImage)
        .filter(ProductImage.product_id == product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
        if image.kind != "background"
    ]
    try:
        detail_png = build_ordered_long_image(product, images)
    except ValueError:
        detail_png = build_detail_page(generation, product) if generation else None
    data, filename = build_image_set_export(product, images, detail_png)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )



# ==================== 样衣：CRUD、识别、属性确认、active_generation ====================
def _sha256_media_file(image_url: str | None) -> str | None:
    """读取本地媒体文件内容哈希；远程 URL / 缺文件返回 None。"""
    path = resolve_media_path(image_url)
    if path is None:
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _find_duplicate_annotation_product(db: Session, image_url: str | None) -> Product | None:
    """标注数据集按“图片内容 SHA-256”查重，避免同一张样衣被重复建档。"""
    digest = _sha256_media_file(image_url)
    if digest is None:
        return None
    candidates = (
        db.query(Product)
        .filter(Product.dataset_type == "annotation", Product.image_url.is_not(None))
        .order_by(Product.created_at.desc())
        .all()
    )
    for candidate in candidates:
        if _sha256_media_file(candidate.image_url) == digest:
            return candidate
    return None


@router.post("/products", response_model=ProductOut, status_code=201)
def create_product(
    payload: ProductCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    """创建样衣；sku 缺省时生成 `PN-日期-随机串`。

    owner_id 只在 role=="user" 时写入：管理员/标注员建的样衣是公共样本，
    普通卖家不能通过列表看到它们（列表按 owner_id 过滤）。
    并发重名由数据库唯一约束兜底，IntegrityError 转 409。

    异常:
        409：SKU 已存在。
    """
    sku = payload.sku or f"PN-{datetime.now():%Y%m%d}-{uuid4().hex[:4].upper()}"
    if payload.dataset_type == "annotation":
        duplicate = _find_duplicate_annotation_product(db, payload.image_url)
        if duplicate is not None:
            raise HTTPException(
                status_code=409,
                detail=f"这张图片已存在标注任务（SKU {duplicate.sku}），请直接打开已有任务，不要重复上传",
            )
    product = Product(
        id=str(uuid4()),
        sku=sku,
        title=payload.title,
        image_url=payload.image_url,
        original_image_url=payload.original_image_url,
        attributes={},
        garment_type=payload.garment_type,
        market_region=payload.market_region,
        dataset_type=payload.dataset_type,
        brand=payload.brand,
        brand_authorized=payload.brand_authorized,
        brand_authorization_document=payload.brand_authorization_document,
        price=payload.price,
        sale_price=payload.sale_price,
        shipping_fee=payload.shipping_fee,
        tax=payload.tax,
        currency=payload.currency,
        certifications=payload.certifications,
        ocr_text=payload.ocr_text,
        visual_analysis=payload.visual_analysis,
        contact_name=payload.contact_name,
        contact_phone=payload.contact_phone,
        contact_email=payload.contact_email,
        contact_address=payload.contact_address,
        response_time=payload.response_time,
        origin_country=payload.origin_country,
        imported_goods=payload.imported_goods,
        price_history=payload.price_history,
        market_reference_price=payload.market_reference_price,
        activity_record=payload.activity_record,
        status="draft",
        owner_id=user.id if user.role == "user" else None,
    )
    db.add(product)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="SKU 已存在，请更换后再试") from exc
    db.refresh(product)
    return _product_for_user(product, user)


@router.get("/products", response_model=list[ProductOut])
def list_products(
    limit: int = 200,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Product]:
    """样衣列表：普通卖家只看自己的，管理员/标注员/复核员看全部。

    limit 默认 200、夹在 1..500：既避免一次拉全库，也让前端有足够数据做
    客户端分页；返回仍是完整 list，不引入游标协议。按 created_at 倒序，
    最近创建的排前面。
    """
    # 工作台只展示六步生图样衣；标注样本在 /label 独立维护。
    query = db.query(Product).filter(Product.dataset_type == "workflow")
    if user.role == "user":
        query = query.filter(Product.owner_id == user.id)
    products = (
        query.order_by(Product.created_at.desc())
        .limit(max(1, min(limit, 500)))
        .all()
    )
    return [_product_for_user(product, user) for product in products]


@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Product:
    """样衣详情；不存在或无权访问统一 404。"""
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    return _product_for_user(product, user)


@router.patch("/products/{product_id}", response_model=ProductOut)
def update_product(
    product_id: str,
    payload: ProductUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    """更新卖家资料 / 原产地 / 价格与活动 / 市场。

    只写请求里显式出现的字段（exclude_unset），因此传 null 才会清空；
    字段为空不补默认值，由平台规则报告 skipped 并提示人工提供。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    old_title = product.title
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(product, key, value)
    if product.title != old_title:
        # 标题是文案事实的一部分；卖家改标题后旧文本/旧合规不能继续套用。
        _mark_generations_stale(db, product, "样衣标题已修改")
    db.commit()
    db.refresh(product)
    return _product_for_user(product, user)


@router.get("/products/{product_id}/workflow", response_model=ProductWorkflowOut)
def get_product_workflow(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ProductWorkflowOut:
    """返回六步进度（不落库，每次按当前数据派生）。

    派生逻辑在 services/workflow.py：它根据 attributes、generations、
    content_confirmed_at、compliance_score、ProductImage 计算每一步状态，
    所以前端刷新即可看到最新进度，不需要额外的状态表。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    return build_product_workflow(db, product)


@router.patch("/products/{product_id}/active-generation", response_model=ProductOut)
def set_active_generation(
    product_id: str,
    payload: ActiveGenerationUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> Product:
    """显式切换“当前文案版本”。

    generation_id=null 表示取消显式选择，之后 resolve_active_generation
    会回退到最新一版；非空时必须存在且属于该样衣，否则 404。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)
    if payload.generation_id is None:
        product.active_generation_id = None
    else:
        generation = db.get(Generation, payload.generation_id)
        if not generation or generation.product_id != product_id:
            raise HTTPException(status_code=404, detail="指定的文案不存在")
        product.active_generation_id = generation.id
    db.commit()
    db.refresh(product)
    return _product_for_user(product, user)


@router.patch("/products/{product_id}/attributes", response_model=ProductOut)
def update_product_attribute(
    product_id: str,
    payload: AttributeUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    """人工修改或确认识别出的单个属性。

    value 与 confirm 二选一：value 改值并把 evidence 记为“人工修改”；
    confirm 表示“值对，但人工确认”，置信度置 1.0、来源 human。
    修改后如果原来是 confirmed，会降回 recognized：属性变了就必须重新确认，
    否则第 3 步会拿旧确认状态放行。

    异常:
        400：字段不支持、参数二选一、属性尚不存在；
        422：list/str 值超长或为空。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    allowed = {field["key"] for field in fields_for(product.garment_type)}
    if payload.key not in allowed:
        raise HTTPException(status_code=400, detail="不支持的属性字段")
    if payload.value is None and not payload.confirm:
        raise HTTPException(status_code=400, detail="需要提供修改值或确认标记")

    attrs = dict(product.attributes or {})
    items = dict(attrs.get("items") or {})
    if payload.key not in items:
        raise HTTPException(status_code=400, detail="该样衣还没有这个属性")

    item = dict(items[payload.key])
    if payload.value is not None:
        if isinstance(payload.value, list):
            values = [str(part).strip() for part in payload.value if str(part).strip()]
            if not values or len(values) > 12 or any(len(part) > 80 for part in values):
                raise HTTPException(status_code=422, detail="属性值不合法")
            item["value"] = values
        else:
            text = payload.value.strip()
            if not text or len(text) > 200:
                raise HTTPException(status_code=422, detail="属性值不合法")
            item["value"] = text
        item["evidence"] = "人工修改"
    else:
        item["evidence"] = "人工确认"

    item["confidence"] = 1.0
    item["source"] = "human"
    items[payload.key] = item
    attrs["items"] = items
    confidences = [
        float(value.get("confidence", 0))
        for value in items.values()
        if isinstance(value, dict)
    ]
    if confidences:
        attrs["overall_confidence"] = round(sum(confidences) / len(confidences), 4)
    product.attributes = attrs
    if product.status == "confirmed":
        product.status = "recognized"
    _mark_generations_stale(db, product, "商品属性已修改")
    db.commit()
    db.refresh(product)
    return _product_for_user(product, user)


@router.patch("/products/{product_id}/size-chart", response_model=ProductOut)
def update_size_chart(
    product_id: str,
    payload: SizeChartUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    """整表覆盖尺码表（存进 attributes["size_chart"]）。

    不改变 status：尺码表是展示数据，不参与“属性是否齐全”的确认门槛。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    # 只存当前品类真正需要的两列，避免文胸商品里混入 waist/hip 或反之。
    # 客户端把四种列都传上来时，明确报 422 而不是静默丢弃，
    # 否则前端会以为“传了但没生效”。
    if product.garment_type in {"women_panty", "men_panty"}:
        needed = ("waist", "hip")
        extra = ("underbust", "bust")
    else:
        needed = ("underbust", "bust")
        extra = ("waist", "hip")
    rows: list[dict[str, str]] = []
    for row in payload.rows:
        data = row.model_dump()
        if any(data.get(key) for key in extra):
            raise HTTPException(
                status_code=422,
                detail=f"当前品类尺码表不支持 {extra[0]}/{extra[1]} 列",
            )
        missing = [key for key in needed if not (data.get(key) or "").strip()]
        if missing:
            raise HTTPException(
                status_code=422,
                detail=f"尺码行缺少 {missing[0]}（{needed[0]}/{needed[1]} 必填）",
            )
        rows.append(
            {
                "size": data["size"].strip(),
                needed[0]: data[needed[0]].strip(),
                needed[1]: data[needed[1]].strip(),
            }
        )
    attrs = dict(product.attributes or {})
    attrs["size_chart"] = rows
    product.attributes = attrs
    _mark_generations_stale(db, product, "尺码表已修改")
    db.commit()
    db.refresh(product)
    return _product_for_user(product, user)


@router.post("/products/{product_id}/confirm", response_model=ProductOut)
def confirm_product_attributes(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    """确认属性齐全且低置信度项已处理，进入 confirmed。

    两个门槛都返回 409 并给出数量：
    1. 缺字段——识别可能漏项，必须重新识别或手工补齐；
    2. 置信度 < 0.8 的字段——低置信度不能直接当事实用于生成。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    attrs = product.attributes or {}
    items = attrs.get("items", {}) if isinstance(attrs, dict) else {}
    if attrs.get("mock") is True and not settings.allow_mock_confirm:
        raise HTTPException(
            status_code=409,
            detail="当前属性来自演示识别（mock），不能确认为真实商品属性，请重新识别；演示模式需显式开启 ALLOW_MOCK_CONFIRM",
        )
    required = [field["key"] for field in fields_for(product.garment_type)]
    missing = [key for key in required if key not in items]
    if missing:
        raise HTTPException(
            status_code=409, detail=f"还有 {len(missing)} 个属性缺失，请先重新识别"
        )

    pending = [
        key
        for key in required
        if float((items.get(key) or {}).get("confidence", 0)) < 0.8
    ]
    if pending:
        raise HTTPException(
            status_code=409,
            detail=f"还有 {len(pending)} 个低置信度属性待确认",
        )

    _ensure_size_chart(product)
    product.status = "confirmed"
    db.commit()
    db.refresh(product)
    return _product_for_user(product, user)


def _delete_product_record(db: Session, product_id: str) -> list[Path] | None:
    """删除一条样衣的数据库记录，返回待清理的媒体文件路径。

    为什么单独抽出来：单条 DELETE 与批量删除必须共用同一套锁序/级联语义。
    批量接口不允许在一个大事务里删 100 条（一条失败会回滚已成功的删除），
    所以每个 id 调一次本函数并各自 commit；文件清理留给调用方在 commit 后做。
    """
    product = db.get(Product, product_id)
    if not product:
        return None
    # 先锁 product 行再动图片，和“生成套图”使用同一把锁、同一顺序，
    # 避免删除与重新生成套图互相死锁。
    locked = db.execute(
        select(Product.id).where(Product.id == product_id).with_for_update()
    ).scalar_one_or_none()
    if locked is None:
        # 极窄并发窗口：读到 product 后它被另一请求删掉；按不存在处理。
        db.rollback()
        return None

    image_url = product.image_url
    targets = [
        path
        for image in db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
        if (path := resolve_media_path(image.image_url)) is not None
    ]
    product_image_path = resolve_media_path(image_url)
    if product_image_path is not None:
        targets.append(product_image_path)

    db.execute(delete(ProductImage).where(ProductImage.product_id == product_id))
    db.execute(delete(Generation).where(Generation.product_id == product_id))
    db.execute(delete(Annotation).where(Annotation.product_id == product_id))
    db.execute(delete(Product).where(Product.id == product_id))
    db.commit()
    return targets


def _remove_media_files(targets: list[Path]) -> None:
    """数据库 commit 成功后清理媒体文件；删文件失败只留垃圾，不反向影响数据库。"""
    # 数据库删除提交成功后再删文件：以数据库为准，文件删失败最多留下垃圾。
    for target in targets:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass


def _can_delete_product(db: Session, product: Product, user: User) -> bool:
    """标注员只能删除明确的“待标注/自己的草稿或驳回”样本，管理员不受限。

    待标注队列里没有任何 Annotation 行，因此无主样本对 labeler 开放；
    已提交/已复核或他人的标注不能由 labeler 删除，避免误删复核数据。
    """
    if user.role == "admin":
        return True
    if user.role != "labeler" or product.dataset_type != "annotation":
        return False
    annotation = (
        db.query(Annotation).filter(Annotation.product_id == product.id).one_or_none()
    )
    if annotation is None:
        return True
    return annotation.labeler_id == user.id and annotation.status in {"draft", "rejected"}


@router.delete("/products/{product_id}", status_code=204)
def delete_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "labeler")),
) -> Response:
    """删除样衣及其文案/图片/标注；admin 任意，labeler 仅待标注/自己的草稿。

    锁序：先对 product 行 FOR UPDATE，再动图片，和套图生成使用同一把锁，
    避免“删除 vs 重新生成套图”互相死锁。
    先收集文件路径，数据库删除 commit 成功后再删文件；
    文件删失败只留下垃圾，不会出现“数据库还有记录但文件没了”的坏页面。
    """
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="样衣不存在")
    if not _can_delete_product(db, product, user):
        raise HTTPException(status_code=403, detail="没有权限删除该样衣")
    targets = _delete_product_record(db, product_id)
    if targets is None:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _remove_media_files(targets)
    return Response(status_code=204)


@router.post("/products/batch-delete", response_model=BatchDeleteOut)
def batch_delete_products(
    payload: BatchDeleteRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("admin", "labeler")),
) -> BatchDeleteOut:
    """批量删除样衣；admin 任意，labeler 仅待标注/自己的草稿与驳回。

    每个 id 独立提交：单条异常只回滚该条并写入 `failed`，已删成功的 id 不
    会被后续失败拖回滚。`not_found_ids` 是正常结果而不是错误；文件在每条
    commit 后立即清理，清理失败按单条删除语义忽略。
    """
    result = BatchDeleteOut(deleted_ids=[], not_found_ids=[], failed=[])
    for product_id in payload.ids:
        product = db.get(Product, product_id)
        if product is None:
            result.not_found_ids.append(product_id)
            continue
        if not _can_delete_product(db, product, user):
            result.failed.append(
                BatchDeleteFailure(id=product_id, detail="没有权限删除该样衣")
            )
            continue
        try:
            targets = _delete_product_record(db, product_id)
        except Exception:  # noqa: BLE001 - 批量接口必须把单条异常转成明细，不能中断其余 id
            db.rollback()
            logger.exception("批量删除样衣失败: product_id=%s", product_id)
            result.failed.append(
                BatchDeleteFailure(id=product_id, detail="删除失败，请稍后重试")
            )
            continue
        if targets is None:
            result.not_found_ids.append(product_id)
            continue
        _remove_media_files(targets)
        result.deleted_ids.append(product_id)
    return result


@router.post("/products/{product_id}/recognize", response_model=ProductOut)
def recognize_product(
    product_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    """调用视觉服务识别样衣图片，覆盖 attributes 并置 recognized。

    识别结果包含每个字段的 value/confidence/evidence。VISION_MODE=qwen 时模型/
    网络/图片解析失败抛 RecognitionError，这里转 502；写库发生在服务成功返回之后，
    所以失败不会清空旧属性、也不会把商品状态改成 recognized。只有显式
    VISION_MODE=mock 演示模式才返回 mock=true 的结果。
    识别成功后在后台 best-effort 跑自动 OCR/视觉分析（t94）：不进请求等待链路，
    没 Key/超时/失败只记日志，不阻塞第 1 步，也不覆盖手工填写。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    try:
        result = recognize(product.image_url, product.garment_type)
    except RecognitionError as exc:
        raise HTTPException(status_code=502, detail=f"识别失败：{exc}") from exc
    product.attributes = result
    product.status = "recognized"
    _mark_generations_stale(db, product, "识别结果已更新")
    db.commit()
    db.refresh(product)
    background_tasks.add_task(run_auto_evidence_for_product, product.id)
    return _product_for_user(product, user)


@router.post("/products/{product_id}/auto-evidence", response_model=AutoEvidenceOut)
def auto_evidence(
    product_id: str,
    payload: AutoEvidenceRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> dict[str, Any]:
    """对主图（及可选细节图）跑 Qwen 自动 OCR/视觉分析，写回 Product。

    权限是 admin/labeler 或样衣 owner；普通卖家访问他人样衣返回 403（这里不复用
    列表接口的 404 语义，因为这是显式“分析他人样衣”的越权请求）。同一 image_url
    + mtime + 模型/prompt 版本命中缓存时不重复调用、不重复扣费；无 Key/模型失败
    返回 502，且不写库、不清空已有手工 ocr_text/visual_analysis。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    if user.role == "user" and product.owner_id != user.id:
        raise HTTPException(status_code=403, detail="无权分析他人的样衣")
    try:
        return auto_analyze_product(
            db,
            product,
            detail_image_urls=payload.image_urls if payload else None,
        )
    except AutoEvidenceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc



# ==================== 文案生成：单条 / 批量 / 中文原稿 ====================
def _create_generation(
    db: Session,
    product: Product,
    platform: str,
    language: str,
    variant: str = "stable",
    zh_content: dict | None = None,
) -> Generation:
    """内部函数：为一组 平台×语言×版本 生成文案并落库。

    前置：属性已识别（有 items）且 workflow 判定可生成，否则 409。
    compliance_score 这里先写“展示分”（content["scores"]["comp"]），
    它不是真实合规结论；第 4 步 check_generation 会用规则引擎重算并覆盖。
    zh_content 为同一平台/版本的中文原稿，非中文生成时传给 build_listing 作为翻译底稿。
    """
    reason = generation_ready_error(product)
    if reason:
        raise HTTPException(status_code=409, detail=reason)
    # 老商品/绕过前端的脚本可能没有 size_chart；生成前补默认表并落库，
    # 避免 content 回退默认值、而第 2 步展示另一套数字。
    _ensure_size_chart(product)
    attributes = product.attributes or {}
    if not isinstance(attributes, dict) or "items" not in attributes:
        raise HTTPException(status_code=409, detail="请先完成识别，再生成内容")

    sources, rag = retrieve_for_product(product, db=db)
    content = build_listing(
        product,
        platform,
        language,
        variant,
        sources=sources or None,
        rag=rag,
        zh_content=zh_content,
    )
    generation = Generation(
        id=str(uuid4()),
        product_id=product.id,
        platform=platform,
        language=language,
        variant=variant,
        market_region=getattr(product, "market_region", None) or "GLOBAL",
        content=content,
        original_content=content,
        compliance_score=content["scores"]["comp"],
        facts_hash=_product_facts_hash(product),
        cost_cny=float(content.get("cost_cny") or 0.0),
        latency_ms=int(content.get("latency_ms") or 0),
    )
    db.add(generation)
    db.commit()
    db.refresh(generation)
    return generation


def _create_chinese_original(
    db: Session,
    product: Product,
    platform: str,
    variant: str,
    force: bool = False,
) -> Generation:
    """非中文文案生成前，先确保有一份中文原稿。

    为什么先中文：英文/印尼文/泰文都从同一份中文原稿翻译，术语和卖点一致。
    为什么删旧稿：同一 平台×版本 的未确认中文稿会被新稿替代，避免版本膨胀；
    已确认（content_confirmed_at 非空）的旧稿保留，不覆盖人工决定。
    为什么复用：同一商品事实下已有未降级（mock 非 true）的当前中文稿时直接复用，
    避免每次生成外语/批量重跑都白烧一次中文 LLM 调用；force=True 时强制重生。
    """
    facts_hash = _product_facts_hash(product)
    if not force:
        latest = (
            db.query(Generation)
            .filter(
                Generation.product_id == product.id,
                Generation.platform == platform,
                Generation.language == "zh",
                Generation.variant == variant,
            )
            .order_by(Generation.created_at.desc(), Generation.id.desc())
            .first()
        )
        if (
            latest is not None
            and latest.facts_hash == facts_hash
            and isinstance(latest.content, dict)
            and bool(latest.content)
            and latest.content.get("mock") is not True
        ):
            return latest
    fresh = _create_generation(db, product, platform, "zh", variant)
    superseded = (
        db.query(Generation)
        .filter(
            Generation.product_id == product.id,
            Generation.platform == platform,
            Generation.language == "zh",
            Generation.variant == variant,
            Generation.id != fresh.id,
            Generation.content_confirmed_at.is_(None),
        )
        .delete(synchronize_session=False)
    )
    if superseded:
        db.commit()
    return fresh


@router.post(
    "/products/{product_id}/generate",
    response_model=GenerationOut,
    status_code=201,
)
def generate_listing(
    product_id: str,
    payload: GenerateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> Generation:
    """生成单条文案（指定平台/语言/版本）。

    非中文时先补中文原稿；中文原稿失败只记日志、不阻断目标语言生成，
    因为目标语言仍可能直接由模型生成（质量略降但可用）。

    异常:
        404 样衣/无权；409 属性未识别或流程未到生成步。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)
    reason = generation_ready_error(product)
    if reason:
        raise HTTPException(status_code=409, detail=reason)
    zh_content = None
    if payload.language != "zh":
        try:
            zh = _create_chinese_original(db, product, payload.platform, payload.variant)
            zh_content = zh.content if isinstance(zh.content, dict) else None
        except Exception:
            logger.exception("Chinese original generation failed")
    return _create_generation(
        db,
        product,
        payload.platform,
        payload.language,
        payload.variant,
        zh_content=zh_content if payload.language != "zh" else None,
    )


@router.post(
    "/products/{product_id}/generations/batch",
    response_model=BatchGenerationOut,
)
def generate_batch(
    product_id: str,
    payload: BatchGenerateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> BatchGenerationOut:
    """批量生成固定 12 条：3 平台 × 3 语言（en/id/th）+ 3 份中文原稿。

    算式：3 个平台 × (3 条外文 + 1 条中文原稿) = 12 条 generation。
    中文原稿是外文的翻译源，所以每个平台都先建一份；可复用已有记录。

    并发设计:
    - 先在主线程为每个平台生成中文原稿：中文原稿是“删旧插新”，
    并发跑会互相删掉对方刚插的行；
    - 再用 3 个线程生成外文；每个线程用独立 SessionLocal，
    因为 SQLAlchemy Session 不是线程安全的；
    - 主请求只收集 generation id，最后按 ids 一次性查询保持顺序。
    force=False 时按 平台×语言×stable 复用最新记录，减少模型调用和费用。
    单条失败写入 errors，整体仍返回 200（部分成功对前端更有用）。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)
    reason = generation_ready_error(product)
    if reason:
        raise HTTPException(status_code=409, detail=reason)

    platforms = ("tiktok", "shopee", "lazada")
    # 先算外文组合：3 平台 × 3 语言 = 9 条；加上每个平台 1 份中文原稿，共 12 条。
    combos = [
        (platform, language)
        for platform in platforms
        for language in ("en", "id", "th")
    ]

    # 批量生成先为每个平台各建一份中文原稿：外文都从它翻译，术语才一致。
    # 必须在开线程池之前做——_create_chinese_original 会“删旧插新”，
    # 并发执行时多个 worker 会互相删掉对方刚插入的 zh 行。
    ids: list[str] = []
    errors: list[BatchGenerationError] = []
    zh_content_by_platform: dict[str, dict | None] = {}
    for platform in platforms:
        try:
            # force=False 时 _create_chinese_original 会复用同一商品事实下未降级的 zh 原稿，
            # 避免批量重跑每次白烧 3 次中文调用；force=True 才强制重写。
            zh = _create_chinese_original(
                db, product, platform, "stable", force=payload.force
            )
            ids.append(zh.id)
            zh_content_by_platform[platform] = (
                dict(zh.content) if isinstance(zh.content, dict) else None
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Batch Chinese original generation failed")
            db.rollback()
            zh_content_by_platform[platform] = None
            errors.append(
                BatchGenerationError(
                    platform=platform,
                    language="zh",
                    message=str(exc) or "生成失败",
                )
            )

    def work(platform: str, language: str) -> str:
        """线程池任务：用独立 Session 生成一条外语文案并返回 generation id。

        为什么每次新建 SessionLocal：SQLAlchemy Session 非线程安全，
        共享主请求的 Session 会并发写坏事务状态。"""
        worker_db = SessionLocal()
        try:
            worker_product = worker_db.get(Product, product_id)
            if worker_product is None:
                raise RuntimeError("样衣不存在")
            if not payload.force:
                existing = (
                    worker_db.query(Generation)
                    .filter(
                        Generation.product_id == product_id,
                        Generation.platform == platform,
                        Generation.language == language,
                        Generation.variant == "stable",
                    )
                    .order_by(Generation.created_at.desc(), Generation.id.desc())
                    .first()
                )
                current_hash = _product_facts_hash(worker_product)
                if existing is not None and existing.facts_hash in (None, current_hash):
                    return existing.id
            generation = _create_generation(
                worker_db,
                worker_product,
                platform,
                language,
                "stable",
                zh_content=zh_content_by_platform.get(platform),
            )
            return generation.id
        finally:
            worker_db.close()

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {
            pool.submit(work, platform, language): (platform, language)
            for platform, language in combos
        }
        for future in as_completed(futures):
            platform, language = futures[future]
            try:
                ids.append(future.result())
            except Exception as exc:  # noqa: BLE001
                errors.append(
                    BatchGenerationError(
                        platform=platform,
                        language=language,
                        message=str(exc) or "生成失败",
                    )
                )

    items_by_id = (
        {
            item.id: item
            for item in db.query(Generation).filter(Generation.id.in_(ids)).all()
        }
        if ids
        else {}
    )
    ordered = [
        items_by_id[generation_id]
        for generation_id in ids
        if generation_id in items_by_id
    ]
    return BatchGenerationOut(items=ordered, errors=errors)


@router.get("/products/{product_id}/generations", response_model=list[GenerationOut])
def list_generations(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Generation]:
    """某样衣的历史文案，最新 20 条；需登录并有该样衣访问权。"""
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    return (
        db.query(Generation)
        .filter(Generation.product_id == product_id)
        .order_by(Generation.created_at.desc())
        .limit(20)
        .all()
    )


@router.get("/generations/{generation_id}/detail-page.png")
def get_detail_page(
    generation_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    """把文案渲染成详情页 PNG；要求该版本是 active 且已通过统一闸门。

    需登录并有该样衣访问权；生成/样衣不存在返回 404；非当前 active、
    未确认或通用合规 high 返回 409。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    product = db.get(Product, generation.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    require_generation_ready(db, product, generation, action="long-image")
    png = build_detail_page(generation, product)
    return Response(
        content=png,
        media_type="image/png",
        headers={
            "Content-Disposition": f'inline; filename="detail-{generation.id[:8]}.png"',
            "Cache-Control": "no-store",
        },
    )


@router.patch("/generations/{generation_id}/content", response_model=GenerationOut)
def update_generation_content(
    generation_id: str,
    payload: ContentUpdate,
    recheck: bool = True,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> Generation:
    """人工改稿；默认顺带重跑合规评分。

    改稿必须清空 content_confirmed_at：内容变了，之前的确认不再代表当前稿。
    recheck=False 用于纯排版修正且不想触发模型调用的场景。

    异常:
        404 生成记录/样衣不存在或无权访问。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_generation_access(generation, user)
    content_changed = generation.content != payload.content
    if content_changed:
        generation.content = payload.content
        generation.content_confirmed_at = None
    if content_changed or recheck:
        # 改稿必须让旧合规结论和人工确认一起失效：否则“旧 100 分 + 新文案”
        # 可以继续导出。recheck=False 只是不额外触发模型调用，不能保留旧分。
        if content_changed:
            _invalidate_generation_content(generation)
        result = assess_compliance(generation)
        _store_generation_compliance(generation, result)
    db.commit()
    db.refresh(generation)
    return generation


@router.post("/generations/{generation_id}/confirm", response_model=GenerationOut)
def confirm_generation_content(
    generation_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> Generation:
    """确认“当前 active 版本”的对外文案。

    只能确认 active 版本：避免用户切到 A 版本却确认了 B 版本，
    之后套图/导出拿到的是未确认稿。确认前走统一就绪闸门（active、非 stale、
    通用合规无 high；warn 可放行；平台规则仅参考）；快照缺失/过期时由闸门
    用同一个 assess_compliance 补检并落库。
    original_content 为空时补当前稿，保证第 5 步有对照基线。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_generation_access(generation, user)
    product = db.get(Product, generation.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    require_generation_ready(
        db,
        product,
        generation,
        action="confirm",
        require_confirmed=False,
    )
    if generation.original_content is None:
        generation.original_content = generation.content
    generation.content_confirmed_at = func.now()
    generation.facts_hash = _product_facts_hash(product)
    db.commit()
    db.refresh(generation)
    return generation



# ==================== 合规：检查、修复、单条重判、导出 ====================
@router.post("/generations/{generation_id}/compliance", response_model=ComplianceOut)
def check_generation(
    generation_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> dict:
    """对文案跑完整规则引擎，写回分数与明细。

    文案还没生成时返回 409（业务前置），而不是 404：
    生成记录 id 是存在的，缺的是“可检查的文案”。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=409, detail="请先生成文案，再提交合规检查")
    _assert_generation_access(generation, user)

    result = assess_compliance(generation)
    _store_generation_compliance(generation, result)
    db.commit()
    db.refresh(generation)
    return result


@router.post("/generations/{generation_id}/compliance/commit", response_model=ComplianceOut)
def commit_generation_compliance(
    generation_id: str,
    payload: ComplianceCommit,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> dict:
    """提交合规结论；服务端重新判分，不采信前端 checks。

    为什么不信前端：checks 可以被伪造成全 pass，导出分必须以服务端为准。
    两条路径:
    - 传了 rule_id 且已有基础 checks：只重判这一条再合并（修复后快速复检）；
    - 否则整篇重跑 assess_compliance。
    如果 payload.content 有变化，先更新正文、清空确认、清空旧分，再重判。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=409, detail="请先生成文案，再提交合规检查")
    _assert_generation_access(generation, user)
    if payload.content is not None and payload.content != generation.content:
        generation.content = payload.content
        _invalidate_generation_content(generation)
    # 结论永远由服务端算：前端传来的 checks 只当展示数据。
    # 传 rule_id 时只重判该条，其余复用 generation 上最近一次完整结论；
    # 没传就整篇重跑规则引擎。
    base = generation.compliance_checks or []
    if payload.rule_id and base and not is_platform_rule(payload.rule_id):
        updated = assess_single(generation, payload.rule_id)
        merged = [
            updated if item.get("rule_id") == payload.rule_id else item
            for item in base
        ]
        result = score_checks(generation, merged)
    else:
        result = assess_compliance(generation)
    _store_generation_compliance(generation, result)
    db.commit()
    db.refresh(generation)
    return result


@router.get(
    "/generations/{generation_id}/manual-reviews",
    response_model=list[ManualReviewOut],
)
def list_manual_reviews(
    generation_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[ComplianceManualReview]:
    """列出该生成版本的人工复核确认记录。

    只返回 confirmed 历史记录；未确认的规则由合规响应
    ``manual_review_pending_rule_ids`` / ``manual_fields`` 给出。GET 不限制为
    复核角色，本方式让卖家也能看到“哪些已被人工确认”，写操作才限制角色。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_generation_access(generation, user)
    return (
        db.query(ComplianceManualReview)
        .filter(ComplianceManualReview.generation_id == generation_id)
        .order_by(ComplianceManualReview.rule_id)
        .all()
    )


@router.post(
    "/generations/{generation_id}/manual-reviews",
    response_model=ManualReviewOut,
)
def confirm_manual_review(
    generation_id: str,
    payload: ManualReviewCreate,
    db: Session = Depends(get_db),
    user: User = Depends(require_manual_reviewer),
) -> ComplianceManualReview:
    """人工确认一条 manual-only skipped 规则；同 rule_id 重复提交幂等覆盖。

    参数:
        generation_id: 生成版本 id；
        payload.rule_id: 必须属于当前 TikTok 平台的 manual_review_rule_ids；
        payload.fields: 被确认的缺失字段/data_id；不传时采用规则评估结果；
        payload.note: 复核备注（可选）。

    异常:
        404 生成记录不存在或无权访问；
        409 非 TikTok、没有待人工项、rule_id 不属于 manual-only（blocking skipped
            不能靠确认绕过）。

    为什么先重新评估再落库：不能信客户端传来的“人工确认了某条规则”，
    必须先证明它当前确实是 manual-only skipped，否则 blocking 缺数据会被
    一条伪造记录洗成可导出。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_generation_access(generation, user)
    if generation.platform != "tiktok":
        raise HTTPException(status_code=409, detail="只有 TikTok 生成记录需要人工复核确认")
    report = evaluate_platform_rules(generation)
    manual_rule_ids = list(report.get("manual_review_rule_ids") or [])
    if not manual_rule_ids:
        raise HTTPException(status_code=409, detail="当前生成记录没有待人工复核的平台规则")
    if payload.rule_id not in manual_rule_ids:
        raise HTTPException(
            status_code=409,
            detail=f"规则 {payload.rule_id} 不是可人工确认的 manual-only 项，不能绕过自动检查",
        )
    detail = next(
        (
            item
            for item in report.get("rules_skipped_details", [])
            if item.get("rule_id") == payload.rule_id
        ),
        {},
    )
    default_fields = list(detail.get("missing_fields") or detail.get("manual_fields") or [])
    fields = payload.fields if payload.fields is not None else default_fields
    review = (
        db.query(ComplianceManualReview)
        .filter(
            ComplianceManualReview.generation_id == generation_id,
            ComplianceManualReview.rule_id == payload.rule_id,
        )
        .one_or_none()
    )
    if review is None:
        review = ComplianceManualReview(
            id=str(uuid4()),
            generation_id=generation_id,
            rule_id=payload.rule_id,
        )
        db.add(review)
    review.fields = list(dict.fromkeys(str(item) for item in fields))
    review.note = payload.note
    review.confirmed_by = user.display_name
    review.confirmed_by_id = user.id
    review.confirmed_at = datetime.now(UTC)
    review.status = payload.status
    db.commit()
    db.refresh(review)
    return review


def _change_manual_review_status(
    generation_id: str,
    rule_id: str,
    status: str,
    payload: ManualReviewAction | None,
    db: Session,
    user: User,
) -> ComplianceManualReview:
    """把人工复核记录切到 revoked/rejected；重复调用幂等返回当前记录。

    撤销/驳回不会删除记录；审计字段记录最近一次动作。再次 confirm 时只把
    status 改回 confirmed（confirmed_* 更新，撤销痕迹保留），所以历史可追溯。
    没有确认记录时返回 404，避免对从未确认的规则创建“空撤销”。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_generation_access(generation, user)
    if generation.platform != "tiktok":
        raise HTTPException(status_code=409, detail="只有 TikTok 生成记录需要人工复核")
    review = (
        db.query(ComplianceManualReview)
        .filter(
            ComplianceManualReview.generation_id == generation_id,
            ComplianceManualReview.rule_id == rule_id,
        )
        .one_or_none()
    )
    if review is None:
        action = "撤销" if status == "revoked" else "驳回"
        raise HTTPException(status_code=404, detail=f"该规则尚无人工复核记录，无法{action}")
    if review.status == status:
        # 幂等：重复调用不改 revoked_by/at/review_note，直接返回当前状态。
        return review
    review.status = status
    review.revoked_by = user.display_name
    review.revoked_at = datetime.now(UTC)
    review.review_note = (
        (payload.review_note if payload.review_note is not None else payload.note)
        if payload is not None
        else None
    )
    db.commit()
    db.refresh(review)
    return review


@router.post(
    "/generations/{generation_id}/manual-reviews/{rule_id}/revoke",
    response_model=ManualReviewOut,
)
def revoke_manual_review(
    generation_id: str,
    rule_id: str,
    payload: ManualReviewAction | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_manual_reviewer),
) -> ComplianceManualReview:
    """撤销人工确认（status=revoked）；重复撤销幂等返回当前记录。

    撤销后规则立即回到未确认，导出会重新 409 并列该 rule_id/字段；
    审计信息写入 revoked_by/revoked_at/review_note。
    """
    return _change_manual_review_status(
        generation_id, rule_id, "revoked", payload, db, user
    )


@router.post(
    "/generations/{generation_id}/manual-reviews/{rule_id}/reject",
    response_model=ManualReviewOut,
)
def reject_manual_review(
    generation_id: str,
    rule_id: str,
    payload: ManualReviewAction | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_manual_reviewer),
) -> ComplianceManualReview:
    """驳回人工确认（status=rejected）；重复驳回幂等返回当前记录。

    驳回同样使导出回到 409；再次 confirm 可覆盖为 confirmed。
    """
    return _change_manual_review_status(
        generation_id, rule_id, "rejected", payload, db, user
    )


@router.post(
    "/generations/{generation_id}/compliance/{rule_id}",
    response_model=PlatformComplianceCheck | ComplianceCheck,
)
def check_generation_item(
    generation_id: str,
    rule_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> dict:
    """只重判单条规则，不落库；规则 id 不存在返回 404。

    用于前端“点某条问题看是否已修复”的即时反馈，正式结论仍走 commit。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=409, detail="请先生成文案，再提交合规检查")
    _assert_generation_access(generation, user)
    allowed_rule_ids = {item["rule_id"] for item in RULE_SPECS}
    if generation.platform == "tiktok":
        allowed_rule_ids |= platform_rule_ids()
    if rule_id not in allowed_rule_ids:
        raise HTTPException(status_code=404, detail="合规规则不存在")
    return assess_single(generation, rule_id)


@router.post(
    "/generations/{generation_id}/compliance/{rule_id}/suggest",
    response_model=ComplianceFixSuggestion,
)
def suggest_generation_compliance_fix(
    generation_id: str,
    rule_id: str,
    payload: ComplianceFixSuggestionRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> dict:
    """为某条合规问题生成修改建议（可调用 LLM）。

    rule_id 不存在 404；文案/样衣缺失 409——建议必须基于真实文案，
    否则模型只能凭空编。返回结构含分字段建议和 mock 标记。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=409, detail="请先生成文案，再请求修改建议")
    _assert_generation_access(generation, user)
    spec = next((item for item in RULE_SPECS if item["rule_id"] == rule_id), None)
    if spec is None:
        raise HTTPException(status_code=404, detail="合规规则不存在")
    product = db.get(Product, generation.product_id)
    if not product:
        raise HTTPException(status_code=409, detail="样衣不存在")
    suggestion = suggest_compliance_fix(
        product,
        generation,
        rule_id,
        str(spec["category"]),
        payload.message if payload else str(spec["what"]),
        payload.suggestion if payload else "",
    )
    return {"rule_id": rule_id, **suggestion}


@router.post("/generations/{generation_id}/export")
def export_generation(
    generation_id: str,
    payload: ExportRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> Response:
    """导出文案包 zip：listing、尺码表、合规、属性、套图、manifest。

    合规 2.0：未确认/非 active/stale/通用高风险(high) 返回 409；通用 warn
    不再阻断导出，而是写入 warnings header 与 manifest。TikTok 平台规则
    仅作参考（reference_only=true），计算失败也不阻断；payload.content
    覆盖时视为改稿，旧确认/合规快照失效，必须重新确认后再导出。导出的
    通用报告直接复用闸门确认过的同一份 generation.compliance_report，
    不再调用 check_listing 另算一套。长图失败不阻断导出。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_generation_access(generation, user)
    product = generation.product
    content = payload.content if payload and payload.content else generation.content
    # 统一闸门：active、确认、商品事实 stale、通用合规无 high。
    require_generation_ready(
        db,
        product,
        generation,
        action="export",
        content=content,
    )
    snapshot = Generation(
        id=generation.id,
        product_id=generation.product_id,
        platform=generation.platform,
        language=generation.language,
        variant=generation.variant,
        market_region=(
            generation.market_region
            or getattr(generation.product, "market_region", None)
            or "GLOBAL"
        ),
        content=content,
        compliance_score=generation.compliance_score,
        cost_cny=generation.cost_cny,
        latency_ms=generation.latency_ms,
        created_at=generation.created_at,
    )
    snapshot.product = product
    # 复用闸门刚确认过的同一份报告；深拷一份再叠加平台参考字段，
    # 避免把请求级的 platform_* 覆盖写回数据库快照。
    report = json.loads(json.dumps(generation.compliance_report or {}))
    # 只有通用高风险(high)阻断；warn 与低分（由 warn 造成）允许导出并带警告。
    if (report.get("counts") or {}).get("high", 0) > 0:
        raise HTTPException(
            status_code=409,
            detail="当前合规存在高风险项，请先修复后再导出",
        )
    report["reference_only"] = True
    # TikTok 平台报告仅作为参考附带进 manifest/compliance_report：
    # 即使平台有 warn/high、缺数据、未确认人工项或计算失败，也不改变
    # 通用 export_allowed，不阻断导出。
    if generation.platform == "tiktok":
        try:
            platform_report = _build_platform_report(db, generation, content)
        except Exception:  # noqa: BLE001 - 平台参考失败不能影响通用导出
            platform_report = None
        if platform_report is not None:
            report.update(
                {
                    "platform": "tiktok",
                    "platform_score": platform_report.get("platform_score"),
                    "platform_export_allowed": platform_report.get(
                        "platform_export_allowed"
                    ),
                    "platform_checks": platform_report.get("platform_checks", []),
                    "platform_skipped": platform_report.get("platform_skipped", 0),
                    "platform_fallback": platform_report.get("platform_fallback", False),
                    "manual_review_required": platform_report.get(
                        "manual_review_required", False
                    ),
                    "manual_fields": platform_report.get("manual_fields", []),
                    "manual_review_rule_ids": platform_report.get(
                        "manual_review_rule_ids", []
                    ),
                    "manual_review_warning": platform_report.get(
                        "manual_review_warning"
                    ),
                    "manual_reviews": platform_report.get("manual_reviews", []),
                    "manual_review_confirmed": platform_report.get(
                        "manual_review_confirmed", False
                    ),
                    "manual_review_pending_rule_ids": platform_report.get(
                        "manual_review_pending_rule_ids", []
                    ),
                    "platform_blocking_skipped": platform_report.get(
                        "platform_blocking_skipped", []
                    ),
                    "rules_version": platform_report.get("rules_version")
                    or report["rules_version"],
                    "rules_applied": platform_report.get("rules_applied", []),
                    "rules_skipped": platform_report.get("rules_skipped", []),
                    "rules_skipped_details": platform_report.get(
                        "rules_skipped_details", []
                    ),
                    "rule_sources": platform_report.get("rule_sources", []),
                    "market_region": platform_report.get("market_region", "GLOBAL"),
                    "platform_error": platform_report.get("platform_error"),
                    "reference_only": True,
                }
            )
        else:
            report.update(
                {
                    "platform": "tiktok",
                    "platform_checks": [],
                    "platform_score": None,
                    "platform_export_allowed": None,
                    "platform_fallback": True,
                    "platform_error": "平台规则参考暂不可用，不影响通用合规与导出",
                    "manual_review_required": False,
                    "manual_fields": [],
                    "manual_review_rule_ids": [],
                    "manual_review_warning": None,
                    "manual_reviews": [],
                    "manual_review_confirmed": True,
                    "manual_review_pending_rule_ids": [],
                    "platform_blocking_skipped": [],
                    "reference_only": True,
                }
            )
    # 历史 AI 背景不再进入第 6 步素材包；只导出标准套图、AI 模特和用户自定义图。
    set_images = [
        image
        for image in db.query(ProductImage)
        .filter(ProductImage.product_id == generation.product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
        if image.kind != "background"
    ]
    detail_png = None
    if set_images:
        try:
            detail_png = build_ordered_long_image(product, set_images)
        except ValueError:
            detail_png = None
    data, filename = build_export(snapshot, product, set_images, detail_png, report)
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Export-Files": "listing,size_chart,compliance,attributes,images,manifest",
    }
    warnings = report.get("warnings") or []
    if warnings:
        # 警告列表进响应头（ASCII JSON，避免中文 header 编码问题）和 manifest，
        # 调用方不必解压也能看到“这次导出带了哪些非阻断提醒”。
        headers["X-Compliance-Warning-Count"] = str(len(warnings))
        headers["X-Compliance-Warnings"] = json.dumps(
            warnings, ensure_ascii=True, separators=(",", ":")
        )
    if report.get("manual_review_required"):
        headers["X-Compliance-Warning"] = "manual-review-required"
        headers["X-Manual-Review-Fields"] = ",".join(report.get("manual_fields") or [])
        headers["X-Manual-Review-Confirmed"] = (
            "true" if report.get("manual_review_confirmed") else "false"
        )
    return Response(
        content=data,
        media_type="application/zip",
        headers=headers,
    )



# ==================== 评测与知识库 ====================
@router.get("/eval/summary")
def eval_summary() -> dict:
    """评测汇总：读取离线评测产出的指标（公开只读）。"""
    return get_eval_summary()


@router.get("/knowledge/search")
def knowledge_search(q: str, limit: int = 4, db: Session = Depends(get_db)) -> dict:
    """知识库检索：返回与 query 最相关的知识块，供 RAG 溯源。"""
    results = search_knowledge(q, limit=limit, db=db)
    return {"query": q, "count": len(results), "results": results}



# ==================== 标注 / 复核 ====================
def _annotation_out(
    annotation: Annotation | None,
    db: Session,
    labelers: dict[str, User] | None = None,
) -> AnnotationOut | None:
    """把 Annotation 转成响应，并补上原标注员账号/显示名。

    传入 ``labelers`` 时使用批量查询结果；未传时保持单条查询兼容。
    """
    if annotation is None:
        return None
    payload = AnnotationOut.model_validate(annotation)
    if annotation.labeler_id:
        labeler = (
            labelers.get(annotation.labeler_id)
            if labelers is not None
            else db.get(User, annotation.labeler_id)
        )
        if labeler is not None:
            payload = payload.model_copy(
                update={
                    "labeler_username": labeler.username,
                    "labeler_display_name": labeler.display_name,
                }
            )
    return payload


def _annotation_scope_query(db: Session, user: User):
    """按角色限定可见的标注样衣（统计与队列共用，避免两处口径漂移）。

    labeler 只能看到还没人标注的 + 自己认领的；reviewer 只看已提交/已复核；
    admin（以及其他后台角色）看全量。这里只返回 Product 查询，状态过滤由调用方加。
    """
    query = (
        db.query(Product)
        .outerjoin(Annotation, Annotation.product_id == Product.id)
        .filter(Product.dataset_type == "annotation")
    )
    if user.role == "labeler":
        query = query.filter(
            or_(Annotation.id.is_(None), Annotation.labeler_id == user.id)
        )
    elif user.role == "reviewer":
        query = query.filter(Annotation.status.in_(("submitted", "reviewed")))
    return query


@router.get("/annotations/fields")
def annotation_fields(
    garment_type: str = "bra",
    _: User = Depends(get_current_user),
) -> dict:
    """返回标注字段定义（前端动态渲染表单，登录即可读）。

    garment_type 决定 8 个识别属性；另附 3 个选填结构化字段
    （材质成分/洗护说明/尺码范围），不传 garment_type 默认 bra。
    """
    return {"fields": annotation_fields_for(garment_type)}


@router.get("/annotations/stats", response_model=AnnotationStats)
def annotation_stats(
    user: User = Depends(require_roles("admin", "labeler", "reviewer")),
    db: Session = Depends(get_db),
) -> AnnotationStats:
    """标注统计。

    口径与队列一致（按角色可见范围）：
    - labeler：无标注/草稿/驳回/自己的提交/已复核；pending=无标注+草稿+驳回；
    - reviewer：仅 submitted + reviewed；pending=submitted；
    - admin：全局；pending=无标注+草稿+驳回。
    rejected 单独返回，前端可显示“待修改”。
    """
    rows = _annotation_scope_query(db, user).with_entities(Annotation.status).all()
    counts: dict[str, int] = {}
    for (status,) in rows:
        key = status or "none"
        counts[key] = counts.get(key, 0) + 1
    total = sum(counts.values())
    submitted = counts.get("submitted", 0)
    reviewed = counts.get("reviewed", 0)
    rejected = counts.get("rejected", 0)
    draft = counts.get("none", 0) + counts.get("draft", 0)
    # 复核员的“待办”是待复核（submitted），不能拿总可见数减已复核；
    # 标注员/管理员的 pending 才是尚未进入复核的数量（无标注+草稿+驳回）。
    pending = (
        submitted
        if user.role == "reviewer"
        else max(0, total - submitted - reviewed)
    )
    return AnnotationStats(
        total=total,
        pending=pending,
        draft=draft,
        rejected=rejected,
        submitted=submitted,
        reviewed=reviewed,
    )


@router.get("/annotations/queue", response_model=list[AnnotationQueueItem])
def annotation_queue(
    status: str = "all",
    limit: int = 200,
    user: User = Depends(require_roles("admin", "labeler", "reviewer")),
    db: Session = Depends(get_db),
) -> list[dict]:
    """标注/复核队列。

    权限与过滤:
    - labeler：只看“未标注”或“自己标注”的样衣，不能抢别人的；
    - reviewer：只看已提交/已复核，草稿不进入复核视野；
    - admin：看全部。
    status 过滤：非 reviewer 的 pending 映射为“无标注/草稿/驳回”（与 stats.pending 一致），
    rejected 返回被驳回待修改；reviewer 只有 submitted/reviewed，pending 映射 submitted。
    limit 默认 200、夹在 1..500：前端分页需要超过 200 条时仍能取到，
    同时防止一次拉全库。
    """
    visibility = _annotation_scope_query(db, user)
    query = visibility.add_entity(Annotation)

    if user.role == "reviewer":
        if status in {"pending", "draft", "submitted"}:
            query = query.filter(Annotation.status == "submitted")
        elif status == "reviewed":
            query = query.filter(Annotation.status == "reviewed")
        elif status == "rejected":
            # reviewer 的可见范围在 _annotation_scope_query 已限定为 submitted/reviewed，
            # rejected 永远不可见；这里显式返回空集，避免落到 else 把全部待复核数据拉出来。
            query = query.filter(Annotation.id.is_(None))
        else:
            query = query.filter(Annotation.status.in_(("submitted", "reviewed")))
    else:
        if status == "pending":
            query = query.filter(
                or_(
                    Annotation.id.is_(None),
                    Annotation.status.in_(("draft", "rejected")),
                )
            )
        elif status in {"draft", "rejected", "submitted", "reviewed"}:
            query = query.filter(Annotation.status == status)

    rows = (
        query.order_by(Product.created_at.desc()).limit(max(1, min(limit, 500))).all()
    )

    labeler_ids = {
        annotation.labeler_id
        for _, annotation in rows
        if annotation is not None and annotation.labeler_id
    }
    labelers = (
        {u.id: u for u in db.query(User).filter(User.id.in_(labeler_ids)).all()}
        if labeler_ids
        else {}
    )
    items: list[dict] = []
    for product, annotation in rows:
        items.append(
            {
                "product": ProductOut.model_validate(product),
                "annotation": _annotation_out(annotation, db, labelers),
                "progress": progress(annotation.labels, product.garment_type)
                if annotation
                else 0,
            }
        )
    return items


@router.get("/annotations/export")
def annotation_export(
    _: User = Depends(require_roles("reviewer", "admin")),
    db: Session = Depends(get_db),
) -> Response:
    """导出已复核标注为 JSONL（reviewer/admin）。

    只导出 status=reviewed：未复核数据不能进训练集；
    X-Annotation-Count 用换行数统计，方便调用方校验条数。
    """
    data = submitted_jsonl(db)
    count = data.count("\n")
    return Response(
        content=data,
        media_type="application/x-ndjson; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="bugu-annotations.jsonl"',
            "X-Annotation-Count": str(count),
        },
    )


@router.get("/annotations/{product_id}")
def get_annotation(
    product_id: str,
    user: User = Depends(require_roles("admin", "labeler", "reviewer")),
    db: Session = Depends(get_db),
) -> dict:
    """读取某样衣的标注详情（登录）。

    labeler 只能看自己标注的样本，否则 403；
    reviewer 只能看已提交/已复核，草稿对其不可见。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    annotation = (
        db.query(Annotation).filter(Annotation.product_id == product_id).one_or_none()
    )

    if user.role == "reviewer":
        # 复核员只能看已进入复核流程的样本；未标注/草稿/驳回都不可见。
        if annotation is None or annotation.status not in {"submitted", "reviewed"}:
            raise HTTPException(status_code=403, detail="该样本尚未提交复核")
    elif user.role == "labeler" and annotation is not None:
        if annotation.labeler_id is not None and annotation.labeler_id != user.id:
            raise HTTPException(status_code=403, detail="只能查看自己标注的样本")

    return {
        "product": ProductOut.model_validate(product),
        "annotation": _annotation_out(annotation, db),
        "progress": progress(annotation.labels, product.garment_type)
        if annotation
        else 0,
    }


@router.put("/annotations/{product_id}", response_model=AnnotationOut)
def save_annotation(
    product_id: str,
    payload: AnnotationSave,
    user: User = Depends(require_roles("labeler", "admin")),
    db: Session = Depends(get_db),
) -> AnnotationOut:
    """保存标注草稿（upsert）。

    已提交/已复核的样本不能直接改（409），必须先走驳回流程；
    被驳回（rejected）的样本再次保存会回到 draft，并清空复核人和意见，
    让标注员按意见修改后重新提交。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    errors = validate_option_values(
        payload.labels, product.garment_type
    ) + validate_structured_fields(payload.labels)
    if errors:
        raise HTTPException(status_code=422, detail="；".join(errors))

    annotation = (
        db.query(Annotation).filter(Annotation.product_id == product_id).one_or_none()
    )
    if annotation is not None and annotation.status in {"submitted", "reviewed"}:
        raise HTTPException(status_code=409, detail="已提交或已复核的样本不能直接修改")

    try:
        annotation = upsert_annotation(
            db,
            product,
            user=user,
            labels=payload.labels,
            notes=payload.notes,
        )
    except AnnotationPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    if annotation.status == "rejected":
        annotation.status = "draft"
        annotation.reviewer = None
        annotation.reviewer_id = None
        annotation.review_note = None
        annotation.reviewed_at = None
        db.commit()
        db.refresh(annotation)
    return _annotation_out(annotation, db)


@router.post("/annotations/{product_id}/submit", response_model=AnnotationOut)
def submit_annotation(
    product_id: str,
    payload: AnnotationSubmit,
    user: User = Depends(require_roles("labeler", "admin")),
    db: Session = Depends(get_db),
) -> AnnotationOut:
    """提交标注，进入复核队列。

    校验顺序：归属（只能提交自己的）→ 状态（不能重复提交）→ 字段完整性。
    字段缺失返回 422 并列出缺哪些，前端可直接定位；
    提交成功把 Product.status 置为 annotated，标记它已进入标注旁路。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    errors = validate_option_values(
        payload.labels, product.garment_type
    ) + validate_structured_fields(payload.labels)
    if errors:
        raise HTTPException(status_code=422, detail="；".join(errors))

    annotation = (
        db.query(Annotation).filter(Annotation.product_id == product_id).one_or_none()
    )
    if annotation is not None:
        if (
            annotation.labeler_id is not None
            and annotation.labeler_id != user.id
            and user.role != "admin"
        ):
            raise HTTPException(status_code=403, detail="只能提交自己标注的样本")
        if annotation.status in {"submitted", "reviewed"}:
            raise HTTPException(status_code=409, detail="该样本已提交，无需重复提交")
        if payload.labels:
            annotation.labels = normalize_labels(payload.labels, product.garment_type)
        if payload.notes is not None:
            annotation.notes = payload.notes
        if annotation.labeler_id is None:
            # 认证上线前创建的历史标注行没有 labeler_id：首次提交时认领。
            annotation.labeler_id = user.id
            annotation.labeler = user.display_name
    else:
        # 新行先在当前事务里构建；字段完整性校验通过前不 commit，避免半成品入库。
        annotation = Annotation(
            id=str(uuid4()),
            product_id=product.id,
            labels=normalize_labels(payload.labels, product.garment_type),
            notes=payload.notes,
            labeler=user.display_name,
            labeler_id=user.id,
        )
        db.add(annotation)

    missing = validate_for_submit(annotation.labels, product.garment_type)
    if missing:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail=f"还有 {len(missing)} 项未标注：{'、'.join(missing)}",
        )

    annotation.labels = normalize_labels(annotation.labels, product.garment_type)
    annotation.status = "submitted"
    annotation.reviewer = None
    annotation.reviewer_id = None
    annotation.review_note = None
    annotation.reviewed_at = None
    product.status = "annotated"
    db.commit()
    db.refresh(annotation)
    return _annotation_out(annotation, db)


@router.post("/annotations/{product_id}/review", response_model=AnnotationOut)
def review_annotation(
    product_id: str,
    payload: AnnotationReview,
    user: User = Depends(require_roles("reviewer", "admin")),
    db: Session = Depends(get_db),
) -> AnnotationOut:
    """复核标注：通过（reviewed）或驳回（rejected）。

    只有 submitted 能复核；不能复核自己标注的样本（403）；
    驳回必须写原因（422），否则标注员不知道要改什么。
    """
    annotation = (
        db.query(Annotation)
        .filter(Annotation.product_id == product_id)
        .with_for_update()
        .one_or_none()
    )
    if not annotation:
        raise HTTPException(status_code=404, detail="标注记录不存在")
    if annotation.status != "submitted":
        raise HTTPException(status_code=409, detail="只有已提交的标注可以复核")
    if annotation.labeler_id == user.id:
        raise HTTPException(status_code=403, detail="不能复核自己标注的样本")
    if payload.decision == "rejected" and not (payload.note or "").strip():
        raise HTTPException(status_code=422, detail="驳回必须填写原因")

    if payload.decision == "reviewed":
        # 复核通过是训练数据的最后一道门：成分合计/词条不合法时不允许通过。
        product = db.get(Product, product_id)
        errors = validate_option_values(
            annotation.labels, product.garment_type if product else "bra"
        ) + validate_structured_fields(annotation.labels)
        if errors:
            raise HTTPException(
                status_code=422, detail="标注内容校验未通过：" + "；".join(errors)
            )

    now = datetime.now(UTC)
    note = (payload.note or "").strip() or None
    history = list(annotation.review_history or [])
    history.append(
        {
            "decision": payload.decision,
            "note": note,
            "reviewer": user.display_name,
            "reviewer_id": user.id,
            "at": now.isoformat(),
        }
    )
    annotation.reviewer = user.display_name
    annotation.reviewer_id = user.id
    # review_note 只保留“当前生效的驳回原因”；通过后清空，历史在 review_history。
    annotation.review_note = note if payload.decision == "rejected" else None
    annotation.review_history = history
    annotation.reviewed_at = now
    annotation.status = payload.decision
    db.commit()
    db.refresh(annotation)
    return _annotation_out(annotation, db)
