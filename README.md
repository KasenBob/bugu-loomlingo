# 布谷织译 LoomLingo · 普宁内衣出海工作台

把普宁内衣工厂的样衣图片与工艺参数，整理成海外消费者看得懂、可直接上架的多平台商品页；同时让标注员、复核员在日常标注中沉淀可训练的中文实体关系语料，把「内容生产」与「语料建设」放进同一个工作台。

> 世校赛「三自主」赛道项目 · 当前版本为可演示、可部署的迭代版工作台，功能与数据口径以仓库当前代码为准。

## 当前功能

### 1. 四类角色

| 角色 | 典型使用者 | 主要能力 |
|---|---|---|
| 普通用户 `user` | 工厂/卖家 | 上传样衣、我的记录、完整六步内容流程、导出素材包 |
| 标注员 `labeler` | 学生标注员 | 上传标注样衣、完成 8 属性标注、提交标注、从已复核自己的标注生成教师语料 |
| 复核员 `reviewer` | 学生复核员 | 复核标注（通过/驳回）、复核 KG 语料、查看评测看板；不进入样衣六步、不创建语料 |
| 管理员 `admin` | 指导教师/运维 | 全部业务页面、用户管理、批量删除、导出训练包、平台规则与评测查看 |

导航入口由角色决定（普通用户只有「我的记录」；复核员只看到「标注 / 语料 / 评测」）；真正的权限校验在后端，未登录返回 `401`，越权返回 `403`，管理员不能停用/删除自己，也不能复核自己提交的标注。

### 2. 三品类、六步内容流程

- **三品类**：文胸 `bra`、女裤 `women_panty`、男裤 `men_panty`。同一套流程，识别字段、尺码表列与模特图形态按品类区分。
- **六步向导**：
  1. 上传图片：选择品类、目标市场（默认印尼 ID，可切换 ID/TH/MY/VN/PH/US），可填平台数据源；上传并识别。
  2. 确认属性：8 项必填属性逐项「修改 / 确认无误」，可编辑并保存尺码表；3 个选填结构化字段（材质成分、洗护说明、尺码范围）。
  3. 生成内容：TikTok Shop / Shopee / Lazada × English / Bahasa Indonesia / ภาษาไทย / 中文原版；平台内可选稳健版 / 种草版 / 促销版。
  4. 内容合规预检：通用 8 条规则；`high` 阻断、`warn` 提示不阻断；平台参考另页展示。
  5. 文案确认：对照原始文案与合规修改后文案，确认当前对外版本。
  6. 套图与导出：5 张标准套图、AI 模特三角度、裤装 AI 多图编辑、自己插入图片、长图、ZIP 素材包下载。

上传限制：新建样衣第一张为主图，可再带最多 4 张细节图（共 5 张）；JPG / PNG / WebP，单张 ≤10MB。套图容量上限 20 张。最终 ZIP 含 `listing`、尺码表、合规报告、套图/长图、上传说明与 `manifest.json`。

### 3. 合规 2.0 与平台参考

- **通用 8 条**：成分与洗护 `COMPOSITION`、尺码换算 `SIZE_CHART`、原产地 `ORIGIN`、图片合规 `IMAGE`、功效宣称 `CLAIM_EFFICACY`、绝对化用语 `ABSOLUTE`、促销规则 `PROMO`、知识产权 `IP`。
- **导出闸门只看通用 8 条**：没有 `high` 即可进入下一步；存在 `warn` 时显示「可导出 · 有待修正提示」，导出前必须勾选确认「已知晓待修正提示」；存在 `high` 时禁止导出。
- **平台参考**：TikTok Shop 参考规则（当前版本 27 条，单一来源在 `apps/api/app/data/platform_rules/tiktok.rules.json`）与人工复核记录在独立页面 `/products/[id]/platform-ref` 展示，**不参与导出闸门**，页面明确标注「仅供参考」。
- **规则口径**：平台规则、缺数据、未判定都不会伪装成通过；平台参考页显示已判/未判定数量和原始来源，不替代平台最新条款与人工审核。

### 4. 套图与 AI 辅助

