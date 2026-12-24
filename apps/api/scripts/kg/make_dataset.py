#!/usr/bin/env python3
"""构建布谷织译 KG 抽取模型（BERT/RoBERTa）的 150 条 MVP 训练集。

用途
----
按 apps/api/scripts/kg/assets/model/数据规范.md（v0.1）生成：
  * train.jsonl 100 条 / dev.jsonl 20 条 / test.jsonl 30 条
  * manifest.json（切分、来源、负例、别名、类型覆盖、文件哈希）
  * 数据卡.md（真实/合成比例、构建方法、限制）
  * 可选 BIO 标签文件（--bio，字符级 B-/I- 标签）
  * 校验已有抽检记录 review_log.jsonl 的覆盖情况（不生成/覆盖抽检记录）

运行
----
在仓库根目录执行：
    apps/api/.venv/bin/python apps/api/scripts/kg/make_dataset.py --seed 20261216 --bio
仅校验已有产物：
    apps/api/.venv/bin/python apps/api/scripts/kg/make_dataset.py --check-only

前置
----
* 只依赖 Python 标准库；建议使用 apps/api/.venv/bin/python。
* 需要 apps/api/app/data/kg/ontology.json 的 extraction_training 标签层（v0.2.0）。
* augmented 来源文件为 apps/api/scripts/kg/sources/ 下的历史 reviewed 导出 JSONL。

会写哪些文件
------------
* <output>/train.jsonl、dev.jsonl、test.jsonl（按 product_id 分组，同一商品不跨 split）
* <output>/manifest.json、<output>/数据卡.md
* 若指定 --bio：<output>/bio/{train,dev,test}.jsonl
* 不修改数据库、不调用 API、不写其它仓库文件；不覆盖 review_log.jsonl。

是否可重复执行
--------------
可重复执行：随机模板选择、抽样都使用固定 seed，输出数据与 manifest 在脚本不变时确定性一致
（文件哈希可复现）。--check-only 不会写文件。

破坏性操作
----------
默认会覆盖 <output> 下的 train/dev/test.jsonl、manifest.json、数据卡.md 和（--bio 时）bio/ 下文件；
不会删除其它目录或源数据。请不要把 --output 指向包含人工产物的目录。

标注策略（重要）
----------------
仓库没有真实商家商品原文，且历史 reviewed JSONL 共 4 条、记录本身明确是模拟/QA 数据。
因此本数据集：real=0；augmented=4（仅用 reviewed 标签事实重述文本，放在 test）；
synthetic=146（模板合成）。所有合成均如实标记，不把合成冒充真实标注。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[4]
KG_SCRIPTS_DIR = Path(__file__).resolve().parent
ONTOLOGY_REL = "apps/api/app/data/kg/ontology.json"
ASSET_MODEL_REL = "apps/api/scripts/kg/assets/model"
SOURCE_ROOT_REL = "apps/api/scripts/kg/sources"
DEFAULT_ONTOLOGY = REPO_ROOT / ONTOLOGY_REL
DEFAULT_OUTPUT = KG_SCRIPTS_DIR / "assets" / "model" / "dataset"
DEFAULT_SEED = 20261216
BUILD_DATE = "2026-12-16"

SPLIT_ORDER = ("train", "dev", "test")
SPLIT_TARGETS = {"train": 100, "dev": 20, "test": 30}
CATEGORY_NAMES = {"bra": "文胸", "women_panty": "女士内裤", "men_panty": "男士内裤"}
CATEGORY_SHORT = {"bra": "bra", "women_panty": "women", "men_panty": "men"}
CATEGORY_ORDER = ("bra", "women_panty", "men_panty")
# 每个 split 的合成商品数；每个合成商品固定产出 2 条文案。test 另有 4 条 augmented。
PRODUCT_COUNTS = {
    "train": {"bra": 25, "women_panty": 13, "men_panty": 12},
    "dev": {"bra": 5, "women_panty": 3, "men_panty": 2},
    "test": {"bra": 5, "women_panty": 4, "men_panty": 4},
}

# 负例分配：以 0-based 商品序号指定。每个负例商品只把第 2 条文案做成负例，第 1 条保持正例。
# 目标：train 24/100、dev 5/20、test 7/30，均为 20%~30%。
NEG_ASSIGNMENTS: dict[str, dict[str, list[tuple[int, str]]]] = {
    "train": {
        "bra": [
            (0, "neg_craft"), (2, "neg_craft"), (4, "neg_craft"), (6, "neg_craft"),
            (8, "neg_craft"), (10, "neg_fabric"), (12, "neg_fabric"),
            (14, "neg_feature"), (16, "neg_feature"),
            (18, "no_relation"), (20, "no_relation"), (22, "no_relation"),
        ],
        "women_panty": [
            (0, "neg_fabric"), (2, "neg_feature"), (4, "neg_gusset"),
            (6, "neg_fit"), (8, "no_relation"), (10, "no_relation"),
        ],
        "men_panty": [
            (0, "neg_fabric"), (2, "neg_feature"), (4, "neg_gusset"),
            (6, "no_relation"), (8, "no_relation"), (10, "no_relation"),
        ],
    },
    "dev": {
        "bra": [(0, "neg_craft"), (2, "neg_fabric"), (4, "no_relation")],
        "women_panty": [(0, "neg_feature")],
        "men_panty": [(0, "no_relation")],
    },
    "test": {
        "bra": [(0, "neg_craft"), (2, "neg_feature"), (4, "no_relation")],
        "women_panty": [(0, "neg_fabric"), (2, "neg_gusset")],
        "men_panty": [(0, "neg_fit"), (2, "no_relation")],
    },
}

NEG_CRAFT_ALIASES = {
    "train": ["无刚圈", "无铁圈", "无钢圈", "无刚圈", "无铁圈"],
    "dev": ["无刚圈"],
    "test": ["无铁圈"],
}

CUP_POOL = ["3/4杯", "全罩杯", "1/2杯"]
FABRIC_PAIRS = [
    ("锦纶82%", "氨纶18%"),
    ("锦纶80%", "氨纶20%"),
    ("棉95%", "氨纶5%"),
    ("莫代尔90%", "氨纶10%"),
    ("冰丝85%", "氨纶15%"),
    ("棉92%", "氨纶8%"),
    ("莫代尔95%", "氨纶5%"),
    ("锦纶88%", "氨纶12%"),
]
BRA_FEATURES = [
    ("聚拢", "透气"), ("聚拢", "不勒"), ("支撑", "不勒"), ("透气", "亲肤"),
    ("支撑", "透气"), ("无痕", "不勒"), ("柔软", "亲肤"), ("聚拢", "无痕"),
]
BRA_SUPPORT_FEATURES = [("支撑", "不勒"), ("支撑", "透气")]
WOMEN_FEATURES = [
    ("透气", "不卷边"), ("收腹", "亲肤"), ("柔软", "透气"), ("无痕", "不勒"),
    ("透气", "久坐不闷"), ("亲肤", "不卷边"), ("收腹", "柔软"), ("透气", "无痕"),
]
MEN_FEATURES = [
    ("不勒", "透气"), ("亲肤", "柔软"), ("久坐不闷", "透气"), ("无痕", "不勒"),
    ("支撑", "透气"), ("柔软", "不勒"), ("透气", "亲肤"), ("无痕", "柔软"),
]
FEATURE_CLAIMS = {
    "bra": ["聚拢", "支撑", "透气", "不勒", "无痕", "亲肤"],
    "women_panty": ["收腹", "透气", "不卷边", "亲肤", "柔软", "无痕", "久坐不闷"],
    "men_panty": ["支撑", "透气", "不勒", "亲肤", "柔软", "无痕", "久坐不闷"],
}
BRA_SCENARIOS = ["通勤", "约会", "日常", "居家", "久坐"]
WOMEN_SCENARIOS = ["日常", "通勤", "久坐", "居家", "运动", "约会", "旅行"]
MEN_SCENARIOS = ["日常", "通勤", "久坐", "运动", "居家", "旅行"]
WOMEN_FITS = ["三角", "高腰", "中腰", "低腰"]
MEN_FITS = ["平角", "三角", "中腰", "低腰"]
WOMEN_GUSSETS = ["抗菌裆", "棉质里裆", "透气网眼里裆", "立体囊袋"]
MEN_GUSSETS = ["U凸囊袋", "立体囊袋", "抗菌裆", "透气网眼里裆"]
WOMEN_CRAFTS = ["无痕裁剪", "蕾丝拼接", "无感标签"]
MEN_CRAFTS = ["无痕裁剪", "无感标签", "U凸立体"]
NO_REL_COLORS = ["米白", "奶白", "浅杏", "雾灰", "浅蓝", "浅粉", "豆沙", "燕麦色", "黑色", "白色", "浅卡其", "浅绿"]
NO_REL_LIGHTS = ["自然光", "柔光", "暖光", "冷光", "窗边光", "室内光"]

# 正/负/无关系模板按 split 隔离，避免 train 与 test 出现同一模板句。
POS_TEMPLATES: dict[str, dict[str, list[str]]] = {
    "train": {
        "bra": [
            "{craft}{cup}{product}，{fabric1}{fabric2}，{feature1}、{feature2}，适合{scenario}。",
            "这款{product}采用{craft}设计，{cup}，面料含{fabric1}和{fabric2}，主打{feature1}与{feature2}，{scenario}可穿。",
            "{product}为{cup}杯型，{craft}，含{fabric1}及{fabric2}，{feature1}、{feature2}，适合{scenario}。",
            "选这款{product}：{craft}、{cup}，{fabric1}/{fabric2}，{feature1}且{feature2}，{scenario}适用。",
        ],
        "panty": [
            "{fit}{product}，{gusset}，{craft}工艺，{fabric1}{fabric2}，{feature1}、{feature2}，适合{scenario}。",
            "这款{fit}{product}带有{gusset}，采用{craft}，面料含{fabric1}和{fabric2}，{feature1}与{feature2}，{scenario}穿着。",
            "{fit}版型{product}，{gusset}，{craft}，含{fabric1}及{fabric2}，主打{feature1}、{feature2}，面向{scenario}。",
            "选这件{fit}{product}：{craft}、{gusset}，{fabric1}/{fabric2}，{feature1}且{feature2}，适合{scenario}。",
        ],
    },
    "dev": {
        "bra": [
            "入手前看这款{product}：{cup}、{craft}，面料是{fabric1}和{fabric2}，{feature1}、{feature2}，适合{scenario}。",
            "这款{product}的卖点是{feature1}与{feature2}，{craft}搭配{cup}，采用{fabric1}、{fabric2}，面向{scenario}。",
            "{craft}{cup}{product}，面料为{fabric1}和{fabric2}，{feature1}、{feature2}，{scenario}穿着场景。",
        ],
        "panty": [
            "这件{fit}{product}的{gusset}与{craft}是一组搭配，面料用{fabric1}、{fabric2}，{feature1}、{feature2}，适合{scenario}。",
            "看这款{fit}{product}：{craft}工艺，{gusset}，成分{fabric1}和{fabric2}，{feature1}与{feature2}，{scenario}可穿。",
            "{product}为{fit}版型，带{gusset}，{craft}，{fabric1}与{fabric2}，{feature1}、{feature2}，面向{scenario}。",
        ],
    },
    "test": {
        "bra": [
            "这一款{product}使用{craft}，{cup}结构，含{fabric1}和{fabric2}，{feature1}与{feature2}，适配{scenario}。",
            "看中{product}的{cup}与{craft}，面料成分{fabric1}、{fabric2}，{feature1}、{feature2}，适合{scenario}。",
            "本页{product}：{craft}，{cup}，{fabric1}和{fabric2}，{feature1}、{feature2}，{scenario}可用。",
            "商品信息卡里，这款{product}写着{craft}、{cup}、{fabric1}与{fabric2}，{feature1}且{feature2}，面向{scenario}。",
        ],
        "panty": [
            "本款{fit}{product}采用{gusset}，{craft}，成分{fabric1}与{fabric2}，{feature1}、{feature2}，{scenario}适用。",
            "看这件{product}：{fit}剪裁，{gusset}，{craft}，{fabric1}和{fabric2}，{feature1}与{feature2}，适配{scenario}。",
            "{fit}{product}的配置为{gusset}、{craft}，面料含{fabric1}及{fabric2}，{feature1}且{feature2}，{scenario}可穿。",
            "商品页介绍这件{fit}{product}：{gusset}，{craft}，{fabric1}、{fabric2}，{feature1}、{feature2}，适合{scenario}。",
        ],
    },
}

NEG_TEMPLATES: dict[str, dict[str, list[str]]] = {
    "train": {
        "bra": [
            "这款{craft}{cup}{product}，面料含{fabric1}和{fabric2}，{feature1}、{feature2}，{scenario}可穿，但它{neg_operator}{neg_entity}款。",
            "{product}采用{craft}，{cup}，{fabric1}与{fabric2}，{feature1}、{feature2}，适合{scenario}，不过{neg_operator}{neg_entity}款。",
        ],
        "panty": [
            "这款{fit}{product}带有{gusset}，{craft}工艺，面料为{fabric1}和{fabric2}，{feature1}、{feature2}，适合{scenario}，但{neg_operator}{neg_entity}款。",
            "{fit}{product}，{gusset}，{craft}，含{fabric1}与{fabric2}，{feature1}、{feature2}，{scenario}可穿，不过{neg_operator}{neg_entity}款。",
        ],
    },
    "dev": {
        "bra": [
            "这款{product}标着{cup}、{craft}，面料为{fabric1}和{fabric2}，{feature1}、{feature2}，适合{scenario}，但它{neg_operator}{neg_entity}款。",
            "看这款{product}：{craft}，{cup}，{fabric1}、{fabric2}，{feature1}与{feature2}，{scenario}可穿，不过{neg_operator}{neg_entity}款。",
        ],
        "panty": [
            "这件{fit}{product}带有{gusset}，{craft}，面料是{fabric1}和{fabric2}，{feature1}、{feature2}，适合{scenario}，但它{neg_operator}{neg_entity}款。",
            "看这款{fit}{product}：{gusset}，{craft}，成分{fabric1}、{fabric2}，{feature1}与{feature2}，{scenario}可穿，不过{neg_operator}{neg_entity}款。",
        ],
    },
    "test": {
        "bra": [
            "这一款{product}使用{craft}，{cup}，{fabric1}和{fabric2}，{feature1}、{feature2}，适合{scenario}，然而{neg_operator}{neg_entity}款。",
            "本页{product}标注{cup}、{craft}，面料含{fabric1}与{fabric2}，{feature1}、{feature2}，{scenario}可用，但它{neg_operator}{neg_entity}款。",
        ],
        "panty": [
            "本款{fit}{product}采用{gusset}，{craft}，{fabric1}和{fabric2}，{feature1}、{feature2}，{scenario}适用，然而{neg_operator}{neg_entity}款。",
            "{fit}{product}配置{gusset}、{craft}，面料含{fabric1}及{fabric2}，{feature1}与{feature2}，{scenario}可穿，但{neg_operator}{neg_entity}款。",
        ],
    },
}

NO_REL_TEMPLATES: dict[str, list[str]] = {
    "train": [
        "图片中的{product}为{color}样衣，{light}下拍摄，颜色仅供参考。",
        "{light}下的{product}为{color}样衣，细节以实物为准。",
    ],
    "dev": [
        "本页展示的{color}{product}为样衣，{light}条件拍摄，图片仅供说明。",
        "{light}中展示的{product}，{color}样衣，颜色以实物为准。",
    ],
    "test": [
        "页面里的{color}{product}是展示样衣，{light}下拍摄，细节请见实物。",
        "拍摄图展示的{product}，{color}样衣，颜色可能与实物略有差异。",
    ],
}

# 4 条 augmented 只使用历史 reviewed 导出中的标签事实，不复制原文。
# 文本模板属于 test 专用，与 train/dev 模板不重叠。
REVIEWED_SOURCE_FILES = [
    f"{SOURCE_ROOT_REL}/label-prod-fix/t107-export.jsonl",
    f"{SOURCE_ROOT_REL}/label-prod-fix/t105-export.jsonl",
    f"{SOURCE_ROOT_REL}/label-prod/t102-prod-export.jsonl",
    f"{SOURCE_ROOT_REL}/evidence/label-prod/export.jsonl",
]

AUGMENTED_CONFIG = [
    {
        "product_id": "02f13823-8b5c-417d-a8de-6a84822acce7",
        "cup": "3/4杯", "craft": "无钢圈",
        "fabrics": ["锦纶82%", "氨纶18%"],
        "features": ["聚拢", "不勒", "透气"], "scenario": "通勤",
        "template": "资料卡：{product}，{cup}，{craft}，面料{fabric1}与{fabric2}，{feature1}、{feature2}、{feature3}，适合{scenario}。",
        "source_file": f"{SOURCE_ROOT_REL}/label-prod-fix/t107-export.jsonl",
        "source_row": 1,
        "source_mapping": "cup/craft/fabric/selling_points 直接来自 reviewed labels；style=通勤 映射为 Scenario；文本为模板重述，非原商品文案。",
    },
    {
        "product_id": "66230168-c391-4b3e-9696-32da61c65003",
        "cup": "全罩杯", "craft": "无钢圈",
        "fabrics": ["棉95%", "氨纶5%"],
        "features": ["无痕"], "scenario": None,
        "template": "资料卡：{product}，{cup}，{craft}，面料{fabric1}与{fabric2}，{feature1}。",
        "source_file": f"{SOURCE_ROOT_REL}/label-prod-fix/t107-export.jsonl",
        "source_row": 2,
        "source_mapping": "cup/craft/fabric/selling_points 来自 reviewed labels；notes 明确材质 95%棉/5%氨纶（模拟值）故补全成分；style=无痕 映射 Feature；文本为模板重述。",
    },
    {
        "product_id": "fd7c6e28-2ab8-42ab-86e9-a91f60815c27",
        "cup": "3/4杯", "craft": "无钢圈",
        "fabrics": ["锦纶82%", "氨纶18%"],
        "features": ["透气", "舒适", "无痕"], "scenario": "通勤",
        "template": "{craft}{cup}{product}采用{fabric1}和{fabric2}面料，{feature1}、{feature2}、{feature3}，{scenario}可穿。",
        "source_file": f"{SOURCE_ROOT_REL}/label-prod-fix/t105-export.jsonl",
        "source_row": 1,
        "source_mapping": "cup/craft/material_composition/selling_points 来自 reviewed labels；style=通勤 映射 Scenario；文本为模板重述。",
    },
    {
        "product_id": "8cf85890-8b31-4eb3-bdf4-05338c6d38c0",
        "cup": "3/4杯", "craft": "无钢圈",
        "fabrics": ["棉95%", "氨纶5%"],
        "features": ["透气", "舒适"], "scenario": None,
        "template": "{cup}{craft}{product}，{fabric1}与{fabric2}混纺，{feature1}、{feature2}。",
        "source_file": f"{SOURCE_ROOT_REL}/label-prod-fix/t107-export.jsonl",
        "source_row": 3,
        "source_mapping": "cup/craft/material_composition/selling_points 来自 reviewed labels；文本为模板重述。",
    },
]

TOKEN_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
ALIAS_TEXTS = ("无钢圈", "无刚圈", "无铁圈")


@dataclass(frozen=True)
class Field:
    """一个待渲染实体的说明；start/end 在渲染时按当前文本长度自动计算。"""

    etype: str
    text: str
    value: str | None = None
    negated: bool = False


class SampleBuilder:
    """按片段顺序拼文案，同时记录实体的精确字符 span 与关系。"""

    def __init__(self) -> None:
        self.text = ""
        self._entities: list[tuple[str, dict[str, Any]]] = []

    def literal(self, value: str) -> None:
        self.text += value

    def entity(self, key: str, field: Field) -> None:
        if any(k == key for k, _ in self._entities):
            raise ValueError(f"重复实体 key: {key}")
        start = len(self.text)
        self.text += field.text
        end = len(self.text)
        entity: dict[str, Any] = {
            "id": "",
            "type": field.etype,
            "text": field.text,
            "start": start,
            "end": end,
        }
        if field.value is not None:
            entity["value"] = field.value
        if field.negated:
            entity["negated"] = True
        self._entities.append((key, entity))

    def build(
        self,
        *,
        sample_id: str,
        product_id: str,
        relation_specs: Iterable[tuple[Any, ...]],
        source: str,
        split: str,
        negative_type: str | None = None,
    ) -> dict[str, Any]:
        key_to_id: dict[str, str] = {}
        entities: list[dict[str, Any]] = []
        for index, (key, entity) in enumerate(self._entities, start=1):
            entity["id"] = f"e{index}"
            key_to_id[key] = entity["id"]
            entities.append(entity)
        relations: list[dict[str, Any]] = []
        for spec in relation_specs:
            if len(spec) == 3:
                head, relation, tail = spec
                negated = False
            elif len(spec) == 4:
                head, relation, tail, negated = spec
            else:
                raise ValueError(f"非法关系 spec: {spec}")
            if head not in key_to_id or tail not in key_to_id:
                raise ValueError(f"关系引用不存在实体: {head}/{tail}")
            item: dict[str, Any] = {
                "head": key_to_id[head],
                "relation": relation,
                "tail": key_to_id[tail],
            }
            if negated:
                item["negated"] = True
            relations.append(item)
        return {
            "id": sample_id,
            "product_id": product_id,
            "text": self.text,
            "entities": entities,
            "relations": relations,
            "source": source,
            "split": split,
        }


def render(builder: SampleBuilder, template: str, fields: dict[str, Any]) -> None:
    """把模板中的 {placeholder} 渲染成字面量或实体，并校验占位符只出现一次。"""
    seen: set[str] = set()
    pos = 0
    for match in TOKEN_RE.finditer(template):
        key = match.group(1)
        if key in seen:
            raise ValueError(f"模板中占位符重复出现: {key} in {template!r}")
        seen.add(key)
        builder.literal(template[pos:match.start()])
        value = fields.get(key)
        if value is None:
            raise ValueError(f"模板占位符缺少字段: {key} in {template!r}")
        if isinstance(value, Field):
            builder.entity(key, value)
        else:
            builder.literal(str(value))
        pos = match.end()
    builder.literal(template[pos:])
    if "{" in template[pos:] or "}" in template[pos:]:
        raise ValueError(f"模板存在未解析花括号: {template!r}")


def load_ontology(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    training = raw.get("extraction_training") or {}
    if not training.get("entity_types") or not training.get("relation_types"):
        raise SystemExit(f"{path} 缺少 extraction_training 标签层（需要 ontology v0.2.0）")
    for etype in training["entity_types"]:
        if etype not in raw["node_types"]:
            raise SystemExit(f"ontology node_types 缺少训练实体类型: {etype}")
    for rtype in training["relation_types"]:
        if rtype not in raw["edge_types"]:
            raise SystemExit(f"ontology edge_types 缺少训练关系类型: {rtype}")
    return raw


def choose_scenario_pool(category: str) -> list[str]:
    return {"bra": BRA_SCENARIOS, "women_panty": WOMEN_SCENARIOS, "men_panty": MEN_SCENARIOS}[category]


def make_profile(split: str, category: str, index: int, neg_kind: str | None) -> dict[str, Any]:
    """构造一个合成商品的事实集合（同一商品的两条文案共用同一事实）。"""
    short = CATEGORY_SHORT[category]
    product_id = f"syn-{split}-{short}-{index + 1:03d}"
    profile: dict[str, Any] = {
        "product_id": product_id,
        "category": category,
        "index": index,
        "neg_kind": neg_kind,
        "product_text": "文胸" if category == "bra" else "内裤",
        "scenario": None,
        "cup": None,
        "fit": None,
        "gusset": None,
        "neg_claim": None,
    }
    fabric_pair = FABRIC_PAIRS[index % len(FABRIC_PAIRS)]
    profile["fabrics"] = list(fabric_pair)

    if category == "bra":
        profile["cup"] = CUP_POOL[index % len(CUP_POOL)]
        if neg_kind == "neg_craft":
            # 实际有钢圈，才自然地说“不是无钢圈/无刚圈/无铁圈”
            profile["craft"] = "有钢圈"
            profile["craft_text"] = "有钢圈"
        elif index == 1:
            profile["craft"] = "无钢圈"
            profile["craft_text"] = "无刚圈"       # 原始别名，value 归一化为无钢圈
        elif index == 3:
            profile["craft"] = "无钢圈"
            profile["craft_text"] = "无铁圈"       # 原始别名，value 归一化为无钢圈
        else:
            craft_pool = ["无钢圈", "果冻条", "无痕裁剪", "蕾丝拼接"]
            profile["craft"] = craft_pool[index % len(craft_pool)]
            profile["craft_text"] = profile["craft"]
        if profile["craft"] == "果冻条":
            profile["features"] = list(BRA_SUPPORT_FEATURES[index % len(BRA_SUPPORT_FEATURES)])
        else:
            profile["features"] = list(BRA_FEATURES[index % len(BRA_FEATURES)])
        profile["scenario"] = BRA_SCENARIOS[index % len(BRA_SCENARIOS)]
    else:
        is_women = category == "women_panty"
        fits = WOMEN_FITS if is_women else MEN_FITS
        gussets = WOMEN_GUSSETS if is_women else MEN_GUSSETS
        crafts = WOMEN_CRAFTS if is_women else MEN_CRAFTS
        features_pool = WOMEN_FEATURES if is_women else MEN_FEATURES
        scenario_pool = choose_scenario_pool(category)

        if neg_kind == "neg_fit":
            fits = [f for f in fits if f != "高腰"] or ["三角"]
        if neg_kind == "neg_gusset":
            gussets = [g for g in gussets if g != "抗菌裆"] or ["棉质里裆"]
        profile["fit"] = fits[index % len(fits)]
        profile["gusset"] = gussets[index % len(gussets)]
        profile["craft"] = crafts[index % len(crafts)]
        profile["craft_text"] = profile["craft"]
        profile["features"] = list(features_pool[index % len(features_pool)])
        profile["scenario"] = scenario_pool[index % len(scenario_pool)]

    # 构造负例的“错误断言”；保证不与该商品正例事实矛盾。
    if neg_kind == "neg_craft":
        aliases = NEG_CRAFT_ALIASES[split]
        claim_text = aliases[index // 2 % len(aliases)] if len(aliases) > 1 else aliases[0]
        profile["neg_claim"] = {"etype": "Craft", "text": claim_text, "value": "无钢圈"}
    elif neg_kind == "neg_fabric":
        profile["neg_claim"] = {"etype": "Fabric", "text": "纯棉", "value": "纯棉"}
    elif neg_kind == "neg_feature":
        false_claim = next((x for x in FEATURE_CLAIMS[category] if x not in profile["features"]), "聚拢")
        profile["neg_claim"] = {"etype": "Feature", "text": false_claim, "value": false_claim}
    elif neg_kind == "neg_gusset":
        if profile["gusset"] == "抗菌裆":  # 防御性兜底；正常情况下已被过滤
            profile["gusset"] = "棉质里裆"
        profile["neg_claim"] = {"etype": "Gusset", "text": "抗菌裆", "value": "抗菌裆"}
    elif neg_kind == "neg_fit":
        if profile["fit"] == "高腰":
            profile["fit"] = "三角"
        profile["neg_claim"] = {"etype": "Fit", "text": "高腰", "value": "高腰"}
    return profile


def base_fields(profile: dict[str, Any]) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "product": Field("Product", profile["product_text"], profile["product_text"]),
    }
    if profile.get("cup"):
        fields["cup"] = Field("Cup", profile["cup"], profile["cup"])
    if profile.get("craft"):
        fields["craft"] = Field("Craft", profile["craft_text"], profile["craft"])
    if profile.get("fit"):
        fields["fit"] = Field("Fit", profile["fit"], profile["fit"])
    if profile.get("gusset"):
        fields["gusset"] = Field("Gusset", profile["gusset"], profile["gusset"])
    for i, fabric in enumerate(profile["fabrics"], start=1):
        fields[f"fabric{i}"] = Field("Fabric", fabric, fabric)
    for i, feature in enumerate(profile["features"], start=1):
        fields[f"feature{i}"] = Field("Feature", feature, feature)
    if profile.get("scenario"):
        fields["scenario"] = Field("Scenario", profile["scenario"], profile["scenario"])
    return fields


def base_relation_specs(fields: dict[str, Any]) -> list[tuple[str, str, str]]:
    relation_by_type = {
        "Craft": "HAS_CRAFT",
        "Cup": "HAS_CUP",
        "Fabric": "HAS_FABRIC",
        "Feature": "HAS_FEATURE",
        "Fit": "HAS_FIT",
        "Gusset": "HAS_GUSSET",
        "Scenario": "SUITABLE_FOR",
    }
    specs: list[tuple[str, str, str]] = []
    for key, value in fields.items():
        if key == "product" or not isinstance(value, Field):
            continue
        if value.etype not in relation_by_type:
            raise ValueError(f"不支持的实体类型: {value.etype}")
        specs.append(("product", relation_by_type[value.etype], key))
    # 果冻条工艺与“支撑”卖点之间的额外语义关系（样例中也有 Craft->Feature）。
    craft_field = fields.get("craft")
    if isinstance(craft_field, Field) and craft_field.text == "果冻条":
        for key, value in fields.items():
            if isinstance(value, Field) and value.etype == "Feature" and value.text == "支撑":
                specs.append(("craft", "HAS_FEATURE", key))
    return specs


def no_relation_fields(profile: dict[str, Any], split: str) -> dict[str, Any]:
    split_offset = {"train": 0, "dev": 4, "test": 8}[split]
    # 女/男内裤共用“内裤”这个 Product 词面，加入品类偏移避免同 index 撞句。
    category_offset = {"bra": 0, "women_panty": 1, "men_panty": 2}[profile["category"]]
    index = profile["index"]
    color = NO_REL_COLORS[(index * 5 + split_offset + category_offset) % len(NO_REL_COLORS)]
    light = NO_REL_LIGHTS[(index * 3 + split_offset + category_offset) % len(NO_REL_LIGHTS)]
    return {
        "product": Field("Product", profile["product_text"], profile["product_text"]),
        "color": color,
        "light": light,
    }


def make_synthetic_records(split: str, profile: dict[str, Any]) -> list[dict[str, Any]]:
    """生成一个合成商品的两条样本：A 固定正例；B 按 neg_kind 决定正例/负例/无关系。"""
    category = profile["category"]
    template_key = "bra" if category == "bra" else "panty"
    index = profile["index"]
    neg_kind = profile["neg_kind"]
    base = base_fields(profile)
    base_rels = base_relation_specs(base)

    records: list[dict[str, Any]] = []

    # A：正例
    pos_templates = POS_TEMPLATES[split][template_key]
    template_a = pos_templates[(index * 2) % len(pos_templates)]
    builder = SampleBuilder()
    render(builder, template_a, base)
    records.append(builder.build(
        sample_id=f"kg-{split}-{CATEGORY_SHORT[category]}-{index + 1:03d}-a",
        product_id=profile["product_id"],
        relation_specs=base_rels,
        source="synthetic",
        split=split,
    ))

    # B：正例 / 否定负例 / 无关系负例
    if neg_kind is None:
        template_b = pos_templates[(index * 2 + 1) % len(pos_templates)]
        builder = SampleBuilder()
        render(builder, template_b, base)
        records.append(builder.build(
            sample_id=f"kg-{split}-{CATEGORY_SHORT[category]}-{index + 1:03d}-b",
            product_id=profile["product_id"],
            relation_specs=base_rels,
            source="synthetic",
            split=split,
        ))
    elif neg_kind == "no_relation":
        no_rel_templates = NO_REL_TEMPLATES[split]
        template_b = no_rel_templates[index % len(no_rel_templates)]
        fields = no_relation_fields(profile, split)
        builder = SampleBuilder()
        render(builder, template_b, fields)
        records.append(builder.build(
            sample_id=f"kg-{split}-{CATEGORY_SHORT[category]}-{index + 1:03d}-b",
            product_id=profile["product_id"],
            relation_specs=[],
            source="synthetic",
            split=split,
            negative_type="no_relation",
        ))
    else:
        assert profile["neg_claim"] is not None
        claim = profile["neg_claim"]
        neg_fields = dict(base)
        neg_fields["neg_entity"] = Field(claim["etype"], claim["text"], claim["value"], negated=True)
        neg_fields["neg_operator"] = "不是"
        neg_templates = NEG_TEMPLATES[split][template_key]
        template_b = neg_templates[index % len(neg_templates)]
        builder = SampleBuilder()
        render(builder, template_b, neg_fields)
        relation_for_claim = {
            "Craft": "HAS_CRAFT", "Fabric": "HAS_FABRIC", "Feature": "HAS_FEATURE",
            "Fit": "HAS_FIT", "Gusset": "HAS_GUSSET",
        }[claim["etype"]]
        rel_specs = list(base_rels) + [("product", relation_for_claim, "neg_entity", True)]
        records.append(builder.build(
            sample_id=f"kg-{split}-{CATEGORY_SHORT[category]}-{index + 1:03d}-b",
            product_id=profile["product_id"],
            relation_specs=rel_specs,
            source="synthetic",
            split=split,
            negative_type=neg_kind,
        ))
    return records


def make_augmented_records() -> list[dict[str, Any]]:
    """4 条 test-only 的 reviewed 标签派生样本（source=augmented）。"""
    records: list[dict[str, Any]] = []
    for n, config in enumerate(AUGMENTED_CONFIG, start=1):
        profile = {
            "product_id": config["product_id"],
            "category": "bra",
            "product_text": "文胸",
            "cup": config["cup"],
            "craft": config["craft"],
            "craft_text": config["craft"],
            "fabrics": config["fabrics"],
            "features": config["features"],
            "scenario": config["scenario"],
        }
        fields = base_fields(profile)
        relations = base_relation_specs(fields)
        builder = SampleBuilder()
        render(builder, config["template"], fields)
        records.append(builder.build(
            sample_id=f"kg-test-aug-{n:02d}",
            product_id=config["product_id"],
            relation_specs=relations,
            source="augmented",
            split="test",
        ))
    return records


def generate_records(seed: int) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for split in SPLIT_ORDER:
        split_records: list[dict[str, Any]] = []
        for category in CATEGORY_ORDER:
            neg_map = dict(NEG_ASSIGNMENTS[split].get(category, []))
            count = PRODUCT_COUNTS[split][category]
            for index in range(count):
                neg_kind = neg_map.get(index)
                profile = make_profile(split, category, index, neg_kind)
                split_records.extend(make_synthetic_records(split, profile))
        if split == "test":
            split_records.extend(make_augmented_records())
        if len(split_records) != SPLIT_TARGETS[split]:
            raise RuntimeError(f"{split} 生成数量错误: {len(split_records)} != {SPLIT_TARGETS[split]}")
        records.extend(split_records)
    return records


def check_template_isolation() -> dict[str, Any]:
    """核对各 split 的正/负/无关系模板句（含 test augmented 模板）互不复用。"""
    template_sets: dict[str, set[str]] = {split: set() for split in SPLIT_ORDER}
    for split in SPLIT_ORDER:
        for key in ("bra", "panty"):
            template_sets[split].update(POS_TEMPLATES[split][key])
            template_sets[split].update(NEG_TEMPLATES[split][key])
        template_sets[split].update(NO_REL_TEMPLATES[split])
    template_sets["test"].update(config["template"] for config in AUGMENTED_CONFIG)
    overlaps: list[str] = []
    for i, left in enumerate(SPLIT_ORDER):
        for right in SPLIT_ORDER[i + 1:]:
            shared = sorted(template_sets[left] & template_sets[right])
            if shared:
                overlaps.append(f"{left}/{right}: {shared}")
    if overlaps:
        raise SystemExit("模板隔离校验失败：" + "；".join(overlaps))
    return {
        "train_dev_test_templates_disjoint": True,
        "template_counts_by_split": {split: len(template_sets[split]) for split in SPLIT_ORDER},
        "checked": "每 split 的正例/负例/无关系模板 + test augmented 模板",
        "note": "生成前逐字符串核对；train/dev/test 之间无同一模板句。",
    }


def validate_records(
    records: list[dict[str, Any]],
    ontology: dict[str, Any],
    *,
    require_full_coverage: bool = True,
) -> dict[str, Any]:
    """严格校验 schema/span/关系方向/切分/负例/别名/覆盖；返回可写入 manifest 的统计。"""
    training = ontology["extraction_training"]
    entity_types = set(training["entity_types"])
    relation_types = set(training["relation_types"])
    edge_types = ontology["edge_types"]
    errors: list[str] = []

    def fail(message: str) -> None:
        errors.append(message)

    if len(records) != sum(SPLIT_TARGETS.values()):
        fail(f"总条数应为 150，实际 {len(records)}")

    counts = Counter(r.get("split") for r in records)
    for split, target in SPLIT_TARGETS.items():
        if counts.get(split) != target:
            fail(f"{split} 条数应为 {target}，实际 {counts.get(split)}")

    seen_ids: set[str] = set()
    seen_texts: dict[str, str] = {}
    product_splits: dict[str, set[str]] = {}
    entities_by_split: dict[str, Counter] = {s: Counter() for s in SPLIT_ORDER}
    relations_by_split: dict[str, Counter] = {s: Counter() for s in SPLIT_ORDER}
    alias_by_split: dict[str, Counter] = {s: Counter() for s in SPLIT_ORDER}
    neg_by_split: dict[str, Counter] = {s: Counter() for s in SPLIT_ORDER}
    source_by_split: dict[str, Counter] = {s: Counter() for s in SPLIT_ORDER}
    record_negative_type: dict[str, str] = {}

    required_keys = {"id", "product_id", "text", "entities", "relations", "source", "split"}
    for record in records:
        rid = record.get("id")
        if not isinstance(rid, str) or not rid:
            fail("记录缺少 id")
            continue
        if rid in seen_ids:
            fail(f"重复样本 id: {rid}")
        seen_ids.add(rid)
        missing = required_keys - set(record)
        if missing:
            fail(f"{rid}: 缺少字段 {sorted(missing)}")
            continue
        if record["source"] not in {"synthetic", "augmented", "real"}:
            fail(f"{rid}: source 非法 {record['source']!r}")
        split = record["split"]
        if split not in SPLIT_TARGETS:
            fail(f"{rid}: split 非法 {split!r}")
            continue
        if not isinstance(record["product_id"], str) or not record["product_id"]:
            fail(f"{rid}: product_id 为空")
        product_splits.setdefault(record["product_id"], set()).add(split)
        source_by_split[split][record["source"]] += 1
        text = record["text"]
        if not isinstance(text, str) or not text:
            fail(f"{rid}: text 为空")
            continue
        normalized_text = re.sub(r"\s+", "", text)
        if normalized_text in seen_texts:
            fail(f"{rid}: 文本与 {seen_texts[normalized_text]} 重复（规范化空白后）")
        seen_texts[normalized_text] = rid

        entities = record["entities"]
        if not isinstance(entities, list):
            fail(f"{rid}: entities 不是数组")
            continue
        entity_ids: dict[str, str] = {}
        spans: list[tuple[int, int]] = []
        for entity in entities:
            if not isinstance(entity, dict):
                fail(f"{rid}: entity 不是对象")
                continue
            for key in ("id", "type", "text", "start", "end"):
                if key not in entity:
                    fail(f"{rid}: entity 缺 {key}")
            etype = entity.get("type")
            if etype not in entity_types:
                fail(f"{rid}: 实体类型不在 ontology extraction_training: {etype}")
            eid = entity.get("id")
            if not isinstance(eid, str) or not re.fullmatch(r"e[1-9][0-9]*", eid):
                fail(f"{rid}: 实体 id 非法: {eid!r}")
            if eid in entity_ids:
                fail(f"{rid}: 实体 id 重复: {eid}")
            entity_ids[eid] = etype
            start, end = entity.get("start"), entity.get("end")
            if not isinstance(start, int) or not isinstance(end, int) or isinstance(start, bool) or isinstance(end, bool):
                fail(f"{rid}: 实体偏移非整数 {eid}")
                continue
            if not (0 <= start < end <= len(text)):
                fail(f"{rid}: 实体 span 越界 {eid} [{start},{end}) / len={len(text)}")
                continue
            if text[start:end] != entity.get("text"):
                fail(f"{rid}: span 不闭合 {eid} {text[start:end]!r} != {entity.get('text')!r}")
            if "negated" in entity and not isinstance(entity["negated"], bool):
                fail(f"{rid}: entity.negated 非 bool")
            spans.append((start, end))
        spans.sort()
        for (s1, e1), (s2, e2) in zip(spans, spans[1:]):
            if s2 < e1:
                fail(f"{rid}: 实体 span 重叠 [{s1},{e1}) 与 [{s2},{e2})")
        for entity in entities:
            if entity.get("type") in entity_types:
                entities_by_split[split][entity["type"]] += 1
            if entity.get("text") in ALIAS_TEXTS:
                alias_by_split[split][entity["text"]] += 1

        relations = record["relations"]
        if not isinstance(relations, list):
            fail(f"{rid}: relations 不是数组")
            continue
        relation_pairs: set[tuple[str, str, str, bool]] = set()
        for relation in relations:
            if not isinstance(relation, dict):
                fail(f"{rid}: relation 不是对象")
                continue
            for key in ("head", "relation", "tail"):
                if key not in relation:
                    fail(f"{rid}: relation 缺 {key}")
            head_id, tail_id, rtype = relation.get("head"), relation.get("tail"), relation.get("relation")
            if head_id not in entity_ids or tail_id not in entity_ids:
                fail(f"{rid}: relation 引用不存在实体 {head_id}->{tail_id}")
                continue
            if rtype not in relation_types:
                fail(f"{rid}: relation 类型不在 ontology extraction_training: {rtype}")
                continue
            if "negated" in relation and not isinstance(relation["negated"], bool):
                fail(f"{rid}: relation.negated 非 bool")
            negated = bool(relation.get("negated", False))
            pair_key = (head_id, rtype, tail_id, negated)
            if pair_key in relation_pairs:
                fail(f"{rid}: 重复关系 {pair_key}")
            relation_pairs.add(pair_key)
            edge_def = edge_types.get(rtype, {})
            from_types = edge_def.get("from")
            if isinstance(from_types, str):
                from_types = [from_types]
            to_type = edge_def.get("to")
            if from_types and entity_ids[head_id] not in from_types:
                fail(f"{rid}: 关系 {rtype} head 类型应为 {from_types}，实际 {entity_ids[head_id]}")
            if to_type and entity_ids[tail_id] != to_type:
                fail(f"{rid}: 关系 {rtype} tail 类型应为 {to_type}，实际 {entity_ids[tail_id]}")
            if entity_ids[head_id] == entity_ids[tail_id]:
                fail(f"{rid}: 关系 {rtype} 出现自环")
            relations_by_split[split][rtype] += 1
        has_negation = any(e.get("negated") for e in entities) or any(r.get("negated") for r in relations)
        is_no_relation = len(relations) == 0
        if has_negation:
            neg_by_split[split]["negation"] += 1
            record_negative_type[rid] = "negation"
        elif is_no_relation:
            neg_by_split[split]["no_relation"] += 1
            record_negative_type[rid] = "no_relation"
        else:
            # 正例必须至少有一条关系
            if len(relations) == 0:
                fail(f"{rid}: 正例没有关系")
        if has_negation and is_no_relation:
            fail(f"{rid}: 同时为否定与空关系，分类不明确")

    # 商品不跨 split
    for product_id, splits in product_splits.items():
        if len(splits) != 1:
            fail(f"product_id 跨 split: {product_id} -> {sorted(splits)}")

    # 负例比例与覆盖校验
    negative_summary: dict[str, Any] = {}
    total_neg = 0
    for split in SPLIT_ORDER:
        total = SPLIT_TARGETS[split]
        neg = neg_by_split[split]["negation"] + neg_by_split[split]["no_relation"]
        total_neg += neg
        ratio = neg / total if total else 0.0
        negative_summary[split] = {
            "total": neg,
            "negation": neg_by_split[split]["negation"],
            "no_relation": neg_by_split[split]["no_relation"],
            "ratio": round(ratio, 4),
        }
        if not (0.2 <= ratio <= 0.3):
            fail(f"{split}: 负例比例 {ratio:.3f} 不在 20%~30%")
    if require_full_coverage:
        for split in SPLIT_ORDER:
            for etype in sorted(entity_types):
                if entities_by_split[split][etype] == 0:
                    fail(f"{split}: 缺少实体类型覆盖 {etype}")
            for rtype in sorted(relation_types):
                if relations_by_split[split][rtype] == 0:
                    fail(f"{split}: 缺少关系类型覆盖 {rtype}")
            for alias in ALIAS_TEXTS:
                if alias_by_split[split][alias] == 0:
                    fail(f"{split}: 缺少别名覆盖 {alias}")

    # augmented 仅允许在 test，且数量应为 4
    if require_full_coverage:
        for split in ("train", "dev"):
            if source_by_split[split]["augmented"]:
                fail(f"{split}: augmented 只应出现在 test")
        if source_by_split["test"]["augmented"] != len(AUGMENTED_CONFIG):
            fail(f"test augmented 数量应为 {len(AUGMENTED_CONFIG)}，实际 {source_by_split['test']['augmented']}")

    if errors:
        preview = "\n".join(f"  - {e}" for e in errors[:30])
        raise SystemExit(f"数据集校验失败（{len(errors)} 项）:\n{preview}")

    source_counts = Counter(r["source"] for r in records)
    negative_total = total_neg
    stats: dict[str, Any] = {
        "counts": dict(counts),
        "negatives": negative_summary,
        "negative_total": negative_total,
        "negative_ratio": round(negative_total / len(records), 4),
        "sources": dict(sorted(source_counts.items())),
        "source_by_split": {s: dict(source_by_split[s]) for s in SPLIT_ORDER},
        "entities_by_split": {s: dict(sorted(entities_by_split[s].items())) for s in SPLIT_ORDER},
        "relations_by_split": {s: dict(sorted(relations_by_split[s].items())) for s in SPLIT_ORDER},
        "aliases_by_split": {s: dict(sorted(alias_by_split[s].items())) for s in SPLIT_ORDER},
        "products_by_split": {
            s: len({r["product_id"] for r in records if r["split"] == s})
            for s in SPLIT_ORDER
        },
        "product_ids_by_split": {
            s: sorted({r["product_id"] for r in records if r["split"] == s})
            for s in SPLIT_ORDER
        },
        "template_isolation": check_template_isolation(),
    }
    return stats


def review_sample_ids(records: list[dict[str, Any]], seed: int) -> dict[str, list[str]]:
    """按 split 分层各抽 10%：train 10 / dev 2 / test 3，共 15 条。"""
    rng = random.Random(f"{seed}:review")
    result: dict[str, list[str]] = {}
    targets = {"train": 10, "dev": 2, "test": 3}
    for split in SPLIT_ORDER:
        ids = sorted(r["id"] for r in records if r["split"] == split)
        result[split] = sorted(rng.sample(ids, targets[split]))
    return result


def record_to_bio(record: dict[str, Any]) -> dict[str, Any]:
    tags = ["O"] * len(record["text"])
    for entity in record["entities"]:
        start, end = entity["start"], entity["end"]
        tags[start] = f"B-{entity['type']}"
        for pos in range(start + 1, end):
            tags[pos] = f"I-{entity['type']}"
    return {
        "id": record["id"],
        "text": record["text"],
        "chars": list(record["text"]),
        "tags": tags,
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(131072), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_review_info(out_dir: Path, selected: dict[str, list[str]]) -> dict[str, Any]:
    """读取人工抽检日志；存在时严格核对 id 覆盖并统计错误。"""
    log_path = out_dir / "review_log.jsonl"
    expected_ids = sorted(i for ids in selected.values() for i in ids)
    if not log_path.exists():
        return {
            "status": "pending",
            "fraction": 0.1,
            "sample_count": len(expected_ids),
            "sample_ids_by_split": selected,
            "log": "review_log.jsonl",
            "errors_found": None,
            "note": "尚未生成 review_log.jsonl；抽检 15 条（train10/dev2/test3）待人工/代理逐条复核。",
        }
    rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    log_ids = sorted(row.get("id") for row in rows)
    if log_ids != expected_ids:
        raise SystemExit(
            "review_log.jsonl 的样本 id 与确定性抽样不一致；"
            f"缺少 {sorted(set(expected_ids) - set(log_ids))}，多出 {sorted(set(log_ids) - set(expected_ids))}"
        )
    errors_found = sum(len(row.get("errors") or []) for row in rows)
    reviewers = sorted({str(row.get("reviewer", "unknown")) for row in rows})
    methods = sorted({str(row.get("method", "unknown")) for row in rows})
    return {
        "status": "completed",
        "fraction": 0.1,
        "sample_count": len(rows),
        "sample_ids_by_split": selected,
        "log": "review_log.jsonl",
        "errors_found": errors_found,
        "reviewers": reviewers,
        "methods": methods,
        "log_sha256": sha256_file(log_path),
    }


def write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")


def build_manifest(
    output_dir: Path,
    records: list[dict[str, Any]],
    stats: dict[str, Any],
    ontology: dict[str, Any],
    seed: int,
    selected_review: dict[str, list[str]],
    review_info: dict[str, Any],
    bio_enabled: bool,
) -> dict[str, Any]:
    files: dict[str, Any] = {}
    for name in ("train.jsonl", "dev.jsonl", "test.jsonl"):
        path = output_dir / name
        files[name] = {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
    bio_files: dict[str, Any] = {}
    if bio_enabled:
        for split in SPLIT_ORDER:
            path = output_dir / "bio" / f"{split}.jsonl"
            bio_files[f"bio/{split}.jsonl"] = {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
    if review_info.get("status") == "completed":
        log_path = output_dir / "review_log.jsonl"
        files["review_log.jsonl"] = {
            "bytes": log_path.stat().st_size,
            "sha256": sha256_file(log_path),
        }

    augmented_paths = []
    for config in AUGMENTED_CONFIG:
        augmented_paths.append({
            "product_id": config["product_id"],
            "source_file": config["source_file"],
            "source_row": config["source_row"],
            "mapping": config["source_mapping"],
            "test_sample_id": None,  # 后面回填
        })
    test_by_product = {r["product_id"]: r["id"] for r in records if r["source"] == "augmented"}
    for item in augmented_paths:
        item["test_sample_id"] = test_by_product.get(item["product_id"])

    source_counts = stats["sources"]
    total = len(records)
    source_composition = {
        source: {
            "count": count,
            "pct": round(count / total * 100, 2),
        }
        for source, count in sorted(source_counts.items())
    }
    # 所有来源都应出现，明确写出 0 的项，方便验收。
    for source in ("real", "augmented", "synthetic"):
        source_composition.setdefault(source, {"count": 0, "pct": 0.0})

    manifest = {
        "dataset": "bugu-kg-extraction-mvp",
        "version": "1.0.0",
        "built_on": BUILD_DATE,
        "seed": seed,
        "spec": {
            "data_spec": f"{ASSET_MODEL_REL}/数据规范.md",
            "data_spec_version": "0.1",
            "ontology": ONTOLOGY_REL,
            "ontology_schema_version": ontology.get("schema_version"),
            "entity_types": ontology["extraction_training"]["entity_types"],
            "relation_types": ontology["extraction_training"]["relation_types"],
            "script": "apps/api/scripts/kg/make_dataset.py",
        },
        "split_strategy": "group_by_product_id",
        "test_frozen": True,
        "counts": {
            spl: {
                "records": stats["counts"][spl],
                "products": stats["products_by_split"][spl],
                "sources": stats["source_by_split"][spl],
                "negatives": stats["negatives"][spl],
            }
            for spl in SPLIT_ORDER
        },
        "total": {
            "records": total,
            "products": sum(stats["products_by_split"].values()),
            "negative_records": stats["negative_total"],
            "negative_ratio": stats["negative_ratio"],
        },
        "sources": source_counts,
        "source_composition": source_composition,
        "source_statement": (
            "仓库未提供可直接使用的真实商家商品原文，本数据集 real=0；"
            "augmented=4 来自历史 reviewed JSONL 的标签事实并用 test 专用模板重述，"
            "但这些历史标注记录本身标注为模拟/QA 数据，不等同真实商家文案；"
            "synthetic=146 为脚本模板合成。所有合成/派生均如实标记。"
        ),
        "synthetic_generation": (
            "按品类事实槽位（工艺/罩杯/版型/里裆/面料/卖点/场景）循环组合，"
            "split 间使用不同模板句，部分含否定/冲突，部分为无关系样衣说明；"
            "负例为硬负例（否定或空关系）。"
        ),
        "augmented_sources": augmented_paths,
        "template_isolation": stats["template_isolation"],
        "coverage": {
            "entities_by_split": stats["entities_by_split"],
            "relations_by_split": stats["relations_by_split"],
            "aliases_by_split": stats["aliases_by_split"],
            "alias_texts": list(ALIAS_TEXTS),
            "required_entity_types": ontology["extraction_training"]["entity_types"],
            "required_relation_types": ontology["extraction_training"]["relation_types"],
        },
        "review": {
            **review_info,
            "selection_seed": f"{seed}:review",
            "sampling": "per-split stratified random 10% (train10/dev2/test3)",
            "limitation": "抽检执行者为构建 agent（非外部人类标注员）；正式训练/上线前建议由人工再抽检。",
        },
        "bio": {
            "enabled": bio_enabled,
            "format": "每行 {id,text,chars,tags}；tags 为字符级 BIO，O 为非实体字符",
            "files": bio_files if bio_enabled else {},
        },
        "files": files,
        "product_ids_by_split": stats["product_ids_by_split"],
        "reproduce": {
            "command": f"apps/api/.venv/bin/python apps/api/scripts/kg/make_dataset.py --seed {seed}" + (" --bio" if bio_enabled else ""),
            "check_command": "apps/api/.venv/bin/python apps/api/scripts/kg/make_dataset.py --check-only",
            "python": "stdlib only",
        },
    }
    return manifest


def build_datacard(manifest: dict[str, Any], stats: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 布谷织译 KG 抽取训练数据集卡")
    lines.append("")
    lines.append(f"- 数据集：`{manifest['dataset']}` v{manifest['version']}（MVP 小规模种子集）")
    lines.append(f"- 构建日期：{manifest['built_on']}；随机种子：`{manifest['seed']}`")
    lines.append(
        f"- 规范：`{ASSET_MODEL_REL}/数据规范.md` v0.1；本体：`{ONTOLOGY_REL}`"
        "（schema v0.2.0 的 `extraction_training` 层）"
    )
    lines.append("- 脚本：`apps/api/scripts/kg/make_dataset.py`")
    lines.append("")
    lines.append("## 1. 概览")
    lines.append("")
    lines.append("| split | 样本数 | 商品数 | synthetic | augmented | real | 负例数 | 负例比例 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
    for spl in SPLIT_ORDER:
        c = manifest["counts"][spl]
        src = c["sources"]
        neg = c["negatives"]
        lines.append(
            f"| {spl} | {c['records']} | {c['products']} | {src.get('synthetic', 0)} | "
            f"{src.get('augmented', 0)} | {src.get('real', 0)} | {neg['total']} | {neg['ratio']:.1%} |"
        )
    lines.append(
        f"| **合计** | **{manifest['total']['records']}** | **{manifest['total']['products']}** | "
        f"**{manifest['sources'].get('synthetic', 0)}** | **{manifest['sources'].get('augmented', 0)}** | "
        f"**{manifest['sources'].get('real', 0)}** | **{manifest['total']['negative_records']}** | "
        f"**{manifest['total']['negative_ratio']:.1%}** |"
    )
    lines.append("")
    lines.append("## 2. 来源与诚实标注")
    lines.append("")
    lines.append("**真实/合成比例（按样本数）：**")
    lines.append("")
    comp = manifest["source_composition"]
    lines.append(f"- `real`（真实商家文案/真实人工标注原文）：{comp['real']['count']} 条（{comp['real']['pct']}%）。")
    lines.append(f"- `augmented`（历史 reviewed 标签事实派生，文本重述）：{comp['augmented']['count']} 条（{comp['augmented']['pct']}%）。")
    lines.append(f"- `synthetic`（模板合成）：{comp['synthetic']['count']} 条（{comp['synthetic']['pct']}%）。")
    lines.append("")
    lines.append(
        "**诚实说明：** " + manifest["source_statement"]
    )
    lines.append("")
    lines.append("augmented 来源明细（均为 bra，历史 reviewed 导出本身含“模拟/QA”标记，不是真实商家数据）：")
    lines.append("")
    lines.append("| test 样本 | product_id | 来源文件 | 行 | 映射说明 |")
    lines.append("|---|---|---|---:|---|")
    for item in manifest["augmented_sources"]:
        lines.append(
            f"| {item['test_sample_id']} | `{item['product_id']}` | `{item['source_file']}` | {item['source_row']} | {item['mapping']} |"
        )
    lines.append("")
    lines.append("合成方式：")
    lines.append("")
    lines.append("- " + manifest["synthetic_generation"])
    lines.append("- 正例：同一商品的两条文案共享一致的商品事实，分别用不同句式表述。")
    lines.append("- 负例：否定句保留 `negated=true` 的实体/关系（如“不是无钢圈”“不是纯棉”）；无关系样本只保留 Product 实体、`relations=[]`。")
    lines.append("- 不存在未授权的用户评价、详情页抓取或个人信息；没有把备份数据库或生成记录当作真实数据。")
    lines.append("")
    lines.append("## 3. 切分与防泄漏")
    lines.append("")
    lines.append("- 先按 `product_id` 分组，再切分；同一商品的全部样本只出现在一个 split。")
    lines.append("- `train=100`（50 商品）、`dev=20`（10 商品）、`test=30`（17 商品：13 合成商品 + 4 augmented 商品）。")
    lines.append("- `test` 视为冻结集；`manifest.json` 记录各文件 SHA-256，可用于后续核对未被改动。")
    lines.append("- 正/负/无关系模板按 split 分表维护，train 与 test 不复用同一模板句；模板列表见 `manifest.json` 的 `template_isolation` 与脚本。")
    lines.append("- 同一 product_id 不跨 split；4 条 augmented 商品仅在 test，避免测试信息泄漏到训练。")
    lines.append("")
    lines.append("## 4. 标签覆盖")
    lines.append("")
    lines.append("实体类型：`" + "`、`".join(manifest["spec"]["entity_types"]) + "`。")
    lines.append("关系类型：`" + "`、`".join(manifest["spec"]["relation_types"]) + "`。")
    lines.append("")
    lines.append("| 类型 | train | dev | test | 合计 |")
    lines.append("|---|---:|---:|---:|---:|")
    for etype in sorted(manifest["spec"]["entity_types"]):
        row = [stats["entities_by_split"][s].get(etype, 0) for s in SPLIT_ORDER]
        lines.append(f"| {etype} | {row[0]} | {row[1]} | {row[2]} | {sum(row)} |")
    lines.append("")
    lines.append("| 关系 | train | dev | test | 合计 |")
    lines.append("|---|---:|---:|---:|---:|")
    for rtype in manifest["spec"]["relation_types"]:
        row = [stats["relations_by_split"][s].get(rtype, 0) for s in SPLIT_ORDER]
        lines.append(f"| {rtype} | {row[0]} | {row[1]} | {row[2]} | {sum(row)} |")
    lines.append("")
    lines.append("别名覆盖（实体原文计数，value 归一化值仍为“无钢圈”）：")
    lines.append("")
    lines.append("| 别名 | train | dev | test | 合计 |")
    lines.append("|---|---:|---:|---:|---:|")
    for alias in ALIAS_TEXTS:
        row = [stats["aliases_by_split"][s].get(alias, 0) for s in SPLIT_ORDER]
        lines.append(f"| {alias} | {row[0]} | {row[1]} | {row[2]} | {sum(row)} |")
    lines.append("")
    lines.append("## 5. 负例与困难样本")
    lines.append("")
    lines.append("| split | 否定样本 | 无关系样本 | 负例合计 | 比例 |")
    lines.append("|---|---:|---:|---:|---:|")
    for spl in SPLIT_ORDER:
        n = stats["negatives"][spl]
        lines.append(f"| {spl} | {n['negation']} | {n['no_relation']} | {n['total']} | {n['ratio']:.1%} |")
    lines.append("")
    lines.append("- 否定样本既标注被否定的实体（`entities[].negated=true`），也标注被否定的关系（`relations[].negated=true`），同时保留句中仍然成立的正向事实。")
    lines.append("- 无关系样本是纯展示/拍摄说明，仅含 Product 实体、`relations=[]`，用于训练关系抽取的“无关系”判定。")
    lines.append("- 负例占比为 20%~30% 区间；每个 split 都覆盖否定与无关系两类。")
    lines.append("")
    lines.append("## 6. 人工抽检 / 复核")
    lines.append("")
    review = manifest["review"]
    lines.append(f"- 抽样：{review['sampling']}；共 {review['sample_count']} 条（10%）。")
    lines.append(f"- 状态：`{review['status']}`；抽检日志：`{review['log']}`。")
    if review["status"] == "completed":
        lines.append(
            f"- 复核者：{', '.join(review.get('reviewers', []))}；发现错误数：{review.get('errors_found')}。"
        )
        lines.append(f"- 日志 SHA-256：`{review.get('log_sha256')}`")
    else:
        lines.append("- 尚未生成 review_log.jsonl；正式使用前需完成抽检并记录错误（含 0 错误也要记录）。")
    lines.append("- 说明：" + review["limitation"])
    lines.append("- 复核记录字段：样本 id、split、复核者、方法、各项检查（span/类型/关系/否定/复制来源）与 errors 列表。错误分类对齐数据规范：漏标、错标、边界错、关系方向错、否定漏标、重复样本。")
    lines.append("")
    lines.append("## 7. 文件与可复现性")
    lines.append("")
    lines.append("| 文件 | 字节数 | SHA-256 |")
    lines.append("|---|---:|---|")
    for name, info in manifest["files"].items():
        lines.append(f"| `{name}` | {info['bytes']} | `{info['sha256']}` |")
    for name, info in manifest.get("bio", {}).get("files", {}).items():
        lines.append(f"| `{name}` | {info['bytes']} | `{info['sha256']}` |")
    lines.append("")
    lines.append("复现命令（仓库根目录）：")
    lines.append("")
    lines.append("```bash")
    lines.append(manifest["reproduce"]["command"])
    lines.append(manifest["reproduce"]["check_command"])
    lines.append("```")
    lines.append("")
    lines.append("BIO 标签由脚本 `--bio` 按字符级 B-/I- 生成；主训练格式仍是实体 span + 关系 JSONL，BIO 不是唯一格式。")
    lines.append("")
    lines.append("## 8. 使用限制与建议")
    lines.append("")
    lines.append("- 本数据集只有 150 条，适合验证 NER+RE 训练/评测流程，不足以支撑稳定指标或论文结论；建议后续采集更多授权文案并扩量。")
    lines.append("- 数据高度模板化（146 条合成 + 4 条模板重述），模型可能学到模板/词面捷径；测试集模板与训练隔离，但仍需用真实独立测试集复验。")
    lines.append("- 7 个关系类型只在 ontology 的 `extraction_training` 层定义（`training_only`），不改变生产图谱 13 类节点/12 条边契约，也不应直接进入 `build_triples.py`。")
    lines.append("- `augmented` 的标签事实来自历史 reviewed JSONL，但那些 reviewed 本身是 QA/模拟数据；不能据此宣称真实商家数据比例或真实人工标注一致性。")
    lines.append("- 10% 抽检由构建 agent 执行，不是独立第三方人工复核；正式训练前建议人工按规范进行双人标注/抽检并记录一致性。")
    lines.append("- 未生成 BIO 时，可用 `--bio` 重新生成；BIO 只是 NER 辅助格式，关系抽取仍使用 `relations`。")
    lines.append("")
    return "\n".join(lines)


def write_dataset(
    output_dir: Path,
    records: list[dict[str, Any]],
    ontology: dict[str, Any],
    stats: dict[str, Any],
    seed: int,
    bio_enabled: bool,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for split in SPLIT_ORDER:
        write_jsonl(output_dir / f"{split}.jsonl", [r for r in records if r["split"] == split])
    if bio_enabled:
        for split in SPLIT_ORDER:
            bio_records = [record_to_bio(r) for r in records if r["split"] == split]
            write_jsonl(output_dir / "bio" / f"{split}.jsonl", bio_records)

    # 检查主 JSONL 与 BIO 总大小 < 2MB（验收要求）。
    jsonl_files = [output_dir / f"{split}.jsonl" for split in SPLIT_ORDER]
    if bio_enabled:
        jsonl_files += [output_dir / "bio" / f"{split}.jsonl" for split in SPLIT_ORDER]
    total_bytes = sum(path.stat().st_size for path in jsonl_files)
    if total_bytes >= 2 * 1024 * 1024:
        raise SystemExit(f"JSONL 总大小 {total_bytes} 达到/超过 2MB 限制，请检查生成规模。")

    selected_review = review_sample_ids(records, seed)
    review_info = load_review_info(output_dir, selected_review)
    manifest = build_manifest(
        output_dir, records, stats, ontology, seed, selected_review, review_info, bio_enabled
    )
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    datacard = build_datacard(manifest, stats)
    (output_dir / "数据卡.md").write_text(datacard + "\n", encoding="utf-8")


def check_existing(output_dir: Path, ontology: dict[str, Any]) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for split in SPLIT_ORDER:
        path = output_dir / f"{split}.jsonl"
        if not path.exists():
            raise SystemExit(f"缺少产物文件: {path}")
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            if record.get("split") != split:
                raise SystemExit(f"{path}: 记录 split={record.get('split')} 与文件不一致")
            records.append(record)
    stats = validate_records(records, ontology)
    total_jsonl = sum((output_dir / f"{split}.jsonl").stat().st_size for split in SPLIT_ORDER)
    bio_dir = output_dir / "bio"
    if bio_dir.exists():
        total_jsonl += sum((bio_dir / f"{split}.jsonl").stat().st_size for split in SPLIT_ORDER if (bio_dir / f"{split}.jsonl").exists())
    if total_jsonl >= 2 * 1024 * 1024:
        raise SystemExit(f"JSONL 总大小 {total_jsonl} 达到/超过 2MB 限制")
    # 校验 manifest 若存在：文件哈希与当前数据一致
    manifest_path = output_dir / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for name, info in manifest.get("files", {}).items():
            path = output_dir / name
            if not path.exists():
                raise SystemExit(f"manifest 引用的文件缺失: {name}")
            if sha256_file(path) != info["sha256"]:
                raise SystemExit(f"manifest 哈希不匹配: {name}")
        for name, info in manifest.get("bio", {}).get("files", {}).items():
            path = output_dir / name
            if not path.exists():
                raise SystemExit(f"manifest 引用的 BIO 文件缺失: {name}")
            if sha256_file(path) != info["sha256"]:
                raise SystemExit(f"manifest 哈希不匹配: {name}")
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建/校验布谷织译 KG 抽取训练集（150 条）")
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="输出目录（默认 apps/api/scripts/kg/assets/model/dataset）",
    )
    parser.add_argument("--ontology", default=str(DEFAULT_ONTOLOGY), help="ontology.json 路径")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="随机种子（模板与抽检）")
    parser.add_argument("--bio", action="store_true", help="额外生成字符级 BIO 标签文件到 <output>/bio/")
    parser.add_argument("--check-only", action="store_true", help="只校验已有 train/dev/test.jsonl，不写文件")
    args = parser.parse_args(argv)
    output_dir = Path(args.output).resolve()
    ontology = load_ontology(Path(args.ontology).resolve())

    if args.check_only:
        stats = check_existing(output_dir, ontology)
        print(f"OK: {stats['counts']}；负例 {stats['negative_total']} ({stats['negative_ratio']:.1%})；schema/关系/切分/覆盖 0 错误")
        return 0

    records = generate_records(args.seed)
    stats = validate_records(records, ontology)
    write_dataset(output_dir, records, ontology, stats, args.seed, bio_enabled=args.bio)
    manifest = json.loads((output_dir / "manifest.json").read_text(encoding="utf-8"))
    total_bytes = sum(info["bytes"] for info in manifest["files"].values()) + sum(
        info["bytes"] for info in manifest.get("bio", {}).get("files", {}).values()
    )
    print(f"已写入 {output_dir}")
    print(f"条数: train={stats['counts']['train']} dev={stats['counts']['dev']} test={stats['counts']['test']} (total=150)")
    print(f"来源: {stats['sources']}")
    print(f"负例: {stats['negative_total']} ({stats['negative_ratio']:.1%}) by_split={ {s: stats['negatives'][s]['total'] for s in SPLIT_ORDER} }")
    print(f"别名覆盖: {stats['aliases_by_split']}")
    print(f"JSONL/manifest 引用文件总大小: {total_bytes} bytes；review_status={manifest['review']['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
