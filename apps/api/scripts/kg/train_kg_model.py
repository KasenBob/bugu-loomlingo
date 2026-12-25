"""KG 抽取 MVP 训练脚本（离线实验，不接生产 API、六步流程）。

任务：
1) 实体识别：中文 BERT 做字符级 BIO 序列标注（17 个标签：O + 8 类 × B/I）；
2) 关系分类：同一原文 + 头/尾实体边界 marker（[unused1]~[unused4]）做 8 分类
   （7 个 ontology 关系 + NONE）。关系候选只来自 ontology 的 relation_types，
   不按实体类型硬编码领域/范围规则，也不把答案/类型提示拼进模型输入。

数据：apps/api/scripts/kg/assets/model/dataset/{train,dev,test}.jsonl（t122 的 100/20/30，
按 product_id 切分，test 冻结，训练/调参过程不读取 test 标签——test 只在训练结束后
用最佳 dev checkpoint 做一次最终评估）。

运行方式（不修改 apps/api 的生产依赖，uv 临时环境）：
    HF_ENDPOINT=https://hf-mirror.com \\
    uv run --with torch --with transformers --with numpy \\
      python apps/api/scripts/kg/train_kg_model.py --device mps

产出：
- 权重/checkpoint：models/kg-extractor/{ner,relation,tokenizer}/（不进 Git）
- 文档产物：apps/api/scripts/kg/assets/model/{metrics.json,predictions_test.jsonl,error_cases.md}
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import time
from pathlib import Path

# 本机访问 huggingface.co 不通，默认改走 hf-mirror；可用 HF_ENDPOINT 覆盖。
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

import torch
from kg_model_common import (
    DEFAULT_ARTIFACT_DIR,
    DEFAULT_DATA_DIR,
    DEFAULT_ONTOLOGY,
    DEFAULT_OUTPUT_DIR,
    HEAD_END_ID,
    HEAD_START_ID,
    NONE_RELATION,
    TAIL_END_ID,
    TAIL_START_ID,
    batcher,
    build_label_maps,
    build_relation_input,
    allowed_relation_ids,
    decode_entities,
    entity_type_token_ids,
    entity_metrics,
    gold_triples,
    load_ontology_labels,
    ner_features,
    read_jsonl,
    relation_metrics,
    relation_pair_instances,
    triple_key,
    write_jsonl,
)
from torch.optim import AdamW
from transformers import (
    AutoModelForSequenceClassification,
    AutoModelForTokenClassification,
    AutoTokenizer,
)


def seed_everything(seed: int) -> None:
    random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def device_from_arg(name: str) -> torch.device:
    if name == "auto":
        if torch.backends.mps.is_available():
            return torch.device("mps")
        return torch.device("cpu")
    return torch.device(name)


def collate_ner(batch: list[dict]):
    max_len = max(len(x["input_ids"]) for x in batch)
    input_ids, attn, labels = [], [], []
    for x in batch:
        pad = max_len - len(x["input_ids"])
        input_ids.append(x["input_ids"] + [0] * pad)
        attn.append(x["attention_mask"] + [0] * pad)
        labels.append(x["labels"] + [-100] * pad)
    return (
        torch.tensor(input_ids, dtype=torch.long),
        torch.tensor(attn, dtype=torch.long),
        torch.tensor(labels, dtype=torch.long),
    )


def collate_cls(batch: list[dict]):
    max_len = max(len(x["input_ids"]) for x in batch)
    input_ids, attn, labels = [], [], []
    for x in batch:
        pad = max_len - len(x["input_ids"])
        input_ids.append(x["input_ids"] + [0] * pad)
        attn.append(x["attention_mask"] + [0] * pad)
        labels.append(x["label"])
    return (
        torch.tensor(input_ids, dtype=torch.long),
        torch.tensor(attn, dtype=torch.long),
        torch.tensor(labels, dtype=torch.long),
    )


@torch.no_grad()
def predict_ner(model, features: list[dict], device: torch.device, batch_size: int = 32):
    model.eval()
    preds = []
    for batch in batcher(features, batch_size):
        max_len = max(len(x["input_ids"]) for x in batch)
        ids = torch.zeros((len(batch), max_len), dtype=torch.long)
        attn = torch.zeros((len(batch), max_len), dtype=torch.long)
        for i, x in enumerate(batch):
            n = len(x["input_ids"])
            ids[i, :n] = torch.tensor(x["input_ids"], dtype=torch.long)
            attn[i, :n] = torch.tensor(x["attention_mask"], dtype=torch.long)
        ids, attn = ids.to(device), attn.to(device)
        logits = model(input_ids=ids, attention_mask=attn).logits
        for i, x in enumerate(batch):
            n = len(x["input_ids"])
            pred_ids = logits[i, :n].argmax(dim=-1).cpu().tolist()
            preds.append(pred_ids)
    return preds


@torch.no_grad()
def predict_cls(model, examples: list[dict], device: torch.device, batch_size: int = 64):
    """推理时 examples 可能不带 label（pipeline 枚举实体对），这里只按 input_ids/attention_mask 组批。"""
    model.eval()
    probs_out = []
    for batch in batcher(examples, batch_size):
        max_len = max(len(x["input_ids"]) for x in batch)
        ids = torch.zeros((len(batch), max_len), dtype=torch.long)
        attn = torch.zeros((len(batch), max_len), dtype=torch.long)
        for i, x in enumerate(batch):
            n = len(x["input_ids"])
            ids[i, :n] = torch.tensor(x["input_ids"], dtype=torch.long)
            attn[i, :n] = torch.tensor(x["attention_mask"], dtype=torch.long)
        ids, attn = ids.to(device), attn.to(device)
        logits = model(input_ids=ids, attention_mask=attn).logits
        probs = torch.softmax(logits, dim=-1).cpu()
        probs_out.extend(probs.tolist())
    return probs_out


def ner_dev_metrics(model, dev_features, dev_rows, id2label, device):
    pred_ids = predict_ner(model, dev_features, device)
    pred_by_id = {}
    for feat, pids in zip(dev_features, pred_ids):
        pred_by_id[feat["id"]] = decode_entities(feat["text"], feat["offset_mapping"], pids, id2label)
    return entity_metrics(dev_rows, pred_by_id)


def relation_oracle_metrics(model, dev_examples, dev_rows, id2label, device):
    probs = predict_cls(model, dev_examples, device)
    pred_by_id: dict[str, list[tuple]] = {}
    for ex, prob in zip(dev_examples, probs):
        pred_id = max(range(len(prob)), key=lambda i: prob[i])
        label = id2label[pred_id]
        if label == NONE_RELATION:
            continue
        pred_by_id.setdefault(ex["record_id"], []).append(triple_key(ex["head"], ex["tail"], label))
    return relation_metrics(dev_rows, pred_by_id)


def train_ner(args, tokenizer, ner_label2id, ner_id2label, train_rows, dev_rows, out_dir, device):
    print(f"[NER] 加载模型 {args.model_name}，设备 {device}", flush=True)
    model = AutoModelForTokenClassification.from_pretrained(
        args.model_name,
        num_labels=len(ner_label2id),
        id2label=ner_id2label,
        label2id=ner_label2id,
    ).to(device)
    train_features = [ner_features(r, tokenizer, ner_label2id, args.max_length) for r in train_rows]
    dev_features = [ner_features(r, tokenizer, ner_label2id, args.max_length) for r in dev_rows]
    optimizer = AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    loss_fn = torch.nn.CrossEntropyLoss(ignore_index=-100)
    best = {"score": -1.0, "epoch": -1, "metrics": None}
    history = []
    for epoch in range(1, args.ner_epochs + 1):
        model.train()
        random.shuffle(train_features)
        total_loss, steps = 0.0, 0
        for batch in batcher(train_features, args.batch_size):
            ids, attn, labels = collate_ner(batch)
            ids, attn, labels = ids.to(device), attn.to(device), labels.to(device)
            optimizer.zero_grad()
            logits = model(input_ids=ids, attention_mask=attn).logits
            loss = loss_fn(logits.view(-1, logits.size(-1)), labels.view(-1))
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            total_loss += float(loss.item())
            steps += 1
        dev_m = ner_dev_metrics(model, dev_features, dev_rows, ner_id2label, device)
        micro = dev_m["micro"]
        f1 = micro["f1"]
        history.append({"epoch": epoch, "train_loss": total_loss / max(1, steps), "dev_entity_micro_f1": f1,
                        "dev_entity_precision": micro["precision"], "dev_entity_recall": micro["recall"]})
        print(f"[NER] epoch {epoch}/{args.ner_epochs} loss={total_loss/max(1,steps):.4f} dev_entity_f1={f1:.4f}", flush=True)
        if f1 > best["score"]:
            best = {"score": f1, "epoch": epoch, "metrics": dev_m}
            model.save_pretrained(out_dir)
    print(f"[NER] 最佳 epoch={best['epoch']} dev_entity_micro_f1={best['score']:.4f}", flush=True)
    # 重新加载最佳权重，保证后续用最佳 checkpoint
    best_model = AutoModelForTokenClassification.from_pretrained(out_dir).to(device)
    best_model.eval()
    return best_model, best, history


def relation_dev_examples(dev_rows, tokenizer, rel_label2id, marker_ids, max_length, type_ids=None):
    rows = []
    for r in dev_rows:
        rows.extend(relation_pair_instances(
            r, tokenizer, rel_label2id, marker_ids, type_ids=type_ids, max_length=max_length, split="dev"
        ))
    return rows


def relation_train_examples(train_rows, tokenizer, rel_label2id, marker_ids, max_length, args, type_ids=None):
    rows = []
    for r in train_rows:
        rows.extend(relation_pair_instances(
            r, tokenizer, rel_label2id, marker_ids, type_ids=type_ids, max_length=max_length,
            split="train", seed=args.seed, negative_ratio=args.relation_neg_ratio,
        ))
    return rows


def train_relation(args, tokenizer, rel_label2id, rel_id2label, marker_ids, train_rows, dev_rows, out_dir, device, type_ids=None):
    print(f"[REL] 加载模型 {args.model_name}，设备 {device}", flush=True)
    model = AutoModelForSequenceClassification.from_pretrained(
        args.model_name,
        num_labels=len(rel_label2id),
        id2label=rel_id2label,
        label2id=rel_label2id,
    ).to(device)
    train_examples = relation_train_examples(train_rows, tokenizer, rel_label2id, marker_ids, args.max_length, args, type_ids=type_ids)
    dev_examples = relation_dev_examples(dev_rows, tokenizer, rel_label2id, marker_ids, args.max_length, type_ids=type_ids)
    print(f"[REL] 训练样本 {len(train_examples)}，dev 全量实体对 {len(dev_examples)}", flush=True)
    optimizer = AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    loss_fn = torch.nn.CrossEntropyLoss()
    best = {"score": -1.0, "epoch": -1, "metrics": None}
    history = []
    for epoch in range(1, args.rel_epochs + 1):
        model.train()
        random.shuffle(train_examples)
        total_loss, steps = 0.0, 0
        for batch in batcher(train_examples, args.batch_size):
            ids, attn, labels = collate_cls(batch)
            ids, attn, labels = ids.to(device), attn.to(device), labels.to(device)
            optimizer.zero_grad()
            logits = model(input_ids=ids, attention_mask=attn).logits
            loss = loss_fn(logits, labels)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            total_loss += float(loss.item())
            steps += 1
        dev_m = relation_oracle_metrics(model, dev_examples, dev_rows, rel_id2label, device)
        micro = dev_m["micro"]
        f1 = micro["f1"]
        history.append({"epoch": epoch, "train_loss": total_loss / max(1, steps), "dev_relation_oracle_micro_f1": f1,
                        "dev_relation_precision": micro["precision"], "dev_relation_recall": micro["recall"]})
        print(f"[REL] epoch {epoch}/{args.rel_epochs} loss={total_loss/max(1,steps):.4f} dev_rel_f1={f1:.4f}", flush=True)
        if f1 > best["score"]:
            best = {"score": f1, "epoch": epoch, "metrics": dev_m}
            model.save_pretrained(out_dir)
    print(f"[REL] 最佳 epoch={best['epoch']} dev_relation_oracle_micro_f1={best['score']:.4f}", flush=True)
    best_model = AutoModelForSequenceClassification.from_pretrained(out_dir).to(device)
    best_model.eval()
    return best_model, best, history


def predict_pipeline(records, tokenizer, ner_model, rel_model, ner_label2id, ner_id2label, rel_id2label,
                     marker_ids, args, device, type_ids=None):
    rel_label2id = {v: k for k, v in rel_id2label.items()}
    ner_feats = [ner_features(r, tokenizer, ner_label2id, args.max_length) for r in records]
    pred_ids = predict_ner(ner_model, ner_feats, device)
    pred_entities_by_id: dict[str, list[dict]] = {}
    for feat, pids in zip(ner_feats, pred_ids):
        pred_entities_by_id[feat["id"]] = decode_entities(feat["text"], feat["offset_mapping"], pids, ner_id2label)

    # 用预测实体枚举所有有序实体对，构造关系输入并批量预测
    rel_examples = []
    meta = []
    for rec in records:
        es = pred_entities_by_id[rec["id"]]
        for h in es:
            for t in es:
                if (h["start"], h["end"], h["type"]) == (t["start"], t["end"], t["type"]):
                    continue
                ids, attn = build_relation_input(
                    rec["text"], h, t, tokenizer, marker_ids, type_ids=type_ids, max_length=args.max_length
                )
                rel_examples.append({
                    "input_ids": ids,
                    "attention_mask": attn,
                    "allowed_relation_ids": allowed_relation_ids(h["type"], t["type"], rel_label2id),
                })
                meta.append((rec["id"], h, t))
    probs = predict_cls(rel_model, rel_examples, device) if rel_examples else []
    pred_relations_by_id: dict[str, list[dict]] = {}
    pred_triples_by_id: dict[str, list[tuple]] = {}
    for (rid, h, t), prob in zip(meta, probs):
        pred_idx = max(range(len(prob)), key=lambda i: prob[i])
        label = rel_id2label[pred_idx]
        if label == NONE_RELATION:
            continue
        pred_relations_by_id.setdefault(rid, []).append({
            "head": h, "tail": t, "relation": label, "score": round(float(prob[pred_idx]), 6),
        })
        pred_triples_by_id.setdefault(rid, []).append(triple_key(h, t, label))
    return pred_entities_by_id, pred_relations_by_id, pred_triples_by_id


def format_triples(row: dict) -> list[str]:
    em = {e["id"]: e for e in row.get("entities", [])}
    out = []
    for rel in row.get("relations", []):
        h, t = em.get(rel["head"]), em.get(rel["tail"])
        if h and t:
            neg = " [negated]" if rel.get("negated") else ""
            out.append(f"{h['text']}({h['type']}) --{rel['relation']}--> {t['text']}({t['type']}){neg}")
    return out


def write_error_cases(path: Path, test_rows, pred_entities_by_id, pred_triples_by_id, metrics):
    lines = []
    lines.append("# KG 抽取模型 test 错误案例（自动生成 + 规则化归因）\n")
    lines.append("> 由 `train_kg_model.py` 在 test 评估后自动写出；错误归因是简单启发式，需人工复核。\n")
    lines.append(f"- 实体 micro F1: {metrics['test']['entity']['micro']['f1']:.4f}")
    lines.append(f"- 关系（pipeline）micro F1: {metrics['test']['relation_pipeline']['micro']['f1']:.4f}\n")
    lines.append("## 实体错误\n")
    ent_cases = []
    for row in test_rows:
        gold = {(e["start"], e["end"], e["type"]): e for e in row.get("entities", [])}
        pred = {(e["start"], e["end"], e["type"]): e for e in pred_entities_by_id.get(row["id"], [])}
        fn = [v for k, v in gold.items() if k not in pred]
        fp = [v for k, v in pred.items() if k not in gold]
        if fn or fp:
            ent_cases.append((row, [pg for pg in fn], fp))
    lines.append(f"共 {len(ent_cases)} 条样本存在实体错误，以下最多展示 8 条：\n")
    for row, fn, fp in ent_cases[:8]:
        analysis = []
        for e in fn:
            hits = [p for p in pred_entities_by_id.get(row["id"], []) if p["start"] < e["end"] and p["end"] > e["start"]]
            if hits:
                analysis.append(f"边界/类型错误：漏检 {e['text']}({e['type']})，预测重叠 {[(h['text'], h['type']) for h in hits]}")
            else:
                analysis.append(f"漏检 {e['text']}({e['type']})")
        for e in fp:
            analysis.append(f"误检 {e['text']}({e['type']})")
        lines.append(f"### {row['id']}\n- 文本：{row['text']}\n- 错误：{'；'.join(analysis)}\n")
    lines.append("\n## 关系错误\n")
    rel_cases = []
    for row in test_rows:
        gold = set(gold_triples(row))
        pred = set(pred_triples_by_id.get(row["id"], []))
        if gold != pred:
            rel_cases.append((row, gold, pred))
    lines.append(f"共 {len(rel_cases)} 条样本存在关系错误，以下最多展示 8 条：\n")
    for row, gold, pred in rel_cases[:8]:
        g, p = gold - pred, pred - gold
        lines.append(f"### {row['id']}\n- 文本：{row['text']}")
        if g:
            lines.append(f"- 漏检/错配三元组：{sorted(g)}")
        if p:
            lines.append(f"- 多余/错配预测三元组：{sorted(p)}")
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="训练中文 BERT KG 抽取 MVP（实体 BIO + 关系分类）")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--ontology", default=str(DEFAULT_ONTOLOGY))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="权重/checkpoint 目录（默认 models/kg-extractor）")
    parser.add_argument("--artifact-dir", default=str(DEFAULT_ARTIFACT_DIR), help="metrics/predictions/error_cases 输出目录")
    parser.add_argument("--model-name", default="bert-base-chinese")
    parser.add_argument("--device", default="auto", help="auto/cpu/mps")
    parser.add_argument("--ner-epochs", type=int, default=10)
    parser.add_argument("--rel-epochs", type=int, default=10)
    parser.add_argument("--lr", type=float, default=5e-5)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--max-length", type=int, default=128)
    parser.add_argument("--relation-neg-ratio", type=float, default=2.0, help="训练关系分类时每条样本负例上限=正例数×该比例")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    seed_everything(args.seed)
    device = device_from_arg(args.device)
    data_dir = Path(args.data_dir)
    out_dir = Path(args.output_dir)
    artifact_dir = Path(args.artifact_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    artifact_dir.mkdir(parents=True, exist_ok=True)

    entity_types, relation_types = load_ontology_labels(args.ontology)
    _ner_labels, ner_label2id, ner_id2label, _relation_labels, rel_label2id, rel_id2label = build_label_maps(
        entity_types, relation_types
    )

    train_rows = read_jsonl(data_dir / "train.jsonl")
    dev_rows = read_jsonl(data_dir / "dev.jsonl")
    test_rows = read_jsonl(data_dir / "test.jsonl")
    # 数据校验：标签必须来自 ontology；关系指针必须指向本样本实体
    for rows, name in ((train_rows, "train"), (dev_rows, "dev"), (test_rows, "test")):
        for row in rows:
            ids = {e["id"] for e in row["entities"]}
            for e in row["entities"]:
                if e["type"] not in entity_types:
                    raise ValueError(f"{name}/{row['id']} 实体类型不在 ontology：{e['type']}")
            for rel in row["relations"]:
                if rel["relation"] not in relation_types:
                    raise ValueError(f"{name}/{row['id']} 关系类型不在 ontology：{rel['relation']}")
                if rel["head"] not in ids or rel["tail"] not in ids:
                    raise ValueError(f"{name}/{row['id']} 关系指针越界：{rel}")
    print(f"[DATA] train={len(train_rows)} dev={len(dev_rows)} test={len(test_rows)} | 实体类型={len(entity_types)} 关系类型={len(relation_types)}", flush=True)

    tokenizer = AutoTokenizer.from_pretrained(args.model_name)
    marker_ids = {
        HEAD_START_ID: tokenizer.convert_tokens_to_ids(HEAD_START_ID),
        HEAD_END_ID: tokenizer.convert_tokens_to_ids(HEAD_END_ID),
        TAIL_START_ID: tokenizer.convert_tokens_to_ids(TAIL_START_ID),
        TAIL_END_ID: tokenizer.convert_tokens_to_ids(TAIL_END_ID),
    }
    if any(x is None or x == tokenizer.unk_token_id for x in marker_ids.values()):
        raise RuntimeError(f"tokenizer 缺少 marker 词表：{marker_ids}")
    type_ids = entity_type_token_ids(tokenizer, entity_types)

    t0 = time.time()
    ner_model, ner_best, ner_history = train_ner(
        args, tokenizer, ner_label2id, ner_id2label, train_rows, dev_rows, out_dir / "ner", device
    )
    rel_model, rel_best, rel_history = train_relation(
        args, tokenizer, rel_label2id, rel_id2label, marker_ids, train_rows, dev_rows, out_dir / "relation", device,
        type_ids=type_ids,
    )
    tokenizer.save_pretrained(out_dir / "tokenizer")

    # ---- 最终 test 评估（仅使用 dev 选出的最佳 checkpoint）----
    test_entities, test_relations, test_triples = predict_pipeline(
        test_rows, tokenizer, ner_model, rel_model, ner_label2id, ner_id2label, rel_id2label,
        marker_ids, args, device, type_ids=type_ids,
    )
    entity_metrics_test = entity_metrics(test_rows, test_entities)
    relation_pipeline_test = relation_metrics(test_rows, test_triples)
    # 诊断用：oracle 实体上的关系分类（排除 NER 误差影响）
    test_rel_oracle_examples = relation_dev_examples(
        test_rows, tokenizer, rel_label2id, marker_ids, args.max_length, type_ids=type_ids
    )
    test_rel_oracle = relation_oracle_metrics(rel_model, test_rel_oracle_examples, test_rows, rel_id2label, device)

    # dev pipeline 指标（用于报告，也便于核对）
    dev_entities, _dev_relations, dev_triples = predict_pipeline(
        dev_rows, tokenizer, ner_model, rel_model, ner_label2id, ner_id2label, rel_id2label,
        marker_ids, args, device, type_ids=type_ids,
    )
    dev_entity_m = entity_metrics(dev_rows, dev_entities)
    dev_rel_pipeline_m = relation_metrics(dev_rows, dev_triples)

    # predictions_test.jsonl（逐条含 gold 与 pred，便于人工核对指标）
    em_gold = [row.get("entities", []) for row in test_rows]
    prediction_rows = []
    for row, gold_e in zip(test_rows, em_gold):
        prediction_rows.append({
            "id": row["id"],
            "text": row["text"],
            "gold_entities": [
                {"start": e["start"], "end": e["end"], "type": e["type"], "text": e["text"],
                 "negated": bool(e.get("negated", False))} for e in gold_e
            ],
            "pred_entities": test_entities.get(row["id"], []),
            "gold_relations": [
                {"head": {"start": _em(row)[rel["head"]]["start"], "end": _em(row)[rel["head"]]["end"],
                          "type": _em(row)[rel["head"]]["type"], "text": _em(row)[rel["head"]]["text"]},
                 "relation": rel["relation"],
                 "tail": {"start": _em(row)[rel["tail"]]["start"], "end": _em(row)[rel["tail"]]["end"],
                          "type": _em(row)[rel["tail"]]["type"], "text": _em(row)[rel["tail"]]["text"]},
                 "negated": bool(rel.get("negated", False))}
                for rel in row.get("relations", [])
            ],
            "pred_relations": test_relations.get(row["id"], []),
        })
    write_jsonl(artifact_dir / "predictions_test.jsonl", prediction_rows)

    dataset_sha = {
        name: sha256_file(data_dir / f"{name}.jsonl") for name in ("train", "dev", "test")
    }
    metrics = {
        "experiment": "kg-extraction-mvp-t123",
        "notice": "仅离线实验：150 条小样本（real=0 / augmented=4 / synthetic=146），指标不代表生产；未接六步流程、未接生产 API；test 冻结且未回流训练。",
        "dataset": {
            "dir": str(data_dir),
            "counts": {"train": len(train_rows), "dev": len(dev_rows), "test": len(test_rows)},
            "sha256": dataset_sha,
            "split_strategy": "group_by_product_id",
            "source_composition": {"real": 0, "augmented": 4, "synthetic": 146},
            "negatives_ratio": 0.24,
        },
        "ontology": {"path": str(args.ontology), "entity_types": entity_types, "relation_types": relation_types},
        "model": {
            "backbone": args.model_name,
            "entity_task": "char-level BIO token classification",
            "relation_task": "sequence classification over ontology relations + NONE",
            "random_seed": args.seed,
            "device": str(device),
            "hyperparams": {
                "ner_epochs": args.ner_epochs, "relation_epochs": args.rel_epochs,
                "lr": args.lr, "batch_size": args.batch_size, "max_length": args.max_length,
                "relation_train_negative_ratio": args.relation_neg_ratio,
                "weight_decay": 0.01,
            },
        },
        "selection": {
            "ner_best_epoch": ner_best["epoch"],
            "ner_selection_metric": "dev_entity_micro_f1",
            "ner_dev_micro_f1": ner_best["score"],
            "relation_best_epoch": rel_best["epoch"],
            "relation_selection_metric": "dev_relation_micro_f1_with_gold_entities",
            "relation_dev_micro_f1": rel_best["score"],
            "note": "NER 与关系模型分别按各自 dev micro F1 选最佳 epoch；test 只用最佳 checkpoint 评估一次。",
        },
        "dev": {
            "entity": dev_entity_m,
            "relation_pipeline": dev_rel_pipeline_m,
        },
        "test": {
            "entity": entity_metrics_test,
            "relation_pipeline": relation_pipeline_test,
            "relation_oracle_entities": test_rel_oracle,
        },
        "train_history": {"ner": ner_history, "relation": rel_history},
        "runtime": {"train_seconds": round(time.time() - t0, 2), "finished_at": time.strftime("%Y-%m-%d %H:%M:%S")},
        "weights_dir": str(out_dir),
        "predictions_file": str(artifact_dir / "predictions_test.jsonl"),
        "limitations": [
            "训练集/验证集/测试集均以模板合成句为主（synthetic 146/150），不是真实商家文案，test 规模仅 30 条。",
            "dev/test 之间模板句不同，但不代表真实文本分布；指标偏高不代表生产泛化。",
            "关系分类输入加入实体类型 token（[unused5] 起）与 ontology 端点类型约束；关系模型未显式预测 negated 标记。",
            "实体识别使用字符级 BIO，实体分词边界依赖 BERT 中文按字切分；英文/数字跨子词时按起始字符标签处理。",
        ],
    }
    (artifact_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "label_maps.json").write_text(json.dumps({
        "ner_label2id": ner_label2id, "ner_id2label": {str(k): v for k, v in ner_id2label.items()},
        "relation_label2id": rel_label2id, "relation_id2label": {str(k): v for k, v in rel_id2label.items()},
        "marker_ids": marker_ids,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    write_error_cases(artifact_dir / "error_cases.md", test_rows, test_entities, test_triples, metrics)
    print(f"[DONE] 耗时 {time.time()-t0:.1f}s", flush=True)
    print(f"[DONE] test entity micro F1={entity_metrics_test['micro']['f1']:.4f} | relation pipeline micro F1={relation_pipeline_test['micro']['f1']:.4f}", flush=True)
    print(f"[DONE] 权重: {out_dir}", flush=True)


def _em(row: dict) -> dict:
    return {e["id"]: e for e in row.get("entities", [])}


if __name__ == "__main__":
    main()
