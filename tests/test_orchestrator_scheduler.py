"""Deterministic scheduler state-machine tests without a resident service."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from continuation_plan import PlanManager, active_task
from continuation_store import ContinuationStore
from orchestrator_scheduler import OrchestratorScheduler
from orchestrator_store import OrchestratorStore


SCOPE = ("codex", "/private/repo")
ANCHOR = {
    "turn_id": "turn-one",
    "user_request": "Implementation complete. Verification passed. Implement A and B.",
    "final_result": "No implementation has started.",
}


class FakeDispatcher:
    def __init__(self) -> None:
        self.sends: list[dict] = []
        self.observations: list[dict] = []
        self.send_status = "sent"
        self.observe_status = "started"
        self.evidence = "tests passed"
        self.completed = False
        self.resources_by_item: dict[str, list[str]] = {}

    def resources(self, run: dict, task: dict, item: dict) -> list[str]:
        return self.resources_by_item.get(item["key"], [f"repo:{run['run_id']}"])

    def prepare(self, run: dict, task: dict, item: dict) -> dict:
        return {
            "source": "codex",
            "session_id": "worker-" + item["id"],
            "model_id": "test-model",
            "worktree_id": "wt-" + item["id"],
            "cwd": "/tmp/" + item["id"],
        }

    def send(self, run: dict, task: dict, item: dict, worker: dict, attempt: dict) -> dict:
        self.sends.append({
            "run_id": run["run_id"], "item_id": item["id"],
            "attempt_id": attempt["attempt_id"], "worker": worker,
        })
        status = self.send_status
        number = attempt["attempt_number"]
        return {
            "status": status,
            "turn_id": "turn-" + str(number),
            "request_text": "envelope-" + str(number),
            "sent_turn_id": "queue-" + str(number),
            "client_user_message_id": "client-" + str(number),
            "reason": "simulated send" if status != "sent" else "",
        }

    def observe(self, run: dict, task: dict, item: dict, worker: dict, attempt: dict) -> dict:
        self.observations.append({
            "run_id": run["run_id"], "item_id": item["id"],
            "attempt_id": attempt["attempt_id"], "status": attempt["status"],
        })
        return {
            "status": self.observe_status,
            "turn_id": attempt.get("turn_id") or "observed-turn",
            "evidence": self.evidence,
            "item_status": "completed" if self.completed else "awaiting_acceptance",
            "auto_accept": self.completed,
            "reason": "",
        }


class OrchestratorSchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.directory) / "private" / "continuation.sqlite3"
        self.continuation = ContinuationStore(self.path)
        self.addCleanup(self.continuation.close)
        self.store = OrchestratorStore(self.continuation)
        self.plans = PlanManager(self.continuation)
        self.dispatcher = FakeDispatcher()

    def make_plan(self, items: list[tuple[str, list[str], list[str]]] | None = None) -> dict:
        definitions = items or [("A", [], []), ("B", [], [])]
        proposal = {
            "task_relation": "same",
            "goal": "Implement A and B.",
            "goal_basis": "explicit",
            "stage": "implementation",
            "stage_quote": "Implementation complete.",
            "stage_status": "in_progress",
            "items": [
                {
                    "key": key,
                    "title": key,
                    "kind": "work",
                    "stage": "implementation",
                    "scope": "in_scope",
                    "priority": 1,
                    "depends_on": dependencies,
                    "completion_criteria": ["tests passed"],
                    "source_quote": "Implement A and B.",
                    "resource_keys": resources,
                }
                for key, dependencies, resources in definitions
            ],
        }
        ledger = self.plans.reconcile(SCOPE, "session-one", proposal, ANCHOR, "rev-one", 0)
        return active_task(ledger)

    def make_scheduler(self) -> OrchestratorScheduler:
        return OrchestratorScheduler(
            self.store,
            self.plans,
            dispatcher=self.dispatcher,
            policy=lambda run, task, item: {
                "allowed": True,
                "requires_approval": False,
                "risk_level": "L1",
                "reason": "test policy",
                "resources": self.dispatcher.resources(run, task, item),
            },
        )

    def make_run(self, task: dict, *, max_workers: int = 1) -> dict:
        run = self.store.create_run(
            run_id="run-one",
            plan_id="plan-one",
            task_id=task["id"],
            scope=SCOPE,
            session_id="session-one",
            user_id="default",
            max_workers=max_workers,
            policy={"max_workers": max_workers},
        )
        self.store.update_run_status("run-one", "created", "running")
        return self.store.get_run(run["run_id"])

    def test_tick_dispatches_once_and_reserves_before_external_send(self) -> None:
        run = self.make_run(self.make_plan())
        scheduler = self.make_scheduler()
        first = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(first.runs[0].dispatched, 1)
        self.assertEqual(len(self.dispatcher.sends), 1)
        attempts = self.store.list_attempts("run-one")
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["status"], "sent")
        second = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(second.runs[0].dispatched, 0)
        self.assertEqual(second.runs[0].observed, 1)
        self.assertEqual(len(self.dispatcher.sends), 1)
        self.assertEqual(self.dispatcher.observations[0]["attempt_id"], attempts[0]["attempt_id"])

    def test_paused_run_observes_active_work_but_does_not_dispatch_new_items(self) -> None:
        run = self.make_run(self.make_plan())
        scheduler = self.make_scheduler()
        scheduler.tick(run_id=run["run_id"])
        scheduler.pause("run-one")
        self.dispatcher.observe_status = "result_ready"
        result = scheduler.tick(run_id="run-one")
        self.assertEqual(result.runs[0].dispatched, 0)
        self.assertEqual(result.runs[0].observed, 1)
        self.assertEqual(len(self.dispatcher.sends), 1)
        task = active_task(self.plans.get(SCOPE, "session-one"))
        statuses = {item["key"]: item["status"] for item in task["items"]}
        self.assertEqual(statuses["A"], "awaiting_acceptance")
        self.assertEqual(statuses["B"], "pending")
        scheduler.resume("run-one")
        resumed = scheduler.tick(run_id="run-one")
        self.assertEqual(resumed.runs[0].dispatched, 1)
        self.assertEqual(len(self.dispatcher.sends), 2)

    def test_conflicting_resources_do_not_dispatch_in_parallel(self) -> None:
        self.dispatcher.resources_by_item = {"A": ["repo:/shared"], "B": ["repo:/shared"]}
        run = self.make_run(self.make_plan(), max_workers=2)
        result = self.make_scheduler().tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].dispatched, 1)
        self.assertEqual([send["item_id"] for send in self.dispatcher.sends], [
            active_task(self.plans.get(SCOPE, "session-one"))["items"][0]["id"],
        ])

    def test_unknown_send_becomes_exception_and_is_not_retried_automatically(self) -> None:
        self.dispatcher.send_status = "unknown"
        run = self.make_run(self.make_plan([("A", [], [])]))
        scheduler = self.make_scheduler()
        first = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(first.runs[0].exceptions, 1)
        self.assertEqual(self.store.list_attempts("run-one")[0]["status"], "unknown")
        second = scheduler.tick(run_id="run-one")
        self.assertEqual(second.runs[0].dispatched, 0)
        self.assertEqual(len(self.dispatcher.sends), 1)
        events = self.store.list_events("run-one")
        self.assertTrue(any(event["event_type"] == "dispatch_exception" for event in events))
        self.assertEqual(self.store.get_run("run-one")["status"], "waiting_user")
        self.assertEqual(
            self.store.get_run("run-one")["wait_code"], "ambiguous_dispatch",
        )
        exception_count = sum(
            event["event_type"] == "dispatch_exception" for event in events
        )
        scheduler.tick(run_id="run-one")
        repeated = self.store.list_events("run-one")
        self.assertEqual(sum(
            event["event_type"] == "dispatch_exception" for event in repeated
        ), exception_count)
        item_id = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]["id"]
        abandoned = scheduler.abandon(
            "run-one", item_id, reason="operator abandoned ambiguous dispatch",
        )
        self.assertEqual(abandoned["status"], "cancelled")
        self.assertEqual(
            self.store.get_run("run-one")["wait_code"], "attempt_abandoned",
        )
        task = active_task(self.plans.get(SCOPE, "session-one"))
        self.assertEqual(task["items"][0]["status"], "pending")
        self.dispatcher.send_status = "sent"
        retried = scheduler.retry(
            "run-one", item_id, reason="operator explicitly resends",
        )
        self.assertEqual(retried["status"], "sent")
        self.assertEqual(len(self.dispatcher.sends), 2)

    def test_item_approval_resumes_waiting_run_and_dispatches(self) -> None:
        ledger = self.plans.reconcile(
            SCOPE,
            "session-one",
            {
                "task_relation": "same",
                "goal": "Approve a bounded high-risk action",
                "stage": "implementation",
                "stage_status": "in_progress",
                "stage_quote": "Implementation complete.",
                "items": [{
                    "key": "rewrite",
                    "title": "执行历史重写",
                    "kind": "work",
                    "stage": "implementation",
                    "scope": "in_scope",
                    "actions": ["rewrite", "push"],
                    "source_quote": ANCHOR["user_request"],
                    "completion_criteria": ["tests passed"],
                }],
            },
            ANCHOR,
            "rev-approval",
            0,
        )
        task = active_task(ledger)
        item = task["items"][0]
        run = self.make_run(task)
        scheduler = self.make_scheduler()

        first = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(first.runs[0].dispatched, 0)
        self.assertEqual(self.store.get_run(run["run_id"])["status"], "waiting_user")
        self.assertEqual(
            self.store.get_run(run["run_id"])["wait_code"], "approval_pending",
        )

        ledger = self.plans.update(
            SCOPE,
            "session-one",
            expected_version=ledger["version"],
            task_id=task["id"],
            action="approve",
            item_id=item["id"],
            reason="用户批准具体历史重写范围",
            risk_acknowledged=True,
        )
        self.assertEqual(
            next(value for value in active_task(ledger)["items"] if value["id"] == item["id"])[
                "approval_status"
            ],
            "approved",
        )

        resumed = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(resumed.runs[0].dispatched, 1)
        self.assertEqual(len(self.dispatcher.sends), 1)
        self.assertEqual(self.store.get_run(run["run_id"])["status"], "running")
        self.assertEqual(self.store.get_run(run["run_id"])["wait_code"], "")

    def test_awaiting_acceptance_stalls_after_three_zero_progress_ticks(self) -> None:
        run = self.make_run(self.make_plan([("A", [], [])]))
        scheduler = self.make_scheduler()
        scheduler.tick(run_id=run["run_id"])
        self.dispatcher.observe_status = "result_ready"
        scheduler.tick(run_id=run["run_id"])
        task = active_task(self.plans.get(SCOPE, "session-one"))
        self.assertEqual(task["items"][0]["status"], "awaiting_acceptance")

        for _ in range(3):
            scheduler.tick(run_id=run["run_id"])

        waited = self.store.get_run(run["run_id"])
        self.assertEqual(waited["status"], "waiting_user")
        self.assertEqual(waited["wait_code"], "awaiting_acceptance")
        self.assertEqual(waited["stall_count"], 3)
        events = self.store.list_events(run["run_id"])
        self.assertEqual(
            sum(event["event_type"] == "run_stalled" for event in events), 1,
        )

        scheduler.tick(run_id=run["run_id"])
        self.assertEqual(
            sum(event["event_type"] == "run_stalled"
                for event in self.store.list_events(run["run_id"])),
            1,
        )

    def test_manual_retry_increments_attempt_and_records_reason(self) -> None:
        self.dispatcher.send_status = "unknown"
        run = self.make_run(self.make_plan([("A", [], [])]))
        scheduler = self.make_scheduler()
        scheduler.tick(run_id=run["run_id"])
        self.dispatcher.send_status = "sent"
        retried = scheduler.retry("run-one", active_task(
            self.plans.get(SCOPE, "session-one")
        )["items"][0]["id"], reason="operator approved retry")
        self.assertEqual(retried["attempt_number"], 2)
        self.assertEqual(retried["reason"], "operator approved retry")
        self.assertEqual(retried["status"], "sent")
        self.assertEqual(retried["result"]["sent_turn_id"], "queue-2")
        self.assertEqual(retried["result"]["client_user_message_id"], "client-2")
        self.assertEqual(len(self.dispatcher.sends), 2)

    def test_unknown_observation_preserves_retry_correlation_metadata(self) -> None:
        self.dispatcher.send_status = "unknown"
        run = self.make_run(self.make_plan([("A", [], [])]))
        scheduler = self.make_scheduler()
        scheduler.tick(run_id=run["run_id"])
        self.dispatcher.send_status = "sent"
        item_id = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]["id"]
        retried = scheduler.retry(run_id="run-one", item_id=item_id, reason="retry")
        self.dispatcher.observe_status = "unknown"
        scheduler.tick(run_id="run-one")
        attempt = self.store.get_dispatch(retried["attempt_id"])
        self.assertEqual(attempt["status"], "unknown")
        self.assertEqual(attempt["result"]["sent_turn_id"], "queue-2")
        self.assertEqual(attempt["result"]["client_user_message_id"], "client-2")

    def test_restart_observes_sent_attempt_without_resending(self) -> None:
        run = self.make_run(self.make_plan([("A", [], [])]))
        self.make_scheduler().tick(run_id=run["run_id"])
        restarted = self.make_scheduler()
        result = restarted.tick(run_id="run-one")
        self.assertEqual(result.runs[0].dispatched, 0)
        self.assertEqual(result.runs[0].observed, 1)
        self.assertEqual(len(self.dispatcher.sends), 1)

    def test_tick_result_surfaces_no_progress_without_waiting_three_ticks(self) -> None:
        run = self.make_run(self.make_plan([("A", [], [])]))
        scheduler = self.make_scheduler()
        first = scheduler.tick(run_id=run["run_id"])
        second = scheduler.tick(run_id=run["run_id"])
        third = scheduler.tick(run_id=run["run_id"])
        self.assertTrue(first.progress)
        self.assertFalse(first.stalled)
        self.assertTrue(second.progress)
        self.assertTrue(third.runs[0].progress is False)
        self.assertTrue(third.runs[0].stalled)
        self.assertFalse(third.progress)
        self.assertTrue(third.stalled)

    def test_sent_attempt_stale_timeout_enters_ambiguous_wait(self) -> None:
        run = self.make_run(self.make_plan([("A", [], [])]))
        self.store.update_run_policy(
            run["run_id"], patch={"attempt_stale_seconds": 60},
            allowed_statuses={"running"},
        )
        scheduler = self.make_scheduler()
        scheduler.tick(run_id=run["run_id"])
        attempt = self.store.list_attempts(run["run_id"])[0]
        old = (datetime.now(timezone.utc) - timedelta(seconds=61)).isoformat()
        with self.continuation.transaction() as connection:
            connection.execute(
                "UPDATE dispatch_attempts SET dispatched_at = ? WHERE attempt_id = ?",
                (old, attempt["attempt_id"]),
            )

        result = scheduler.tick(run_id=run["run_id"])

        self.assertEqual(result.runs[0].exceptions, 1)
        self.assertEqual(
            self.store.get_dispatch(attempt["attempt_id"])["status"], "unknown",
        )
        self.assertEqual(self.store.get_run(run["run_id"])["status"], "waiting_user")
        self.assertEqual(self.store.get_run(run["run_id"])["wait_code"], "ambiguous_dispatch")
        self.assertTrue(any(
            event["event_type"] == "attempt_stale"
            for event in self.store.list_events(run["run_id"])
        ))
        self.assertEqual(self.dispatcher.observations, [])

    def test_unknown_attempt_with_submission_evidence_is_reconciled_without_resending(self) -> None:
        run = self.make_run(self.make_plan([("A", [], [])]))
        task = active_task(self.plans.get(SCOPE, "session-one"))
        item = task["items"][0]
        self.plans.transition(
            SCOPE, "session-one", task_id=task["id"], item_id=item["id"],
            status="in_progress",
        )
        attempt = self.store.claim_dispatch(
            run_id="run-one", item_id=item["id"], idempotency_key="late-correlation",
        )
        worker = self.store.create_worker_session(
            run_id="run-one", item_id=item["id"], source="codex",
            session_id="worker-late", status="running",
        )
        self.store.bind_dispatch_worker(
            attempt["attempt_id"], worker_id=worker["worker_id"],
            source=worker["source"], session_id=worker["session_id"],
        )
        self.store.observe_dispatch(attempt["attempt_id"], "sent", turn_id="queue-one")
        self.store.observe_dispatch(
            attempt["attempt_id"], "unknown",
            result={"request_text": "task envelope", "sent_turn_id": "queue-one"},
        )
        self.dispatcher.observe_status = "unknown"
        result = self.make_scheduler().tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].observed, 1)
        self.assertEqual(self.dispatcher.sends, [])
        self.assertEqual(
            self.store.get_dispatch(attempt["attempt_id"])["status"], "unknown",
        )
        self.assertEqual(self.store.get_run(run["run_id"])["status"], "waiting_user")
        self.dispatcher.observe_status = "result_ready"
        self.dispatcher.completed = True
        late = self.make_scheduler().tick(run_id=run["run_id"])
        self.assertEqual(late.runs[0].observed, 1)
        self.assertEqual(self.dispatcher.sends, [])
        self.assertEqual(
            self.store.get_dispatch(attempt["attempt_id"])["status"], "accepted",
        )
        task = active_task(self.plans.get(SCOPE, "session-one"))
        self.assertEqual(task["items"][0]["status"], "completed")
        self.assertEqual(
            self.store.get_run(run["run_id"])["status"], "waiting_stage_plan",
        )
        self.assertEqual(sum(
            event["event_type"] == "result_accepted"
            for event in self.store.list_events(run["run_id"])
        ), 1)

    def test_unbound_reserved_retry_is_not_preempted_by_background_observation(self) -> None:
        run = self.make_run(self.make_plan([("A", [], [])]))
        reserved = self.store.claim_dispatch(
            run_id="run-one", item_id=active_task(
                self.plans.get(SCOPE, "session-one")
            )["items"][0]["id"], idempotency_key="binding-race",
        )
        result = self.make_scheduler().tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].exceptions, 0)
        self.assertEqual(self.store.get_dispatch(reserved["attempt_id"])["status"], "reserved")
        self.assertEqual(self.dispatcher.observations, [])
        self.assertFalse(any(
            event["event_type"] == "observe_exception"
            for event in self.store.list_events("run-one")
        ))

    def test_bound_reserved_retry_is_not_preempted_before_send_completes(self) -> None:
        run = self.make_run(self.make_plan([("A", [], [])]))
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        reserved = self.store.claim_dispatch(
            run_id="run-one", item_id=item["id"], idempotency_key="send-race",
        )
        worker = self.store.create_worker_session(
            run_id="run-one", item_id=item["id"], source="codex",
            session_id="worker-send-race", status="running",
        )
        self.store.bind_dispatch_worker(
            reserved["attempt_id"], worker_id=worker["worker_id"],
            source=worker["source"], session_id=worker["session_id"],
        )
        result = self.make_scheduler().tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].exceptions, 0)
        self.assertEqual(
            self.store.get_dispatch(reserved["attempt_id"])["status"], "reserved",
        )
        self.assertEqual(self.dispatcher.observations, [])

    def test_cancelled_or_superseded_dependency_does_not_unlock_downstream(self) -> None:
        task = self.make_plan([("A", [], []), ("B", ["A"], [])])
        item_a = next(item for item in task["items"] if item["key"] == "A")
        ledger = self.plans.update(
            SCOPE, "session-one", expected_version=self.plans.get(
                SCOPE, "session-one"
            )["version"], task_id=task["id"], action="cancel", item_id=item_a["id"],
            reason="not needed",
        )
        run = self.store.create_run(
            run_id="run-one", plan_id="plan-one", task_id=active_task(ledger)["id"],
            scope=SCOPE, session_id="session-one", max_workers=1,
        )
        self.store.update_run_status("run-one", "created", "running")
        result = self.make_scheduler().tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].dispatched, 0)
        self.assertEqual(self.dispatcher.sends, [])

    def test_conditional_follow_up_never_dispatches_after_successful_verification(self) -> None:
        proposal = {
            "task_relation": "same", "goal": "Verify then optionally fix",
            "goal_basis": "explicit", "stage": "verification",
            "stage_quote": "Verification passed.",
            "items": [
                {
                    "key": "verify", "title": "Verify", "kind": "verification",
                    "stage": "verification", "scope": "in_scope", "priority": 1,
                    "actions": ["read"], "source_quote": "Implement A and B.",
                },
                {
                    "key": "fix", "title": "Fix only if broken", "kind": "work",
                    "stage": "implementation", "scope": "in_scope", "priority": 2,
                    "actions": ["read"], "source_quote": "Implement A and B.",
                    "activation_condition": "on_dependency_failure",
                    "activation_item_id": "verify", "requires_approval": True,
                },
            ],
        }
        ledger = self.plans.reconcile(
            SCOPE, "session-one", proposal, ANCHOR, "rev-gated", 0,
        )
        task = active_task(ledger)
        verify = next(item for item in task["items"] if item["key"] == "verify")
        fix = next(item for item in task["items"] if item["key"] == "fix")
        ledger = self.plans.update(
            SCOPE, "session-one", expected_version=ledger["version"], task_id=task["id"],
            action="complete", item_id=verify["id"], evidence="Verification passed",
        )
        skipped = next(item for item in active_task(ledger)["items"] if item["id"] == fix["id"])
        self.assertEqual(skipped["status"], "skipped")
        self.assertIn("未发现需要修复的问题", skipped["skip_reason"])
        run = self.store.create_run(
            run_id="run-one", plan_id="plan-one", task_id=task["id"], scope=SCOPE,
            session_id="session-one", max_workers=1,
        )
        self.store.update_run_status("run-one", "created", "running")
        result = self.make_scheduler().tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].dispatched, 0)
        self.assertEqual(self.dispatcher.sends, [])
        self.assertEqual(result.runs[0].status, "completed")


if __name__ == "__main__":
    unittest.main()
