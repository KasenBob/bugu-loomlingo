# 布谷织译 · 开发与部署手册

> 目标：**Mac 上开发，2 核 2G 云主机上部署演示**。
> 原则：**Mac 负责构建，服务器只负责运行；AI 全部走 API，不在服务器跑模型。**

---

## 0. 一张图

```text
Mac（开发 + 构建）                        服务器（运行 + 演示）
┌─────────────────────────┐              ┌──────────────────────────────┐
│ Cursor / VS Code        │              │ Nginx :80 / :443             │
│ Node + pnpm             │   rsync      │   ├── /      → Next.js :3000 │
│ Python + uv             │  ─────────▶  │   ├── /api   → FastAPI :8000 │
│ Docker（本地 Postgres）  │              │   └── /media → 上传目录       │
│ 浏览器 / Postman         │              │ Postgres + pgvector :5432    │
└─────────────────────────┘              │ Redis（可选）:6379           │
                                         └──────────────────────────────┘
```

服务器只开 **22 / 80 / 443**；Postgres、Redis、FastAPI、Next.js 都只监听 `127.0.0.1`。

---

## 1. Mac 本机要准备什么

### 1.1 硬件与系统

- macOS 13+，Apple Silicon 或 Intel 都可以
- 内存 16GB 起，磁盘至少预留 20GB
- 不需要独立显卡；识图和文案都走云端 API

### 1.2 必装工具

| 工具 | 用途 | 版本建议 |
|---|---|---|
| Xcode Command Line Tools | 编译原生依赖 | 最新 |
| Homebrew | 包管理 | 最新 |
| Git | 版本管理 | 2.40+ |
| Node.js | 前端运行时 | 20 LTS 或 22 LTS |
| pnpm | 前端包管理 | 9 / 10 |
| Python | 后端运行时 | 3.12 |
| uv | Python 依赖管理 | 最新 |
| Docker Desktop | 本地 Postgres / Redis | 最新 |
| ffmpeg | 音频、字幕、视频处理 | 最新 |
| Cursor | Vibe coding 主力 | 最新 |
| Chrome | 调试 | 最新 |

### 1.3 安装命令

```bash
xcode-select --install

/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

brew install git node python@3.12 uv ffmpeg jq
corepack enable
corepack prepare pnpm@latest --activate

# Docker Desktop（也可以换 OrbStack / Colima）
brew install --cask docker
```

> 如果 `brew install` 报 `unknown or unsupported macOS version`，先 `brew update`。  
> Node 建议用 `brew install node@22 && brew link --overwrite --force node@22`；Python 3.12 也可以直接 `uv python install 3.12`，不一定要装 Homebrew 的 python@3.12。  
> 不想装 GUI 版 Docker，可以用 `brew install colima docker docker-compose`，再 `colima start --cpu 4 --memory 4 --disk 20`；首次会下载约 600MB 的 Ubuntu 镜像。

装完检查：

```bash
git --version
node -v          # ≥ 20
pnpm -v
python3.12 -V
uv --version
docker --version
ffmpeg -version
```

### 1.4 本地服务

本地只跑 **Postgres + pgvector**，Redis 可选。用仓库里的 `deploy/docker-compose.yml`：

```bash
cd 布谷织译
docker compose -f deploy/docker-compose.yml up -d db redis
docker exec -it bugu-pg psql -U bugu -d bugu -c "create extension if not exists vector;"
```

本地 `.env` 示例：

```bash
DATABASE_URL=postgresql+psycopg://bugu:CHANGE_ME@127.0.0.1:5432/bugu
STORAGE_DIR=./data/uploads
DASHSCOPE_API_KEY=sk-xxx
DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
DEEPSEEK_API_KEY=sk-xxx
DEEPSEEK_BASE_URL=https://api.deepseek.com
NEXT_PUBLIC_API_BASE=
```

> 如果本机 5432 已被占用，把 compose 的端口改成 `5433:5432`，同时改 `DATABASE_URL`。

### 1.5 AI API 账号

至少准备两个供应商：

