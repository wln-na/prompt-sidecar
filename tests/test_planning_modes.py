"""Deterministic planning mode selection for the continuation loop."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from continuation_plan import planning_state


def task_fixture(items: list[dict], **extra: object) -> dict:
    task = {
        "id": "task-one",
        "goal": "Finish the current goal",
        "stage": "analysis",
        "stage_status": "in_progress",
        "stage_entry": {"stage": "analysis", "approved": True, "basis": "initial_task"},
        "stage_gate": {},
        "stage_history": [],
        "stage_gate_history": [],
        "plan_revision": 1,
        "plan_revisions": [],
        "task_status": "active",
        "items": items,
    }
    task.update(extra)
    return {"version": 1, "active_task_id": "task-one", "tasks": [task]}


def item(status: str = "pending", **extra: object) -> dict:
    value = {
        "id": "item-one",
        "key": "one",
        "title": "Do the work",
        "stage": "analysis",
        "scope": "in_scope",
        "status": status,
        "blocker": "",
        "depends_on": [],
        "activation_condition": "always",
        "requires_approval": False,
        "approval_status": "not_required",
        "evidence": [],
        "history": [],
    }
    value.update(extra)
    return value


class PlanningStateTests(unittest.TestCase):
    def test_empty_ledger_starts_one_new_task(self) -> None:
        state = planning_state({"version": 0, "active_task_id": "", "tasks": []})
        self.assertEqual(state["planning_mode"], "new_task")
        self.assertTrue(state["can_create_task"])

    def test_current_stage_candidate_preempts_new_recommendations(self) -> None:
        ledger = task_fixture([item()])
        state = planning_state(ledger, selected_item_id="item-one")
        self.assertEqual(state["planning_mode"], "execute_existing")
        self.assertEqual(state["analysis_state"], "dispatchable")
        self.assertEqual(state["executable_item_ids"], ["item-one"])
        self.assertEqual(state["recommended_item_id"], "item-one")

    def test_suggested_item_requires_explicit_selection(self) -> None:
        ledger = task_fixture([item(scope="suggested")])
        self.assertEqual(planning_state(ledger)["planning_mode"], "replan_same_task")
        selected = planning_state(ledger, selected_item_id="item-one")
        self.assertEqual(selected["planning_mode"], "execute_existing")
        self.assertEqual(selected["executable_item_ids"], ["item-one"])

    def test_selected_item_still_needs_dependencies_and_approval(self) -> None:
        missing = planning_state(task_fixture([
            item(depends_on=["missing"]),
        ]), selected_item_id="item-one")
        self.assertEqual(missing["planning_mode"], "replan_same_task")
        self.assertEqual(missing["executable_item_ids"], [])

        approval = planning_state(task_fixture([
            item(requires_approval=True, approval_status="pending"),
        ]), selected_item_id="item-one")
        self.assertEqual(approval["planning_mode"], "replan_same_task")
        self.assertEqual(approval["executable_item_ids"], [])

    def test_legacy_user_completed_suggestion_counts_as_authorized(self) -> None:
        ledger = task_fixture([
            item(
                "completed", scope="suggested", authorized_by="user",
                completion_evidence="用户确认已完成",
            ),
        ], stage_status="in_progress")
        state = planning_state(ledger)
        self.assertEqual(state["planning_mode"], "stage_completion")
        self.assertEqual(state["analysis_state"], "stage_completed")

    def test_completed_goal_with_direction_requests_relation_review(self) -> None:
        ledger = task_fixture(
            [item("completed", stage="verification", completion_evidence="验收通过")],
            stage="verification",
            stage_status="completed",
        )

        state = planning_state(ledger, direction="接下来评估远程 dev 历史重写")

        self.assertEqual(state["planning_mode"], "direction_review")
        self.assertEqual(state["analysis_state"], "dispatchable")
        self.assertTrue(state["can_replan"])
        self.assertTrue(state["can_create_task"])

    def test_stage_gate_precedes_direction_review(self) -> None:
        ledger = task_fixture(
            [item("completed", stage="implementation", completion_evidence="实施完成")],
            stage="implementation",
            stage_status="completed",
        )
        ledger["tasks"][0]["stage_gate"] = {
            "status": "awaiting_approval", "request_id": "gate-one",
        }

        state = planning_state(ledger, direction="接下来做另一个目标")

        self.assertEqual(state["planning_mode"], "stage_completion")
        self.assertEqual(state["analysis_state"], "waiting_stage_approval")

    def test_execution_and_acceptance_are_not_mistaken_for_replanning(self) -> None:
        executing = planning_state(task_fixture([item("in_progress")]))
        self.assertEqual(executing["planning_mode"], "execute_existing")
        self.assertEqual(executing["analysis_state"], "executing")
        self.assertEqual(executing["required_action"], "wait_for_result")

        awaiting = planning_state(task_fixture([item("awaiting_acceptance")]))
        self.assertEqual(awaiting["planning_mode"], "execute_existing")
        self.assertEqual(awaiting["analysis_state"], "awaiting_acceptance")
        self.assertEqual(awaiting["required_action"], "accept_result")

    def test_gate_states_map_to_explicit_human_actions(self) -> None:
        cases = {
            "planning": ("waiting_stage_plan", "wait_stage_plan"),
            "awaiting_approval": ("waiting_stage_approval", "approve_stage_plan"),
            "failed": ("failed", "retry_stage_plan"),
            "rejected": ("rejected", "needs_user_decision"),
        }
        for gate_status, expected in cases.items():
            with self.subTest(gate_status=gate_status):
                ledger = task_fixture([item("completed")])
                ledger["tasks"][0]["stage_gate"] = {"status": gate_status}
                state = planning_state(ledger)
                self.assertEqual(state["planning_mode"], "stage_completion")
                self.assertEqual(
                    (state["analysis_state"], state["required_action"]), expected,
                )

    def test_completed_stage_waits_for_next_stage_plan(self) -> None:
        ledger = task_fixture([item("completed")], stage_status="completed")
        state = planning_state(ledger)
        self.assertEqual(state["planning_mode"], "stage_completion")
        self.assertEqual(state["analysis_state"], "stage_completed")
        self.assertEqual(state["required_action"], "start_orchestrator")

    def test_verified_goal_completes_only_with_acceptance_evidence(self) -> None:
        completed = item(
            "completed", stage="verification", completion_evidence="User verified the result",
        )
        ledger = task_fixture(
            [completed], stage="verification", stage_status="completed",
        )
        state = planning_state(ledger)
        self.assertEqual(state["planning_mode"], "goal_complete")

        missed = task_fixture(
            [item("completed", stage="verification", completion_evidence="")],
            stage="verification", stage_status="completed",
        )
        self.assertEqual(planning_state(missed)["planning_mode"], "replan_same_task")

    def test_planner_is_pure_and_does_not_refresh_the_input(self) -> None:
        ledger = task_fixture([item()])
        before = copy.deepcopy(ledger)
        planning_state(ledger, selected_item_id="item-one")
        self.assertEqual(ledger, before)


if __name__ == "__main__":
    unittest.main()


class ModeConstrainedReconcileTests(unittest.TestCase):
    def setUp(self) -> None:
        from continuation_plan import PlanManager
        from continuation_store import ContinuationStore

        self.store = ContinuationStore()
        self.addCleanup(self.store.close)
        self.manager = PlanManager(self.store)
        self.scope = ("codex", "/fixture")
        self.anchor = {
            "turn_id": "turn-one",
            "user_request": "Continue the existing implementation.",
            "final_result": "The existing item is ready.",
        }

    def reconcile(self, proposal: dict, version: int, *, mode: str) -> dict:
        return self.manager.reconcile(
            self.scope, "session", proposal, self.anchor, f"rev-{version}", version,
            planning_mode=mode,
        )

    def create_task(self) -> dict:
        return self.reconcile(
            {
                "task_relation": "same", "goal": "Finish the implementation",
                "goal_basis": "explicit", "stage": "implementation",
                "stage_status": "in_progress",
                "items": [{
                    "key": "existing", "title": "Existing work",
                    "stage": "implementation", "scope": "in_scope", "priority": 1,
                    "source_quote": self.anchor["user_request"],
                }],
            },
            0,
            mode="replan_same_task",
        )

    def item(self, ledger: dict, key: str) -> dict:
        task = ledger["tasks"][0]
        return next(item for item in task["items"] if item["key"] == key)

    def test_execute_existing_discards_new_items_and_does_not_replan(self) -> None:
        ledger = self.create_task()
        before_revision = ledger["tasks"][0]["plan_revision"]
        ledger = self.reconcile(
            {
                "task_relation": "same", "goal": "A different goal",
                "stage": "implementation", "stage_status": "in_progress",
                "items": [
                    {"key": "existing", "title": "Existing work updated",
                     "stage": "implementation", "scope": "in_scope"},
                    {"key": "generic", "title": "Generic new suggestion",
                     "stage": "implementation", "scope": "in_scope"},
                ],
            },
            ledger["version"],
            mode="execute_existing",
        )
        task = ledger["tasks"][0]
        self.assertEqual([item["key"] for item in task["items"]], ["existing"])
        self.assertEqual(task["plan_revision"], before_revision)
        self.assertTrue(any(
            event["action"] == "new_items_ignored" for event in task["history"]
        ))

    def test_non_writing_modes_do_not_mutate_items(self) -> None:
        ledger = self.create_task()
        before = copy.deepcopy(ledger)
        proposal = {
            "task_relation": "same", "stage": "implementation",
            "items": [{"key": "new", "title": "Should not be written",
                       "stage": "implementation", "scope": "in_scope",
                       "source_quote": self.anchor["user_request"]}],
        }
        for mode in ("stage_completion", "goal_complete"):
            with self.subTest(mode=mode):
                result = self.reconcile(proposal, ledger["version"], mode=mode)
                self.assertEqual(result, before)

    def test_same_task_replan_downgrades_future_new_items(self) -> None:
        ledger = self.create_task()
        ledger = self.reconcile(
            {
                "task_relation": "same", "stage": "implementation",
                "stage_status": "in_progress",
                "items": [{
                    "key": "future", "title": "Future verification",
                    "stage": "verification", "scope": "in_scope",
                    "source_quote": "Future verification is needed.",
                }],
            },
            ledger["version"],
            mode="replan_same_task",
        )
        future = self.item(ledger, "future")
        self.assertEqual(future["scope"], "suggested")
        self.assertEqual(ledger["tasks"][0]["stage"], "implementation")

    def test_plan_revision_is_idempotent_for_same_base_version(self) -> None:
        ledger = self.create_task()
        proposal = {
            "task_relation": "same", "stage": "implementation",
            "stage_status": "in_progress",
            "items": [{"key": "new", "title": "New work", "stage": "implementation",
                       "scope": "in_scope", "source_quote": "Continue the existing implementation."}],
        }
        first = self.reconcile(proposal, ledger["version"], mode="replan_same_task")
        replay = self.manager.reconcile(
            self.scope, "session", proposal, self.anchor, "rev-replay", ledger["version"],
            planning_mode="replan_same_task",
        )
        self.assertEqual(replay["version"], first["version"])
        self.assertEqual(
            replay["tasks"][0]["plan_revision"], first["tasks"][0]["plan_revision"],
        )

    def test_idempotent_replay_returns_the_recorded_result_not_newer_state(self) -> None:
        ledger = self.create_task()
        base = ledger["version"]
        proposal = {
            "task_relation": "same", "stage": "implementation",
            "stage_status": "in_progress",
            "items": [{"key": "new", "title": "New work", "stage": "implementation",
                       "scope": "in_scope", "source_quote": self.anchor["user_request"]}],
        }
        first = self.reconcile(proposal, base, mode="replan_same_task")
        task = first["tasks"][0]
        self.manager.update(
            self.scope, "session", expected_version=first["version"],
            task_id=task["id"], action="defer", item_id=task["items"][-1]["id"],
            reason="temporary change",
        )
        replay = self.manager.reconcile(
            self.scope, "session", proposal, self.anchor, "rev-replay", base,
            planning_mode="replan_same_task",
        )
        self.assertEqual(replay["version"], first["version"])
        self.assertEqual(len(replay["tasks"][0]["items"]), len(first["tasks"][0]["items"]))

    def test_revision_snapshots_do_not_embed_older_snapshots(self) -> None:
        ledger = self.create_task()
        for index in range(8):
            ledger = self.reconcile(
                {
                    "task_relation": "same", "stage": "implementation",
                    "stage_status": "in_progress",
                    "items": [{
                        "key": f"extra-{index}", "title": f"Extra {index}",
                        "stage": "implementation", "scope": "in_scope",
                        "source_quote": self.anchor["user_request"],
                    }],
                },
                ledger["version"], mode="replan_same_task",
            )
        encoded = __import__("json").dumps(ledger, ensure_ascii=False)
        self.assertLess(len(encoded), 250_000)
        for record in ledger["tasks"][0]["plan_revisions"]:
            snapshot = record.get("result_snapshot", {})
            for task in snapshot.get("tasks", []):
                for nested in task.get("plan_revisions", []):
                    self.assertNotIn("result_snapshot", nested)

    def test_new_task_relation_requires_exact_explicit_quote(self) -> None:
        ledger = self.create_task()
        proposal = {
            "task_relation": "new", "goal": "Another goal",
            "task_relation_quote": "This quote is invented.",
            "stage": "analysis", "items": [],
        }
        ledger = self.reconcile(proposal, ledger["version"], mode="new_task")
        self.assertTrue(ledger["decision_required"])
        self.assertEqual(len(ledger["tasks"]), 1)

    def test_user_reorder_records_a_plan_revision(self) -> None:
        ledger = self.reconcile(
            {
                "task_relation": "same", "goal": "Finish the implementation",
                "goal_basis": "explicit", "stage": "implementation",
                "items": [
                    {"key": "one", "title": "One", "stage": "implementation",
                     "scope": "in_scope", "source_quote": self.anchor["user_request"]},
                    {"key": "two", "title": "Two", "stage": "implementation",
                     "scope": "in_scope", "source_quote": self.anchor["user_request"]},
                ],
            },
            0,
            mode="replan_same_task",
        )
        task = ledger["tasks"][0]
        before = task["plan_revision"]
        order = [task["items"][1]["id"], task["items"][0]["id"]]
        ledger = self.manager.update(
            self.scope, "session", expected_version=ledger["version"],
            task_id=task["id"], action="reorder", order=order, reason="调整执行顺序",
        )
        task = ledger["tasks"][0]
        self.assertEqual(task["plan_revision"], before + 1)
        self.assertEqual(task["plan_revisions"][-1]["planning_mode"], "user_reorder")
        self.assertEqual(task["plan_revisions"][-1]["updated_item_ids"], order)

    def test_explicit_completion_promotes_a_suggested_item(self) -> None:
        ledger = self.reconcile(
            {
                "task_relation": "same", "goal": "Finish the implementation",
                "goal_basis": "explicit", "stage": "implementation",
                "stage_status": "in_progress",
                "items": [{
                    "key": "suggested", "title": "Suggested work",
                    "stage": "implementation", "scope": "suggested",
                    "source_quote": "The existing item is ready.",
                }],
            },
            0,
            mode="replan_same_task",
        )
        task = ledger["tasks"][0]
        item = self.item(ledger, "suggested")
        ledger = self.manager.update(
            self.scope, "session", expected_version=ledger["version"],
            task_id=task["id"], action="complete", item_id=item["id"],
            evidence="用户确认实际结果满足完成条件。",
        )
        completed = self.item(ledger, "suggested")
        self.assertEqual(completed["scope"], "in_scope")
        self.assertEqual(completed["status"], "completed")

    def test_explicit_suggested_authorization_is_separate_from_normal_transition(self) -> None:
        from continuation_plan import active_task, selectable_items

        ledger = self.reconcile(
            {
                "task_relation": "same", "goal": "Finish the implementation",
                "goal_basis": "explicit", "stage": "implementation",
                "stage_status": "in_progress",
                "items": [{
                    "key": "suggested", "title": "Suggested work",
                    "stage": "implementation", "scope": "suggested",
                    "source_quote": "The existing item is ready.",
                }],
            },
            0,
            mode="replan_same_task",
        )
        task = active_task(ledger)
        item = self.item(ledger, "suggested")
        with self.assertRaises(ValueError):
            self.manager.transition(
                self.scope, "session", task_id=task["id"], item_id=item["id"],
                status="in_progress",
            )
        ledger = self.manager.transition(
            self.scope, "session", task_id=task["id"], item_id=item["id"],
            status="in_progress", authorize_suggested=True,
        )
        promoted = self.item(ledger, "suggested")
        self.assertEqual(promoted["scope"], "in_scope")
        self.assertEqual(selectable_items(active_task(ledger)), [])
