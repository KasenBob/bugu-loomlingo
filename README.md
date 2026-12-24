# 布谷织译 LoomLingo · 普宁内衣出海工作台

把普宁内衣工厂的样衣图片与工艺参数，翻译成海外消费者看得懂、发得出去的商品页，并把标注员、复核员的日常工作沉淀成可训练的中文语料。

> 世校赛「三自主」赛道项目 · 当前版本为持续迭代中的工作台（不再是早期 MVP 演示稿）。

## 目录

- [一、系统能做什么](#一系统能做什么)
- [二、角色与权限](#二角色与权限)
- [三、六步内容流程](#三六步内容流程)
- [四、三品类与标注/语料](#四三品类与标注语料)
- [五、页面入口](#五页面入口)
- [六、目录结构](#六目录结构)
- [七、本地启动](#七本地启动)
- [八、验证与测试](#八验证与测试)
- [九、部署与服务器状态](#九部署与服务器状态)
- [十、文档导航](#十文档导航)
- [十一、当前边界与注意事项](#十一当前边界与注意事项)

## 一、系统能做什么

- **三品类样衣**：文胸（`bra`）、女裤（`women_panty`）、男裤（`men_panty`），同一套六步流程。识别结果按品类显示 8 个属性，并附带 3 个选填结构化字段（材质成分、洗护说明、尺码范围）。
- **六步内容生产**：上传样衣图 → 确认属性 → 生成多平台/多语言文案 → 合规检查 → 文案确认 → 套图与导出。
- **合规 2.0**：通用合规 8 条（`COMPOSITION`、`SIZE_CHART`、`ORIGIN`、`IMAGE`、`CLAIM_EFFICACY`、`ABSOLUTE`、`PROMO`、`IP`）。**`high` 阻断下一步/导出，`warn` 只提示并随导出带上 warnings**；TikTok 的 27 条平台规则仅作为**参考**展示，人工确认/撤销不影响通用导出闸门。
- **多平台文案**：TikTok / Shopee / Lazada；英文、印尼语、泰语 + 中文原稿。支持单条生成与固定 12 条批量生成；DeepSeek 不可用时回退模板，不中断流程。
- **套图与导出**：5 张标准套图（主图/卖点/材质/尺码/场景）、AI 全躯干模特图（3 个角度）、实验性多图编辑、长图、素材包 ZIP 与导出 manifest。单款最多 20 张图；详情页长图由后端 Pillow 渲染。
- **标注与复核**：标注员上传标注样衣，填写 8 个必填属性 + 3 个选填字段；复核员逐条复核，支持驳回重提；只有复核通过的标注才能用于语料生成与 JSONL 导出。
- **语料 / 知识图谱**：针对复核通过的标注做「原文 + 实体 + 关系」标注，支持教师模型起草（3 种风格）、人工修改、复核、训练集打包导出（train/dev/test 按样衣稳定切分）。
- **列表与批量操作**：样衣/标注/语料列表均支持状态筛选、分页与批量删除（按角色权限）；分页参数 `limit` 默认 200、上限 500，前端列表每页大小可调。
- **评测与离线模型**：`/eval` 展示评测结果；`/eval/kg-annotation` 是静态教学示意；`/lab/kg-model` 展示离线中文 BERT 抽取模型卡、dev/test 指标、样例与错误分析（离线实验，不是在线推理服务）。
- **管理后台**：`/admin/users` 创建/停用/改密/改角色（仅管理员）。

## 二、角色与权限

| 角色 | 典型职责 | 能看到/能做什么 | 不能做什么 |
|---|---|---|---|
| `user`（普通用户） | 卖家用工作台 | 自己的样衣记录、六步流程、生成、合规、套图与导出 | 看不到标注/语料/用户管理；导航只有「我的记录」 |
| `labeler`（标注员） | 数据标注 | 样衣工作台、标注上传与自己的标注、自己的语料、样衣/评测页；可对已复核的自己的标注生成教师语料 | 不参与复核他人标注；不能管理用户 |
| `reviewer`（复核员） | 质量控制 | 标注复核队列、语料队列、评测查看 | 不进入六步样衣向导；不能上传标注、不能创建/编辑语料、不能改用户；不能复核自己提交的标注 |
| `admin`（管理员） | 指导教师/运维 | 全部页面与流程；用户管理；批量删除、导出训练包、合规/语料管理等管理动作 | —（仍需遵守“不能复核自己提交的标注”等业务约束） |

视图层的导航限制在 `apps/web/src/components/site-header.tsx`；**真正的鉴权与角色判定以后端依赖注入为准**（`apps/api/app/auth.py`、`routes.py`、`kg_text_routes.py`）。复核接口禁止自审；未登录返回 `401`，越权返回 `403`。

## 三、六步内容流程

| 步骤 | 页面标题 | 做什么 | 关键规则 |
|---|---|---|---|
| 1 | 上传图片 | 上传样衣图、选择品类、创建样衣 | 一张图只做一个品类；单张 ≤10MB，可多选；单款最多 20 张 |
| 2 | 确认属性 | 识别/手工填写 8 属性与尺码表 | 8 项必填；不确定可选择「其他」并写备注；确认后属性锁定，修改会重开后续步骤 |
| 3 | 生成内容 | 生成平台/语言文案 | 单条或 12 条批量（3 平台 × 3 外语 + 3 中文原稿）；生成结果进入候选列表，默认选为 `active_generation` 的新记录 |
| 4 | 合规检查 | 通用 8 条 + TikTok 参考规则 | 通用 `high` 未清零则不能进入确认/导出；`warn` 可带提示继续；TikTok 仅参考 |
| 5 | 文案确认 | 确认当前文案版本 | 内容被编辑会失效已有确认；确认时服务端校验内容/合规快照与哈希 |
| 6 | 套图与导出 | 套图/模特图/长图/导出 | 通用合规 `high` 阻断导出；导出 ZIP 含 listing、属性、尺码、合规报告、套图、长图与 manifest |

- 六步的页面路由统一收敛在 `/products/[id]`；`/products/[id]/compliance|detail|gallery|platform-ref|studio` 为兼容旧地址或二级入口，会重定向到对应步骤。
- 生成模板、识别、合规、语料教师生成的降级链路与超时设置均在 `.env` / `apps/api/app/config.py`；AI 失败时页面给出明确报错或模板回退，不伪造成功。
- 上传、识别、生成、标注、语料相关的状态字段与流程守卫见 `apps/api/app/routes.py`（`require_generation_ready`、`_ensure_generation_compliance`、`_invalidate_generation_content` 等）。

## 四、三品类与标注/语料

### 4.1 三品类与标注字段

| 品类 | 8 个必填属性 | 选填结构化字段 |
|---|---|---|
| 文胸 `bra` | 品类、杯型、肩带、花边、面料、工艺、风格、卖点（多选） | 材质成分、洗护说明、尺码范围 |
| 女裤 `women_panty` | 品类、腰型、版型、面料、工艺、风格、内档、卖点（多选） | 同上 |
| 男裤 `men_panty` | 品类、腰型、版型、面料、工艺、风格、囊袋/内档、卖点（多选） | 同上 |

- 下拉选项与勾选值由 `GET /api/v1/annotations/fields?garment_type=...` 下发，前端和后端一起校验；完整词条见[学生标注与语料简明教程](docs/标注规范/学生标注与语料简明教程.md)。
- 标注状态：`draft` → `submitted` → `reviewed`，或 `rejected` 后回 `draft` 重提。复核权限为 `reviewer` / `admin`，且不能复核自己提交的标注。
- 标注样衣 `dataset_type=annotation`，与六步流程的样衣分开统计；标注员能看到未标注任务 + 自己名下任务，复核员只看到 `submitted` / `reviewed`，管理员可见全部。
- 标注 JSONL 导出只包含已复核样本。

### 4.2 语料与知识图谱

- 语料来源是「来自 `/label` 标注任务的标注样衣」（`dataset_type=annotation`），不是六步流程里的商品；且要求该标注已复核（教师生成入口也要求已复核）。
- 语料 = 一段 20–300 字的商品描述 + 在原文中圈出的实体 + 关系。实体类型与关系来自 `docs/知识图谱/ontology.json` 的 `training_only` 层（当前 10 类实体、9 类关系）。
- 状态：`draft` → `submitted` → `reviewed` / `rejected`。复核通过才能进入训练包导出；`reviewer` 只能看已提交/已复核语料，不能编辑。
- 教师合成：对一条已复核标注可选生成 3 种风格草稿（短标题 `listing_short`、详情长描述 `detail_long`、口语评价 `buyer_colloquial`），生成的是草稿，仍需人工修改、提交、复核。
- 导出训练包按样衣 `product_id` 稳定切分 train/dev/test；只导出 reviewed 样本；管理员可下载 ZIP。删除已复核语料也仅管理员可操作并保留审计。
- 相关代码：`apps/api/app/kg_text_routes.py`、`apps/api/app/services/kg_text.py`、`apps/api/app/services/kg_teacher.py`；前端 `/kg-data`、`/kg-data/[id]`。
- 离线抽取模型实验材料在 `docs/知识图谱/model/`，对应页面 `/lab/kg-model`；页面数据来自 `apps/web/src/lib/kg-model-data.json`，不会在线上调用本地模型。

## 五、页面入口

| 路径 | 页面 | 适用角色 |
|---|---|---|
| `/` | 工作台（按角色展示不同入口与统计） | admin / labeler；reviewer 进入复核员工作台 |
| `/products`、`/products/[id]` | 样衣任务列表 / 六步向导 | admin / labeler / user |
| `/my`、`/my/[id]` | 我的记录（普通用户） | user（其他角色也可访问自己的记录） |
| `/label/upload` | 上传标注样衣（选品类） | admin / labeler |
| `/label` | 标注队列 / 复核队列（按角色切换） | admin / labeler / reviewer |
| `/label/[id]` | 8 属性标注或复核详情 | admin / labeler / reviewer（按权限） |
| `/kg-data`、`/kg-data/[id]` | 知识图谱训练语料列表 / 实体关系标注与复核 | admin / labeler / reviewer（按权限） |
| `/eval`、`/eval/kg-annotation` | 评测结果 / 标注语料教学示意 | 已登录用户（普通用户导航不展示） |
| `/lab/kg-model` | 离线 KG 抽取模型实验页 | 已登录用户（离线展示） |
| `/admin/users` | 用户管理 | admin |
| `/login`、`/register` | 登录 / 普通用户注册 | 未登录 |

## 六、目录结构

```text
apps/
  api/                         FastAPI 后端（Python 3.12 + uv）
    app/                       路由、鉴权、模型、服务层（见 apps/api/README.md）
    migrations/                SQL 迁移 001–010
    scripts/                   初始化、评测、KG 数据构建与模型实验脚本
    tests/                     pytest 测试（需要 PostgreSQL）
  web/                         Next.js 16 前端（App Router + Tailwind 4 + pnpm）
    src/app/                   页面路由
    src/components/            组件（含 product-steps 六步组件）
    src/lib/                   API 客户端、类型、数据与辅助
    scripts/                   数据构建/校验脚本
docs/                          当前文档入口：[docs/README.md](docs/README.md)
  README.md                    文档索引
  系统功能设计.md              当前产品、权限、数据模型、API 与边界
  代码阅读指南.md              按“数据模型 → 路由 → 服务 → 前端”阅读代码
  代码注释-*.md                教学型中文注释（前端/后端核心/AI 服务/脚本与测试）
  清理-*.md                    2026-12-24 文档与死代码清理记录/验收材料
  交付文档/                    比赛与验收材料、业务逻辑、AI 模块、截图与证据（保留）
  标注规范/                    学生标注与语料教程（V2.0 为当前版，V1.0 保留历史）
  生产部署/                    发布、回滚、验收与部署证据（当前生产以最新记录为准）
  平台规则/                    TikTok Shop 规则表与参考规则文档（JSON 被代码引用）
  知识图谱/                    ontology、模型卡、数据卡、语料构造与验收文档
  系统设计/                    系统功能架构图（HTML/PNG/SVG）
  全量逻辑审计/                一轮全量逻辑审计报告（历史快照）
  路演/                        路演材料
  evidence/                    本地验证证据（默认不提交，保留用于复核）
archive/                       历史归档（旧原型、旧资料、旧部署、81 篇过程稿）
assets/test_picture/           测试样衣图（本地素材，默认不提交）
backups/                       本地备份（默认不提交）
models/kg-extractor/           离线模型实验资产（默认不提交）
deploy/                        容器化与旧发布脚本（见 deploy/README.md）
docker-compose.yml             本地 PostgreSQL(pgvector) + Redis
docker-compose.prod.yml        生产容器编排（db/redis/api/web/nginx）
archive/文档-过程稿/           2026-12-24 归档的 81 篇历史过程文档（不进入当前入口）
```

> `archive/文档-过程稿/` 是历史过程记录，不再维护、不作为交付入口；需要回溯时再查。旧文档里的相对路径按归档位置理解，不要按原路径引用。

## 七、本地启动

### 1. 环境

- Node 22 + pnpm 12
- Python 3.12 + uv
- Docker（OrbStack / Docker Desktop）
- PostgreSQL + pgvector（本地 compose 已包含）

### 2. 启动依赖与后端

```bash
cp .env.example .env
docker compose up -d

cd apps/api
uv sync
uv run python -m scripts.init_db
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- API 文档：http://127.0.0.1:8000/docs
- 健康检查：http://127.0.0.1:8000/api/v1/health
- 就绪检查：http://127.0.0.1:8000/api/v1/readyz
- 本地 Postgres：`127.0.0.1:5432`，库 `bugu`，用户 `bugu`（默认密码见 `.env.example`）；Redis：`127.0.0.1:6379`。

`scripts.init_db` 会建扩展/表并确保管理员账号存在；**已存在的旧库需要按变更执行 `apps/api/migrations/00X_*.sql`**（`init_db` 只补幂等 DDL，不等同于完整迁移管理）。当前迁移列表见 `apps/api/migrations/`。

### 3. 启动前端

```bash
cd apps/web
pnpm install
pnpm dev
```

打开 http://127.0.0.1:3000 。首次启动管理员账号由 `.env` 的 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 创建（`.env.example` 的默认值仅用于本地，生产必须替换）。管理员登录后可在 `/admin/users` 创建标注员、复核员和普通用户。

### 4. 模型与降级

- 识别：`VISION_MODE=qwen` 调 DashScope 视觉模型；`mock` 为离线演示模式。失败会明确报错或按配置回退。
- 文案：`CONTENT_MODE=auto` 优先 DeepSeek，超时/缺 Key 回退模板。
- 合规：`apps/api/app/services/compliance_llm.py`（LLM 8 条 + 本地规则兜底）与 `apps/api/app/services/compliance.py`（规则兜底）。
- TikTok 平台规则参考依赖 `docs/平台规则/tiktok.rules.json` 与 `apps/api/app/services/platform_rules.py`。
- 离线 KG 模型实验资产在 `models/kg-extractor/`（默认不提交）；页面 `/lab/kg-model` 使用静态数据，不依赖本地模型在线运行。

## 八、验证与测试

```bash
# 后端（需要可用的 PostgreSQL；测试库名必须以 _test 结尾，默认自动创建/重建）
cd apps/api
uv run pytest -q
uv run ruff check --select F,E9,I app scripts tests

# 前端
cd apps/web
pnpm exec tsc --noEmit
pnpm lint
pnpm build
```

- 后端测试默认连接独立测试库（本地一般是 `bugu_test`）；可用 `TEST_DATABASE_URL` 覆盖。测试库不可达时，需要数据库的用例会跳过或失败，不能当作通过。
- 最近一次本地全量记录（2026-12-24，t170 清理）：`322 passed, 2 warnings`；后端 ruff（F/E9/I）`All checks passed!`；前端 `tsc` / `lint`（0 errors、4 个既有 `<img>` warning）/ `build` 通过。数字以实际运行为准。
- 评测页数据来自 `apps/api/app/eval/results.json`（生成脚本 `apps/api/scripts/build_eval.py`）；其中包含合成样例，不是生产准确率承诺。页面与数据口径见 `docs/交付文档/AI模块说明与实测记录.md`。
- 更多测试/证据说明：`apps/api/README.md`、[清理-验收-材料](docs/清理-验收-材料.md)。

## 九、部署与服务器状态

- 生产服务器：`117.72.106.67`，仓库部署目录 `/opt/bugu`（容器项目 `bugu-prod`）。
- 当前容器编排：根目录 [`docker-compose.prod.yml`](docker-compose.prod.yml) + `deploy/Dockerfile.{api,web,nginx}`（`db` / `redis` / `api` / `web` / `nginx`；Nginx 对外 80/8088，`/api` 转发 API，`/media` 指向持久化上传目录）。
- 本地编排 [`docker-compose.yml`](docker-compose.yml) 只起 PostgreSQL(pgvector) + Redis，API/Web 在宿主机运行。
- **发布、备份与回滚以 `docs/生产部署/` 下的最新部署记录为准**；最近记录的线上版本是 `06cc5ec`（2026-12-24，清理与文档同步，见[部署记录](docs/生产部署/清理与文档同步部署.md)）。
- 2026-12-24 的代码/文档清理与入口文档重写已提交并同步部署到生产（t174，RELEASE=`06cc5ec / 2026-12-24 14:20 CST / cleanup-docs-sync`）；旧版本 `bc4d3af` 的部署记录保留用于回滚追溯。
- 旧的 `deploy/release.sh` / `deploy/pull-release.sh` / `deploy/docker-compose.yml` / systemd 单元是历史发布方式，保留作参考，不是当前生产主流程；详见 [`deploy/README.md`](deploy/README.md)。

## 十、文档导航

完整索引见 **[docs/README.md](docs/README.md)**（含保留文档、子目录与归档说明）。最常用的入口：

| 想看什么 | 从这里开始 |
|---|---|
| 系统当前功能、权限、数据模型、API | [docs/系统功能设计.md](docs/系统功能设计.md) |
| 按顺序读代码 | [docs/代码阅读指南.md](docs/代码阅读指南.md) |
| 后端/前端/AI/脚本注释 | [代码注释-后端核心](docs/代码注释-后端核心.md)、[前端](docs/代码注释-前端.md)、[AI 服务](docs/代码注释-AI服务.md)、[脚本与测试](docs/代码注释-脚本测试.md) |
| 学生标注与语料教程 | [学生标注与语料简明教程](docs/标注规范/学生标注与语料简明教程.md)（V2.0；可下载 [DOCX](docs/标注规范/布谷织译_学生标注与语料简明教程_V2.0.docx) / [PDF](docs/标注规范/布谷织译_学生标注与语料简明教程_V2.0.pdf)） |
| 合规 2.0 设计与修复 | [合规2.0-后端](docs/合规2.0-后端.md)、[合规2.0-前端](docs/合规2.0-前端.md)、[导出一致性修复](docs/合规2.0-导出一致性修复.md)、[验收报告](docs/合规2.0-验收报告.md) |
| 知识图谱与语料 | [ontology](docs/知识图谱/ontology.md)、[语料构造-后端](docs/知识图谱/语料构造-后端.md)、[模型卡](docs/知识图谱/model/模型卡.md)、[模型实验页](docs/知识图谱/model/模型实验页.md) |
| TikTok 规则参考 | [TikTok Shop 规则表](docs/平台规则/TikTok-Shop-规则表.md)、[tiktok.rules.json](docs/平台规则/tiktok.rules.json) |
| 学生/演示验收记录 | [业务逻辑梳理](docs/交付文档/系统业务逻辑梳理.md)、[六项修复 E2E](docs/交付文档/六项修复E2E报告.md)、[演示验收](docs/交付文档/演示验收报告.md) |
| 本次清理 | [清理-审计](docs/清理-审计.md)、[清理-文档结果](docs/清理-文档结果.md)、[清理-验收材料](docs/清理-验收-材料.md)、[清理-验收报告](docs/清理-验收报告.md) |
| 代码接口说明 | [apps/api/README.md](apps/api/README.md)、[deploy/README.md](deploy/README.md) |

## 十一、当前边界与注意事项

- **AI 结果是辅助草稿**：识别、文案、合规、教师语料都可能出错；复核员和指导教师需按业务流程人工核对。TikTok 规则仅是参考，不替代平台最新条款与法律意见。
- **合规 2.0 的出口条件是通用规则的 `high` 清零**，不是“总分 100”或“所有 warn 清零”；`warn` 会进入导出提醒但不阻断。
- **2D 合成 / 多图编辑等实验能力**不保证复杂版型效果；正文、图片与导出仍以人工验收为准。
- **评测数据含合成样例**，不能当作生产准确率；`/eval` 是静态展示，`/lab/kg-model` 是离线模型实验页。
- **本地/生产环境差异**：生产环境变量通过 `/opt/bugu/.env` 注入容器；不要提交 `.env`、管理员密码、API Key 或 token。上传文件不纳入 Git。
- **当前已知的文档清理状态**：过程稿已归档到 `archive/文档-过程稿/`，当前入口以本 README 与 `docs/README.md` 为准；清理中未删除证据、教程、部署回滚资料；t173 只读验收已通过（有限制：322 passed、247 条链接 0 断链 `/eval` 390px 存在既有布局溢出），t174 已完成提交、push 与生产同步/部署（RELEASE `06cc5ec`）。
