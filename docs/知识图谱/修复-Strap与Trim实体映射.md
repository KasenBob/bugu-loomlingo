# 修复：教师语料肩带/花边实体类型（t136）

## 问题与根因

t133 的教师语料生成映射把肩带、花边放进了错误的训练实体：

| 标注属性 | 标注原文示例 | 修复前 | 修复后 |
|---|---|---|---|
| `strap`（肩带） | 固定 | `Feature` / `HAS_FEATURE`（被当成卖点） | `Strap` / `HAS_STRAP`（`Product --HAS_STRAP--> Strap`） |
| `lace`（花边） | 光面 | `Fabric` / `HAS_FABRIC`（被当成面料） | `Trim` / `HAS_TRIM`（`Product --HAS_TRIM--> Trim`） |

根因：`docs/知识图谱/ontology.json` 的 `extraction_training` 只有 Feature、Fabric，没有肩带/花边类型，`apps/api/app/services/kg_teacher.py` 的 `ATTRIBUTE_MAP` 只能借用错误类型。

## 修复内容

1. **ontology v0.2.1**（`docs/知识图谱/ontology.json`）
   - `extraction_training.entity_types` 8 → 10：新增 `Strap`、`Trim`；
   - `relation_types` 7 → 9：新增 `HAS_STRAP`、`HAS_TRIM`；
   - `node_types` 新增 `Strap`（肩带结构/类型：固定、可拆卸、交叉、无肩带）、`Trim`（花边/边饰/表面处理：蕾丝、网纱、光面、无痕冰丝），均 `training_only=true`；
   - `edge_types` 新增 `HAS_STRAP: Product -> Strap`、`HAS_TRIM: Product -> Trim`，均 `training_only=true`；
   - 生产图谱的 13 类核心节点、12 条核心边不变；schema_version 升至 0.2.1。
2. **教师映射**（`apps/api/app/services/kg_teacher.py`）
   - `strap → ("Strap", "HAS_STRAP")`；
   - `lace → ("Trim", "HAS_TRIM")`；
   - 其余 6 个属性映射不动；8 个属性标注选项不变。
3. **fallback 常量**（`apps/api/app/services/kg_text.py`）
   - 内置实体/关系/端点同步为 10 / 9，含 `Strap/Trim` 与两条新边，保证部署缺 docs 时校验仍一致。
4. **前端镜像**（`apps/web/src/lib/kg-data.ts`）
   - 实体/关系中英文标签、允许端点同步；`check-kg-data.mjs` 断言通过。
5. **文档/测试**
   - `docs/知识图谱/ontology.md`、`语料构造-后端.md`、`语料构造-教师生成后端.md`、`model/数据规范.md`、`model/模型卡.md` 同步；
   - `apps/api/tests/test_kg_teacher_corpus.py`：新增“固定→Strap/HAS_STRAP、蕾丝→Trim/HAS_TRIM”断言、`test_training_contract_declares_strap_and_trim`（ontology 与 fallback 双路径）；测试数 9→10。

## 重新生成验证

真实本地 DB，标注 `95cbe13f-f795-43b0-9307-c115df6dce63`，admin `force=true` 重新生成三种风格：

- `listing_short`、`detail_long`、`buyer_colloquial` 全部成功（无 warning/failed）；
- 3 条均为 `source=teacher_synthetic`、`split=train`、`teacher_model=deepseek-v4.1-flash`、`status=draft`；
- 每条实体中均有 `Strap`（原文“固定”）与 `Trim`（原文“光面”），关系集合含 `HAS_STRAP`、`HAS_TRIM`（另有 HAS_CRAFT/HAS_CUP/HAS_FABRIC/HAS_FEATURE/SUITABLE_FOR）；
- 覆盖前 1 条 `reviewed` 的 `listing_short` 与 2 条 `draft` 旧样本全部被 force 覆盖；按 force 语义重置为 draft、清空 `reviewer_id/reviewed_at`，需 reviewer 重新复核后才进入导出（未自动复核）。

复验命令（本地 API 目录）：

```bash
# 目标测试：16 passed
uv run pytest -q tests/test_kg_teacher_corpus.py tests/test_kg_text.py
# 独立测试库全量：291 passed
TEST_DATABASE_URL='postgresql+psycopg://bugu:bugu_dev@127.0.0.1:5432/bugu_t136_test' uv run pytest -q
# 静态检查
uv run ruff check app/services/kg_text.py app/services/kg_teacher.py tests/test_kg_teacher_corpus.py --select F,E9
git diff --check
node apps/web/scripts/check-kg-data.mjs
```

## 说明/限制

- 现有 150 条合成训练集文件未改（仍为旧 8/7 标签），本次只修教师生成与 ontology/契约；旧教师草稿已被 force 覆盖，未保留旧错误类型样本。
- 历史模型卡/训练报告中的 8/7 标签指标保留为历史结果；模型卡已注明 ontology v0.2.1 扩为 10/9，旧权重需按新 ontology 重训后才能识别 `Strap`/`Trim`。
- 训练脚本动态读取 ontology 标签，未改训练脚本；本次未重新训练模型。
