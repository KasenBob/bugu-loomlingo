"""HTTP 请求/响应模型（Pydantic v2）：路由的入参校验与出参序列化都定义在这里。

【职责】
1. 用类型和 Field 约束把“前端能传什么”写死，非法请求在进入业务前变成 422；
2. 定义响应形状，避免 ORM 对象细节（密码哈希等）泄露到 JSON；
3. 用 Literal 枚举业务取值范围，和数据库/服务层的取值保持一致。

【被谁调用】
- routes.py、auth_routes.py 的 `response_model=` 与函数参数；
- tests/ 直接构造这些模型做接口测试。

【关键数据流】
请求 JSON → FastAPI 按模型校验 → 路由拿到模型对象 → 业务/数据库
→ 路由返回 ORM 对象或字典 → response_model 按模型序列化 → JSON。
`from_attributes=True` 的模型（如 ProductOut、GenerationOut）允许直接吃 ORM 对象。

【失败回退】
校验失败由 FastAPI 统一返回 422，不需要路由手写；
跨字段规则（如“value 与 confirm 二选一”）放路由，因为要查库后才能判断。

【六步位置】覆盖全部六步的请求/响应；状态枚举（ProductOut.status、
WorkflowStepOut.status、AnnotationReview.decision）是前后端契约的一部分。
"""
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# 品类枚举：文胸是历史默认值，女裤/男裤是新增分支。写成 Literal 让 FastAPI
# 在进入业务前就把非法值变成 422，也作为前后端契约。
GarmentType = Literal["bra", "women_panty", "men_panty"]
# 目标市场：GLOBAL=待选（保留全量 advisory 规则）；具体国家只跑该国规则。
MarketRegion = Literal["GLOBAL", "ID", "TH", "MY", "VN", "PH", "US"]
DatasetType = Literal["workflow", "annotation"]


class HealthResponse(BaseModel):
    """健康检查响应：status 为 ok/degraded，version 用于确认部署版本。"""
    status: str
    app: str
    env: str
    version: str
    database: str


class UploadOut(BaseModel):
    """上传成功响应：url 是 `/media/<uuid>.<ext>` 相对地址，filename 是落盘文件名。"""
    url: str
    original_url: str | None = None
    filename: str
    width: int | None = None
    height: int | None = None


class BatchDeleteRequest(BaseModel):
    """批量删除请求：ids 为 1–100 条；重复 id 只处理一次，保持首次出现顺序。

    去重放在 schema 而不是路由里，是为了让两个批量接口（样衣、语料）共用同一
    套 422 语义；但数据库清理仍按「单条事务」逐条提交，见路由实现。
    """

    ids: list[str] = Field(min_length=1, max_length=100)

    @field_validator("ids")
    @classmethod
    def dedupe_ids(cls, value: list[str]) -> list[str]:
        """去空白并保序去重；空字符串直接 422，避免把它当成“不存在”静默返回。"""
        seen: set[str] = set()
        unique: list[str] = []
        for raw in value:
            identifier = raw.strip()
            if not identifier:
                raise ValueError("ids 不能包含空字符串")
            if identifier not in seen:
                seen.add(identifier)
                unique.append(identifier)
        return unique


class BatchDeleteFailure(BaseModel):
    """批量删除中的单条失败明细；接口仍返回 HTTP 200，由调用方按 id 展示。"""

    id: str
    detail: str


class BatchDeleteOut(BaseModel):
    """批量删除响应：成功、不存在、失败三组互斥，便于前端分别提示和勾选。"""

    deleted_ids: list[str]
    not_found_ids: list[str]
    failed: list[BatchDeleteFailure]


