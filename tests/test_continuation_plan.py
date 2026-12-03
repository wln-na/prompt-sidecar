"""Persistence, incremental planning, authorization and evidence boundary tests."""

from __future__ import annotations

import copy
import json
import sqlite3
import stat
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from continuation_plan import PlanManager, active_task, selectable_items
from continuation_store import ContinuationStore, PlanConflict


SCOPE = ("codex", "/private/home")
ANCHOR = {
    "turn_id": "turn-1", "user_request": "Implement A, B and C. Design the next stage.",
    "final_result": "A executed successfully. Credentials unavailable.",
}


def row(key: str, **extra: object) -> dict:
    return {
        "key": key, "title": key, "source_quote": ANCHOR["user_request"],
        "scope": "in_scope", **extra,
    }


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.directory) / "private" / "plans.sqlite3"

    def test_lazy_callable_path_restart_and_private_permissions(self) -> None:
        selected = [self.path]
        store = ContinuationStore(lambda: selected[0])
        self.assertFalse(self.path.exists())
        initial = store.load(SCOPE, "session")
        saved = store.save(SCOPE, "session", initial, 0)
        self.assertEqual(saved["version"], 1)
        restarted = ContinuationStore(self.path)
        self.assertEqual(restarted.load(SCOPE, "session"), saved)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        selected[0] = self.path.with_name("second.sqlite3")
        self.assertEqual(store.load(SCOPE, "session")["version"], 0)

    def test_memory_is_reused_and_isolated_and_closes(self) -> None:
        first, second = ContinuationStore(), ContinuationStore()
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        document = first.load(SCOPE, "session")
        first.save(SCOPE, "session", document, 0)
        self.assertEqual(first.load(SCOPE, "session")["version"], 1)
        self.assertEqual(second.load(SCOPE, "session")["version"], 0)
        first.close()
        self.assertIsNone(first._memory)

    def test_scope_session_and_user_isolation_and_hashed_identity(self) -> None:
        store = ContinuationStore(self.path)
        store.save(SCOPE, "sensitive-session", store.load(SCOPE, "sensitive-session"), 0)
        for scope, session, user in [
            (("codex", "other"), "sensitive-session", "default"),
            (SCOPE, "other", "default"), (SCOPE, "sensitive-session", "local"),
            (("codex/private", "home"), "sensitive-session", "default"),
        ]:
            self.assertEqual(store.load(scope, session, user)["version"], 0)
        with closing(sqlite3.connect(self.path)) as connection:
            identity = connection.execute("SELECT identity FROM plans").fetchone()[0]
        self.assertEqual(len(identity), 64)
        self.assertNotIn("sensitive-session", self.path.read_bytes().decode(errors="ignore"))

    def test_multi_instance_concurrent_cas_has_exactly_one_winner(self) -> None:
        stores = [ContinuationStore(self.path), ContinuationStore(self.path)]
        # Both readers observe the same initial state before either writer starts.
        documents = [store.load(SCOPE, "session") for store in stores]
        barrier = Barrier(2)

        def write(index: int) -> str:
            documents[index]["writer"] = index
            barrier.wait()
            try:
                stores[index].save(SCOPE, "session", documents[index], 0)
                return "saved"
            except PlanConflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(write, range(2)))
        self.assertCountEqual(outcomes, ["saved", "conflict"])
        saved = stores[0].load(SCOPE, "session")
        self.assertEqual(saved["version"], 1)
        self.assertEqual(outcomes[saved["writer"]], "saved")

    def test_store_rejects_lost_tasks_or_items_and_rolls_back(self) -> None:
        store = ContinuationStore(self.path)
        document = {"tasks": [{"id": "task", "items": [{"id": "a"}, {"id": "b"}]}]}
        saved = store.save(SCOPE, "session", document, 0)
        for replacement in [{"tasks": []}, {"tasks": [{"id": "task", "items": []}]}]:
            with self.assertRaises(ValueError):
                store.save(SCOPE, "session", replacement, 1)
            self.assertEqual(store.load(SCOPE, "session"), saved)
        self.assertEqual(store.save(SCOPE, "session", saved, 1)["version"], 2)

    def test_records_survive_restart_without_truncation_or_expiry(self) -> None:
        store = ContinuationStore(self.path)
        value = {"status": "sending", "expires_at": 0, "payload": "x" * 100_000}
        store.put_record("delivery", "private-id", value)
        store.put_record("review", "private-id", {"status": "pending"})
        restarted = ContinuationStore(self.path)
        self.assertEqual(restarted.get_record("delivery", "private-id"), value)
        self.assertEqual(restarted.list_records("delivery"), [value])
        self.assertIsNone(restarted.get_record("delivery", "missing"))
        value["status"] = "started"
        restarted.put_record("delivery", "private-id", value)
        self.assertEqual(store.list_records("delivery"), [value])
        self.assertEqual(len(store.list_records("review")), 1)

    def test_store_rejects_content_and_evidence_loss_under_retained_item_id(self) -> None:
        store = ContinuationStore(self.path)
        document = {"tasks": [{"id": "task", "items": [{
            "id": "a", "title": "Preserve detailed pending work", "status": "pending",
            "evidence": ["Original result"], "history": [{"action": "created"}],
        }]}]}
        saved = store.save(SCOPE, "session", document, 0)
        for field in ("title", "evidence", "history"):
            replacement = copy.deepcopy(saved)
            if field == "title":
                del replacement["tasks"][0]["items"][0][field]
            else:
                replacement["tasks"][0]["items"][0][field] = []
            with self.assertRaises(ValueError):
                store.save(SCOPE, "session", replacement, 1)
        self.assertEqual(store.load(SCOPE, "session"), saved)

    def test_two_managers_cannot_start_conflicting_work_concurrently(self) -> None:
        managers = [PlanManager(ContinuationStore(self.path)) for _ in range(2)]
        ledger = managers[0].reconcile(
            SCOPE, "session", {"task_relation": "new", "items": [row("A"), row("B")]},
            ANCHOR, "revision", 0,
        )
        task = active_task(ledger)
        barrier = Barrier(2)

        def start(index: int) -> str:
            barrier.wait()
            try:
                managers[index].transition(
                    SCOPE, "session", task_id=task["id"],
                    item_id=task["items"][index]["id"], status="in_progress",
                )
                return "started"
            except ValueError:
                return "rejected"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(start, range(2)))
        self.assertCountEqual(outcomes, ["started", "rejected"])
        saved = active_task(managers[0].get(SCOPE, "session"))
        self.assertEqual(sum(item["status"] == "in_progress" for item in saved["items"]), 1)


class PlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = ContinuationStore()
        self.addCleanup(self.store.close)
        self.manager = PlanManager(self.store)
        self.ledger = self.manager.get(SCOPE, "session")

    def reconcile(self, items: list[dict] | None = None, **extra: object) -> dict:
        proposal = {"task_relation": "same", "goal": "Implement A, B and C.",
                    "goal_basis": "explicit", "stage": "implementation",
                    "items": items or [], **extra}
        self.ledger = self.manager.reconcile(
            SCOPE, "session", proposal, ANCHOR, "rev-1", self.ledger["version"],
        )
        return active_task(self.ledger)

    def item(self, key: str) -> dict:
        return next(item for item in active_task(self.ledger)["items"] if item["key"] == key)

    def update(self, action: str, key: str = "", **extra: object) -> dict:
        task = active_task(self.ledger)
        self.ledger = self.manager.update(
            SCOPE, "session", expected_version=self.ledger["version"], task_id=task["id"],
            action=action, item_id=self.item(key)["id"] if key else "", **extra,
        )
        return active_task(self.ledger)

    def transition(self, key: str, status: str, **extra: object) -> dict:
        self.ledger = self.manager.transition(
            SCOPE, "session", task_id=active_task(self.ledger)["id"],
            item_id=self.item(key)["id"], status=status, **extra,
        )
        return self.item(key)

    def test_skip_empty_stages_keeps_future_items_and_records_the_reason(self) -> None:
        self.reconcile([row("A", stage="pre_implementation_verification")], stage="analysis")
        with self.assertRaisesRegex(ValueError, "原因"):
            self.update("skip_stage")
        task = self.update("skip_stage", reason="已有明确目标")
        self.assertEqual(task["stage"], "design")
        task = self.update("skip_stage", reason="无需新增设计")
        self.assertEqual(task["stage"], "pre_implementation_verification")
        self.assertEqual(task["stage_history"][-1]["status"], "skipped")
        self.assertEqual(task["stage_history"][-1]["reason"], "无需新增设计")
        self.assertEqual(task["items"][0]["status"], "pending")
        with self.assertRaisesRegex(ValueError, "没有待执行事项"):
            self.update("skip_stage", reason="不能绕过待办")

    def test_final_verification_cannot_be_skipped(self) -> None:
        self.reconcile(stage="verification", stage_quote="Verification passed.")
        task = active_task(self.ledger)
        task.update(stage="verification", stage_entry={"stage": "verification", "approved": True})
        self.ledger = self.store.save(SCOPE, "session", self.ledger, self.ledger["version"])
        with self.assertRaisesRegex(ValueError, "非最终阶段"):
            self.update("skip_stage", reason="无验收证据")

    def test_write_commands_are_optional_in_new_and_saved_plans(self) -> None:
        task = self.reconcile([
            row("A", write_paths=[".git/"]),
            row("B", write_paths=["backend/module.py"], verification_commands=[["pytest"]]),
            row("C"),
        ])
        items = {item["key"]: item for item in task["items"]}
        self.assertEqual(items["A"]["verification_commands"], [])
        self.assertEqual(items["B"]["verification_commands"], [["pytest"]])
        self.assertEqual(items["C"]["verification_commands"], [])
        old_ledger = copy.deepcopy(self.ledger)
        active_task(old_ledger)["items"][0].pop("verification_commands")
        self.store.save(SCOPE, "old-session", old_ledger, 0)
        old = active_task(self.manager.get(SCOPE, "old-session"))
        self.assertEqual(old["items"][0]["verification_commands"], [])

    def test_initial_ledger_and_user_id_passthrough(self) -> None:
        self.assertEqual(self.ledger, {"version": 0, "active_task_id": "", "tasks": []})
        self.reconcile([row("A")])
        self.assertEqual(self.manager.get(SCOPE, "session", "local")["tasks"], [])
        self.assertIsNone(active_task({"tasks": []}))

    def test_abc_survive_absent_proposal_and_keep_stable_identity(self) -> None:
        self.reconcile([row("A"), row("B"), row("C")])
        ids = {item["key"]: item["id"] for item in active_task(self.ledger)["items"]}
        self.update("complete", "A", evidence="User verified output")
        self.update("defer", "B", reason="Next week")
        self.transition("C", "in_progress")
        self.reconcile([row("A", id="model-renamed-a", status="pending")])
        self.assertEqual({item["key"]: item["id"]
                          for item in active_task(self.ledger)["items"]}, ids)
        self.assertEqual([self.item(key)["status"] for key in "ABC"],
                         ["completed", "deferred", "in_progress"])
        self.assertIn("User verified output", self.item("A")["evidence"])

    def test_new_activates_independent_task_and_manual_activate_restores_old(self) -> None:
        old = copy.deepcopy(self.reconcile([row("A")]))
        anchor = {
            **ANCHOR,
            "turn_id": "turn-new",
            "user_request": "这是一个新任务：Different goal",
        }
        self.ledger = self.manager.reconcile(
            SCOPE, "session", {
                "task_relation": "new", "task_relation_quote": "这是一个新任务",
                "goal": "Different goal", "items": [row("B")],
            },
            anchor, "rev-new", self.ledger["version"],
        )
        new = active_task(self.ledger)
        self.assertNotEqual(old["id"], new["id"])
        archived = self.ledger["tasks"][0]
        self.assertEqual(archived["id"], old["id"])
        self.assertEqual(archived["task_status"], "archived")
        self.assertEqual(archived["items"][0]["status"], "pending")
        self.assertEqual([item["key"] for item in new["items"]], ["B"])
        self.ledger = self.manager.update(
            SCOPE, "session", expected_version=self.ledger["version"],
            task_id=old["id"], action="activate",
        )
        self.assertEqual(active_task(self.ledger)["id"], old["id"])
        self.assertEqual(active_task(self.ledger)["task_status"], "active")
        self.assertEqual(
            next(task for task in self.ledger["tasks"] if task["id"] == new["id"])[
                "task_status"
            ],
            "archived",
        )

    def test_uncertain_and_mismatched_task_do_not_replace_goal_or_items(self) -> None:
        old = copy.deepcopy(self.reconcile([row("A")]))
        self.reconcile([row("B")], task_relation="uncertain", goal="Wrong goal")
        self.assertTrue(self.ledger["decision_required"])
        self.assertEqual(active_task(self.ledger), old)
        self.reconcile([row("C")], task_id="not-active", goal="Wrong goal")
        self.assertEqual(self.ledger["task_relation"], "uncertain")
        self.assertEqual(active_task(self.ledger), old)

    def test_same_task_preserves_goal_even_if_model_rephrases(self) -> None:
        goal = self.reconcile([row("A")])["goal"]
        self.reconcile([row("B")], goal="Unrelated rewritten goal")
        self.assertEqual(active_task(self.ledger)["goal"], goal)

    def test_missing_dependency_blocks_and_later_resolves_by_key(self) -> None:
        self.reconcile([row("B", depends_on=["A"])])
        self.assertEqual(self.item("B")["status"], "blocked")
        self.assertIn("缺失", self.item("B")["blocker"])
        self.reconcile([row("A")])
        self.assertEqual(self.item("B")["depends_on"], [self.item("A")["id"]])
        self.update("complete", "A", evidence="Verified A")
        self.assertEqual(self.item("B")["status"], "pending")

    def test_cycles_self_cycles_and_downstream_are_not_selectable(self) -> None:
        self.reconcile([
            row("A", depends_on=["B"]), row("B", depends_on=["A"]),
            row("C", depends_on=["C"]), row("D", depends_on=["A"]), row("E"),
        ])
        for key in "ABC":
            self.assertIn("循环", self.item(key)["blocker"])
        self.assertEqual(self.item("D")["status"], "blocked")
        selected = selectable_items(active_task(self.ledger))
        self.assertEqual([item["key"] for item in selected], ["E"])

    def test_suggested_items_require_explicit_authorization_before_scope_changes(self) -> None:
        self.reconcile([
            row("A", source_quote="invented authorization", stage="implementation"),
        ], stage="implementation", stage_quote=ANCHOR["user_request"])
        item = self.item("A")
        self.assertEqual(item["scope"], "suggested")
        self.assertEqual(item["source_basis"], "inferred")
        self.assertEqual(item["source_quote"], "")
        self.assertNotIn("authorized_by", item)
        self.assertEqual(selectable_items(active_task(self.ledger)), [item])
        with self.assertRaises(ValueError):
            self.transition("A", "in_progress")
        item = self.transition("A", "in_progress", authorize_suggested=True)
        self.assertEqual((item["scope"], item["authorized_by"]), ("in_scope", "user"))
        self.assertEqual(active_task(self.ledger)["stage"], "implementation")
        self.assertEqual(active_task(self.ledger)["stage_status"], "in_progress")

    def test_assistant_quote_is_valid_source_but_not_user_authorization(self) -> None:
        self.reconcile([row("A", source_quote="A executed successfully.")])
        self.assertEqual(self.item("A")["source_quote"], "A executed successfully.")
        self.assertEqual(self.item("A")["scope"], "suggested")
        self.assertEqual(self.item("A")["source_basis"], "inferred")

    def test_new_model_completed_status_never_completes_work(self) -> None:
        self.reconcile([row("A", status="completed", evidence=["invented"])])
        self.assertEqual(self.item("A")["status"], "pending")
        self.assertEqual(self.item("A")["evidence"], [])

    def test_result_updates_require_executed_item_and_exact_final_quote(self) -> None:
        self.reconcile([row("A")])
        update = {"key": "A", "status": "completed", "evidence_quote": "A executed successfully."}
        self.reconcile(updates=[update])
        self.assertEqual(self.item("A")["status"], "pending")
        self.transition("A", "in_progress")
        self.reconcile(updates=[{**update, "evidence_quote": ANCHOR["user_request"]}])
        self.assertEqual(self.item("A")["status"], "in_progress")
        self.reconcile(updates=[update])
        self.assertEqual(self.item("A")["status"], "awaiting_acceptance")
        self.assertEqual(self.item("A")["evidence"], ["A executed successfully."])

    def test_model_blocked_requires_reason_and_evidence_and_cannot_reset_terminal(self) -> None:
        self.reconcile([row("A")])
        update = {"key": "A", "status": "failed", "reason": "Missing credentials",
                  "evidence_quote": "Credentials unavailable."}
        self.reconcile(updates=[{**update, "reason": ""}])
        self.assertEqual(self.item("A")["status"], "pending")
        self.reconcile(updates=[update])
        self.assertEqual(self.item("A")["status"], "blocked")
        self.update("resume", "A")
        self.update("complete", "A", evidence="User fixed credentials and verified")
        self.reconcile(updates=[update])
        self.assertEqual(self.item("A")["status"], "completed")

    def test_new_blockers_are_preserved_and_unknown_sources_are_inferred(self) -> None:
        self.reconcile([
            row("A", blocker="Missing credentials", evidence_quote="Credentials unavailable."),
            row("B", blocker="Unknown external dependency"), row("C", status="blocked"),
        ])
        self.assertEqual(self.item("A")["blocker_basis"], "explicit")
        self.assertEqual(self.item("B")["blocker_basis"], "inferred")
        self.assertTrue(all(self.item(key)["status"] == "blocked" for key in "ABC"))
        self.assertEqual(selectable_items(active_task(self.ledger)), [])
        self.update("resume", "B")
        self.assertEqual(self.item("B")["status"], "pending")

    def test_awaiting_acceptance_blocks_only_dependents_while_running_blocks_reentry(self) -> None:
        self.reconcile([row("A"), row("B", depends_on=["A"]), row("C")])
        self.transition("A", "in_progress")
        self.assertEqual(selectable_items(active_task(self.ledger)), [])
        with self.assertRaises(ValueError):
            self.transition("C", "in_progress")
        self.transition("A", "awaiting_acceptance", evidence="Observed final output")
        selected = selectable_items(active_task(self.ledger))
        self.assertEqual([item["key"] for item in selected], ["C"])
        self.assertEqual(self.item("B")["status"], "blocked")
        self.update("complete", "A", evidence="Accepted output")
        self.assertEqual(self.item("B")["status"], "pending")

    def test_transition_never_completes_and_acceptance_requires_result_evidence(self) -> None:
        self.reconcile([row("A")])
        for status in ["completed", "sending", "cancelled", "awaiting_acceptance"]:
            with self.assertRaises(ValueError):
                self.transition("A", status)
        self.transition("A", "in_progress")
        with self.assertRaises(ValueError):
            self.transition("A", "awaiting_acceptance")
        version = self.ledger["version"]
        self.transition("A", "in_progress")
        self.assertEqual(self.ledger["version"], version)

    def test_manual_actions_require_evidence_reasons_and_legal_states(self) -> None:
        self.reconcile([row("A", source_quote="unverified")])
        for action in ["complete", "cancel", "defer", "supersede", "resume", "approve"]:
            with self.assertRaises(ValueError):
                self.update(action, "A")
        self.update("defer", "A", reason="Later")
        with self.assertRaises(ValueError):
            self.update("complete", "A", evidence="Not yet executed")
        self.update("resume", "A")
        self.update("complete", "A", evidence="User verified suggested item independently")
        for action in ["resume", "cancel", "defer", "supersede", "complete"]:
            with self.assertRaises(ValueError):
                self.update(action, "A", reason="Reason", evidence="Evidence")

    def test_completion_records_evidence_commit_user_and_time(self) -> None:
        self.reconcile([row("A")])
        self.update(
            "complete", "A", evidence="已核对目标提交", commit="abc1234",
        )
        item = self.item("A")
        self.assertEqual(item["status"], "completed")
        self.assertEqual(item["completion_evidence"], "已核对目标提交")
        self.assertEqual(item["completion_commit"], "abc1234")
        self.assertEqual(item["completed_by"], "default")
        self.assertTrue(item["completed_at"])
        self.assertIn("abc1234", item["history"][-1]["commit"])

    def test_cancel_and_supersede_retain_records_and_audit(self) -> None:
        self.reconcile([row("A"), row("B")])
        self.update("cancel", "A", reason="No longer needed")
        self.update("supersede", "B", reason="Replaced by C")
        self.reconcile([row("C")])
        self.assertEqual(self.item("A")["status"], "cancelled")
        self.assertEqual(self.item("B")["status"], "superseded")
        self.assertTrue(any(event["action"] == "cancel" for event in self.item("A")["history"]))
        self.assertTrue(any(event["action"] == "cancel" for event in self.ledger["history"]))

    def test_all_terminal_current_stage_items_complete_without_future_recommendation(self) -> None:
        self.reconcile(
            [row("A", stage="design"), row("B", stage="design"),
             row("C", stage="implementation", scope="suggested")],
            stage="design", stage_status="in_progress",
            stage_quote=ANCHOR["user_request"],
        )
        self.update("cancel", "A", reason="No longer needed")
        self.assertEqual(active_task(self.ledger)["stage_status"], "in_progress")
        self.update("supersede", "B", reason="Replaced")
        task = active_task(self.ledger)
        self.assertEqual(task["stage"], "design")
        self.assertEqual(task["stage_status"], "completed")
        self.assertEqual(task["recommended_item_id"], "")

    def test_terminal_items_clear_active_blocker_but_keep_history(self) -> None:
        self.reconcile(
            [row("A", blocker="Approval required",
                 evidence_quote="Implement A, B and C."), row("B")],
            stage="design",
        )
        self.assertEqual(self.item("A")["status"], "blocked")
        self.update("cancel", "A", reason="No longer needed")
        item = self.item("A")
        self.assertEqual(item["status"], "cancelled")
        self.assertEqual(item["blocker"], "")
        self.assertEqual(item["blocker_kind"], "")
        self.assertEqual(item["blocker_basis"], "")
        self.assertTrue(any(
            event["action"] == "cancel" and event.get("reason") == "No longer needed"
            for event in item["history"]
        ))
        self.assertEqual(active_task(self.ledger)["stage_status"], "in_progress")

    def test_user_reorder_priority_dependencies_and_actual_recommendation_match(self) -> None:
        self.reconcile([
            row("A", priority=3), row("B", kind="verification", priority=2),
            row("C", kind="proposal", priority=1),
            row("D", depends_on=["A"], priority=1),
        ])
        self.assertEqual(active_task(self.ledger)["recommended_item_id"], self.item("C")["id"])
        self.update("reorder", order=[self.item(key)["id"] for key in "DABC"])
        task = active_task(self.ledger)
        self.assertEqual([item["key"] for item in task["items"]], ["A", "D", "B", "C"])
        self.assertEqual(task["recommended_item_id"], self.item("A")["id"])
        self.assertEqual(selectable_items(task)[0]["id"], task["recommended_item_id"])
        self.assertIn("「A」", task["selection_reason"])
        self.assertIn("用户排序", task["selection_reason"])
        self.reconcile([row("E", priority=1)])
        self.assertEqual(active_task(self.ledger)["recommended_item_id"], self.item("A")["id"])

    def test_invalid_reorders_do_not_drop_items_or_increment_version(self) -> None:
        self.reconcile([row("A"), row("B")])
        before = copy.deepcopy(self.ledger)
        a, b = self.item("A")["id"], self.item("B")["id"]
        for order in [[], [a], [a, a], [a, "unknown"], [a, b, b], None]:
            with self.assertRaises(ValueError):
                self.update("reorder", order=order)
        self.assertEqual(self.manager.get(SCOPE, "session"), before)

    def test_future_stage_work_does_not_become_current_recommendation(self) -> None:
        self.reconcile([row("A")], stage="analysis", stage_status="completed")
        self.assertEqual(active_task(self.ledger)["stage_status"], "in_progress")
        self.update("complete", "A", evidence="Verified build")
        task = self.reconcile([row("B", kind="proposal", stage="design", scope="suggested")],
                              stage_status="completed")
        self.assertEqual(task["stage_status"], "completed")
        self.assertEqual(task["recommended_item_id"], "")
        self.assertIn("暂无可执行事项", task["selection_reason"])
        with self.assertRaises(ValueError):
            self.transition("B", "in_progress")
        self.assertEqual(active_task(self.ledger)["stage"], "analysis")

    def test_constraints_expire_by_turn_and_stage_but_history_remains(self) -> None:
        self.reconcile(
            [row("A", stage="design")], stage="analysis",
            constraints=["Only analyze this turn"],
        )
        self.assertEqual(active_task(self.ledger)["constraints_scope"], "turn")
        self.ledger = self.manager.reconcile(
            SCOPE, "session",
            {"task_relation": "same", "stage": "design", "stage_status": "in_progress"},
            {**ANCHOR, "user_request": "开始设计"}, "rev-stage", self.ledger["version"],
        )
        self.assertEqual(active_task(self.ledger)["constraints"], [])
        self.assertEqual(active_task(self.ledger)["constraint_history"][0]["text"],
                         "Only analyze this turn")
        self.ledger = self.manager.reconcile(
            SCOPE, "session", {"task_relation": "same", "constraints": ["Design is requested"]},
            {**ANCHOR, "turn_id": "turn-2"}, "rev-2", self.ledger["version"],
        )
        task = active_task(self.ledger)
        self.assertEqual(task["constraints"], ["Design is requested"])
        self.assertEqual(len(task["constraint_history"]), 2)

    def test_persistent_constraints_survive_turns_and_stage_changes(self) -> None:
        self.reconcile(
            [row("A", stage="design")],
            stage="analysis",
            constraints=["Only analyze this turn"],
            persistent_constraints=["Do not publish"],
        )
        self.assertEqual(active_task(self.ledger)["persistent_constraints"], ["Do not publish"])
        self.ledger = self.manager.reconcile(
            SCOPE, "session",
            {"task_relation": "same", "stage": "design", "stage_status": "in_progress"},
            {**ANCHOR, "user_request": "开始设计"}, "rev-stage", self.ledger["version"],
        )
        task = active_task(self.ledger)
        self.assertEqual(task["constraints"], [])
        self.assertEqual(task["persistent_constraints"], ["Do not publish"])
        self.ledger = self.manager.reconcile(
            SCOPE, "session",
            {"task_relation": "same", "constraints": [], "persistent_constraints": []},
            {**ANCHOR, "turn_id": "turn-2"}, "rev-2", self.ledger["version"],
        )
        task = active_task(self.ledger)
        self.assertEqual(task["constraints"], [])
        self.assertEqual(task["persistent_constraints"], ["Do not publish"])
        self.assertTrue(any(
            record["text"] == "Do not publish" and record["scope"] == "task"
            for record in task["constraint_history"]
        ))
        self.ledger = self.manager.reconcile(
            SCOPE, "session",
            {
                "task_relation": "same",
                "removed_persistent_constraints": ["Do not publish"],
            },
            {**ANCHOR, "turn_id": "turn-3"}, "rev-3", self.ledger["version"],
        )
        self.assertEqual(active_task(self.ledger)["persistent_constraints"], [])

    def test_persistent_constraint_is_not_duplicated_in_turn_constraints(self) -> None:
        self.reconcile(
            [row("A")],
            constraints=["本轮只做实现。", "不得修改生产配置。"],
            persistent_constraints=["不得修改生产配置"],
        )
        task = active_task(self.ledger)
        self.assertEqual(task["constraints"], ["本轮只做实现。"])
        self.assertEqual(task["persistent_constraints"], ["不得修改生产配置"])
        self.assertTrue(any(
            event["action"] == "turn_constraint_deduplicated"
            for event in task["history"]
        ))

    def test_existing_pending_item_accepts_evidence_backed_blocker(self) -> None:
        self.reconcile([row("A")])
        item_id = self.item("A")["id"]
        self.ledger = self.manager.reconcile(
            SCOPE, "session",
            {
                "task_relation": "same", "updates": [],
                "items": [row("A", id=item_id, blocker="Credentials unavailable",
                              evidence_quote="Credentials unavailable.")],
            },
            {**ANCHOR, "turn_id": "turn-2", "final_result": "Credentials unavailable."},
            "rev-2", self.ledger["version"],
        )
        self.assertEqual(self.item("A")["status"], "blocked")
        self.assertEqual(self.item("A")["blocker"], "Credentials unavailable")
        self.assertEqual(self.item("A")["blocker_basis"], "explicit")

    def test_stage_change_requires_a_stage_gate_even_with_evidence(self) -> None:
        self.reconcile([row("A")], stage="analysis", stage_status="completed")
        self.assertEqual(active_task(self.ledger)["stage"], "analysis")
        self.ledger = self.manager.reconcile(
            SCOPE, "session",
            {"task_relation": "same", "stage": "design", "stage_status": "in_progress"},
            {**ANCHOR, "turn_id": "turn-2"}, "rev-2", self.ledger["version"],
        )
        self.assertEqual(active_task(self.ledger)["stage"], "analysis")
        self.ledger = self.manager.reconcile(
            SCOPE, "session",
            {
                "task_relation": "same", "stage": "design", "stage_status": "in_progress",
                "stage_quote": "Design completed.",
            },
            {**ANCHOR, "turn_id": "turn-3", "final_result": "Design completed."},
            "rev-3", self.ledger["version"],
        )
        task = active_task(self.ledger)
        self.assertEqual(task["stage"], "analysis")
        self.assertTrue(any(
            event["action"] == "stage_change_ignored" for event in task["history"]
        ))

    def test_new_task_without_stage_evidence_starts_at_analysis(self) -> None:
        anchor = {
            "turn_id": "turn-unproven-stage",
            "user_request": "Continue the current task.",
            "final_result": "A generic summary without stage evidence.",
        }
        self.ledger = self.manager.reconcile(
            SCOPE, "session", {
                "task_relation": "new", "goal": "Continue the current task.",
                "stage": "verification", "items": [],
            }, anchor, "rev-unproven-stage", 0,
        )
        self.assertEqual(active_task(self.ledger)["stage"], "analysis")

    def test_premature_next_stage_is_clamped_to_completed_evidence_stage(self) -> None:
        anchor = {
            "turn_id": "turn-real-failure",
            "user_request": "设计方案已确认，开始实现。不得修改生产配置。本轮只做实现。",
            "final_result": "实现已完成，单元测试通过，发布未执行。",
        }
        proposal = {
            "task_relation": "same", "goal": "完成实现并核验结果",
            "goal_basis": "explicit", "stage": "verification",
            "stage_status": "in_progress",
            "stage_quote": "实现已完成，单元测试通过，发布未执行。",
            "constraints": ["本轮只做核验，不执行发布。", "不得修改生产配置。"],
            "persistent_constraints": ["不得修改生产配置。"],
            "items": [{
                "key": "verify", "title": "核验实现", "kind": "verification",
                "stage": "verification", "scope": "in_scope", "priority": 1,
                "depends_on": [], "completion_criteria": ["报告核验证据"],
                "source_quote": "实现已完成，单元测试通过，发布未执行。",
            }],
        }
        self.ledger = self.manager.reconcile(
            SCOPE, "session", proposal, anchor, "rev-real", self.ledger["version"],
        )
        task = active_task(self.ledger)
        self.assertEqual(task["stage"], "implementation")
        self.assertEqual(task["stage_status"], "in_progress")
        self.assertEqual(task["constraints"], ["本轮只做核验，不执行发布。"])
        self.assertEqual(task["persistent_constraints"], ["不得修改生产配置。"])

    def test_verification_activity_keeps_proposed_verification_stage(self) -> None:
        anchor = {
            "turn_id": "turn-verification",
            "user_request": "请完成升级兼容性验证。禁止发布。本轮只做验证。",
            "final_result": "实现已完成，单元测试通过，升级兼容性尚未验证。",
        }
        proposal = {
            "task_relation": "same", "goal": "完成升级兼容性验证",
            "goal_basis": "explicit", "stage": "verification",
            "stage_status": "in_progress",
            "stage_quote": "实现已完成，单元测试通过，升级兼容性尚未验证。",
            "constraints": ["本轮只做验证。"],
            "persistent_constraints": ["禁止发布。"],
            "items": [{
                "key": "verify", "title": "验证升级兼容性", "kind": "verification",
                "stage": "verification", "scope": "in_scope", "priority": 1,
                "depends_on": [], "completion_criteria": ["记录兼容性验证结果"],
                "source_quote": "升级兼容性尚未验证。",
            }],
        }
        self.ledger = self.manager.reconcile(
            SCOPE, "session", proposal, anchor, "rev-verification", self.ledger["version"],
        )
        task = active_task(self.ledger)
        self.assertEqual(task["stage"], "verification")
        self.assertEqual(task["stage_status"], "in_progress")

    def test_completed_verification_quote_does_not_complete_empty_stage(self) -> None:
        anchor = {
            "turn_id": "turn-completed-verification",
            "user_request": "继续处理当前任务。",
            "final_result": "升级兼容性验证已完成，发布未执行。",
        }
        proposal = {
            "task_relation": "same", "goal": "完成升级兼容性验证",
            "goal_basis": "explicit", "stage": "verification",
            "stage_status": "completed",
            "stage_quote": "升级兼容性验证已完成，发布未执行。",
            "constraints": ["本轮不发布。"],
            "persistent_constraints": ["禁止发布。"],
            "items": [],
        }
        self.ledger = self.manager.reconcile(
            SCOPE, "session", proposal, anchor, "rev-completed-verification",
            self.ledger["version"],
        )
        task = active_task(self.ledger)
        self.assertEqual(task["stage"], "verification")
        self.assertEqual(task["stage_status"], "in_progress")

    def test_future_conditional_stage_does_not_advance_current_stage(self) -> None:
        anchor = {
            "turn_id": "turn-design-review",
            "user_request": "先完成设计评审，再开始实现。本轮只做设计。",
            "final_result": "设计方案已完成，等待评审确认。",
        }
        proposal = {
            "task_relation": "same", "goal": "完成设计评审",
            "goal_basis": "explicit", "stage": "design",
            "stage_status": "completed",
            "stage_quote": "设计方案已完成，等待评审确认。",
            "constraints": ["本轮只做设计。"],
            "persistent_constraints": [],
            "items": [],
        }
        self.ledger = self.manager.reconcile(
            SCOPE, "session", proposal, anchor, "rev-design-review", self.ledger["version"],
        )
        task = active_task(self.ledger)
        self.assertEqual(task["stage"], "design")

    def test_unknown_item_stage_is_blocked_not_dispatched(self) -> None:
        self.reconcile([row("A", stage="not-a-stage")])
        item = self.item("A")
        self.assertEqual(item["stage"], "not-a-stage")
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(item["blocker_kind"], "invalid_stage")
        self.assertEqual(selectable_items(active_task(self.ledger)), [])

    def test_incidental_later_verification_does_not_advance_stage(self) -> None:
        anchor = {
            "turn_id": "turn-independent-verification",
            "user_request": "分析已完成。设计可以继续，升级验证作为独立事项。禁止发布。本轮只分析。",
            "final_result": "分析已完成，建议进入设计；升级验证尚未完成。",
        }
        proposal = {
            "task_relation": "same", "goal": "分析完成后推进设计",
            "goal_basis": "explicit", "stage": "analysis",
            "stage_status": "completed",
            "stage_quote": "分析已完成，建议进入设计；升级验证尚未完成。",
            "constraints": ["本轮只分析。"],
            "persistent_constraints": ["禁止发布。"],
            "items": [
                {
                    "key": "design", "title": "设计方案", "kind": "proposal",
                    "stage": "design", "scope": "suggested", "priority": 1,
                    "depends_on": [], "completion_criteria": ["给出设计方案"],
                    "source_quote": "建议进入设计。",
                },
                {
                    "key": "upgrade", "title": "升级验证", "kind": "verification",
                    "stage": "verification", "scope": "in_scope", "priority": 2,
                    "depends_on": [], "completion_criteria": ["记录验证结果"],
                    "source_quote": "升级验证尚未完成。",
                },
            ],
        }
        self.ledger = self.manager.reconcile(
            SCOPE, "session", proposal, anchor, "rev-independent-verification",
            self.ledger["version"],
        )
        self.assertEqual(active_task(self.ledger)["stage"], "analysis")

    def test_stale_reconcile_and_manual_update_fail_without_overwriting(self) -> None:
        self.reconcile([row("A")])
        before = copy.deepcopy(self.ledger)
        with self.assertRaises(PlanConflict):
            self.manager.reconcile(SCOPE, "session", {}, ANCHOR, "old", 0)
        with self.assertRaises(PlanConflict):
            self.manager.update(SCOPE, "session", expected_version=0,
                                task_id=active_task(self.ledger)["id"], action="activate")
        self.assertEqual(self.manager.get(SCOPE, "session"), before)

    def test_get_and_selection_are_detached_and_pure(self) -> None:
        task = self.reconcile([row("A"), row("B", depends_on=["A"])])
        before = copy.deepcopy(task)
        selectable_items(task)
        self.assertEqual(task, before)
        self.ledger["tasks"].clear()
        self.assertEqual(len(self.manager.get(SCOPE, "session")["tasks"]), 1)

    def test_legacy_tasks_receive_active_and_archived_status_without_rewriting_items(self) -> None:
        legacy = {
            "active_task_id": "task-current",
            "tasks": [
                {
                    "id": "task-current", "goal": "current", "items": [
                        {"id": "current-item", "title": "当前事项", "status": "pending"},
                    ],
                },
                {
                    "id": "task-old", "goal": "old", "items": [
                        {"id": "old-item", "title": "过期待办", "status": "pending"},
                    ],
                },
            ],
        }
        self.store.save(SCOPE, "legacy", legacy, 0)
        loaded = self.manager.get(SCOPE, "legacy")
        self.assertEqual([task["task_status"] for task in loaded["tasks"]], ["active", "archived"])
        self.assertEqual(loaded["tasks"][1]["items"][0]["status"], "pending")
        active = loaded["tasks"][0]
        self.assertEqual(active["stage"], "analysis")
        self.assertEqual(active["stage_graph_version"], 2)
        self.assertEqual(active["items"][0]["stage"], "analysis")
        self.assertTrue(active["stage_entry"]["approved"])
        reconciled = self.manager.reconcile(
            SCOPE, "legacy", {
                "task_relation": "same", "stage": "analysis",
                "items": [{"key": "current-item", "title": "当前事项"}],
            }, ANCHOR, "legacy-revision", loaded["version"],
        )
        self.assertEqual(active_task(reconciled)["stage"], "analysis")

    def test_legacy_high_risk_blocked_item_is_migrated_to_approval_gate(self) -> None:
        legacy = {
            "active_task_id": "task-risk",
            "tasks": [{
                "id": "task-risk",
                "goal": "Rewrite remote history",
                "stage": "implementation",
                "stage_status": "in_progress",
                "items": [{
                    "id": "item-rewrite",
                    "key": "rewrite",
                    "title": "执行远程 dev 历史重写",
                    "stage": "implementation",
                    "scope": "suggested",
                    "status": "blocked",
                    "actions": ["rewrite", "push"],
                    "blocker": "等待用户明确授权历史重写和强制推送",
                    "requires_approval": False,
                    "approval_status": "not_required",
                }],
            }],
        }
        self.store.save(SCOPE, "legacy-risk", legacy, 0)

        item = active_task(self.manager.get(SCOPE, "legacy-risk"))["items"][0]

        self.assertTrue(item["requires_approval"])
        self.assertEqual(item["approval_status"], "pending")
        self.assertEqual(item["blocker_kind"], "approval")
        self.assertEqual(active_task(self.manager.get(SCOPE, "legacy-risk"))[
            "stage_graph_version"
        ], 2)

    def test_high_risk_command_phrases_force_approval(self) -> None:
        proposal = {
            "task_relation": "same", "goal": "Protect remote history",
            "goal_basis": "explicit", "stage": "implementation",
            "stage_quote": "执行历史重写",
            "stage_status": "in_progress",
            "items": [
                {
                    "key": phrase.replace(" ", "-"),
                    "title": phrase,
                    "stage": "implementation",
                    "scope": "in_scope",
                    "actions": [phrase],
                    "source_quote": "执行历史重写",
                }
                for phrase in (
                    "git push --force", "git reset --hard", "delete remote branch",
                )
            ],
        }
        ledger = self.manager.reconcile(
            SCOPE, "risk-phrases", proposal,
            {
                "turn_id": "turn-risk", "user_request": "执行历史重写",
                "final_result": "等待授权",
            },
            "risk-phrases-revision", 0,
        )
        task = active_task(ledger)
        self.assertTrue(all(item["requires_approval"] for item in task["items"]))
        self.assertTrue(all(item["approval_status"] == "pending" for item in task["items"]))

    def test_graph_v1_pending_design_to_implementation_gate_is_invalidated(self) -> None:
        legacy = {
            "active_task_id": "task-gate",
            "tasks": [{
                "id": "task-gate",
                "goal": "Design then implement",
                "stage": "design",
                "stage_status": "completed",
                "stage_graph_version": 1,
                "stage_entry": {
                    "stage": "design", "approved": True, "basis": "stage_gate",
                },
                "stage_gate": {
                    "from_stage": "design",
                    "to_stage": "implementation",
                    "status": "awaiting_approval",
                    "request_id": "stage-plan-old",
                },
                "items": [{
                    "id": "design-item", "key": "design",
                    "title": "Design", "stage": "design",
                    "scope": "in_scope", "status": "completed",
                }],
            }],
        }
        self.store.save(SCOPE, "legacy-gate", legacy, 0)

        task = active_task(self.manager.get(SCOPE, "legacy-gate"))

        self.assertEqual(task["stage_graph_version"], 2)
        self.assertEqual(task["stage_gate"]["status"], "failed")
        self.assertIn("阶段图", task["stage_gate"]["error"])
        self.assertIn("pre_implementation_verification", task["stage_gate"]["error"])

    def test_graph_v1_failed_gate_target_is_rewritten_to_adjacent_stage(self) -> None:
        legacy = {
            "active_task_id": "task-old-failed-gate",
            "tasks": [{
                "id": "task-old-failed-gate", "goal": "Design then verify",
                "stage": "design", "stage_status": "completed",
                "stage_graph_version": 1,
                "stage_gate": {
                    "from_stage": "design", "to_stage": "implementation",
                    "status": "failed", "request_id": "old",
                },
                "items": [{
                    "id": "design-item", "stage": "design", "scope": "in_scope",
                    "status": "completed", "completion_evidence": "design complete",
                }],
            }],
        }
        self.store.save(SCOPE, "old-failed-gate", legacy, 0)

        task = active_task(self.manager.get(SCOPE, "old-failed-gate"))

        self.assertEqual(task["stage_gate"]["status"], "failed")
        self.assertEqual(
            task["stage_gate"]["to_stage"], "pre_implementation_verification",
        )
        self.assertIn("旧阶段草稿目标不再相邻", task["stage_gate"]["error"])

    def test_terminal_verification_discards_unactionable_stage_gate(self) -> None:
        legacy = {
            "active_task_id": "task-terminal-gate",
            "tasks": [{
                "id": "task-terminal-gate", "goal": "Finish verification",
                "stage": "verification", "stage_status": "completed",
                "stage_graph_version": 2,
                "stage_gate": {
                    "from_stage": "verification", "to_stage": "",
                    "status": "failed", "request_id": "stale-terminal-gate",
                    "error": "阶段图已升级：旧阶段草稿目标不再相邻，请重新生成 下一 阶段计划。",
                },
                "items": [{
                    "id": "verified", "stage": "verification", "scope": "in_scope",
                    "status": "completed", "completion_evidence": "verified",
                }],
            }],
        }
        self.store.save(SCOPE, "terminal-gate", legacy, 0)

        task = active_task(self.manager.get(SCOPE, "terminal-gate"))

        self.assertEqual(task["stage_gate"], {})
        self.assertEqual(task["stage_gate_history"][-1]["status"], "retired")
        self.assertIn("没有下一阶段", task["stage_gate_history"][-1]["reason"])

    def test_scheduler_parallel_hook_is_explicit_and_default_manual_behavior_is_unchanged(self) -> None:
        self.reconcile([row("A"), row("B")])
        self.transition("A", "in_progress")
        self.assertEqual(selectable_items(active_task(self.ledger)), [])
        self.assertEqual(
            [item["key"] for item in selectable_items(active_task(self.ledger), allow_parallel=True)],
            ["B"],
        )
        with self.assertRaises(ValueError):
            self.transition("B", "in_progress")
        item = self.transition("B", "in_progress", allow_parallel=True)
        self.assertEqual(item["status"], "in_progress")

    def test_structured_policy_fields_are_preserved_without_worker_scope_escalation(self) -> None:
        self.reconcile([row(
            "A", actions=["edit", "test"], write_paths=["backend/server.py"],
            risk_level="L0", verification_commands=[["python3", "-m", "unittest"]],
        )])
        item = self.item("A")
        self.assertEqual(item["actions"], ["edit", "test"])
        self.assertEqual(item["write_paths"], ["backend/server.py"])
        self.assertEqual(item["verification_profile"], "code")
        self.assertEqual(item["risk_level"], "L0")
        self.assertEqual(item["verification_commands"], [["python3", "-m", "unittest"]])
        self.ledger = self.manager.reconcile(
            SCOPE, "session",
            {
                "task_relation": "same", "goal": "Implement A, B and C.",
                "goal_basis": "explicit", "stage": "implementation",
                "items": [{
                    "key": "A", "title": "A", "source_quote": ANCHOR["user_request"],
                    "scope": "in_scope", "actions": ["read"],
                    "write_paths": ["frontend/app.js"],
                    "verification_commands": [["node", "--test"]],
                }],
            },
            ANCHOR, "rev-two", self.ledger["version"],
        )
        merged = self.item("A")
        self.assertEqual(merged["actions"], ["edit", "test", "read"])
        self.assertEqual(merged["write_paths"], ["backend/server.py", "frontend/app.js"])
        self.assertEqual(merged["verification_profile"], "code")
        self.assertEqual(merged["verification_commands"], [
            ["python3", "-m", "unittest"], ["node", "--test"],
        ])

    def test_conditional_follow_up_requires_failed_dependency_and_explicit_approval(self) -> None:
        anchor = {
            "turn_id": "turn-gate",
            "user_request": "验证失败时会阻塞。仅发现问题时才修复。",
            "final_result": "验证尚未执行。",
        }
        proposal = {
            "task_relation": "same", "goal": "验证并修复", "goal_basis": "explicit",
            "stage": "verification", "items": [
                {
                    "key": "verify", "title": "前置验证", "source_quote": anchor["user_request"],
                    "scope": "in_scope", "status": "blocked", "blocker": "验证发现问题",
                    "blocker_evidence_quote": anchor["user_request"],
                },
                {
                    "key": "fix", "title": "发现问题后修复",
                    "source_quote": anchor["user_request"], "scope": "in_scope",
                    "activation_condition": "on_dependency_failure",
                    "activation_item_id": "verify", "requires_approval": True,
                },
            ],
        }
        self.ledger = self.manager.reconcile(
            SCOPE, "session", proposal, anchor, "rev-gate", self.ledger["version"],
        )
        fix = self.item("fix")
        self.assertEqual(fix["status"], "blocked")
        self.assertEqual(fix["approval_status"], "pending")
        self.assertIn("等待用户批准", fix["blocker"])
        self.assertNotIn(fix["id"], {item["id"] for item in selectable_items(active_task(self.ledger))})
        self.update("approve", "fix")
        fix = self.item("fix")
        self.assertEqual(fix["approval_status"], "approved")
        self.assertEqual(fix["status"], "pending")
        self.assertEqual(fix["blocker"], "")
        self.assertIn(fix["id"], {item["id"] for item in selectable_items(active_task(self.ledger))})

    def test_high_risk_blocked_suggestion_requires_approval_and_unblocks_after_consent(self) -> None:
        self.reconcile([
            row(
                "rewrite",
                title="执行远程 dev 历史重写",
                scope="suggested",
                actions=["rewrite", "push", "verify"],
                blocker="等待用户明确授权历史重写和强制推送",
            ),
        ], stage="implementation")
        rewrite = self.item("rewrite")
        self.assertTrue(rewrite["requires_approval"])
        self.assertEqual(rewrite["approval_status"], "pending")
        self.assertEqual(rewrite["blocker_kind"], "approval")
        self.assertEqual(rewrite["scope"], "suggested")
        self.assertNotIn(
            rewrite["id"],
            {item["id"] for item in selectable_items(active_task(self.ledger))},
        )

        self.update(
            "approve", "rewrite", reason="用户批准具体范围",
            risk_acknowledged=True,
        )

        approved = self.item("rewrite")
        self.assertEqual(approved["scope"], "in_scope")
        self.assertEqual(approved["approval_status"], "approved")
        self.assertEqual(approved["status"], "pending")
        self.assertEqual(approved["blocker"], "")
        self.assertEqual(approved["authorized_by"], "user")

    def test_stage_mismatched_high_risk_item_can_become_follow_up_task(self) -> None:
        ledger = {
            "active_task_id": "task-complete",
            "tasks": [{
                "id": "task-complete", "goal": "Finish verification",
                "stage": "verification", "stage_status": "completed",
                "stage_entry": {"stage": "verification", "approved": True},
                "persistent_constraints": [
                    "采用方案 A：不改写历史。", "禁止发布",
                ],
                "items": [{
                    "id": "assessment", "key": "assessment", "title": "评估影响范围",
                    "stage": "verification", "scope": "in_scope", "status": "completed",
                    "depends_on": [], "completion_evidence": json.dumps({
                        "summary": "评估证据：清理全部 ZIP 会重写 115/116 个提交",
                    }, ensure_ascii=False),
                }, {
                    "id": "rewrite", "key": "rewrite", "title": "执行远程 dev 历史重写",
                    "stage": "implementation", "scope": "suggested", "status": "blocked",
                    "actions": ["rewrite", "push"], "requires_approval": True,
                    "approval_status": "pending", "blocker": "等待用户明确授权",
                    "blocker_kind": "approval", "depends_on": ["assessment"],
                    "completion_criteria": ["历史重写完成"],
                }],
            }],
        }
        self.store.save(SCOPE, "session", ledger, 0)
        self.ledger = self.manager.get(SCOPE, "session")
        source_task = active_task(self.ledger)
        source_item = next(item for item in source_task["items"] if item["key"] == "rewrite")

        self.ledger = self.manager.update(
            SCOPE, "session", expected_version=self.ledger["version"],
            task_id=source_task["id"], action="extract_task", item_id=source_item["id"],
            reason="把已越过阶段的动作转为独立后续任务",
        )

        new_task = active_task(self.ledger)
        old_task = next(task for task in self.ledger["tasks"] if task["id"] == source_task["id"])
        self.assertEqual(new_task["stage"], "implementation")
        self.assertEqual(new_task["task_status"], "active")
        self.assertEqual(old_task["task_status"], "archived")
        self.assertEqual(
            next(item for item in old_task["items"] if item["key"] == "rewrite")["status"],
            "superseded",
        )
        self.assertEqual(len(new_task["items"]), 1)
        extracted = new_task["items"][0]
        self.assertEqual(extracted["title"], "执行远程 dev 历史重写")
        self.assertEqual(extracted["scope"], "suggested")
        self.assertEqual(extracted["approval_status"], "pending")
        self.assertEqual(extracted["extracted_from_item_id"], source_item["id"])
        self.assertEqual(
            extracted["execution_evidence"][0]["summary"],
            "评估证据：清理全部 ZIP 会重写 115/116 个提交",
        )
        self.assertEqual(new_task["persistent_constraints"], ["禁止发布"])

        self.ledger = self.manager.update(
            SCOPE, "session", expected_version=self.ledger["version"],
            task_id=new_task["id"], action="approve", item_id=extracted["id"],
            reason="用户批准新任务中的历史重写范围", risk_acknowledged=True,
        )
        approved = active_task(self.ledger)["items"][0]
        self.assertEqual(approved["scope"], "in_scope")
        self.assertEqual(approved["approval_status"], "approved")
        self.assertEqual(approved["status"], "pending")
        self.assertEqual(approved["approval_scope"], "用户批准新任务中的历史重写范围")
        self.assertTrue(approved["risk_acknowledged"])

    def test_legacy_extracted_task_links_source_evidence(self) -> None:
        source_task = {
            "id": "task-source", "goal": "Prepare rewrite", "stage": "verification",
            "stage_status": "completed",
            "stage_entry": {"stage": "verification", "approved": True},
            "persistent_constraints": [
                "采用方案 A：不清理历史中的 ZIP，也不改写历史。",
                "禁止发布",
            ],
            "items": [{
                "id": "assessment", "key": "assessment", "title": "评估影响范围",
                "stage": "verification", "scope": "in_scope", "status": "completed",
                "depends_on": [], "completion_evidence": json.dumps({
                    "summary": "评估证据：清理全部 ZIP 会重写 115/116 个提交",
                }, ensure_ascii=False),
            }, {
                "id": "rewrite-source", "key": "rewrite-source", "title": "执行历史重写",
                "stage": "implementation", "scope": "suggested", "status": "superseded",
                "actions": ["rewrite", "push"], "depends_on": ["assessment"],
                "requires_approval": True, "approval_status": "pending",
            }],
        }
        extracted_task = {
            "id": "task-extracted", "goal": "Execute rewrite", "stage": "implementation",
            "stage_status": "in_progress", "task_status": "active",
            "stage_entry": {"stage": "implementation", "approved": True},
            "persistent_constraints": [
                "采用方案 A：不清理历史中的 ZIP，也不改写历史。",
                "禁止发布",
            ],
            "items": [{
                "id": "rewrite", "key": "rewrite", "title": "执行历史重写",
                "stage": "implementation", "scope": "suggested", "status": "blocked",
                "actions": ["rewrite", "push"], "depends_on": [],
                "requires_approval": True, "approval_status": "approved",
                "approved_by": "local", "approved_at": "2026-12-02T00:00:00Z",
                "extracted_from_task_id": "task-source",
                "extracted_from_item_id": "rewrite-source",
                "completion_criteria": ["仅在获得明确授权后执行并验证远程结果。"],
            }],
        }
        self.store.save(SCOPE, "legacy-session", {
            "active_task_id": "task-extracted", "tasks": [source_task, extracted_task],
        }, 0)
        ledger = self.manager.get(SCOPE, "legacy-session")
        task = active_task(ledger)
        item = task["items"][0]
        self.assertEqual(
            item["execution_evidence"][0]["summary"],
            "评估证据：清理全部 ZIP 会重写 115/116 个提交",
        )
        self.assertEqual(task["persistent_constraints"], ["禁止发布"])
        self.assertEqual(item["approval_status"], "pending")
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(item["blocker_kind"], "approval")

    def test_high_risk_approval_requires_scope_and_irreversible_ack(self) -> None:
        self.reconcile([row("rewrite", actions=["rewrite", "push"])])
        rewrite = self.item("rewrite")
        with self.assertRaises(ValueError):
            self.manager.update(
                SCOPE, "session", expected_version=self.ledger["version"],
                task_id=active_task(self.ledger)["id"], action="approve",
                item_id=rewrite["id"], reason="范围已批准",
            )

    def test_successful_verification_skips_conditional_follow_up(self) -> None:
        self.reconcile([
            row("A"),
            row(
                "fix", activation_condition="on_dependency_failure",
                activation_item_id="A", requires_approval=True,
            ),
        ])
        self.assertEqual(self.item("fix")["blocker"], "等待前置验证结果。")
        self.update("complete", "A", evidence="Verified")
        fix = self.item("fix")
        self.assertEqual(fix["status"], "skipped")
        self.assertEqual(fix["blocker"], "")
        self.assertEqual(fix["blocker_kind"], "")
        self.assertIn("未发现需要修复的问题", fix["skip_reason"])
        self.assertNotIn(
            fix["id"],
            {item["id"] for item in selectable_items(active_task(self.ledger))},
        )
        self.assertEqual(active_task(self.ledger)["stage_status"], "completed")
        with self.assertRaises(ValueError):
            self.update("approve", "fix")

    def test_read_refreshes_legacy_blocked_conditional_follow_up_as_skipped(self) -> None:
        self.reconcile([
            row("A"),
            row(
                "fix", activation_condition="on_dependency_failure",
                activation_item_id="A", requires_approval=True,
            ),
        ])
        task = active_task(self.ledger)
        item_a = self.item("A")
        fix = self.item("fix")
        item_a["status"] = "completed"
        fix.update(
            status="blocked", blocker="前置验证未发现需要修复的问题，无需执行。",
            blocker_kind="activation", blocker_basis="explicit",
        )
        self.ledger = self.manager.store.save(
            SCOPE, "session", self.ledger, self.ledger["version"],
        )
        self.ledger = self.manager.get(SCOPE, "session")
        refreshed = self.item("fix")
        self.assertEqual(refreshed["status"], "skipped")
        self.assertIn("未发现需要修复的问题", refreshed["skip_reason"])
        self.assertEqual(active_task(self.ledger)["stage_status"], "completed")


if __name__ == "__main__":
    unittest.main()
