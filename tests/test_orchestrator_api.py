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
from stage_planning import canonical_context_digest


SCOPE = ("codex", "synthetic-api")
ANCHOR = {
    "turn_id": "turn-one",
    "user_request": "Verification passed. Collect the API evidence and report tests passed.",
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
            "worker_execution": True,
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

        self.bridge.send_worker = Mock(side_effect=send)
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
            "stage_quote": "Verification passed.",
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
        self.assertEqual(len(self.bridge.send_worker.call_args_list), 1)

    def test_skip_empty_running_stage_then_review_fallback_commands(self) -> None:
        ledger = self.plans.reconcile(
            SCOPE, "session-one", {
                "task_relation": "same", "goal": ANCHOR["user_request"],
                "goal_basis": "explicit", "stage": "analysis",
                "items": [{
                    "key": "edit", "title": "Edit a file", "stage": "design",
                    "scope": "in_scope", "source_quote": ANCHOR["user_request"],
                    "actions": ["edit"], "write_paths": ["example.py"],
                    "completion_criteria": ["file updated"],
                }],
            },
            ANCHOR, "rev-one", 0, user_id="local",
        )
        status, created = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one",
            "policy": {
                "verification_by_stage": True, "allowed_write_paths": ["example.py"],
                "repo_root": str(self.db.parent),
            },
        })
        self.assertEqual(status, 200, created)
        endpoint = f"/api/orchestrator/runs/{created['run']['run_id']}"
        run_id = created["run"]["run_id"]
        self.assertEqual(self.request("POST", endpoint + "/start", {})[0], 200)
        self.service.tick_once(run_id)
        self.assertEqual(self.store.get_run(run_id)["wait_code"], "no_items")
        status, skipped = self.request("POST", endpoint + "/skip-stage", {
            "version": ledger["version"], "reason": "Already analyzed",
        })
        self.assertEqual(status, 200, skipped)
        self.assertEqual(skipped["run"]["status"], "paused")
        self.assertEqual(active_task(skipped["plan"])["stage"], "design")
        self.assertEqual(skipped["plan"]["graph"]["lanes"][0]["state"], "skipped")
        self.assertEqual(self.request("POST", endpoint + "/resume", {})[0], 200)
        self.service.tick_once(run_id)
        status, detail = self.request("GET", endpoint)
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["run"]["wait_code"], "verification_approval")
        self.assertEqual(detail["attempts"], [])
        pending = detail["pending_verification_commands"]
        self.assertTrue(pending and pending[0][:2] == ["git", "diff"])
        self.assertEqual(self.request("POST", endpoint + "/policy", {
            "approve_verification_commands": [["git", "push"]],
        })[0], 409)
        status, approved = self.request("POST", endpoint + "/policy", {
            "approve_verification_commands": pending,
        })
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved["run"]["policy"]["verification_allowlist"], pending)
        self.assertEqual(approved["run"]["status"], "running")
        self.assertEqual(self.store.list_attempts(run_id), [])

    def test_legacy_verification_wait_switches_to_worker_verification(self) -> None:
        run, _ = self.create_run()
        run_id = run["run_id"]
        endpoint = f"/api/orchestrator/runs/{run_id}/resume"
        self.store.update_run_status(
            run_id, "created", "waiting_user",
            wait_code="verification_approval", last_error="Review old commands",
            policy_patch={"verification_mode": "sidecar", "verification_by_stage": True},
        )
        self.assertEqual(self.request("POST", endpoint, {})[0], 409)
        status, resumed = self.request("POST", endpoint, {"worker_verification": True})
        self.assertEqual(status, 200, resumed)
        self.assertEqual(resumed["run"]["policy"]["verification_mode"], "worker")
        self.assertEqual(resumed["run"]["wait_code"], "")
        self.assertEqual(resumed["run"]["last_error"], "")

    def test_stage_plan_approval_route_resumes_only_after_explicit_approval(self) -> None:
        ledger = self.plans.reconcile(
            SCOPE, "session-one", {
                "task_relation": "same", "goal": "先分析，再设计。",
                "goal_basis": "explicit", "stage": "analysis",
                "items": [{
                    "key": "analysis", "title": "完成分析", "stage": "analysis",
                    "scope": "in_scope", "source_quote": ANCHOR["user_request"],
                    "completion_criteria": ["记录分析证据"],
                }],
            }, ANCHOR, "rev-stage-api", 0, user_id="local",
        )
        task = active_task(ledger)
        item = task["items"][0]
        ledger = self.plans.update(
            SCOPE, "session-one", expected_version=ledger["version"],
            task_id=task["id"], action="complete", item_id=item["id"],
            evidence="分析证据已记录。", user_id="local",
        )
        task = active_task(ledger)
        status, created = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one", "task_id": task["id"],
            "max_workers": 1, "policy": {
                "allowed_write_paths": ["design.md"],
                "repo_root": str(self.db.parent),
                "verification_by_stage": True,
                "stage_planning": {"enabled": True, "timeout_seconds": 10},
            },
        })
        self.assertEqual(status, 200, created)
        run_id = created["run"]["run_id"]
        self.service.stage_planner = lambda _run, _task, _gate: {
            "task_relation": "same", "stage": "design",
            "snapshot_revision": canonical_context_digest(_task),
            "items": [{
                "key": "design", "title": "完成设计", "stage": "design",
                "scope": "in_scope", "source_item_id": item["id"],
                "source_turn_id": ANCHOR["turn_id"],
                "source_quote": "分析证据已记录。",
                "completion_criteria": ["给出设计方案"],
                "actions": ["edit"], "write_paths": ["design.md"],
            }],
        }
        self.request("POST", f"/api/orchestrator/runs/{run_id}/start", {})
        self.service.tick_once(run_id)
        self.assertEqual(
            self.store.get_run(run_id)["status"], "waiting_stage_plan",
        )
        self.assertEqual(self.service.process_pending_stage_plans(), 1)
        status, detail = self.request("GET", f"/api/orchestrator/runs/{run_id}")
        self.assertEqual(status, 200, detail)
        gate = detail["task"]["stage_gate"]
        self.assertEqual(detail["run"]["status"], "waiting_stage_approval")
        self.assertEqual(gate["status"], "awaiting_approval")
        self.assertEqual(len(detail["task"]["items"]), 1)

        status, approved = self.request(
            "POST", f"/api/orchestrator/runs/{run_id}/stage-plan/approve",
            {
                "request_id": gate["request_id"],
                "draft_digest": gate["draft_digest"],
                "reason": "批准进入设计",
                "worker_verification": True,
            },
        )
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved["run"]["status"], "running")
        self.assertEqual(approved["run"]["policy"]["verification_mode"], "worker")
        detail = self.request("GET", f"/api/orchestrator/runs/{run_id}")[1]
        self.assertEqual(detail["task"]["stage"], "design")
        self.assertEqual(len(detail["task"]["items"]), 2)
        self.assertEqual(detail["task"]["items"][1]["verification_commands"], [])
        verify = Mock(side_effect=AssertionError("Sidecar must not run verification commands"))
        self.service.scheduler(approved["run"]).dispatcher.l1.verification_runner = verify
        self.service.tick_once(run_id)
        self.bridge.send_worker.assert_called_once()
        good_result = self.result_text
        self.result_text = json.dumps({
            **json.loads(good_result),
            "completion_criteria": [{"criterion_id": "C1", "passed": True, "evidence": ""}],
        })
        self.service.tick_once(run_id)
        attempt = self.store.list_attempts(run_id)[0]
        self.assertEqual(attempt["status"], "unknown")
        self.assertIn("evidence", attempt["reason"].lower())
        verify.assert_not_called()

    def test_manual_send_is_rejected_while_a_run_still_owns_the_session(self) -> None:
        self.create_run()
        status, response = self.request("POST", "/api/send", {
            "source": "codex", "session_id": "session-one",
            "mode": "queue", "message": "manual message",
        })
        self.assertEqual(status, 409, response)
        self.assertEqual(response["error_code"], "orchestrator_active")

    def test_cancel_run_ends_ownership_and_unblocks_manual_paths(self) -> None:
        run, _ = self.create_run()
        status, cancelled = self.request(
            "POST", f"/api/orchestrator/runs/{run['run_id']}/cancel",
            {"reason": "用户结束本次自动调度"},
        )
        self.assertEqual(status, 200, cancelled)
        self.assertEqual(cancelled["run"]["status"], "cancelled")
        self.assertIsNone(server.active_orchestrator_run_for_session(
            self.bridge, "session-one", "local",
        ))

    def test_cancel_run_closes_active_attempts_before_releasing_ownership(self) -> None:
        run, _ = self.create_run()
        run_id = run["run_id"]
        self.request("POST", f"/api/orchestrator/runs/{run_id}/start", {})
        self.service.tick_once(run_id)
        self.assertEqual(len(self.store.list_active_attempts(run_id)), 1)
        status, cancelled = self.request(
            "POST", f"/api/orchestrator/runs/{run_id}/cancel",
            {"reason": "停止 Worker"},
        )
        self.assertEqual(status, 200, cancelled)
        self.assertEqual(self.store.list_active_attempts(run_id), [])
        self.assertEqual(
            self.store.list_attempts(run_id)[0]["status"], "cancelled",
        )
        item_id = self.store.list_attempts(run_id)[0]["item_id"]
        worker = self.store.find_worker_session(run_id, item_id)
        self.assertIsNotNone(worker)
        self.assertEqual(worker["status"], "cancelled")

    def test_next_step_is_rejected_while_a_run_still_owns_the_session(self) -> None:
        self.create_run()
        status, response = self.request("POST", "/api/next-step", {
            "source": "codex", "session_id": "session-one",
        })
        self.assertEqual(status, 409, response)
        self.assertEqual(response["error_code"], "orchestrator_active")

    def test_plan_read_remains_available_while_a_run_still_owns_the_session(self) -> None:
        self.create_run()
        status, response = self.request(
            "GET", "/api/next-step/plan?source=codex&session_id=session-one",
        )
        self.assertEqual(status, 200, response)
        self.assertTrue(response["ok"])

    def test_manual_acceptance_is_rejected_while_run_still_owns_the_session(self) -> None:
        run, task = self.create_run()
        _ = run
        ledger = self.plans.get(SCOPE, "session-one", "local")
        item = task["items"][0]
        with patch.object(
            server, "TURN_CONTINUATION", server.TurnContinuation(self.continuation),
        ):
            status, response = self.request("POST", "/api/next-step/plan", {
                "source": "codex", "session_id": "session-one",
                "version": ledger["version"], "task_id": task["id"],
                "action": "complete", "item_id": item["id"],
                "evidence": "用户确认实际结果满足验收条件。",
            })
        self.assertEqual(status, 409, response)
        self.assertEqual(response["error_code"], "orchestrator_active")
        unchanged = self.plans.get(SCOPE, "session-one", "local")
        self.assertEqual(active_task(unchanged)["items"][0]["status"], item["status"])

    def test_manual_acceptance_completes_item_through_the_active_run(self) -> None:
        run, task = self.create_run()
        run_id = run["run_id"]
        item_id = task["items"][0]["id"]
        self.assertEqual(
            self.request("POST", f"/api/orchestrator/runs/{run_id}/start", {})[0], 200,
        )
        ledger = self.plans.get(SCOPE, "session-one", "local")
        self.plans.transition(
            SCOPE, "session-one", task_id=task["id"], item_id=item_id,
            status="in_progress", user_id="local", allow_parallel=True,
        )
        ledger = self.plans.get(SCOPE, "session-one", "local")
        self.plans.transition(
            SCOPE, "session-one", task_id=task["id"], item_id=item_id,
            status="awaiting_acceptance", evidence="Worker 输出和回归证据已就绪。",
            user_id="local", allow_parallel=True,
        )
        current = active_task(self.plans.get(SCOPE, "session-one", "local"))
        self.assertEqual(current["items"][0]["status"], "awaiting_acceptance")

        status, response = self.request(
            "POST", f"/api/orchestrator/items/{item_id}/complete",
            {
                "run_id": run_id,
                "evidence": "用户核对 Worker 结果和回归证据后确认验收。",
            },
        )

        self.assertEqual(status, 200, response)
        completed = next(
            item for item in active_task(response["plan"])["items"] if item["id"] == item_id
        )
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["completion_evidence"], "用户核对 Worker 结果和回归证据后确认验收。")
        self.service.tick_once(run_id)
        detail = self.service.detail(run_id)
        self.assertEqual(detail["run"]["status"], "completed")
        self.assertTrue(any(
            event["event_type"] == "item_completed" for event in detail["events"]
        ))

    def test_l0_worker_uses_run_repo_root_as_cwd(self) -> None:
        task = self.make_plan()
        repo_root = self.db.parent / "repo-root"
        repo_root.mkdir()
        status, created = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one", "task_id": task["id"],
            "max_workers": 1,
            "policy": {"allowed_write_paths": [], "repo_root": str(repo_root)},
        })
        self.assertEqual(status, 200, created)
        scheduler = self.service.scheduler(created["run"])
        self.assertEqual(scheduler.dispatcher.l0.cwd, str(repo_root))

    def test_default_worker_reuses_session_for_read_and_write_in_project_directory(self) -> None:
        repo_root = self.db.parent / "project"
        repo_root.mkdir()
        entries = [
            {
                "key": "inspect", "title": "Inspect inputs", "actions": ["read"],
                "priority": 1,
            },
            {
                "key": "update", "title": "Apply the verified update", "actions": ["edit"],
                "priority": 2, "write_paths": ["example.py"],
            },
        ]
        ledger = self.plans.reconcile(
            SCOPE, "session-one", {
                "task_relation": "same", "goal": ANCHOR["user_request"],
                "goal_basis": "explicit", "stage": "verification",
                "stage_quote": "Verification passed.", "stage_status": "in_progress",
                "items": [{
                    **item, "stage": "verification", "scope": "in_scope",
                    "kind": "verification", "source_quote": ANCHOR["user_request"],
                    "completion_criteria": ["tests passed"],
                } for item in entries],
            },
            ANCHOR, "rev-one", 0, user_id="local",
        )
        self.assertEqual(len(active_task(ledger)["items"]), 2)
        status, body = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one", "max_workers": 2,
            "policy": {
                "repo_root": str(repo_root), "allowed_write_paths": ["example.py"],
                "auto_accept_l1": True,
            },
        })
        self.assertEqual(status, 200, body)
        run = body["run"]
        self.assertEqual(run["policy"]["worker_mode"], "shared")
        self.assertEqual(run["policy"]["verification_mode"], "worker")
        self.assertEqual(active_task(ledger)["items"][1]["verification_commands"], [])
        scheduler = self.service.scheduler(run)
        verify = Mock(side_effect=AssertionError("Sidecar must not run verification commands"))
        scheduler.dispatcher.l1.verification_runner = verify
        run_id = run["run_id"]
        self.service.start_run(run_id)
        self.service.tick_once(run_id)
        self.assertEqual(self.bridge.send_worker.call_count, 1, self.service.detail(run_id))
        self.service.tick_once(run_id)
        self.service.tick_once(run_id)

        attempts = self.store.list_attempts(run_id)
        self.assertEqual(len(attempts), 2)
        self.assertEqual({attempt["status"] for attempt in attempts}, {"accepted"})
        self.assertEqual({attempt["session_id"] for attempt in attempts}, {"worker-api"})
        self.assertEqual(len({attempt["worker_id"] for attempt in attempts}), 1)
        self.bridge.create_session.assert_called_once()
        self.assertEqual(self.bridge.create_session.call_args.kwargs["cwd"], str(repo_root))
        verify.assert_not_called()
        self.assertEqual(self.store.list_worktrees(), [])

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
            "stage_quote": "Verification passed.",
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
            {**ANCHOR, "user_request": (
                "Verification passed. Collect the API evidence and report tests passed. A B"
            )},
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
        self.assertEqual(len(self.bridge.send_worker.call_args_list), 1)
        self.request("POST", f"/api/orchestrator/runs/{run_id}/pause", {})
        self.service.tick_once(run_id)
        self.assertEqual(len(self.bridge.send_worker.call_args_list), 1)
        self.request("POST", f"/api/orchestrator/runs/{run_id}/resume", {})
        self.service.tick_once(run_id)
        self.assertEqual(len(self.bridge.send_worker.call_args_list), 2)

    def test_high_risk_item_approval_unlocks_without_automatic_send(self) -> None:
        run, task = self.create_run(actions=["publish"])
        run_id = run["run_id"]
        item_id = task["items"][0]["id"]
        self.request("POST", f"/api/orchestrator/runs/{run_id}/start", {})
        self.service.tick_once(run_id)
        self.bridge.send.assert_not_called()
        self.bridge.send_worker.assert_not_called()
        status, detail = self.request("GET", f"/api/orchestrator/runs/{run_id}")
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["run"]["status"], "waiting_user")
        current = next(item for item in detail["task"]["items"] if item["id"] == item_id)
        self.assertTrue(current["requires_approval"])
        self.assertEqual(current["approval_status"], "pending")
        status, approval = self.request(
            "POST", f"/api/orchestrator/items/{item_id}/approve",
            {
                "run_id": run_id,
                "reason": "允许在 dev 分支执行历史重写并强制推送 origin/dev",
                "risk_acknowledged": True,
            },
        )
        self.assertEqual(status, 200, approval)
        approved = next(
            item for item in active_task(approval["plan"])["items"] if item["id"] == item_id
        )
        self.assertEqual(approved["approval_status"], "approved")
        self.assertEqual(approved["status"], "pending")
        self.assertEqual(
            self.store.get_run(run_id)["status"], "running",
        )
        status, retry = self.request(
            "POST", f"/api/orchestrator/items/{item_id}/retry",
            {"run_id": run_id, "reason": "operator retry"},
        )
        self.assertEqual(status, 409)

    def test_suggested_only_approval_recovers_no_items_wait(self) -> None:
        proposal = {
            "task_relation": "same", "goal": "Approve a bounded suggestion",
            "goal_basis": "explicit", "stage": "analysis",
            "stage_quote": "开始分析",
            "items": [{
                "key": "suggested", "title": "Collect suggestion evidence",
                "kind": "work", "stage": "analysis", "scope": "suggested",
                "actions": ["read"], "requires_approval": True,
                "source_quote": ANCHOR["user_request"],
            }],
        }
        ledger = self.plans.reconcile(
            SCOPE, "session-one", proposal, ANCHOR, "rev-suggested", 0, user_id="local",
        )
        task = active_task(ledger)
        status, created = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one", "task_id": task["id"],
            "max_workers": 1, "policy": {"allowed_write_paths": []},
        })
        self.assertEqual(status, 200, created)
        run_id = created["run"]["run_id"]
        item_id = task["items"][0]["id"]
        self.request("POST", f"/api/orchestrator/runs/{run_id}/start", {})
        self.service.tick_once(run_id)
        self.assertEqual(self.store.get_run(run_id)["wait_code"], "no_items")

        status, approval = self.request(
            "POST", f"/api/orchestrator/items/{item_id}/approve",
            {
                "run_id": run_id,
                "reason": "允许在 dev 分支执行历史重写并强制推送 origin/dev",
                "risk_acknowledged": True,
            },
        )

        self.assertEqual(status, 200, approval)
        approved = next(
            item for item in active_task(approval["plan"])["items"]
            if item["id"] == item_id
        )
        self.assertEqual(approved["scope"], "in_scope")
        self.assertEqual(approved["approval_status"], "approved")
        self.assertEqual(self.store.get_run(run_id)["status"], "running")
        self.service.tick_once(run_id)
        self.assertEqual(len(self.bridge.send_worker.call_args_list), 1)

    def test_retry_rejects_failed_run_until_recovery(self) -> None:
        run, task = self.create_run()
        run_id = run["run_id"]
        self.store.update_run_status(run_id, "created", "failed", last_error="fixture failure")
        status, response = self.request(
            "POST", f"/api/orchestrator/items/{task['items'][0]['id']}/retry",
            {"run_id": run_id, "reason": "operator retry"},
        )
        self.assertEqual(status, 409, response)
        self.assertEqual(self.store.get_run(run_id)["status"], "failed")
        self.assertEqual(len(self.store.list_attempts(run_id)), 0)

    def test_create_run_records_read_only_auto_authorization_metadata(self) -> None:
        task = self.make_plan(actions=["read"])
        commands = [["git", "status", "--short"], ["git", "rev-parse", "origin/dev"]]
        status, created = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one", "task_id": task["id"],
            "policy": {
                "allowed_write_paths": [],
                "auto_authorize_read_only": True,
                "verification_allowlist": commands,
            },
        })
        self.assertEqual(status, 200, created)
        self.assertEqual(created["run"]["policy"]["attempt_stale_seconds"], 300)
        authorization = created["run"]["policy"]["verification_authorization"]
        self.assertEqual(authorization["mode"], "auto_read_only")
        self.assertEqual(authorization["source"], "user_setting")
        self.assertEqual(authorization["command_count"], 2)
        self.assertEqual(created["run"]["policy"]["verification_allowlist"], commands)

    def test_create_run_rejects_invalid_attempt_stale_timeout(self) -> None:
        task = self.make_plan(actions=["read"])
        status, response = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one", "task_id": task["id"],
            "policy": {"allowed_write_paths": [], "attempt_stale_seconds": 10},
        })
        self.assertEqual(status, 400, response)
        self.assertIn("attempt_stale_seconds", response["error"])

    def test_create_run_rejects_unsafe_read_only_auto_authorization(self) -> None:
        task = self.make_plan(actions=["read"])
        status, response = self.request("POST", "/api/orchestrator/plans", {
            "source": "codex", "session_id": "session-one", "task_id": task["id"],
            "policy": {
                "allowed_write_paths": [],
                "auto_authorize_read_only": True,
                "verification_allowlist": [["git", "push"]],
            },
        })
        self.assertEqual(status, 400, response)
        self.assertIn("read-only", response["error"])

    def test_conditional_item_approval_unlocks_only_after_failed_verification(self) -> None:
        proposal = {
            "task_relation": "same", "goal": "Verify then optionally fix",
            "goal_basis": "explicit", "stage": "verification",
            "stage_quote": "Verification passed.",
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