# ==================== 产品 / 图片 ====================
class ProductCreate(BaseModel):
    """创建样衣的请求体。

    title 必填；sku 可省略，由路由生成 `PN-日期-随机串`；
    image_url 是已上传图片的 `/media/...` 地址；attributes 允许带初始属性
    （识别前也可以先存人工填写的值）。
    """
    sku: str | None = Field(default=None, max_length=64)
    title: str = Field(default="未命名样衣", min_length=1, max_length=200)
    image_url: str | None = Field(default=None, max_length=500)
    original_image_url: str | None = Field(default=None, max_length=500)
    # 不传时按文胸处理，老前端/老脚本无需改动。
    garment_type: GarmentType = "bra"
    # 目标市场不传=待选 GLOBAL；平台规则仍会检查，但不会按某国过滤。
    market_region: MarketRegion = "GLOBAL"
    # 数据用途：默认 workflow；标注上传页显式传 annotation。
    dataset_type: DatasetType = "workflow"
    brand: str | None = Field(default=None, max_length=128)
    brand_authorized: bool | None = None
    brand_authorization_document: str | None = Field(default=None, max_length=500)
    price: float | None = None
    sale_price: float | None = None
    shipping_fee: float | None = None
    tax: float | None = None
    currency: str | None = Field(default=None, max_length=8)
    certifications: list[Any] | dict[str, Any] | None = None
    ocr_text: str | None = None
    visual_analysis: dict[str, Any] | None = None
    # t88 卖家资料 / 原产地 / 价格与活动；空值由前端显示“未提供”。
    contact_name: str | None = Field(default=None, max_length=128)
    contact_phone: str | None = Field(default=None, max_length=64)
    contact_email: str | None = Field(default=None, max_length=254)
    contact_address: str | None = Field(default=None, max_length=500)
    response_time: str | None = Field(default=None, max_length=64)
    origin_country: str | None = Field(default=None, max_length=64)
    imported_goods: Literal["Yes", "No"] | None = None
    price_history: list[dict[str, Any]] | None = None
    market_reference_price: float | None = None
    activity_record: dict[str, Any] | None = None


class ProductUpdate(BaseModel):
    """卖家资料 / 价格 / 市场的局部更新（PATCH /products/{id}）。

    所有字段可选，只更新请求里出现的字段；显式传 null 表示清空为“未提供”。
    进口商字段只接受 Yes/No，和 ORIGIN-002 的 allowed_values 保持一致。
    """
    title: str | None = Field(default=None, min_length=1, max_length=200)
    market_region: MarketRegion | None = None
    brand: str | None = Field(default=None, max_length=128)
    brand_authorized: bool | None = None
    brand_authorization_document: str | None = Field(default=None, max_length=500)
    price: float | None = None
    sale_price: float | None = None
    shipping_fee: float | None = None
    tax: float | None = None
    currency: str | None = Field(default=None, max_length=8)
    certifications: list[Any] | dict[str, Any] | None = None
    ocr_text: str | None = None
    visual_analysis: dict[str, Any] | None = None
    contact_name: str | None = Field(default=None, max_length=128)
    contact_phone: str | None = Field(default=None, max_length=64)
    contact_email: str | None = Field(default=None, max_length=254)
    contact_address: str | None = Field(default=None, max_length=500)
    response_time: str | None = Field(default=None, max_length=64)
    origin_country: str | None = Field(default=None, max_length=64)
    imported_goods: Literal["Yes", "No"] | None = None
    price_history: list[dict[str, Any]] | None = None
    market_reference_price: float | None = None
    activity_record: dict[str, Any] | None = None


class ProductOut(BaseModel):
    """样衣响应；`from_attributes=True` 让它能直接序列化 ORM Product。

    active_generation_id 是显式选中的当前文案版本，前端据此高亮；
    owner_id 为空表示这是管理员/标注员建的公共样衣。
    """
    model_config = ConfigDict(from_attributes=True)

    id: str
    sku: str
    title: str
    image_url: str | None
    original_image_url: str | None = None
    status: str
    attributes: dict[str, Any]
    # 老库行在 ORM 层可能还是 None，响应统一按 bra 兜底。
    garment_type: GarmentType = "bra"
    # 地区/平台数据字段：旧库补列后已有行默认 GLOBAL；其余缺省为空，
    # 表示“未采集”，对应规则会进 skipped 而不是伪造 pass。
    market_region: MarketRegion = "GLOBAL"
    dataset_type: DatasetType = "workflow"
    brand: str | None = None
    brand_authorized: bool | None = None
    brand_authorization_document: str | None = None
    price: float | None = None
    sale_price: float | None = None
    shipping_fee: float | None = None
    tax: float | None = None
    currency: str | None = None
    certifications: list[Any] | dict[str, Any] | None = None
    ocr_text: str | None = None
    visual_analysis: dict[str, Any] | None = None
    contact_name: str | None = None
    contact_phone: str | None = None
    contact_email: str | None = None
    contact_address: str | None = None
    response_time: str | None = None
    origin_country: str | None = None
    imported_goods: Literal["Yes", "No"] | None = None
    price_history: list[dict[str, Any]] | None = None
    market_reference_price: float | None = None
    activity_record: dict[str, Any] | None = None
    owner_id: str | None = None
    active_generation_id: str | None = None
    created_at: datetime


