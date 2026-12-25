#!/usr/bin/env python3
"""本体感知联合训练 MVP：共享 BERT 编码器 + NER 头 + 实体对注意力关系头。

与旧的双模型 train_kg_model.py 相比：
- 共享同一个 BERT，NER 与关系分类联合训练（多任务）；
- 关系输入加入实体类型 token，并在推理时应用 ontology 端点约束；
- 关系头对头实体表示做 query，对全文 token 做 attention（实体对注意力）。
本脚本只做离线实验，不接生产 API；旧脚本与旧权重保持不动。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import time
from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.optim import AdamW
from transformers import AutoModel, AutoTokenizer

from kg_model_common import (
    apply_boundary_lexicon,
    DEFAULT_ARTIFACT_DIR,
    DEFAULT_DATA_DIR,
    DEFAULT_ONTOLOGY,
    DEFAULT_OUTPUT_DIR,
    HEAD_END_ID,
    HEAD_START_ID,
    NONE_RELATION,
    TAIL_END_ID,
    TAIL_START_ID,
    allowed_relation_ids,
    batcher,
    build_label_maps,
    build_relation_input,
    decode_entities,
    entity_metrics,
    entity_type_token_ids,
    load_ontology_labels,
    relation_metrics,
    triple_key,
    read_jsonl,
    write_jsonl,
)
from train_kg_model import (
    collate_cls,
    collate_ner,
    device_from_arg,
    predict_ner,
    relation_dev_examples,
    relation_train_examples,
    sha256_file,
)


class JointKGModel(nn.Module):
    """共享 BERT + NER 头 + 实体对注意力关系头。"""

    def __init__(self, base_model: str, num_ner: int, num_rel: int, sparse_window: int = 6):
        super().__init__()
        self.bert = AutoModel.from_pretrained(base_model)
        hidden = self.bert.config.hidden_size
        self.ner_dropout = nn.Dropout(0.1)
        self.ner_classifier = nn.Linear(hidden, num_ner)
        self.rel_dropout = nn.Dropout(0.1)
        self.pair_query = nn.Linear(hidden, hidden)
        self.pair_key = nn.Linear(hidden, hidden)
        self.rel_classifier = nn.Linear(hidden * 5, num_rel)
        self.sparse_window = sparse_window

    def encode(self, input_ids, attention_mask):
        return self.bert(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state

    def ner_logits(self, input_ids, attention_mask):
        hidden = self.encode(input_ids, attention_mask)
        return self.ner_classifier(self.ner_dropout(hidden))

    @staticmethod
    def _span_mask(input_ids, start_id: int, end_id: int):
        bsz, seq_len = input_ids.shape
        mask = torch.zeros((bsz, seq_len), dtype=torch.float32, device=input_ids.device)
        for i in range(bsz):
            starts = (input_ids[i] == start_id).nonzero(as_tuple=False)
            ends = (input_ids[i] == end_id).nonzero(as_tuple=False)
            if len(starts) == 0 or len(ends) == 0:
                continue
            s = int(starts[0].item())
            e = int(ends[0].item())
            mask[i, max(0, s - 1): min(seq_len, e + 1)] = 1.0
        return mask

    @staticmethod
    def _span_repr(hidden, input_ids, attention_mask, start_id: int, end_id: int):
        bsz, seq_len, dim = hidden.shape
        mask = torch.zeros((bsz, seq_len), dtype=hidden.dtype, device=hidden.device)
        for i in range(bsz):
            starts = (input_ids[i] == start_id).nonzero(as_tuple=False)
            ends = (input_ids[i] == end_id).nonzero(as_tuple=False)
            if len(starts) == 0 or len(ends) == 0:
                continue
            s = int(starts[0].item())
            e = int(ends[0].item())
            # 类型 token 位于 start marker 前一个位置，一并纳入实体表示。
            mask[i, max(0, s - 1): min(seq_len, e + 1)] = 1.0
        mask = mask * attention_mask.float()
        denom = mask.sum(dim=1, keepdim=True).clamp(min=1.0)
        return torch.einsum("bs,bsd->bd", mask, hidden) / denom

    def rel_logits(self, input_ids, attention_mask, marker_ids, type_ids):
        hidden = self.encode(input_ids, attention_mask)
        cls = hidden[:, 0]
        head = self._span_repr(hidden, input_ids, attention_mask, marker_ids[HEAD_START_ID], marker_ids[HEAD_END_ID])
        tail = self._span_repr(hidden, input_ids, attention_mask, marker_ids[TAIL_START_ID], marker_ids[TAIL_END_ID])
        # 实体对注意力：以头实体表示为 query，对全句 token 求注意力，聚合关系上下文。
        query = self.pair_query(head)
        keys = self.pair_key(hidden)
        scores = torch.einsum("bd,bld->bl", query, keys) / math.sqrt(hidden.size(-1))
        # 实体锚点稀疏注意力：只看头/尾实体及其附近窗口，避免全句注意力稀释关系信号。
        head_mask = self._span_mask(input_ids, marker_ids[HEAD_START_ID], marker_ids[HEAD_END_ID])
        tail_mask = self._span_mask(input_ids, marker_ids[TAIL_START_ID], marker_ids[TAIL_END_ID])
        anchor = torch.clamp(head_mask + tail_mask, 0.0, 1.0)
        window = int(self.sparse_window)
        if window < 0:
            # 负值代表关闭稀疏锚点，退化为全句注意力（消融/基线用）。
            anchor = torch.ones_like(anchor)
        elif window > 0:
            expanded = anchor.clone()
            bsz, seq_len = anchor.shape
            for i in range(bsz):
                positions = (anchor[i] > 0).nonzero(as_tuple=False).flatten().tolist()
                for pos in positions:
                    lo = max(0, int(pos) - window)
                    hi = min(seq_len, int(pos) + window + 1)
                    expanded[i, lo:hi] = 1.0
            anchor = expanded
        allowed = (attention_mask.float() * anchor) > 0
        scores = scores.masked_fill(~allowed, -1e9)
        attn = torch.softmax(scores, dim=-1)
        context = torch.einsum("bl,bld->bd", attn, hidden)
        feat = torch.cat([cls, head, tail, context, head * tail], dim=-1)
        return self.rel_classifier(self.rel_dropout(feat))


@torch.no_grad()
def predict_ner_joint(model, features, device, batch_size=32):
    model.eval()
    preds = []
    for batch in batcher(features, batch_size):
        max_len = max(len(x["input_ids"]) for x in batch)
        ids = torch.zeros((len(batch), max_len), dtype=torch.long, device=device)
        attn = torch.zeros((len(batch), max_len), dtype=torch.long, device=device)
        for i, x in enumerate(batch):
            n = len(x["input_ids"])
            ids[i, :n] = torch.tensor(x["input_ids"], dtype=torch.long)
            attn[i, :n] = torch.tensor(x["attention_mask"], dtype=torch.long)
        logits = model.ner_logits(ids, attn)
        for i, x in enumerate(batch):
            preds.append(logits[i, :len(x["input_ids"])].argmax(dim=-1).cpu().tolist())
    return preds


@torch.no_grad()
def predict_rel_joint(model, examples, marker_ids, type_ids, device, batch_size=64):
    model.eval()
    probs_out = []
    for batch in batcher(examples, batch_size):
        max_len = max(len(x["input_ids"]) for x in batch)
        ids = torch.zeros((len(batch), max_len), dtype=torch.long, device=device)
        attn = torch.zeros((len(batch), max_len), dtype=torch.long, device=device)
        for i, x in enumerate(batch):
            n = len(x["input_ids"])
            ids[i, :n] = torch.tensor(x["input_ids"], dtype=torch.long)
            attn[i, :n] = torch.tensor(x["attention_mask"], dtype=torch.long)
        logits = model.rel_logits(ids, attn, marker_ids, type_ids)
        for i, x in enumerate(batch):
            allowed = x.get("allowed_relation_ids")
            if allowed:
                mask = torch.full_like(logits[i], float("-inf"))
                mask[allowed] = 0
                logits[i] = logits[i] + mask
        probs_out.extend(torch.softmax(logits, dim=-1).cpu().tolist())
    return probs_out


def dev_ner_metrics_joint(model, dev_features, dev_rows, id2label, device, use_lexicon=True):
    pred_by_id = {}
    for feat, pids in zip(dev_features, predict_ner_joint(model, dev_features, device)):
        pred_by_id[feat["id"]] = decode_entities(feat["text"], feat["offset_mapping"], pids, id2label)
    if use_lexicon:
        pred_by_id = {k: apply_boundary_lexicon(next((r["text"] for r in dev_rows if r["id"] == k), ""), v) for k, v in pred_by_id.items()}
    return entity_metrics(dev_rows, pred_by_id)


def dev_rel_metrics_joint(model, dev_examples, dev_rows, id2label, marker_ids, type_ids, device):
    probs = predict_rel_joint(model, dev_examples, marker_ids, type_ids, device)
    pred_by_id = {}
    for ex, prob in zip(dev_examples, probs):
        pred_id = max(range(len(prob)), key=lambda i: prob[i])
        label = id2label[pred_id]
        if label != NONE_RELATION:
            pred_by_id.setdefault(ex["record_id"], []).append(triple_key(ex["head"], ex["tail"], label))
    return relation_metrics(dev_rows, pred_by_id)


def pipeline_joint(records, tokenizer, model, ner_label2id, ner_id2label, rel_id2label, marker_ids, type_ids, args, device, use_lexicon=True):
    ner_feats = [__import__("kg_model_common").ner_features(r, tokenizer, ner_label2id, args.max_length) for r in records]
    pred_ids = predict_ner_joint(model, ner_feats, device)
    pred_entities = {}
    for feat, pids in zip(ner_feats, pred_ids):
        ents = decode_entities(feat["text"], feat["offset_mapping"], pids, ner_id2label)
        pred_entities[feat["id"]] = apply_boundary_lexicon(feat["text"], ents) if use_lexicon else ents
    rel_label2id = {v: k for k, v in rel_id2label.items()}
    examples, meta = [], []
    for rec in records:
        es = pred_entities[rec["id"]]
        for h in es:
            for t in es:
                if (h["start"], h["end"], h["type"]) == (t["start"], t["end"], t["type"]):
                    continue
                ids, attn = build_relation_input(rec["text"], h, t, tokenizer, marker_ids, type_ids=type_ids, max_length=args.max_length)
                examples.append({
                    "input_ids": ids,
                    "attention_mask": attn,
                    "allowed_relation_ids": allowed_relation_ids(h["type"], t["type"], rel_label2id),
                })
                meta.append((rec["id"], h, t))
    probs = predict_rel_joint(model, examples, marker_ids, type_ids, device) if examples else []
    triples = {}
    for (rid, h, t), prob in zip(meta, probs):
        label = rel_id2label[max(range(len(prob)), key=lambda i: prob[i])]
        if label != NONE_RELATION:
            triples.setdefault(rid, []).append(triple_key(h, t, label))
    return pred_entities, triples


def main():
    parser = argparse.ArgumentParser(description="本体感知联合训练：共享 BERT + NER + 实体对注意力关系头")
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--ontology", default=str(DEFAULT_ONTOLOGY))
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR.parent / "kg-extractor-joint"))
    parser.add_argument("--artifact-dir", default=str(DEFAULT_ARTIFACT_DIR))
    parser.add_argument("--model-name", default="bert-base-chinese")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--epochs", type=int, default=10)
    parser.add_argument("--lr", type=float, default=5e-5)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--max-length", type=int, default=128)
    parser.add_argument("--relation-neg-ratio", type=float, default=2.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--sparse-window", type=int, default=-1, help="关系头注意力窗口；-1=全句，0=仅实体，正整数=实体±N")
    parser.add_argument("--no-lexicon", action="store_true", help="关闭 Cup/Strap 边界词表修正，仅用于消融")
    parser.add_argument("--eval-only", action="store_true", help="加载 model_state.pt 只评估，不训练")
    args = parser.parse_args()
    random.seed(args.seed)
    torch.manual_seed(args.seed)
    device = device_from_arg(args.device)
    data_dir = Path(args.data_dir)
    out_dir = Path(args.output_dir)
    artifact_dir = Path(args.artifact_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    entity_types, relation_types = load_ontology_labels(args.ontology)
    _nl, ner_label2id, ner_id2label, _rl, rel_label2id, rel_id2label = build_label_maps(entity_types, relation_types)
    train_rows = read_jsonl(data_dir / "train.jsonl")
    dev_rows = read_jsonl(data_dir / "dev.jsonl")
    test_rows = read_jsonl(data_dir / "test.jsonl")
    tokenizer = AutoTokenizer.from_pretrained(args.model_name)
    marker_ids = {x: tokenizer.convert_tokens_to_ids(x) for x in (HEAD_START_ID, HEAD_END_ID, TAIL_START_ID, TAIL_END_ID)}
    type_ids = entity_type_token_ids(tokenizer, entity_types)
    __import__("kg_model_common")
    import kg_model_common as common
    train_features = [common.ner_features(r, tokenizer, ner_label2id, args.max_length) for r in train_rows]
    dev_features = [common.ner_features(r, tokenizer, ner_label2id, args.max_length) for r in dev_rows]
    train_examples = relation_train_examples(train_rows, tokenizer, rel_label2id, marker_ids, args.max_length, args, type_ids=type_ids)
    dev_examples = relation_dev_examples(dev_rows, tokenizer, rel_label2id, marker_ids, args.max_length, type_ids=type_ids)
    model = JointKGModel(args.model_name, len(ner_label2id), len(rel_label2id), sparse_window=args.sparse_window).to(device)
    if args.eval_only:
        model.load_state_dict(torch.load(out_dir / "model_state.pt", map_location=device))
        tokenizer = AutoTokenizer.from_pretrained(out_dir / "tokenizer")
        use_lexicon = not args.no_lexicon
        dev_em = dev_ner_metrics_joint(model, dev_features, dev_rows, ner_id2label, device, use_lexicon)
        dev_rm = dev_rel_metrics_joint(model, dev_examples, dev_rows, rel_id2label, marker_ids, type_ids, device)
        test_entities, test_triples = pipeline_joint(test_rows, tokenizer, model, ner_label2id, ner_id2label, rel_id2label, marker_ids, type_ids, args, device, use_lexicon)
        em = entity_metrics(test_rows, test_entities)
        rm = relation_metrics(test_rows, test_triples)
        suffix = "lexicon" if use_lexicon else "nolexicon"
        (artifact_dir / f"eval_{suffix}.json").write_text(json.dumps({"dev_entity": dev_em, "dev_relation": dev_rm, "test_entity": em, "test_relation": rm}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[EVAL] {suffix} test_ner={em['micro']['f1']:.4f} test_rel={rm['micro']['f1']:.4f}", flush=True)
        return
    optimizer = AdamW(model.parameters(), lr=args.lr, weight_decay=0.01)
    ner_loss_fn = nn.CrossEntropyLoss(ignore_index=-100)
    rel_loss_fn = nn.CrossEntropyLoss()
    best = {"score": -1.0, "epoch": -1}
    history = []
    t0 = time.time()
    for epoch in range(1, args.epochs + 1):
        model.train()
        random.shuffle(train_features)
        random.shuffle(train_examples)
        ner_loss_sum, ner_steps = 0.0, 0
        for batch in batcher(train_features, args.batch_size):
            ids, attn, labels = collate_ner(batch)
            ids, attn, labels = ids.to(device), attn.to(device), labels.to(device)
            optimizer.zero_grad()
            logits = model.ner_logits(ids, attn)
            loss = ner_loss_fn(logits.view(-1, logits.size(-1)), labels.view(-1))
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            ner_loss_sum += float(loss.item()); ner_steps += 1
        rel_loss_sum, rel_steps = 0.0, 0
        for batch in batcher(train_examples, 64):
            ids, attn, labels = collate_cls(batch)
            ids, attn, labels = ids.to(device), attn.to(device), labels.to(device)
            optimizer.zero_grad()
            logits = model.rel_logits(ids, attn, marker_ids, type_ids)
            loss = rel_loss_fn(logits, labels)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()
            rel_loss_sum += float(loss.item()); rel_steps += 1
        dev_ner = dev_ner_metrics_joint(model, dev_features, dev_rows, ner_id2label, device, not args.no_lexicon)
        dev_rel = dev_rel_metrics_joint(model, dev_examples, dev_rows, rel_id2label, marker_ids, type_ids, device)
        ner_f1, rel_f1 = dev_ner["micro"]["f1"], dev_rel["micro"]["f1"]
        score = 0.5 * ner_f1 + 0.5 * rel_f1
        history.append({"epoch": epoch, "ner_loss": ner_loss_sum / max(1, ner_steps), "rel_loss": rel_loss_sum / max(1, rel_steps), "dev_ner_f1": ner_f1, "dev_rel_f1": rel_f1, "combined": score})
        print(f"[JOINT] epoch {epoch}/{args.epochs} ner_loss={history[-1]['ner_loss']:.4f} rel_loss={history[-1]['rel_loss']:.4f} dev_ner_f1={ner_f1:.4f} dev_rel_f1={rel_f1:.4f}", flush=True)
        if score > best["score"]:
            best = {"score": score, "epoch": epoch}
            torch.save(model.state_dict(), out_dir / "model_state.pt")
    if (out_dir / "model_state.pt").exists():
        model.load_state_dict(torch.load(out_dir / "model_state.pt", map_location=device))
    tokenizer.save_pretrained(out_dir / "tokenizer")
    (out_dir / "joint_config.json").write_text(json.dumps({
        "base_model": args.model_name, "entity_types": entity_types, "relation_types": relation_types, "sparse_window": args.sparse_window,
        "type_token_ids": type_ids, "marker_ids": marker_ids, "ner_label2id": ner_label2id, "rel_label2id": rel_label2id,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    test_entities, test_triples = pipeline_joint(test_rows, tokenizer, model, ner_label2id, ner_id2label, rel_id2label, marker_ids, type_ids, args, device, not args.no_lexicon)
    em = entity_metrics(test_rows, test_entities)
    rm = relation_metrics(test_rows, test_triples)
    print(f"[DONE] elapsed={time.time()-t0:.1f}s test_ner_f1={em['micro']['f1']:.4f} test_rel_f1={rm['micro']['f1']:.4f}", flush=True)
    (artifact_dir / "metrics.json").write_text(json.dumps({"experiment": "joint_ontology_aware", "dataset": str(data_dir), "dev_best": best, "history": history, "test": {"entity": em, "relation": rm}, "weights_dir": str(out_dir)}, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