- **阿里云百炼 / DashScope**：Qwen2.5-VL（识图）、text-embedding-v3（向量）、通义万相（主图）
- **DeepSeek**：deepseek-chat（文案、合规解释）
- 可选：OpenAI GPT-4o（识图对比）、Azure TTS、SiliconFlow BGE-M3

先充 100–200 元，设预算告警。**Key 只放 `.env`，不提交 Git，不发群。**

### 1.6 项目初始化

```bash
mkdir bugu && cd bugu

# 前端
pnpm create next-app@latest apps/web --typescript --tailwind --eslint --app --src-dir
cd apps/web && pnpm dlx shadcn@latest init && cd ../..

# 后端
uv init apps/api
cd apps/api
uv add fastapi "uvicorn[standard]" sqlalchemy "psycopg[binary]" pydantic-settings python-multipart openai pgvector alembic
cd ../..
```

目录建议：

```text
bugu/
  apps/web/
  apps/api/
  packages/prompts/
  packages/schemas/
  data/uploads/
  data/annotations/
  data/eval/
  deploy/
  docker-compose.yml
  .env.example
  README.md
```

### 1.7 本地跑通

```bash
# 后端
cd apps/api
uv run uvicorn app.main:app --reload --port 8000

# 前端（新终端）
cd apps/web
pnpm dev
```

访问：

- 前端：<http://localhost:3000>
- 后端文档：<http://localhost:8000/docs>

### 1.8 本地构建

```bash
cd apps/web
pnpm build

cd ../api
uv run pytest
```

Next.js 要开 standalone：

```js
// apps/web/next.config.js
module.exports = {
  output: 'standalone',
};
```

---

## 2. 服务器要准备什么

以下以 **Ubuntu 22.04 / 24.04** 为例，2 核 2G、40GB 系统盘、3Mbps 带宽。

### 2.1 系统与安全

```bash
sudo apt update && sudo apt upgrade -y

# 基础工具
sudo apt install -y git nginx rsync ufw fail2ban python3.12 python3.12-venv python3-pip

# Node.js 22
curl -fsSL https://deb.nodesource.com/setup_22.x | sudo -E bash -
sudo apt install -y nodejs

# Docker Engine（不是 Docker Desktop）
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
# 重新登录后生效
```

> Ubuntu 22.04 默认 Python 3.10；如果装不到 3.12，用 deadsnakes PPA，或直接用 3.10（项目代码兼容即可）。

安全组 / 防火墙只开：

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80,443/tcp
sudo ufw enable
```

> Docker 发布的端口会绕过 ufw，所以 compose 里必须写 `127.0.0.1:5432:5432`，不要写 `0.0.0.0`。

SSH 建议：

```bash
# 本机
ssh-keygen -t ed25519 -C "bugu-deploy"
ssh-copy-id ubuntu@你的服务器IP

# 服务器 /etc/ssh/sshd_config
PasswordAuthentication no
PermitRootLogin prohibit-password
```

### 2.2 目录

```bash
sudo mkdir -p /opt/bugu/{releases,shared/data/uploads,shared/logs}
sudo chown -R $USER:$USER /opt/bugu
```

最终结构：

```text
/opt/bugu/
  releases/
    20261204-1530/
      web/          # Next.js standalone
      api/          # FastAPI + .venv
  current -> releases/20261204-1530
  shared/
    .env
    docker-compose.yml
    data/uploads/
    logs/
```

### 2.3 Postgres + pgvector

把 `deploy/docker-compose.yml` 传到 `/opt/bugu/shared/`，然后：

```bash
cd /opt/bugu/shared
docker compose up -d
docker exec -it bugu-pg psql -U bugu -d bugu -c "create extension if not exists vector;"
```

compose 里已经做了：

- Postgres 只绑 `127.0.0.1:5432`
- `shared_buffers=128MB`、`work_mem=4MB`、`max_connections=20`
- 数据卷 `pgdata`
- Redis 只绑 `127.0.0.1:6379`（可选）

### 2.4 2G 内存的保命设置

加 2GB swap：

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
```

限制 Node 内存：

```bash
# systemd 里
Environment=NODE_OPTIONS=--max-old-space-size=256
```

