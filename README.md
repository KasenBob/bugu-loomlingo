# 布谷织译 · 普宁内衣出海工作台

把普宁内衣工厂的工艺参数，翻译成海外消费者听得懂的商品页。

> 世校赛「三自主」赛道项目 · MVP v0.1

## 目录

```text
apps/           代码（web 前端 / api 后端）
deploy/         部署脚本、Nginx/systemd/compose 配置、部署手册
docs/           文档、报告、验收证据、截图
assets/         素材（test_picture 测试样衣图）
archive/        旧版原型、旧方案、旧部署包
docker-compose.yml  本地 Postgres(pgvector) + Redis
```

## 本地启动

### 1. 环境

- Node 22 + pnpm
- Python 3.12 + uv
- Docker（OrbStack / Docker Desktop）

### 2. 启动数据库

```bash
cp .env.example .env
docker compose up -d
```

Postgres: `127.0.0.1:5432`，库 `bugu`，用户 `bugu`，密码 `bugu_dev`。  
Redis: `127.0.0.1:6379`。

### 3. 启动后端

```bash
cd apps/api
uv sync
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

- API 文档：http://127.0.0.1:8000/docs
- 健康检查：http://127.0.0.1:8000/api/v1/health

### 4. 启动前端

```bash
cd apps/web
pnpm install
pnpm dev
```

打开 http://localhost:3000

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/uploads` | 上传图片，返回 `/media/...` |
| POST | `/api/v1/products` | 创建样衣任务 |
| GET | `/api/v1/products` | 最近 50 条任务 |
| GET | `/api/v1/products/{id}` | 任务详情 |
| GET | `/api/v1/products/{id}/workflow` | 六步流程状态：当前步、锁定步、阻塞原因、最新 generation/合规分/图片数 |
| DELETE | `/api/v1/products/{id}` | 删除样衣、标注、生成记录与图片（仅 admin） |
| POST | `/api/v1/products/{id}/recognize` | 识别 8 属性（`VISION_MODE=qwen` 失败返回 502；`mock` 为显式演示模式） |
| POST | `/api/v1/products/{id}/generate` | 生成 listing：平台/语言/三版；非中文时同步刷新中文原版（DeepSeek 优先，失败回退模板） |
| GET | `/api/v1/products/{id}/generations` | 最近 20 次生成记录 |
| POST | `/api/v1/generations/{id}/compliance` | 8 类合规检查：LLM 语义判定 + 规则兜底，返回分数/风险/修正建议 |
| PATCH | `/api/v1/generations/{id}/content` | 保存合规修正后的 listing 内容 |
| GET | `/api/v1/generations/{id}/detail-page.png` | 生成图文详情页长图（1200px 宽，含卖点/材质/尺码/洗护） |
| GET | `/api/v1/products/{id}/images` | 列出套图（不含主图） |
| POST | `/api/v1/products/{id}/images` | 上传套图（单张 multipart，最多 20 张） |
| POST | `/api/v1/products/{id}/image-set/generate` | 按最新合规文案生成 5 张标准套图（主图/卖点/材质/尺码/场景），不生成 AI 背景 |
| DELETE | `/api/v1/products/{id}/images/{image_id}` | 删除套图 |
| GET | `/api/v1/products/{id}/images/export` | 导出套图 ZIP（主图 + 套图 + `images/long-image.png` + manifest） |
| POST | `/api/v1/generations/{id}/export` | 导出 ZIP：listing、尺码表、合规报告、属性、主图/场景图/`images/long-image.png`/套图；可传修正后的 content |
| GET | `/api/v1/eval/summary` | 评测汇总：识别/RAG/合规/成本/延迟/模型对比 |
| GET | `/api/v1/knowledge/search?q=...` | pgvector 知识库检索，返回来源与相似度 |
| GET | `/api/v1/annotations/queue?status=pending` | 标注队列：样衣 + 标注进度 |
| PUT | `/api/v1/annotations/{product_id}` | 保存标注草稿 |
| POST | `/api/v1/annotations/{product_id}/submit` | 提交标注（8 项必填） |
| POST | `/api/v1/annotations/{product_id}/review` | 复核通过/驳回（仅 reviewer/admin，禁止自审） |
| GET | `/api/v1/annotations/export` | 导出 JSONL（仅已复核） |
| POST | `/api/v1/auth/register` | 普通用户自助注册，返回 token 并写 cookie |
| POST | `/api/v1/auth/login` | 登录，返回 token 并写 HttpOnly cookie |
| POST | `/api/v1/auth/logout` | 退出 |
| GET | `/api/v1/auth/me` | 当前用户 |
| GET | `/api/v1/users` | 用户列表（仅 admin） |
| POST | `/api/v1/users` | 新建账号（仅 admin） |
| PATCH | `/api/v1/users/{id}` | 改密码/角色/启停（仅 admin） |

