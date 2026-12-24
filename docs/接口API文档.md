# 布谷织译 接口 API 文档

> 适用代码：`apps/api`（FastAPI + SQLAlchemy）。本文件描述当前仓库可运行接口，不引用已删除的旧文档。
> 编写日期：2026-12-24。

## 1. 快速了解

- **服务入口**：`apps/api/app/main.py` 创建 FastAPI 实例，业务路由在 `app/routes.py`、认证路由在 `app/auth_routes.py`、知识图谱语料路由在 `app/kg_text_routes.py`。
- **默认本地地址**：`http://127.0.0.1:8000`
- **统一业务前缀**：`/api/v1`（认证 `/api/v1/auth`、用户管理 `/api/v1/users` 独立前缀；健康检查另有不带前缀的别名）。
- **OpenAPI**：`GET /openapi.json`；Swagger UI：`GET /docs`；ReDoc：`GET /redoc`。
- **接口规模**：OpenAPI 收录 **60 个路径 / 71 个操作**；另有 `/readyz`、`/api/v1/readyz` 两个 `include_in_schema=False` 的就绪探针，共 **73 条 method+path**。除 `/health`、`/readyz` 别名外，业务接口均在 `/api/v1` 下。
- **媒体文件**：上传图片写到 `STORAGE_DIR`，数据库只保存 `/media/...` 相对地址；`/media` 由 StaticFiles 直接提供。
- **代码口径**：状态码、权限、字段限制均以当前代码为准。接口认证依赖定义在 `app/auth.py` 与 `app/routes.py` 的 `require_uploader` / `require_content_editor` / `require_manual_reviewer`。

## 2. 认证与角色

### 2.1 登录凭证

支持两种等价凭证，顺序为“先 Header、后 Cookie”：

1. `Authorization: Bearer <access_token>`
2. 浏览器登录后自动写入的会话 Cookie：`bugu_session`（HttpOnly、SameSite=Lax、path=/；生产环境才加 Secure）

JWT 使用 HS256，默认有效期 `AUTH_TOKEN_EXPIRE_MINUTES=480`（8 小时）；payload 含 `sub`（用户 id）、`username`、`role`、`iat`、`exp`。当前用户每次请求从用户表加载并校验 `is_active`。

登录/注册成功时，响应 body 返回 `access_token` 与 `user`，同时写 Cookie；脚本和浏览器都可以用。

典型代码：

```bash
# 登录，取 token
curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"..."}'

# 带 token 访问
curl -s http://127.0.0.1:8000/api/v1/auth/me \
  -H 'Authorization: Bearer <access_token>'
```

### 2.2 角色矩阵

系统有四个角色：`admin`（管理员）、`labeler`（标注员）、`reviewer`（复核员）、`user`（普通卖家）。公开注册永远只能得到 `user`；其他角色由管理员创建。

| 能力 | admin | labeler | reviewer | user | 匿名 |
|---|---|---|---|---|---|
| 翻译、健康检查、评测汇总、知识库检索 | ✓ | ✓ | ✓ | ✓ | ✓ |
| 浏览 workflow 样衣、图片、长图、套图导出、历史文案、详情页 | ✓ | ✓ | ✓ | 仅自己的样衣 | ✓（公开只读，数据同左） |
| 创建/修改样衣、识别、确认属性、生成内容、合规、套图、导出文案包 | ✓ | ✓ | ✗ | 仅自己的样衣 | ✗ |
| 删除样衣 / 批量删除样衣 | ✓ | ✗ | ✗ | ✗ | ✗ |
| 用户列表 / 创建 / 修改 / 删除 | ✓ | ✗ | ✗ | ✗ | ✗ |
| 查看人工复核记录（GET manual-reviews） | ✓ | ✓ | ✓ | 仅自己的生成记录 | ✗ |
| 确认/撤销/驳回人工复核（TikTok 平台参考规则） | ✓ | ✓ | ✓ | ✗ | ✗ |
| 标注字段选项（GET annotations/fields） | ✓ | ✓ | ✓ | ✓ | ✗ |
| 标注详情 | ✓ | ✓ | ✓ | ✗ | ✗ |
| 标注统计 / 队列 | ✓ | ✓ | ✓（仅 submitted/reviewed） | ✗ | ✗ |
| 保存 / 提交标注 | ✓ | ✓（自己的） | ✗ | ✗ | ✗ |
| 复核标注 | ✓（不能复核自己的） | ✗ | ✓（仅 submitted，不能复核自己的） | ✗ | ✗ |
| 标注导出 | ✓ | ✗ | ✓ | ✗ | ✗ |
| 语料创建 / 更新 / 提交 / 删除 / 批量删除 / 教师生成 | ✓ | ✓（自己的） | ✗ | ✗ | ✗ |
| 语料列表 / 详情 | ✓ | ✓（自己的） | ✓（仅 submitted/reviewed） | ✗ | ✗ |
| 复核语料 | ✓（不能复核自己的） | ✗ | ✓（不能复核自己的） | ✗ | ✗ |
| 语料落盘导出 / 训练包下载 | ✓ | ✗ | ✗ | ✗ | ✗ |

补充规则：

- 普通卖家访问他人的样衣/生成记录通常统一返回 **404**（`_assert_product_access` / `_assert_generation_access`，避免通过 403 枚举资源）；`POST .../auto-evidence` 对他人样衣显式返回 **403**（“无权分析他人的样衣”）。
- `admin`、`labeler`、`reviewer` 不受 seller owner 限制，便于代运营和标注；`labeler` 在标注/语料侧仍受“只能操作自己的记录”约束。
- 角色校验失败是 **403**（身份已确认、权限不足）；无 token/过期/无效 token/用户停用是 **401**。自审（复核自己）返回 **403**。

### 2.3 登录与错误语义

- **401**：`请先登录`（无 token）、`登录已过期，请重新登录`（JWT 过期）、`登录凭证无效`（签名/格式不合法）、`账号不存在或已停用`（sub 对应用户不存在或停用）。
- **403**：`没有权限执行此操作`（角色不在白名单）；各业务校验中的权限文案（如“只能操作自己的语料样本”“不能复核自己标注的样本”“无权分析他人的样衣”）。
- 公开接口如果带了无效 token，会按匿名处理（`get_optional_user` 吞掉 JWT 错误），不返回 401；需要登录的接口才严格校验。

## 3. 通用请求/响应约定

### 3.1 数据格式

- 普通请求/响应：`application/json`（UTF-8）。
- 文件上传：`multipart/form-data`，字段名 `file`。
- 图片响应：`image/png`（长图/详情页）。
- 压缩导出：`application/zip`；标注导出：`application/x-ndjson; charset=utf-8`。
- 日期时间：ISO 8601；金额/Numeric 以 JSON number/字符串照实返回。

### 3.2 422 与业务错误