- **标准套图**：主图、卖点图、材质图、尺码图、场景图 5 张，可一键生成/重新生成，不覆盖用户自己插入的图片。
- **AI 模特（实验辅图）**：文胸生成全躯干 3 张；女裤/男裤生成腰胯/腿部 3 张。角度（正面 + 约 35° + 约 65°）为近似值，需人工挑选；仅作详情页/氛围图参考，不替代真实主图。
- **AI 多图编辑（实验）**：仅裤装（女裤/男裤）显示，基于真实平铺图与 AI 正面底图生成更贴近结构的辅图；不是 2D 贴图，也不能保证高腰/侧拼等复杂版型的结构保真。
- **历史 2D 保真合成已移除**：当前第 6 步不再提供 2D 保真合成入口；相关限制与版型风险提示保留在图像服务与页面说明中。

### 5. 标注与 KG 语料闭环

- **标注流程**：`/label/upload` 选品类上传标注样衣 → `/label` 标注队列（我的任务/我的复核队列/全部）→ `/label/[id]` 完成 8 属性 + 3 个选填结构化字段 → 保存草稿 / 提交标注 → 复核员通过或驳回（驳回必须填原因）→ 标注员修改重提。
- **结构化标注**：8 项必填（品类、杯型/腰型、肩带/版型、花边/面料、面料、工艺、风格、内档/囊袋/卖点等按品类区分）；选填「材质成分」须包含数字百分比，如 `锦纶82%/氨纶18%`；另有洗护说明、尺码范围。
- **KG 语料**：`/kg-data` 只能从 `/label` 的标注样衣创建语料（不混入六步流程商品）；语料 = 20–300 字原文 + 实体（起始/结束偏移）+ 关系；关系类型来自 ontology 的 `training_only` 层；支持无关系负例（需至少 1 个实体且备注必填）。
- **教师生成**：已复核标注可由 labeler/admin 选 3 种风格生成草稿：短标题 `listing_short`、详情长描述 `detail_long`、口语评价 `buyer_colloquial`；来源记为「教师合成 `teacher_synthetic`」，不是真实手写，仍需人工核对、提交、复核；已有风格可强制重新生成（保留样本 id，重置草稿）。
- **语料状态**：`draft` → `submitted` → `reviewed` / `rejected`；只有 `reviewed` 才能导出训练包；复核员可见 submitted/reviewed，看不到草稿与驳回。
- **训练包导出**：管理员在 `/kg-data` 下载 ZIP，按商品 `product_id` 稳定切分 train/dev/test，test 冻结并存为独立文件，只导出 `reviewed` 样本。
- **批量列表与分页**：样衣任务、标注、语料三页均为可批量选择的列表（表头、复选框、全选当前页、已选计数、批量删除二次确认、失败明细）；样衣/标注仅管理员可批量删除，语料管理员可删任意可见项、标注员仅可删自己的草稿/已驳回；列表默认每页 20，可切换 10/20/50；移动端表格横向滚动，页面不横向溢出。

### 6. 评测与离线模型

- `/eval`：评测看板（识别准确率、JSON 合法率、RAG Hit@4、合规混淆矩阵、模型对比、失败案例）；面向内部角色，普通用户导航不展示入口。
- `/eval/kg-annotation`：KG 标注语料的静态教学可视化。
- `/lab/kg-model`：离线中文 BERT 实体识别 + 关系分类模型卡、数据切分、dev/test 指标、样例与错误分析。**仅离线实验，不接生产六步与在线 API**；数据为 150 条小样本（train 100 / dev 20 / test 30，其中 real 0 / augmented 4 / synthetic 146），test 冻结，不代表生产准确率。

## 技术栈

- **前端**：Next.js 16.5（App Router）、React 19、TypeScript 5、Tailwind CSS 4、pnpm 12；客户端页面直接调用后端 API，standalone 输出用于容器部署。
- **后端**：FastAPI、SQLAlchemy 2、Pydantic、PostgreSQL 16 + pgvector、Redis 7、JWT 鉴权、Pillow。
- **AI 与外部能力**：
  - 视觉识别：DashScope Qwen VL（`VISION_MODE=mock|qwen`，mock 为离线演示）；
  - 文案/合规/教师语料：DeepSeek（`CONTENT_MODE=auto`，不可用时按配置回退模板/规则）；
  - 图像生成/编辑：阿里云百炼 wan2.7-image（需要 `DASHSCOPE_API_KEY`，失败给出中文错误）；
  - 离线 KG 抽取：`bert-base-chinese` 微调权重（本地实验资产，不在线加载）。