FastAPI 先开 1 个 worker，不要一上来 4 个。

### 2.5 Nginx

```bash
sudo cp deploy/nginx.conf /etc/nginx/sites-available/bugu
sudo ln -sf /etc/nginx/sites-available/bugu /etc/nginx/sites-enabled/bugu
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl reload nginx
```

Nginx 负责：

- `/` → Next.js `127.0.0.1:3000`
- `/api/` → FastAPI `127.0.0.1:8000`
- `/media/` → `/opt/bugu/shared/data/uploads/`
- 上传大小 20MB、AI 接口超时 180 秒、静态资源缓存

**HTTPS / 域名前置条件（演示前必须确认）**：`deploy/nginx.conf` 目前只监听 80。用域名演示前需要：

1. 域名 A 记录指向服务器；**中国大陆服务器必须先完成 ICP 备案**，否则 80/443 会被运营商拦截（没备案时先用 IP 演示）。
2. 安全组与 `ufw` 放行 443；安装 `certbot`：`sudo apt install -y certbot python3-certbot-nginx`。
3. `sudo certbot --nginx -d <domain>` 自动改写 nginx 配置并加上 `listen 443 ssl` 与证书路径；`sudo nginx -t && sudo systemctl reload nginx`。
4. 验收：`curl -I https://<domain>/` 返回 200，且 80 自动 301 到 https。

> 未上 HTTPS 时，`APP_ENV=production` 的登录 cookie 带 `Secure`，浏览器不会在 http 下回传；前端目前同时用 localStorage + `Authorization: Bearer`，功能可用，但正式答辩演示仍建议上 HTTPS。

### 2.6 systemd

```bash
sudo cp deploy/bugu-api.service /etc/systemd/system/
sudo cp deploy/bugu-web.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now bugu-api bugu-web
```

> 两个 service 里默认 `User=ubuntu`。如果你的服务器登录用户是 `root`、`lighthouse` 或别的名字，先改成实际用户，再 `daemon-reload`。

检查：

```bash
systemctl status bugu-api --no-pager
systemctl status bugu-web --no-pager
journalctl -u bugu-api -n 50 --no-pager
journalctl -u bugu-web -n 50 --no-pager
```

### 2.7 服务器环境变量

`/opt/bugu/shared/.env`：

```bash
APP_ENV=production
AUTH_SECRET_KEY=<至少 32 字节随机串，不能使用开发占位值>
DATABASE_URL=postgresql+psycopg://bugu:CHANGE_ME@127.0.0.1:5432/bugu
STORAGE_DIR=/opt/bugu/shared/data/uploads
DASHSCOPE_API_KEY=sk-xxx
DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
DEEPSEEK_API_KEY=sk-xxx
DEEPSEEK_BASE_URL=https://api.deepseek.com
# NEXT_PUBLIC_API_BASE 在 Mac 构建时注入（见 3.6），服务器 .env 不需要
ADMIN_USERNAME=admin
ADMIN_PASSWORD=<强密码，至少 12 位>
```

权限：

```bash
chmod 600 /opt/bugu/shared/.env
```

> `NEXT_PUBLIC_*` 会在构建时写死，里面不能放密钥。所有 AI Key 只给 FastAPI 用。
> `ADMIN_USERNAME` / `ADMIN_PASSWORD` 只在空库首次初始化时创建管理员；已有库改这里不会改密码。
> `APP_ENV=production` 时，若 `AUTH_SECRET_KEY` 是开发占位值或 `ADMIN_PASSWORD=admin12345`，后端启动会直接失败（fail-closed）；请用随机密钥和强密码。
> `pull-release.sh` 会用这两个值做真实登录验收，缺失会直接失败（不会带着空库上线）。

---

## 3. 怎么把 Mac 项目迁移到服务器

### 3.0 用 GitHub 同步（推荐）

可以。GitHub 管代码，比 rsync 更适合多人协作和回滚。但要先分清四类东西：

