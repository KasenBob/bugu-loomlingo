#!/usr/bin/env bash
# 服务器端：从 GitHub Release 拉取产物、装依赖、切 current、重启、验收
# 用法：REPO=<owner>/<repo> deploy/pull-release.sh v0.1.0
set -euo pipefail

TAG="${1:-}"
REPO="${REPO:-}"
ROOT="${ROOT:-/opt/bugu}"
SERVICE_API="${SERVICE_API:-bugu-api}"
SERVICE_WEB="${SERVICE_WEB:-bugu-web}"
UV="${UV:-$HOME/.local/bin/uv}"

if [[ -z "$TAG" ]]; then
  echo "用法: REPO=<owner>/<repo> deploy/pull-release.sh v0.1.0" >&2
  exit 1
fi
if [[ -z "$REPO" ]]; then
  echo "先 export REPO=<owner>/<repo>" >&2
  exit 1
fi
if ! command -v gh >/dev/null 2>&1; then
  echo "缺少 gh，先安装并 gh auth login" >&2
  exit 1
fi

DEST="$ROOT/releases/$TAG"
if [[ -d "$DEST" ]]; then
  echo "$DEST 已存在；换版本号或手动删除" >&2
  exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "==> 1/5 下载 Release $TAG"
gh release download "$TAG" --repo "$REPO" \
  --pattern "bugu-*-$TAG.tar.gz" --dir "$TMP"

echo "==> 2/5 解压到 $DEST"
mkdir -p "$DEST/web" "$DEST/api"
tar -xzf "$TMP/bugu-web-$TAG.tar.gz" -C "$DEST/web"
tar -xzf "$TMP/bugu-api-$TAG.tar.gz" -C "$DEST/api"

echo "==> 3/5 安装 API 依赖"
(cd "$DEST/api" && "$UV" sync --frozen)

if [[ -f "$DEST/api/alembic.ini" ]]; then
  echo "==> 4/5 数据库迁移"
  (cd "$DEST/api" && "$UV" run alembic upgrade head)
else
  echo "==> 4/5 无 alembic.ini，跳过迁移"
fi

PREV="$(readlink -f "$ROOT/current" 2>/dev/null || true)"

echo "==> 5/5 切 current、重启、验收"
ln -sfn "$DEST" "$ROOT/current"
sudo systemctl restart "$SERVICE_API" "$SERVICE_WEB"
sudo systemctl reload nginx

sleep 2
if ! curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
  echo "API 健康检查失败，回滚" >&2
  if [[ -n "$PREV" ]]; then
    ln -sfn "$PREV" "$ROOT/current"
    sudo systemctl restart "$SERVICE_API" "$SERVICE_WEB"
  fi
  exit 1
fi
if ! curl -fsS -o /dev/null http://127.0.0.1:3000; then
  echo "Web 健康检查失败，回滚" >&2
  if [[ -n "$PREV" ]]; then
    ln -sfn "$PREV" "$ROOT/current"
    sudo systemctl restart "$SERVICE_API" "$SERVICE_WEB"
  fi
  exit 1
fi

echo "OK: $TAG 已上线"
echo "回滚：ln -sfn $PREV $ROOT/current && sudo systemctl restart $SERVICE_API $SERVICE_WEB"
