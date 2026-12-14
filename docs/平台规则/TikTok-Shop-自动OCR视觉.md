# TikTok Shop 自动 OCR / 视觉分析（t94）

> 目标：把 TikTok 的 OCR / IMAGE / IP 类规则从“只能人工粘贴”升级为“主图可自动取证、人工可覆盖、失败不伪造”。平台层继续保持 advisory，不切硬闸门。

## 1. 交付

- 新服务：`apps/api/app/services/auto_evidence.py`
- 新接口：`POST /api/v1/products/{id}/auto-evidence`
- 新响应模型：`apps/api/app/schemas.py` → `AutoEvidenceRequest` / `AutoEvidenceOut`
- 平台规则接入：`apps/api/app/services/platform_rules.py`
- 识别联动：`apps/api/app/routes.py` 的 `recognize_product` 成功后后台 best-effort 触发
- 测试：`apps/api/tests/test_auto_evidence.py`（8 个用例）
- 规则版本：沿用 `tiktok-1.4.0-2026-12-14`（自动证据只补齐既有 `image.ocr_text` / `image.visual_analysis` 数据源，不新增 rule_id）

## 2. 自动证据服务

### 2.1 输入与输出

输入：
- `Product.image_url` 作为主图；
- 可选 `image_urls`（最多 4 张）作为细节图；不传时取该商品 `source=upload & kind=upload` 的前 2 张手工上传图。

输出（同时写入 `Product.visual_analysis`，高置信结果写回 `Product.ocr_text`）：

| 字段 | 说明 |
| --- | --- |
| `ocr_text` | 图中可见文字：品牌/logo、成分标、洗标、尺码、原产地、认证、水印等 |
| `visual_analysis` | 归一化后的视觉 feature：logo、水印、暴露/透明、蕾丝、背景、商品占比、多角度、模糊/遮挡、认证标识、图案等；并带 source/model/prompt_version/confidence/usable/analyzed_at/evidence/cache_key |
| `confidence` | 模型返回的整体置信度（0–1） |
| `source` | 固定 `ai` |
| `evidence` | 每张输入图 `{image_url, role, mtime_ns, mtime, size_bytes, source}`，回答“哪张图” |
| `usable` | `confidence >= 0.65`；低于阈值时平台规则按 missing/skipped 处理 |
| `cached` | 是否命中缓存 |
| `manual_overridden` | 是否因已有手工 `ocr_text` 而未覆盖 |

### 2.2 Qwen 调用

- 复用现有 `DASHSCOPE_API_KEY` 和 `qwen_vl_base_url / qwen_vl_model`（与识别同 key，独立 prompt）。
- Prompt 要求模型返回严格 JSON：`ocr_text`、`confidence`、`visual_analysis`、`summary`；明确“看不清/没有就留 null，禁止猜测”。
- 图片先缩放至长边 1280 的 JPEG data URL（透明图铺白），失败不重试，避免重复扣费。
- 无 Key、网络失败、HTTP 错误、JSON 解析失败 → `AutoEvidenceError`；接口层统一 **502**，不写库、不伪造空 pass。

### 2.3 缓存与手工回退

- 缓存键：`sha256(prompt_version + qwen_vl_model + 每张图(image_url, mtime_ns, size_bytes))`，存在 `Product.visual_analysis["cache_key"]`。
- 同一 `image_url + mtime` 再次调用直接返回 `cached=true`，不再请求模型。
- 写回规则：
  - `visual_analysis` 每次成功自动更新；
  - `ocr_text` 仅当为空或等于上一份自动 OCR 时才覆盖；手工输入永远保留 → `manual_overridden=true`。
  - 失败/无 Key 不改动已有字段。

### 2.4 权限

- `POST /api/v1/products/{id}/auto-evidence`：
  - admin / labeler：允许；
  - 普通卖家 `owner_id == 当前用户`：允许；
  - 普通卖家访问他人样衣：**403**；
  - 样衣不存在：404；
  - 无 Key / 模型失败：502。

### 2.5 识别后自动触发

- `POST /products/{id}/recognize` 成功后通过 FastAPI `BackgroundTasks` 排队 `run_auto_evidence_for_product(product_id)`；
- 后台使用独立 DB session；任何异常只记日志，不阻塞识别响应；
- 无 Key / 超时 / 失败时 `ocr_text`、`visual_analysis` 保持原值（空或手工值）。

## 3. 平台规则接入

`platform_rules.py` 的数据源解析改为：

- `image.ocr_text`：
  - 高置信自动 OCR（`source=ai` 且 `confidence >= 0.65`）可用；
  - 若存在与自动 OCR 不同的手工 `Product.ocr_text`，优先手工；
  - 低置信自动结果不参与规则（missing/skipped），不当作官方通过。
- `image.visual_analysis`：仅 `source=ai` 且置信度达标时可用；手工 dict 仍保留但不会伪造自动视觉结论。
- 新增判定：
  - `image_visual_rules`：背景、商品占比、正面完整、未裁切、彩色、高清、不同角度/不重复角度；缺 feature → skipped（不猜 pass）。
  - `image_content_rules`：logo/水印/暴露/透明/模糊/遮挡/误导性对比等；命中 → hit，全部明确 false → pass，任一未观测 → skipped。
  - `cross_field_consistency`：`consistent_with_listing` 明确 false → hit，true → pass，缺失 → skipped。
  - `ip_infringement`（IP-001）：自动发现 logo / OCR 品牌文本且无授权文件 → high；有授权则继续走文本违规词检查。
- 自动结果只作为“更及时发现风险”的证据，不替代官方审核结论；平台分仍是 advisory，导出闸门保持 t78 规则不变。

## 4. 测试

新增 `tests/test_auto_evidence.py`：
- mock Qwen 返回 OCR、logo、水印、暴露、成分、原产地 → 落库与响应结构；
- 同图第二次调用命中缓存（模型只调 1 次）；
- 无 Key → 502 且不写 `ocr_text` / `visual_analysis`；
- owner / admin 可调用，非 owner 普通卖家 403；
- 已有手工 OCR 时保留手工值并 `manual_overridden=true`；
- 低置信自动 logo 不触发 IP-001 high（skipped，不伪造）；
- 高置信自动 logo/水印触发 IP-001 high、IMAGE 视觉规则可评估；
- recognize 成功排队后台自动证据任务。

验证命令：

```bash
cd apps/api
uv run pytest -q
```

结果：**229 passed**（原有 221 + 新增 8），2 个既有第三方弃用警告。

## 5. 已知边界

- 自动 OCR/视觉分析是 advisory 证据，不能替代 TikTok 官方审核；低置信/模型未观测字段一律 skipped，前端需显示“人工补充/人工复核”。
- `video.visual_analysis` 本次不自动采集，保持原数据契约的 skipped/manual 语义。
- Qwen 返回的特征名做了兼容别名归一化，但模型仍可能漏字段；漏字段不会默认 false/pass。
- 真实 Qwen 调用依赖根 `.env` 的 `DASHSCOPE_API_KEY`，无 Key 时接口明确 502 而不降级成假结果。
