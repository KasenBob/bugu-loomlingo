"""KG 抽取 MVP 推理脚本（离线实验；不接生产 API / 六步流程）。

用法（仓库根目录）：
    HF_ENDPOINT=https://hf-mirror.com \\
    uv run --with torch --with transformers --with numpy \\
      python apps/api/scripts/kg/predict_kg_model.py --text "无钢圈3/4杯文胸，锦纶82%氨纶18%，适合通勤。"
    # 或逐行 JSONL 输入：
    ... --input-jsonl input.jsonl --output-jsonl output.jsonl

加载 models/kg-extractor/{ner,relation,tokenizer} + label_maps.json，
输出实体 span 与关系三元组（头/尾实体、关系类型、softmax 分数）。
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

import torch
from kg_model_common import DEFAULT_OUTPUT_DIR, read_jsonl, write_jsonl
from train_kg_model import device_from_arg, predict_pipeline
from transformers import (
    AutoModelForSequenceClassification,
    AutoModelForTokenClassification,
    AutoTokenizer,
)


def load_models(output_dir: Path, device: torch.device):
    label_maps = json.loads((output_dir / "label_maps.json").read_text(encoding="utf-8"))
    ner_label2id = label_maps["ner_label2id"]
    ner_id2label = {int(k): v for k, v in label_maps["ner_id2label"].items()}
    label_maps["relation_label2id"]
    rel_id2label = {int(k): v for k, v in label_maps["relation_id2label"].items()}
    marker_ids = label_maps["marker_ids"]

    tokenizer = AutoTokenizer.from_pretrained(output_dir / "tokenizer")
    ner_model = AutoModelForTokenClassification.from_pretrained(output_dir / "ner").to(device)
    rel_model = AutoModelForSequenceClassification.from_pretrained(output_dir / "relation").to(device)
    ner_model.eval()
    rel_model.eval()
    return tokenizer, ner_model, rel_model, ner_label2id, ner_id2label, rel_id2label, marker_ids


def main():
    parser = argparse.ArgumentParser(description="KG 抽取 MVP 推理")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--device", default="auto")
    parser.add_argument("--max-length", type=int, default=128)
    parser.add_argument("--text", default=None)
    parser.add_argument("--input-jsonl", default=None)
    parser.add_argument("--output-jsonl", default=None)
    args = parser.parse_args()

    device = device_from_arg(args.device)
    output_dir = Path(args.output_dir)
    tokenizer, ner_model, rel_model, ner_label2id, ner_id2label, rel_id2label, marker_ids = load_models(output_dir, device)
    pipeline_args = SimpleNamespace(max_length=args.max_length)

    if args.text:
        records = [{"id": "text-1", "text": args.text}]
        ents, rels, _ = predict_pipeline(records, tokenizer, ner_model, rel_model, ner_label2id, ner_id2label,
                                        rel_id2label, marker_ids, pipeline_args, device)
        print(json.dumps({
            "text": args.text,
            "entities": ents.get("text-1", []),
            "relations": rels.get("text-1", []),
        }, ensure_ascii=False, indent=2))
        return

    if not args.input_jsonl:
        raise SystemExit("需要 --text 或 --input-jsonl")
    records = read_jsonl(args.input_jsonl)
    ents, rels, _ = predict_pipeline(records, tokenizer, ner_model, rel_model, ner_label2id, ner_id2label,
                                    rel_id2label, marker_ids, pipeline_args, device)
    out_rows = []
    for rec in records:
        out_rows.append({
            "id": rec.get("id"),
            "text": rec["text"],
            "entities": ents.get(rec.get("id"), []),
            "relations": rels.get(rec.get("id"), []),
        })
    if args.output_jsonl:
        write_jsonl(args.output_jsonl, out_rows)
        print(f"已写出 {len(out_rows)} 条预测到 {args.output_jsonl}")
    else:
        for row in out_rows:
            print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