- **Pydantic 校验失败**：FastAPI 默认 422，`detail` 是对象数组（含 `loc`、`msg`、`type`）。
- **业务校验失败**：4xx 的 `detail` 是可直接展示的中文 **字符串**（如 `还有 2 项未标注：杯型、面料`）。
- 路由层显式业务状态码：`400`（参数/状态不适用）、`401`（身份）、`403`（权限/自审/归属）、`404`（资源不存在或普通卖家不可见）、`409`（流程状态冲突、需要先完成前一步）、`413`（文件 >10MB）、`422`（选项/结构校验或业务规则）、`502`（视觉/模型/教师生成失败）、`503`（生产健康检查未就绪）。
- **404 与 403 的取舍**：对普通卖家隐藏他人资源用 404；对已确认存在但角色/归属不允许的操作，用 403。

### 3.3 上传限制

- 允许扩展名：`jpg` / `jpeg` / `png` / `webp`；单文件 ≤ **10MB**（`MAX_UPLOAD_BYTES`）。
- 像素校验：宽×高 ≤ **40,000,000**（超限 400 “图片像素过大，请压缩后再上传”）；非有效图片 400 “文件内容不是有效图片”。
- 上传时保存随机 UUID 文件名（防路径穿越/覆盖），另存一张 1:1 规范化 JPEG，返回 `/media/normalized/...` 供 `<img>`/样衣 `image_url` 使用。
- 单款样衣套图总数上限 **20** 张（超限 400）；单次批量翻译最多 20 条。

### 3.4 分页、排序与限制

- 统一采用 **limit-only**（无 offset/cursor）；`limit` 默认 **200**，有效范围 `1..500`（越界被夹到边界）。
- `GET /products`：`order by Product.created_at desc`；`limit` 默认 200。
- `GET /annotations/queue`：`order by Product.created_at desc`；`limit` 默认 200。
- `GET /kg-text-samples`：`order by updated_at desc, created_at desc`；`limit` 默认 200。
- `GET /products/{id}/generations`：固定返回最新 **20** 条，无分页参数。
- `GET /eval/summary`、`GET /knowledge/search`：`knowledge` 的 `limit` 默认 4，由检索实现处理；`q` 必填。
- 批量接口 `ids` / `texts` 限制 1–100 / 1–20；重复 id 会去重并保持首次出现顺序（空字符串 422）。
- 统计接口（标注、语料）按当前用户可见范围全量统计，不受列表 `limit` 与状态筛选影响。

### 3.5 前端调用约定

> 实现见 `apps/web/src/lib/api.ts`（唯一与后端通信的封装层）；页面不要自己拼 `/api/v1` 或自行处理登录跳转。

- **baseURL**：`API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000"`，只填**源**（协议+主机+端口），不要带 `/api/v1`。`request<T>` 内部拼 `${API_BASE}${path}`，调用方传入 `/api/v1/...`；长图、导出、标注导出、语料包等直连函数同样拼 `${API_BASE}/api/v1/...`。跨域部署时后端 `CORS_ORIGINS` 要包含前端源（见 4.2）。`NEXT_PUBLIC_*` 在构建时内联，改环境变量后要重启/重构建前端。
- **登录态**：登录成功后把 `access_token` 写入 localStorage 的 `bugu_token`；每次 JSON 请求自动加 `Authorization: Bearer <token>`，并带 `credentials: "include"`（同时携带 `bugu_session` Cookie，双保险）。`setToken(null)` 清 localStorage；后端 `POST /auth/logout` 清 Cookie。401 时 API 层只广播 `window` 事件 `bugu:unauthorized`（`components/auth-required-notice.tsx` 监听并弹出“重新登录”提示），**不直接跳路由**，避免在登录页重复提示。
- **请求头**：JSON 请求由封装自动设 `Content-Type: application/json`（调用方不要手写）；带文件的请求必须在 `body` 里放 `FormData`，让浏览器自己生成 `multipart/form-data; boundary=...`，手动设 JSON 头会导致解析失败。
- **错误分流**：封装先读响应文本再尝试 JSON（兼容 204/空 body/纯文本错误），非 2xx 时按 FastAPI `detail` 的三种形态取消息（字符串 / `{message}` 对象 / 422 的 `[{msg}]` 数组），抛出 `ApiError(message, status)`；页面用 `err.status` 做分流：
  - `401`：未登录/登录失效 → 广播 `bugu:unauthorized` 并提示登录；过期 token 不会自动刷新。
  - `403`：已登录但角色或归属不允许（如普通用户访问他人样衣、非管理员调用管理接口）→ 提示“没有权限”，**不要登出**（API 层只在 401 时广播）。
  - `409`：业务状态冲突（前置步骤未完成、合规闸门未过、重复提交、样本状态不允许操作）→ 展示后端 `detail`，并刷新当前 workflow/队列；不是登录问题。
  - `422`：请求字段/枚举/数组范围校验失败 → 通常展示 `detail[0].msg` 或做表单定位；不是业务状态。
- **下载与图片**：ZIP/NDJSON/二进制接口（`/generations/{id}/export`、`/annotations/export`、`/kg-text-samples/export/download`）不走 `request<T>`，而是 `fetch` 后 `blob()`，错误分支自行解析 `detail` 并在 401 时广播；文件名优先取 `Content-Disposition`，没有时回落本地默认名。长图/输出图片直接作为 `img` 的 `src`（`${API_BASE}/api/v1/products/{id}/long-image.png`），不塞 Bearer 头；媒体文件走 `/media/...` URL。

## 4. 六步流程与共享闸门

六步标题与固定 key（来源 `app/services/workflow.py`）：

| 步骤 | key | 标题 |
|---|---|---|
| 1 | `recognize` | 上传并识别 |
| 2 | `confirm_attributes` | 确认属性 |
| 3 | `generate_content` | 生成内容 |
| 4 | `compliance` | 合规检查 |
| 5 | `copy_confirm` | 文案确认 |
| 6 | `assets` | 套图与导出 |

关键约定：

- `products.dataset_type`：`workflow`（六步流程）/ `annotation`（标注旁路）。`GET /products` 只返回 workflow。
- `Product.status`：`draft` → `recognized` → `confirmed`（历史 `annotated` 兼容确认态）。属性修改/重新识别会把 confirmed 降回 recognized；标注提交把 Product.status 置为 `annotated`。
- `active_generation`：`products.active_generation_id` 显式指定当前文案版本；为空时回退到最新一版（按 `created_at, id` 倒序）；若 id 悬空/跨商品则视为无效，不猜版本。
- 生成就绪闸门（`generation_ready_error`）：必须已识别出 `attributes.items`、非 mock 演示识别（除非显式允许）、`status` 已确认。失败 409。
- 导出/套图/长图/模特图/文案确认等共用 `require_generation_ready`：要求 active 版本存在、当前稿已确认、商品事实未 `stale`、通用合规无 `high`（warn 可放行）。失败 409，并带当前阻塞原因。
- 文案修改（`PATCH /generations/{id}/content`）或 `compliance/commit` 传入不同 `content` 会使确认时间与合规快照失效，并标记 `facts_hash` 失效（stale），需重新确认/重检；识别、标题修改、属性变化也会把既有生成的 `facts_hash` 标记为 stale。
- 文案回退/失效相关逻辑在 `services/workflow.py` 与 `routes._mark_generations_stale` / `_invalidate_generation_content`。

