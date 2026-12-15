# 生产部署记录：772febf（t120）

- 时间：2026-12-15 22:51–23:01 CST
- 服务器：117.72.106.67（root，/opt/bugu）
- 部署前：RELEASE=`51c5cbb`（t106），main=`51c5cbb`
- 部署后：RELEASE=`772febf`（t120），main=`772febf901f67d475078bab8af1966759f02f328`
- 部署内容：`772febf` 提交（P0/P1 总修复）；业务代码未在服务器上二次修改。
- 方式：本地 `git archive 772febf` 打包（139M，sha256 `d7acd65b1192ce68da2d1f962c34ef3f456ce689bd4bae80a922b4c7ec1f68c7`）→ 上传 → 解压覆盖 `/opt/bugu` → Docker Compose 重建 api/web → 更新 RELEASE。
- 结果：**部署成功，生产复验通过，无需回滚。**

## 1. 备份（部署前，必须保留）

备份目录：`/opt/bugu/backups/deploy-772febf-20261215-225146`（权限 700）

| 文件 | 说明 |
|---|---|
| `bugu-db.sql.gz` | `docker exec bugu-prod-db-1 pg_dump -U bugu -d bugu \| gzip`，9.5K，`gzip -t` 通过 |
| `bugu-source-51c5cbb.tar.gz` | 部署前 `/opt/bugu` 源码（排除 backups），138M |
| `env.backup` | 当前 `.env` 备份（权限 600；含生产密钥，禁止外传） |
| `RELEASE` | 部署前 RELEASE=`51c5cbb` |
| `containers-before.txt` | 部署前容器镜像/状态 |
| `SHA256SUMS` | 上述备份文件校验和 |
| `b BackUP` 文件 | 目录内 `BACKUP` 指向本备份路径 |

备份前数据量：users **5**、products **4**、annotations **3**。部署后复核仍为 **5/4/3**（未清库、未删除生产数据）。

回滚参考（仅故障时执行，需确认数据库与代码成对回滚）：
```bash
# 代码
tar -xzf /opt/bugu/backups/deploy-772febf-20261215-225146/bugu-source-51c5cbb.tar.gz -C /opt/bugu
cd /opt/bugu && docker compose -f docker-compose.prod.yml build api web && docker compose -f docker-compose.prod.yml up -d api web
# 数据库（会覆盖恢复，先确认）
gunzip -c /opt/bugu/backups/deploy-772febf-20261215-225146/bugu-db.sql.gz | docker exec -i bugu-prod-db-1 psql -U bugu -d bugu
# RELEASE 恢复为部署前备份
cp /opt/bugu/backups/deploy-772febf-20261215-225146/RELEASE /opt/bugu/RELEASE
```

## 2. 生产 `.env` 与数据卷保护

只读检查（不打印密钥）：
- `APP_ENV=production`
- `AUTH_SECRET_KEY`：已设置，长度 64，非默认/非弱值
- `ADMIN_PASSWORD`：已设置，长度 14，非默认/非弱值
- `POSTGRES_PASSWORD`：已设置，长度 14，非默认
- `ALLOW_MOCK_CONFIRM`：未设置（默认拒绝 mock 确认）

保护措施：
- 772febf 源码包中 **不含 `.env`**（解压前后 RELEASE 仍为 51c5cbb，`.env` 未覆盖）。
- 未触碰 Docker 数据卷 `bugu_pgdata`、`bugu_redis`、`bugu_uploads`；未清除任何生产用户/商品/标注。
- `.env` 仅备份到权限 600 的 `env.backup`；未在日志/终端输出值。

## 3. 构建、容器与健康

```bash
cd /opt/bugu
docker compose -f docker-compose.prod.yml build api web
docker compose -f docker-compose.prod.yml up -d api web
```

- 构建日志：`/opt/bugu/backups/deploy-772febf-20261215-225146/build-772febf.log`（6.0K）
- `build.rc=0`；api/web 均 Built；web next build 成功、standalone 产物复制完成。
- 容器状态：
  - `bugu-prod-api-1 Up`（新镜像）
  - `bugu-prod-web-1 Up`（新镜像）
  - `bugu-prod-nginx-1 Up`（未重建）
  - `bugu-prod-db-1 Up (healthy)`
  - `bugu-prod-redis-1 Up (healthy)`
- 健康检查：
  - `GET /api/v1/health` → 200 `{"status":"ok","env":"production","database":"ok"}`
  - `GET /api/v1/readyz` → 200（database/tables/admin/storage 均 ok）
  - `GET /` → 200；`GET /login` → 200
  - 上线后 API 日志近 5 分钟无 500/Traceback
- 代码一致性：
  - 远端 `app/routes.py` sha256 = `2f68a21804bae405c6198804d0c350b27eb12ecd1ff99d0885ae7ab7fb8b2270`，与本地 `git show 772febf:apps/api/app/routes.py` 一致；
  - 远端 `apps/web/src/app/products/page.tsx` sha256 与 772febf 一致；
  - web 新 bundle 命中“请先登录后查看样衣任务列表”。

## 4. 迁移与规则数据

