#!/usr/bin/env python3
"""联合 KG 模型的离线推理入口（第一步；不写库、不接 API）。

用法：
  /tmp/kg-train-venv/bin/python apps/api/scripts/kg/predict_kg_joint.py \
    --model-dir models/kg-extractor-joint --text "无钢圈 3/4 杯文胸，锦纶 82%/氨纶 18%，适合通勤。"

输出为 JSON：entities + triples + review_required。模型只做辅助预填，结果必须人工复核。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import torch
from transformers import AutoTokenizer

from kg_model_common import (
    NONE_RELATION,
    allowed_relation_ids,
    apply_boundary_lexicon,
    build_relation_input,
    decode_entities,
    map_spans_to_original,
    ner_features,
    normalize_kg_text,
    read_jsonl,
)
from train_kg_joint import JointKGModel, predict_ner_joint, predict_rel_joint


def pick_device(name: str) -> torch.device:
    if name != "auto":
        return torch.device(name)
    if torch.backends.mps.is_available():
        return torch.device("mps")
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


class JointKGInference:
    def __init__(self, model_dir: str | Path, device: str = "auto", normalize: bool = True):
        self.normalize = normalize
        self.model_dir = Path(model_dir)
        cfg = json.loads((self.model_dir / "joint_config.json").read_text(encoding="utf-8"))
        self.device = pick_device(device)
        self.tokenizer = AutoTokenizer.from_pretrained(self.model_dir / "tokenizer")
        self.ner_label2id = {k: int(v) for k, v in cfg["ner_label2id"].items()}
        self.ner_id2label = {v: k for k, v in self.ner_label2id.items()}
        self.rel_label2id = {k: int(v) for k, v in cfg["rel_label2id"].items()}
        self.rel_id2label = {v: k for k, v in self.rel_label2id.items()}
        self.marker_ids = {k: int(v) for k, v in cfg["marker_ids"].items()}
        self.type_ids = {k: int(v) for k, v in cfg["type_token_ids"].items()}
        self.model = JointKGModel(
            cfg["base_model"],
            len(self.ner_label2id),
            len(self.rel_label2id),
            sparse_window=int(cfg.get("sparse_window", -1)),
        ).to(self.device)
        self.model.load_state_dict(torch.load(self.model_dir / "model_state.pt", map_location=self.device))
        self.model.eval()

    @torch.no_grad()
    def predict(self, text: str) -> dict:
        original_text = text
        if self.normalize:
            text, mapping = normalize_kg_text(text)
        else:
            text, mapping = text.strip(), list(range(len(text.strip())))
        if not text:
            return {"text": original_text, "entities": [], "triples": [], "review_required": True}
        features = [ner_features({"id": "inference", "text": text, "entities": []}, self.tokenizer, self.ner_label2id, 256)]
        pred_ids = predict_ner_joint(self.model, features, self.device)
        norm_entities = decode_entities(text, features[0]["offset_mapping"], pred_ids[0], self.ner_id2label)
        norm_entities = apply_boundary_lexicon(text, norm_entities)
        entities = map_spans_to_original(norm_entities, mapping, original_text)
        examples, meta = [], []
        for h in norm_entities:
            for t in norm_entities:
                if (h["start"], h["end"], h["type"]) == (t["start"], t["end"], t["type"]):
                    continue
                ids, attn = build_relation_input(
                    text, h, t, self.tokenizer, self.marker_ids,
                    type_ids=self.type_ids, max_length=256,
                )
                allowed = allowed_relation_ids(h["type"], t["type"], self.rel_label2id)
                examples.append({"input_ids": ids, "attention_mask": attn, "allowed_relation_ids": allowed})
                meta.append((h, t))
        probs = predict_rel_joint(self.model, examples, self.marker_ids, self.type_ids, self.device) if examples else []
        triples = []
        for (h, t), prob in zip(meta, probs):
            idx = max(range(len(prob)), key=lambda i: prob[i])
            label = self.rel_id2label[idx]
            if label == NONE_RELATION:
                continue
            mapped = map_spans_to_original([h, t], mapping, original_text)
            if len(mapped) != 2:
                continue
            head, tail = mapped
            triples.append({
                "head": {"type": head["type"], "text": head["text"], "start": head["start"], "end": head["end"]},
                "relation": label,
                "tail": {"type": tail["type"], "text": tail["text"], "start": tail["start"], "end": tail["end"]},
                "confidence": round(float(prob[idx]), 4),
            })
        return {
            "text": original_text,
            "normalized_text": text if self.normalize else original_text,
            "entities": [{"type": e["type"], "text": e["text"], "start": e["start"], "end": e["end"]} for e in entities],
            "triples": triples,
            "review_required": True,
            "note": "AI 预填，必须人工复核后才能入库。",
        }


def main():
    parser = argparse.ArgumentParser(description="联合 KG 模型离线推理")
    parser.add_argument("--model-dir", default="models/kg-extractor-joint")
    parser.add_argument("--device", default="auto")
    parser.add_argument("--text", action="append", default=[])
    parser.add_argument("--no-normalize", action="store_true", help="关闭空格规范化，用于排查")
    parser.add_argument("--input", help="可选 JSONL 文件，每行至少含 text（可含 id）")
    parser.add_argument("--output", help="输出 JSONL；省略则打印到标准输出")
    args = parser.parse_args()
    if not args.text and not args.input:
        parser.error("需要 --text 或 --input")
    engine = JointKGInference(args.model_dir, args.device, normalize=not args.no_normalize)
    records = []
    if args.text:
        records = [{"id": f"text-{i+1}", "text": t} for i, t in enumerate(args.text)]
    if args.input:
        records.extend(read_jsonl(Path(args.input)))
    rows = []
    for r in records:
        result = engine.predict(str(r.get("text", "")))
        if "id" in r:
            result["id"] = r["id"]
        rows.append(result)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"wrote {len(rows)} rows -> {args.output}")
    else:
        print(json.dumps(rows, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