### 4.1 合规 2.0 摘要

- 通用规则集版本 `RULES_VERSION = 0.2.3`，共 **8 条**通用规则；`counts` 按 `high` / `warn` / `pass` 统计。
- `export_allowed = (counts["high"] == 0)`：只有通用高风险阻断导出/套图/长图/确认；warn 仅提示，不阻断。
- 平台规则（TikTok）是**参考层**：`reference_only=true`，不参与 `export_allowed`、六步流程闸门和导出阻断；平台规则异常/缺数据也不会阻断通用流程。
- `POST /generations/{id}/compliance/commit` 不信任前端回传的 `checks`，服务端重判；`rule_id` 可只重判单条并合并（平台规则不能走通用单条合并逻辑）。
- 导出复用已保存的合规快照：与当前 content hash 匹配时才使用；不匹配时重算。TikTok 平台参考报告失败时会被忽略，不影响通用导出。
- 人工复核只针对 **TikTok 平台 manual-only 规则**，用于补平台缺失字段/人工确认；`manual_review_confirmed` 等仅作平台参考，不阻断通用导出。

### 4.2 启动、部署与关键环境变量

> 实现来源 `apps/api/app/config.py`；完整清单和示例见仓库根 `.env.example`，生产部署步骤见 `deploy/README.md`。`.env` 搜索顺序为进程环境变量 > `../../.env` > `.env` > 字段默认值（`pydantic-settings`）；测试在导入 app 前覆盖环境变量。

| 变量 | 默认值/取值 | 说明 |
|---|---|---|
| `APP_ENV` | `development` / `production` | `production` 在 Settings 构造时强制检查：`AUTH_SECRET_KEY` 不能是开发占位值、`ADMIN_PASSWORD` 不能是 `admin12345`，否则服务直接启动失败（fail-closed） |
| `DATABASE_URL` | `postgresql+psycopg://bugu:bugu_dev@127.0.0.1:5432/bugu` | SQLAlchemy URL；生产必须改为实际用户/密码/主机，且表结构需按 `apps/api/migrations/` 的 SQL 迁移执行 |
| `STORAGE_DIR` | `./data/uploads` | 上传/生成图片根目录；生产通常指到持久化卷（容器内 `/data/uploads`） |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | 逗号分隔的前端源列表；浏览器跨域访问 API 时必须包含前端源 |
| `AUTH_SECRET_KEY` | 开发占位值 | JWT HS256 签名密钥；生产必须为非默认强密钥 |
| `AUTH_TOKEN_EXPIRE_MINUTES` | `480` | JWT 访问令牌有效期（分钟） |
| `AUTH_COOKIE_NAME` | `bugu_session` | 登录 Cookie 名；同时支持 Authorization: Bearer |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` / `ADMIN_DISPLAY_NAME` | `admin` / `admin12345` / `指导教师` | 首次启动初始化管理员；密码只用于本地演示，部署前必须覆盖 |
| `VISION_MODE` | `mock` / `qwen` | 第 1 步属性识别：mock 离线不联网；qwen 调用 DashScope。`QWEN_VL_MODEL` 默认 `qwen3-vl-plus`，`DASHSCOPE_API_KEY` 为空时不可用；`ALLOW_MOCK_CONFIRM=true` 才允许确认 mock 识别结果（生产默认 false） |
| `CONTENT_MODE` | `auto` / `deepseek` / `template` | 第 3 步文案与合规：auto 优先 DeepSeek、失败回退模板；template 完全离线；`DEEPSEEK_API_KEY`、`DEEPSEEK_MODEL`（`deepseek-chat`）、`DEEPSEEK_BASE_URL` |
| `IMAGE_MODEL` / `IMAGE_MODEL_PRO` / `IMAGE_API_BASE` | `wan2.7-image` / `wan2.7-image-pro` / 空 | 第 6 步套图、AI 模特图；`IMAGE_API_BASE` 未配置时由 `services/image_edit.py` 决定回退，超时 `IMAGE_TIMEOUT_SECONDS=120` |
| `ALLOWED_IMAGE_HOSTS` | 空 | 远程图片 URL 白名单（逗号分隔 host）；为空=只允许本站上传后的 `/media` 图 |
| 前端 `NEXT_PUBLIC_API_BASE` | `http://127.0.0.1:8000` | 前端 API 源地址（构建时内联），实际请求路径为 `${API_BASE}/api/v1/...`；不可是容器内主机名 |

- **本地启动**：在 `apps/api` 下执行数据库迁移/初始化后运行 `uv run uvicorn app.main:app --reload --port 8000`；OpenAPI 在 `/openapi.json`，交互文档在 `/docs`（ReDoc `/redoc`）。测试用独立库（`TEST_DATABASE_URL` 或默认库名加 `_test`），见《数据库设计说明与数据字典》第 2.3 节。
- **生产启动**：`APP_ENV=production`，通过仓库根 `docker-compose.prod.yml`（服务 db/redis/api/web/nginx）运行；前端构建时注入 `NEXT_PUBLIC_API_BASE`，Nginx 反代 API，健康检查 `/api/v1/health` 与 `/readyz`（非生产不保证表/管理员/存储，生产未就绪返回 503）。

## 5. 接口清单

> 以下路径均省略 `/api/v1` 前缀（健康检查别名另注）。`公开` = 无需登录；`可选登录` = 匿名可读、登录后按归属/角色裁剪；`登录` = 任意已登录角色。

### 5.1 认证与用户