class AutoEvidenceRequest(BaseModel):
    """自动 OCR/视觉分析请求；不传细节图时由后端取手工上传图，最多 4 张。"""
    image_urls: list[str] = Field(default_factory=list, max_length=4)


class AutoEvidenceOut(BaseModel):
    """自动证据响应；visual_analysis 是“扁平 feature + 审计元数据”的存储形状。

    source=ai、confidence 低于 0.65 时 usable=false，平台规则会把该证据当成
    missing/skipped，不会把自动结果当作官方通过。cache_key/mtime 用于避免同一张图
    重复扣费；ocr_text 若用户手工改过则返回手工值并置 manual_overridden=true。
    """
    product_id: str
    ocr_text: str = ""
    auto_ocr_text: str = ""
    visual_analysis: dict[str, Any] = Field(default_factory=dict)
    confidence: float = 0.0
    source: str = "ai"
    model: str = ""
    analyzed_at: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    cached: bool = False
    usable: bool = False
    manual_overridden: bool = False


class ActiveGenerationUpdate(BaseModel):
    """切换当前文案版本；generation_id 传 null 表示取消显式选择，回退到最新一版。"""
    generation_id: str | None = None


class WorkflowStepOut(BaseModel):
    """六步进度里的一步。

    status=completed/current/locked 决定前端步骤条样式；
    locked 与 status=="locked" 重复，是给旧前端的兼容字段；
    blocking_reason 说明“为什么还不能进入这一步”（如未确认文案）。
    """
    step: int
    key: str
    title: str
    status: Literal["completed", "current", "locked"]
    locked: bool
    completed: bool
    blocking_reason: str | None = None


class ProductWorkflowOut(BaseModel):
    """某个样衣的完整六步进度；progress 是已完成步数/总步数，用于概览卡片。"""
    product_id: str
    product_status: str
    current_step: int
    steps: list[WorkflowStepOut]
    latest_generation_id: str | None
    active_generation_id: str | None
    generation_count: int
    compliance_score: int | None
    images_count: int
    blocking_reason: str | None


class ProductImageOut(BaseModel):
    """套图/上传图响应；sort_order 决定长图与导出 zip 中的顺序。"""
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    image_url: str
    original_url: str | None = None
    filename: str
    kind: str
    source: str
    sort_order: int
    width_px: int | None = None
    height_px: int | None = None
    width: int | None = None
    height: int | None = None
    video_meta: dict[str, Any] | None = None
    created_at: datetime


class SizeChartRow(BaseModel):
    """尺码表一行：size 必填，部位列按品类二选一。

    文胸用 underbust/bust，女裤用 waist/hip；四个列都声明为可选，
    是为了让同一个请求模型兼容两种品类。真正的“必须哪两列”由路由按
    product.garment_type 校验并规范化，避免把无关列写进 attributes。
    """
    size: str = Field(min_length=1, max_length=20)
    underbust: str | None = Field(default=None, min_length=1, max_length=40)
    bust: str | None = Field(default=None, min_length=1, max_length=40)
    waist: str | None = Field(default=None, min_length=1, max_length=40)
    hip: str | None = Field(default=None, min_length=1, max_length=40)


class SizeChartUpdate(BaseModel):
    """整表覆盖尺码表；rows 限制 1–12 行，避免误传超大表格。

    为什么是整表覆盖而不是逐行增删：前端表格编辑后一次提交，后端无需推断 diff。
    """
    rows: list[SizeChartRow] = Field(min_length=1, max_length=12)


