# P2-3/P3 修复：4733 合成残影与 /my 状态失败提示

日期：2026-12-14
范围：`apps/api/app/services/image_edit.py`、`apps/api/tests/test_image_edit.py`、`apps/web/src/app/my/page.tsx`。

## 1. 4733 composite 残影

### 复现
`4733-endpoint-fixed.png`（t40 版本）腰头左侧仍有小翅膀状蕾丝角，腰侧有细挂绳残影，商品上出现深蓝/橙色补丁（底图原商品从 mask 洞里透出）。

### 修法（只动 composite）
- 商品色约束收紧：深色商品距离阈值 58→50，暖色皮肤阴影 R-B 阈值 14→18；避免腰侧阴影进入 mask。
- 主行带：底图 mask 先 15px 开运算去细线，再 21px 闭运算 + 按行左右端点填实，消除内部大洞；贴图后仍保留 21px 开运算剪掉横向小翅膀。
- 贴合：身体剪影内缩 2%→4.5%，胯宽 97%→94%，腰头端点不再超出胯部剪影；源图底部裁切 4%→6%，去掉裆下垂片。
- 颜色：源图 alpha>32 的实体像素直接盖满，避免底图深蓝商品透出；深色商品向灰度拉 65%，压掉黑蕾丝棚拍蓝紫反光。
- 结果：`docs/evidence/women-panty/composite/4733-endpoint-fixed.png` 已更新；腰侧无明显翅膀/挂绳，无蓝色补丁，裆部无垂片。高腰 4734 仍在合成前 422，不生成图、不写库。

### 回归测试
`apps/api/tests/test_image_edit.py::test_target_mask_ignores_warm_skin_shadow_beside_dark_product`：
合成一张“中性深灰商品 + 紧贴左侧暖色阴影”的底图，断言 mask 左边界不越过商品、阴影像素为 0。没有这条约束时，4733 会重新出现腰侧翅膀。

## 2. /my workflow 失败提示

原逻辑：`getProductWorkflow` 单条失败被 `catch` 成 `null`，卡片没有 workflow 就显示“已保存”，用户误以为流程已保存。

修法：
- 新增 `workflowErrors: Record<string, boolean>`；单条失败单独标记，不影响其他记录和列表渲染。
- 卡片角标三态：有 workflow → 绿色“第 N 步 / 6”；失败 → 浅黄“流程状态加载失败，刷新重试”；其余 → 绿色“已保存”。
- 失败卡片仍可点击进入详情，列表不因单条 workflow 失败而空白。

## 3. 验证

- `cd apps/api && uv run pytest -q` → **166 passed**
- 目标 composite/mask 测试 → 6 passed
- 真实 4734 调用 → `JSONResponse 422`，修复前后图片数 8→8（不写库）
- `cd apps/web && pnpm exec tsc --noEmit` → 通过
- `pnpm lint` → 0 errors（2 个既有 warning）
- `pnpm build` → 成功（20/20 静态页）
- `git diff --check` → 通过

## 4. 已知边界

- 4733 为了彻底消掉底色透出，实体像素改为接近不透明，蕾丝孔洞纹理比 t36 离线版略平；属于可接受的 B−，优先保证无翅膀/垂片/偏色。
- 高腰/侧拼 4734 仍 422，不强行合成。