| 方法与路径 | 权限 | 请求 | 成功响应 | 关键错误与说明 |
|---|---|---|---|---|
| `POST /auth/register` | 公开 | Body `RegisterRequest`: username（3–32 位 `A-Za-z0-9_.-`）、display_name（≤64）、password（6–128） | `201 LoginResponse`（access_token/token_type/user）并写 Cookie | 409 用户名已存在；角色固定为 `user`，不接受 role |
| `POST /auth/login` | 公开 | Body `LoginRequest`: username/password | `200 LoginResponse` + Cookie | 401 用户名或密码不正确；403 账号已停用，请联系管理员 |
| `POST /auth/logout` | 公开 | 无 | `200 {"ok": true}` | 只删除 Cookie；JWT 无黑名单，已签发 token 到期前仍有效 |
| `GET /auth/me` | 登录 | 无 | `200 UserOut` | 401（无/过期/无效/停用） |
| `GET /users` | admin | 无 | `200 [UserOut]`，按 `created_at asc` | 401/403 |
| `POST /users` | admin | Body `UserCreate`: username/display_name/password/role（admin/labeler/reviewer/user） | `201 UserOut` | 409 用户名已存在；422 字段校验 |
| `PATCH /users/{user_id}` | admin | Body `UserUpdate`（display_name/password/role/is_active 全部可选） | `200 UserOut` | 404 用户不存在；400 不能停用自己/不能取消自己的管理员角色 |
| `DELETE /users/{user_id}` | admin | 无 | `204` | 404；400 不能删除自己；409 有样衣或标注记录时要求改用停用 |

### 5.2 翻译与上传

| 方法与路径 | 权限 | 请求 | 成功响应 | 关键错误与说明 |
|---|---|---|---|---|
| `POST /translate` | 公开 | Body `TranslateRequest`: text（1–3000）、target_language（en/id/th/zh，默认 en） | `200 TranslateOut`（text/target_language/model/mock） | 翻译服务失败 502；model=local、mock=true 表示本地模板兜底 |
| `POST /translate/batch` | 公开 | Body `TranslateBatchRequest`: texts（1–20 条）、target_language（默认 zh） | `200 TranslateBatchOut`（translations、failed、model、mock） | 单条失败不拖垮整批，失败位置空串并计入 failed；线程池并发 4 |
| `POST /uploads` | admin/labeler/user | multipart `file` | `200 UploadOut`（url/original_url/filename/width/height） | 400 扩展名/内容/像素不合格；413 >10MB；落盘随机 UUID + 1:1 规范化图 |

### 5.3 样衣、属性识别与确认

| 方法与路径 | 权限 | 请求 | 成功响应 | 关键错误与说明 |
|---|---|---|---|---|
| `POST /products` | admin/labeler/user | Body `ProductCreate`（title 必填；sku 可空自动生成 `PN-日期-随机`；garment_type 默认 bra；market_region 默认 GLOBAL；dataset_type 默认 workflow；品牌/价格/卖家资料/原产地/视觉证据等可选） | `201 ProductOut` | 409 SKU 已存在；422 枚举/字段校验 |
| `GET /products` | 可选登录 | Query `limit=200`（夹 1..500） | `200 [ProductOut]`，按创建时间倒序 | 只返回 workflow；普通卖家只返回自己的；admin/labeler/reviewer/匿名返回全部 |
| `GET /products/{product_id}` | 可选登录 | Path id | `200 ProductOut` | 404 样衣不存在；普通卖家访问他人样衣统一 404 |
| `PATCH /products/{product_id}` | admin/labeler/user | Body `ProductUpdate`（仅更新显式出现的字段；修改 title 会让既有生成 stale） | `200 ProductOut` | 404；seller 归属校验；不传字段不改、显式 null 清空 |
| `DELETE /products/{product_id}` | admin | 无 | `204` | 404；级联删除样衣关联的生成/图片/标注/语料等记录，commit 成功后清理媒体文件（先锁 product 行） |
| `POST /products/batch-delete` | admin | Body `BatchDeleteRequest {ids: [1..100]}`（去重保序） | `200 BatchDeleteOut`（deleted_ids/not_found_ids/failed） | 逐条处理、单条失败记入 failed；仍返回 200；空字符串 422 |
| `GET /products/{product_id}/workflow` | 可选登录 | 无 | `200 ProductWorkflowOut`（六步状态、latest/active id、generation_count、compliance_score、images_count、blocking_reason） | 404；不落库、每次按当前数据派生 |
| `PATCH /products/{product_id}/active-generation` | admin/labeler/user | Body `ActiveGenerationUpdate {generation_id?: str\|null}`；null 回退最新版 | `200 ProductOut` | 404 样衣；404 指定文案不存在或不属于该样衣；普通卖家仅自己的样衣 |
| `PATCH /products/{product_id}/attributes` | admin/labeler/user | Body `AttributeUpdate {key, value?: str\|list[str], confirm: bool}`；value 与 confirm 至少给一个 | `200 ProductOut` | 404；400 不支持的属性字段/未提供值或确认/样衣还没有该属性；422 属性值不合法；confirm 将其置为 human/置信度 1.0 |
| `PATCH /products/{product_id}/size-chart` | admin/labeler/user | Body `SizeChartUpdate {rows: [1..12]}`，`size` 必填；文胸需 `underbust,bust`，裤装需 `waist,hip` | `200 ProductOut` | 404；422 缺所需列或出现当前品类不支持的列；整表覆盖 |
| `POST /products/{product_id}/confirm` | admin/labeler/user | 无 | `200 ProductOut`（状态 confirmed） | 404；409 mock 属性未允许确认/属性缺失/仍有低置信度属性待确认 |
| `POST /products/{product_id}/recognize` | admin/labeler/user | 无 | `200 ProductOut`（覆盖 attributes，状态 recognized，并将既有生成标记 stale） | 404；视觉识别失败 502（失败不写库、不清旧属性）；成功后后台 best-effort 跑 auto-evidence |
| `POST /products/{product_id}/auto-evidence` | admin/labeler/user | Body 可选 `AutoEvidenceRequest {image_urls?: [≤4]}` | `200 AutoEvidenceOut`（ocr_text/auto_ocr_text/visual_analysis/confidence/source/model/analyzed_at/evidence/cached/usable/manual_overridden） | 404；普通卖家分析他人样衣 403；模型失败 502（不写库、不清手工文本）；同一图+mtime+模型版本缓存不重复扣费 |

### 5.4 图片、模特图与套图