class AttributeUpdate(BaseModel):
    """人工修改/确认单个属性。

    key 必须在 ANNOTATION_FIELDS 内（路由再校验）；value 与 confirm 二选一：
    value 用于改值，confirm 用于“值对，但我要确认它”；
    confirm=True 会把置信度置 1.0、来源记为 human。
    """
    key: str = Field(min_length=1, max_length=40)
    value: str | list[str] | None = None
    confirm: bool = False


# ==================== 生成 / 合规 / 导出 ====================
class GenerateRequest(BaseModel):
    """生成某平台/某语言文案的请求。

    platform 限定 tiktok/shopee/lazada；language 限定 en/id/th/zh；
    variant 区分稳健版、种草版、促销版，同一组合可各存一版。
    """
    platform: Literal["tiktok", "shopee", "lazada"] = "tiktok"
    language: Literal["en", "id", "th", "zh"] = "en"
    variant: Literal["stable", "social", "promo"] = "stable"


class GenerationOut(BaseModel):
    """生成记录响应；content 是当前稿，original_content 是首次生成稿，compliance_checks 是最近一次规则明细。"""
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    platform: str
    language: str
    variant: str
    content: dict[str, Any]
    original_content: dict[str, Any] | None = None
    content_confirmed_at: datetime | None = None
    compliance_score: int | None
    cost_cny: float | None
    latency_ms: int | None
    created_at: datetime


class ComplianceCheck(BaseModel):
    """单条合规规则的结果。

    level=high 表示必须修改才能导出；warn 提示风险；pass 通过。
    location 指出问题在文案的哪个字段（title/description/bullets），
    suggestion 是可直接采纳的改法。
    """
    rule_id: str
    category: str
    level: Literal["pass", "warn", "high"]
    message: str
    suggestion: str
    location: str


class PlatformComplianceCheck(ComplianceCheck):
    """TikTok 平台规则检查项：在通用检查 6 字段上增加可追溯来源。

    单独建模而不是给 ComplianceCheck 加可选字段，是为了让通用 8 条
    保持原来的 JSON 形状（老客户端/历史断言不会突然多出 null 字段）。
    """
    platform: str
    source_url: str = ""
    source_title: str = ""
    effective_date: str = ""
    confidence: str = ""
    # t76：地区不适用 / 缺数据跳过的显式标记。level 仍保持 pass/warn/high
    # 兼容旧前端；看到 skipped=true 时前端应显示“未自动判定，需人工复核”。
    applicable: bool = True
    skipped: bool = False
    missing_fields: list[str] = Field(default_factory=list)
    reference_only: bool = True


class ComplianceFixSuggestionRequest(BaseModel):
    """请求为某条合规问题生成修改建议；rule_id 为空时按 category+message 处理。"""
    message: str = ""
    suggestion: str = ""


class ComplianceFixSuggestion(BaseModel):
    """合规修改建议的响应。

    text 是改写后的完整文案；fabric/care/model/mock 是分字段建议；
    mock=True 表示当前是模板兜底，不是模型生成。
    """
    rule_id: str
    text: str = ""
    fabric: str = ""
    care: str = ""
    model: str = "fallback"
    mock: bool = True


class ComplianceCommit(BaseModel):
    """提交合规检查/修复结果。

    checks 仅为兼容旧前端保留，服务端不会直接采信（防止前端伪造 100 分）；
    content 有变化时服务端会重新判分；rule_id 表示只重判某一条规则。
    """
    # 兼容字段：前端仍会回传上次的 checks，但后端只把它当展示数据。
    checks: list[ComplianceCheck] = Field(default_factory=list)
    # 可选改稿：服务端应用后再重算合规，避免“改了文案却沿用旧分”。
    content: dict[str, Any] | None = None
    # 指定 rule_id 时只重判这一条，其余规则复用 generation 上最近一次完整结论。
    rule_id: str | None = None


class ExportRequest(BaseModel):
    """导出请求；content 可选，用于“导出当前编辑中的文案”而不先落库。"""
    content: dict[str, Any] | None = None


