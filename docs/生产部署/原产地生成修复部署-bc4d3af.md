# 原产地生成修复同步部署（bc4d3af）

时间：2026-12-23 15:49–15:56 CST
目标：把本地 `bc4d3af fix(generation): include origin country in copy prompt and fix suggestions` 同步到生产 `117.72.106.67:`，并验证生成逻辑与全量测试。

## 1. 发布内容

- `apps/api/app/services/llm.py`：`_facts()` 增加 `origin_country`；提示词新增第 7 条原产地规则（有值必须写、空值不得编造）；女裤/男裤额外规则顺延；`suggest_compliance_fix` 的 ORIGIN 兜底随商品原产地。
- `apps/web/src/components/product-steps/compliance-step.tsx`：ORIGIN“编辑并翻译”的默认文案跟随 `product.origin_country`，无值时保留原兜底。
- `apps/api/tests/test_origin_generation.py`：原产地事实/提示词/修复兜底测试（11 个用例）。

## 2. 部署

| 项 | 值 |
|---|---|
| 生产地址 | `http://117.72.106.67`，`/opt/bugu` |
| 部署前 release | `fb7bca6 / 2026-12-23 14:19 CST / annotation-validation-sync` |
| 新 release | `bc4d3af / 2026-12-23 15:52 CST / origin-generation-fix` |
| 发布包 | `/tmp/bugu-bc4d3af.tar.gz`（177M），SHA-256 `208628f0d83c431f9fb9571d794d194ca746061a2a2f812701418339a1dc5229` |
| 备份目录 | `/opt/bugu/backups/deploy-bc4d3af-20261223-1549/` |
| 备份内容 | `db.sql.gz`、`source-fb7bca6.tar.gz`、`env.backup`、`RELEASE.before`、`compose-ps.txt`、`images-before.txt`、`counts-before.txt`、`users-before.txt`、`SHA256SUMS` |
| 回滚镜像 | `bugu-prod-api:rollback-fb7bca6-20261223-1549`（部署前 api `58594ec78beb`）、`bugu-prod-web:rollback-fb7bca6-20261223-1549`（部署前 web `8c4204f778f7`） |
| 新镜像 | api `d8bcd8424d69`、web `1226dcf18ff3` |
| 迁移 | 无 |
| 数据变化 | 无；部署前后均为 `0|0|0|1|0|0`（products/generations/product_images/users/annotations/kg_text_samples） |

步骤：本机 `git archive bc4d3af` 打包并上传 → 生产备份与旧镜像打 rollback 标签 → 解压到 `/opt/bugu` → `docker compose -p bugu-prod -f docker-compose.prod.yml build api web` → `up -d --no-deps --force-recreate api web` → 写入 `RELEASE`。

## 3. 生产验证

- 容器：api/web 重启后 Up，db/redis healthy，nginx Up。
- `/api/v1/health` 200、`/api/v1/readyz` 200、`/login` 200。
- 管理员登录 `/api/v1/auth/login` 200（admin），未改动用户/密码。
- API 容器内运行时断言：
  - `_facts(origin_country="China")` → `facts_origin=China`
  - `_prompt(...)` → `prompt_has_origin_rule=True`、`prompt_has_made_in_rule=True`
- Web 构建产物 `grep -R "原产地：" /app/.next/static` 命中 `chunks/270wdxlkp30fi.js`。
- 生产数据仍为 `0|0|0|1|0|0`，没有新增临时商品/用户/标注/语料。

## 4. 服务器上测试

在临时 `api` 容器内安装 pytest 并挂载 `/opt/bugu` 到 `/workspace`，工作目录 `/workspace/apps/api`：

```bash
cd /opt/bugu
docker compose -p bugu-prod -f docker-compose.prod.yml run --rm --no-deps \
  -v /opt/bugu:/workspace -w /workspace/apps/api api sh -lc \
  "pip install --no-cache-dir -q -i https://pypi.tuna.tsinghua.edu.cn/simple pytest && pytest -q"
```

结果：

- 定向三文件：`40 passed, 1 skipped`（6.97s；唯一 skip 为 `test_real_women_pants_full_export`，缺 `docs/evidence/women-panty/pants-unsplash.jpg`，原因是该证据图未随 git 分发，与本次改动无关）。
- 全量：`321 passed, 1 skipped, 2 warnings in 91.64s`。
- 测试后已执行 `DROP DATABASE IF EXISTS bugu_test`，数据库列表仅剩 `bugu`。

## 5. 回滚

```bash
cd /opt/bugu
docker tag bugu-prod-api:rollback-fb7bca6-20261223-1549 bugu-prod-api:latest
docker tag bugu-prod-web:rollback-fb7bca6-20261223-1549 bugu-prod-web:latest
docker compose -p bugu-prod -f docker-compose.prod.yml up -d --no-deps --force-recreate api web
echo "fb7bca6 / 2026-12-23 14:19 CST / annotation-validation-sync" > RELEASE
```

本次无数据库迁移，回滚不需要改库。