| 方法与路径 | 权限 | 请求 | 成功响应 | 关键错误与说明 |
|---|---|---|---|---|
| `GET /products/{product_id}/images` | 可选登录 | 无 | `200 [ProductImageOut]`，按 `sort_order, created_at` 升序 | 404；普通卖家仅自己的样衣；匿名可看公开数据 |
| `POST /products/{product_id}/images` | admin/labeler/user | multipart `file` | `201 ProductImageOut`（kind=upload、source=upload，追加到末尾 sort_order） | 404；400 类型/内容/像素/单款最多 20 张；413 >10MB |
| `POST /products/{product_id}/model-image/generate` | admin/labeler/user | Body 可选 `ModelImageRequest {generation_id?, prompt?≤300}` | `201 ModelImageOut`（images 按正面→35°→65°；warning 非空；review_required=true；detail_policy） | 404 样衣/指定文案；409 统一闸门；400 套图容量/无真实主图；502 AI 失败；裤装为腰胯构图、文胸为全躯干；AI 图仅辅图，不替换真实主图 |
| `POST /products/{product_id}/model-image/edit` | admin/labeler/user | Body 可选 `ModelImageRequest` | `201 ModelEditOut`（image/warning/review_required/applicable） | 404；400 仅裤装支持 AI 多图编辑/容量；409 统一闸门；502 底图/编辑失败；高腰/侧拼可能失真，applicable=false 仅示意 |
| `POST /products/{product_id}/image-set/generate` | admin/labeler/user | Body 可选 `ImageSetRequest {generation_id?}`（若传必须是当前 active） | `200 [ProductImageOut]`，一次生成 5 张标准套图（主图/卖点图/材质图/尺码图/场景图；覆盖旧的标准套图，不覆盖用户上传） | 404；409 统一闸门/文案未就绪；400 容量等；先锁 product 行 |
| `DELETE /products/{product_id}/images/{image_id}` | admin/labeler/user | 无 | `204` | 404 样衣或图片不存在；删除记录并清理媒体文件 |
| `PATCH /products/{product_id}/images/order` | admin/labeler/user | Body `ImageOrderUpdate {image_ids: [全部当前图片 id]}` | `200 [ProductImageOut]`（按新 sort_order 排序） | 404；400 图片顺序必须包含当前全部套图（缺一/多一/重复） |
| `GET /products/{product_id}/long-image.png` | 可选登录 | 无 | `200 image/png`，`Content-Disposition: inline; filename="long-<sku>.png"`，`Cache-Control: no-store` | 404；409 未通过统一闸门或还没有套图/拼图失败 |
| `GET /products/{product_id}/images/export` | 可选登录 | 无 | `200 application/zip`（套图 + 长图/详情图 + manifest；套图缺失时降级回退） | 404；409 未通过统一闸门；普通卖家/匿名遵循样衣公开归属规则 |

### 5.5 文案生成、合规、人工复核与导出

| 方法与路径 | 权限 | 请求 | 成功响应 | 关键错误与说明 |
|---|---|---|---|---|
| `POST /products/{product_id}/generate` | admin/labeler/user | Body `GenerateRequest`: platform（tiktok/shopee/lazada，默认 tiktok）、language（en/id/th/zh，默认 en）、variant（stable/social/promo，默认 stable） | `201 GenerationOut` | 404；409 生成就绪闸门（识别/确认/mock）；非中文先补中文原稿（失败不阻断目标语言生成） |
| `POST /products/{product_id}/generations/batch` | admin/labeler/user | Body `BatchGenerateRequest {force: bool=false}`；3 平台 × 3 外语 = 9 条 + 每平台中文原稿 1 份，共 12 条 | `200 BatchGenerationOut {items, errors}` | 404；409 闸门；单条失败写 errors，整体仍 200；force=false 复用同平台/语言/版本最新记录 |
| `GET /products/{product_id}/generations` | 公开 | 无 | `200 [GenerationOut]`，最新 20 条 | 404 样衣不存在 |
| `GET /generations/{generation_id}/detail-page.png` | 公开 | 无 | `200 image/png` | 404 生成/样衣不存在；409 非 active/未确认/通用合规 high/闸门未过 |
| `PATCH /generations/{generation_id}/content` | admin/labeler/user | Body `ContentUpdate {content}`；Query `recheck=true` | `200 GenerationOut` | 404；内容变更清空确认时间并失效旧合规/人工确认；recheck=true 或内容变更时重算并保存合规 |
| `POST /generations/{generation_id}/confirm` | admin/labeler/user | 无 | `200 GenerationOut`（写 content_confirmed_at，补 original_content），仅 active 版本 | 404；409 统一闸门（active、非 stale、无通用 high；warn 可过）；平台规则只作参考 |
| `POST /generations/{generation_id}/compliance` | admin/labeler/user | 无 | `200 ComplianceOut` | 生成记录不存在或无内容 409 “请先生成文案，再提交合规检查”；写回分数与明细 |
| `POST /generations/{generation_id}/compliance/commit` | admin/labeler/user | Body `ComplianceCommit {checks?（仅兼容展示）, content?, rule_id?}` | `200 ComplianceOut` | 生成记录不存在/无内容 409；服务端重判，不采信前端 checks；带 rule_id 且已有完整 checks 时只重判该通用规则并合并 |
| `GET /generations/{generation_id}/manual-reviews` | 登录 | 无 | `200 [ManualReviewOut]` | 404 生成记录；普通卖家仅自己的记录；只返回该生成的人工复核记录 |
| `POST /generations/{generation_id}/manual-reviews` | admin/labeler/reviewer | Body `ManualReviewCreate {rule_id, fields?, note?≤1000, status="confirmed"}` | `200 ManualReviewOut`（upsert；重复确认幂等） | 404；409 非 TikTok/没有待人工复核规则/rule_id 不属于 manual-only 规则；fields 未传时用该规则缺失 data_id |
| `POST /generations/{generation_id}/manual-reviews/{rule_id}/revoke` | admin/labeler/reviewer | Body 可选 `ManualReviewAction {review_note?, note?}` | `200 ManualReviewOut`（status=revoked，保留审计） | 404 生成/该规则无人工复核；409 非 TikTok；重复撤销幂等不改审计字段 |
| `POST /generations/{generation_id}/manual-reviews/{rule_id}/reject` | admin/labeler/reviewer | Body 可选 `ManualReviewAction` | `200 ManualReviewOut`（status=rejected） | 404；409 非 TikTok；重复操作幂等 |
| `POST /generations/{generation_id}/compliance/{rule_id}` | admin/labeler/user | 无 | `200 ComplianceCheck` 或 `PlatformComplianceCheck`（平台规则附带 source/region/skipped/reference_only 等） | 生成记录不存在或无内容 409；规则不存在 404；通用/平台规则均按 id 查找 |
| `POST /generations/{generation_id}/compliance/{rule_id}/suggest` | admin/labeler/user | Body `ComplianceFixSuggestionRequest {message?, suggestion?}` | `200 ComplianceFixSuggestion`（text/fabric/care/model/mock） | 生成记录不存在或无内容 409；规则不存在 404；样衣不存在 409；模板/模型兜底 |
| `POST /generations/{generation_id}/export` | admin/labeler/user | Body 可选 `ExportRequest {content?}`；内容覆盖时视为改稿，旧确认/合规失效 | `200 application/zip`，文件名 `bugu-export-<sku>-<platform>-<lang>-<variant>.zip`；含 listing/size/attributes/compliance/images/manifest 等；响应头 `X-Export-Files`，有警告时带 `X-Compliance-Warning-Count` / `X-Compliance-Warnings`，人工复核时带 `X-Compliance-Warning` / `X-Manual-Review-Fields` / `X-Manual-Review-Confirmed` | 404；409 统一闸门；通用 high 阻断（“当前合规存在高风险项，请先修复后再导出”）；warn 不阻断；平台参考报告失败忽略 |