class ImageSetRequest(BaseModel):
    """生成套图请求；generation_id 指定文案版本，必须等于当前 active 版本。

    标准套图只生成 5 张，不再声明 content/scene 等旧字段；Pydantic 默认
    忽略多余字段，旧客户端继续传 content/scene 不会 422，但服务端不读取。
    """
    generation_id: str | None = None


class ModelImageRequest(BaseModel):
    """“AI 模特图”生成参数；构图按商品 garment_type 分支。

    文胸生成全躯干三角度；女裤/男裤生成腰胯到大腿中部的下半身三角度
    （画面无头/脸/颈/肩）。generation_id 只用于校验文案版本归属（可空），
    不参与画面生成；prompt 是可选补充描述，限 300 字，避免把整段商品文案
    塞给绘图模型。不再接收 scene：角度固定，避免用户按旧场景选图；
    Pydantic 默认忽略多余字段，旧客户端继续传 scene 不会 422，但服务端不使用。
    """
    generation_id: str | None = None
    prompt: str | None = Field(default=None, max_length=300)


class ModelDetailPolicy(BaseModel):
    """本次生图实际采用的“正面装饰/背面内衬”摘要。

    只暴露判断结果，不把模型原始描述、evidence 泄露给前端；
    back_only_types 是类型 key（如 rhinestone），前端可按需展示中文标签。
    """
    has_front_decoration: bool = False
    has_front_logo: bool = False
    back_only_types: list[str] = Field(default_factory=list)
    confidence: float = 0.0


class ModelImageOut(BaseModel):
    """AI 模特图响应；文胸为全躯干，裤装为腰胯/大腿构图。

    images 只含本次成功生成的 model 图（可能少于 3 张），按
    正面→约 35°→约 65° 的顺序排列，不含历史上传图/套图；
    warning 永远非空：成功时提示侧身角度为近似值/裤装腰胯构图需人工复核，
    部分失败时追加失败张数与原因；视觉细节识别失败/正面装饰/low confidence
    时再追加人工复核提示；
    review_required 永远为 True：文胸模杯走线、裤装腰头/裆部/侧缝/logo
    可能被重绘，这些图只能当详情页/氛围图，不能替换真实主图；
    detail_policy 是本次提示词采用的细节摘要，识别失败时为空默认值。
    """
    images: list[ProductImageOut]
    warning: str
    review_required: bool = True
    detail_policy: ModelDetailPolicy = Field(default_factory=ModelDetailPolicy)


class ModelEditOut(BaseModel):
    """AI 多图编辑图的响应。

    image 是本次新落盘的 model/source=ai 行；warning 永远非空：
    基础提示“实验合成，商品结构需人工复核；高腰/侧拼款可能失真”；
    applicable=False 表示该款被判定为高腰/侧拼等不适合 2D 合成的版型，
    仍返回示意结果，但前端必须按“仅供示意”展示，不能当正式主图。
    """
    image: ProductImageOut
    warning: str
    review_required: bool = True
    applicable: bool = True


class BatchGenerateRequest(BaseModel):
    """批量生成请求；force=False 时复用同平台/语言/版本的最新记录，节省模型调用。"""
    force: bool = False


class BatchGenerationError(BaseModel):
    """批量生成中单条失败的信息；language 为空表示中文原稿阶段失败。"""
    platform: str
    language: str
    message: str


class BatchGenerationOut(BaseModel):
    """批量生成响应；items 与 errors 一起返回，部分失败不算整个请求失败。"""
    items: list["GenerationOut"]
    errors: list[BatchGenerationError]


class ContentUpdate(BaseModel):
    """更新文案正文；recheck=True（默认）时服务端顺带重跑合规评分。"""
    content: dict[str, Any]


class ImageOrderUpdate(BaseModel):
    """重排套图；image_ids 必须恰好包含当前全部图片 id，缺一多一都会被拒。"""
    image_ids: list[str]


class ManualReviewCreate(BaseModel):
    """人工确认一条 manual-only skipped 规则。

    rule_id 必须属于当前平台的 manual_review_rule_ids；fields 不传时由后端
    填入该规则缺失的 data_id。status 先只允许 confirmed，留给未来 pending 扩展。
    """

    rule_id: str = Field(min_length=1, max_length=128)
    fields: list[str] | None = None
    note: str | None = Field(default=None, max_length=1000)
    status: Literal["confirmed"] = "confirmed"