- **部署**：Docker Compose（生产含 db/redis/api/web/nginx）、Nginx 反向代理、uv、pnpm。

## 目录结构

```text
apps/
  api/                         FastAPI 后端（Python 3.12 + uv）
    app/                       路由、鉴权、模型、业务服务与内置数据
      data/platform_rules/     TikTok 平台参考规则 JSON（单一来源）
      data/kg/                 ontology.json（KG 标注类型与约束）
    migrations/                SQL 迁移（001–010）
    scripts/                   初始化、评测、KG 语料/模型实验脚本
    tests/                     pytest 测试（独立测试库）
  web/                         Next.js 前端（App Router + Tailwind 4 + pnpm）
    src/app/                   页面路由（六步、标注、语料、评测、管理等）
    src/components/            通用组件与 product-steps 六步组件
    src/lib/                   API 客户端、类型、工具与静态模型数据
    scripts/                   数据导出/构建校验脚本
    public/                    静态资源（含标注教学页、模型页辅助资源）
docs/                          当前 8 份交付文档与 assets 截图素材
deploy/                        生产 Dockerfile、Compose 与部署辅助文件
docker-compose.yml             本地 PostgreSQL(pgvector) + Redis
docker-compose.prod.yml        生产容器编排（db/redis/api/web/nginx）
```

更细的后端模块地图见 [apps/api/README.md](apps/api/README.md)，前端启动与目录见 [apps/web/README.md](apps/web/README.md)。

## 快速启动（本地）

### 1. 准备

- Node 22 + pnpm 12
- Python 3.12 + uv
- Docker（或可用的本地 PostgreSQL + pgvector、Redis）

### 2. 启动依赖与后端

```bash
cp .env.example .env
docker compose up -d

cd apps/api
uv sync
uv run python -m scripts.init_db
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- API 文档：`http://127.0.0.1:8000/docs`
- 健康检查：`/api/v1/health`；就绪检查：`/api/v1/readyz`
- 管理员账号由 `.env` 的 `ADMIN_USERNAME` / `ADMIN_PASSWORD` / `ADMIN_DISPLAY_NAME` 在首次初始化时创建；`.env.example` 的密码仅用于本地，生产必须替换。
- 已存在的旧数据库升级需按变更执行 `apps/api/migrations/00X_*.sql`；`scripts.init_db` 只做建表与幂等补列，不替代迁移管理。
- 模型密钥与模式都在 `.env` / `apps/api/app/config.py`；未配置 AI Key 时使用 mock/模板兜底，并在界面给出降级说明或中文错误。

### 3. 启动前端

```bash
cd apps/web
pnpm install
pnpm dev
```

打开 `http://127.0.0.1:3000`。本地开发默认同源代理到 API；也可用 `NEXT_PUBLIC_API_BASE` 指定 API 地址（生产构建置空，由 Nginx 同源转发）。

### 4. 常用验证命令

```bash
# 后端
cd apps/api
uv run pytest -q
uv run ruff check --select F,E9,I app scripts tests

# 前端
cd apps/web
pnpm exec tsc --noEmit
pnpm lint
pnpm build
```

后端 pytest 需要可用的 PostgreSQL；测试库名以 `_test` 结尾，默认独立创建/重建，可用 `TEST_DATABASE_URL` 覆盖。AI 密钥缺失时，相关测试会按项目约定回退 mock/跳过，请以实际输出为准。当前全量测试与构建记录以仓库最新执行结果为准。

## 生产地址与部署

