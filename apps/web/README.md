# 布谷织译 · 前端（apps/web）

Next.js 16（App Router）+ React 19 + Tailwind CSS 4 + pnpm 的前端。当前版本覆盖三品类样衣六步流程、标注与复核、KG 训练语料、合规 2.0、评测与离线模型展示页。

## 启动

先按根 [README](../../README.md) 启动后端与依赖（API 默认 `http://127.0.0.1:8000`，本地 PostgreSQL/Redis 用根 `docker-compose.yml`）。

```bash
cd apps/web
pnpm install
pnpm dev        # http://127.0.0.1:3000
```

默认 API 地址走同源 `/api/v1`（由本地开发代理/Nginx 或环境变量配置）；可用 `NEXT_PUBLIC_API_BASE` 指定，构建生产时根据部署方式置空由 Nginx 同源转发。完整环境变量见仓库根 `.env.example` 与 `apps/api/README.md`。

## 检查命令

```bash
pnpm exec tsc --noEmit
pnpm lint
pnpm build
```

`pnpm build` 生成 standalone 产物并执行 `scripts/copy-standalone.mjs`；前端项目脚本在 `scripts/`（如 `check-kg-data.mjs`、`check-build-recovery.mjs`、`export-kg-model-data.py`）。

## 目录速览

- `src/app/`：页面路由——`/` 工作台、`/products` 与 `/products/[id]` 六步向导、`/my` 我的记录、`/label*` 标注与复核、`/kg-data*` 语料、`/eval*` 评测/教学页、`/lab/kg-model` 离线模型页、`/admin/users` 用户管理、`/login`、`/register`。
- `src/components/`：导航、通用组件与 `product-steps/` 六步组件、合规 2.0 修复对话框等。
- `src/lib/`：API 客户端、类型、权限/品类辅助、导出与离线模型静态数据（`kg-model-data.json` 等）。
- `scripts/`：数据构建/校验脚本。

## 文档入口

- 根 [README](../../README.md)：当前功能、角色、页面入口、启动/测试/部署。
- [docs/README.md](../../docs/README.md)：完整文档索引。
- [docs/系统功能设计.md](../../docs/系统功能设计.md)：当前产品、权限、数据模型、API 与边界。
- [docs/代码阅读指南.md](../../docs/代码阅读指南.md)：按请求链路阅读前端与后端。
- [docs/标注规范/学生标注与语料简明教程.md](../../docs/标注规范/学生标注与语料简明教程.md)：学生标注/语料 V2.0 教程。

## 注意

- 鉴权与权限判定以后端为准（`apps/api/app/auth.py`、`routes.py`、`kg_text_routes.py`）；前端导航限制在 `src/components/site-header.tsx`，不能只靠隐藏按钮控制权限。
- 不提交 `.env`、Token、密码、API Key 与上传文件；接口文档、合规 2.0 口径与部署状态以根 README / `docs/` 最新版为准。