| 内容 | 放哪 | 怎么同步 |
|---|---|---|
| 源代码 | GitHub 私有仓库 | Mac `git push`，服务器 `git pull` |
| Web 构建产物 | GitHub Releases / Actions | **不要进 Git** |
| 上传图片/视频 | 服务器 `shared/data/uploads` 或 OSS | 不进 Git，单独 rsync |
| `.env` / API Key | 服务器 `/opt/bugu/shared/.env` | 不进 Git |

**推荐做法：代码走 Git，Web 产物走 Release。**  
API 是 Python，服务器 pull 后 `uv sync` 即可；Web 的 `next build` 在 2G 服务器上容易 OOM，所以在 Mac 构建，打成 tar 包挂到 GitHub Release。下面把 API 也一起打包，保证 Web/API 是同一个 tag；如果你更想让服务器 `git pull` API，也可以只发 Web 包。

Mac 上：

```bash
TAG=v0.1.0
git tag -a $TAG -m "release $TAG"
git push origin main --tags

cd apps/web
NEXT_PUBLIC_API_BASE= pnpm build   # 置空=同源 /api/v1（Nginx 反代）；不设会回退 127.0.0.1:8000
cd ../..

# Web 包必须包含 .next/static（standalone 本身不含，漏了线上 CSS/JS 全 404）
STAGE=$(mktemp -d)
cp -R apps/web/.next/standalone/. "$STAGE/"
mkdir -p "$STAGE/.next"
cp -R apps/web/.next/static "$STAGE/.next/static"
[ -d apps/web/public ] && cp -R apps/web/public "$STAGE/public"
tar -czf bugu-web-$TAG.tar.gz -C "$STAGE" .
rm -rf "$STAGE"

# API 包从 HEAD 打；init_db.py 必须已 commit，否则包里没有它
git archive --format=tar.gz -o bugu-api-$TAG.tar.gz HEAD:apps/api

# 需要本机装 gh：brew install gh && gh auth login
gh release create $TAG bugu-web-$TAG.tar.gz bugu-api-$TAG.tar.gz --title $TAG
```

服务器上：

```bash
export TAG=v0.1.0
mkdir -p /opt/bugu/releases/$TAG/{web,api}

gh release download $TAG --repo <owner>/<repo> \
  --pattern "bugu-*-$TAG.tar.gz" --dir /tmp

tar -xzf /tmp/bugu-web-$TAG.tar.gz -C /opt/bugu/releases/$TAG/web
tar -xzf /tmp/bugu-api-$TAG.tar.gz -C /opt/bugu/releases/$TAG/api
```

> 私有仓库需要服务器装 `gh` 并 `gh auth login`（fine-grained token，只给 `Contents: Read`）。不想装 `gh`，可以把仓库设为 public，或者用 GitHub Actions 构建后直接 `scp` 到服务器。

**为什么不让服务器 `git pull` 后直接 `next build`？**  
2G 内存很容易 OOM；API 可以 pull 后 `uv sync`，Web 必须用 Mac/Actions 构建好的 standalone。

如果后面时间够，可以升级成 **GitHub Actions + GHCR**：push tag → Actions 构建镜像 → 推 `ghcr.io` → 服务器 `docker compose pull && up -d`。服务器不装 Node、不构建，最干净。

**一键脚本**已经放在 `deploy/`：

```bash
# Mac
deploy/release.sh v0.1.0

# 服务器
REPO=<owner>/<repo> deploy/pull-release.sh v0.1.0
```

`release.sh` 会先做发布前检查：脏工作区、`gh` 未登录、tag 已存在（本地/远端）都会在**打 tag 之前**退出，避免留下孤立 tag；然后构建 Web（注入 `NEXT_PUBLIC_API_BASE=`（同源））、跑后端测试、打包（Web 含 `.next/static` + `public/`，API 含 `scripts/init_db.py`）、打 tag、push、发 Release。本地演练用 `DRY_RUN=1 ALLOW_DIRTY=1 deploy/release.sh v0.1.0`（只打包，不 tag / 不 push / 不发 Release）。

