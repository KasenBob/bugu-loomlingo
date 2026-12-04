#!/usr/bin/env bash
# Mac 端：打 tag、构建 Web、打包 API、发布 GitHub Release
# 用法：deploy/release.sh v0.1.0
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

TAG="${1:-}"
if [[ -z "$TAG" ]]; then
  echo "用法: deploy/release.sh v0.1.0" >&2
  exit 1
fi

if ! command -v gh >/dev/null 2>&1; then
  echo "缺少 gh：brew install gh && gh auth login" >&2
  exit 1
fi

DIRTY="$(git status --porcelain | grep -v '^?? \.release/' || true)"
if [[ -n "$DIRTY" ]]; then
  echo "工作区不干净，先 commit 再发版：" >&2
  echo "$DIRTY"
  exit 1
fi

if git rev-parse "$TAG" >/dev/null 2>&1; then
  echo "tag $TAG 已存在，换一个版本号" >&2
  exit 1
fi

echo "==> 1/4 安装依赖 + 构建 Web"
if [[ -f pnpm-workspace.yaml ]]; then
  pnpm install --frozen-lockfile
  (cd apps/web && pnpm build)
else
  (cd apps/web && pnpm install --frozen-lockfile && pnpm build)
fi

echo "==> 2/4 后端依赖 + 测试"
(cd apps/api && uv sync --frozen)
if [[ "${SKIP_TESTS:-0}" != "1" ]]; then
  set +e
  (cd apps/api && uv run pytest -q)
  RC=$?
  set -e
  # pytest 没收集到测试时返回 5，不算失败
  if [[ $RC -ne 0 && $RC -ne 5 ]]; then
    echo "测试失败，停止发版" >&2
    exit $RC
  fi
fi

echo "==> 3/4 打产物"
OUT="$ROOT/.release"
rm -rf "$OUT"
mkdir -p "$OUT"
tar -czf "$OUT/bugu-web-$TAG.tar.gz" -C apps/web/.next/standalone .
git archive --format=tar.gz -o "$OUT/bugu-api-$TAG.tar.gz" HEAD:apps/api

echo "==> 4/4 打 tag、push、发 Release"
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
git tag -a "$TAG" -m "release $TAG"
git push origin "$BRANCH"
git push origin "$TAG"
gh release create "$TAG" \
  "$OUT/bugu-web-$TAG.tar.gz" \
  "$OUT/bugu-api-$TAG.tar.gz" \
  --title "$TAG" \
  --notes "Release $TAG"

echo "完成：$TAG"
echo "服务器执行：REPO=<owner>/<repo> deploy/pull-release.sh $TAG"