class ManualReviewAction(BaseModel):
    """撤销/驳回人工复核的请求体；review_note 记录原因，note 为兼容别名。"""

    review_note: str | None = Field(default=None, max_length=1000)
    note: str | None = Field(default=None, max_length=1000)


class ManualReviewOut(BaseModel):
    """人工复核记录响应；confirmed_by 是当时显示名快照，id 是账号主键。

    status 取值 confirmed/revoked/rejected；revoked_by/revoked_at/review_note
    是最近一次撤销或驳回的审计字段，重新确认后仍保留历史，便于追溯。
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    generation_id: str
    rule_id: str
    fields: list[str] = Field(default_factory=list)
    note: str | None = None
    confirmed_by: str
    confirmed_by_id: str | None = None
    confirmed_at: datetime | None = None
    status: str
    revoked_by: str | None = None
    revoked_at: datetime | None = None
    review_note: str | None = None
    created_at: datetime
    updated_at: datetime


class ComplianceOut(BaseModel):
    """合规检查响应。

    score 是展示分（0–100）；合规 2.0 起 export_allowed 只取决于通用高风险
    (high)==0，warn 不再阻断导出，warnings 会列出这些提示项。
    TikTok 平台规则仅作平台参考（reference_only=true），不参与 export_allowed、
    workflow 或套图/导出闸门；平台缺数据/失败也不会阻断通用流程。
    counts 按 high/warn/pass 统计；rules_version 记录规则集版本。
    """
    generation_id: str
    score: int
    export_allowed: bool
    counts: dict[str, int]
    checks: list[ComplianceCheck]
    rules_version: str
    checked_at: datetime
    # 合规 2.0：warnings 是通用 8 条中 level=warn 的检查项副本（不阻断导出）。
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    # --- 平台规则元数据：checks 仍是通用 8 条，platform_checks 单独放 TikTok
    # 平台规则；score/export_allowed 保持原有通用规则语义，方便老客户端兼容。---
    platform: str = "generic"
    engine_version: str | None = None
    platform_fallback: bool = True
    rule_sources: list[dict[str, Any]] = Field(default_factory=list)
    rules_applied: list[str] = Field(default_factory=list)
    rules_skipped: list[str] = Field(default_factory=list)
    # skipped 的结构化原因：缺哪些 data_id / 是否地区不适用；前端用它解释“为什么没判”。
    rules_skipped_details: list[dict[str, Any]] = Field(default_factory=list)
    rules_not_applicable: list[str] = Field(default_factory=list)
    market_region: str = "GLOBAL"
    # t88：TikTok 未选市场时这里是平台参考的中文错误；合规 2.0 起它只影响
    # 平台参考字段，不改变通用 export_allowed。非 TikTok 为 null/false。
    platform_error: str | None = None
    market_region_required: bool = False
    platform_checks: list[PlatformComplianceCheck] = Field(default_factory=list)
    platform_score: int | None = None
    platform_export_allowed: bool | None = None
    # --- t84/t89 的平台硬闸门字段保留用于“平台参考”页面与旧数据展示；
    # 合规 2.0 起这些字段不再参与通用 export_allowed/workflow 闸门。---
    platform_skipped: int = 0
    manual_review_required: bool = False
    manual_fields: list[str] = Field(default_factory=list)
    manual_review_rule_ids: list[str] = Field(default_factory=list)
    manual_review_warning: str | None = None
    # t89：人工确认记录与“是否全部确认”。没有 manual-only skipped 时视为已确认；
    # 合规 2.0 起仅作平台参考，不阻断导出。
    manual_reviews: list[dict[str, Any]] = Field(default_factory=list)
    manual_review_confirmed: bool = True
    manual_review_pending_rule_ids: list[str] = Field(default_factory=list)
    platform_blocking_skipped: list[str] = Field(default_factory=list)
    # 平台字段仅用于“平台参考”，永远不参与通用 export_allowed/workflow 判定。
    reference_only: bool = True


# ==================== 标注 / 复核 ====================
class AnnotationSave(BaseModel):
    """保存标注草稿；labels 是字段名→值的映射，notes 为标注员备注（≤1000 字）。"""
    labels: dict[str, str] = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=1000)


class AnnotationSubmit(AnnotationSave):
    """提交标注；继承草稿字段，提交后进入复核队列。"""
    pass


class AnnotationReview(BaseModel):
    """复核决定。

    decision=reviewed 通过；rejected 驳回且 note 必填（路由校验）。
    复核人不能是标注人本人，避免自审。
    """
    decision: Literal["reviewed", "rejected"] = "reviewed"
    note: str | None = Field(default=None, max_length=1000)


class AnnotationOut(BaseModel):
    """标注详情；labeler/reviewer 是显示名快照，labeler_id/reviewer_id 是账号外键。

    labels 中除 8 个识别属性外，还可能带 material_composition /
    care_instructions / size_range 三个选填字段。labeler_username 与
    labeler_display_name 由路由查 User 补齐，供复核页显示“原标注员”。
    """
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    labels: dict[str, str]
    status: str
    labeler: str
    labeler_id: str | None = None
    labeler_username: str | None = None
    labeler_display_name: str | None = None
    reviewer: str | None
    reviewer_id: str | None = None
    notes: str | None
    review_note: str | None = None
    review_history: list[dict] = Field(default_factory=list)
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AnnotationQueueItem(BaseModel):
    """标注队列一项：样衣 + 可选标注 + 字段完成进度，前端列表直接渲染。"""
    product: ProductOut
    annotation: AnnotationOut | None
    progress: int


class AnnotationStats(BaseModel):
    """标注统计。

    total 是样衣总数；pending 是尚未提交复核的数量；
    draft 包含“还没建标注”和“草稿”两种，所以可能大于 total-submitted-reviewed 的差值。
    """
    total: int
    pending: int
    draft: int
    rejected: int = 0
    submitted: int
    reviewed: int


# ==================== 知识图谱训练语料（t128） ====================
class KGTextEntity(BaseModel):
    """抽取语料里的一个实体；start/end 是 Python 字符偏移（左闭右开）。"""

    id: str = Field(min_length=1, max_length=64)
    type: str
    text: str
    start: int
    end: int


class KGTextRelation(BaseModel):
    """实体间关系；head/tail 引用同一份 entities 的 id。"""

    head: str
    relation: str
    tail: str


class KGTextSampleCreate(BaseModel):
    """从商品创建语料草稿；text 可先留空，后续 PATCH 再写。"""

    product_id: str
    text: str | None = Field(default=None, max_length=300)
    note: str | None = Field(default=None, max_length=1000)


class KGTextSampleUpdate(BaseModel):
    """保存语料草稿；只更新请求里出现的字段，草稿阶段允许半成品。"""

    text: str | None = Field(default=None, max_length=300)
    entities: list[KGTextEntity] | None = None
    relations: list[KGTextRelation] | None = None
    negative: bool | None = None
    note: str | None = Field(default=None, max_length=1000)


class KGTextSampleReview(BaseModel):
    """复核决定；rejected 时 note 必填（路由检查）。"""

    decision: Literal["approved", "rejected"]
    note: str | None = Field(default=None, max_length=1000)


KGTeacherStyle = Literal["listing_short", "detail_long", "buyer_colloquial"]
KG_TEACHER_STYLES: tuple[str, ...] = (
    "listing_short",
    "detail_long",
    "buyer_colloquial",
)


class KGGenerateCorpusRequest(BaseModel):
    """教师语料生成请求：styles 省略时生成三种，force=true 覆盖已有同风格草稿。"""

    styles: list[KGTeacherStyle] = Field(
        default_factory=lambda: list(KG_TEACHER_STYLES), min_length=1, max_length=3
    )
    force: bool = False

    @field_validator("styles")
    @classmethod
    def styles_unique(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("styles 不能重复")
        return value


class KGGenerateCorpusFailure(BaseModel):
    """单个风格生成失败；不阻断其他风格，失败的样式不写库。"""

    style: str
    reason: str


class KGTextSampleOut(BaseModel):
    """语料样本响应；账号显示名和商品标题由路由补齐，方便队列直接展示。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    category: str
    text: str
    entities: list[KGTextEntity] = Field(default_factory=list)
    relations: list[KGTextRelation] = Field(default_factory=list)
    negative: bool = False
    note: str | None = None
    review_note: str | None = None
    status: str
    labeler_id: str | None = None
    labeler_username: str | None = None
    labeler_display_name: str | None = None
    reviewer_id: str | None = None
    reviewer_username: str | None = None
    reviewer_display_name: str | None = None
    reviewed_at: datetime | None = None
    split: str
    source: str
    style: str | None = None
    annotation_id: str | None = None
    teacher_model: str | None = None
    created_at: datetime
    updated_at: datetime
    product_title: str | None = None
    product_sku: str | None = None
    product_image_url: str | None = None


