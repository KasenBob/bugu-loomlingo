# 布谷织译 · 部署与运维说明

> 本文是 2026-12-24 文档清理后**当前部署方式**的入口，只描述可从仓库与生产记录验证的流程。
> 当前生产实际状态与最近一次操作记录以 [`docs/生产部署/`](../docs/生产部署/) 下最新文件为准；最近记录是 [清理与文档同步部署（06cc5ec）](../docs/生产部署/清理与文档同步部署.md)。**t174 已把清理与文档同步到生产并重新部署 api/web。**

## 1. 当前生产拓扑

- 生产目录：`/opt/bugu`（容器项目 `bugu-prod`）。
- 容器编排：根目录 [`docker-compose.prod.yml`](../docker-compose.prod.yml)，服务为 `db` / `redis` / `api` / `web` / `nginx`。
  - `db`：`pgvector/pgvector:pg16`，数据卷 `bugu_pgdata`。
  - `redis`：`redis:7-alpine`，数据卷 `bugu_redis`。
  - `api`：由 [`Dockerfile.api`](Dockerfile.api) 构建；`env_file: .env`，`APP_ENV=production`，`STORAGE_DIR=/data/uploads`，数据卷 `bugu_uploads`；依赖 db/redis 健康后启动。
  - `web`：由 [`Dockerfile.web`](Dockerfile.web) 构建，`NEXT_PUBLIC_API_BASE` 置空，浏览器走同源 `/api/v1` 由 Nginx 转发。
  - `nginx`：由 [`Dockerfile.nginx`](Dockerfile.nginx) 构建，对外 `80` / `8088`，配置见 [`nginx-docker.conf`](nginx-docker.conf)；`/api` 转发 API、`/media` 读取上传目录。
- 生产环境变量放在服务器 `/opt/bugu/.env`，由 Compose 注入；**不要**把 `.env`、管理员密码、API Key、Token 或 SSH 私钥写入仓库、README 或提交历史。`.env.example` 只放本地示例默认值。

已记录的生产版本（2026-12-24）：`06cc5ec / 2026-12-24 14:20 CST / cleanup-docs-sync`，`RELEASE` 文件在 `/opt/bugu/RELEASE`。回滚目标为上一版 `bc4d3af / 2026-12-23 15:52 CST / origin-generation-fix`，镜像回滚标签与备份见部署记录。

## 2. 本地开发（Mac）

本地不使用生产 Compose，只起数据库依赖：

```bash
cp .env.example .env
docker compose up -d          # 根目录 docker-compose.yml：PostgreSQL(pgvector) + Redis

cd apps/api
uv sync
uv run python -m scripts.init_db
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

cd apps/web
pnpm install
pnpm dev                      # http://127.0.0.1:3000
```

- 本地 API 默认 `http://127.0.0.1:8000`，健康检查 `/api/v1/health`，就绪检查 `/api/v1/readyz`；接口文档 `/docs`（生产是否开放以环境配置为准）。
- AI 配置在 `.env` / `apps/api/app/config.py`：`VISION_MODE=mock|qwen`、`CONTENT_MODE=auto|template` 等；缺 Key 或超时按配置回退/报错，不会伪造成功。详见根 [README](../README.md) 与 [apps/api/README.md](../apps/api/README.md)。

## 3. 生产发布（当前流程）

> 以下步骤与 [清理与文档同步部署（06cc5ec）](../docs/生产部署/清理与文档同步部署.md) 及 [原产地生成修复部署（bc4d3af）](../docs/生产部署/原产地生成修复部署-bc4d3af.md) 的记录一致，是当前容器化发布方式。执行前确认 `.env` 与备份正常；`POSTGRES_PASSWORD` 为必填，禁止在命令行或日志里打印密钥。

1. **打包**：本地以要发布的 commit 打源码包（例如 `git archive --format=tar.gz -o /tmp/bugu-<sha>.tar.gz <sha>`），上传到服务器临时目录并核对 SHA-256。
2. **备份**：在 `/opt/bugu` 建当次备份目录，保存 `db.sql.gz`、旧源码包、`.env` 备份、`RELEASE`、compose ps/镜像/数据计数和校验和；给当前 api/web 镜像打 `rollback-*` 标签，便于回滚。
3. **解压与构建**：把源码包解压到 `/opt/bugu`（该目录同时是 Compose 构建上下文与源码目录）；执行：

   ```bash
   cd /opt/bugu
   docker compose -p bugu-prod -f docker-compose.prod.yml build api web
   ```

4. **切换容器**：只重建应用容器（数据库/Redis/nginx 不重启）：

   ```bash
   docker compose -p bugu-prod -f docker-compose.prod.yml up -d --no-deps --force-recreate api web
   echo "<sha> / <时间> CST / <发布说明>" > RELEASE
   ```

