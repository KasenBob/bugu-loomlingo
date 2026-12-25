"""KG 抽取 MVP 的公共工具：数据读取、字符级 BIO 对齐、关系输入构造、指标计算。

本文件只用于离线实验（t123），不被 apps/api/app 生产代码导入。
实体识别任务与关系分类任务分别使用独立的 BERT 分类头，训练/推理脚本共用这里的
数据转换与评估函数，保证 metrics 与 predictions_test.jsonl 使用同一套匹配口径。
"""

from __future__ import annotations

import json
import random
from collections.abc import Iterable
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[4]
KG_ASSET_DIR = Path(__file__).resolve().parent / "assets" / "model"
DEFAULT_DATA_DIR = KG_ASSET_DIR / "dataset"
DEFAULT_ONTOLOGY = REPO_ROOT / "apps" / "api" / "app" / "data" / "kg" / "ontology.json"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "models" / "kg-extractor"
DEFAULT_ARTIFACT_DIR = KG_ASSET_DIR

# BERT 词表自带的 [unused1]~[unused4] 作为实体边界标记。
# 不能把 "[unused1]" 直接拼进文本再交给 tokenizer：普通词表切分会把方括号拆开，
# 必须先用 offset_mapping 找到字符边界对应的 token 下标，再手工插入 marker token id。
HEAD_START_ID = "[unused1]"
HEAD_END_ID = "[unused2]"
TAIL_START_ID = "[unused3]"
TAIL_END_ID = "[unused4]"
NONE_RELATION = "NONE"

# ontology 感知实验：用 BERT 词表里未被使用的 token 表示实体类型。
# 这些 token 与实体边界 marker 一样手工插入，不经过普通文本分词。
TYPE_TOKEN_TEMPLATE = "[unused{}]"
TYPE_TOKEN_START = 5

# 训练集/ontology 中关系允许的头尾类型；NONE 永远允许。
# 说明：HAS_FEATURE 允许 Product/Craft -> Feature（旧合成数据有 Craft->Feature）。
RELATION_ENDPOINT_TYPES = {
    "HAS_CRAFT": {("Product", "Craft")},
    "HAS_CUP": {("Product", "Cup")},
    "HAS_STRAP": {("Product", "Strap")},
    "HAS_FABRIC": {("Product", "Fabric")},
    "HAS_TRIM": {("Product", "Trim")},
    "HAS_FEATURE": {("Product", "Feature"), ("Craft", "Feature")},
    "HAS_FIT": {("Product", "Fit")},
    "HAS_GUSSET": {("Product", "Gusset")},
    "SUITABLE_FOR": {("Product", "Scenario")},
}


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)


def load_ontology_labels(ontology_path: str | Path = DEFAULT_ONTOLOGY) -> tuple[list[str], list[str]]:
    """从 ontology 的 extraction_training 层读取实体/关系标签（唯一标签来源）。"""
    ontology = json.loads(Path(ontology_path).read_text(encoding="utf-8"))
    layer = ontology.get("extraction_training")
    if not layer:
        raise ValueError(f"ontology 缺少 extraction_training 层：{ontology_path}")
    entity_types = list(layer["entity_types"])
    relation_types = list(layer["relation_types"])
    return entity_types, relation_types


def entity_type_token_ids(tokenizer, entity_types: list[str]) -> dict[str, int]:
    """给每个实体类型分配一个 [unusedN] token，用作关系输入的实体类型提示。"""
    ids = {}
    for i, etype in enumerate(entity_types):
        token = TYPE_TOKEN_TEMPLATE.format(TYPE_TOKEN_START + i)
        ids[etype] = int(tokenizer.convert_tokens_to_ids(token))
        if ids[etype] == tokenizer.unk_token_id:
            raise ValueError(f"模型词表缺少类型 token {token}")
    return ids


def allowed_relation_ids(
    head_type: str,
    tail_type: str,
    rel_label2id: dict[str, int],
) -> list[int]:
    """按 ontology endpoint 规则返回该实体类型对允许的关系 id（含 NONE）。"""
    allowed = [rel_label2id[NONE_RELATION]]
    for relation, pairs in RELATION_ENDPOINT_TYPES.items():
        if (head_type, tail_type) in pairs and relation in rel_label2id:
            allowed.append(rel_label2id[relation])
    return sorted(set(allowed))


def relation_types_from_data(rows: Iterable[dict[str, Any]]) -> set[str]:
    return {r["relation"] for row in rows for r in row.get("relations", [])}


