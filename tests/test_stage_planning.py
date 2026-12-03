"""Stage planning stays pure, bounded, and evidence-aware."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from stage_planning import (
    MAX_COMMAND_ARGS,
    MAX_ITEMS,
    MAX_PATH_CHARS,
    MAX_PROMPT_CHARS,
    MAX_TITLE_CHARS,
    STAGE_ORDER,
    STAGES,
    build_stage_plan_prompt,
    canonical_context_digest,
    next_stage,
    normalize_stage_plan,
)


ISSUE_KEYS = {"code", "message", "item_index", "field"}


def task_fixture() -> dict:
    return {
        "id": "task-stage",
        "goal": "Ship the approved stage planning flow.",
        "stage": "analysis",
        "stage_status": "completed",
        "constraints": ["Keep the HTTP API unchanged."],
        "persistent_constraints": ["Do not write outside the workspace."],
        "user_order": ["item-analysis"],
        "updated_at": "2026-12-01T10:00:00Z",
        "history": [{"action": "completed", "at": "2026-12-01T10:00:00Z"}],
        "items": [
            {
                "id": "item-analysis",
                "key": "analysis",
                "title": "Confirm the interface boundary",
                "stage": "analysis",
                "scope": "in_scope",
                "status": "completed",
                "source_turn_id": "turn-analysis",
                "source_quote": "Design must preserve the evidence boundary.",
                "evidence": ["The design must cover API compatibility."],
                "updated_at": "2026-12-01T10:00:00Z",
                "history": [{"action": "completed"}],
            },
            {
                "id": "item-future",
                "key": "future",
                "title": "Future implementation work",
                "stage": "implementation",
                "scope": "in_scope",
                "status": "pending",
            },
        ],
    }


def gate_fixture() -> dict:
    return {
        "from_stage": "analysis",
        "to_stage": "design",
        "evidence_refs": [
            {
                "item_id": "item-analysis",
                "turn_id": "turn-analysis",
                "quotes": [
                    "Design must preserve the evidence boundary.",
                    "The design must cover API compatibility.",
                ],
            }
        ],
    }


def raw_item(index: int = 1, **extra: object) -> dict:
    item = {
        "key": f"design-{index}",
        "title": f"Design item {index}",
        "stage": "design",
        "scope": "in_scope",
        "priority": 1,
        "depends_on": [],
        "completion_criteria": ["The design is reviewable."],
        "actions": ["design"],
        "write_paths": ["docs/design.md"],
        "verification_commands": [["python3", "-m", "unittest"]],
        "source_item_id": "item-analysis",
        "source_turn_id": "turn-analysis",
        "source_quote": "The design must cover API compatibility.",
    }
    item.update(extra)
    return item


def raw_plan(*items: dict, **extra: object) -> dict:
    plan = {
        "task_relation": "same",
        "stage": "design",
        "stage_status": "in_progress",
        "reason": "Analysis is complete; define the implementation design.",
        "items": list(items),
    }
    plan.update(extra)
    return plan


class StagePlanningTests(unittest.TestCase):
    def assert_issue_shape(self, issue: dict) -> None:
        self.assertEqual(set(issue), ISSUE_KEYS)
        self.assertIsInstance(issue["code"], str)
        self.assertIsInstance(issue["message"], str)
        self.assertIn(issue["item_index"], (None, *range(MAX_ITEMS + 10)))
        self.assertIsInstance(issue["field"], str)

    def codes(self, result: dict, key: str = "errors") -> list[str]:
        for issue in result[key]:
            self.assert_issue_shape(issue)
        return [issue["code"] for issue in result[key]]

    def test_stage_graph_only_moves_to_the_adjacent_stage(self) -> None:
        self.assertEqual(
            STAGES,
            (
                "analysis", "design", "pre_implementation_verification",
                "implementation", "verification",
            ),
        )
        self.assertEqual(
            STAGE_ORDER,
            {
                "analysis": 0, "design": 1,
                "pre_implementation_verification": 2,
                "implementation": 3, "verification": 4,
            },
        )
        self.assertEqual(next_stage("analysis"), "design")
        self.assertEqual(next_stage("design"), "pre_implementation_verification")
        self.assertEqual(
            next_stage("pre_implementation_verification"), "implementation",
        )
        self.assertEqual(next_stage("implementation"), "verification")
        self.assertIsNone(next_stage("verification"))
        with self.assertRaises(ValueError):
            next_stage("unknown")

    def test_context_digest_is_canonical_and_ignores_volatile_history(self) -> None:
        task = task_fixture()
        reordered = dict(reversed(list(copy.deepcopy(task).items())))
        reordered["updated_at"] = "2026-12-02T10:00:00Z"
        reordered["history"] = [{"action": "different audit entry"}]
        reordered["items"][0]["updated_at"] = "2026-12-02T10:00:00Z"
        reordered["items"][0]["history"] = [{"action": "different item audit"}]

        digest = canonical_context_digest(task)
        self.assertRegex(digest, r"^[a-f0-9]{64}$")
        self.assertEqual(digest, canonical_context_digest(reordered))

        changed = copy.deepcopy(task)
        changed["goal"] = "A different goal."
        self.assertNotEqual(digest, canonical_context_digest(changed))

    def test_prompt_is_deterministic_and_carries_only_stable_context(self) -> None:
        task = task_fixture()
        gate = gate_fixture()
        prompt = build_stage_plan_prompt(task, gate)
        reordered = gate_fixture()
        reordered["evidence_refs"] = [
            dict(reversed(list(gate["evidence_refs"][0].items())))
        ]

        self.assertEqual(prompt, build_stage_plan_prompt(task, reordered))
        self.assertIn(
            "analysis -> design -> pre_implementation_verification\n"
            "-> implementation -> verification",
            prompt,
        )
        self.assertIn('"to_stage": "design"', prompt)
        self.assertIn("item-analysis", prompt)
        self.assertIn("turn-analysis", prompt)
        self.assertIn(canonical_context_digest(task), prompt)
        self.assertNotIn("2026-12-01T10:00:00Z", prompt)
        self.assertNotIn("Future implementation work", prompt)
        self.assertIn("Default to zero suggested", prompt)
        self.assertIn("Put the checks in its completion criteria", prompt)

    def test_long_prompt_keeps_contract_and_evidence_refs(self) -> None:
        task = task_fixture()
        task["persistent_constraints"] = ["x" * 1000] * 20
        task["items"] = [
            {
                **copy.deepcopy(task["items"][0]),
                "id": f"item-{index}", "key": f"item-{index}",
                "title": "Long item " + "x" * 1000,
                "evidence": ["evidence " + "y" * 1000] * 10,
            }
            for index in range(20)
        ]
        gate = gate_fixture()
        gate["evidence_refs"] = [
            {
                "item_id": f"item-{index}",
                "turn_id": "turn-analysis",
                "quote": "evidence " + "z" * 500,
            }
            for index in range(20)
        ]

        prompt = build_stage_plan_prompt(task, gate)

        self.assertLessEqual(len(prompt), MAX_PROMPT_CHARS)
        self.assertIn("Canonical context and allowed evidence refs", prompt)
        self.assertIn('"evidence_refs"', prompt)
        self.assertIn('"item_id": "item-19"', prompt)

    def test_verified_in_scope_item_is_accepted_and_status_is_code_generated(self) -> None:
        raw = raw_plan(raw_item(title="T" * (MAX_TITLE_CHARS + 20)))
        raw["stage_status"] = "completed"

        result = normalize_stage_plan(raw, task_fixture(), gate_fixture())

        self.assertTrue(result["ok"], result)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["context_digest"], canonical_context_digest(task_fixture()))
        plan = result["plan"]
        self.assertEqual(plan["task_relation"], "same")
        self.assertEqual(plan["stage"], "design")
        self.assertEqual(plan["stage_status"], "in_progress")
        self.assertEqual(plan["snapshot_revision"], result["context_digest"])
        self.assertEqual(len(plan["items"]), 1)
        item = plan["items"][0]
        self.assertEqual(len(item["title"]), MAX_TITLE_CHARS)
        self.assertEqual(item["scope"], "in_scope")
        self.assertEqual(item["source_basis"], "explicit")
        self.assertTrue(item["source_verified"])
        self.assertNotIn("status", item)
        self.assertNotIn("approved", item)
        self.assertNotIn("completed", item)
        self.assertNotIn("in_progress", item)

    def test_bad_relation_stage_and_gate_transition_return_stable_errors(self) -> None:
        cases = []
        wrong_relation = raw_plan(raw_item(), task_relation="new")
        cases.append((wrong_relation, gate_fixture(), "task_relation_mismatch"))
        wrong_stage = raw_plan(raw_item(), stage="implementation")
        cases.append((wrong_stage, gate_fixture(), "stage_mismatch"))
        skipped_gate = gate_fixture()
        skipped_gate["to_stage"] = "implementation"
        cases.append((raw_plan(raw_item(stage="implementation")), skipped_gate,
                      "invalid_stage_transition"))

        for raw, gate, expected in cases:
            with self.subTest(expected=expected):
                result = normalize_stage_plan(raw, task_fixture(), gate)
                self.assertFalse(result["ok"])
                self.assertIsNone(result["plan"])
                self.assertIn(expected, self.codes(result))

    def test_gate_source_stage_must_match_the_current_task_stage(self) -> None:
        gate = gate_fixture()
        gate["from_stage"] = "design"
        gate["to_stage"] = "implementation"
        raw = raw_plan(raw_item(stage="implementation"), stage="implementation")

        result = normalize_stage_plan(raw, task_fixture(), gate)

        self.assertFalse(result["ok"])
        self.assertIn("invalid_stage_transition", self.codes(result))

    def test_item_limit_and_empty_plan_are_rejected(self) -> None:
        too_many = raw_plan(*(raw_item(index) for index in range(MAX_ITEMS + 1)))
        result = normalize_stage_plan(too_many, task_fixture(), gate_fixture())
        self.assertFalse(result["ok"])
        self.assertIn("too_many_items", self.codes(result))

        empty = normalize_stage_plan(raw_plan(), task_fixture(), gate_fixture())
        self.assertFalse(empty["ok"])
        self.assertIn("no_items", self.codes(empty))

    def test_wrong_stage_items_are_dropped_and_reported(self) -> None:
        result = normalize_stage_plan(
            raw_plan(raw_item(stage="verification"), raw_item(2)),
            task_fixture(),
            gate_fixture(),
        )

        self.assertTrue(result["ok"], result)
        self.assertIn("item_stage_mismatch", self.codes(result, "warnings"))
        self.assertEqual([item["key"] for item in result["plan"]["items"]], ["design-2"])

    def test_unverifiable_in_scope_sources_are_downgraded_to_suggested(self) -> None:
        unknown_item = raw_item(1, source_item_id="missing-item")
        unknown_turn = raw_item(2, source_turn_id="missing-turn")
        invented_quote = raw_item(3, source_quote="An invented claim.")
        suggested = raw_item(
            4,
            scope="suggested",
            source_item_id="",
            source_turn_id="",
            source_quote="",
        )
        result = normalize_stage_plan(
            raw_plan(unknown_item, unknown_turn, invented_quote, suggested),
            task_fixture(),
            gate_fixture(),
        )

        self.assertTrue(result["ok"], result)
        self.assertEqual(
            self.codes(result, "warnings").count("source_unverified"),
            3,
        )
        self.assertEqual([item["scope"] for item in result["plan"]["items"]],
                         ["suggested", "suggested", "suggested", "suggested"])
        self.assertEqual([item["source_basis"] for item in result["plan"]["items"]],
                         ["inferred", "inferred", "inferred", "inferred"])
        self.assertEqual([item["source_verified"] for item in result["plan"]["items"]],
                         [False, False, False, False])

    def test_evidence_refs_must_bind_both_item_and_turn(self) -> None:
        gate = gate_fixture()
        gate["evidence_refs"] = [
            {
                "item_id": "item-analysis",
                "quotes": ["The design must cover API compatibility."],
            }
        ]

        result = normalize_stage_plan(raw_plan(raw_item()), task_fixture(), gate)

        self.assertTrue(result["ok"], result)
        item = result["plan"]["items"][0]
        self.assertEqual(item["scope"], "suggested")
        self.assertFalse(item["source_verified"])
        self.assertIn("source_unverified", self.codes(result, "warnings"))

    def test_verified_source_in_suggested_item_is_not_marked_explicit(self) -> None:
        result = normalize_stage_plan(
            raw_plan(raw_item(scope="suggested")),
            task_fixture(),
            gate_fixture(),
        )

        self.assertTrue(result["ok"], result)
        item = result["plan"]["items"][0]
        self.assertTrue(item["source_verified"])
        self.assertEqual(item["scope"], "suggested")
        self.assertEqual(item["source_basis"], "inferred")

    def test_invalid_paths_and_commands_drop_untrusted_items(self) -> None:
        invalid_items = [
            raw_item(1, write_paths=["/etc/passwd"]),
            raw_item(2, write_paths=["../outside.txt"]),
            raw_item(3, write_paths=[".env"]),
            raw_item(4, verification_commands="python3 -m unittest"),
            raw_item(5, verification_commands=[["python3"] + ["arg"] * MAX_COMMAND_ARGS]),
            raw_item(6, write_paths=["x" * (MAX_PATH_CHARS + 1)]),
        ]
        result = normalize_stage_plan(
            raw_plan(*invalid_items, raw_item(7)),
            task_fixture(),
            gate_fixture(),
        )

        self.assertTrue(result["ok"], result)
        warning_codes = self.codes(result, "warnings")
        self.assertIn("invalid_path", warning_codes)
        self.assertIn("invalid_command", warning_codes)
        self.assertEqual([item["key"] for item in result["plan"]["items"]], ["design-7"])

    def test_forbidden_status_fields_are_never_trusted(self) -> None:
        untrusted = raw_item(
            1,
            status="completed",
            verification_status="passed",
            completion_evidence=["invented"],
        )
        good = raw_item(2)
        raw = raw_plan(untrusted, good, stage_status="completed")

        result = normalize_stage_plan(raw, task_fixture(), gate_fixture())

        self.assertTrue(result["ok"], result)
        self.assertIn("forbidden_status_field", self.codes(result, "warnings"))
        self.assertEqual([item["key"] for item in result["plan"]["items"]], ["design-2"])
        self.assertEqual(result["plan"]["stage_status"], "in_progress")
        self.assertNotIn("status", result["plan"])
        self.assertNotIn("completion_evidence", result["plan"]["items"][0])


if __name__ == "__main__":
    unittest.main()
