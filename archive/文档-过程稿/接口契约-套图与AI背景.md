# 接口契约：一次生成 5 张套图 + 1 张 AI 背景

> **状态：历史契约，已过时。** t51 已删除独立 `/products/{id}/backgrounds/generate` 与
> `/image-set/generate-with-background` 组合入口；`kind=background` 旧数据仅保留只读兼容，
> 不再新增。当前有效设计见 `docs/系统功能设计.md`（第 6 步 5 张标准套图，不生成 AI 背景）。
>
> 任务：t10；实现位置 `apps/api/app/routes.py:647`、`apps/api/app/schemas.py:253`。
> 目标：第 6 步“套图与导出”一次请求拿到 5 张标准套图与 1 张可选 AI 背景；
> AI 背景失败不能拖垮已经生成好的标准套图。

## 1. 端点

| 项目 | 值 |
| --- | --- |
| 方法 | `POST` |
| 路径 | `/api/v1/products/{product_id}/image-set/generate-with-background` |
| 鉴权 | 内容写角色：`admin` / `labeler` / `user`（`require_content_editor`） |
| 请求体 | 可省略；JSON 时见下表 |
| 成功状态 | `200 OK`（标准套图成功即 200，即使背景失败） |
| 响应 | `ImageSetWithBackgroundOut` |

### 请求字段

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| `generation_id` | `string \| null` | 否 | `null` | 指定文案版本；必须等于当前 `active_generation`，否则 409 |
| `scene` | `home \| commute \| resort \| studio` | 否 | `home` | AI 背景场景，透传给 `build_prompt` |

```json
{ "generation_id": "g_123", "scene": "resort" }
```

不传请求体等价于 `{ "generation_id": null, "scene": "home" }`。

### 响应字段

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `images` | `ProductImageOut[]` | 只含**本次新建**的图：成功 6 张（5 标准 + 1 背景），背景失败 5 张；不含历史上传图/旧背景 |
| `warning` | `string \| null` | 背景失败时固定为 `背景生成失败，已保留标准套图`，成功为 `null` |

`ProductImageOut` 沿用既有契约：`id / product_id / image_url / filename / kind / source / sort_order / created_at`。

成功示例（省略公共字段；示例为没有历史上传图时，背景 `sort_order` 为 5；
有上传图时它排在所有现有图片之后）：

```json
{
  "images": [
    { "kind": "main", "source": "generated", "sort_order": 0 },
    { "kind": "selling", "source": "generated", "sort_order": 1 },
    { "kind": "material", "source": "generated", "sort_order": 2 },
    { "kind": "size", "source": "generated", "sort_order": 3 },
    { "kind": "scene", "source": "generated", "sort_order": 4 },
    { "kind": "background", "source": "ai", "sort_order": 5 }
  ],
  "warning": null
}
```

背景失败示例：

```json
{
  "images": [
    { "kind": "main", "source": "generated", "sort_order": 0 },
    { "kind": "selling", "source": "generated", "sort_order": 1 },
    { "kind": "material", "source": "generated", "sort_order": 2 },
    { "kind": "size", "source": "generated", "sort_order": 3 },
    { "kind": "scene", "source": "generated", "sort_order": 4 }
  ],
  "warning": "背景生成失败，已保留标准套图"
}
```

## 2. 状态码与错误语义

| 状态码 | 场景 | `detail` 示例 |
| --- | --- | --- |
| 200 | 6 张成功；或 5 张成功 + 背景失败（warning） | — |
| 400 | 保留图 + 5 标准 + 1 背景会超过 20 张 | `套图最多 20 张（含 AI 背景），请先删除一些图片` |
| 401 | 未登录 / 凭证失效 | 由鉴权依赖统一返回 |
| 403 | 已登录但角色不是内容写角色 | 由角色依赖统一返回 |
| 404 | 样衣不存在；指定 `generation_id` 不存在或不属于该样衣；普通卖家访问他人样衣 | `样衣不存在` / `指定的文案不存在` |
| 409 | 没有 active 文案；指定版本不是 active；文案未确认；合规分不足 100 | 复用套图端点原有中文提示 |
| 422 | `scene` 不在四个枚举内等请求体校验失败 | FastAPI 统一校验错误 |

**AI 背景失败不会返回 502/500**：图像模型异常（未配置 Key、任务失败、超时）被收口为
`warning`，HTTP 仍为 200，因为 5 张标准套图已经提交成功。