class KGGenerateCorpusOut(BaseModel):
    """生成结果：created 为本次新增/覆盖的样本数组，warnings 为可展示提示。"""

    annotation_id: str
    created: list[KGTextSampleOut] = Field(default_factory=list)
    created_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    failed: list[KGGenerateCorpusFailure] = Field(default_factory=list)


class KGTextSampleStats(BaseModel):
    """可见范围内的语料统计；reviewer 只看到 submitted/reviewed。"""

    total: int
    draft: int
    submitted: int
    reviewed: int
    rejected: int


class KGTextSampleList(BaseModel):
    """语料队列；stats 是可见范围总口径，顶层计数为兼容旧前端。"""

    items: list[KGTextSampleOut]
    stats: KGTextSampleStats
    total: int
    draft: int
    submitted: int
    reviewed: int
    rejected: int


# ==================== 账号 / 认证 / 翻译 ====================
class UserOut(BaseModel):
    """用户响应；只暴露 id/username/display_name/role/is_active/created_at，绝不返回密码哈希。"""
    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    display_name: str
    role: str
    is_active: bool
    created_at: datetime


class LoginRequest(BaseModel):
    """登录请求；username 大小写敏感，password 明文只在 HTTPS 上传输。"""
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class LoginResponse(BaseModel):
    """登录响应。

    access_token 同时写入 HttpOnly Cookie；返回 body 里的 token 是给
    非浏览器客户端（脚本/测试）用 Authorization: Bearer 调用的。
    """
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class UserCreate(BaseModel):
    """管理员创建用户。

    username 限制 3–32 位字母数字和 `_.-`，避免空格/中文造成登录歧义；
    role 默认 labeler，可建 admin；password 至少 6 位。
    """
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=6, max_length=128)
    role: Literal["admin", "labeler", "reviewer", "user"] = "labeler"


