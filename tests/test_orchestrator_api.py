"""Isolated HTTP and background-service acceptance for orchestrator runs."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

import test_standalone_api as standalone

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import server
from continuation_plan import PlanManager, active_task
from continuation_store import ContinuationStore
from orchestrator_scheduler import RunTickResult, TickResult
from orchestrator_service import OrchestratorService
from orchestrator_store import OrchestratorStore


SCOPE = ("codex", "synthetic-api")
ANCHOR = {
    "turn_id": "turn-one",
    "user_request": "Collect the API evidence and report tests passed.",
    "final_result": "No work has started.",
}


class OrchestratorApiTests(unittest.TestCase):
    setUpClass = classmethod(standalone.StandaloneApiTests.setUpClass.__func__)
    tearDownClass = classmethod(standalone.StandaloneApiTests.tearDownClass.__func__)
    request = standalone.StandaloneApiTests.request

    def setUp(self) -> None:
        standalone.StandaloneApiTests.setUp(self)
        self.bridge.source = "codex"
        self.bridge.turn_scope.return_value = SCOPE
        self.bridge.capabilities.return_value.update({
            "context_mode": "metadata",
            "turn_continuation": {"analysis": True},
            "session_creation": {"supported": True, "model_discovery": True},
            "read_only_execution": True,
        })
        self.bridge.create_session.return_value = {
            "session_id": "worker-api", "model_id": "fixture-model",
        }
        self.request_text = ""
        self.item_id = ""
        self.result_text = ""

        def send(request):
            self.request_text = request["message"]
            envelope = json.loads(self.request_text)
            self.item_id = envelope["item_id"]
            self.result_text = json.dumps({
                "run_id": envelope["run_id"], "item_id": self.item_id,
                "status": "completed",
                "completion_criteria": [{
                    "criterion_id": "C1", "passed": True, "evidence": "Tests passed.",
                }],
            })
            return {"accepted": True, "queue_id": "queue-api"}

        def read_turns(_session_id):
            if not self.request_text:
                return {
                    "status": "insufficient_context", "revision": "", "anchor": None,
                    "history": [], "turns": [],
                }
            return {
                "status": "ready", "revision": "rev-result",
                "anchor": {
                    "turn_id": "turn-result", "user_request": self.request_text,
                    "final_result": self.result_text,
                    "evidence": [],
                },
                "history": [],
                "turns": [{
                    "turn_id": "turn-result", "user_requests": [self.request_text],
                }],
                "latest_turn_id": "turn-result",
            }

        self.bridge.send_read_only = Mock(side_effect=send)
        self.bridge.read_turns.side_effect = read_turns

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "private" / "continuation.sqlite3"
        self.continuation = ContinuationStore(self.db)
        self.addCleanup(self.continuation.close)
        self.plans = PlanManager(self.continuation)
        self.store = OrchestratorStore(self.continuation)
        self.service = OrchestratorService(
            self.store, self.plans, lambda _source: self.bridge,
            worktree_root=Path(directory.name) / "worktrees", poll_interval=0.05,
        )
        self.addCleanup(self.service.stop_background)
        self.enterContext(patch.object(server, "ORCHESTRATOR_SERVICE", self.service))

    def make_plan(self, *, actions: list[str] | None = None) -> dict:
        proposal = {
            "task_relation": "same",
            "goal": "Collect the API evidence and report tests passed.",
            "goal_basis": "explicit", "stage": "verification",
            "stage_status": "in_progress",
            "items": [{
                "key": "collect", "title": "Collect API evidence", "kind": "verification",
                "stage": "verification", "scope": "in_scope", "priority": 1,
                "actions": actions or ["read"], "write_paths": [],
                "completion_criteria": ["tests passed"],
                "source_quote": "Collect the API evidence and report tests passed.",
            }],
        }
        ledger = self.plans.reconcile(
            SCOPE, "session-one", proposal, ANCHOR, "rev-one", 0, user_id="local",
        )
        return active_task(ledger)

    def create_run(self, *, actions: list[str] | None = None) -> tuple[dict, dict]:
        task = self.make_plan(actions=actions)
        status, created = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one", "task_id": task["id"],
            "max_workers": 1, "policy": {"allowed_write_paths": []},
        })
        self.assertEqual(status, 200, created)
        return created["run"], task

    def test_create_start_observe_and_get_run(self) -> None:
        task = self.make_plan()
        status, created = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one", "task_id": task["id"],
            "max_workers": 1, "policy": {"allowed_write_paths": []},
        })
        self.assertEqual(status, 200, created)
        run_id = created["run"]["run_id"]
        status, detail = self.request("GET", f"/api/orchestrator/runs/{run_id}")
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["run"]["status"], "created")
        self.assertEqual(detail["task"]["id"], task["id"])
        self.assertEqual(self.request("POST", f"/api/orchestrator/runs/{run_id}/start", {})[0], 200)
        self.service.tick_once(run_id)
        self.service.tick_once(run_id)
        status, detail = self.request("GET", f"/api/orchestrator/runs/{run_id}")
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["run"]["status"], "completed")
        self.assertEqual(detail["attempts"][0]["status"], "accepted")
        self.assertEqual(detail["worktrees"], [])
        self.assertTrue(any(
            event["event_type"] == "dispatch_sent" for event in detail["events"]
        ))
        self.assertEqual(len(self.bridge.send_read_only.call_args_list), 1)

    def test_run_policy_route_updates_l1_auto_acceptance(self) -> None:
        run, _ = self.create_run()
        run_id = run["run_id"]
        status, updated = self.request(
            "POST", f"/api/orchestrator/runs/{run_id}/policy",
            {"auto_accept_l1": True},
        )
        self.assertEqual(status, 200, updated)
        self.assertTrue(updated["run"]["policy"]["auto_accept_l1"])
        status, detail = self.request("GET", f"/api/orchestrator/runs/{run_id}")
        self.assertEqual(status, 200, detail)
        self.assertTrue(detail["run"]["policy"]["auto_accept_l1"])
        self.assertTrue(any(
            event["event_type"] == "run_policy_updated"
            and event["payload"]["auto_accept_l1"] is True
            for event in detail["events"]
        ))
        status, invalid = self.request(
            "POST", f"/api/orchestrator/runs/{run_id}/policy",
            {"auto_accept_l1": "yes"},
        )
        self.assertEqual(status, 400)
        self.assertIn("boolean", invalid["error"])

    def test_recover_route_pauses_failed_run_and_keeps_audit_event(self) -> None:
        run, _ = self.create_run()
        run_id = run["run_id"]
        self.store.update_run_status(run_id, "created", "running")
        self.store.update_run_status(run_id, "running", "failed", last_error="recoverable race")
        status, recovered = self.request(
            "POST", f"/api/orchestrator/runs/{run_id}/recover",
            {"reason": "operator approved recovery"},
        )
        self.assertEqual(status, 200, recovered)
        self.assertEqual(recovered["run"]["status"], "paused")
        self.assertEqual(recovered["run"]["last_error"], "")
        status, detail = self.request("GET", f"/api/orchestrator/runs/{run_id}")
        self.assertEqual(status, 200, detail)
        self.assertTrue(any(
            event["event_type"] == "run_recovered"
            and event["payload"]["reason"] == "operator approved recovery"
            for event in detail["events"]
        ))

    def test_pause_observes_active_work_without_dispatching_second_item(self) -> None:
        proposal = {
            "task_relation": "same", "goal": "Collect A and B.",
            "goal_basis": "explicit", "stage": "verification",
            "stage_status": "in_progress",
            "items": [
                {
                    "key": key, "title": key, "kind": "verification",
                    "stage": "verification", "scope": "in_scope", "priority": 1,
                    "actions": ["read"], "completion_criteria": ["tests passed"],
                    "source_quote": "Collect the API evidence and report tests passed.",
                }
                for key in ("A", "B")
            ],
        }
        ledger = self.plans.reconcile(
            SCOPE, "session-one", proposal,
            {**ANCHOR, "user_request": "Collect the API evidence and report tests passed. A B"},
            "rev-two", 0, user_id="local",
        )
        task = active_task(ledger)
        _, created = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one", "task_id": task["id"],
            "max_workers": 1, "policy": {"allowed_write_paths": []},
        })
        run_id = created["run"]["run_id"]
        self.request("POST", f"/api/orchestrator/runs/{run_id}/start", {})
        self.service.tick_once(run_id)
        self.assertEqual(len(self.bridge.send_read_only.call_args_list), 1)
        self.request("POST", f"/api/orchestrator/runs/{run_id}/pause", {})
        self.service.tick_once(run_id)
        self.assertEqual(len(self.bridge.send_read_only.call_args_list), 1)
        self.request("POST", f"/api/orchestrator/runs/{run_id}/resume", {})
        self.service.tick_once(run_id)
        self.assertEqual(len(self.bridge.send_read_only.call_args_list), 2)

    def test_l2_approval_boundary_and_retry_route(self) -> None:
        run, task = self.create_run(actions=["publish"])
        run_id = run["run_id"]
        item_id = task["items"][0]["id"]
        self.request("POST", f"/api/orchestrator/runs/{run_id}/start", {})
        self.service.tick_once(run_id)
        self.bridge.send.assert_not_called()
        self.bridge.send_read_only.assert_not_called()
        status, detail = self.request("GET", f"/api/orchestrator/runs/{run_id}")
        self.assertEqual(status, 200, detail)
        self.assertTrue(any(event["event_type"] == "approval_required" for event in detail["events"]))
        status, approval = self.request(
            "POST", f"/api/orchestrator/items/{item_id}/approve", {"run_id": run_id},
        )
        self.assertEqual(status, 409)
        self.assertEqual(approval["error_code"], "approval_not_available")
        status, retry = self.request(
            "POST", f"/api/orchestrator/items/{item_id}/retry",
            {"run_id": run_id, "reason": "operator retry"},
        )
        self.assertEqual(status, 409)

    def test_conditional_item_approval_unlocks_only_after_failed_verification(self) -> None:
        proposal = {
            "task_relation": "same", "goal": "Verify then optionally fix",
            "goal_basis": "explicit", "stage": "verification",
            "items": [
                {
                    "key": "verify", "title": "Verify", "kind": "verification",
                    "stage": "verification", "scope": "in_scope", "priority": 1,
                    "actions": ["read"], "source_quote": ANCHOR["user_request"],
                    "status": "blocked", "blocker": "Verification found a problem",
                    "blocker_evidence_quote": ANCHOR["user_request"],
                },
                {
                    "key": "fix", "title": "Fix if broken", "kind": "work",
                    "stage": "implementation", "scope": "in_scope", "priority": 2,
                    "actions": ["read"], "source_quote": ANCHOR["user_request"],
                    "activation_condition": "on_dependency_failure",
                    "activation_item_id": "verify", "requires_approval": True,
                },
            ],
        }
        ledger = self.plans.reconcile(
            SCOPE, "session-one", proposal, ANCHOR, "rev-gate", 0, user_id="local",
        )
        task = active_task(ledger)
        fix = next(item for item in task["items"] if item["key"] == "fix")
        self.assertEqual(fix["status"], "blocked")
        status, created = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one", "task_id": task["id"],
            "max_workers": 1, "policy": {"allowed_write_paths": []},
        })
        self.assertEqual(status, 200, created)
        status, approved = self.request(
            "POST", f"/api/orchestrator/items/{fix['id']}/approve",
            {"run_id": created["run"]["run_id"], "reason": "User approved repair"},
        )
        self.assertEqual(status, 200, approved)
        updated = next(
            item for item in active_task(approved["plan"])["items"] if item["id"] == fix["id"]
        )
        self.assertEqual(updated["approval_status"], "approved")
        self.assertEqual(updated["status"], "pending")

    def test_worktree_list_and_delete_routes_are_local_and_explicit(self) -> None:
        status, listed = self.request("GET", "/api/orchestrator/worktrees")
        self.assertEqual(status, 200)
        self.assertEqual(listed["worktrees"], [])
        status, deleted = self.request("DELETE", "/api/orchestrator/worktrees/missing")
        self.assertEqual(status, 404)


class OrchestratorBackgroundServiceTests(unittest.TestCase):
    def test_background_thread_wakes_ticks_and_stops(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        continuation = ContinuationStore(Path(directory.name) / "state.sqlite3")
        self.addCleanup(continuation.close)
        store = OrchestratorStore(continuation)
        plans = PlanManager(continuation)
        ledger = plans.reconcile(
            SCOPE, "session-one",
            {
                "task_relation": "same", "goal": "Run background",
                "goal_basis": "explicit", "stage": "verification",
                "items": [{
                    "key": "A", "title": "A", "kind": "verification",
                    "stage": "verification", "scope": "in_scope",
                    "actions": ["read"], "source_quote": "Collect the API evidence",
                }],
            },
            {**ANCHOR, "user_request": "Collect the API evidence"},
            "rev-bg", 0,
        )
        task = active_task(ledger)
        ticked = Event()
        scheduler = Mock()
        scheduler.tick.side_effect = lambda run_id=None: (
            ticked.set() or TickResult([RunTickResult(run_id, "running")])
        )
        service = OrchestratorService(
            store, plans, lambda _source: Mock(turn_scope=lambda: SCOPE),
            worktree_root=Path(directory.name) / "worktrees", poll_interval=0.05,
            scheduler_factory=lambda _run: scheduler,
        )
        self.addCleanup(service.stop_background)
        run = store.create_run(
            run_id="run-bg", plan_id=task["id"], task_id=task["id"], scope=SCOPE,
            session_id="session-one", status="running",
        )
        service.start_background()
        self.assertTrue(service.background_running)
        ticked.wait(1)
        service.stop_background()
        self.assertFalse(service.background_running)
        self.assertTrue(scheduler.tick.called)
        self.assertEqual(store.get_run(run["run_id"])["status"], "running")


if __name__ == "__main__":
    unittest.main()
