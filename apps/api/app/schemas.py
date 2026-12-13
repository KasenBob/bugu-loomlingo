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

from pydantic import BaseModel, ConfigDict, Field

# 品类枚举：文胸是历史默认值，女裤是新增分支。写成 Literal 让 FastAPI
# 在进入业务前就把非法值变成 422，也作为前后端契约。
GarmentType = Literal["bra", "women_panty"]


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
    filename: str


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
    # 不传时按文胸处理，老前端/老脚本无需改动。
    garment_type: GarmentType = "bra"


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
    status: str
    attributes: dict[str, Any]
    # 老库行在 ORM 层可能还是 None，响应统一按 bra 兜底。
    garment_type: GarmentType = "bra"
    owner_id: str | None = None
    active_generation_id: str | None = None
    created_at: datetime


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


class BackgroundGenerateRequest(BaseModel):
    """AI 换背景参数。

    scene 限定五个预设场景，保证 prompt 可控；prompt 是可选补充描述，
    上限 200 字，避免把整段商品文案塞进绘图模型。
    """
    scene: Literal["home", "commute", "resort", "studio", "festival"] = "home"
    prompt: str | None = Field(default=None, max_length=200)


class ProductImageOut(BaseModel):
    """套图/上传图响应；sort_order 决定长图与导出 zip 中的顺序。"""
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    image_url: str
    filename: str
    kind: str
    source: str
    sort_order: int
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

    ``content`` 是旧客户端遗留字段，服务端不采用（以 active generation 为准）；
    不声明 ``scene`` 等背景字段：标准套图只生成 5 张，不再附带 AI 背景。
    Pydantic 默认忽略多余字段，旧前端继续传 ``scene`` 不会 422。
    """
    content: dict[str, Any] | None = None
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


class CompositeImageOut(BaseModel):
    """商品保真合成图的响应。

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


class ComplianceOut(BaseModel):
    """合规检查响应。

    score 是导出分（0–100），export_allowed 等价于 score==100；
    counts 按 high/warn/pass 统计，前端据此显示红黄绿；
    rules_version 记录规则集版本，便于解释“为什么上次能过这次不能”。
    """
    generation_id: str
    score: int
    export_allowed: bool
    counts: dict[str, int]
    checks: list[ComplianceCheck]
    rules_version: str
    checked_at: datetime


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
    """标注详情；labeler/reviewer 是显示名快照，labeler_id/reviewer_id 是账号外键。"""
    model_config = ConfigDict(from_attributes=True)

    id: str
    product_id: str
    labels: dict[str, str]
    status: str
    labeler: str
    labeler_id: str | None = None
    reviewer: str | None
    reviewer_id: str | None = None
    notes: str | None
    review_note: str | None = None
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
    submitted: int
    reviewed: int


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