图片默认存到 `apps/api/data/uploads`，通过 `/media/...` 访问。

### 写接口鉴权

所有会改变业务数据的内容写接口都必须登录，未登录返回 `401 {"detail":"请先登录"}`；角色不允许返回 `403 {"detail":"没有权限执行此操作"}`。

| 操作 | 允许角色 |
|---|---|
| 上传、商品创建、图片增删/排序、识别/确认、属性/尺码 | `admin`、`labeler`、`user`（普通用户仅限自己样衣） |
| 生成/批量生成、内容编辑/确认/合规/套图/导出、active-generation | `admin`、`labeler`、`user`（普通用户仅限自己样衣） |
| 标注保存/提交/复核、标注导出 | `labeler`、`reviewer`、`admin`（普通用户 403） |
| 删除商品 | 仅 `admin` |
| 标注保存/提交/复核 | 沿用标注接口原有角色规则（复核仅 `reviewer`/`admin`） |

登录使用 `POST /api/v1/auth/login`，返回 token 并写 HttpOnly cookie；脚本/外部客户端可传 `Authorization: Bearer <token>`。读接口（商品、workflow、图片、长图、套图 ZIP、评测、知识库检索等）保持公开，demo 展示不受影响。

例外：`POST /api/v1/translate`、`POST /api/v1/translate/batch` 和 `POST /api/v1/generations/{id}/compliance/{rule_id}` 不落库，保持公开。前端内容写请求需携带登录态；此前未登录即可调用写接口的行为不再兼容。

## 样衣流程门禁

上传样衣是严格顺序向导：上一步完成并保存后，才能进入下一步。状态全部从现有 `products`、`generations`、`product_images` 派生，不新增表，旧库无需迁移。

| 步骤 | 完成条件 | 未完成时 |
|---|---|---|
| 1 上传并识别 | 产品已识别，或已有 8 属性 `items` | 锁定后续步骤 |
| 2 确认属性 | 状态为 `confirmed`/`annotated` 且 8 属性齐全 | `POST /products/{id}/generate` 返回 409 中文原因 |
| 3 生成内容 | 至少一条 generation | 合规模块无文案可查 |
| 4 合规检查 | 通用 8 条无 high（warn 仅警告，导出前需逐项确认）；平台规则只作参考 | 存在 high 时套图生成、完整导出返回 409 中文原因 |
| 5 套图与导出 | 已生成套图或上传图片 | 导出入口保持锁定 |

- `GET /api/v1/products/{id}/workflow` 返回 `current_step`、每步 `completed/locked/blocking_reason`、`latest_generation_id`、`generation_count`、`compliance_score`、`images_count`。
- 越级写操作统一返回 `409`，`detail` 为可读中文；套图/导出沿用前端已读取的 `{message, score, counts}` 结构。
- 模板文案的 `compliance_score` 只是生成预估（stable 96），不代表合规通过；必须调用合规检查，确认通用 8 条无 high（warn 需在导出前逐项确认）才能继续。平台规则（TikTok/Shopee/Lazada）在合规参考页展示，不参与导出闸门，页面与导出以“合规预检 + 人工复核”为口径。
- 前端产品详情页按 `workflow` 锁定二级 tab，不再允许任意跳转。

## 模型配置

- 识别：`VISION_MODE=qwen` + `DASHSCOPE_API_KEY` + `QWEN_VL_MODEL`；真实失败返回 502，不清空旧属性、不改商品状态。仅 `VISION_MODE=mock` 显式演示模式返回 mock=true 的演示结果，且默认不可确认（需 `ALLOW_MOCK_CONFIRM=true`）。
  - 按量付费：`qwen3-vl-plus` + `https://dashscope.aliyuncs.com/compatible-mode/v1`。
  - Token Plan（`sk-sp-` Key）：`qwen3.7-plus` + `https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1`；代码会关闭 Qwen3 的 thinking，实测约 7–8 秒。
- 文案：`CONTENT_MODE=deepseek` + `DEEPSEEK_API_KEY` + `DEEPSEEK_MODEL`；默认官方 `https://api.deepseek.com` / `deepseek-chat`。
  若用百炼托管的 DeepSeek，可设 `DEEPSEEK_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1`、`DEEPSEEK_MODEL=deepseek-v4.1-flash`。
  Token Plan 则用 `https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1` + `deepseek-v4.1-flash`。