`pull-release.sh` 会下载产物、校验 `.next/static` 与 `scripts/init_db.py`、`uv sync`、执行 `python -m scripts.init_db` 初始化空库（失败即停、不切 `current`）、切 `current`、重启、验收（`/api/v1/readyz` 表+admin+storage、`/api/v1/health`、真实登录、`.next/static` 的 JS/CSS、首页），失败自动回滚到上一个 release。

> 注意：`python scripts/init_db.py` 会报 `ModuleNotFoundError: No module named 'app'`，必须用模块方式 `python -m scripts.init_db`。

一次性配置：

```bash
# Mac
brew install gh
gh auth login

# 服务器：装 gh，登录一个只读 token（Contents: Read）
gh auth login --with-token < token.txt
gh auth status
```

> `deploy/gitignore.example` 可以直接合并到项目根 `.gitignore`，确保 `.env`、`.next`、`.venv`、`data/uploads`、`.release` 不进 Git。

### 3.1 先约定

- 代码进 Git，打 tag，例如 `v0.1.0`
- `.env`、`.venv`、`node_modules`、`.next/cache`、`data/uploads` 不进 Git
- 每次发布用**新 release 目录**，`current` 软链切换，方便回滚

### 3.2 Mac 上构建

```bash
cd apps/web
pnpm install --frozen-lockfile
pnpm build

cd ../api
uv sync --frozen
uv run pytest
```

产物：

- 前端：`apps/web/.next/standalone/`、`apps/web/.next/static/`、`apps/web/public/`
- 后端：源码 + `uv.lock`（依赖在服务器装）

> 如果用了 `sharp` 等原生依赖，Mac 构建的二进制在 Linux 可能跑不了。两个办法：
> 1. 在 Mac 上用 Docker 构建 `linux/amd64` 镜像；
> 2. 服务器上 `pnpm install` 后构建（2G 内存容易 OOM，不推荐）。

### 3.3 传到服务器

```bash
export SERVER=ubuntu@你的服务器IP
export REL=$(date +%Y%m%d-%H%M)

ssh $SERVER "mkdir -p /opt/bugu/releases/$REL/web /opt/bugu/releases/$REL/api"

# 前端构建产物
rsync -avz --delete apps/web/.next/standalone/ $SERVER:/opt/bugu/releases/$REL/web/
rsync -avz apps/web/.next/static/ $SERVER:/opt/bugu/releases/$REL/web/.next/static/
rsync -avz apps/web/public/ $SERVER:/opt/bugu/releases/$REL/web/public/

# 后端源码
rsync -avz --delete \
  --exclude .venv --exclude __pycache__ --exclude .env \
  apps/api/ $SERVER:/opt/bugu/releases/$REL/api/
```

### 3.4 服务器上装依赖、跑迁移

```bash
# 注意：$REL 在本地 shell 里，必须在 ssh 的双引号内展开
ssh $SERVER "cd /opt/bugu/releases/$REL/api && \
  ~/.local/bin/uv sync --frozen && \
  ~/.local/bin/uv run alembic upgrade head"

# 没有 Alembic 就执行初始化脚本
# ssh $SERVER "cd /opt/bugu/releases/$REL/api && ~/.local/bin/uv run python scripts/init_db.py"
```

> `uv` 用 curl 安装后通常在 `~/.local/bin/uv`。如果换了安装方式，把路径换成 `which uv` 的结果。

### 3.5 切换 release、重启

```bash
ssh $SERVER "ln -sfn /opt/bugu/releases/$REL /opt/bugu/current && \
  sudo systemctl restart bugu-api bugu-web && \
  sudo systemctl reload nginx"
```

### 3.6 验收

```bash
# 服务器本机：readyz 覆盖表/admin/storage，health 覆盖 DB，登录验证空库，静态资源验证 CSS/JS
curl -fsS http://127.0.0.1:8000/api/v1/readyz
curl -fsS http://127.0.0.1:8000/api/v1/health
curl -fsS -X POST http://127.0.0.1:8000/api/v1/auth/login -H 'Content-Type: application/json' -d '{"username":"admin","password":"<ADMIN_PASSWORD>"}'
curl -fsS -o /dev/null -w '%{http_code}\n' "http://127.0.0.1:3000/_next/static/$(cd /opt/bugu/current/web && find .next/static -name '*.js' | head -1 | sed 's#^\.next/static/##')"

# 你的电脑（走 Nginx）
curl -I http://你的服务器IP/
curl http://你的服务器IP/api/v1/health
```

