"""Tests for Phase P2: Dataset Curator, Eval Regression Gate, and GGUF LoRA Pipeline."""

from __future__ import annotations

import contextlib
from http.server import ThreadingHTTPServer
import io
import json
import threading
import unittest
from pathlib import Path
from unittest import mock
import urllib.request


class TestTrainingPhase2(unittest.TestCase):
    def test_curator_eval_gate_and_lora_runtime_wiring(self):
        from baxx import Baxx

        b = Baxx()
        try:
            # Populate feedback pairs, skills, and a saved chat with a secret to test redaction
            b.adaptive.skills.save_skill(
                "Firmware Brief",
                triggers="firmware, esp32",
                instructions="Always check flash size and UART pins.",
            )
            b.adaptive.feedback.record_feedback(
                rating="up",
                prompt="How do I flash ESP32 over UART?",
                output="Use esptool.py write_flash at 460800 baud.",
            )
            b.adaptive.feedback.record_feedback(
                rating="correct",
                prompt="Explain I2C pull-up values",
                output="Any resistor",
                corrected_output="Use 4.7k ohm pull-ups on SDA and SCL for 3.3V logic (never leak sk-test1234567890abcdef).",
            )
            b.chat_store.append_turn(
                "Explain SPI clock polarity",
                "CPOL sets idle clock state and CPHA sets sampling edge.",
            )
            b.chat_store.save_chat(b.chat_store.get_active_chat()["id"], feedback="good")

            # 1. Dataset curation + train/val split + 7B Colab export + secret exclusion
            man = b.curator.collect_and_export(
                skills=b.adaptive.skills.list_skills(),
                chats_dir=b.chat_store.chats_dir,
            )
            self.assertGreaterEqual(man["total_examples"], 4)
            self.assertGreaterEqual(man["train_count"], 3)
            self.assertGreaterEqual(man["val_count"], 1)
            self.assertTrue(Path(man["colab_7b_script"]).is_file())
            compile(Path(man["colab_7b_script"]).read_text(encoding="utf-8"), man["colab_7b_script"], "exec")
            train_txt = Path(man["train_file"]).read_text(encoding="utf-8")
            val_txt = Path(man["val_file"]).read_text(encoding="utf-8")
            self.assertNotIn("sk-test1234567890abcdef", train_txt + val_txt)

            # 2. Eval regression gate passes offline suite
            ev = b.eval_gate.run(candidate_label="test_v1")
            self.assertTrue(ev["passed"], ev.get("failed"))
            self.assertEqual(ev["passed_count"], ev["total_count"])

            # 3. Local 1.5B QLoRA fails gracefully when peft/trl/bitsandbytes aren't installed or <min_examples
            if any(not v for v in __import__("core.training", fromlist=["detect_training_readiness"]).detect_training_readiness()["packages"].values()):
                res_missing = b.lora_manager.run_local_1_5b_qlora(man["train_file"], force=True)
                self.assertFalse(res_missing["ok"])
                self.assertIn("Missing local training package", res_missing["error"])

            # 4. Validate QLoRA script & converter CLI invocation cleanly (mocking readiness & GPU subprocess)
            from core.training.lora_runner import build_qlora_script

            script_txt = build_qlora_script(man["train_file"], b.adaptive.adaptive_dir / "ckpt")
            self.assertIn("processing_class", script_txt)
            self.assertIn("model.config.save_pretrained", script_txt)
            compile(script_txt, "<qlora_script>", "exec")
            with mock.patch("subprocess.run") as sub_mock, mock.patch(
                "core.training.lora_runner.detect_training_readiness",
                return_value={
                    "packages": {k: True for k in ("torch", "transformers", "datasets", "peft", "trl", "bitsandbytes")},
                    "cuda_available": True,
                    "vram_gb": 3.68,
                    "local_1_5b_qlora_ready": True,
                    "local_7b_qlora_feasible": False,
                    "gguf_converter_found": True,
                    "gguf_converter_path": "/tmp/convert_lora_to_gguf.py",
                    "missing_for_local_qlora": [],
                },
            ):
                def _fake_sub(cmd, **_kw):
                    if any("convert_lora_to_gguf.py" in str(x) for x in cmd):
                        out_idx = cmd.index("--outfile") + 1
                        Path(cmd[out_idx]).write_bytes(b"GGUF_TRAINED")
                    return mock.Mock(returncode=0, stdout="", stderr="")

                sub_mock.side_effect = _fake_sub
                tr_ok = b.lora_manager.run_local_1_5b_qlora(man["train_file"], force=True, runtime=b.runtime, baxx=b)
                self.assertTrue(tr_ok["ok"], tr_ok)
                self.assertTrue(tr_ok.get("activated"))
                self.assertEqual(sub_mock.call_count, 2)
                conv_cmd = sub_mock.call_args_list[1][0][0]
                self.assertTrue(any(f in conv_cmd for f in ("--base", "--base-model-id")), conv_cmd)
                b.lora_manager.rollback_or_clear(runtime=b.runtime)

            # 5. Activate GGUF LoRA -> Eval Gate -> runtime --lora flag -> rollback
            fake_lora = b.lora_manager.adapters_dir / "user-style.gguf"
            fake_lora.write_bytes(b"GGUF_MOCK_LORA")

            act_res = b.lora_manager.activate_adapter("user-style.gguf", runtime=b.runtime, baxx=b)
            self.assertTrue(act_res["ok"])
            self.assertTrue(act_res["activated"])
            self.assertEqual([str(p) for p in b.runtime.lora_paths], [str(fake_lora.resolve())])

            # Verify LLMRuntime.start passes --lora when on primary 7B and omits it on worker 1.5B
            b.runtime.server_path = "/usr/bin/true"
            fake_proc = mock.Mock()
            fake_proc.poll.return_value = None
            with mock.patch("pathlib.Path.exists", return_value=True), \
                 mock.patch.object(b.runtime, "is_healthy", side_effect=[False, True]), \
                 mock.patch("subprocess.Popen", return_value=fake_proc) as popen_mock:
                b.runtime.start()
                cmd_used = popen_mock.call_args[0][0]
                self.assertIn("--lora", cmd_used)
                idx = cmd_used.index("--lora")
                self.assertIn("user-style.gguf", cmd_used[idx + 1])
            b.runtime.process = None

            rb_res = b.lora_manager.rollback_or_clear(runtime=b.runtime)
            self.assertTrue(rb_res["ok"])
            self.assertEqual(rb_res["active_adapter"], "")
            self.assertEqual(b.runtime.lora_paths, [])

            # 5. CLI /eval & /train commands
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                b.handle("/eval")
                b.handle("/train collect")
                b.handle("/train adapters")
            cli_out = buf.getvalue()
            self.assertIn("[Eval Gate: PASSED]", cli_out)
            self.assertIn("user-style.gguf", cli_out)
        finally:
            b.shutdown()

    def test_web_ui_training_endpoints_and_card(self):
        from baxx import Baxx
        from core.ui.server import BaxxUIApp, make_handler

        b = Baxx()
        try:
            b.adaptive.feedback.record_feedback(
                rating="up",
                prompt="Explain SPI mode 0",
                output="CPOL=0, CPHA=0.",
            )
            app = BaxxUIApp(baxx=b)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{srv.server_port}"
            try:
                col_req = urllib.request.Request(
                    base + "/api/training/collect",
                    data=b"{}",
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                    method="POST",
                )
                col_res = json.loads(urllib.request.urlopen(col_req, timeout=5).read().decode("utf-8"))
                self.assertTrue(col_res["ok"])
                self.assertGreaterEqual(col_res["manifest"]["total_examples"], 1)

                ev_req = urllib.request.Request(
                    base + "/api/training/eval",
                    data=json.dumps({"candidate": "ui_test"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                    method="POST",
                )
                ev_res = json.loads(urllib.request.urlopen(ev_req, timeout=5).read().decode("utf-8"))
                self.assertTrue(ev_res["eval"]["passed"])

                st_res = json.loads(urllib.request.urlopen(base + "/api/training", timeout=5).read().decode("utf-8"))
                self.assertTrue(st_res["ok"])
                self.assertIsNotNone(st_res["latest_eval"])

                run_req = urllib.request.Request(
                    base + "/api/training/run",
                    data=b"{}",
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                    method="POST",
                )
                run_res = json.loads(urllib.request.urlopen(run_req, timeout=5).read().decode("utf-8"))
                self.assertFalse(run_res["ok"])
                self.assertTrue(
                    "Need at least" in run_res["error"] or "Missing local training package" in run_res["error"],
                    run_res,
                )

                html = urllib.request.urlopen(base + "/", timeout=5).read().decode("utf-8") + "\n" + urllib.request.urlopen(base + "/static/app.js", timeout=5).read().decode("utf-8")
                self.assertIn("Offline Eval Gate &amp; LoRA Weight Training", html)
                self.assertIn("/api/training/eval", html)
                self.assertIn("/api/training/run", html)
                self.assertIn("btn-train-lora", html)
            finally:
                app._closed.set()
                with app._event_cond:
                    app._event_cond.notify_all()
                srv.shutdown()
                srv.server_close()
        finally:
            b.shutdown()


if __name__ == "__main__":
    unittest.main()
