"""Tests for Phase P1: Episodic Continuity, SKILL.md, Curiosity Engine, and UI Feedback Dataset."""

from __future__ import annotations

import contextlib
from http.server import ThreadingHTTPServer
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
import urllib.request


class TestAdaptivePhase1(unittest.TestCase):
    def test_skills_continuity_curiosity_and_feedback_dataset(self):
        from baxx import Baxx

        b = Baxx()
        try:
            adp = b.adaptive
            # 1. SKILL.md creation, secret guard, and prompt matching
            sk = adp.skills.save_skill(
                "Hardware Spec Brief",
                triggers="esp32, stm32, pinout",
                instructions="Always state MCU architecture and operating voltage.",
            )
            self.assertEqual(sk["name"], "Hardware Spec Brief")
            with self.assertRaises(PermissionError):
                adp.skills.save_skill("Bad Skill", triggers="bad", instructions="ghp_secret1234567890token")

            p_skill = b._build_llm_prompt("Explain RP2040 pinout guidelines")
            self.assertIn("Hardware Spec Brief", p_skill)

            # 2. Episodic Continuity Distillation & cross-session injection
            ep = adp.continuity.distill_chat(
                "chat_demo",
                [
                    {"who": "user", "text": "Help me set up LoRa telemetry on ESP32"},
                    {"who": "baxx", "text": "Use SX1276 with SPI."},
                ],
                chat_title="LoRa Node",
                persona=b.persona,
            )
            self.assertTrue(ep["distilled"])
            self.assertIn("ESP32", adp.continuity.build_brief())
            p_fresh = b._build_llm_prompt("Hello there")
            self.assertIn("Recent user continuity", p_fresh)

            # 3. Gated Curiosity Engine: never asks on calculator/fast-path, asks once after cooldown, captures answer
            adp.curiosity.cooldown_turns = 2
            adp.curiosity.turns_since_last = 2
            b.runtime.is_healthy = lambda: True
            b.runtime.start = lambda: None
            b.llm.generate = lambda prompt, **kw: "LoRa works great for long-range telemetry."

            # Should NOT ask on deterministic math
            buf_math = io.StringIO()
            with contextlib.redirect_stdout(buf_math):
                b.handle("25 * 37")
            self.assertNotIn("Curious", buf_math.getvalue())

            # Turn 1 mentions esp32/lora -> enqueues embedded_hardware (turns_since_last resets or hits 1)
            adp.curiosity.turns_since_last = 1
            buf_t1 = io.StringIO()
            with contextlib.redirect_stdout(buf_t1):
                b.handle("How does LoRa spread spectrum work on ESP32?")
            out_t1 = buf_t1.getvalue()
            self.assertIn("Curious", out_t1)
            self.assertTrue(adp.curiosity.awaiting_answer)

            # User answers the curiosity question naturally -> captured into memory & persona
            b.llm.generate = lambda prompt, **kw: "Got it, ESP32-S3 is awesome!"
            with contextlib.redirect_stdout(io.StringIO()):
                b.handle("Yes I am building a solar weather node on ESP32-S3.")
            self.assertFalse(adp.curiosity.awaiting_answer)
            self.assertEqual(adp.curiosity.status()["answered_count"], 1)
            mem_dump = json.dumps(b.memory.current())
            self.assertIn("solar weather node on ESP32-S3", mem_dump)

            # 4. Feedback & redacted ChatML training dataset curation
            fb_up = adp.feedback.record_feedback(
                rating="up",
                prompt="Explain UART framing",
                output="UART uses start bit, 8 data bits, and stop bit.",
                persona=b.persona,
            )
            self.assertTrue(fb_up["saved_training_pair"])

            fb_dn = adp.feedback.record_feedback(
                rating="down",
                prompt="Summarize Linux",
                output="Very long wall of text...",
                note="too long, keep it concise",
                persona=b.persona,
            )
            self.assertFalse(fb_dn["saved_training_pair"])
            self.assertEqual(b.persona.state.tone, "concise")

            fb_corr = adp.feedback.record_feedback(
                rating="correct",
                prompt="What is baud 9600?",
                output="Bad guess",
                corrected_output="9600 symbols per second (skip token ghp_secret1234567890).",
                persona=b.persona,
            )
            self.assertEqual(fb_corr["stats"]["training_pairs"], 2)
            ds_txt = Path(fb_corr["stats"]["dataset_file"]).read_text(encoding="utf-8")
            self.assertNotIn("ghp_secret1234567890", ds_txt)

            # 5. CLI commands /curiosity, /skill, /adaptive
            buf_cmd = io.StringIO()
            with contextlib.redirect_stdout(buf_cmd):
                b.handle("/adaptive")
                b.handle("/curiosity off")
                b.handle("/skill save Quick Lint | lint, ruff | Always show ruff command first")
            cmd_out = buf_cmd.getvalue()
            self.assertIn("Adaptive Continuity", cmd_out)
            self.assertIn("Curiosity disabled", cmd_out)
            self.assertIn("Saved SKILL.md 'Quick Lint'", cmd_out)

            # 6. Expanded domain & general curiosity fallback discover context outside hardware/rag
            adp.curiosity.set_enabled(True)
            adp.curiosity.clear()
            adp.curiosity.cooldown_turns = 1
            adp.curiosity.turns_since_last = 1
            q_style = adp.after_reply(
                "Can you explain why modularity helps maintainability?",
                "Modularity keeps responsibilities separated.",
                route="llm",
                intent="general_chat",
            )
            self.assertIn("walkthroughs", q_style)

            adp.curiosity.clear()
            adp.curiosity.turns_since_last = 1
            q_gen = adp.after_reply(
                "Tell me what makes solar panels degrade over time.",
                "Thermal cycling and UV exposure degrade cells gradually.",
                route="llm",
                intent="general_chat",
            )
            self.assertIn("project or goal", q_gen)
        finally:
            b.shutdown()

    def test_web_ui_feedback_adaptive_and_finish_distillation(self):
        from baxx import Baxx
        from core.ui.server import BaxxUIApp, make_handler

        b = Baxx()
        try:
            app = BaxxUIApp(baxx=b)
            srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{srv.server_port}"
            try:
                app.chats.append_turn("Tell me about Rust ownership", "Ownership ensures memory safety without GC.")
                # Finish chat triggers episodic distillation
                fin_req = urllib.request.Request(
                    base + "/api/chats/finish",
                    data=b"{}",
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                    method="POST",
                )
                fin_res = json.loads(urllib.request.urlopen(fin_req, timeout=5).read().decode("utf-8"))
                self.assertTrue(fin_res["ok"])

                # UI 👍 feedback & skill save
                fb_req = urllib.request.Request(
                    base + "/api/chat/feedback",
                    data=json.dumps({
                        "rating": "up",
                        "prompt": "Tell me about Rust ownership",
                        "output": "Ownership ensures memory safety without GC.",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                    method="POST",
                )
                fb_res = json.loads(urllib.request.urlopen(fb_req, timeout=5).read().decode("utf-8"))
                self.assertTrue(fb_res["saved_training_pair"])

                sk_req = urllib.request.Request(
                    base + "/api/adaptive/skills",
                    data=json.dumps({
                        "action": "save",
                        "name": "Rust Brief",
                        "triggers": "rust, cargo",
                        "instructions": "Include cargo command example.",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Baxx-CSRF": app.csrf_token},
                    method="POST",
                )
                sk_res = json.loads(urllib.request.urlopen(sk_req, timeout=5).read().decode("utf-8"))
                self.assertTrue(sk_res["ok"])

                adp_res = json.loads(urllib.request.urlopen(base + "/api/adaptive", timeout=5).read().decode("utf-8"))
                self.assertTrue(adp_res["ok"])
                self.assertGreaterEqual(adp_res["dataset"]["training_pairs"], 1)
                self.assertIn("Rust", adp_res["continuity"]["brief"])
                self.assertEqual(len(adp_res["skills"]), 1)

                # Verify UI HTML/JS contains 👍 / 👎 / Teach & Adaptation card
                html = urllib.request.urlopen(base + "/", timeout=5).read().decode("utf-8") + "\n" + urllib.request.urlopen(base + "/static/app.js", timeout=5).read().decode("utf-8")
                self.assertIn("Adaptation, Curiosity &amp; Learned Skills", html)
                self.assertIn("/api/chat/feedback", html)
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
