"""Deterministic risk policy tests for orchestrator items."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from orchestrator_policy import PolicyEngine, RiskLevel


def run(policy: dict | None = None) -> dict:
    return {"run_id": "run-one", "policy": policy or {}}


def item(**extra: object) -> dict:
    return {
        "id": "item-one", "title": "Read repository",
        "actions": ["read"], "write_paths": [], "risk_level": "L0", **extra,
    }


class OrchestratorPolicyTests(unittest.TestCase):
    def test_l0_read_only_is_automatically_allowed_and_accepted(self) -> None:
        decision = PolicyEngine().decide(run(), {"constraints": []}, item())
        self.assertEqual(decision.risk_level, RiskLevel.L0)
        self.assertTrue(decision.allowed)
        self.assertFalse(decision.requires_approval)
        self.assertTrue(decision.auto_accept)

    def test_l1_relative_writes_are_allowed_but_await_acceptance(self) -> None:
        decision = PolicyEngine().decide(
            run(), {"constraints": []},
            item(actions=["read", "edit", "test"], write_paths=["backend/server.py"]),
        )
        self.assertEqual(decision.risk_level, RiskLevel.L1)
        self.assertTrue(decision.allowed)
        self.assertFalse(decision.requires_approval)
        self.assertFalse(decision.auto_accept)
        self.assertIn("path:backend/server.py", decision.resources)
        self.assertIn("repo:run-one", decision.resources)

    def test_l1_can_auto_accept_only_when_explicitly_configured(self) -> None:
        target = item(actions=["edit"], write_paths=["backend/server.py"])
        self.assertFalse(PolicyEngine().decide(run(), {}, target).auto_accept)
        self.assertTrue(
            PolicyEngine(auto_accept_l1=True).decide(run(), {}, target).auto_accept
        )

    def test_absolute_or_unlisted_write_requires_approval(self) -> None:
        engine = PolicyEngine(allowed_write_roots=["backend"])
        outside = engine.decide(
            run(), {}, item(actions=["edit"], write_paths=["frontend/app.js"]),
        )
        absolute = engine.decide(
            run(), {}, item(actions=["edit"], write_paths=["/etc/passwd"]),
        )
        self.assertEqual(outside.risk_level, RiskLevel.L2)
        self.assertTrue(outside.requires_approval)
        self.assertFalse(outside.allowed)
        self.assertEqual(absolute.risk_level, RiskLevel.L2)
        self.assertTrue(absolute.requires_approval)

    def test_publish_rewrite_merge_push_delete_and_sensitive_paths_require_l3(self) -> None:
        engine = PolicyEngine()
        for action in ["publish", "rewrite", "merge", "push", "delete"]:
            with self.subTest(action=action):
                decision = engine.decide(
                    run(), {}, item(actions=[action], write_paths=["README.md"]),
                )
                self.assertEqual(decision.risk_level, RiskLevel.L3)
                self.assertTrue(decision.requires_approval)
                self.assertFalse(decision.allowed)
        sensitive = engine.decide(
            run(), {}, item(actions=["edit"], write_paths=["config/.env"]),
        )
        self.assertEqual(sensitive.risk_level, RiskLevel.L3)
        self.assertTrue(sensitive.requires_approval)

    def test_explicit_item_approval_allows_previously_blocked_high_risk_action(self) -> None:
        decision = PolicyEngine().decide(
            run(), {},
            item(
                actions=["rewrite", "push"],
                requires_approval=True,
                approval_status="approved",
            ),
        )

        self.assertEqual(decision.risk_level, RiskLevel.L3)
        self.assertTrue(decision.allowed)
        self.assertFalse(decision.requires_approval)

    def test_worker_reported_risk_cannot_lower_derived_risk(self) -> None:
        decision = PolicyEngine().decide(
            run(), {},
            item(actions=["edit"], write_paths=["backend/server.py"], risk_level="L0"),
        )
        self.assertEqual(decision.risk_level, RiskLevel.L1)
        self.assertTrue(decision.allowed)

    def test_write_action_without_path_requires_approval(self) -> None:
        decision = PolicyEngine().decide(run(), {}, item(actions=["edit"], write_paths=[]))
        self.assertEqual(decision.risk_level, RiskLevel.L2)
        self.assertTrue(decision.requires_approval)
        self.assertFalse(decision.allowed)

    def test_scheduler_callable_shape_is_json_friendly(self) -> None:
        decision = PolicyEngine()(run(), {}, item())
        self.assertEqual(decision["risk_level"], "L0")
        self.assertTrue(decision["allowed"])


if __name__ == "__main__":
    unittest.main()