- **生产地址**：`http://117.72.106.67`（80 端口）；备用端口 `http://117.72.106.67:8088`。
- **部署目录**：`/opt/bugu`，生产容器项目 `bugu-prod`；Nginx 对外 80/8088，`/api` 转发 API，`/media` 提供上传文件访问。
- **生产编排**：根目录 [docker-compose.prod.yml](docker-compose.prod.yml) + `deploy/Dockerfile.{api,web,nginx}`；生产环境变量在服务器 `/opt/bugu/.env` 注入，不入库。
- **本地编排**：[docker-compose.yml](docker-compose.yml) 只启动 PostgreSQL(pgvector) 与 Redis，API/Web 在宿主机运行。
- 发布、备份、回滚步骤与当前线上版本以 [部署手册](docs/部署手册.md) 与服务器 `/opt/bugu/RELEASE` 为准；文档重建后的同步发布需按该手册执行，不在本文中假定已上线。

## 文档索引

当前交付文档统一放在 `docs/`，共 8 份：

| 文档 | 内容 | 适合谁 |
|---|---|---|
| [用户操作手册](docs/用户操作手册.md) | 四类角色的界面操作步骤、六步流程、标注/语料、批量操作与 FAQ | 学生、教师、演示者 |
| [需求规格与需求跟踪矩阵](docs/需求规格与需求跟踪矩阵.md) | 功能/非功能需求、验收项与实现追踪 | 教师、评审、开发者 |
| [概要设计与关键详细设计](docs/概要设计与关键详细设计.md) | 系统模块、数据流、关键算法与合规/语料设计 | 开发者、答辩讲解 |
| [接口API文档](docs/接口API文档.md) | 前后端接口、鉴权、错误码与契约 | 前端/后端开发、联调 |
| [数据库设计说明与数据字典](docs/数据库设计说明与数据字典.md) | 表、字段、索引、迁移与数据关系 | 后端、运维、数据维护 |
| [部署手册](docs/部署手册.md) | 环境准备、生产发布、回滚、备份与健康检查 | 运维、部署者 |
| [系统配置与账号权限清单](docs/系统配置与账号权限清单.md) | 环境变量、密钥说明、角色权限矩阵、默认账号注意项 | 部署者、教师 |
| [系统架构与部署图](docs/系统架构与部署图.md) | 系统架构、部署拓扑与模块关系图 | 评审、讲解者 |

开发与代码阅读的补充入口：[apps/api/README.md](apps/api/README.md)、[apps/web/README.md](apps/web/README.md)。

## 诚实边界与注意事项

- **AI 结果均为辅助草稿**：识别、文案、合规预检、教师合成语料都可能出错，必须由人工核对、复核与最终确认；系统不替平台审核，也不保证上架通过。
- **合规 2.0 的出口条件是通用 8 条 `high` 清零**，不是“总分 100”或“所有 warn 清零”；`warn` 不阻断，但导出前必须在弹窗逐项确认已知晓，提醒随导出素材带出。平台参考（如 TikTok 27 条参考规则）只展示、不参与闸门，以平台最新规则与人工审核为准。
- **2D 合成限制 / AI 图像边界**：历史 2D 保真合成已移除；当前 AI 模特与裤装 AI 多图编辑都是实验性辅图，角度是近似值、商品结构会重绘，高腰/侧拼等复杂版型无法保证保真，不能替换真实主图，必须人工挑选与复核。
- **离线 KG 模型边界**：`/lab/kg-model` 是离线实验页，不接生产流程；训练数据仅 150 条且以模板合成句为主（test 30 条冻结），页面指标不代表生产准确率。
- **评测页数据**：`/eval` 使用示例识别集、25 条人工校准合规集与真实检索查询；属于演示/校准口径，不是线上生产统计，正式评测需用真实标注集重跑。
- **教师合成语料**：来源标注 `teacher_synthetic`，不冒充真实手写；生成后仍须人工提交、复核，导出训练包只接受已复核样本。
- **安全与环境**：不要提交 `.env`、API Key、JWT 或管理员密码；生产环境变量只放服务器 `/opt/bugu/.env`；上传文件与本地备份不纳入 Git。
- **文档入口**：本文与 `docs/` 下 8 份文档为当前唯一交付入口；旧过程文档与旧截图路径已移除，不应再从历史记录复制路径或链接。