def entity_types_from_data(rows: Iterable[dict[str, Any]]) -> set[str]:
    return {e["type"] for row in rows for e in row.get("entities", [])}


def char_bio_tags(text: str, entities: list[dict[str, Any]]) -> list[str]:
    """把实体 span（字符左闭右开）转成字符级 BIO 标签。

    数据中实体互不重叠；这里做一次显式检查，避免训练时静默覆盖。
    """
    tags = ["O"] * len(text)
    for ent in entities:
        start, end = int(ent["start"]), int(ent["end"])
        if not (0 <= start < end <= len(text)):
            raise ValueError(f"实体越界：{ent}")
        if text[start:end] != ent["text"]:
            raise ValueError(f"实体文本与 span 不一致：{ent} / {text[start:end]}")
        if any(tags[i] != "O" for i in range(start, end)):
            raise ValueError(f"实体重叠：{ent}")
        tags[start] = f"B-{ent['type']}"
        for i in range(start + 1, end):
            tags[i] = f"I-{ent['type']}"
    return tags


def build_label_maps(entity_types: list[str], relation_types: list[str]):
    ner_labels = ["O"]
    for etype in entity_types:
        ner_labels.extend([f"B-{etype}", f"I-{etype}"])
    ner_label2id = {label: i for i, label in enumerate(ner_labels)}
    ner_id2label = {i: label for label, i in ner_label2id.items()}
    relation_labels = list(relation_types) + [NONE_RELATION]
    rel_label2id = {label: i for i, label in enumerate(relation_labels)}
    rel_id2label = {i: label for label, i in rel_label2id.items()}
    return ner_labels, ner_label2id, ner_id2label, relation_labels, rel_label2id, rel_id2label


# 边界词表修正：把 NER 切碎的 3/4杯、全罩杯、固定/交叉 等恢复成完整实体会话。
# 只修正 Cup / Strap 的少数固定写法，不引入训练数据之外的业务规则。
BOUNDARY_LEXICON = {
    "Cup": ["1/2 杯", "3/4 杯", "全罩杯"],
    "Strap": ["固定", "可拆卸", "交叉", "无肩带"],
    "Craft": ["果冻条+无钢圈", "果冻条", "无感标签", "无钢圈"],
}


