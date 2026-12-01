"""Structured Worker completion result parsing and validation."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from orchestrator_result import completion_criteria_contract, evaluate_worker_result


class WorkerResultTests(unittest.TestCase):
    def result(self, **overrides):
        value = {
            "run_id": "run-one",
            "item_id": "item-one",
            "status": "completed",
            "summary": "Verification completed",
            "completion_criteria": [
                {"criterion_id": "C1", "passed": True, "evidence": "command exit 0"},
                {"criterion_id": "C2", "passed": True, "evidence": "service health 200"},
            ],
        }
        value.update(overrides)
        return value

    def evaluate(self, text: str):
        return evaluate_worker_result(
            text,
            run_id="run-one",
            item_id="item-one",
            completion_criteria=["First criterion", "Second criterion"],
        )

    def test_contract_assigns_stable_criterion_ids(self) -> None:
        self.assertEqual(completion_criteria_contract(["A", "B"]), [
            {"criterion_id": "C1", "criterion": "A"},
            {"criterion_id": "C2", "criterion": "B"},
        ])

    def test_fenced_json_result_accepts_complete_evidence(self) -> None:
        text = "```json\n" + json.dumps(self.result(), ensure_ascii=False) + "\n```"
        result = self.evaluate(text)
        self.assertTrue(result["structured"])
        self.assertTrue(result["valid"])
        self.assertEqual(result["reason"], "")

    def test_json_result_with_surrounding_text_is_supported(self) -> None:
        text = "Final report:\n" + json.dumps(self.result()) + "\nDone."
        result = self.evaluate(text)
        self.assertTrue(result["valid"])

    def test_missing_failed_and_unsupported_evidence_are_distinct(self) -> None:
        missing = self.result(completion_criteria=[
            {"criterion_id": "C1", "passed": True, "evidence": "ok"},
        ])
        self.assertIn("missing: C2", self.evaluate(json.dumps(missing))["reason"])
        failed = self.result(completion_criteria=[
            {"criterion_id": "C1", "passed": True, "evidence": "ok"},
            {"criterion_id": "C2", "passed": False, "evidence": "health failed"},
        ])
        self.assertIn("failed: C2", self.evaluate(json.dumps(failed))["reason"])
        self.assertEqual(self.evaluate(json.dumps(failed))["conclusion"], "failed")
        no_evidence = self.result(completion_criteria=[
            {"criterion_id": "C1", "passed": True, "evidence": "ok"},
            {"criterion_id": "C2", "passed": True, "evidence": ""},
        ])
        self.assertIn("lack evidence: C2", self.evaluate(json.dumps(no_evidence))["reason"])

    def test_non_completed_status_and_identity_mismatch_are_rejected(self) -> None:
        self.assertIn("status: blocked", self.evaluate(
            json.dumps(self.result(status="blocked"))
        )["reason"])
        self.assertEqual(
            self.evaluate(json.dumps(self.result(status="blocked")))["conclusion"],
            "failed",
        )
        self.assertIn("does not identify", self.evaluate(
            json.dumps(self.result(run_id="run-other"))
        )["reason"])

    def test_natural_language_never_proves_completion(self) -> None:
        for text in (
            "run-one item-one First criterion passed. Second criterion passed.",
            "run-one item-one First criterion failed; Second criterion NOT satisfied.",
            "run-one-other item-one-other First criterion Second criterion",
            "run-one item-one 验收失败：First criterion、Second criterion 均未完成。",
        ):
            with self.subTest(text=text):
                result = self.evaluate(text)
                self.assertFalse(result["structured"])
                self.assertFalse(result["valid"])
                self.assertEqual(result["conclusion"], "incomplete")

    def test_missing_status_does_not_default_to_completed(self) -> None:
        payload = self.result()
        payload.pop("status")
        self.assertFalse(self.evaluate(json.dumps(payload))["valid"])

    def test_duplicate_criteria_cannot_overwrite_a_failure(self) -> None:
        for key, value in (("criterion_id", "C1"), ("criterion", "First criterion")):
            for passed in (False, True):
                with self.subTest(key=key, passed=passed):
                    payload = self.result(completion_criteria=[
                        {key: value, "passed": passed, "evidence": "first result"},
                        {key: value, "passed": True, "evidence": "conflicting result"},
                        {"criterion_id": "C2", "passed": True, "evidence": "second result"},
                    ])
                    result = self.evaluate(json.dumps(payload))
                    self.assertFalse(result["valid"])
                    self.assertIn("Duplicate", result["reason"])


if __name__ == "__main__":
    unittest.main()
