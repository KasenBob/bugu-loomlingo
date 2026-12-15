# 布谷织译 API 后端

FastAPI + SQLAlchemy 2.x + PostgreSQL（pgvector）+ Redis。

对前端提供 `/api/v1` 下的样衣、文案生成、合规、套图、标注与评测接口；模型未配置时默认走
Mock 识别与模板文案，离线也能跑通六步流程。

## 1. 模块地图

| 路径 | 职责 | 读代码时先看什么 |
| --- | --- | --- |
| `app/main.py` | 创建 FastAPI 实例，挂 CORS、`/media` 静态目录和三个 Router；lifespan 建表/建首个管理员 | `/health` 与 `/readyz` 的区别、production 启动失败策略 |
| `app/config.py` | pydantic-settings 配置中心，环境变量 > `.env` > 默认值 | 哪些开关会改变行为（`VISION_MODE`/`CONTENT_MODE`） |
| `app/db.py` | Engine、SessionLocal、`Base`、`get_db()`、幂等 `init_db()` | 为什么 `autoflush=False`、事务由谁提交 |
| `app/models.py` | 6 张表：users / products / generations / product_images / knowledge_chunks / annotations | `active_generation_id` 循环外键、状态取值 |
| `app/schemas.py` | 全部请求/响应 Pydantic 模型 | 字段约束与 `from_attributes` |
| `app/auth.py` | 密码哈希、JWT 签发/解析、`get_current_user` / `require_roles` | 401 与 403 的分界 |
| `app/auth_routes.py` | 注册、登录、登出、当前用户、管理员用户 CRUD | HttpOnly Cookie、管理员自我保护 |
| `app/routes.py` | 业务路由总入口：校验 + 调 services + 落库 | 按文件内分组 banner 读，不要从头到尾平铺 |
| `app/services/recognition.py` | 第 1 步：Qwen-VL / Mock 识别 8 属性 | qwen 失败返回 502、mock 显式模式与 `mock` 门禁 |
| `app/services/content.py` | 第 3 步：模板优先 + DeepSeek 增强的 listing | 平台/语言/版本、RAG 注入 |
| `app/services/llm.py` | OpenAI 兼容客户端（DeepSeek） | 无 Key/超时如何回退 |
| `app/services/compliance_llm.py` | 第 4 步：LLM 语义合规 + 规则兜底 | 三层回退、医疗/绝对化硬拦截 |
| `app/services/compliance.py` | 纯规则合规引擎（8 类检查、百分制） | 评分公式与离线可测 |
| `app/services/workflow.py` | 六步状态派生，不新增表 | `active_generation`、每步 409 原因 |
| `app/services/image_edit.py` | AI 模特图/商品保真合成（DashScope 异步任务） | 失败如何转 502 |
| `app/services/detail_page.py` | 1200 宽详情长图（PIL） | 缺图/缺字体的留白策略 |
| `app/services/image_set.py` | 5 张套图（主图/卖点/材质/尺码/场景） | 整批失败语义、图片顺序 |
| `app/services/media.py` | `resolve_media_path()`：把库里的 `/media/...` 地址还原成磁盘路径 | 路径穿越防护、http 图不下载 |
| `app/services/visual_detail.py` | 正面装饰 vs 背面内衬识别，给 AI 模特图补保真约束 | 失败不阻断生图，改为提示人工复核 |
| `app/services/long_image.py` | 多图竖向拼接长图 | 坏图跳过、全坏才报错 |
| `app/services/export.py` | 导出 ZIP（文案/尺码/合规报告/图片/指南） | 单附件失败不拖垮整包 |
| `app/services/annotation.py` | 标注校验、提交/复核、JSONL 导出 | 权限与 422 缺失字段 |
| `app/services/retrieval.py` | pgvector 知识库检索 | 无库/空查询直接返回空 |
| `app/services/embeddings.py` | 本地哈希向量（1536 维） | 零依赖、确定性 |
| `app/eval/` | 合规校准集与评测结果 JSON | `compliance_cases.json` |
| `scripts/` | 建库、灌知识、评测脚本 | `init_db.py`、`seed_knowledge.py`、`eval_*.py` |
| `tests/` | 真实 PostgreSQL 上的接口/单元测试 | `conftest.py` 的 fixture 契约 |