## 3. 服务端流程与事务边界

```text
POST
 ├─ 校验样衣存在 + 归属（他人样衣按 404 处理）
 ├─ SELECT ... FOR UPDATE 锁样衣行
 ├─ 容量预检：kept + 6 <= 20（kept = 现有图 - 将被替换的 generated 行）
 ├─ 调用既有 generate_image_set：
 │    前置校验 → 内存渲染 5 张 → 写文件 → 插新行 → 删旧 generated 行
 │    → 上传图 sort_order 后移 → commit → 删旧文件
 ├─ 取 sort_order 最小的图作为原图 → build_prompt(scene, product)
 ├─ image_edit.generate_background（外部模型）
 │    ├─ 成功：写盘 → 插入 kind=background/source=ai → commit → 追加到 images
 │    └─ ImageEditError：不回滚、不删除 5 张标准图，只设置 warning
 └─ 200 返回 images + warning
```

关键点：

1. **两次提交**：标准套图先独立 `commit`，背景再单独 `commit`。这是“背景失败仍保留
   5 张”的实现基础；如果合成一个事务，背景异常会导致整批回滚。
2. **标准套图仍是原子替换**：渲染失败发生在写盘/删旧行之前，旧套图与旧文件保持可用。
3. **背景落盘复用** `_persist_background_image`（`routes.py:395`），与单独换背景端点
   共用 `kind=background`、`source=ai`、`sort_order=末尾` 的约定。
4. **原图选择**：标准套图落盘后，`sort_order` 最小的是新生成的主图，因此背景基于
   本次主图生成；若同排序存在历史图，则按 `created_at` 取最早者。
5. **并发**：预检前对样衣行加 `FOR UPDATE`；`generate_image_set` 内部对同一行再次
   加锁，同一事务内可重入，避免两个请求同时通过“还差 1 张”的容量检查。

## 4. 20 张上限公式

```text
kept    = 该样衣现有 ProductImage 数 - source == "generated" 的行数
allowed = kept + 5（标准套图） + 1（AI 背景） <= 20
```

- `generated` 行会被本次标准套图整体替换，所以预检先扣除，避免把“将被删掉的旧套图”
  重复计入。
- 上传图、历史 AI 背景都算 `kept`，因为它们不会被本次套图替换。
- 边界：14 张上传图 + 5 标准 + 1 背景 = 20，允许；15 张上传图 = 21，返回 400。
- 预检在生成前完成，不会出现“先写 5 张、到背景时才报超限”的半套结果。

## 5. 与旧接口的兼容

| 接口 | 状态 |
| --- | --- |
| `POST /products/{id}/image-set/generate` | 保持不变：仍返回 5 张 `ProductImage[]`，不含背景，不修改响应形状 |
| `POST /products/{id}/backgrounds/generate` | 保持不变：仍接收 `{scene, prompt?}`，返回单张 `ProductImage`（201），失败仍 502 |
| 数据库 | 无迁移；仍用 `ProductImage.kind/source/sort_order` 表达背景 |

组合端点内部复用标准套图端点函数，但不改变它的 HTTP 契约；单独背景端点提取了
`_persist_background_image` 辅助函数，URL、状态码、返回字段均未变。

## 6. 测试覆盖

| 测试 | 保护点 |
| --- | --- |
| `test_image_set_with_background_returns_six_images` | 成功返回 6 张，第 6 张 `kind=background/source=ai/sort_order=5`，文件落盘 |
| `test_image_set_with_background_failure_keeps_standard_set` | 背景抛 `ImageEditError` 时仍 200、5 张标准图已提交、warning 精确匹配 |
| `test_image_set_with_background_passes_scene` | `scene=resort` 原样进入 `build_prompt`；不传时默认 `home` |
| `test_image_set_with_background_rejects_over_twenty_images` | 15 张上传图 + 6 张新图 = 21，生成前 400，库中仍只有 15 张 |
| `test_image_set_with_background_allows_exactly_twenty_images` | 14 + 6 = 20 恰好允许，上限判断无多扣 |
| `test_standalone_background_endpoint_still_works` | 旧背景端点仍返回 201、`kind=background/source=ai`，文件名/排序不变 |

执行结果：`cd apps/api && uv run pytest -q` → **104 passed**（原 97 + 新增 7）。