> 上面这些检查 `pull-release.sh` 已自动执行；手工部署时按顺序跑一遍即可。只 `curl /` 返回 200 不能说明正常：CSS/JS 404 时首页同样是 200。

再打开浏览器：

1. 上传一张样衣图
2. 看到 8 属性识别结果
3. 生成英文 / 印尼语 listing
4. 合规检查出风险
5. 导出 ZIP

### 3.7 回滚

```bash
ssh $SERVER "ls -dt /opt/bugu/releases/* | head"

ssh $SERVER "ln -sfn /opt/bugu/releases/<上一个版本> /opt/bugu/current && \
  sudo systemctl restart bugu-api bugu-web"
```

保留最近 3 个 release，旧的再清理。

> **回滚不覆盖数据库**：`current` 只切代码/产物。数据库结构变更（`init_db` 新建表、后续迁移）和数据不会回滚。回滚前先备份：
>
> ```bash
> docker exec bugu-pg pg_dump -U bugu -d bugu -Fc > /opt/bugu/shared/backup-$(date +%Y%m%d-%H%M).dump
> ```
>
> 恢复：`docker exec -i bugu-pg pg_restore -U bugu -d bugu --clean --if-exists < backup.dump`

---

## 4. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 502 Bad Gateway | FastAPI / Next 没起来 | `journalctl -u bugu-api -n 100` |
| 数据库连不上 | `.env` 密码和 compose 不一致 | 改 `.env` 后重启 API |
| 上传 413 | Nginx 限制太小 | `client_max_body_size 20m` |
| 页面很慢 | 3Mbps 带宽 + 大图 | 图片转 WebP ≤200KB，或放 OSS/CDN |
| 服务器 OOM | 2G 内存跑构建 / worker 太多 | 加 swap、worker 改 1、不要在服务器 build |
| `next build` 被杀 | 内存不足 | 在 Mac 构建，只传产物 |
| sharp 报错 | Mac 原生依赖 | 用 Docker 构建 linux/amd64，或 `images.unoptimized` |
| 端口能直连 3000/8000 | 绑了 `0.0.0.0` | 改 `127.0.0.1`，只留 Nginx |
| 域名打不开 | 未备案 / 安全组 | 先 IP 访问；域名走 ICP 备案 |

---

## 5. 首次上线检查清单

- [ ] Mac：Node、pnpm、Python、uv、Docker 都正常
- [ ] 本地：Postgres 有 `vector` 扩展
- [ ] 本地：上传→识别→生成→合规→导出跑通
- [ ] 服务器：swap 2GB、磁盘 ≥10GB 空闲
- [ ] 服务器：安全组只开 22/80/443
- [ ] 服务器：Postgres 只绑 `127.0.0.1`
- [ ] 服务器：`.env` 权限 600，含 `ADMIN_USERNAME` / `ADMIN_PASSWORD`
- [ ] 服务器：`curl -fsS http://127.0.0.1:8000/api/v1/readyz` 返回 200（表 + admin + storage）
- [ ] 服务器：`.next/static` 的 JS/CSS 返回 200（不是只看首页 200）
- [ ] 域名：A 记录 + ICP 备案 + 443/HTTPS 已配置（无域名可先 IP 演示）
- [ ] Compose：确认项目名/卷名（`docker volume ls | grep pgdata`），避免换目录启动后“库变空”
- [ ] 服务器：`systemctl status bugu-api` / `bugu-web` 正常
- [ ] Nginx：`/`、`/api/`、`/media/` 都能访问
- [ ] 手机 4G 访问一次，图片能打开
- [ ] 准备上一版 release，能 1 分钟内回滚
- [ ] 演示前把关键页面、示例图、评测报告本地备份

---

## 6. 一句话

**Mac 是工地，服务器是展台。**
在 Mac 上把东西造好、测好，再搬到服务器上跑；服务器不承担开发、构建和训练。