- 未配置 Key 时自动回退模板，内容里 `mock=true`、`fallback_reason` 写明原因，不静默伪装成真实生成。

## 合规校准

- 校准集：`apps/api/app/eval/compliance_cases.json`（25 条人工标注文案片段，13 违规 / 12 正常，非平台官方判定）。
- 规则：`apps/api/app/services/compliance_llm.py`，`RULES_VERSION=0.3.0-llm`；LLM 按 8 类规则做语义判定，允许同义/翻译/不同句式；`compliance.py` 作为无 Key/超时时的规则兜底，并对医疗功效、绝对化用语做硬拦截。
- 评分：`score = 100 - 6*warn - 15*high`；LLM 失败时自动回退规则版，不阻断主流程。
- 重跑：`cd apps/api && uv run python -m scripts.eval_compliance`，输出 `app/eval/compliance_results.json`，评测页自动读取。
- 当前结果：召回 92.3%、精确率 100%、精确匹配 96.0%；已知缺口 `slimming` 未覆盖，下一版补。
- 校准集是人工样本，不代替平台后台审核；答辩时说明来源与样本量，不把 25 条人工样本说成平台官方结论。

## 当前进度

- [x] Next.js + Tailwind 壳
- [x] FastAPI + Postgres/pgvector 健康检查
- [x] 本地 Docker 开发库
- [x] 上传样衣
- [x] 多模态识别（8 属性，支持 Mock / Qwen-VL，默认 Mock）
- [x] 知识库 RAG（pgvector + 12 条知识块 + 真实检索评测）
- [x] 内嵌标注系统（批量上传、8 属性标注、提交/复核、JSONL 导出）
- [x] 多平台/多语言 listing（TikTok/Shopee/Lazada × EN/ID/TH/中文原版，三版；生成任一外语时同步生成中文原版；DeepSeek 真实生成 + 模板回退）
- [x] 合规检查（通用 8 类规则 v0.3 LLM 语义判定 + 规则兜底、25 条人工校准集、全项可编辑+自动翻译、通用 high 导出闸门 + 平台规则参考页）
- [x] 素材导出（ZIP：listing/尺码表/合规报告/属性/主图/场景图/详情页长图）
- [x] 详情页预览（`/products/[id]/detail`，可下载 PNG）
- [x] 合规后生成 5 张套图（`/products/[id]/gallery`，可插入/删除/导出，含长图）
- [x] 六步顺序向导：workflow 状态派生 + 后端 409 门禁（上传→确认属性→生成→合规→文案确认→套图/导出）
- [x] 评测与看板（100 条示例评测集、8 属性、RAG/合规/成本/延迟）
- [x] 账号/角色：管理员、标注员、复核员、普通用户；登录、注册、建账号、停用、改角色/密码、普通用户样衣记录
- [x] 标注权限：标注员只能改自己的；复核员不能自审；提交/复核状态机
- [x] 管理员删除：标注队列/详情页可删除样衣，连带标注、生成记录与图片文件（二次确认，不可恢复）

## 账号与角色

- 角色：`admin`（管理员）、`labeler`（标注员）、`reviewer`（复核员）、`user`（普通用户）。
- 普通用户开放自助注册（`/register`），注册后可上传样衣，并在自己的样衣上走完整六步流程，生成文案、检查合规、生成套图并导出素材；不能进入标注/复核。
- 管理员在 `/admin/users` 建账号、改角色、停用、重置密码。
- 首次启动自动创建管理员，默认 `admin` / `admin12345`（在 `.env` 用 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 覆盖）。
- **生产必须改默认值**：`APP_ENV=production` 时，若 `AUTH_SECRET_KEY` 仍是开发占位值或 `ADMIN_PASSWORD=admin12345`，后端启动会直接报错（不会带着默认密钥上线）。远程图片默认禁用，只读取本站 `STORAGE_DIR` 下的 `/media/...` 图片；需要放行外部图片时在 `.env` 配 `ALLOWED_IMAGE_HOSTS=host1,host2`。
- 登录页 `/login`；登录后 token 存 localStorage，同时后端写 HttpOnly cookie。
- 权限规则：
  - 标注员：看未标注 + 自己的任务；只能保存/提交自己的标注。
  - 复核员：只看 `submitted` / `reviewed`；通过或驳回，驳回必须写原因；不能复核自己标的样本。
  - 普通用户：只看/上传自己的样衣；可在自己的样衣上生成文案、做合规、生成套图并导出；不能做标注/复核。
  - 管理员：全部可见，可建/停用账号、改角色/密码、删除样衣及其标注/生成记录；仍不能自审。