- 迁移 007：`generations.facts_hash` 列存在（`information_schema.columns` 查询已返回 `facts_hash`）。
- 平台规则：API 容器内 `platform_rules_version()` 返回 **`tiktok-1.4.0-2026-12-14`**；规则 ID 数 30；JSON `schema_version=1.4.0` 与 counts 已随镜像进入 `/app/app/data/platform_rules/tiktok.rules.json`。
- 容器内 `app/schemas.py` 已包含 `material_composition`、`rejected` 等新字段（t103/t104 与 t113–t118 一并进入）。

## 5. 生产冒烟

所有登录密码由脚本从生产 `.env` 读取，未打印；临时商品/用户已清理。

| 项 | 结果 | 证据 |
|---|---|---|
| 管理员登录 | 200 | `smoke-772febf.json` |
| 真实上传 `IMG_4653.jpeg` | 200；规范化图 `/media/normalized/a99ec3d9...jpg`，1200×1200 | 同上 |
| 真实上传→识别 | 200；`model=qwen3.7-plus`、`mock=false`、`fallback_reason=null`、`latency_ms=6583`、8 个属性；无 `mock-v0` | 同上 |
| 商品确认 | 200 | 同上 |
| 内容生成（Shopee/en） | 201，model 真实、cost 0.011 CNY | 同上 |
| 内容修正→合规 | PATCH 200（94 分），compliance 200 → **100 分（8 pass）** | 同上 |
| 生成确认 / 导出 | confirm 200；export **200 ZIP 993,099 bytes** | 同上 |
| 改商品属性后旧文案 | `craft=无钢圈` → status `recognized`；旧 generation confirm **409**、export **409**（stale 提示） | 同上 |
| 不存在规范化图路径识别 | **502**，`识别失败：图片不存在：/media/normalized/missing-t120.jpg`；商品仍 `draft`、`attributes={}` | 同上 |
| mock 商品确认 | 临时商品属性置 `mock=true` 后 confirm **409**（需要真实重新识别；ALLOW_MOCK_CONFIRM 未开启） | 同上 |
| 普通 user 标注 RBAC | 临时 user：`/annotations/fields` 200；`stats`、`queue`、`submit` 均 **403** | 同上 |
| 生产默认密钥 fail-closed | 独立子进程 `ADMIN_PASSWORD=admin12345` rc=1；`AUTH_SECRET_KEY=dev-only...` rc=1 | 同上 |
| 未登录前端守卫 | 生产 `/products` 清本地存储后显示“请先登录后查看样衣任务列表。”，不展示业务数据 | `证据-t120/prod-products-guard.png` |
| 产品列表 / 工作流 / 图片列表 | admin `GET /products` 200（workflow 1 条）；临时商品 `workflow` 200、`images` 200；现有部署验收样衣 workflow 200、images 200 | `smoke-772febf.json` 与现场 |
| 套图生成（真实临时商品） | 200，1.5s 返回 5 张：main/selling/material/size/scene（均为 generated）；长图 200（817,667 bytes）；导出 200（2,112,850 bytes） | `smoke-imageset-772febf.json` |
| 清理结果 | 3 个临时商品 DELETE 204、1 个临时用户 DELETE 204；生产 users/products/annotations 仍 **5/4/3**；`GET /products` workflow 仅保留原有 1 条“部署验收样衣”；临时上传原图与套图目录已移除 | 同上 |

说明：`GET /products/{id}/images/export` 对现有“部署验收样衣”（无图片）返回 409 属预期（无图片可导出），不是服务异常；临时商品的套图与导出均已 200。

## 6. 证据文件

- `/opt/bugu/backups/deploy-772febf-20261215-225146/`（备份、构建日志、sha、容器状态）
- `smoke-772febf.json`（保存路径同上，已复制到 `docs/生产部署/证据-t120/smoke-772febf.json`）
- `smoke-imageset-772febf.json`（已复制到 `docs/生产部署/证据-t120/smoke-imageset-772febf.json`）
- `docs/生产部署/证据-t120/RELEASE`、`containers-after.txt`、`SHA256SUMS`
- `docs/生产部署/证据-t120/prod-products-guard.png`
- 线上 `RELEASE`：`772febf / 2026-12-15 22:58 CST / t120`

## 7. 未解决限制

1. **P1-11 工程/运维盲区仍开放**（沿用 t112/t119）：前端浏览器 E2E/CI、真实 AI 质量/成本/时延 canary、DB+uploads 定期备份与恢复演练。
2. **00 总报告 P2 未逐条处理**：读接口匿名/reviewer 可读、容量/事务边界、清理残留、健康检查无 commit、规则外部漂移等仍为 P2；本轮只部署 772febf，未改业务代码。
3. 生产冒烟中的套图生成只验证了接口返回 5 张和导出，未做人工画面质量验收；AI 模特/图片质量验收仍按既有流程人工复核。
4. 生产真实商品量仍很小（4 products / 3 annotations），本轮未做压测/大规模数据回归；临时商品为管理员创建的 workflow 商品。
5. 生产 `.env` 备份（`env.backup`）包含密钥，必须只保存在权限 600 的备份目录；不要把该文件复制到仓库或日志。
6. 未回滚；若后续发现回归，按第 1 节成对回滚代码与数据库，并恢复 RELEASE 为 51c5cbb。
