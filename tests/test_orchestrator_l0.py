"""L0 read-only auto-execution against a synthetic bridge."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from bridges.contracts import (
    BridgeCapabilities,
    BridgeHealth,
    BridgeSendRequest,
    ContextPacket,
    SendResult,
    SessionBridge,
    SessionRecord,
    TurnSnapshot,
    empty_context_packet,
    empty_turn_snapshot,
    fixed_model_selection,
)
from continuation_plan import PlanManager, active_task
from continuation_store import ContinuationStore
from orchestrator_l0 import L0Dispatcher
from orchestrator_scheduler import OrchestratorScheduler
from orchestrator_store import OrchestratorStore, StateConflict


SCOPE = ("codex", "/private/repo")
ANCHOR = {
    "turn_id": "turn-one",
    "user_request": "Verification passed. Collect evidence and report the result.",
    "final_result": "No evidence has been collected yet.",
}


class SyntheticL0Bridge(SessionBridge):
    source = "codex"
    adapter = "synthetic-l0"

    def __init__(self, *, can_create: bool = True) -> None:
        super().__init__({})
        self.can_create = can_create
        self.send_calls: list[BridgeSendRequest] = []
        self.created_calls: list[dict] = []
        self.request_text = ""
        self.item_id = ""
        self.run_id = ""
        self.final_result = ""
        self.envelope: dict = {}
        self.resume_warning = ""
        self.worker_execution = True
        self.native_turn_id = ""

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": True,
            "read_context": True,
            "send": True,
            "send_modes": ["queue"],
            "context_mode": "metadata",
            "model_selection": fixed_model_selection("session-default", "Default"),
            "session_creation": {"supported": self.can_create, "model_discovery": True},
            "turn_continuation": {"analysis": True},
            "worker_execution": self.worker_execution,
        }

    def health(self) -> BridgeHealth:
        return {"available": True, "status": "ready", "message": ""}

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        return []

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        return empty_context_packet(self.source, "not used")

    def create_session(self, model_id: str = "", cwd: str = "", title: str = "") -> dict:
        if not self.can_create:
            raise RuntimeError("session creation unsupported")
        session_id = f"worker-{len(self.created_calls) + 1}"
        self.created_calls.append({
            "model_id": model_id,
            "cwd": cwd,
            "title": title,
            "session_id": session_id,
        })
        return {"session_id": session_id, "model_id": model_id or "session-default"}

    def send(self, request: BridgeSendRequest) -> SendResult:
        raise AssertionError("L0 must not use ordinary unrestricted send")

    def send_worker(self, request: BridgeSendRequest) -> SendResult:
        self.send_calls.append(request)
        self.request_text = request["message"]
        self.envelope = json.loads(request["message"])
        self.item_id = self.envelope["item_id"]
        self.run_id = self.envelope["run_id"]
        return {
            "accepted": True,
            "mode": "queue",
            "queue_id": "queue-one",
            "turn_id": self.native_turn_id,
            "resume_warning": self.resume_warning,
        }

    def read_turns(self, session_id: str) -> TurnSnapshot:
        if not self.request_text:
            return empty_turn_snapshot()
        snapshot = empty_turn_snapshot()
        snapshot.update({
            "status": "ready",
            "revision": "rev-one",
            "anchor": {
                "turn_id": "turn-result",
                "user_request": self.request_text,
                "final_result": self.final_result,
                "evidence": [],
            },
            "history": [],
            "turns": [{
                "turn_id": "turn-result", "user_requests": [self.request_text],
            }],
            "latest_turn_id": "turn-result",
        })
        return snapshot


class L0DispatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.directory) / "private" / "continuation.sqlite3"
        self.continuation = ContinuationStore(self.path)
        self.addCleanup(self.continuation.close)
        self.store = OrchestratorStore(self.continuation)
        self.plans = PlanManager(self.continuation)
        self.bridge = SyntheticL0Bridge()

    def make_run(
        self, *, criteria: list[str] | None = None, policy: dict | None = None,
    ) -> tuple[dict, dict]:
        proposal = {
            "task_relation": "same", "goal": "Collect evidence and report the result.",
            "goal_basis": "explicit", "stage": "verification",
            "stage_quote": "Verification passed.",
            "stage_status": "in_progress",
            "items": [{
                "key": "collect", "title": "Collect evidence", "kind": "verification",
                "stage": "verification", "scope": "in_scope", "priority": 1,
                "actions": ["read"], "write_paths": [],
                "completion_criteria": criteria or ["tests passed"],
                "source_quote": "Collect evidence and report the result.",
            }],
        }
        ledger = self.plans.reconcile(
            SCOPE, "session-one", proposal, ANCHOR, "rev-one", 0,
        )
        task = active_task(ledger)
        run = self.store.create_run(
            run_id="run-l0", plan_id="plan-l0", task_id=task["id"],
            scope=SCOPE, session_id="session-one", max_workers=1,
            policy=policy or {"allowed_write_paths": [], "auto_accept_l1": False},
        )
        self.store.update_run_status("run-l0", "created", "running")
        return run, task

    def scheduler(self) -> tuple[OrchestratorScheduler, L0Dispatcher]:
        dispatcher = L0Dispatcher(self.bridge)
        return OrchestratorScheduler(
            self.store, self.plans, dispatcher=dispatcher, policy=dispatcher,
        ), dispatcher

    def test_l0_creates_isolated_worker_observes_result_and_completes(self) -> None:
        run, _ = self.make_run()
        scheduler, _ = self.scheduler()
        first = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(first.runs[0].dispatched, 1)
        self.assertEqual(len(self.bridge.send_calls), 1)
        self.assertEqual(self.bridge.send_calls[0]["model_id"], "")
        self.assertTrue(self.bridge.send_calls[0]["resume"])
        self.assertEqual(self.bridge.send_calls[0]["session_id"], "worker-1")
        self.assertEqual(self.bridge.envelope["target"]["session_id"], "worker-1")
        self.assertEqual(self.bridge.created_calls[0]["title"], "Sidecar L0 · Collect evidence")
        self.assertEqual(self.bridge.envelope["target"]["source"], "codex")
        self.assertEqual(self.store.list_worktrees(), [])
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.bridge.final_result = json.dumps({
            "run_id": "run-l0", "item_id": self.bridge.item_id, "status": "completed",
            "completion_criteria": [{
                "criterion_id": "C1", "passed": True, "evidence": "Tests passed.",
            }],
        })
        second = scheduler.tick(run_id="run-l0")
        self.assertEqual(second.runs[0].observed, 1)
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertEqual(item["status"], "completed")
        attempt = self.store.list_attempts("run-l0")[0]
        self.assertEqual(attempt["status"], "accepted")
        self.assertTrue(second.runs[0].completed)
        self.assertEqual(self.store.get_run("run-l0")["status"], "completed")
        self.assertEqual(len(self.bridge.send_calls), 1)

    def test_native_turn_id_is_persisted_for_observation(self) -> None:
        self.bridge.native_turn_id = "native-turn-one"
        run, _ = self.make_run()
        scheduler, _ = self.scheduler()
        scheduler.tick(run_id=run["run_id"])
        attempt = self.store.list_attempts("run-l0")[0]
        self.assertEqual(attempt["turn_id"], "native-turn-one")
        self.assertEqual(attempt["result"]["sent_turn_id"], "native-turn-one")

    def test_l0_full_access_does_not_apply_to_parent_session(self) -> None:
        run, _ = self.make_run(policy={
            "allowed_write_paths": [], "auto_accept_l1": False,
            "use_parent_session": True,
        })
        scheduler, _ = self.scheduler()
        scheduler.tick(run_id=run["run_id"])
        self.assertEqual(self.bridge.send_calls[0]["session_id"], "worker-1")
        self.assertEqual(len(self.bridge.created_calls), 1)

    def test_duplicate_tick_does_not_dispatch_twice(self) -> None:
        run, _ = self.make_run()
        scheduler, _ = self.scheduler()
        scheduler.tick(run_id=run["run_id"])
        scheduler.tick(run_id="run-l0")
        self.assertEqual(len(self.bridge.send_calls), 1)

    def test_resume_warning_does_not_fail_an_accepted_l0_dispatch(self) -> None:
        warning = "Warning: message was queued, but could not resume thread"
        self.bridge.resume_warning = warning
        run, _ = self.make_run()
        scheduler, _ = self.scheduler()
        result = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].dispatched, 1)
        attempt = self.store.list_attempts("run-l0")[0]
        self.assertEqual(attempt["status"], "sent")
        self.assertEqual(attempt["result"]["resume_warning"], warning)
        sent_event = next(
            event for event in self.store.list_events("run-l0")
            if event["event_type"] == "dispatch_sent"
        )
        self.assertEqual(sent_event["payload"]["resume_warning"], warning)

    def test_missing_session_creation_capability_blocks_dispatch(self) -> None:
        self.bridge.can_create = False
        run, _ = self.make_run(policy={
            "allowed_write_paths": [], "auto_accept_l1": False,
            "use_parent_session": False,
        })
        scheduler, _ = self.scheduler()
        result = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].dispatched, 0)
        self.assertEqual(result.runs[0].exceptions, 1)
        self.assertEqual(self.bridge.send_calls, [])
        attempt = self.store.list_attempts("run-l0")[0]
        self.assertIn(attempt["status"], {"failed", "exception"})

    def test_missing_full_access_capability_blocks_without_attempt(self) -> None:
        self.bridge.worker_execution = False
        run, _ = self.make_run()
        scheduler, _ = self.scheduler()
        result = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].dispatched, 0)
        self.assertEqual(result.runs[0].blocked, 1)
        self.assertEqual(self.bridge.created_calls, [])
        self.assertEqual(self.bridge.send_calls, [])
        self.assertEqual(self.store.list_attempts("run-l0"), [])
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("Worker 执行权限", item["blocker"])
        self.assertTrue(any(
            event["event_type"] == "dispatch_unavailable"
            for event in self.store.list_events("run-l0")
        ))

    def test_full_access_support_is_rechecked_before_send(self) -> None:
        run, task = self.make_run()
        _, dispatcher = self.scheduler()
        item = task["items"][0]
        worker = dispatcher.prepare(run, task, item)
        self.bridge.worker_execution = False
        with self.assertRaisesRegex(RuntimeError, r"执行权限|Worker execution"):
            dispatcher.send(run, task, item, worker, {})
        self.assertEqual(self.bridge.send_calls, [])

    def test_manual_retry_without_full_access_capability_creates_no_attempt(self) -> None:
        run, task = self.make_run()
        scheduler, _ = self.scheduler()
        scheduler.tick(run_id=run["run_id"])
        attempt = self.store.list_attempts("run-l0")[0]
        self.store.observe_dispatch(
            attempt["attempt_id"], "unknown", reason="simulated lost turn",
        )
        self.bridge.worker_execution = False

        with self.assertRaisesRegex(StateConflict, "Worker 执行权限"):
            scheduler.retry(
                run["run_id"], task["items"][0]["id"], reason="retry unavailable capability",
            )

        self.assertEqual(len(self.store.list_attempts("run-l0")), 1)
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertEqual(item["status"], "blocked")
        self.assertIn("Worker 执行权限", item["blocker"])

    def test_restored_full_access_capability_requires_explicit_resume(self) -> None:
        self.bridge.worker_execution = False
        run, task = self.make_run()
        scheduler, _ = self.scheduler()
        scheduler.tick(run_id=run["run_id"])
        self.bridge.worker_execution = True
        ledger = self.plans.get(SCOPE, "session-one")
        item = active_task(ledger)["items"][0]
        self.plans.update(
            SCOPE, "session-one", expected_version=ledger["version"],
            task_id=task["id"], action="resume", item_id=item["id"],
            reason="capability restored",
        )
        scheduler.tick(run_id=run["run_id"])
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertEqual(item["status"], "in_progress")
        self.bridge.final_result = json.dumps({
            "run_id": run["run_id"], "item_id": item["id"], "status": "completed",
            "completion_criteria": [{
                "criterion_id": "C1", "passed": True, "evidence": "tests passed",
            }],
        })
        scheduler.tick(run_id=run["run_id"])
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertEqual(item["status"], "completed")
        self.assertEqual(len(self.bridge.send_calls), 1)

    def test_manual_retry_resumes_stale_capability_blocker(self) -> None:
        self.bridge.worker_execution = False
        run, task = self.make_run()
        scheduler, _ = self.scheduler()
        scheduler.tick(run_id=run["run_id"])
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertEqual(item["status"], "blocked")

        prior = self.store.claim_dispatch(
            run_id=run["run_id"], item_id=item["id"],
            idempotency_key="prior-capability-failure",
        )
        self.store.observe_dispatch(
            prior["attempt_id"], "failed", reason="read-only capability missing",
        )
        self.bridge.worker_execution = True
        self.bridge.native_turn_id = "native-retry-turn"

        retried = scheduler.retry(
            run["run_id"], item["id"], reason="capability restored",
        )

        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertEqual(item["status"], "in_progress")
        self.assertEqual(item["blocker"], "")
        self.assertEqual(retried["status"], "sent")
        self.assertEqual(retried["turn_id"], "native-retry-turn")
        self.assertEqual(len(self.bridge.send_calls), 1)

    def test_capability_without_implementation_never_falls_back_to_ordinary_send(self) -> None:
        run, task = self.make_run()
        _, dispatcher = self.scheduler()
        item = task["items"][0]
        worker = dispatcher.prepare(run, task, item)
        with patch.object(self.bridge, "send_worker", side_effect=lambda request:
                          SessionBridge.send_worker(self.bridge, request)):
            with self.assertRaisesRegex(RuntimeError, r"执行权限|Worker execution"):
                dispatcher.send(run, task, item, worker, {})
        self.assertEqual(self.bridge.send_calls, [])

    def test_unrelated_turn_is_not_accepted_as_l0_evidence(self) -> None:
        run, _ = self.make_run()
        scheduler, _ = self.scheduler()
        scheduler.tick(run_id=run["run_id"])
        self.bridge.final_result = "An unrelated response without the item identifier."
        scheduler.tick(run_id="run-l0")
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertNotEqual(item["status"], "completed")
        attempt = self.store.list_attempts("run-l0")[0]
        self.assertIn(attempt["status"], {"unknown", "exception", "failed"})

    def test_missing_completion_criterion_is_not_auto_accepted(self) -> None:
        run, _ = self.make_run(criteria=["tests passed", "source cited"])
        scheduler, _ = self.scheduler()
        scheduler.tick(run_id=run["run_id"])
        self.bridge.final_result = f"{self.bridge.item_id} complete. Tests passed."
        scheduler.tick(run_id="run-l0")
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertNotEqual(item["status"], "completed")

    def test_structured_completion_report_is_auto_accepted(self) -> None:
        run, _ = self.make_run(criteria=["tests passed"])
        scheduler, _ = self.scheduler()
        scheduler.tick(run_id=run["run_id"])
        self.bridge.final_result = json.dumps({
            "run_id": "run-l0",
            "item_id": self.bridge.item_id,
            "status": "completed",
            "summary": "L0 verification completed",
            "completion_criteria": [{
                "criterion_id": "C1",
                "passed": True,
                "evidence": "tests passed",
            }],
        })
        scheduler.tick(run_id="run-l0")
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertEqual(item["status"], "completed")
        attempt = self.store.list_attempts("run-l0")[0]
        self.assertEqual(attempt["status"], "accepted")


if __name__ == "__main__":
    unittest.main()
