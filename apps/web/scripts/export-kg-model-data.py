#!/usr/bin/env python3
"""把 t123 的离线 KG 抽取实验产物导出成前端静态 JSON。

用途：/lab/kg-model 只展示静态事实，构建和运行时都不加载模型。
输入（仓库根目录下）：
  - apps/api/scripts/kg/assets/model/metrics.json
  - apps/api/scripts/kg/assets/model/predictions_test.jsonl
  - apps/api/scripts/kg/assets/model/dataset/{train,dev,test}.jsonl
  - models/kg-extractor/{ner,relation}/model.safetensors（只读文件头统计参数量/哈希）
输出：
  - apps/web/src/lib/kg-model-data.json

注意：
  - 不改训练数据，不把 test 标签写回训练/选模；
  - 页面展示的错误分析是对 error_cases.md 的人工归类，样例为固定挑选的 3 条；
  - 权重不进 Git，本脚本只读取本地权重；页面构建不执行本脚本。
"""

from __future__ import annotations

import hashlib
import json
import math
import struct
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
MODEL_DIR = ROOT / "apps" / "api" / "scripts" / "kg" / "assets" / "model"
MODEL_REL = "apps/api/scripts/kg/assets/model"
DATASET_DIR = MODEL_DIR / "dataset"
WEIGHTS_DIR = ROOT / "models" / "kg-extractor"
OUTPUT = ROOT / "apps" / "web" / "src" / "lib" / "kg-model-data.json"

# 页面展示顺序与中文名；与 ontology v0.2.0 的 extraction_training 层一致。
ENTITY_LABELS = {
    "Product": "商品/品类",
    "Craft": "工艺",
    "Cup": "杯型",
    "Fabric": "面料",
    "Feature": "特征/卖点",
    "Scenario": "适用场景",
    "Fit": "版型",
    "Gusset": "裆部/囊袋",
}
RELATION_LABELS = {
    "HAS_CRAFT": "工艺",
    "HAS_CUP": "杯型",
    "HAS_FABRIC": "面料",
    "HAS_FEATURE": "特征/卖点",
    "HAS_FIT": "版型",
    "HAS_GUSSET": "裆部/囊袋",
    "SUITABLE_FOR": "适用场景",
}

# 从 30 条 test 预测里固定挑 3 条：1 条全对 + 2 条典型错误。
SAMPLE_IDS = [
    "kg-test-men-001-b",
    "kg-test-aug-04",
    "kg-test-bra-001-a",
]
SAMPLE_NOTES = {
    "kg-test-men-001-b": "实体全对；「不是高腰款」中的「高腰」应为 HAS_FIT（gold 标 negated=true），模型误判为 HAS_FEATURE。",
    "kg-test-aug-04": "「混纺」被切成「纺」误判为 Fabric，并级联出一条多余的 HAS_FABRIC 关系。",
    "kg-test-bra-001-a": "正常样例：7 个关系与全部实体均与真值一致。",
}


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def count_safetensors_parameters(path: Path) -> tuple[int, int]:
    """只读 safetensors 头，不加载权重；返回 (参数量, 张量数)。"""
    with path.open("rb") as handle:
        header_len = struct.unpack("<Q", handle.read(8))[0]
        header = json.loads(handle.read(header_len))
    params = 0
    tensors = 0
    for name, spec in header.items():
        if name == "__metadata__":
            continue
        shape = spec.get("shape", [])
        params += math.prod(int(dim) for dim in shape)
        tensors += 1
    return params, tensors


def micro(source: dict) -> dict:
    keys = ("precision", "recall", "f1", "correct", "predicted", "gold")
    return {key: source[key] for key in keys}


def breakdown(block: dict, order: list[str], labels: dict[str, str]) -> list[dict]:
    per_type = block["per_type"]
    rows = []
    for name in order:
        item = per_type.get(name)
        if item is None:
            raise ValueError(f"metrics.json 缺少类型 {name}")
        rows.append(
            {
                "type": name,
                "label": labels.get(name, name),
                **micro(item),
            }
        )
    return rows


def entity_key(entity: dict) -> tuple:
    return (entity["start"], entity["end"], entity["type"])


def relation_key(relation: dict) -> tuple:
    # 与 t123 指标口径一致：比较头/尾 span+type 与关系类型，negated 不参与匹配。
    head, tail = relation["head"], relation["tail"]
    return (
        head["start"],
        head["end"],
        head["type"],
        relation["relation"],
        tail["start"],
        tail["end"],
        tail["type"],
    )


