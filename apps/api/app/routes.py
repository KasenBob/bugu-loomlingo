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
产品与图片：GET/POST /products/{id}/images、POST /products/{id}/backgrounds/generate、
POST /products/{id}/image-set/generate、/image-set/generate-with-background、
POST /products/{id}/model-image/generate（实验：全躯干正面/35°/65°）、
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
匿名（get_optional_user）：商品/图片列表、长图、图片导出、详情页、评测、知识库；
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
- generate_product_background：只写一张背景图，写盘后直接 db.commit() 并返回；
  它没有回滚清理逻辑，commit 失败时已写文件会残留（重试会生成新文件名）。
- image-set/generate-with-background：先让标准套图独立 commit，再单独 commit 背景；
  背景失败只回 warning（HTTP 200），已提交的 5 张标准图不受影响。
- model-image/generate：先锁样衣行并按 +3 预检 20 张，再顺序生成/裁切 3 张；
  单张失败只写 warning，成功几张落盘几张；三张全失败才 502，已有套图不动。
- 删除类先 commit 再删文件（数据库为准）；批量生成用独立 Session，主请求只汇总结果。

【分页/排序】列表用固定上限（50/20/100/200）而非游标分页，演示场景足够；
套图按 sort_order：上传图从 0 开始，AI 套图从 5 开始，长图/zip 都按此顺序。

【六步位置】完整承载第 1–6 步与标注/评测旁路；步骤派生在 services/workflow.py。
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from PIL import Image
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_user, get_optional_user, require_roles
from app.config import get_settings
from app.db import SessionLocal, get_db
from app.eval.service import get_eval_summary
from app.models import Annotation, Generation, Product, ProductImage, User
from app.schemas import (
    ActiveGenerationUpdate,
    AnnotationOut,
    AnnotationQueueItem,
    AnnotationReview,
    AnnotationSave,
    AnnotationStats,
    AnnotationSubmit,
    AttributeUpdate,
    BackgroundGenerateRequest,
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
    ImageSetWithBackgroundOut,
    ImageSetWithBackgroundRequest,
    ModelDetailPolicy,
    ModelImageOut,
    ModelImageRequest,
    ProductCreate,
    ProductImageOut,
    ProductOut,
    ProductWorkflowOut,
    SizeChartUpdate,
    TranslateBatchOut,
    TranslateBatchRequest,
    TranslateOut,
    TranslateRequest,
    UploadOut,
)
from app.services.annotation import (
    ANNOTATION_FIELDS,
    AnnotationPermissionError,
    normalize_labels,
    progress,
    submitted_jsonl,
    upsert_annotation,
    validate_for_submit,
)
from app.services.compliance_llm import (
    RULE_SPECS,
    RULES_VERSION,
    assess_compliance,
    assess_single,
    score_checks,
)
from app.services.content import build_listing
from app.services.detail_page import build_detail_page
from app.services.export import build_export, build_image_set_export
from app.services.image_edit import (
    MODEL_SHOTS,
    ImageEditError,
    build_prompt,
    generate_background,
    generate_model_images,
)
from app.services.image_set import build_image_set
from app.services.llm import CopyGenerationError, suggest_compliance_fix, translate_text
from app.services.long_image import build_ordered_long_image
from app.services.recognition import recognize
from app.services.retrieval import retrieve_for_product, search_knowledge
from app.services import visual_detail
from app.services.workflow import (
    build_product_workflow,
    generation_ready_error,
    resolve_active_generation,
)

logger = logging.getLogger(__name__)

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

# 组合接口中“标准套图成功、AI 背景失败”的固定提示。
# 用常量而不是散落字符串，测试和前端都能按同一句话断言/展示。
BACKGROUND_FAILED_WARNING = "背景生成失败，已保留标准套图"


def _assert_product_access(product: Product | None, user: User | None) -> None:
    """普通卖家只能访问自己的样衣。

    为什么用 404 而不是 403：403 等于告诉对方“这个 id 存在但不给你看”，
    可以被用来枚举他人样衣；统一 404 让“不存在”和“无权限”不可区分。
    管理员/标注员/复核员不受 owner 限制，便于代运营和标注。
    """
    if product is None:
        return
    if user is not None and user.role == "user" and product.owner_id != user.id:
        raise HTTPException(status_code=404, detail="样衣不存在")


def _assert_generation_access(
    generation: Generation | None, user: User | None
) -> None:
    """生成记录的归属校验：普通卖家只能访问自己样衣下的文案。

    参数:
        generation: 已查出的 ORM 记录（不会为 None，调用方先判 404）；
        user: 当前用户，可为 None（匿名）。
    """
    if generation is None or user is None or user.role != "user":
        return
    product = generation.product
    if product is None or product.owner_id != user.id:
        raise HTTPException(status_code=404, detail="生成记录不存在")