5. **迁移**：本仓库没有自动 Alembic 迁移管线。`scripts.init_db` 只做建表/幂等 DDL，不会替旧库执行全部增量变更加；涉及模型/表结构变化时，必须按当次发布记录执行 `apps/api/migrations/00X_*.sql`。没有迁移的发布（如 2026-12-23 原产地修复）不应改库。
6. **验收**：确认 `api`/`web` 容器 Up、db/redis healthy；检查 `GET /api/v1/health`、`/api/v1/readyz`、Web `/login` 与登录接口；核对发布前后业务计数无异常。具体断言和证据写进当次 `docs/生产部署/` 记录。

## 4. 生产只读测试（不污染业务数据）

生产 API 镜像（`python:3.12-slim`）不带 pytest；历史记录中的做法是按需在临时容器里安装 pytest，并把 `/opt/bugu` 挂到 `/workspace` 作为测试代码与测试数据根：

```bash
cd /opt/bugu
docker compose -p bugu-prod -f docker-compose.prod.yml run --rm --no-deps \
  -v /opt/bugu:/workspace -w /workspace/apps/api api sh -lc \
  "pip install --no-cache-dir -q pytest && pytest -q"
```

- 测试默认使用独立测试库（`TEST_DATABASE_URL`，库名以 `_test` 结尾，测试会自动建/清）；**不要对生产库 `bugu` 跑测试**。运行完删除 `bugu_test` 等测试库，并清掉临时安装/临时证据文件。
- 2026-12-23 记录中全量结果为 `321 passed, 1 skipped, 2 warnings`（skip 因证据图未随 git 分发）；2026-12-24 本地 t170 记录为 `322 passed, 2 warnings`。数字是历史记录，**以实际执行为准**；README 里统一只写有记录可查的最近数字并注明来源。
- 只读检查无需改业务：`cd apps/api && uv run pytest -q`、`uv run ruff check --select F,E9,I app scripts tests`；前端 `pnpm exec tsc --noEmit`、`pnpm lint`、`pnpm build`。

## 5. 回滚

1. 确认要回滚到的备份目录与旧镜像标签（发布记录里应写明 `rollback-*` 对应关系）；不要删除当前备份。
2. 用备份标签重新打 `latest` 并只重建 api/web，例如（标签名以当次备份为准）：

   ```bash
   cd /opt/bugu
   docker tag bugu-prod-api:rollback-<oldsha>-<stamp> bugu-prod-api:latest
   docker tag bugu-prod-web:rollback-<oldsha>-<stamp> bugu-prod-web:latest
   docker compose -p bugu-prod -f docker-compose.prod.yml up -d --no-deps --force-recreate api web
   echo "<oldsha> / <oldtime> CST / rollback" > RELEASE
   ```

3. 若发布包含数据库迁移，先按迁移的反向方案恢复（本次 2026-12-23 原产地修复无迁移，回滚不改库）；恢复前先验证数据计数。
4. 回滚后重新跑 health/readyz/登录验收，并把回滚原因、时间、镜像与版本写进 `docs/生产部署/`。

## 6. 历史脚本与文件（legacy，不作为当前生产流程）

以下文件保留作演化参考，**不要直接用于当前 `/opt/bugu` + `docker-compose.prod.yml` 生产**：

- [`release.sh`](release.sh) / [`pull-release.sh`](pull-release.sh)：旧版“Mac 构建 → GitHub Release → 服务器 releases/<tag> → systemd”方案，依赖 `gh` 与 systemd 服务名 `bugu-api`/`bugu-web`。
- [`docker-compose.yml`](docker-compose.yml)：旧版把 API/Web 一并放入 Compose 的部署样例；当前生产用根目录的 `docker-compose.prod.yml`，本地只用根目录 Compose 起数据库依赖。
- [`bugu-api.service`](bugu-api.service)、[`bugu-web.service`](bugu-web.service)、[`nginx.conf`](nginx.conf)：systemd/Nginx 历史部署样例；当前 Nginx 由 [`nginx-docker.conf`](nginx-docker.conf) 构建进 `nginx` 容器。
- [`多项目容器化方案.md`](多项目容器化方案.md)：多项目共用服务器的方案笔记，按需阅读。

如需重新启用旧方案，必须先核对服务器目录、端口、systemd 与数据迁移差异，并另行验证；本轮文档清理不删除这些文件。

## 7. 相关入口

- 根 [README.md](../README.md)：功能、启动、测试、文档导航与当前状态。
- [docs/README.md](../docs/README.md)：完整文档索引。
- [docs/生产部署/](../docs/生产部署/)：按时间排列的发布、验收、回滚记录与证据；**以最新记录为准**。
- [apps/api/README.md](../apps/api/README.md)：后端目录、环境变量、启动、测试与脚本。
- [docs/清理-README.md](../docs/清理-README.md) 与 [docs/清理-验收-材料.md](../docs/清理-验收-材料.md)：本轮文档清理改动、断链检查与 t173/t174 边界。