def annotate_entities(entities: list[dict], other_keys: set[tuple]) -> list[dict]:
    return [
        {
            "start": entity["start"],
            "end": entity["end"],
            "type": entity["type"],
            "text": entity["text"],
            "matched": entity_key(entity) in other_keys,
        }
        for entity in entities
    ]


def annotate_relations(relations: list[dict], other_keys: set[tuple]) -> list[dict]:
    rows = []
    for relation in relations:
        rows.append(
            {
                "head": relation["head"],
                "relation": relation["relation"],
                "tail": relation["tail"],
                "negated": bool(relation.get("negated", False)),
                "matched": relation_key(relation) in other_keys,
            }
        )
    return rows


def build_samples(rows: list[dict]) -> list[dict]:
    by_id = {row["id"]: row for row in rows}
    samples = []
    for index, sample_id in enumerate(SAMPLE_IDS, start=1):
        row = by_id.get(sample_id)
        if row is None:
            raise ValueError(f"predictions_test.jsonl 缺少样例 {sample_id}")

        gold_entity_keys = {entity_key(item) for item in row["gold_entities"]}
        pred_entity_keys = {entity_key(item) for item in row["pred_entities"]}
        gold_relation_keys = {relation_key(item) for item in row["gold_relations"]}
        pred_relation_keys = {relation_key(item) for item in row["pred_relations"]}

        gold_entities = annotate_entities(row["gold_entities"], pred_entity_keys)
        pred_entities = annotate_entities(row["pred_entities"], gold_entity_keys)
        gold_relations = annotate_relations(row["gold_relations"], pred_relation_keys)
        pred_relations = annotate_relations(row["pred_relations"], gold_relation_keys)

        entity_correct = gold_entity_keys == pred_entity_keys
        relation_correct = gold_relation_keys == pred_relation_keys
        samples.append(
            {
                "index": index,
                "id": sample_id,
                "text": row["text"],
                "goldEntities": gold_entities,
                "predEntities": pred_entities,
                "goldRelations": gold_relations,
                "predRelations": pred_relations,
                "entityCorrect": entity_correct,
                "relationCorrect": relation_correct,
                "entityMissing": len(gold_entity_keys - pred_entity_keys),
                "entityExtra": len(pred_entity_keys - gold_entity_keys),
                "relationMissing": len(gold_relation_keys - pred_relation_keys),
                "relationExtra": len(pred_relation_keys - gold_relation_keys),
                "note": SAMPLE_NOTES.get(sample_id, ""),
            }
        )
    return samples