def _validate_image(content: bytes) -> None:
    """用 Pillow 真正解码一次图片，校验“内容确实是图片且不太大”。

    为什么不能只看扩展名：改后缀的 HTML/压缩包也能叫 .jpg，Pillow 解码会失败；
    为什么限制像素：40MP 的图解码会吃掉数百 MB 内存，是廉价的 DoS 面。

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



# ==================== 通用：翻译 / 上传 ====================
@router.post("/translate/batch", response_model=TranslateBatchOut)
def translate_batch(payload: TranslateBatchRequest) -> TranslateBatchOut:
    """批量翻译（最多 20 条），用线程池并发调用翻译服务。

    为什么用线程池：翻译是网络 I/O，串行 20 条会让前端等十几秒；
    单条失败只记空串并计数 failed，不让整批 500。
    返回 translations 与输入等长，前端可按位置回填。
    """
    def translate_one(text: str) -> str:
        """翻译单条文本；调用失败返回空串，由调用方统计 failed。"""
        try:
            return translate_text(text, payload.target_language)[0]
        except CopyGenerationError:
            return ""

    with ThreadPoolExecutor(max_workers=4) as pool:
        translations = list(pool.map(translate_one, payload.texts))
    failed = sum(1 for item in translations if not item)
    return TranslateBatchOut(
        translations=translations,
        target_language=payload.target_language,
        model="batch",
        mock=False,
        failed=failed,
    )


@router.post("/translate", response_model=TranslateOut)
def translate(payload: TranslateRequest) -> TranslateOut:
    """单条翻译；翻译服务失败时返回 502，由前端提示稍后重试。

    model=="local" 表示走本地模板（未配置 DeepSeek Key 时的兜底），
    此时 mock=True，前端应提示“机器翻译草稿”。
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
async def upload_image(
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

    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="图片不能超过 10MB")
    _validate_image(content)

    filename = f"{uuid4().hex}{suffix}"
    directory = Path(settings.storage_dir)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / filename).write_bytes(content)
    return UploadOut(url=f"/media/{filename}", filename=filename)



# ==================== 产品与图片：上传、换背景、套图、长图、导出 ====================
@router.get("/products/{product_id}/images", response_model=list[ProductImageOut])
def list_product_images(
    product_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
) -> list[ProductImage]:
    """公开读取某样衣的套图，按 sort_order、创建时间排序。

    用 get_optional_user 而不是强制登录：演示页/分享页需要匿名可看；
    但普通卖家仍受 _assert_product_access 限制，看不到他人样衣。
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
async def add_product_image(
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
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="图片不能超过 10MB")
    _validate_image(content)
    rows = db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    if len(rows) >= 20:
        raise HTTPException(status_code=400, detail="单款套图最多 20 张")
    next_order = max((item.sort_order for item in rows), default=-1) + 1

    directory = Path(settings.storage_dir) / "sets" / product_id
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}{suffix}"
    target = directory / filename
    target.write_bytes(content)
    image = ProductImage(
        id=str(uuid4()),
        product_id=product_id,
        image_url=f"/media/sets/{product_id}/{filename}",
        filename=file.filename or filename,
        kind="upload",
        source="upload",
        sort_order=next_order,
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


def _persist_background_image(
    db: Session, product_id: str, scene: str, data: bytes
) -> ProductImage:
    """把 AI 生成的背景图落盘并插入 product_images，commit 后返回 ORM 行。

    参数:
        db: 当前请求的 Session；product_id: 样衣 id；
        scene: 场景 key，只用于生成可读文件名；
        data: 图像模型返回的图片字节。
    返回:
        ProductImage，kind=background、source=ai，sort_order 排在所有现有图片之后。
    异常:
        磁盘写入或 commit 失败时向上抛，由调用方决定是否回滚/报错。
    为什么单独抽出:
        单独换背景端点与“套图 + 背景”组合端点共用同一套落盘和排序规则，
        避免两处对 kind/source/sort_order 的约定漂移。
    """
    directory = Path(settings.storage_dir) / "backgrounds" / product_id
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}.png"
    target = directory / filename
    target.write_bytes(data)
    rows = db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    next_order = max((item.sort_order for item in rows), default=-1) + 1
    image = ProductImage(
        id=str(uuid4()),
        product_id=product_id,
        image_url=f"/media/backgrounds/{product_id}/{filename}",
        filename=f"ai-background-{scene}.png",
        kind="background",
        source="ai",
        sort_order=next_order,
    )
    db.add(image)
    db.commit()
    db.refresh(image)
    return image


def _persist_model_image(
    db: Session, product_id: str, shot_key: str, data: bytes
) -> ProductImage:
    """把一张裁好的全躯干模特图落盘并插入 product_images。

    参数:
        db: 当前请求的 Session；product_id: 样衣 id；
        shot_key: front/angle35/angle65，只用于可读文件名；
        data: 已裁成 3:4 的 PNG 字节。
    返回:
        ProductImage，kind=model、source=ai，sort_order 追加在所有图片之后。
    异常:
        写盘或 commit 失败向上抛；本函数负责删掉刚写的文件再抛，避免孤儿文件。
    为什么单独放 models/ 目录:
        模特图是“实验产物”，与 backgrounds/ 的换背景图分开存放，
        清理/迁移时可以按目录区分，不会误删正式套图。
    """
    directory = Path(settings.storage_dir) / "models" / product_id
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}.png"
    target = directory / filename
    target.write_bytes(data)
    rows = db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    next_order = max((item.sort_order for item in rows), default=-1) + 1
    image = ProductImage(
        id=str(uuid4()),
        product_id=product_id,
        image_url=f"/media/models/{product_id}/{filename}",
        filename=f"ai-model-{shot_key}.png",
        kind="model",
        source="ai",
        sort_order=next_order,
    )
    db.add(image)
    try:
        db.commit()
    except Exception:
        # 数据库没记住这行，磁盘文件也不能留；回滚后删除再抛给上层。
        db.rollback()
        target.unlink(missing_ok=True)
        raise
    db.refresh(image)
    return image


@router.post(
    "/products/{product_id}/backgrounds/generate",
    response_model=ProductImageOut,
    status_code=201,
)
def generate_product_background(
    product_id: str,
    payload: BackgroundGenerateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> ProductImage:
    """以样衣第一张图为原图，调用图像模型换背景。

    source 取 sort_order 最小的图片：它通常是用户上传的主图；
    文件缺失返回 404（数据库有记录但磁盘被清理），提示重新上传。
    生成图 kind=background、source=ai，排在套图末尾。

    异常:
        400 没有可用的原图；404 原图文件丢失；502 图像服务失败。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    source = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .first()
    )
    if not source:
        raise HTTPException(status_code=400, detail="请先上传样衣图片")
    relative = source.image_url.removeprefix("/media/")
    path = Path(settings.storage_dir) / relative
    if not path.is_file():
        raise HTTPException(status_code=404, detail="样衣图片文件不存在")

    try:
        result = generate_background(
            path.read_bytes(), build_prompt(payload.scene, product, payload.prompt)
        )
    except ImageEditError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return _persist_background_image(db, product_id, payload.scene, result)