- 现有数据库升级（老库没有 `users` 表和标注新列）：

```bash
cd /Users/kasenbob/Documents/DSH/Workplace/布谷织译
docker exec bugu-db psql -U bugu -d bugu -c "\
alter table annotations add column if not exists labeler_id varchar(36);\
alter table annotations add column if not exists reviewer_id varchar(36);\
alter table annotations add column if not exists review_note varchar(1000);\
alter table annotations add column if not exists reviewed_at timestamp with time zone;\
create index if not exists ix_annotations_labeler_id on annotations(labeler_id);\
create index if not exists ix_annotations_reviewer_id on annotations(reviewer_id);"
```

`users` 表由后端启动时的 `create_all` 创建；首次启动会建 admin。后端启动时会自动给 `products` 补 `owner_id` 列和索引。

## 接入 Qwen-VL

识别服务已经写好双模式适配，默认 `mock`，填 Key 后切 `qwen` 即可。

1. 打开阿里云百炼 / DashScope，创建 API Key，确认已开通 Qwen-VL 模型。
2. 在根目录 `.env` 填：

```bash
DASHSCOPE_API_KEY=sk-你的Key
VISION_MODE=qwen
QWEN_VL_MODEL=qwen3-vl-plus
# 可选：按账号可用模型调整，先 GET /compatible-mode/v1/models 确认
```

3. 重启后端（`uv run uvicorn ...`），调用识别：

```bash
curl -X POST http://127.0.0.1:8000/api/v1/products/<product_id>/recognize
```

4. 返回里看两个字段：

- `attributes.mock=false`、`attributes.model=qwen3-vl-plus`：调用成功
- `attributes.mock=true`、`attributes.model=mock-v0`：显式 `VISION_MODE=mock` 演示结果，默认不可确认（需 `ALLOW_MOCK_CONFIRM=true`）
- HTTP 502 `识别失败：...`：`VISION_MODE=qwen` 真实调用失败；商品状态和旧属性保持不变

实现细节：

- `apps/api/app/services/recognition.py` 的 `recognize_with_qwen()`。
- 本地 `/media/...` 图会转成 base64，不需要公网图片 URL；上传图会先缩到 1280px、压成 JPEG，控制请求体积。
- 模型输出先解析 JSON，失败重试一次，再失败回退 Mock；页面会显示回退原因。
- 单张图约 1–3 秒；Qwen-VL 按 token 计费，先拿 20 张跑通，不要一次跑 200 张。
- 识别结果仍写入 `products.attributes`，后续内容工厂/合规/导出不变。

## 部署

见 [部署手册](deploy/README.md) 与 `deploy/`。


## 评测与看板

- 页面：`/eval`
- 数据：`apps/api/app/eval/results.json`
- 重新生成：`cd apps/api && uv run python -m scripts.build_eval`
- 当前为 100 条合成示例数据，用于验证评测链路；答辩前替换为学生真实标注集，重跑脚本即可，前端不需要改。


## 知识库 RAG

- 建表/写入种子：`cd apps/api && uv run python -m scripts.seed_knowledge`
- 检索接口：`GET /api/v1/knowledge/search?q=果冻条&limit=4`
- 生成时会先检索 4 条知识块，写入 `content.sources`（含 `score`）与 `content.rag`。
- 当前向量是本地哈希 1536 维（无外部 API），可替换为 bge-m3/Qwen-Embedding，表结构不变。
- 真实检索评测：`uv run python -m scripts.eval_rag`，输出 `apps/api/app/eval/rag_results.json`。


## 内嵌标注系统

- 入口：`/label`，批量上传样衣图后自动生成待标注任务。
- 单张标注：`/label/[productId]`，8 属性选择/多选，支持保存草稿、提交、复核。
- 数据表：`annotations`（labels JSONB、labeler_id/reviewer_id、status、notes、review_note、reviewed_at、时间戳）。
- 导出：`GET /api/v1/annotations/export`，JSONL 每行一个**已复核**样本。
- 权限：已接入账号/角色（见上）；标注员与复核员分离，后端强制不能自审。
- 状态机：`draft → submitted → reviewed`；驳回为 `rejected`，标注员修改后回到 `draft`。