def main() -> None:
    metrics = load_json(MODEL_DIR / "metrics.json")
    predictions = load_jsonl(MODEL_DIR / "predictions_test.jsonl")
    if len(predictions) != 30:
        raise ValueError(f"predictions_test.jsonl 应为 30 行，实际 {len(predictions)}")

    dataset_splits = []
    for split in ("train", "dev", "test"):
        rows = load_jsonl(DATASET_DIR / f"{split}.jsonl")
        source_counts = Counter(row.get("source") for row in rows)
        dataset_splits.append(
            {
                "split": split,
                "samples": len(rows),
                "products": len({row.get("product_id") for row in rows}),
                "synthetic": source_counts.get("synthetic", 0),
                "augmented": source_counts.get("augmented", 0),
                "real": source_counts.get("real", 0),
            }
        )

    entity_error_rows = 0
    relation_error_rows = 0
    for row in predictions:
        if {entity_key(item) for item in row["gold_entities"]} != {
            entity_key(item) for item in row["pred_entities"]
        }:
            entity_error_rows += 1
        if {relation_key(item) for item in row["gold_relations"]} != {
            relation_key(item) for item in row["pred_relations"]
        }:
            relation_error_rows += 1

    entity_weights_path = WEIGHTS_DIR / "ner" / "model.safetensors"
    relation_weights_path = WEIGHTS_DIR / "relation" / "model.safetensors"
    entity_params, entity_tensors = count_safetensors_parameters(entity_weights_path)
    relation_params, relation_tensors = count_safetensors_parameters(relation_weights_path)

    def weight_entry(name: str, relative_path: str, path: Path, params: int, tensors: int) -> dict:
        return {
            "name": name,
            "path": relative_path,
            "bytes": path.stat().st_size,
            "sha256": sha256_file(path),
            "parameters": params,
            "tensors": tensors,
        }

    entity_order = metrics["ontology"]["entity_types"]
    relation_order = metrics["ontology"]["relation_types"]

    output = {
        "meta": {
            "experiment": metrics["experiment"],
            "title": "KG 自训模型（离线实验）",
            "generatedFrom": f"t123 / {MODEL_REL}",
            "finishedAt": metrics["runtime"]["finished_at"],
            "notice": metrics["notice"],
        },
        "model": {
            "backbone": metrics["model"]["backbone"],
            "entityTask": "字符级 BIO 序列标注（17 标签）",
            "relationTask": "序列分类（7 种关系 + NONE）",
            "device": "Apple M4 / MPS",
            "randomSeed": metrics["model"]["random_seed"],
            "trainSeconds": metrics["runtime"]["train_seconds"],
            "finishedAt": metrics["runtime"]["finished_at"],
            "nerEpochs": metrics["model"]["hyperparams"]["ner_epochs"],
            "relationEpochs": metrics["model"]["hyperparams"]["relation_epochs"],
            "nerBestEpoch": metrics["selection"]["ner_best_epoch"],
            "relationBestEpoch": metrics["selection"]["relation_best_epoch"],
            "learnRate": metrics["model"]["hyperparams"]["lr"],
            "batchSize": metrics["model"]["hyperparams"]["batch_size"],
            "maxLength": metrics["model"]["hyperparams"]["max_length"],
            "weightDecay": metrics["model"]["hyperparams"]["weight_decay"],
            "parameters": {
                "entity": entity_params,
                "relation": relation_params,
                "total": entity_params + relation_params,
            },
            "weightsDir": "models/kg-extractor/",
            "weights": [
                weight_entry(
                    "实体 NER",
                    "models/kg-extractor/ner/model.safetensors",
                    entity_weights_path,
                    entity_params,
                    entity_tensors,
                ),
                weight_entry(
                    "关系分类",
                    "models/kg-extractor/relation/model.safetensors",
                    relation_weights_path,
                    relation_params,
                    relation_tensors,
                ),
            ],
        },
        "dataset": {
            "total": sum(item["samples"] for item in dataset_splits),
            "splits": dataset_splits,
            "splitStrategy": "按 product_id 分组切分；test 冻结，不用于训练/选模",
            "sourceComposition": metrics["dataset"]["source_composition"],
            "negativesRatio": metrics["dataset"]["negatives_ratio"],
        },
        "ontology": {
            "entityTypes": entity_order,
            "relationTypes": relation_order,
        },
        "metrics": {
            "dev": {
                "samples": metrics["dataset"]["counts"]["dev"],
                "entity": micro(metrics["dev"]["entity"]["micro"]),
                "relation": micro(metrics["dev"]["relation_pipeline"]["micro"]),
                "entityPerType": breakdown(
                    metrics["dev"]["entity"],
                    entity_order,
                    ENTITY_LABELS,
                ),
                "relationPerType": breakdown(
                    metrics["dev"]["relation_pipeline"],
                    relation_order,
                    RELATION_LABELS,
                ),
            },
            "test": {
                "samples": metrics["dataset"]["counts"]["test"],
                "entity": micro(metrics["test"]["entity"]["micro"]),
                "relation": micro(metrics["test"]["relation_pipeline"]["micro"]),
                "entityPerType": breakdown(
                    metrics["test"]["entity"],
                    entity_order,
                    ENTITY_LABELS,
                ),
                "relationPerType": breakdown(
                    metrics["test"]["relation_pipeline"],
                    relation_order,
                    RELATION_LABELS,
                ),
                "relationOracle": micro(metrics["test"]["relation_oracle_entities"]["micro"]),
            },
            "selectionNote": metrics["selection"]["note"],
        },
        "errorStats": {
            "entityErrorRows": entity_error_rows,
            "relationErrorRows": relation_error_rows,
            "testRows": len(predictions),
        },
        "samples": build_samples(predictions),
        "sampleCuration": "从 30 条 test 预测中固定挑选 3 条：1 条全对（kg-test-bra-001-a）+ 2 条典型错误（否定误判、未登录词碎片误检）。",
        "errorCategories": [
            {
                "id": "entity-oov",
                "title": "边界碎片 / 未登录词误检",
                "kind": "实体误检",
                "count": "3 个实体错误样本",
                "examples": [
                    {
                        "sampleId": "kg-test-aug-01",
                        "text": "「资料卡：」前缀中的「资」被误判为 Fit",
                    },
                    {
                        "sampleId": "kg-test-aug-02",
                        "text": "「资料卡：」前缀中的「资」被误判为 Craft",
                    },
                    {
                        "sampleId": "kg-test-aug-04",
                        "text": "「混纺」中的「纺」被误判为 Fabric",
                    },
                ],
                "cause": "train/dev/test 模板句不同，但词表高度重叠；augmented test 的「资料卡」「混纺」属于模板词表外的字符组合，字符级 BIO 把它们切成了见过的高频片段。",
                "suggestion": "补充模板前缀/别名与真实文案样本；对短碎片加最小长度/词边界后处理，并单独统计未登录词错误。",
            },
            {
                "id": "relation-negation",
                "title": "否定语境的关系误判",
                "kind": "关系误判",
                "count": "1 个关系错误样本",
                "examples": [
                    {
                        "sampleId": "kg-test-men-001-b",
                        "text": "「然而不是高腰款」：gold 为 Product —HAS_FIT→ 高腰（negated=true），预测成 HAS_FEATURE。",
                    },
                ],
                "cause": "关系分类输入只有原文 + 实体边界 marker，negated 未作为特征显式建模；模型只看到「高腰」而没看到「不是」。",
                "suggestion": "加入否定词特征或否定关系标注，专门增加否定句测试；在输出层单独给出 negated，而不是只靠关系类型。",
            },
            {
                "id": "relation-cascade",
                "title": "实体误检级联到关系",
                "kind": "级联错误",
                "count": "3 个关系错误样本",
                "examples": [
                    {
                        "sampleId": "kg-test-aug-01",
                        "text": "多检的「资」额外产生 文胸 —HAS_CRAFT→ 资。",
                    },
                    {
                        "sampleId": "kg-test-aug-02",
                        "text": "多检的「资」额外产生 文胸 —HAS_CRAFT→ 资。",
                    },
                    {
                        "sampleId": "kg-test-aug-04",
                        "text": "多检的「纺」额外产生 文胸 —HAS_FABRIC→ 纺。",
                    },
                ],
                "cause": "关系候选来自全部有序实体对，实体误检会直接进入关系分类；relation 指标是 pipeline（实体和关系都用预测）。",
                "suggestion": "对实体加置信度阈值/类型约束，或在关系阶段过滤孤立碎片；同时报告 oracle-entity 指标以区分实体误差与关系误差。",
            },
            {
                "id": "template-bias",
                "title": "模板化合成数据的分布偏差",
                "kind": "数据风险",
                "count": "150 条中 real=0 / augmented=4 / synthetic=146",
                "examples": [
                    {
                        "sampleId": "kg-test-bra-004-b",
                        "text": "「商品信息卡里，这款文胸写着…」与训练模板共用槽位词表；test 指标不能外推到真实商家文案。",
                    },
                ],
                "cause": "训练/测试都主要由模板合成句构成（global synthetic 97.33%），虽然按 product_id 分组、test 冻结，但词表和槽位组合重叠；真实商家文案 0 条。",
                "suggestion": "补充真实商品文案并单列真实集评测；做模板/词表分层评测，报告中同时展示每类样本数与来源比例。",
            },
        ],
        "limitations": [
            "仅离线实验：未接入六步流程、生产 API 或 build_triples 产线。",
            "test 仅 30 条，且 150 条训练数据中 real=0、augmented=4、synthetic=146；0.99 级指标受模板化合成句影响，不代表真实商家文案或线上效果。",
            "关系模型未显式预测 negated；本页展示的 negated 仅来自 gold 标注，评估口径也不单独评估否定识别。",
            "关系候选为全部有序实体对，误检会级联；推理成本随实体数平方增长。",
            "权重约 816 MB，不进 Git；页面只读静态 JSON，构建和运行都不加载模型。",
            "MPS 同种子重跑仍有约 1% 以内的数值非确定性；当前数字来自 t123 这一批产物。",
        ],
        "sourceFiles": {
            "metrics": f"{MODEL_REL}/metrics.json",
            "predictions": f"{MODEL_REL}/predictions_test.jsonl",
            "errorCases": f"{MODEL_REL}/error_cases.md",
            "modelCard": f"{MODEL_REL}/模型卡.md",
        },
    }

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(output, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"wrote {OUTPUT.relative_to(ROOT)} "
        f"(samples={len(output['samples'])}, entityErrors={entity_error_rows}, "
        f"relationErrors={relation_error_rows}, params={entity_params + relation_params})"
    )


if __name__ == "__main__":
    main()