# 实验入口：不并入 5+1 主流程，也不替换真实主图。
# t20 结论：正面全躯干可靠；35°/65° 侧身能转但角度不可控，需要多采样人工挑；
# 90°/背面必须补背面参考图，本次不生成。接口强制 review_required=True。
MODEL_REVIEW_WARNING = (
    "侧身角度为模型近似值，可能需多生成一次人工挑选；"
    "背面/90° 需补背面参考图，本次不生成。"
)
MODEL_DETAIL_FALLBACK_WARNING = "装饰归属未识别，需人工复核。"
MODEL_FRONT_DETAIL_WARNING = "正面装饰需人工比对是否保留/是否新增。"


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
    """一次生成固定 3 张全躯干“AI 模特图”（正面/约 35°/约 65°）。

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

    if payload and payload.generation_id:
        generation = db.get(Generation, payload.generation_id)
        if not generation or generation.product_id != product_id:
            raise HTTPException(status_code=404, detail="指定的文案不存在")

    extra_prompt = payload.prompt if payload else None

    # 锁样衣行：容量检查与最终插入之间不能有并发请求插队，否则会一起越过 20 张。
    db.execute(select(Product.id).where(Product.id == product_id).with_for_update())
    count = (
        db.query(func.count(ProductImage.id))
        .filter(ProductImage.product_id == product_id)
        .scalar()
        or 0
    )
    # 按 +3 预检而不是“生成几张算几张”：宁可 400，也不让第 1、2 张写进去后
    # 第 3 张才发现超限，留下半批数据。
    if count + len(MODEL_SHOTS) > 20:
        raise HTTPException(
            status_code=400,
            detail=(
                f"套图最多 20 张（含 {len(MODEL_SHOTS)} 张 AI 模特图），"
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
    relative = source.image_url.removeprefix("/media/") if source else None
    if not relative and product.image_url:
        relative = product.image_url.removeprefix("/media/")
    if not relative:
        raise HTTPException(status_code=400, detail="请先上传真实样衣主图")
    path = Path(settings.storage_dir) / relative
    if not path.is_file():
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
    results = generate_model_images(
        path.read_bytes(), extra_prompt, detail_analysis=detail_analysis
    )
    succeeded = [item for item in results if item.data is not None]
    failed = [item for item in results if item.error is not None]
    if not succeeded:
        # 三张全失败：没有可交付的图，直接 502；写库前失败，不会留下半批行。
        details = "；".join(
            f"{item.shot.label}：{item.error}" for item in failed
        )
        raise HTTPException(status_code=502, detail=f"AI 模特图生成失败：{details}")

    images = [
        _persist_model_image(db, product_id, item.shot.key, item.data)
        for item in succeeded
        if item.data is not None
    ]
    # 角度 warning 始终保留；细节识别失败/正面有装饰/低置信时再追加人工复核。
    detail_warning = _detail_warning(detail_analysis)
    warning = f"{MODEL_REVIEW_WARNING}{detail_warning}"
    if failed:
        # 部分成功仍返回 201：前端展示成功图，同时用 warning 告知哪张失败。
        details = "；".join(
            f"{item.shot.label}：{item.error}" for item in failed
        )
        warning = (
            f"部分 AI 模特图生成失败（{len(failed)}/{len(results)}）：{details}。"
            f"已返回 {len(images)} 张成功图；{MODEL_REVIEW_WARNING}{detail_warning}"
        )
    return ModelImageOut(
        images=[ProductImageOut.model_validate(image) for image in images],
        warning=warning,
        review_required=True,
        detail_policy=_detail_policy_summary(detail_analysis),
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
    target = Path(settings.storage_dir) / image.image_url.removeprefix("/media/")
    db.delete(image)
    db.commit()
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
    """为当前已确认、已过合规的文案生成 5 张 AI 套图。

    前置校验顺序（都返回 409，告诉前端该先做哪一步）:
    1. 有 active 文案；2. 指定版本就是 active；3. 文案已确认；4. 合规分 100。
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

    active = resolve_active_generation(db, product)
    if active is None:
        raise HTTPException(status_code=409, detail="请先生成宣传内容")
    if requested is not None and requested.id != active.id:
        raise HTTPException(
            status_code=409,
            detail="只能为当前文案版本生成套图，请先切换版本",
        )
    generation = active
    content = generation.content
    snapshot = Generation(
        id=generation.id,
        product_id=generation.product_id,
        platform=generation.platform,
        language=generation.language,
        variant=generation.variant,
        content=content,
        compliance_score=generation.compliance_score,
        cost_cny=generation.cost_cny,
        latency_ms=generation.latency_ms,
        created_at=generation.created_at,
    )
    if generation.content_confirmed_at is None:
        raise HTTPException(status_code=409, detail="请先确认对外文案")
    if generation.compliance_score is None or generation.compliance_score < 100:
        raise HTTPException(
            status_code=409,
            detail="当前文案未通过合规检查，请先完成第 4 步",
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
        Path(settings.storage_dir) / row.image_url.removeprefix("/media/")
        for row in generated_rows
    ]
    created: list[ProductImage] = []
    try:
        for index, (kind, data) in enumerate(rendered):
            filename = f"generated-{kind}-{uuid4().hex[:8]}.png"
            target = directory / filename
            target.write_bytes(data)
            written.append(target)
            image = ProductImage(
                id=str(uuid4()),
                product_id=product_id,
                image_url=f"/media/sets/{product_id}/{filename}",
                filename=f"{kind}.png",
                kind=kind,
                source="generated",
                sort_order=index,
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


@router.post(
    "/products/{product_id}/image-set/generate-with-background",
    response_model=ImageSetWithBackgroundOut,
)
def generate_image_set_with_background(
    product_id: str,
    payload: ImageSetWithBackgroundRequest | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_content_editor),
) -> ImageSetWithBackgroundOut:
    """一次请求生成 5 张标准套图，再补 1 张 AI 背景。

    复用 ``generate_image_set`` 完成全部前置校验（active 版本、文案确认、
    合规 100 分、20 张上限）和标准套图落盘；随后以“排序最靠前的图片”
    为原图调用图像模型换背景。两步各自 commit：

    - 标准套图提交成功后才生成背景，因此背景失败不会回滚已生成的 5 张图；
    - 背景成功时返回 6 张（5 标准 + 1 背景），失败时仍返回 HTTP 200、
      5 张标准图，并在 warning 写明“背景生成失败，已保留标准套图”。

    参数:
        product_id: 样衣 id；payload.generation_id: 可选文案版本，必须等于 active；
        payload.scene: home/commute/resort/studio，默认 home。
    返回:
        ImageSetWithBackgroundOut，images 只含本次新建的图，warning 可空。
    异常:
        404 样衣/指定文案不存在；409 前置步骤未完成；400 加入背景后会超过 20 张。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    _assert_product_access(product, user)

    # 先锁样衣行再数容量：否则两个组合请求可能同时通过“还差 1 张”的检查，
    # 各自加完背景后一起越过 20 张。generate_image_set 内部会对同一行再锁一次，
    # 同一事务内可重入，不会自锁。
    db.execute(select(Product.id).where(Product.id == product_id).with_for_update())
    # 20 张是“套图 + 上传图 + 背景图”的总上限。generated 行会被标准套图整体替换，
    # 所以先扣掉它们，再按“保留图 + 5 标准 + 1 背景”预检；否则会先成功生成 5 张、
    # 到背景落库时才超限，留下半套结果。
    rows = (
        db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    )
    replaceable = sum(1 for row in rows if row.source == "generated")
    kept = len(rows) - replaceable
    if kept + 6 > 20:
        raise HTTPException(
            status_code=400,
            detail="套图最多 20 张（含 AI 背景），请先删除一些图片",
        )

    generation_id = payload.generation_id if payload else None
    scene = payload.scene if payload else "home"
    created = generate_image_set(
        product_id=product_id,
        payload=ImageSetRequest(generation_id=generation_id),
        db=db,
        user=user,
    )

    # 标准套图已经 commit；下面任何 AI 失败都只降级为 warning，不能整批 500。
    db.refresh(product)
    images = list(created)
    warning: str | None = None
    try:
        source = (
            db.query(ProductImage)
            .filter(ProductImage.product_id == product_id)
            .order_by(ProductImage.sort_order, ProductImage.created_at)
            .first()
        )
        if not source:
            raise ImageEditError("没有可用的原图")
        path = Path(settings.storage_dir) / source.image_url.removeprefix("/media/")
        if not path.is_file():
            raise ImageEditError("原图文件不存在")
        result = generate_background(path.read_bytes(), build_prompt(scene, product))
        images.append(_persist_background_image(db, product_id, scene, result))
    except ImageEditError:
        warning = BACKGROUND_FAILED_WARNING

    return ImageSetWithBackgroundOut(images=images, warning=warning)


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
def get_ordered_long_image(product_id: str, db: Session = Depends(get_db)) -> Response:
    """按 sort_order 把套图拼成一张长图（PNG），公开可访问。

    没有图片时返回 409 而不是空图：前端可提示“先上传或生成套图”；
    Cache-Control: no-store 防止浏览器缓存旧长图（套图会变）。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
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
def export_product_images(product_id: str, db: Session = Depends(get_db)) -> Response:
    """导出套图 zip（含长图与 manifest），公开可访问。

    仍要求文案已确认：导出物要带去平台投放，未确认稿不应流出；
    长图生成失败时回退到详情页拼图，保证导出不因单张图失败而整体失败。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    generation = resolve_active_generation(db, product)
    if generation is None or generation.content_confirmed_at is None:
        raise HTTPException(status_code=409, detail="请先确认对外文案后再导出")
    images = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )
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
    product = Product(
        id=str(uuid4()),
        sku=sku,
        title=payload.title,
        image_url=payload.image_url,
        attributes={},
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
    return product


@router.get("/products", response_model=list[ProductOut])
def list_products(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
) -> list[Product]:
    """样衣列表：普通卖家只看自己的，管理员/标注员看全部。

    固定 limit 50 是演示取舍：数据量小，避免引入游标分页的复杂度；
    按 created_at 倒序，最近创建的排前面。
    """
    query = db.query(Product)
    if user is not None and user.role == "user":
        query = query.filter(Product.owner_id == user.id)
    return query.order_by(Product.created_at.desc()).limit(50).all()


@router.get("/products/{product_id}", response_model=ProductOut)
def get_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
) -> Product:
    """样衣详情；不存在或无权访问统一 404。"""
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    return product


@router.get("/products/{product_id}/workflow", response_model=ProductWorkflowOut)
def get_product_workflow(
    product_id: str,
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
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
    return product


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

    allowed = {field["key"] for field in ANNOTATION_FIELDS}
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
    db.commit()
    db.refresh(product)
    return product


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

    attrs = dict(product.attributes or {})
    attrs["size_chart"] = [row.model_dump() for row in payload.rows]
    product.attributes = attrs
    db.commit()
    db.refresh(product)
    return product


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
    required = [field["key"] for field in ANNOTATION_FIELDS]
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

    product.status = "confirmed"
    db.commit()
    db.refresh(product)
    return product


@router.delete("/products/{product_id}", status_code=204)
def delete_product(
    product_id: str,
    db: Session = Depends(get_db),
    _user: User = Depends(require_roles("admin")),
) -> Response:
    """删除样衣及其文案/图片/标注（仅 admin）。

    锁序：先对 product 行 FOR UPDATE，再动图片，和套图生成使用同一把锁，
    避免“删除 vs 重新生成套图”互相死锁。
    先收集文件路径，数据库删除 commit 成功后再删文件；
    文件删失败只留下垃圾，不会出现“数据库还有记录但文件没了”的坏页面。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    # 先锁 product 行再动图片，和“生成套图”使用同一把锁、同一顺序，
    # 避免删除与重新生成套图互相死锁。
    db.execute(select(Product.id).where(Product.id == product_id).with_for_update())

    image_url = product.image_url
    targets = [
        Path(settings.storage_dir) / image.image_url.removeprefix("/media/")
        for image in db.query(ProductImage).filter(ProductImage.product_id == product_id).all()
    ]
    if image_url and image_url.startswith("/media/"):
        targets.append(Path(settings.storage_dir) / Path(image_url).name)

    db.execute(delete(ProductImage).where(ProductImage.product_id == product_id))
    db.execute(delete(Generation).where(Generation.product_id == product_id))
    db.execute(delete(Annotation).where(Annotation.product_id == product_id))
    db.execute(delete(Product).where(Product.id == product_id))
    db.commit()

    # 数据库删除提交成功后再删文件：以数据库为准，文件删失败最多留下垃圾。
    for target in targets:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass

    return Response(status_code=204)


