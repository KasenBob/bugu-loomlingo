#!/usr/bin/env bash
# 服务器端：下载 Release -> 解压校验 -> 装依赖 -> 初始化数据库（空库不再假绿）
#           -> 切 current -> 重启 -> 登录/静态资源/健康验收 -> 失败自动回滚
# 用法：REPO=<owner>/<repo> deploy/pull-release.sh v0.1.0
#
# 本地/离线演练（不创建 Release、不碰 systemd）：
#   ROOT=/tmp/bugu-rehearsal ASSETS_DIR=.release deploy/pull-release.sh v0.1.0
#   需要让 127.0.0.1:8000 / :3000 先指向 current 并运行；ENV_FILE 指向演练 .env。
set -euo pipefail

TAG="${1:-}"
REPO="${REPO:-}"
ROOT="${ROOT:-/opt/bugu}"
SERVICE_API="${SERVICE_API:-bugu-api}"
SERVICE_WEB="${SERVICE_WEB:-bugu-web}"
UV="${UV:-$HOME/.local/bin/uv}"
ENV_FILE="${ENV_FILE:-$ROOT/shared/.env}"
ASSETS_DIR="${ASSETS_DIR:-}"
CHECK_NGINX="${CHECK_NGINX:-1}"
API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3000}"
API_BASE="http://127.0.0.1:$API_PORT"
WEB_BASE="http://127.0.0.1:$WEB_PORT"

die() {
  echo "$*" >&2
  exit 1
}

if [[ -z "$TAG" ]]; then
  die "用法: REPO=<owner>/<repo> deploy/pull-release.sh v0.1.0"
fi

DEST="$ROOT/releases/$TAG"
if [[ -d "$DEST" ]]; then
  die "$DEST 已存在；换版本号或手动删除"
fi

# 数据库初始化、登录验收都要读服务器 .env；先加载，任何语法错误都会在切换前退出。
if [[ -f "$ENV_FILE" ]]; then
  # shellcheck disable=SC1090
  set -a
  . "$ENV_FILE"
  set +a
else
  echo "警告：$ENV_FILE 不存在，init_db 与登录验收可能失败" >&2
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "==> 1/6 获取发布包 $TAG"
if [[ -n "$ASSETS_DIR" ]]; then
  [[ -f "$ASSETS_DIR/bugu-web-$TAG.tar.gz" ]] || die "缺少 $ASSETS_DIR/bugu-web-$TAG.tar.gz"
  [[ -f "$ASSETS_DIR/bugu-api-$TAG.tar.gz" ]] || die "缺少 $ASSETS_DIR/bugu-api-$TAG.tar.gz"
  cp "$ASSETS_DIR/bugu-web-$TAG.tar.gz" "$ASSETS_DIR/bugu-api-$TAG.tar.gz" "$TMP/"
  echo "（ASSETS_DIR 模式：使用本地发布包，不访问 GitHub）"
else
  [[ -n "$REPO" ]] || die "先 export REPO=<owner>/<repo>"
  command -v gh >/dev/null 2>&1 || die "缺少 gh，先安装并 gh auth login"
  gh auth status >/dev/null 2>&1 || die "gh 未登录：gh auth login（Contents: Read）"
  gh release download "$TAG" --repo "$REPO" \
    --pattern "bugu-*-$TAG.tar.gz" --dir "$TMP"
fi
[[ -s "$TMP/bugu-web-$TAG.tar.gz" ]] || die "Web 发布包为空或不存在"
[[ -s "$TMP/bugu-api-$TAG.tar.gz" ]] || die "API 发布包为空或不存在"

echo "==> 2/6 解压并校验产物"
mkdir -p "$DEST/web" "$DEST/api"
tar -xzf "$TMP/bugu-web-$TAG.tar.gz" -C "$DEST/web"
tar -xzf "$TMP/bugu-api-$TAG.tar.gz" -C "$DEST/api"

[[ -f "$DEST/web/server.js" ]] || die "Web 包缺少 server.js"
[[ -d "$DEST/web/.next/static" ]] || die "Web 包缺少 .next/static（旧版 release.sh 的产物，CSS/JS 会 404）"
[[ -f "$DEST/api/scripts/init_db.py" ]] || die "API 包缺少 scripts/init_db.py，无法初始化空库"
if [[ -d "$DEST/web/public" ]]; then
  echo "Web public/ 已包含"
fi

echo "==> 3/6 安装 API 依赖"
(cd "$DEST/api" && "$UV" sync --frozen)

if [[ -f "$DEST/api/alembic.ini" ]]; then
  echo "==> 4/6 数据库迁移（alembic）"
  (cd "$DEST/api" && "$UV" run alembic upgrade head) || die "alembic 迁移失败，未切换 current"
else
  echo "==> 4/6 初始化空库（python -m scripts.init_db）"
  # 必须用模块方式：scripts 目录在 api 根下，python scripts/init_db.py 会找不到 app 包。
  # 幂等；失败说明连不上库或建表失败，此时绝不能切 current。
  (cd "$DEST/api" && "$UV" run python -m scripts.init_db) || die "初始化数据库失败，未切换 current"
fi