def apply_boundary_lexicon(text: str, entities: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按词表把被 NER 切碎的 Cup/Strap 边界合并成完整实体。

    只在原文确实出现词表短语、且该短语与已有实体重叠时替换；不凭空新增实体。
    """
    norm_chars: list[str] = []
    norm_pos: list[int] = []
    for idx, ch in enumerate(text):
        if ch.isspace():
            continue
        norm_chars.append(ch)
        norm_pos.append(idx)
    norm_text = "".join(norm_chars)
    matches: list[tuple[int, int, str, str]] = []
    for etype, options in BOUNDARY_LEXICON.items():
        for option in options:
            needle = "".join(option.split())
            start = norm_text.find(needle)
            while start != -1:
                end = start + len(needle)
                orig_start = norm_pos[start]
                orig_end = norm_pos[end - 1] + 1
                matches.append((orig_start, orig_end, etype, option))
                start = norm_text.find(needle, start + 1)
    if not matches:
        return entities
    # 长短语优先；与已有实体重叠的整段删除，再放入完整实体。
    matches.sort(key=lambda x: (x[1] - x[0]), reverse=True)
    result = list(entities)
    for start, end, etype, option in matches:
        overlapping = [e for e in result if e["start"] < end and start < e["end"]]
        if not overlapping:
            continue
        if len(overlapping) == 1 and overlapping[0]["text"] == option and overlapping[0]["type"] == etype:
            continue
        result = [e for e in result if not (e["start"] < end and start < e["end"])]
        result.append({"id": f"lex-{start}-{end}", "type": etype, "text": text[start:end], "start": start, "end": end})
    result.sort(key=lambda e: (e["start"], -(e["end"] - e["start"])))
    return result


def normalize_kg_text(text: str) -> tuple[str, list[int]]:
    """给 KG 推理用的轻量规范化，并返回“规范化字符 -> 原文字符下标”的映射。

    只做空格收敛，不改写实词，保证实体文本/偏移能映射回原文：
    - 去掉首尾空格；
    - 中文/数字/单位/斜杠/百分号之间的空格去掉，避免 `3/4 杯`、`锦纶 82% / 氨纶 18%` 被切碎；
    - 两个 ASCII 单词之间保留一个空格，避免破坏英文。
    """
    chars: list[str] = []
    mapping: list[int] = []
    pending_space: int | None = None
    for idx, ch in enumerate(text):
        if ch.isspace():
            if chars and pending_space is None:
                pending_space = idx
            continue
        if pending_space is not None and chars:
            prev = chars[-1]
            keep = (prev.isascii() and prev.isalnum()) and (ch.isascii() and ch.isalnum())
            if keep:
                chars.append(" ")
                mapping.append(pending_space)
        chars.append(ch)
        mapping.append(idx)
        pending_space = None
    return "".join(chars), mapping


def map_spans_to_original(entities: list[dict[str, Any]], mapping: list[int], original_text: str) -> list[dict[str, Any]]:
    """把规范化文本上的实体偏移映射回原文，并保留原文实际片段。"""
    out: list[dict[str, Any]] = []
    for e in entities:
        start, end = int(e["start"]), int(e["end"])
        if start < 0 or end <= start or end > len(mapping):
            continue
        orig_start = mapping[start]
        orig_end = mapping[end - 1] + 1
        out.append({**e, "start": orig_start, "end": orig_end, "text": original_text[orig_start:orig_end]})
    return out


def ner_features(
    record: dict[str, Any],
    tokenizer,
    ner_label2id: dict[str, int],
    max_length: int = 128,
) -> dict[str, Any]:
    """把一条文本编码成 token 级 BIO 标签；特殊 token 与续接子词标 -100 忽略。"""
    text = record["text"]
    # 先校验 span 合法性（与 char_bio_tags 相同规则），再用 token 偏移与实体 span 重叠关系打标。
    # 这样即使英文/数字被切成多字子词（如 "82"），也不会因为按起始字符取 tag 而漏标实体。
    char_bio_tags(text, record.get("entities", []))
    spans = [(int(e["start"]), int(e["end"]), e["type"]) for e in record.get("entities", [])]
    enc = tokenizer(
        text,
        add_special_tokens=True,
        truncation=True,
        max_length=max_length,
        return_offsets_mapping=True,
    )
    labels: list[int] = []
    for offset in enc["offset_mapping"]:
        start, end = offset
        if end <= start:
            labels.append(-100)
            continue
        hit = next((sp for sp in spans if sp[0] < end and start < sp[1]), None)
        if hit is None:
            labels.append(ner_label2id["O"])
        else:
            prefix = "B" if start <= hit[0] else "I"
            label = f"{prefix}-{hit[2]}"
            labels.append(ner_label2id.get(label, ner_label2id["O"]))
    return {
        "id": record["id"],
        "text": text,
        "input_ids": enc["input_ids"],
        "attention_mask": enc["attention_mask"],
        "labels": labels,
        "offset_mapping": [tuple(x) for x in enc["offset_mapping"]],
    }


def decode_entities(
    text: str,
    offsets: list[tuple[int, int]],
    pred_ids: list[int],
    id2label: dict[int, str],
) -> list[dict[str, Any]]:
    """把 token 级预测 BIO 解码成字符级实体 span；忽略 -100 与特殊 token。"""
    entities: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    def flush():
        nonlocal cur
        if cur is not None:
            cur["text"] = text[cur["start"]:cur["end"]]
            entities.append(cur)
            cur = None

    for (start, end), pred in zip(offsets, pred_ids):
        if end <= start or pred == -100:
            continue
        label = id2label[int(pred)]
        if label == "O":
            flush()
            continue
        prefix, etype = label.split("-", 1)
        if prefix == "B" or cur is None or cur["type"] != etype or start > cur["end"]:
            flush()
            cur = {"start": int(start), "end": int(end), "type": etype}
        else:
            cur["end"] = max(cur["end"], int(end))
    flush()
    return entities


def _token_index_for_char(offsets: list[tuple[int, int]], pos: int, prefer_end: bool = False) -> int:
    """找到字符位置 pos 对应的 token 插入点（返回插入下标）。

    实体边界可能落在任意字符位置；BERT 按字切分时 pos 通常正好是某个 token 的 start。
    对跨字子词（英文/数字），start 边界取第一个覆盖 pos 的 token 之前，end 边界取最后一个
    覆盖 pos-1 的 token 之后，保证标记包住完整实体。
    """
    if pos <= 0:
        return 0
    if prefer_end:
        # 找到覆盖 pos-1 的最后一个 token 后
        idx = 0
        for i, (s, e) in enumerate(offsets):
            if e <= s:
                continue
            if s < pos:
                idx = i + 1
            else:
                break
        return idx
    for i, (s, e) in enumerate(offsets):
        if e <= s:
            continue
        if s >= pos:
            return i
    return len([x for x in offsets if x[1] > x[0]])


def build_relation_input(
    text: str,
    head: dict[str, Any],
    tail: dict[str, Any],
    tokenizer,
    marker_ids: dict[str, int],
    type_ids: dict[str, int] | None = None,
    max_length: int = 160,
) -> tuple[list[int], list[int]]:
    """构造关系分类输入：原文 + 四个实体边界 marker + 可选实体类型 token。

    实体类型 token 用 [unused5] 起的未用词表项，与边界 marker 一样手工插入，
    不进入自然文本 offset；不拼接关系候选答案。关系标签集合来自 ontology，
    推理阶段还会由 allowed_relation_ids() 对非法头尾类型组合做 logits 屏蔽。
    """
    enc = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)
    offsets = [(int(s), int(e)) for s, e in enc["offset_mapping"]]
    ids = list(enc["input_ids"])
    # 四个插入点：同一位置按 end 先、start 后排序，形成连续 marker 顺序 [head_end][tail_start] 等
    inserts: list[tuple[int, int, int]] = []
    head_type_id = (type_ids or {}).get(str(head.get("type", "")))
    tail_type_id = (type_ids or {}).get(str(tail.get("type", "")))
    inserts.append((_token_index_for_char(offsets, int(head["start"]), prefer_end=False), 1, marker_ids[HEAD_START_ID]))
    inserts.append((_token_index_for_char(offsets, int(head["end"]), prefer_end=True), 0, marker_ids[HEAD_END_ID]))
    inserts.append((_token_index_for_char(offsets, int(tail["start"]), prefer_end=False), 1, marker_ids[TAIL_START_ID]))
    inserts.append((_token_index_for_char(offsets, int(tail["end"]), prefer_end=True), 0, marker_ids[TAIL_END_ID]))
    # 类型 token 放在边界 marker 之前（同插入点优先级 2），不占自然文本 offset。
    if head_type_id is not None:
        inserts.append((_token_index_for_char(offsets, int(head["start"]), prefer_end=False), 2, head_type_id))
    if tail_type_id is not None:
        inserts.append((_token_index_for_char(offsets, int(tail["start"]), prefer_end=False), 2, tail_type_id))
    inserts.sort(key=lambda x: (x[0], x[1]))
    out_ids: list[int] = []
    cursor = 0
    for idx, _, marker in inserts:
        out_ids.extend(ids[cursor:idx])
        out_ids.append(marker)
        cursor = idx
    out_ids.extend(ids[cursor:])
    cls_id = tokenizer.cls_token_id
    sep_id = tokenizer.sep_token_id
    out_ids = [cls_id] + out_ids + [sep_id]
    out_ids = out_ids[:max_length]
    return out_ids, [1] * len(out_ids)


def relation_pair_instances(
    record: dict[str, Any],
    tokenizer,
    rel_label2id: dict[str, int],
    marker_ids: dict[str, int],
    type_ids: dict[str, int] | None = None,
    max_length: int = 160,
    split: str = "train",
    seed: int = 42,
    negative_ratio: float | None = None,
) -> list[dict[str, Any]]:
    """枚举一条样本内所有有序实体对，生成关系分类样本。

    关系候选来自 ontology 的 relation_types + NONE；不按类型过滤实体对，避免把领域/范围
    规则硬编码进输入。训练时可按 negative_ratio 确定性采样负例；dev/test 用全部实体对
    以和 micro F1 口径一致。
    """
    text = record["text"]
    entities = record.get("entities", [])
    gold: dict[tuple[str, str], dict[str, Any]] = {}
    for rel in record.get("relations", []):
        gold[(rel["head"], rel["tail"])] = rel
    all_pairs = []
    for h in entities:
        for t in entities:
            if h["id"] == t["id"]:
                continue
            all_pairs.append((h, t))
    positives = [(h, t) for h, t in all_pairs if (h["id"], t["id"]) in gold]
    negatives = [(h, t) for h, t in all_pairs if (h["id"], t["id"]) not in gold]
    if negative_ratio is not None and split == "train" and positives:
        rng = random.Random(f"{seed}:{record['id']}")
        cap = max(1, int(len(positives) * negative_ratio))
        rng.shuffle(negatives)
        negatives = negatives[:cap]
    out = []
    for h, t in positives + negatives:
        rel = gold.get((h["id"], t["id"]))
        label = rel["relation"] if rel else NONE_RELATION
        input_ids, attention_mask = build_relation_input(
            text, h, t, tokenizer, marker_ids, type_ids=type_ids, max_length=max_length
        )
        out.append(
            {
                "record_id": record["id"],
                "input_ids": input_ids,
                "attention_mask": attention_mask,
                "label": rel_label2id[label],
                "head": {k: h[k] for k in ("id", "type", "text", "start", "end")},
                "tail": {k: t[k] for k in ("id", "type", "text", "start", "end")},
                "relation": label,
                "allowed_relation_ids": allowed_relation_ids(h["type"], t["type"], rel_label2id),
                "negated": bool(rel.get("negated", False)) if rel else False,
            }
        )
    return out


def prf(correct: int, pred: int, gold: int) -> dict[str, float]:
    precision = correct / pred if pred else 0.0
    recall = correct / gold if gold else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {"precision": precision, "recall": recall, "f1": f1, "predicted": pred, "gold": gold, "correct": correct}


def entity_metrics(
    gold_rows: list[dict[str, Any]],
    pred_entities_by_id: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """严格 span+type 精确匹配的实体 micro/per-type 指标。"""
    counts: dict[str, dict[str, int]] = {}

    for row in gold_rows:
        gold = {(e["start"], e["end"], e["type"]) for e in row.get("entities", [])}
        pred = {(e["start"], e["end"], e["type"]) for e in pred_entities_by_id.get(row["id"], [])}
        for t in {x[2] for x in gold}:
            counts.setdefault(t, {"correct": 0, "pred": 0, "gold": 0})
        for t in {x[2] for x in pred}:
            counts.setdefault(t, {"correct": 0, "pred": 0, "gold": 0})
        for t in list(counts.keys()):
            g = {x for x in gold if x[2] == t}
            p = {x for x in pred if x[2] == t}
            counts[t]["gold"] += len(g)
            counts[t]["pred"] += len(p)
            counts[t]["correct"] += len(g & p)
    total = {"correct": sum(c["correct"] for c in counts.values()), "pred": sum(c["pred"] for c in counts.values()), "gold": sum(c["gold"] for c in counts.values())}
    return {
        "micro": prf(total["correct"], total["pred"], total["gold"]),
        "per_type": {t: prf(c["correct"], c["pred"], c["gold"]) for t, c in sorted(counts.items())},
    }


def triple_key(head: dict[str, Any], tail: dict[str, Any], relation: str) -> tuple:
    return (
        int(head["start"]), int(head["end"]), head["type"],
        relation,
        int(tail["start"]), int(tail["end"]), tail["type"],
    )


def gold_triples(row: dict[str, Any]) -> list[tuple]:
    em = {e["id"]: e for e in row.get("entities", [])}
    out = []
    for rel in row.get("relations", []):
        h, t = em.get(rel["head"]), em.get(rel["tail"])
        if h is None or t is None:
            continue
        out.append(triple_key(h, t, rel["relation"]))
    return out


def relation_metrics(
    gold_rows: list[dict[str, Any]],
    pred_triples_by_id: dict[str, list[tuple]],
) -> dict[str, Any]:
    """按 (head span/type, relation, tail span/type) 精确匹配的关系 micro/per-type 指标。"""
    counts: dict[str, dict[str, int]] = {}

    def ensure(t: str):
        counts.setdefault(t, {"correct": 0, "pred": 0, "gold": 0})

    rel_types = set()
    for row in gold_rows:
        g = gold_triples(row)
        p = pred_triples_by_id.get(row["id"], [])
        gs, ps = set(g), set(p)
        for tri in gs:
            ensure(tri[3])
        for tri in ps:
            ensure(tri[3])
        for t in list(counts.keys()):
            gg = {x for x in gs if x[3] == t}
            pp = {x for x in ps if x[3] == t}
            if gg or pp:
                counts[t]["gold"] += len(gg)
                counts[t]["pred"] += len(pp)
                counts[t]["correct"] += len(gg & pp)
        rel_types.update(tri[3] for tri in gs | ps)
    total = {"correct": sum(c["correct"] for c in counts.values()), "pred": sum(c["pred"] for c in counts.values()), "gold": sum(c["gold"] for c in counts.values())}
    return {
        "micro": prf(total["correct"], total["pred"], total["gold"]),
        "per_type": {t: prf(c["correct"], c["pred"], c["gold"]) for t, c in sorted(counts.items()) if c["gold"] or c["pred"]},
    }


def batcher(items: list[Any], batch_size: int):
    for i in range(0, len(items), batch_size):
        yield items[i:i + batch_size]