class RegisterRequest(BaseModel):
    """自助注册。

    只允许普通卖家（role=user），不能自选角色；
    字段规则与 UserCreate 一致，但故意不暴露 role。
    """
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=6, max_length=128)


class UserUpdate(BaseModel):
    """管理员改用户；全部可选，只改传入的字段；password 传入即重置。"""
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    password: str | None = Field(default=None, min_length=6, max_length=128)
    role: Literal["admin", "labeler", "reviewer", "user"] | None = None
    is_active: bool | None = None


class TranslateRequest(BaseModel):
    """单条翻译；text 上限 3000 字，target_language 默认由调用方指定。"""
    text: str = Field(min_length=1, max_length=3000)
    target_language: Literal["en", "id", "th", "zh"] = "en"


class TranslateOut(BaseModel):
    """翻译结果；model=local 或 mock=True 表示走的是本地模板，不保证语义质量。"""
    text: str
    target_language: str
    model: str
    mock: bool = False


class TranslateBatchRequest(BaseModel):
    """批量翻译；texts 1–20 条，target 默认 zh，用于把多语言文案回译成中文核对。"""
    texts: list[str] = Field(min_length=1, max_length=20)
    target_language: Literal["en", "id", "th", "zh"] = "zh"


class TranslateBatchOut(BaseModel):
    """批量翻译结果；translations 与输入等长，failed 是失败条数（失败位置为空串）。"""
    translations: list[str]
    target_language: str
    model: str
    mock: bool = False
    failed: int = 0