PREV="$(readlink -f "$ROOT/current" 2>/dev/null || true)"
ROLLED_BACK=0

rollback() {
  [[ "$ROLLED_BACK" == "1" ]] && return 0
  ROLLED_BACK=1
  echo "回滚到 ${PREV:-<无上一个 release>}" >&2
  if [[ -n "$PREV" ]]; then
    ln -sfn "$PREV" "$ROOT/current"
    sudo systemctl restart "$SERVICE_API" "$SERVICE_WEB" || true
    if [[ "$CHECK_NGINX" == "1" ]]; then
      sudo systemctl reload nginx || true
    fi
    for _ in {1..20}; do
      if curl -fsS -o /dev/null "$API_BASE/api/v1/readyz" 2>/dev/null; then
        echo "已回滚并恢复服务：$PREV" >&2
        return 0
      fi
      sleep 1
    done
    echo "回滚后 /readyz 仍未通过，需人工检查 journalctl -u $SERVICE_API" >&2
  else
    echo "没有上一个 release，需人工处理：$DEST" >&2
  fi
}

fail() {
  echo "$*" >&2
  rollback
  exit 1
}

echo "==> 5/6 切 current、重启"
ln -sfn "$DEST" "$ROOT/current"
sudo systemctl restart "$SERVICE_API" "$SERVICE_WEB"
if [[ "$CHECK_NGINX" == "1" ]]; then
  sudo systemctl reload nginx
fi

echo "==> 6/6 验收：表/admin(/readyz) + health + 登录 + 静态资源"
for i in {1..30}; do
  if curl -fsS -o /dev/null "$API_BASE/api/v1/readyz" 2>/dev/null; then
    break
  fi
  if [[ "$i" == "30" ]]; then
    fail "API 未就绪（/readyz 非 200：空库、缺表、缺 admin 或 storage 不可写）"
  fi
  sleep 1
done

curl -fsS -o /dev/null "$API_BASE/api/v1/health" || fail "API /api/v1/health 失败"
if [[ "$CHECK_NGINX" == "1" ]]; then
  curl -fsS -o /dev/null "http://127.0.0.1/api/v1/health" || fail "Nginx /api/ 代理失败"
fi

# 真实登录：空库/密码不一致时这里会 401/500，而不是带着坏服务上线。
ADMIN_USER="${ADMIN_USERNAME:-admin}"
[[ -n "${ADMIN_PASSWORD:-}" ]] || fail "缺少 ADMIN_PASSWORD（${ENV_FILE}），无法做登录验收"
LOGIN_JSON="$(python3 -c 'import json, sys; print(json.dumps({"username": sys.argv[1], "password": sys.argv[2]}))' "$ADMIN_USER" "$ADMIN_PASSWORD")"
LOGIN_RESP="$(curl -sS -X POST "$API_BASE/api/v1/auth/login" \
  -H 'Content-Type: application/json' -d "$LOGIN_JSON" \
  -w $'\n%{http_code}')" || fail "登录接口调用失败（/api/v1/auth/login 不可达）"
LOGIN_CODE="${LOGIN_RESP##*$'\n'}"
LOGIN_BODY="${LOGIN_RESP%$'\n'*}"
[[ "$LOGIN_CODE" == "200" ]] || fail "登录失败（HTTP ${LOGIN_CODE}）：空库、admin 未创建或 ADMIN_PASSWORD 不一致。响应：$(printf '%s' "$LOGIN_BODY" | head -c 200)"
TOKEN="$(printf '%s' "$LOGIN_BODY" | python3 -c 'import json, sys; print(json.load(sys.stdin).get("access_token", ""))' || true)"
[[ -n "$TOKEN" ]] || fail "登录未返回 access_token（空库、admin 未创建或密码不一致）"

# 静态资源：只检查首页 200 不够，CSS/JS 404 时页面同样是 200。
STATIC_DIR="$DEST/web/.next/static"
ASSET_JS="$(cd "$DEST/web" && find "$STATIC_DIR" -type f -name '*.js' | head -n 1)"
ASSET_CSS="$(cd "$DEST/web" && find "$STATIC_DIR" -type f -name '*.css' | head -n 1)"
[[ -n "$ASSET_JS" ]] || fail "发布包 .next/static 里没有 JS"
[[ -n "$ASSET_CSS" ]] || fail "发布包 .next/static 里没有 CSS"
curl -fsS -o /dev/null "$WEB_BASE/_next/static/${ASSET_JS#"$STATIC_DIR"/}" || fail "静态 JS 404"
curl -fsS -o /dev/null "$WEB_BASE/_next/static/${ASSET_CSS#"$STATIC_DIR"/}" || fail "静态 CSS 404"
curl -fsS -o /dev/null "$WEB_BASE/" || fail "Web 首页失败"

echo "OK: $TAG 已上线并通过验收"
if [[ -n "$PREV" ]]; then
  echo "回滚：ln -sfn $PREV $ROOT/current && sudo systemctl restart $SERVICE_API $SERVICE_WEB"
fi
echo "注意：数据库结构和数据不会随 release 回滚；回滚前先 pg_dump（见 部署手册 3.7）。"