@router.post("/products/{product_id}/recognize", response_model=ProductOut)
def recognize_product(
    product_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_uploader),
) -> Product:
    """调用视觉服务识别样衣图片，覆盖 attributes 并置 recognized。

    识别结果包含每个字段的 value/confidence/evidence；识别失败异常直接上抛，
    由全局 500 处理——此时不应把旧属性清空，所以赋值发生在服务返回之后。
    """
    product = db.get(Product, product_id)
    _assert_product_access(product, user)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

    product.attributes = recognize(product.image_url)
    product.status = "recognized"
    db.commit()
    db.refresh(product)
    return product



# ==================== 文案生成：单条 / 批量 / 中文原稿 ====================
def _create_generation(
    db: Session,
    product: Product,
    platform: str,
    language: str,
    variant: str = "stable",
) -> Generation:
    """内部函数：为一组 平台×语言×版本 生成文案并落库。

    前置：属性已识别（有 items）且 workflow 判定可生成，否则 409。
    compliance_score 这里先写“展示分”（content["scores"]["comp"]），
    它不是真实合规结论；第 4 步 check_generation 会用规则引擎重算并覆盖。
    """
    reason = generation_ready_error(product)
    if reason:
        raise HTTPException(status_code=409, detail=reason)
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
    )
    generation = Generation(
        id=str(uuid4()),
        product_id=product.id,
        platform=platform,
        language=language,
        variant=variant,
        content=content,
        original_content=content,
        compliance_score=content["scores"]["comp"],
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
) -> Generation:
    """非中文文案生成前，先确保有一份中文原稿。

    为什么先中文：英文/印尼文/泰文都从同一份中文原稿翻译，术语和卖点一致。
    为什么删旧稿：同一 平台×版本 的未确认中文稿会被新稿替代，避免版本膨胀；
    已确认（content_confirmed_at 非空）的旧稿保留，不覆盖人工决定。
    """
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
    if payload.language != "zh":
        try:
            _create_chinese_original(db, product, payload.platform, payload.variant)
        except Exception:
            logger.exception("Chinese original generation failed")
    return _create_generation(
        db, product, payload.platform, payload.language, payload.variant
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
    for platform in platforms:
        try:
            zh = _create_chinese_original(db, product, platform, "stable")
            ids.append(zh.id)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Batch Chinese original generation failed")
            db.rollback()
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
                    .order_by(Generation.created_at.desc())
                    .first()
                )
                if existing is not None:
                    return existing.id
            generation = _create_generation(
                worker_db, worker_product, platform, language, "stable"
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
) -> list[Generation]:
    """某样衣的历史文案，最新 20 条；公开可读。"""
    product = db.get(Product, product_id)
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
def get_detail_page(generation_id: str, db: Session = Depends(get_db)) -> Response:
    """把文案渲染成详情页 PNG（公开）；生成/样衣不存在返回 404。"""
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    product = db.get(Product, generation.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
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
    if generation.content != payload.content:
        generation.content = payload.content
        generation.content_confirmed_at = None
    if recheck:
        generation.compliance_score = assess_compliance(generation)["score"]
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
    之后套图/导出拿到的是未确认稿。
    original_content 为空时补当前稿，保证第 5 步有对照基线。
    这里不重跑合规：第 4 步已经要求 100 分，确认只是人的最终签字。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_generation_access(generation, user)
    product = db.get(Product, generation.product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")
    active = resolve_active_generation(db, product)
    if active is None or active.id != generation.id:
        raise HTTPException(
            status_code=409,
            detail="只能确认当前文案版本，请先切换版本",
        )
    if generation.original_content is None:
        generation.original_content = generation.content
    generation.content_confirmed_at = func.now()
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
    generation.compliance_score = result["score"]
    generation.compliance_checks = result["checks"]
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
        generation.content_confirmed_at = None
        generation.compliance_score = None
    # 结论永远由服务端算：前端传来的 checks 只当展示数据。
    # 传 rule_id 时只重判该条，其余复用 generation 上最近一次完整结论；
    # 没传就整篇重跑规则引擎。
    base = generation.compliance_checks or []
    if payload.rule_id and base:
        updated = assess_single(generation, payload.rule_id)
        merged = [
            updated if item.get("rule_id") == payload.rule_id else item
            for item in base
        ]
        result = score_checks(generation, merged)
    else:
        result = assess_compliance(generation)
    generation.compliance_score = result["score"]
    generation.compliance_checks = result["checks"]
    db.commit()
    db.refresh(generation)
    return result


@router.post("/generations/{generation_id}/compliance/{rule_id}", response_model=ComplianceCheck)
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
    if rule_id not in {item["rule_id"] for item in RULE_SPECS}:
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

    未确认返回 409：导出物用于平台投放，必须是人确认过的稿。
    payload.content 可覆盖快照，让用户导出“当前编辑中的版本”而不先落库。
    长图失败不阻断导出（只少一张图），manifest 记录文件清单与合规结论。
    """
    generation = db.get(Generation, generation_id)
    if not generation:
        raise HTTPException(status_code=404, detail="生成记录不存在")
    _assert_generation_access(generation, user)
    if generation.content_confirmed_at is None:
        raise HTTPException(status_code=409, detail="请先确认对外文案后再导出")
    product = generation.product
    content = payload.content if payload and payload.content else generation.content
    snapshot = Generation(
        id=generation.id,
        product_id=generation.product_id,
        platform=generation.platform,
        language=generation.language,
        variant=generation.variant,
        content=content,
        compliance_score=generation.compliance_score,
        cost_cny=generation.cost_cny,
        latency_ms=generation.latency_ms,
        created_at=generation.created_at,
    )
    set_images = (
        db.query(ProductImage)
        .filter(ProductImage.product_id == generation.product_id)
        .order_by(ProductImage.sort_order, ProductImage.created_at)
        .all()
    )
    detail_png = None
    if set_images:
        try:
            detail_png = build_ordered_long_image(product, set_images)
        except ValueError:
            detail_png = None
    data, filename = build_export(snapshot, product, set_images, detail_png)
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Files": "listing,size_chart,compliance,attributes,images,manifest",
        },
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
@router.get("/annotations/fields")
def annotation_fields(_: User = Depends(get_current_user)) -> dict:
    """返回标注字段定义（前端动态渲染表单，登录即可读）。"""
    return {"fields": ANNOTATION_FIELDS}


@router.get("/annotations/stats", response_model=AnnotationStats)
def annotation_stats(
    _: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnnotationStats:
    """标注统计。

    draft 的口径：已建草稿 + 还没建标注的样衣；
    pending = total - submitted - reviewed，表示还没进入复核的数量。
    """
    total = db.query(Product).count()
    submitted = db.query(Annotation).filter(Annotation.status == "submitted").count()
    reviewed = db.query(Annotation).filter(Annotation.status == "reviewed").count()
    draft = (
        db.query(Annotation).filter(Annotation.status == "draft").count()
        + db.query(Product)
        .outerjoin(Annotation, Annotation.product_id == Product.id)
        .filter(Annotation.id.is_(None))
        .count()
    )
    return AnnotationStats(
        total=total,
        pending=max(0, total - submitted - reviewed),
        draft=draft,
        submitted=submitted,
        reviewed=reviewed,
    )


@router.get("/annotations/queue", response_model=list[AnnotationQueueItem])
def annotation_queue(
    status: str = "all",
    limit: int = 100,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    """标注/复核队列。

    权限与过滤:
    - labeler：只看“未标注”或“自己标注”的样衣，不能抢别人的；
    - reviewer：只看已提交/已复核，草稿不进入复核视野；
    - admin：看全部。
    status 过滤：pending 映射为“未标注或草稿”，submitted/reviewed 按标注状态；
    非 reviewer 的 pending 用 outerjoin + Annotation.id is null 找出未建标注的样衣。
    limit 夹在 1..200，防止一次拉全库。
    """
    query = db.query(Product, Annotation).outerjoin(
        Annotation, Annotation.product_id == Product.id
    )

    if user.role == "labeler":
        # 标注员只看“还没人标注”的样衣 + 自己已认领的样衣，避免抢别人的任务。
        query = query.filter(
            or_(Annotation.id.is_(None), Annotation.labeler_id == user.id)
        )
    elif user.role == "reviewer":
        # 复核员只看已提交/已复核：草稿属于标注员，不应进入复核视野。
        if status in {"pending", "draft", "submitted"}:
            query = query.filter(Annotation.status == "submitted")
        elif status == "reviewed":
            query = query.filter(Annotation.status == "reviewed")
        else:
            query = query.filter(Annotation.status.in_(("submitted", "reviewed")))

    if user.role != "reviewer":
        if status == "pending":
            query = query.filter(
                or_(Annotation.id.is_(None), Annotation.status == "draft")
            )
        elif status in {"draft", "submitted", "reviewed"}:
            query = query.filter(Annotation.status == status)

    rows = (
        query.order_by(Product.created_at.desc()).limit(max(1, min(limit, 200))).all()
    )

    items: list[dict] = []
    for product, annotation in rows:
        items.append(
            {
                "product": ProductOut.model_validate(product),
                "annotation": AnnotationOut.model_validate(annotation)
                if annotation
                else None,
                "progress": progress(annotation.labels) if annotation else 0,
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
    user: User = Depends(get_current_user),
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

    if annotation is not None:
        if (
            user.role == "labeler"
            and annotation.labeler_id is not None
            and annotation.labeler_id != user.id
        ):
            raise HTTPException(status_code=403, detail="只能查看自己标注的样本")
        if user.role == "reviewer" and annotation.status not in {
            "submitted",
            "reviewed",
        }:
            raise HTTPException(status_code=403, detail="该样本尚未提交复核")

    return {
        "product": ProductOut.model_validate(product),
        "annotation": AnnotationOut.model_validate(annotation) if annotation else None,
        "progress": progress(annotation.labels) if annotation else 0,
    }


@router.put("/annotations/{product_id}", response_model=AnnotationOut)
def save_annotation(
    product_id: str,
    payload: AnnotationSave,
    user: User = Depends(require_roles("labeler", "admin")),
    db: Session = Depends(get_db),
) -> Annotation:
    """保存标注草稿（upsert）。

    已提交/已复核的样本不能直接改（409），必须先走驳回流程；
    被驳回（rejected）的样本再次保存会回到 draft，并清空复核人和意见，
    让标注员按意见修改后重新提交。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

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
    return annotation


@router.post("/annotations/{product_id}/submit", response_model=AnnotationOut)
def submit_annotation(
    product_id: str,
    payload: AnnotationSubmit,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Annotation:
    """提交标注，进入复核队列。

    校验顺序：归属（只能提交自己的）→ 状态（不能重复提交）→ 字段完整性。
    字段缺失返回 422 并列出缺哪些，前端可直接定位；
    提交成功把 Product.status 置为 annotated，标记它已进入标注旁路。
    """
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="样衣不存在")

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
            annotation.labels = normalize_labels(payload.labels)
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
            labels=normalize_labels(payload.labels),
            notes=payload.notes,
            labeler=user.display_name,
            labeler_id=user.id,
        )
        db.add(annotation)

    missing = validate_for_submit(annotation.labels)
    if missing:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail=f"还有 {len(missing)} 项未标注：{'、'.join(missing)}",
        )

    annotation.labels = normalize_labels(annotation.labels)
    annotation.status = "submitted"
    annotation.reviewer = None
    annotation.reviewer_id = None
    annotation.review_note = None
    annotation.reviewed_at = None
    product.status = "annotated"
    db.commit()
    db.refresh(annotation)
    return annotation


