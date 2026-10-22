import json
import tempfile
import unittest
from pathlib import Path

from core.integration.manager import IntegrationManager
from core.integration.models import IntegrationState
from core.integration.registry import IntegrationRegistry


class IntegrationManagerProposalTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.path = Path(self.temp_dir.name) / "registry.json"
        self.registry = IntegrationRegistry(self.path)
        self.manager = IntegrationManager(self.registry)

    def test_proposal_without_evidence_does_not_guess_capabilities(self):
        self.manager.discover("new_tool")

        proposal = self.manager.proposal("new_tool")

        self.assertEqual(proposal["tool"], "new_tool")
        self.assertEqual(proposal["confidence"], 0.0)
        self.assertEqual(proposal["proposed_capabilities"], [])
        self.assertTrue(proposal["requires_user_approval"])
        self.assertIn("will not guess", proposal["reason"])
        self.assertEqual(
            proposal["state"],
            IntegrationState.AWAITING_APPROVAL.value,
        )

        saved = IntegrationRegistry(self.path).get("new_tool")
        self.assertEqual(saved.state, IntegrationState.AWAITING_APPROVAL)
        self.assertEqual(saved.confidence, 0.0)

    def test_proposal_confidence_and_evidence_match_usage(self):
        self.manager.discover("known_tool")

        usages = [
            ("read", "workflow_a", True),
            ("read", "workflow_a", True),
            ("write", "workflow_b", True),
            ("execute", "workflow_c", False),
        ]
        for capability, workflow, success in usages:
            self.manager.record_usage(
                "known_tool", capability, workflow, success
            )

        proposal = self.manager.proposal("known_tool")

        # usage_score = 4/10 = 0.4
        # success_rate = 3/4 = 0.75
        # capability_score = 3/3 = 1.0
        # confidence = round(0.45*0.4 + 0.35*0.75 + 0.20*1.0, 2)
        self.assertEqual(proposal["confidence"], 0.64)
        self.assertEqual(
            proposal["proposed_capabilities"],
            ["read", "write", "execute"],
        )
        self.assertEqual(
            proposal["evidence"]["total_uses"],
            4,
        )
        self.assertEqual(
            proposal["evidence"]["successful_uses"],
            3,
        )
        self.assertEqual(
            proposal["evidence"]["failed_uses"],
            1,
        )
        self.assertEqual(
            proposal["evidence"]["capability_usage"],
            {"read": 2, "write": 1, "execute": 1},
        )
        self.assertEqual(
            proposal["evidence"]["workflows"],
            {"workflow_a": 2, "workflow_b": 1, "workflow_c": 1},
        )
        self.assertTrue(proposal["requires_user_approval"])
        self.assertNotIn("reason", proposal)

        saved = IntegrationRegistry(self.path).get("known_tool")
        self.assertEqual(saved.confidence, proposal["confidence"])
        self.assertEqual(saved.state, IntegrationState.AWAITING_APPROVAL)

        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["known_tool"]["confidence"], 0.64)
        self.assertEqual(
            raw["known_tool"]["state"],
            IntegrationState.AWAITING_APPROVAL.value,
        )

    def test_proposal_for_unknown_tool_raises_key_error(self):
        with self.assertRaisesRegex(KeyError, "Unknown tool: missing_tool"):
            self.manager.proposal("missing_tool")


if __name__ == "__main__":
    unittest.main()