`GenerationOut` 主要字段：`id`、`product_id`、`platform`、`language`、`variant`、`content`、`original_content`、`content_confirmed_at`、`compliance_score`、`cost_cny`、`latency_ms`、`created_at`。`content` 常见键：`title`、`bullets`、`description`、`keywords`、`size_chart`、`fabric`、`care`、`scores`、`variant_previews`、`sources`、`rag`、`model`、`mock`。

`ComplianceOut` 主要字段：`generation_id`、`score`、`export_allowed`、`counts`、`checks`、`rules_version`（0.2.3）、`checked_at`、`warnings`；平台参考扩展字段包括 `platform`、`engine_version`、`rules_applied`、`rules_skipped`、`rules_skipped_details`、`rules_not_applicable`、`market_region`、`platform_error`、`platform_checks`、`manual_review_*`、`reference_only=true` 等。**平台字段不参与通用 `export_allowed` 与六步闸门**。

### 5.6 标注与复核

| 方法与路径 | 权限 | 请求 | 成功响应 | 关键错误与说明 |
|---|---|---|---|---|
| `GET /annotations/fields` | 登录 | Query `garment_type`（默认 bra） | `200 {"fields":[...]}`：该品类 8 个识别属性 + 3 个选填结构化字段的字段定义（含 key/label/options 等） | 未知/非法 garment_type 回退文胸字段；用于前端动态渲染 |
| `GET /annotations/stats` | admin/labeler/reviewer | 无 | `200 AnnotationStats {total,pending,draft,rejected,submitted,reviewed}` | 按可见范围统计：labeler 仅自己相关/无标注；reviewer 仅 submitted/reviewed，pending=submitted；admin 全量；统计不随筛选/limit 变化 |
| `GET /annotations/queue` | admin/labeler/reviewer | Query `status=all|pending|draft|submitted|reviewed|rejected`，`limit=200`（夹 1..500） | `200 [AnnotationQueueItem {product, annotation, progress}]`，按样衣创建时间倒序 | reviewer 仅能看到 submitted/reviewed（draft 映射到 submitted；rejected 空集）；labeler 仅自己的标注/未标注；limit 夹 1..500 |
| `GET /annotations/export` | reviewer/admin | 无 | `200 application/x-ndjson`，附件 `bugu-annotations.jsonl`；响应头 `X-Annotation-Count` | 只导出 `status=reviewed`；未复核不进训练集；计数按换行数 |
| `GET /annotations/{product_id}` | admin/labeler/reviewer | 无 | `200 {"product": ProductOut, "annotation": AnnotationOut|null, "progress": int}` | 404 样衣；reviewer 对未提交/草稿/驳回 403；labeler 看到他人标注 403；admin 全部 |
| `PUT /annotations/{product_id}` | labeler/admin | Body `AnnotationSave {labels: {key: str}, notes?≤1000}` | `200 AnnotationOut`（保存/更新草稿；rejected 再保存回到 draft 并清复核信息） | 404；422 选项值/结构化字段非法（分号拼接）；409 已提交或已复核不可直接改；403 他人标注 |
| `POST /annotations/{product_id}/submit` | labeler/admin | Body `AnnotationSubmit`（同 AnnotationSave） | `200 AnnotationOut`（status=submitted，Product.status=annotated） | 404；422 选项/结构化校验或还缺字段（列出缺项）；403 只能提交自己的；409 已提交/已复核 |
| `POST /annotations/{product_id}/review` | reviewer/admin | Body `AnnotationReview {decision: reviewed|rejected, note?}` | `200 AnnotationOut`（写 reviewer 快照/时间/意见） | 404 无标注；409 只有 submitted 可复核；403 不能复核自己标注；422 驳回必须填原因 |

标注状态机：`（无标注）` → `draft`（保存）→ `submitted`（提交）→ `reviewed` / `rejected`；`rejected` 保存或重新提交回到 `draft`/再次 `submitted`。`submitted`/`reviewed` 期间字段只读。标注 8 个必填字段 + 3 个选填字段：`material_composition`（若填必须包含数字百分比）、`care_instructions`、`size_range`；所有选项必须来自 `/annotations/fields` 返回的当前品类词条；`selling_points` 可多选（按 `/`、`／`、`、`、逗号、分号拆分校验）。`AnnotationOut` 额外补 `labeler_username/labeler_display_name` 等展示字段。

### 5.7 知识图谱训练语料

| 方法与路径 | 权限 | 请求 | 成功响应 | 关键错误与说明 |
|---|---|---|---|---|
| `POST /kg-text-samples` | admin/labeler | Body `KGTextSampleCreate {product_id, text?≤300, note?≤1000}` | `201 KGTextSampleOut`（status=draft, source=real, split 按 product_id 固定） | 404 样衣；403 labeler 非自己的标注样衣/已属他人标注；422 必须是 dataset_type=annotation 且品类属于三品类之一；不要求 annotation 已复核（草稿可先建） |
| `GET /kg-text-samples` | admin/labeler/reviewer | Query `status=all|pending|draft|submitted|reviewed|rejected`（默认 all；reviewer 的 pending 映射为 submitted），`annotation_id?`、`source?`、`style?`、`limit=200`（夹 1..500） | `200 KGTextSampleList {items, stats, total/draft/submitted/reviewed/rejected}`，按 `updated_at desc, created_at desc` | 422 status 不合法；labeler 只统计/列出自己的；reviewer 只看到 submitted/reviewed；admin 全部；统计不随筛选和 limit 变化 |
| `POST /annotations/{annotation_id}/generate-corpus` | admin/labeler | Body `KGGenerateCorpusRequest {styles?: [listing_short, detail_long, buyer_colloquial]（1–3 且不重复，默认三种）, force?=false}` | `200 KGGenerateCorpusOut {annotation_id, created:[KGTextSampleOut], created_count, warnings, failed:[{style,reason}]}` | 404 标注不存在/关联样衣不存在；422 标注必须 reviewed/品类不支持/标注字段构建事实失败；部分风格失败只记 failed；全部失败 502；结果 source=teacher_synthetic，重复风格是否覆盖受 force/已存在记录影响 |
| `POST /kg-text-samples/export/download` | admin | 无 | `200 application/zip`，含 `train.jsonl`、`dev.jsonl`、`frozen/test.jsonl`、`manifest.json`（manifest 记录相对路径，不带服务器绝对路径） | 422 暂无可导出的已复核语料（无 reviewed）；只在内存打包 |
| `POST /kg-text-samples/export` | admin | 无 | `200 dict`：写出 `storage/kg_text/export/<时间戳>/` 下 train/dev/frozen/test + manifest，返回 `output_dir`、`path`、`files`、`counts` 等 | 只导出 reviewed；按固定 split；未复核数据不落盘 |
| `GET /kg-text-samples/{sample_id}` | admin/labeler/reviewer | 无 | `200 KGTextSampleOut` | 404 不存在；403 存在但不可见（labeler 仅自己的；reviewer 仅 submitted/reviewed） |
| `PATCH /kg-text-samples/{sample_id}` | admin/labeler | Body `KGTextSampleUpdate`（text/entities/relations/negative/note，仅更新显式字段；草稿可半成品） | `200 KGTextSampleOut`（rejected 再保存回到 draft 并清复核信息） | 404/403；409 已提交或已复核不可改；labeler 只能改自己的；admin 可代操作 |
| `POST /kg-text-samples/{sample_id}/submit` | admin/labeler | 无 | `200 KGTextSampleOut`（status=submitted，清上轮复核信息） | 404/403；409 已提交/已复核；422 校验失败（长度/offset/实体类型/关系/负例备注等，中文分号拼接） |
| `POST /kg-text-samples/{sample_id}/review` | admin/reviewer | Body `KGTextSampleReview {decision: approved|rejected, note?}` | `200 KGTextSampleOut`（reviewed/rejected，写复核人/意见/时间） | 404/403；403 不能复核自己的；409 只有 submitted 可复核；422 驳回必须填意见 |
| `DELETE /kg-text-samples/{sample_id}` | admin/labeler | 无 | `204` | 404；labeler 只能删自己创建的 draft/rejected（否则 403）；admin 可删任意 |
| `POST /kg-text-samples/batch-delete` | admin/labeler | Body `BatchDeleteRequest {ids: [1..100]}` | `200 BatchDeleteOut`（deleted_ids/not_found_ids/failed） | 逐条事务；labeler 删除非自己或非 draft/rejected 记入 failed；仍返回 200；空字符串 422 |

