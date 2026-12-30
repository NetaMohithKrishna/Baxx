"""Unit tests for the Category-First Tool Plugin System (`core/category_loader.py`)."""

from __future__ import annotations

import tempfile
import unittest
import warnings
from pathlib import Path

from core.category_loader import (
    BUILTIN_CATEGORIES_DIR,
    CategorySpec,
    CategoryValidationError,
    CategoryToolResult,
    load_categories,
    provision_category_install,
    validate_pack_with_category,
)
from core.installer.catalog import get_mcp_pack
from core.installer.guard import autonomous_turn_guard
from core.tool_hub import ToolHub


class TestCategoryLoader(unittest.TestCase):
    def test_builtin_pilot_categories_load_zero_warnings(self) -> None:
        hub = ToolHub()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            cats = load_categories(
                manifest_dirs=(BUILTIN_CATEGORIES_DIR,),
                tool_hub=hub,
                verify_entrypoints=True,
            )
        user_warnings = [w for w in caught if issubclass(w.category, UserWarning)]
        self.assertEqual(user_warnings, [], f"Unexpected UserWarnings: {user_warnings}")
        expected_cats = {
            "math", "date_time", "obsidian", "rag", "browser", "filesystem",
            "git", "db", "vision", "coding", "search",
        }
        self.assertTrue(expected_cats.issubset(set(cats.keys())), f"Missing: {expected_cats - set(cats.keys())}")
        for ready_cat in ("math", "date_time", "obsidian", "rag", "git", "db", "coding", "search"):
            self.assertEqual(cats[ready_cat].status, "ready", f"{ready_cat} should be ready")
        for tool_name in ("calculator", "date_time", "obsidian", "rag", "code_intel", "sqlite_db", "coding_agent", "web_search"):
            self.assertTrue(hub.has_tool(tool_name), f"{tool_name} should be registered in ToolHub")
        self.assertEqual([s.name for s in hub.providers("calculation")], ["calculator"])
        self.assertEqual([s.name for s in hub.providers("date_time")], ["date_time"])
        self.assertEqual([s.name for s in hub.providers("rag_query")], ["rag"])
        self.assertEqual([s.name for s in hub.providers("obsidian_read")], ["obsidian"])
        self.assertEqual([s.name for s in hub.providers("coding")], ["coding_agent"])
        self.assertEqual([s.name for s in hub.providers("web_search")], ["web_search"])
        self.assertEqual([s.name for s in hub.list_for_domain("math")], ["calculator"])
        # vision is ready if tesseract is installed, otherwise degraded (zero warnings either way)
        self.assertIn(cats["vision"].status, ("ready", "degraded"))
        # browser is ready if playwright is installed, otherwise degraded (zero warnings either way)
        self.assertIn(cats["browser"].status, ("ready", "degraded"))
        self.assertEqual(cats["browser"].spec.trust_tier, "sandboxed_net")
        self.assertTrue(cats["browser"].spec.requires_approval)
        self.assertEqual(cats["coding"].spec.side_effect, "exec")
        self.assertTrue(cats["coding"].spec.requires_approval)
        # mcp_filesystem_npx stays disabled/locked (or degraded if npx missing)
        self.assertIn(cats["filesystem"].status, ("locked", "degraded"))
        self.assertFalse(hub.has_tool("mcp_filesystem_npx"))

    def test_invalid_manifest_fails_fast(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.yaml"
            bad.write_text("category: ''\nversion: 1\n", encoding="utf-8")
            with self.assertRaises(CategoryValidationError):
                load_categories(manifest_dirs=(Path(tmp),))

    def test_offline_category_with_allow_network_rejected(self) -> None:
        with self.assertRaises(ValueError):
            CategorySpec.model_validate({
                "category": "leaky",
                "trust_tier": "offline",
                "allow_network": True,
                "adapter": {"kind": "mcp_stdio", "package": "demo@1.0.0"},
            })

    def test_offline_bwrap_must_unshare_net_and_forbid_repo_root_mount(self) -> None:
        with self.assertRaises(ValueError):
            CategorySpec.model_validate({
                "category": "no_unshare",
                "trust_tier": "offline",
                "sandbox": {"runner": "bwrap", "unshare_net": False},
                "adapter": {"kind": "mcp_stdio", "package": "demo@1.0.0"},
            })
        for bad_mount in (".", "/", "data", "data/vault", ".git", "../outside"):
            with self.assertRaises(ValueError):
                CategorySpec.model_validate({
                    "category": "bad_mount",
                    "trust_tier": "offline",
                    "sandbox": {"runner": "bwrap", "unshare_net": True, "ro_mounts": [bad_mount]},
                    "adapter": {"kind": "mcp_stdio", "package": "demo@1.0.0"},
                })

    def test_missing_optional_binary_marks_degraded_with_zero_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cat_file = Path(tmp) / "ocr.yaml"
            cat_file.write_text(
                "category: vision_ocr\n"
                "version: 1\n"
                "trust_tier: offline\n"
                "default_enabled: true\n"
                "side_effect: read\n"
                "preflight:\n"
                "  check_binaries:\n"
                "    - __baxx_definitely_missing_binary__\n"
                "adapter:\n"
                "  kind: mcp_stdio\n"
                "  package: demo-ocr@1.0.0\n"
                "tools:\n"
                "  - name: ocr_reader\n"
                "    capabilities: [ocr]\n",
                encoding="utf-8",
            )
            hub = ToolHub()
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                cats = load_categories(manifest_dirs=(Path(tmp),), tool_hub=hub)
            self.assertEqual(caught, [])
            self.assertEqual(cats["vision_ocr"].status, "degraded")
            self.assertIn("__baxx_definitely_missing_binary__", cats["vision_ocr"].missing_binaries)
            self.assertFalse(hub.has_tool("ocr_reader"))

    def test_duplicate_tool_names_rejected_across_manifests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for cname in ("cat_a", "cat_b"):
                (Path(tmp) / f"{cname}.yaml").write_text(
                    f"category: {cname}\n"
                    "version: 1\n"
                    "trust_tier: offline\n"
                    "adapter:\n"
                    "  kind: mcp_stdio\n"
                    "  package: demo@1.0.0\n"
                    "tools:\n"
                    "  - name: shared_tool\n",
                    encoding="utf-8",
                )
            with self.assertRaises(CategoryValidationError):
                load_categories(manifest_dirs=(Path(tmp),))

    def test_autonomous_turn_cannot_provision_install_category(self) -> None:
        spec = CategorySpec.model_validate({
            "category": "custom_install",
            "trust_tier": "human_gated_install",
            "default_enabled": False,
            "side_effect": "install",
            "requires_approval": True,
            "adapter": {"kind": "mcp_stdio", "package": "demo@1.0.0"},
        })
        with autonomous_turn_guard():
            res = provision_category_install(spec, human_confirmed=True)
        self.assertFalse(res.ok)
        self.assertEqual(res.error_code, "PERMISSION_DENIED")

    def test_validate_pack_with_category_matches_hardened_filesystem_pack(self) -> None:
        pack = get_mcp_pack("mcp_filesystem_npx")
        self.assertIsNotNone(pack)
        spec = validate_pack_with_category(pack)
        self.assertEqual(spec.trust_tier, "offline")
        self.assertFalse(spec.allow_network)
        self.assertTrue(spec.sandbox.unshare_net)
        self.assertEqual(spec.sandbox.ro_mounts, ("docs",))

    def test_tool_result_envelope(self) -> None:
        ok = CategoryToolResult.success({"value": 42}, source="builtin")
        self.assertTrue(ok.ok)
        self.assertIsNone(ok.error_code)
        err = CategoryToolResult.failure("MISSING_DEP", "tesseract not found", retryable=False, source="adapter")
        self.assertFalse(err.ok)
        self.assertEqual(err.error_code, "MISSING_DEP")


if __name__ == "__main__":
    unittest.main()
