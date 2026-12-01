"""Task-envelope minimization and determinism tests."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from orchestrator_context import build_task_envelope
from orchestrator_policy import PolicyEngine


class OrchestratorContextTests(unittest.TestCase):
    def setUp(self) -> None:
        self.run = {
            "run_id": "run-one", "session_id": "parent-one",
            "user_id": "local", "policy": {},
        }
        self.task = {
            "id": "task-one", "goal": "Implement the API",
            "persistent_constraints": ["禁止发布"],
            "constraints": ["本轮只修改 backend"],
            "transcript": "FULL PRIVATE TRANSCRIPT SHOULD NOT LEAK",
        }
        self.item = {
            "id": "item-api", "title": "Build API", "reason": "implement auth",
            "actions": ["edit", "test"], "write_paths": ["backend/server.py"],
            "completion_criteria": ["tests passed"],
            "source_turn_id": "turn-42", "depends_on": ["item-base"],
        }
        self.policy = PolicyEngine().decide(self.run, self.task, self.item)
        self.worktree = {
            "id": "wt-one", "path": "/private/managed/run-one/api",
        }

    def envelope(self, **overrides: object) -> dict:
        values = {
            "run": self.run, "task": self.task, "item": self.item,
            "worktree": self.worktree, "policy": self.policy,
            "dependency_results": {
                "item-base": {
                    "ref": "turn-40/result",
                    "summary": "base result summary",
                    "full_text": "SHOULD NOT APPEAR",
                }
            },
            **overrides,
        }
        return json.loads(build_task_envelope(**values))

    def test_envelope_is_deterministic_and_contains_required_contract(self) -> None:
        first = build_task_envelope(
            run=self.run, task=self.task, item=self.item, worktree=self.worktree,
            policy=self.policy,
        )
        second = build_task_envelope(
            run=self.run, task=self.task, item=self.item, worktree=self.worktree,
            policy=self.policy,
        )
        self.assertEqual(first, second)
        envelope = json.loads(first)
        self.assertEqual(envelope["run_id"], "run-one")
        self.assertEqual(envelope["item_id"], "item-api")
        self.assertEqual(envelope["goal"], "Implement the API")
        self.assertIn("禁止发布", envelope["constraints"])
        self.assertIn("本轮只修改 backend", envelope["constraints"])
        self.assertEqual(envelope["completion_criteria"], ["tests passed"])
        self.assertEqual(envelope["completion_criteria_contract"], [{
            "criterion_id": "C1", "criterion": "tests passed",
        }])
        self.assertEqual(envelope["result_contract"]["format"], "json_object")
        self.assertEqual(
            envelope["result_contract"]["completion_criteria"],
            envelope["completion_criteria_contract"],
        )
        self.assertIn("item-api", envelope["reporting_requirements"][0])
        self.assertTrue(any(
            "criterion_id" in requirement
            for requirement in envelope["reporting_requirements"]
        ))
        self.assertEqual(envelope["target"]["worktree"], "/private/managed/run-one/api")

    def test_envelope_uses_dependency_refs_and_summaries_only(self) -> None:
        envelope = self.envelope()
        self.assertIn("turn-42", envelope["input_refs"])
        self.assertIn("turn-40/result", envelope["input_refs"])
        self.assertEqual(envelope["dependency_results"][0]["summary"], "base result summary")
        encoded = json.dumps(envelope)
        self.assertNotIn("SHOULD NOT APPEAR", encoded)
        self.assertNotIn("FULL PRIVATE TRANSCRIPT", encoded)

    def test_envelope_omits_sensitive_paths_and_unrelated_absolute_paths(self) -> None:
        self.item = {
            **self.item,
            "write_paths": ["backend/server.py", ".env", "/private/secret.txt"],
            "notes": "C:/Users/example-user/private/token",
        }
        envelope = self.envelope()
        encoded = json.dumps(envelope)
        self.assertIn("backend/server.py", encoded)
        self.assertNotIn(".env", encoded)
        self.assertNotIn("/private/secret.txt", encoded)
        self.assertNotIn("C:/Users/example-user/private/token", encoded)

    def test_approval_policy_is_explicit_in_envelope(self) -> None:
        self.item = {**self.item, "actions": ["publish"], "write_paths": []}
        policy = PolicyEngine().decide(self.run, self.task, self.item)
        envelope = self.envelope(policy=policy)
        self.assertEqual(envelope["execution_policy"], "approval_required")
        self.assertEqual(envelope["risk_level"], "L3")


if __name__ == "__main__":
    unittest.main()
