import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry
from core.resources.builtins import _ensure_builtin_tool


class BuiltinIntegrationTests(unittest.TestCase):
    def make_registry(self, tmp):
        return IntegrationRegistry(Path(tmp) / "registry.json")

    def test_new_builtin_follows_approval_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = self.make_registry(tmp)

            _ensure_builtin_tool(
                registry,
                "test_builtin",
                "Test builtin resource",
                ["capability_a", "capability_b"],
            )

            record = registry.get("test_builtin")
            self.assertIsNotNone(record)
            self.assertEqual(record.state, IntegrationState.INTEGRATED)
            self.assertEqual(
                record.capabilities,
                ["capability_a", "capability_b"],
            )

    def test_disabled_builtin_remains_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = self.make_registry(tmp)
            registry.discover("test_builtin")
            registry.disable("test_builtin")

            with self.assertRaisesRegex(
                RuntimeError, "Built-in resource is disabled"
            ):
                _ensure_builtin_tool(
                    registry,
                    "test_builtin",
                    "Test builtin resource",
                    ["capability_a"],
                )

            self.assertEqual(
                registry.get("test_builtin").state,
                IntegrationState.DISABLED,
            )

    def test_approved_builtin_finishes_integration_without_reproposal(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = self.make_registry(tmp)
            registry.discover("test_builtin")
            registry.create_proposal("test_builtin")
            registry.approve("test_builtin", ["capability_a"])

            with patch.object(
                registry,
                "create_proposal",
                wraps=registry.create_proposal,
            ) as proposal:
                _ensure_builtin_tool(
                    registry,
                    "test_builtin",
                    "Test builtin resource",
                    ["capability_a"],
                )
                proposal.assert_not_called()

            record = registry.get("test_builtin")
            self.assertEqual(record.state, IntegrationState.INTEGRATED)
            self.assertEqual(record.capabilities, ["capability_a"])

    def test_repeated_initialization_does_not_repropose(self):
        with tempfile.TemporaryDirectory() as tmp:
            registry = self.make_registry(tmp)

            _ensure_builtin_tool(
                registry,
                "test_builtin",
                "Test builtin resource",
                ["capability_a"],
            )

            before = registry.get("test_builtin")

            with patch.object(
                registry,
                "create_proposal",
                wraps=registry.create_proposal,
            ) as proposal:
                _ensure_builtin_tool(
                    registry,
                    "test_builtin",
                    "Test builtin resource",
                    ["capability_a"],
                )
                proposal.assert_not_called()

            after = registry.get("test_builtin")
            self.assertEqual(after.state, IntegrationState.INTEGRATED)
            self.assertEqual(after.capabilities, before.capabilities)


if __name__ == "__main__":
    unittest.main()