数据形状：`entities` 为 `{id, type, text, start, end}`（start/end 是原文的 Python 字符偏移，左闭右开）；`relations` 为 `{head, relation, tail}`（head/tail 引用同一份 entities 的 id）；`negative=true` 表示“无关系负例”（实体照常标注，但关系留空，备注说明原因）。`split` 按 `sha256(product_id) mod 10` 固定为 train（0–6）/dev（7–8）/test（9），创建后不随编辑变化；`source` 为 real / teacher_synthetic；教师合成样本带 `style`、`annotation_id`、`teacher_model`。

### 5.8 评测、知识库与健康检查

| 方法与路径 | 权限 | 请求 | 成功响应 | 关键错误与说明 |
|---|---|---|---|---|
| `GET /eval/summary` | 公开 | 无 | `200 dict`（离线评测汇总，读取离线评测产出） | 只读；不触发模型 |
| `GET /knowledge/search` | 公开 | Query `q`（必填）、`limit=4` | `200 {"query", "count", "results"}`（知识片段检索，供 RAG 溯源） | 语义/关键词检索由 `search_knowledge` 实现；无结果 count=0 |
| `GET /health`、`GET /api/v1/health` | 公开 | 无 | `200 HealthResponse {status, app, env, version, database}`；生产环境额外跑就绪检查，未就绪返回该结构 + `status="not_ready"` + `checks`（**503**） | 非生产只 ping 数据库，不保证表/管理员/存储；探针不建表、不创建管理员 |
| `GET /readyz`、`GET /api/v1/readyz` | 公开（OpenAPI 隐藏） | 无 | `200 {"status":"ready", "app", "env", "version", "checks"}` | 任意环境都检查数据库、全部表、启用中的 admin、存储目录可写；失败返回 **503** 同结构（`status="not_ready"`） |

## 6. 事务、幂等与并发

- **会话边界**：`get_db` 只负责创建/关闭 Session，不在请求结束时自动 commit；写操作在路由内显式 `db.commit()`。异常路径依赖 Session 回滚，避免半成品写入。
- **批量接口**：`POST /products/batch-delete`、`POST /kg-text-samples/batch-delete` 按单条记录分别处理并提交（见 `BatchDeleteRequest` 注释），返回成功/不存在/失败三组；整批 HTTP 仍是 200。
- **锁**：删除样衣、生成套图等需要“先锁 product 行”（`SELECT ... FOR UPDATE`）再读写关联记录，避免并发删改造成悬挂数据。
- **删除顺序**：删除 product 先删数据库记录并 commit，成功后再清理媒体文件；文件清理失败只留垃圾，不回滚数据库。
- **幂等/复用**：
  - `POST /generations/{id}/manual-reviews` 重复确认同一 (generation, rule) 是 upsert，幂等；
  - revoke/reject 对同一状态重复调用幂等，不覆盖已有审计字段；
  - `POST .../generations/batch` 的 `force=false` 复用同平台/语言/版本且事实未变的最新记录（中文原稿也复用未降级稿）；
  - `POST /translate` 无幂等缓存，失败由调用方重试。
- **快照**：合规结果、商品事实 hash、内容确认时间一起决定“能否导出”；修改内容会清空 content 确认并使合规快照失效；导出时复用同一闸门确认过的 `generation.compliance_report`，并叠加平台参考字段（失败忽略）。
- **导出文件**：文案包 ZIP 命名 `bugu-export-<sku>-<platform>-<language>-<variant>.zip`；同步生成 `manifest.json`；不包含历史 AI 背景图；套图导出/标注导出/KG 训练包有各自固定数据结构，详见上方端点说明。

## 7. 关键流程示例（curl）

> 以下示例用 `BASE=http://127.0.0.1:8000`（生产改为实际域名），用 `jq` 取返回里的 id；完整字段见上方各端点表。`AUTH` 数组用于普通 JSON 请求，上传接口只带 Authorization 头。

