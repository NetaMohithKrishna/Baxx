"""Secret-redacted ChatML dataset curator for local 1.5B QLoRA & 7B Colab export."""

from __future__ import annotations

import json
import random
import time
from pathlib import Path
from typing import Any

from core.training.hygiene import check_training_hygiene

_COLAB_7B_TEMPLATE = '''"""Portable QLoRA 7B fine-tuning script (run on 16GB+ GPU e.g. Colab T4/L4)."""
# Requirements: pip install -U torch transformers datasets peft trl bitsandbytes
import inspect
import json
from pathlib import Path
from datasets import Dataset
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, TrainingArguments
from peft import LoraConfig
from trl import SFTTrainer
import torch

BASE_MODEL = "Qwen/Qwen2.5-7B-Instruct"
DATA_FILE = "{train_file}"
OUT_DIR = "./baxx-qwen2.5-7b-lora"

rows = [json.loads(line) for line in Path(DATA_FILE).read_text(encoding="utf-8").splitlines() if line.strip()]
ds = Dataset.from_list(rows)

bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.float16)
tok = AutoTokenizer.from_pretrained(BASE_MODEL)
if tok.pad_token is None:
    tok.pad_token = tok.eos_token
model = AutoModelForCausalLM.from_pretrained(BASE_MODEL, quantization_config=bnb, device_map="auto")
lora = LoraConfig(r=16, lora_alpha=32, target_modules=["q_proj", "v_proj", "k_proj", "o_proj"], lora_dropout=0.05, task_type="CAUSAL_LM")

_tok_kw = dict(processing_class=tok) if "processing_class" in inspect.signature(SFTTrainer.__init__).parameters else dict(tokenizer=tok)
trainer = SFTTrainer(
    model=model,
    train_dataset=ds,
    peft_config=lora,
    args=TrainingArguments(output_dir=OUT_DIR, per_device_train_batch_size=1, gradient_accumulation_steps=4, num_train_epochs=2, learning_rate=2e-4, fp16=True, logging_steps=5),
    **_tok_kw,
)
trainer.train()
trainer.model.save_pretrained(OUT_DIR)
tok.save_pretrained(OUT_DIR)
print("Saved LoRA adapter to", OUT_DIR, "- convert with llama.cpp convert_lora_to_gguf.py")
'''


def _safe_pair(user_txt: str, assistant_txt: str, source: str) -> tuple[dict[str, Any] | None, str]:
    ok, reason, u, a = check_training_hygiene(user_txt, assistant_txt)
    if not ok:
        return None, reason
    return {
        "messages": [
            {"role": "user", "content": u[:2000]},
            {"role": "assistant", "content": a[:3000]},
        ],
        "source": source,
    }, "ok"


