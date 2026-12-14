# 后端：移除 AI 背景组合入口，保留 5 张套图与长图导出

> **状态：历史记录（t28）。** 文中“独立 `/backgrounds/generate` 仍保留”只描述当时状态；
> t51 已把它连同 `generate_background/build_prompt/SCENES` 一起删除，旧 `kind=background`
> 数据仅只读兼容、不再新增。当前第 6 步见 `docs/系统功能设计.md`。

> 任务：t28 · 配合前端第 6 步收敛
> 结论：组合端点 `POST /products/{id}/image-set/generate-with-background` 已下线；
> 标准套图、独立换背景端点、长图与两种 ZIP 导出保持可用。

## 1. 改动范围

| 文件 | 改动 |
|---|---|
| `apps/api/app/routes.py` | 删除组合路由与 `BACKGROUND_FAILED_WARNING`；更新路由地图/事务说明；标准套图 docstring 明确“不生成背景、不读取 scene” |
| `apps/api/app/schemas.py` | 删除 `ImageSetWithBackgroundRequest`、`ImageSetWithBackgroundOut`；`ImageSetRequest` 不再声明 `scene`，并说明 Pydantic 忽略旧字段 |
| `apps/api/app/services/export.py` | ZIP 内长图文件名由 `images/detail-page.png` 改为 `images/long-image.png`，套图包与完整素材包保持一致 |
| `apps/api/app/services/detail_page.py` | 同步注释中的 ZIP 文件名 |
| `apps/api/tests/test_api_integration.py` | 删除组合接口 4 个旧用例；新增“只生成 5 张”“组合端点 404”“标准套图 20 张容量”“套图 ZIP 含 long-image” |
| `apps/api/tests/test_export.py` | 详情长图断言改为 `images/long-image.png` |
| `README.md` | API 表明确标准套图不生成背景、两种 ZIP 均含 `images/long-image.png` |

## 2. 端点契约

### 2.1 已下线

```text
POST /api/v1/products/{product_id}/image-set/generate-with-background
```

- 路由、请求/响应 schema、组合事务逻辑、固定 warning 常量、对应测试全部删除。
- 现在请求该路径返回 **404**（不再返回 200/405，也不会先落 5 张再失败）。
- 旧的组合契约文档 `docs/接口契约-套图与AI背景.md` 是历史记录，不再代表当前 API。

### 2.2 保留

```text
POST /api/v1/products/{product_id}/image-set/generate
```

- 仍按 active、已确认、合规 100 分的前置顺序校验，仍对 product 行加锁。
- 只生成并落库 5 张：`main / selling / material / size / scene`，**不生成 background**。
- 20 张容量规则简化为“保留图 + 5 ≤ 20”，不再为背景预留第 6 张。
- 请求体不再声明 `scene`；旧前端继续传 `{"scene":"home"}` 时 Pydantic 忽略，不会 422。

```text
GET  /api/v1/products/{product_id}/long-image.png
POST /api/v1/generations/{generation_id}/export
GET  /api/v1/products/{product_id}/images/export
```

- 长图接口仍按 `sort_order` 现场拼接，不依赖前端先点“生成长图”。
- 两个导出接口都在服务端生成/复用长图，放进 ZIP 的 `images/long-image.png`。
- `generations/{id}/export` 在没有套图时回退到详情页长图，仍保证 `images/long-image.png` 存在（生成失败才跳过）。

### 2.3 当时保留、t51 已删除（历史）

```text
POST /api/v1/products/{product_id}/backgrounds/generate   # 已下线，现在 404
```

- t28 时它是独立“只换一张背景”的底层端点，为兼容旧调用保留；
- t51 在删除组合入口后继续清理死代码，已经把它、`BackgroundGenerateRequest`、
  `image_edit.generate_background/build_prompt/SCENES` 一并删除；
- 只有历史 `kind=background` 图片数据仍可读（图库/导出过滤掉，不再新增）；
- AI 模特 `model-image/*` 与商品保真合成 `model-image/composite` 完全未改动。

## 3. 长图为什么不再依赖前端

旧流程里前端可能先请求 `/long-image.png`，再把结果传给导出；现在导出接口自己调用
`build_ordered_long_image(product, images)`，失败时回退 `build_detail_page(...)`，
所以脚本、curl、外部客户端直接 `POST /export` 也能拿到完整素材包。

ZIP 内统一文件名：

```text
images/long-image.png
```

这替代了旧的 `images/detail-page.png`；`upload-guide.md`、`README.txt` 与 manifest
中的文件清单同步更新。

## 4. 验证

```bash
cd apps/api
uv run pytest -q
```

结果：

```text
132 passed, 2 warnings in 17.00s
```

关键新增/调整用例：

| 用例 | 断言 |
|---|---|
| `test_image_set_generate_returns_only_five_standard_images` | 标准端点只返回 5 张，kind 无 background，DB 只有 5 行 generated；请求带旧 `scene` 仍 200 |
| `test_image_set_with_background_endpoint_is_removed` | 组合路径返回 404 |
| `test_image_set_generate_enforces_twenty_image_capacity` | 16 张上传图时 400；删到 15 张后 15+5=20 成功 |
| `test_product_image_export_contains_long_image` | `images/export` 的 ZIP 含 `images/long-image.png` 且为 PNG |
| `test_export_contains_long_image_png` | 完整素材包含 `images/long-image.png` |
| `test_batch_generation_and_export_require_previous_steps` | 完整导出 ZIP 与 upload-guide 均含 `images/long-image.png` |
| `test_standalone_background_endpoint_still_works` | 独立背景端点未被误删 |

## 5. 集成注意

- 前端 `apps/web/src/lib/api.ts` 仍有 `generateImageSetWithBackground` 调用；前端收敛任务
  必须改为调用标准 `/image-set/generate`，否则页面会收到 404。
- 数据无需迁移：`background` 是 `kind` 字符串，历史背景图仍可展示/排序/导出。
- `ImageSetRequest.content` 是旧客户端遗留字段，服务端继续忽略；本次未删除，避免旧请求 422。