```bash
BASE=http://127.0.0.1:8000
# 1) 登录：把 <admin-password> 换成实际密码（不要在文档/仓库保存密码）
TOKEN=$(curl -s -X POST "$BASE/api/v1/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<admin-password>"}' | jq -r .access_token)
AUTH=(-H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json')

# 2) 上传图片 → 创建样衣
UP=$(curl -s -X POST "$BASE/api/v1/uploads" -H "Authorization: Bearer $TOKEN" -F file=@sample.jpg)
URL=$(echo "$UP" | jq -r .url)
PID=$(curl -s -X POST "$BASE/api/v1/products" "${AUTH[@]}" \
  -d "{\"title\":\"示例文胸\",\"image_url\":\"$URL\",\"garment_type\":\"bra\"}" | jq -r .id)

# 3) 识别 → 手工修正低置信度/漏项 → 确认属性
curl -s -X POST "$BASE/api/v1/products/$PID/recognize" -H "Authorization: Bearer $TOKEN" >/dev/null
# 例：选项值错误用 value 改；值对但需人工确认用 confirm=true（value 与 confirm 二选一）
curl -s -X PATCH "$BASE/api/v1/products/$PID/attributes" "${AUTH[@]}" -d '{"key":"cup","value":"3/4 杯"}'
curl -s -X PATCH "$BASE/api/v1/products/$PID/attributes" "${AUTH[@]}" -d '{"key":"cup","confirm":true}'
curl -s -X POST "$BASE/api/v1/products/$PID/confirm" -H "Authorization: Bearer $TOKEN"

# 4) 生成 → 合规 → 确认文案 → 导出（六步的后四步）
GID=$(curl -s -X POST "$BASE/api/v1/products/$PID/generate" "${AUTH[@]}" \
  -d '{"platform":"tiktok","language":"en","variant":"stable"}' | jq -r .id)
curl -s -X POST "$BASE/api/v1/generations/$GID/compliance" -H "Authorization: Bearer $TOKEN"
# 若修改文案：PATCH /generations/$GID/content，然后重新跑合规；否则沿用上面的报告
curl -s -X POST "$BASE/api/v1/generations/$GID/confirm" -H "Authorization: Bearer $TOKEN"
curl -s -X POST "$BASE/api/v1/generations/$GID/export" -H "Authorization: Bearer $TOKEN" -o listing.zip
```

```bash
# 5) 标注：标注样衣必须是 dataset_type=annotation（与六步样衣分开），这里另建一条
APID=$(curl -s -X POST "$BASE/api/v1/products" "${AUTH[@]}" \
  -d "{\"title\":\"示例标注文胸\",\"image_url\":\"$URL\",\"garment_type\":\"bra\",\"dataset_type\":\"annotation\"}" | jq -r .id)
# 保存草稿 → 提交（admin/labeler；也可换 labeler 的 token）
curl -s -X PUT "$BASE/api/v1/annotations/$APID" "${AUTH[@]}" \
  -d '{"labels":{"category":"文胸","cup":"3/4 杯","strap":"固定","lace":"蕾丝","fabric":"锦纶/氨纶","craft":"无钢圈","style":"通勤","selling_points":"聚拢 / 透气"},"notes":"由图片可见"}'
curl -s -X POST "$BASE/api/v1/annotations/$APID/submit" "${AUTH[@]}" -d '{}'
# 复核要换另一个 reviewer/admin 账号（不能复核自己提交的标注）
TOKEN2=$(curl -s -X POST "$BASE/api/v1/auth/login" -H 'Content-Type: application/json' \
  -d '{"username":"<reviewer>","password":"<reviewer-password>"}' | jq -r .access_token)
AUTH2=(-H "Authorization: Bearer $TOKEN2" -H 'Content-Type: application/json')
curl -s -X POST "$BASE/api/v1/annotations/$APID/review" "${AUTH2[@]}" -d '{"decision":"reviewed"}'
# 只有 reviewed 的标注可导出 NDJSON（reviewer/admin）
curl -s "$BASE/api/v1/annotations/export" -H "Authorization: Bearer $TOKEN" -o annotations.jsonl

# 6) 语料：从已复核标注生成教师草稿（admin/labeler）或手工新建（POST /kg-text-samples）
AID=$(curl -s "$BASE/api/v1/annotations/$APID" -H "Authorization: Bearer $TOKEN" | jq -r .annotation.id)
curl -s -X POST "$BASE/api/v1/annotations/$AID/generate-corpus" "${AUTH[@]}" \
  -d '{"styles":["listing_short","detail_long"],"force":false}'
SID=$(curl -s -X POST "$BASE/api/v1/kg-text-samples" "${AUTH[@]}" -d "{\"product_id\":\"$APID\"}" | jq -r .id)
# 编辑草稿（text/entities/relations 形状见 5.7）→ 提交 → reviewer 复核
curl -s -X PATCH "$BASE/api/v1/kg-text-samples/$SID" "${AUTH[@]}" \
  -d '{"text":"这款无钢圈文胸为 3/4 杯，采用锦纶 82% / 氨纶 18% 面料。","entities":[{"id":"e1","type":"Product","text":"文胸","start":5,"end":7}],"relations":[],"negative":true,"note":"无关系负例：只有商品实体"}'
curl -s -X POST "$BASE/api/v1/kg-text-samples/$SID/submit" "${AUTH[@]}" -d '{}'
curl -s -X POST "$BASE/api/v1/kg-text-samples/$SID/review" "${AUTH2[@]}" -d '{"decision":"approved"}'
# 管理员下载训练包（train/dev/frozen/test + manifest）
curl -s -X POST "$BASE/api/v1/kg-text-samples/export/download" -H "Authorization: Bearer $TOKEN" -o corpus.zip

# 7) 批量删除（admin）：单条失败不拖垮整批，HTTP 仍 200，看 failed/not_found_ids
curl -s -X POST "$BASE/api/v1/products/batch-delete" "${AUTH[@]}" -d '{"ids":["id-1","id-2"]}'
```

注意：
- 示例中 `PUT /annotations/$APID` 的 `labels` 省略了选填三字段（完全合法）；若填写 `material_composition`，必须带数字百分比；8 个必填项在提交时必须齐全。
- `POST /annotations/{annotation_id}/generate-corpus` 需要标注 `status=reviewed`；示例中 `$AID` 是 `GET /annotations/{product_id}` 返回的 `annotation.id`，不是 `product_id`。
- 用 reviewer 账号复核时使用 `AUTH2`；reviewer 只能看/复核 submitted 状态样本，且不能复核自己标注的样本。
- `/kg-text-samples/export/download` 与 `/kg-text-samples/export` 的触发方法都是 `POST`；下载与落盘导出都只包含 `reviewed` 语料。

## 8. 与代码逐项对照

- 认证/角色：`apps/api/app/auth.py`（JWT、Cookie、`get_current_user`、`require_roles`）、`apps/api/app/auth_routes.py`（注册/登录/用户 CRUD）。
- 业务端点：`apps/api/app/routes.py`（翻译/上传/样衣/图片/生成/合规/标注/评测/健康）、`apps/api/app/kg_text_routes.py`（语料）。
- 请求/响应模型：`apps/api/app/schemas.py`。
- 六步推导与闸门：`apps/api/app/services/workflow.py`、`apps/api/app/services/compliance.py`、`apps/api/app/services/platform_rules.py`、`apps/api/app/services/export.py`。
- 字段选项/标注校验：`apps/api/app/services/annotation.py`；知识图谱校验/教师生成：`apps/api/app/services/kg_text.py`、`kg_teacher.py`。
- 健康/就绪：`apps/api/app/main.py`；数据库连接与会话：`apps/api/app/db.py`。
- 运行本地测试（只读检查）：在 `apps/api` 下 `uv run pytest -q`（当前代码口径 322 passed）；不修改业务代码即可逐项对照本文件。