class TrainingDatasetCurator:
    """Builds deduplicated, redacted train/val ChatML JSONL from feedback, skills, lessons, and saved chats."""

    def __init__(self, adaptive_dir: str | Path) -> None:
        self.adaptive_dir = Path(adaptive_dir)
        self.export_dir = self.adaptive_dir / "training" / "exports"
        self.export_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.export_dir.chmod(0o700)
        except OSError:
            pass
        self.manifest_path = self.export_dir / "dataset_manifest.json"
        self.train_path = self.export_dir / "train.jsonl"
        self.val_path = self.export_dir / "val.jsonl"
        self.colab_script_path = self.export_dir / "train_7b_colab.py"

    def collect_and_export(
        self,
        *,
        skills: list[dict[str, Any]] | None = None,
        lessons_path: str | Path | None = None,
        chats_dir: str | Path | None = None,
        seed: int = 42,
    ) -> dict[str, Any]:
        seen_prompts: set[str] = set()
        examples: list[dict[str, Any]] = []
        rejected: dict[str, int] = {}

        def _reject(reason: str) -> None:
            rejected[reason] = rejected.get(reason, 0) + 1

        def _add(pair_result: tuple[dict[str, Any] | None, str]) -> None:
            item, reason = pair_result
            if item is None:
                _reject(reason)
                return
            key = item["messages"][0]["content"].strip().lower()
            if key in seen_prompts:
                _reject("duplicate")
                return
            seen_prompts.add(key)
            examples.append(item)

        # 1. Highest-priority: explicit 👍 / Teach pairs from Phase 1
        pairs_file = self.adaptive_dir / "training_pairs.jsonl"
        if pairs_file.is_file():
            for ln in pairs_file.read_text(encoding="utf-8", errors="replace").splitlines():
                if not ln.strip():
                    continue
                try:
                    row = json.loads(ln)
                    msgs = row.get("messages") or []
                    if len(msgs) >= 2:
                        _add(_safe_pair(msgs[0].get("content", ""), msgs[1].get("content", ""), str(row.get("source") or "feedback")))
                except json.JSONDecodeError:
                    continue

        # 2. Learned SKILL.md behavioral examples
        for sk in (skills or []):
            trigs = ", ".join((sk.get("triggers") or [])[:3]) or sk.get("name", "workflow")
            instr = str(sk.get("instructions") or "").strip()
            if instr:
                _add(_safe_pair(
                    f"Apply my {sk.get('name', 'custom')} style for {trigs}.",
                    f"Following your {sk.get('name', 'custom')} workflow: {instr}",
                    f"skill:{sk.get('slug', 'skill')}",
                ))

        # 3. Verified coding lessons
        if lessons_path is not None and Path(lessons_path).is_file():
            for ln in Path(lessons_path).read_text(encoding="utf-8", errors="replace").splitlines():
                if not ln.strip():
                    continue
                try:
                    ls = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                kws = ", ".join((ls.get("keywords") or [])[:4])
                rule = str(ls.get("lesson") or "").strip()
                err_t = str(ls.get("error_type") or "code issue")
                if rule and kws:
                    _add(_safe_pair(
                        f"What check should I remember when coding {kws} to avoid {err_t}?",
                        rule,
                        "coding_lesson",
                    ))

        # 4. Saved chats (positive user-approved sessions only, non-command turns)
        if chats_dir is not None and Path(chats_dir).is_dir():
            idx_file = Path(chats_dir) / "index.json"
            if idx_file.is_file():
                try:
                    idx = json.loads(idx_file.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    idx = {}
                for meta in (idx.get("chats") or []):
                    if not meta.get("saved"):
                        continue
                    cid = str(meta.get("id") or "")
                    cfile = Path(chats_dir) / f"{cid}.json"
                    if not cfile.is_file():
                        continue
                    try:
                        msgs = json.loads(cfile.read_text(encoding="utf-8")).get("messages") or []
                    except (OSError, json.JSONDecodeError):
                        continue
                    for j in range(len(msgs) - 1):
                        if msgs[j].get("who") == "user" and msgs[j + 1].get("who") == "baxx":
                            u_txt = str(msgs[j].get("text") or "").strip()
                            a_txt = str(msgs[j + 1].get("text") or "").strip()
                            if u_txt.startswith("/") or len(u_txt.split()) < 3:
                                continue
                            if any(bad in a_txt.lower() for bad in ("llm error:", "could not connect", "error:")):
                                continue
                            _add(_safe_pair(u_txt, a_txt, f"saved_chat:{cid}"))

        rng = random.Random(seed)
        shuffled = list(examples)
        rng.shuffle(shuffled)
        if len(shuffled) >= 2:
            val_n = max(1, round(len(shuffled) * 0.15))
            val_rows = shuffled[:val_n]
            train_rows = shuffled[val_n:]
        else:
            train_rows = shuffled
            val_rows = []

        self.train_path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in train_rows) + ("\n" if train_rows else ""),
            encoding="utf-8",
        )
        self.val_path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in val_rows) + ("\n" if val_rows else ""),
            encoding="utf-8",
        )
        self.colab_script_path.write_text(
            _COLAB_7B_TEMPLATE.format(train_file=self.train_path.name),
            encoding="utf-8",
        )
        manifest = {
            "generated_at": time.time(),
            "total_examples": len(examples),
            "train_count": len(train_rows),
            "val_count": len(val_rows),
            "rejected_count": sum(rejected.values()),
            "rejected_by_reason": rejected,
            "sources": sorted({r["source"].split(":")[0] for r in examples}),
            "train_file": str(self.train_path),
            "val_file": str(self.val_path),
            "colab_7b_script": str(self.colab_script_path),
        }
        self.manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        for p in (self.train_path, self.val_path, self.colab_script_path, self.manifest_path):
            try:
                p.chmod(0o600)
            except OSError:
                pass
        return manifest

    def load_manifest(self) -> dict[str, Any]:
        if not self.manifest_path.is_file():
            return {
                "total_examples": 0,
                "train_count": 0,
                "val_count": 0,
                "train_file": str(self.train_path),
                "val_file": str(self.val_path),
                "colab_7b_script": str(self.colab_script_path),
            }
        try:
            return json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"total_examples": 0, "train_count": 0, "val_count": 0}