@router.post("/annotations/{product_id}/review", response_model=AnnotationOut)
def review_annotation(
    product_id: str,
    payload: AnnotationReview,
    user: User = Depends(require_roles("reviewer", "admin")),
    db: Session = Depends(get_db),
) -> Annotation:
    """复核标注：通过（reviewed）或驳回（rejected）。

    只有 submitted 能复核；不能复核自己标注的样本（403）；
    驳回必须写原因（422），否则标注员不知道要改什么。
    """
    annotation = (
        db.query(Annotation).filter(Annotation.product_id == product_id).one_or_none()
    )
    if not annotation:
        raise HTTPException(status_code=404, detail="标注记录不存在")
    if annotation.status != "submitted":
        raise HTTPException(status_code=409, detail="只有已提交的标注可以复核")
    if annotation.labeler_id == user.id:
        raise HTTPException(status_code=403, detail="不能复核自己标注的样本")
    if payload.decision == "rejected" and not (payload.note or "").strip():
        raise HTTPException(status_code=422, detail="驳回必须填写原因")

    annotation.reviewer = user.display_name
    annotation.reviewer_id = user.id
    annotation.review_note = payload.note
    annotation.reviewed_at = datetime.now(UTC)
    annotation.status = payload.decision
    db.commit()
    db.refresh(annotation)
    return annotation
