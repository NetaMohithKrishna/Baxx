"""LoRA adapter registry, local 1.5B QLoRA runner, and eval-gated activation."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import importlib
import json
import subprocess
import sys
import time
import warnings
from pathlib import Path
from typing import Any

from core.config import BASE_DIR
from .eval_gate import EvalRegressionGate


def detect_training_readiness() -> dict[str, Any]:
    """Inspect local ML packages, GPU VRAM, and llama.cpp GGUF converter availability."""
    pkgs: dict[str, bool] = {}
    for mod in ("torch", "transformers", "datasets", "peft", "trl", "bitsandbytes"):
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings(
                    "ignore",
                    message=r".*Transformers < 5\.6 is deprecated in PEFT.*",
                    category=FutureWarning,
                )
                importlib.import_module(mod)
            pkgs[mod] = True
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
            pkgs[mod] = False

    vram_gb = 0.0
    cuda_ok = False
    if pkgs.get("torch"):
        try:
            import torch
            cuda_ok = bool(torch.cuda.is_available())
            if cuda_ok:
                vram_gb = round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 2)
        except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError) as exc:
            logger.debug("Fallback skipped in core/training/lora_runner.py: %s", exc)

    converter = BASE_DIR.parent / "llama.cpp" / "convert_lora_to_gguf.py"
    local_1_5b_possible = all(pkgs.get(k) for k in ("torch", "transformers", "datasets", "peft", "trl", "bitsandbytes"))
    return {
        "packages": pkgs,
        "cuda_available": cuda_ok,
        "vram_gb": vram_gb,
        "local_1_5b_qlora_ready": local_1_5b_possible and (cuda_ok or True),
        "local_7b_qlora_feasible": cuda_ok and vram_gb >= 6.0,
        "gguf_converter_found": converter.is_file(),
        "gguf_converter_path": str(converter) if converter.is_file() else "",
        "missing_for_local_qlora": [m for m in ("peft", "trl", "bitsandbytes") if not pkgs.get(m)],
    }


def build_qlora_script(
    train_jsonl: str | Path,
    peft_out: str | Path,
    *,
    base_model: str = "Qwen/Qwen2.5-1.5B-Instruct",
) -> str:
    """Build a self-contained 1.5B 4-bit QLoRA training script compatible with trl 0.x and 1.x."""
    return (
        "import inspect\n"
        "import json\n"
        "from pathlib import Path\n"
        "import torch\n"
        "from datasets import Dataset\n"
        "from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, TrainingArguments\n"
        "from peft import LoraConfig\n"
        "from trl import SFTTrainer\n"
        f"rows = [json.loads(l) for l in Path({str(train_jsonl)!r}).read_text(encoding='utf-8').splitlines() if l.strip()]\n"
        "ds = Dataset.from_list(rows)\n"
        "bnb = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type='nf4', bnb_4bit_compute_dtype=torch.float16)\n"
        f"tok = AutoTokenizer.from_pretrained({base_model!r})\n"
        "if tok.pad_token is None:\n"
        "    tok.pad_token = tok.eos_token\n"
        f"model = AutoModelForCausalLM.from_pretrained({base_model!r}, quantization_config=bnb, device_map='auto')\n"
        "lora = LoraConfig(r=8, lora_alpha=16, target_modules=['q_proj', 'v_proj'], lora_dropout=0.05, task_type='CAUSAL_LM')\n"
        f"args = TrainingArguments(output_dir={str(peft_out)!r}, per_device_train_batch_size=1, gradient_accumulation_steps=4, num_train_epochs=2, learning_rate=2e-4, fp16=torch.cuda.is_available(), gradient_checkpointing=True, max_steps=120, logging_steps=10)\n"
        "_tok_kw = {'processing_class': tok} if 'processing_class' in inspect.signature(SFTTrainer.__init__).parameters else {'tokenizer': tok}\n"
        "trainer = SFTTrainer(model=model, train_dataset=ds, peft_config=lora, args=args, **_tok_kw)\n"
        "trainer.train()\n"
        f"trainer.model.save_pretrained({str(peft_out)!r})\n"
        f"tok.save_pretrained({str(peft_out)!r})\n"
        f"model.config.save_pretrained({str(peft_out)!r})\n"
    )


class LoraPipelineManager:
    """Manages per-account GGUF LoRA adapters, rollback state, and local 1.5B QLoRA jobs."""

    def __init__(self, account_root: str | Path, adaptive_dir: str | Path) -> None:
        self.account_root = Path(account_root)
        self.adaptive_dir = Path(adaptive_dir)
        self.adapters_dir = self.account_root / "models" / "adapters"
        self.adapters_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.adapters_dir.chmod(0o700)
        except OSError:
            pass
        self.state_path = self.adaptive_dir / "training" / "active_adapter.json"
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.eval_gate = EvalRegressionGate(self.adaptive_dir)

    def list_adapters(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        active = self.get_active_adapter()
        for p in sorted(self.adapters_dir.glob("*.gguf")):
            st = p.stat()
            out.append({
                "name": p.name,
                "path": str(p),
                "size_mb": round(st.st_size / (1024 * 1024), 2),
                "active": str(p.resolve()) == str(Path(active).resolve()) if active else False,
            })
        return out

    def get_active_adapter(self) -> str:
        if not self.state_path.is_file():
            return ""
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            p = str(data.get("active_adapter") or "").strip()
            return p if p and Path(p).is_file() else ""
        except (OSError, json.JSONDecodeError):
            return ""

    def _write_state(self, active_path: str, previous_path: str = "", eval_report: dict[str, Any] | None = None) -> None:
        payload = {
            "active_adapter": active_path,
            "previous_adapter": previous_path,
            "updated_at": time.time(),
            "eval_passed": bool((eval_report or {}).get("passed", True)),
        }
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        try:
            tmp.chmod(0o600)
        except OSError:
            pass
        tmp.replace(self.state_path)

    def activate_adapter(
        self,
        adapter_name_or_path: str,
        *,
        runtime: Any = None,
        baxx: Any = None,
        skip_eval: bool = False,
    ) -> dict[str, Any]:
        raw = str(adapter_name_or_path or "").strip()
        if not raw:
            raise ValueError("Adapter name or path is required.")
        cand = Path(raw)
        if not cand.is_absolute():
            cand = (self.adapters_dir / cand.name).resolve()
        else:
            cand = cand.resolve()
        if cand.parent != self.adapters_dir.resolve() or not cand.is_file() or cand.suffix.lower() != ".gguf":
            raise FileNotFoundError(f"GGUF LoRA adapter not found in {self.adapters_dir}: {raw!r}")

        eval_res = None
        if not skip_eval:
            eval_res = self.eval_gate.run(candidate_label=cand.name, baxx=baxx)
            if not eval_res["passed"]:
                return {
                    "ok": False,
                    "activated": False,
                    "error": f"Eval gate blocked activation ({len(eval_res['failed'])} failed check(s)).",
                    "eval": eval_res,
                }

        prev = self.get_active_adapter()
        self._write_state(str(cand), previous_path=prev, eval_report=eval_res)
        if runtime is not None and callable(getattr(runtime, "set_lora_adapters", None)):
            runtime.set_lora_adapters([cand])
        return {
            "ok": True,
            "activated": True,
            "active_adapter": str(cand),
            "previous_adapter": prev,
            "eval": eval_res,
        }

    def rollback_or_clear(self, *, runtime: Any = None) -> dict[str, Any]:
        prev = ""
        if self.state_path.is_file():
            try:
                prev = str(json.loads(self.state_path.read_text(encoding="utf-8")).get("previous_adapter") or "")
            except (ImportError, AttributeError, OSError, ValueError, KeyError, TypeError, RuntimeError, PermissionError, TimeoutError, LookupError, ArithmeticError, UnicodeError, SyntaxError):
                prev = ""
        target = prev if (prev and Path(prev).is_file() and prev != self.get_active_adapter()) else ""
        self._write_state(target, previous_path="")
        if runtime is not None and callable(getattr(runtime, "set_lora_adapters", None)):
            runtime.set_lora_adapters([target] if target else [])
        return {"ok": True, "active_adapter": target}

    def run_local_1_5b_qlora(
        self,
        train_jsonl: str | Path,
        *,
        base_model: str = "Qwen/Qwen2.5-1.5B-Instruct",
        output_name: str = "baxx-1.5b-user-lora.gguf",
        min_examples: int = 20,
        force: bool = False,
        runtime: Any = None,
        baxx: Any = None,
    ) -> dict[str, Any]:
        """Run memory-safe 4-bit QLoRA for 1.5B on 3.68 GB VRAM and convert to GGUF."""
        readiness = detect_training_readiness()
        if readiness["missing_for_local_qlora"]:
            missing = ", ".join(readiness["missing_for_local_qlora"])
            return {
                "ok": False,
                "error": f"Missing local training package(s): {missing}. Install via: pip install {missing}",
                "readiness": readiness,
            }

        tpath = Path(train_jsonl)
        if not tpath.is_file():
            return {"ok": False, "error": f"Training dataset not found: {tpath}"}
        row_count = sum(1 for ln in tpath.read_text(encoding="utf-8").splitlines() if ln.strip())
        if row_count < min_examples and not force:
            return {
                "ok": False,
                "error": f"Need at least {min_examples} curated pairs to avoid overfitting (currently {row_count}).",
                "train_count": row_count,
            }
        if not readiness["gguf_converter_found"]:
            return {
                "ok": False,
                "error": "llama.cpp convert_lora_to_gguf.py not found next to Baxx workspace.",
                "readiness": readiness,
            }

        peft_out = self.adaptive_dir / "training" / "checkpoints" / "latest_1_5b_peft"
        peft_out.mkdir(parents=True, exist_ok=True)
        gguf_out = self.adapters_dir / Path(output_name).name

        runner_code = build_qlora_script(tpath, peft_out, base_model=base_model)
        proc = subprocess.run([sys.executable, "-c", runner_code], capture_output=True, text=True, timeout=1800)
        if proc.returncode != 0:
            return {"ok": False, "error": f"1.5B QLoRA training failed: {(proc.stderr or proc.stdout)[-400:]}"}

        conv_cmd = [
            sys.executable,
            readiness["gguf_converter_path"],
            "--outfile",
            str(gguf_out),
        ]
        if (peft_out / "config.json").is_file():
            conv_cmd.extend(["--base", str(peft_out)])
        else:
            conv_cmd.extend(["--base-model-id", str(base_model)])
        conv_cmd.append(str(peft_out))
        conv_proc = subprocess.run(
            conv_cmd,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if conv_proc.returncode != 0 or not gguf_out.is_file():
            return {"ok": False, "error": f"GGUF conversion failed: {(conv_proc.stderr or conv_proc.stdout)[-400:]}"}

        return self.activate_adapter(gguf_out.name, runtime=runtime, baxx=baxx, skip_eval=False)
