#!/usr/bin/env bash
# Mac 端：发布前检查 -> 构建 Web（内联 NEXT_PUBLIC_API_BASE=，同源 /api/v1）-> 打包 -> 打 tag -> push -> GitHub Release
# 用法：deploy/release.sh v0.1.0
#
# 安全约定：
#   * 脏工作区 / gh 未登录 / tag 已存在（本地或远端）都会在“打 tag 之前”退出，避免孤立 tag。
#   * 本地演练：DRY_RUN=1 ALLOW_DIRTY=1 deploy/release.sh v0.1.0
#     只构建、测试、打包并做产物断言，不创建 tag、不 push、不发 Release。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

TAG="${1:-}"
DRY_RUN="${DRY_RUN:-0}"
ALLOW_DIRTY="${ALLOW_DIRTY:-0}"

die() {
  echo "$*" >&2
  exit 1
}

if [[ -z "$TAG" ]]; then
  die "用法: deploy/release.sh v0.1.0"
fi

echo "==> 0/5 发布前检查"
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
if [[ "$BRANCH" == "HEAD" ]]; then
  die "当前是 detached HEAD，先切到要发布的分支"
fi

if [[ "$DRY_RUN" != "1" ]]; then
  if ! command -v gh >/dev/null 2>&1; then
    die "缺少 gh：brew install gh && gh auth login"
  fi
  if ! gh auth status >/dev/null 2>&1; then
    die "gh 未登录：先 gh auth login（现在退出，尚未打 tag，不会留下孤立 tag）"
  fi
  if ! gh repo view --json nameWithOwner >/dev/null 2>&1; then
    die "gh 无法访问当前仓库：检查 remote 与 token 权限（现在退出，尚未打 tag）"
  fi
fi

if [[ "$ALLOW_DIRTY" == "1" ]]; then
  echo "警告：ALLOW_DIRTY=1，跳过工作区检查（仅用于本地演练，正式发布不要用）" >&2
else
  DIRTY="$(git status --porcelain | grep -v '^?? \.release/' || true)"
  if [[ -n "$DIRTY" ]]; then
    die "工作区不干净，先 commit 再发版（否则 git archive 打出的包与 tag 不一致）：
$DIRTY"
  fi
fi

if git rev-parse -q --verify "refs/tags/$TAG" >/dev/null; then
  die "本地 tag $TAG 已存在，换一个版本号"
fi
if [[ "$DRY_RUN" != "1" ]]; then
  if git ls-remote --tags origin "refs/tags/$TAG" | grep -q .; then
    die "远端 tag $TAG 已存在，换一个版本号"
  fi
fi

echo "==> 1/5 构建 Web（NEXT_PUBLIC_API_BASE 置空，浏览器走同源 /api/v1，由 Nginx 反代）"
export NEXT_PUBLIC_API_BASE=""
export NEXT_TELEMETRY_DISABLED=1
if [[ -f pnpm-workspace.yaml ]]; then
  pnpm install --frozen-lockfile
  (cd apps/web && pnpm build)
else
  (cd apps/web && pnpm install --frozen-lockfile && pnpm build)
fi

if [[ ! -d apps/web/.next/static ]]; then
  die "构建产物缺少 apps/web/.next/static（检查 next.config 的 output: standalone）"
fi
if [[ ! -f apps/web/.next/standalone/server.js ]]; then
  die "构建产物缺少 apps/web/.next/standalone/server.js"
fi

# 客户端 chunk 里如果还有 127.0.0.1:8000，说明 NEXT_PUBLIC_API_BASE 没有内联成功，
# 线上浏览器会去请求用户自己的回环地址。
# 只看运行时代码：Source Map 里保留着源码中的回退字符串，属于误报。
BAD="$(grep -rIl '127\.0\.0\.1:8000' apps/web/.next/static apps/web/.next/server 2>/dev/null | grep -v '\.map$' || true)"
if [[ -n "$BAD" ]]; then
  echo "构建产物仍然回退到 127.0.0.1:8000，NEXT_PUBLIC_API_BASE 未生效：" >&2
  echo "$BAD" >&2
  exit 1
fi

echo "==> 2/5 后端依赖 + 测试"
(cd apps/api && uv sync --frozen)
if [[ "${SKIP_TESTS:-0}" != "1" ]]; then
  set +e
  (cd apps/api && uv run pytest -q)
  RC=$?
  set -e
  if [[ $RC -ne 0 ]]; then
    die "测试失败（rc=${RC}），停止发版"
  fi
fi

echo "==> 3/5 打产物（Web 包必须包含 .next/static + public）"
OUT="$ROOT/.release"
rm -rf "$OUT"
mkdir -p "$OUT"

STAGE="$(mktemp -d "${TMPDIR:-/tmp}/bugu-web-stage.XXXXXX")"
cleanup() { rm -rf "$STAGE"; }
trap cleanup EXIT

cp -R apps/web/.next/standalone/. "$STAGE/"
mkdir -p "$STAGE/.next"
cp -R apps/web/.next/static "$STAGE/.next/static"
if [[ -d apps/web/public ]]; then
  cp -R apps/web/public "$STAGE/public"
fi
tar -czf "$OUT/bugu-web-$TAG.tar.gz" -C "$STAGE" .
if ! tar -tzf "$OUT/bugu-web-$TAG.tar.gz" | grep -q '^\./\.next/static/'; then
  die "Web 包缺少 .next/static"
fi

git archive --format=tar.gz -o "$OUT/bugu-api-$TAG.tar.gz" HEAD:apps/api
if ! tar -tzf "$OUT/bugu-api-$TAG.tar.gz" | grep -qx 'scripts/init_db.py'; then
  die "API 包缺少 scripts/init_db.py（文件还没 commit？）"
fi

echo "产物："
ls -lh "$OUT"

if [[ "$DRY_RUN" == "1" ]]; then
  echo "DRY_RUN=1：已构建并打包，未打 tag、未 push、未创建 Release。"
  echo "产物在 ${OUT}，可用于本地空库演练："
  echo "  ROOT=/tmp/bugu-rehearsal ASSETS_DIR=$OUT deploy/pull-release.sh $TAG"
  exit 0
fi

echo "==> 4/5 打 tag 并推送"
git tag -a "$TAG" -m "release $TAG"
git push origin "$BRANCH"
git push origin "$TAG"

echo "==> 5/5 创建 GitHub Release"
if ! gh release create "$TAG" \
  "$OUT/bugu-web-$TAG.tar.gz" \
  "$OUT/bugu-api-$TAG.tar.gz" \
  --title "$TAG" \
  --notes "Release $TAG"; then
  # tag 已经推上去了；Release 失败时删掉远端/本地 tag，避免孤立 tag。
  echo "Release 创建失败，清理刚推送的 tag：" >&2
  echo "  git push origin :refs/tags/$TAG && git tag -d $TAG" >&2
  git push origin ":refs/tags/$TAG" || true
  git tag -d "$TAG" || true
  exit 1
fi

REPO_SLUG="$(gh repo view --json nameWithOwner -q .nameWithOwner)"
echo "完成：${TAG}（${REPO_SLUG}）"
echo "服务器执行：REPO=$REPO_SLUG deploy/pull-release.sh $TAG"