## 2. 本地启动

前置：Python 3.12 + [uv](https://docs.astral.sh/uv/)，以及仓库根目录的 PostgreSQL(pgvector) 与
Redis（`docker compose up -d`）。

```bash
# 仓库根目录：准备环境变量（至少确认 DATABASE_URL）
cp .env.example .env
docker compose up -d

cd apps/api
uv sync
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- API 文档：<http://127.0.0.1:8000/docs>
- 轻量健康检查：`GET /api/v1/health`（只检查数据库连接）
- 就绪探针：`GET /api/v1/readyz`（数据库 + 表 + 管理员 + 存储目录，失败返回 503）
- 上传文件默认落 `apps/api/data/uploads`，通过 `/media/...` 访问。

常用环境变量（完整列表见 `app/config.py`）：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://bugu:bugu_dev@127.0.0.1:5432/bugu` | 业务库 |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` | 缓存/限流；测试用 db 15 |
| `STORAGE_DIR` | `./data/uploads` | 上传与生成图片目录 |
| `APP_ENV` | `development` | `production` 时强制校验并覆盖默认密钥 |
| `AUTH_SECRET_KEY` | 开发占位值 | 生产必须覆盖；`APP_ENV=production` 使用默认值时启动直接报错 |
| `ADMIN_PASSWORD` | `admin12345` | 生产必须覆盖；`APP_ENV=production` 使用默认值时启动直接报错 |
| `ALLOWED_IMAGE_HOSTS` | 空 | 远程图片 URL 白名单（逗号分隔 host）；默认禁用远程 URL |
| `VISION_MODE` | `mock` | `mock` 离线；`qwen` 调 DashScope |
| `CONTENT_MODE` | `auto` | `auto`/`deepseek`/`template` |
| `DASHSCOPE_API_KEY` / `DEEPSEEK_API_KEY` | 空 | 为空自动回退 Mock/模板 |

首次启动会自动建表并创建管理员（默认 `admin` / `admin12345`，用 `ADMIN_USERNAME` /
`ADMIN_PASSWORD` 覆盖）。开发环境数据库没起来时启动不会崩，`/health` 报 `degraded`；
生产环境建表失败会让进程直接退出，避免“假健康”。

> **生产 fail-closed**：`APP_ENV=production` 时必须显式设置非默认的 `AUTH_SECRET_KEY` 与
> `ADMIN_PASSWORD`，否则 `Settings` 校验直接失败、uvicorn/导入 `app.main` 启动报错；
> 默认值只用于课堂/开发离线启动。远程图片默认禁用，识别/视觉/自动取证只读取本站
> `storage_dir` 下、经 containment 校验的 `/media/...` 文件；确需远程 URL 时用
> `ALLOWED_IMAGE_HOSTS` 精确配置 host（逗号分隔）。

## 3. 测试

```bash
cd apps/api
uv run pytest -q
```

当前用例数：**165 passed**（真实 PostgreSQL，非 SQLite）。

独立测试库的注意事项：

1. 默认连接 `<业务库名>_test`（如 `bugu_test`），可用 `TEST_DATABASE_URL` 覆盖；
   测试启动时会尝试自动建库。
2. 库名必须以 `_test` 结尾，否则 `conftest.py` 直接 `RuntimeError`，防止误清开发/生产数据。
3. PostgreSQL 连不上时，DB 相关用例整体 `skip` 而不是失败；纯单元测试仍可跑。
4. 每个用例前后 `TRUNCATE ... RESTART IDENTITY CASCADE`，用例之间互不影响。
5. `tests/conftest.py` 在导入 `app` **之前**写好环境变量：测试库、`APP_ENV=test`、
   `CONTENT_MODE=template`、`VISION_MODE=mock`、临时 `STORAGE_DIR`、Redis db15，
   避免测试打到真实 Key 或真实上传目录。
6. 测试会真实读写文件与数据库，不要指向共享环境；本地失败先确认 Docker 数据库是否在跑。

单独跑某个模块：

```bash
uv run pytest tests/test_api_integration.py -q
uv run pytest tests/test_image_set.py -q
```

## 4. 六步流程与 services 对应

状态全部从 `products` / `generations` / `product_images` 派生，`services/workflow.py` 是唯一
口径；前端进度条和各写接口的 409 门禁都读它。

| 步骤 | 完成条件 | 主要代码 |
| --- | --- | --- |
| 1 上传并识别 | 已上传样衣图并识别出 8 属性，或手工填好 `items` | `routes.upload_image`、`routes.recognize_product`、`services/recognition.py` |
| 2 确认属性 | `status in (confirmed, annotated)` 且 8 属性齐全 | `routes.update_product_attribute`、`routes.confirm_product_attributes` |
| 3 生成内容 | 至少一条 generation | `routes.generate_listing` / `generate_batch`、`services/content.py`、`services/llm.py`、`services/retrieval.py` |
| 4 合规检查 | 当前版本 `compliance_score == 100`（无 warn/high） | `services/compliance_llm.py` + `services/compliance.py` |
| 5 文案确认 | `content_confirmed_at` 非空 | `routes.confirm_generation_content` |
| 6 套图与导出 | 已有套图/上传图，且文案已确认、合规通过 | `services/image_set.py`、`detail_page.py`、`long_image.py`、`export.py`、`image_edit.py` |

旁路：`services/annotation.py` 负责标注与复核；`routes.py` 末尾的 annotations 路由是标注队列/
保存/提交/复核入口。评测与知识库检索在 `routes.eval_summary` / `knowledge_search`。

## 5. 请求处理约定

- **依赖注入**：`Depends(get_db)` 给每个请求一个 Session；`Depends(get_current_user)` 解析
  Bearer 或 HttpOnly Cookie；`Depends(require_roles(...))` 在登录基础上做角色白名单。
- **角色**：内容写 = admin/labeler/user；标注 = labeler/reviewer/admin；删除样衣 = admin；
  复核 = reviewer/admin，且禁止自审。普通用户只能操作自己的样衣。
- **active_generation**：`products.active_generation_id` 是用户选中的当前版本，为空回退最新版；
  套图、确认、导出都要求目标版本就是 active，否则 409。
- **状态码**：401 未登录/凭证失效；403 角色不够/账号停用；404 不存在或无权知道存在；
  409 业务前置未完成（未识别、未确认、未过合规、版本不对）。
- **事务与文件**：上传/普通生成/套图先写文件再 commit，commit 失败回滚并清理新文件；
  删除类先 commit 再删文件；`model-image/generate` 与 `model-image/composite` 均先预检
  容量、落盘成功后再 commit。
- **分页/排序**：列表用固定上限（商品 50、生成记录 20、标注队列 1–200）；套图按
  `sort_order, created_at`，上传图从 0、AI 套图从 5 开始。

## 6. 常用脚本

在 `apps/api` 目录下用 `-m` 以“模块”方式运行；直接 `python scripts/xxx.py` 会因
`app` 不在 `sys.path` 而报 `ModuleNotFoundError`。

```bash
uv run python -m scripts.init_db          # 建表（幂等，可重复执行）
uv run python -m scripts.seed_knowledge   # 灌知识库（幂等）
uv run python -m scripts.eval_rag         # RAG 检索评测，写 app/eval/rag_results.json
uv run python -m scripts.eval_compliance  # 合规校准集评测，写 app/eval/compliance_results.json
```

## 7. 延伸阅读

- 后端核心逐文件教学注释：[../../docs/代码注释-后端核心.md](../../docs/代码注释-后端核心.md)
- AI 服务与脚本测试注释：[../../docs/代码注释-AI服务.md](../../docs/代码注释-AI服务.md)、
  [../../docs/代码注释-脚本测试.md](../../docs/代码注释-脚本测试.md)
- 全局启动与部署：[../../README.md](../../README.md)、`../../deploy/`
- 清理后的代码地图：[../../docs/代码清理-后端结果.md](../../docs/代码清理-后端结果.md)、
  [../../docs/代码清理-前端结果.md](../../docs/代码清理-前端结果.md)
- 面向学生的阅读顺序：[../../docs/代码阅读指南.md](../../docs/代码阅读指南.md)
