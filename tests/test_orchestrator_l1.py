"""L1 isolated-worktree auto-execution with real temporary Git."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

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
from orchestrator_l1 import L1Dispatcher
from orchestrator_policy import PolicyEngine
from orchestrator_scheduler import OrchestratorScheduler
from orchestrator_service import RoutedDispatcher
from orchestrator_store import OrchestratorStore, PersistentWorktreeRegistry
from verification_profile import build_verification_authorization
from worktree_manager import WorktreeError, WorktreeManager


SCOPE = ("codex", "/private/repo")
ANCHOR = {
    "turn_id": "turn-one",
    "user_request": (
        "Implementation complete. Verification passed. "
        "Implement and test the worker change."
    ),
    "final_result": "No implementation has started.",
}


class SyntheticL1Bridge(SessionBridge):
    source = "codex"
    adapter = "synthetic-l1"

    def __init__(self) -> None:
        super().__init__({})
        self.send_calls: list[BridgeSendRequest] = []
        self.cwd = ""
        self.title = ""
        self.request_text = ""
        self.item_id = ""
        self.item_status = "awaiting_acceptance"
        self.envelope: dict = {}
        self.resume_warning = ""
        self.sessions: dict[str, dict] = {}

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": True,
            "read_context": True,
            "send": True,
            "send_modes": ["queue"],
            "context_mode": "metadata",
            "model_selection": fixed_model_selection("session-default", "Default"),
            "session_creation": {"supported": True, "model_discovery": True},
            "turn_continuation": {"analysis": True},
            "worker_execution": True,
        }

    def health(self) -> BridgeHealth:
        return {"available": True, "status": "ready", "message": ""}

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        return []

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        return empty_context_packet(self.source, "not used")

    def create_session(self, model_id: str = "", cwd: str = "", title: str = "") -> dict:
        session_id = "worker-l1" if not self.sessions else f"worker-l1-{len(self.sessions) + 1}"
        self.cwd = cwd
        self.title = title
        self.sessions[session_id] = {"cwd": cwd, "title": title}
        return {"session_id": session_id, "model_id": model_id or "session-default"}

    def send(self, request: BridgeSendRequest) -> SendResult:
        raise AssertionError("L1 must use the dedicated Worker endpoint")

    def send_worker(self, request: BridgeSendRequest) -> SendResult:
        self.send_calls.append(request)
        self.request_text = request["message"]
        self.envelope = json.loads(request["message"])
        self.item_id = self.envelope["item_id"]
        session = self.sessions[request["session_id"]]
        session.update({"request_text": self.request_text, "envelope": self.envelope})
        for write_path in self.envelope.get("write_paths", []):
            Path(session["cwd"], write_path).write_text("worker output\n", encoding="utf-8")
        queue_id = f"queue-l1-{len(self.send_calls)}"
        session["queue_id"] = queue_id
        return {
            "accepted": True,
            "mode": "queue",
            "queue_id": queue_id,
            "client_user_message_id": queue_id,
            "resume_warning": self.resume_warning,
        }

    def read_turns(self, session_id: str) -> TurnSnapshot:
        session = self.sessions.get(session_id) or {}
        request_text = str(session.get("request_text") or "")
        envelope = session.get("envelope") or {}
        if not request_text:
            return empty_turn_snapshot()
        turn_id = "turn-" + session_id
        final_result = json.dumps({
            "run_id": envelope["run_id"], "item_id": envelope["item_id"],
            "status": "completed",
            "completion_criteria": [{
                "criterion_id": "C1", "passed": True, "evidence": "tests passed",
            }],
        })
        snapshot = empty_turn_snapshot()
        snapshot.update({
            "status": "ready",
            "revision": "rev-l1",
            "anchor": {
                "turn_id": turn_id,
                "user_request": request_text,
                "final_result": final_result,
                "evidence": [],
            },
            "history": [],
            "turns": [{
                "turn_id": turn_id,
                "user_requests": [request_text],
                "client_ids": [str(session.get("queue_id") or "")],
                "status": "ready",
                "final_result": final_result,
            }],
            "latest_turn_id": turn_id,
        })
        return snapshot


class L1DispatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "repo"
        self.managed = self.root / "managed"
        self.repo.mkdir()
        self.git("init")
        self.git("config", "user.email", "tests@example.invalid")
        self.git("config", "user.name", "Sidecar Tests")
        self.git("checkout", "-b", "main")
        (self.repo / "README.md").write_text("fixture\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-m", "initial")
        self.initial_head = self.git("rev-parse", "HEAD").stdout.strip()

        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.directory) / "private" / "continuation.sqlite3"
        self.continuation = ContinuationStore(self.path)
        self.addCleanup(self.continuation.close)
        self.store = OrchestratorStore(self.continuation)
        self.plans = PlanManager(self.continuation)
        self.registry = PersistentWorktreeRegistry(self.store)
        self.worktrees = WorktreeManager(
            self.registry, repo_root=self.repo, managed_root=self.managed,
        )
        self.bridge = SyntheticL1Bridge()

    def git(self, *args: str) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["git", "-C", str(self.repo), *args],
            check=False, capture_output=True, text=True,
        )
        if result.returncode != 0:
            self.fail(result.stderr or result.stdout)
        return result

    def make_run(self, *, auto_accept: bool = False) -> tuple[dict, dict]:
        command = [
            "python3", "-c",
            "from pathlib import Path; assert Path('worker.txt').read_text() == 'worker output\\n'",
        ]
        proposal = {
            "task_relation": "same", "goal": "Implement and test the worker change.",
            "goal_basis": "explicit", "stage": "implementation",
            "stage_quote": "Implementation complete.",
            "stage_status": "in_progress",
            "items": [{
                "key": "change", "title": "Implement worker change", "kind": "work",
                "stage": "implementation", "scope": "in_scope", "priority": 1,
                "actions": ["edit", "test"], "write_paths": ["worker.txt"],
                "completion_criteria": ["tests passed"],
                "verification_commands": [command],
                "source_quote": "Implement and test the worker change.",
            }],
        }
        ledger = self.plans.reconcile(
            SCOPE, "session-one", proposal, ANCHOR, "rev-one", 0,
        )
        task = active_task(ledger)
        run = self.store.create_run(
            run_id="run-l1", plan_id="plan-l1", task_id=task["id"],
            scope=SCOPE, session_id="session-one", max_workers=1,
            policy={
                "allowed_write_paths": ["worker.txt"],
                "auto_accept_l1": auto_accept,
                "repo_root": str(self.repo),
                "managed_root": str(self.managed),
                "verification_allowlist": [command],
            },
        )
        self.store.update_run_status("run-l1", "created", "running")
        return run, task

    def scheduler(self) -> tuple[OrchestratorScheduler, L1Dispatcher]:
        dispatcher = L1Dispatcher(
            self.bridge, self.worktrees, base_ref="main",
        )
        return OrchestratorScheduler(
            self.store, self.plans, dispatcher=dispatcher, policy=dispatcher,
        ), dispatcher

    def test_model_commands_cannot_execute_without_exact_run_authorization(self) -> None:
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
        dispatcher = L1Dispatcher(self.bridge, self.worktrees, verification_runner=runner)
        allowed = ["python3", "-m", "unittest"]
        for command in (
            ["git", "push", "origin", "main"],
            ["bash", "-c", "git push"],
            ["python3", "-c", "raise SystemExit(0)"],
        ):
            with self.subTest(command=command):
                passed, evidence = dispatcher._verify(
                    {"policy": {"verification_allowlist": [allowed]}}, {},
                    {"verification_commands": [allowed, command],
                     "verification_allowlist": [command]},
                    {"path": str(self.repo)},
                )
                self.assertFalse(passed)
                self.assertIn("not allowlisted", evidence["reason"])
                runner.assert_not_called()

    def test_missing_authorization_rejects_before_worktree_or_worker_creation(self) -> None:
        run, task = self.make_run()
        self.store.update_run_policy(
            run["run_id"], patch={"verification_allowlist": []},
            allowed_statuses={"running"},
        )
        scheduler, _ = self.scheduler()
        result = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].dispatched, 0)
        self.assertEqual(self.store.list_worktrees(), [])
        self.assertEqual(self.bridge.sessions, {})
        self.assertEqual(self.bridge.send_calls, [])
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertEqual(item["status"], "pending")
        self.assertIn("not allowlisted", self.store.list_attempts(run["run_id"])[0]["reason"])

    def test_run_allowlist_is_default_when_item_has_no_commands(self) -> None:
        run, _ = self.make_run()
        ledger = self.plans.get(SCOPE, "session-one")
        item = ledger["tasks"][0]["items"][0]
        item["verification_commands"] = []
        self.plans.store.save(SCOPE, "session-one", ledger, ledger["version"])
        scheduler, _ = self.scheduler()

        result = scheduler.tick(run_id=run["run_id"])

        self.assertEqual(result.runs[0].dispatched, 1)
        self.assertEqual(len(self.bridge.send_calls), 1)
        attempt = self.store.list_attempts(run["run_id"])[0]
        self.assertEqual(attempt["status"], "sent")

    def test_docs_only_profile_skips_repo_policy_command(self) -> None:
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, "ok", ""))
        dispatcher = L1Dispatcher(self.bridge, self.worktrees, verification_runner=runner)
        commands = [
            ["python3", "scripts/check_secrets.py"],
            ["python3", "scripts/check_repo_policy.py"],
            ["git", "diff", "--check"],
        ]
        passed, evidence = dispatcher._verify(
            {
                "policy": {
                    "allowed_write_paths": ["README.md", "AGENTS.md"],
                    "verification_allowlist": commands,
                },
            },
            {},
            {},
            {"path": str(self.repo)},
        )

        self.assertTrue(passed)
        self.assertEqual(runner.call_count, 2)
        self.assertEqual(evidence["verification_profile"], "docs_only")
        self.assertEqual(evidence["skipped_commands"], [{
            "argv": ["python3", "scripts/check_repo_policy.py"],
            "reason": "not_applicable",
            "profile": "docs_only",
        }])

    def test_missing_authorization_and_invalid_batch_never_run_a_partial_command(self) -> None:
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
        dispatcher = L1Dispatcher(self.bridge, self.worktrees, verification_runner=runner)
        allowed = ["python3", "-m", "unittest"]
        for policy, commands in (
            ({}, [allowed]),
            ({"verification_allowlist": [allowed]}, [allowed, []]),
            ({"verification_allowlist": True}, [allowed]),
        ):
            with self.subTest(policy=policy, commands=commands):
                passed, _ = dispatcher._verify(
                    {"policy": policy}, {}, {"verification_commands": commands},
                    {"path": str(self.repo)},
                )
                self.assertFalse(passed)
                runner.assert_not_called()

    def test_auto_authorization_is_revalidated_before_running(self) -> None:
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, "", ""))
        dispatcher = L1Dispatcher(self.bridge, self.worktrees, verification_runner=runner)
        command = ["git", "status", "--short"]
        policy = {
            "auto_authorize_read_only": True,
            "verification_allowlist": [command],
            "verification_authorization": build_verification_authorization([command]),
        }
        passed, _ = dispatcher._verify(
            {"policy": policy}, {}, {"verification_commands": [command]},
            {"path": str(self.repo)},
        )
        self.assertTrue(passed)
        runner.assert_called_once_with(command, str(self.repo))

        runner.reset_mock()
        tampered = {**policy, "verification_allowlist": [["git", "push"]]}
        passed, _ = dispatcher._verify(
            {"policy": tampered}, {}, {"verification_commands": [["git", "push"]]},
            {"path": str(self.repo)},
        )
        self.assertFalse(passed)
        runner.assert_not_called()

    def test_explicit_run_command_is_verified_in_the_worktree(self) -> None:
        runner = Mock(return_value=subprocess.CompletedProcess([], 0, "ok", ""))
        dispatcher = L1Dispatcher(self.bridge, self.worktrees, verification_runner=runner)
        command = ["python3", "-m", "unittest"]
        passed, _ = dispatcher._verify(
            {"policy": {"verification_allowlist": [command],
                        "verification_commands": [command]}},
            {}, {}, {"path": str(self.repo)},
        )
        self.assertTrue(passed)
        runner.assert_called_once_with(command, str(self.repo))

    def concurrent_run(
        self, *, max_workers: int, paths: list[str] | None = None,
    ) -> tuple[dict, dict, RoutedDispatcher, OrchestratorScheduler]:
        write_paths = paths or ["probe-a.txt", "probe-b.txt", "probe-c.txt"]
        keys = ["probe-a", "probe-b", "probe-c"][:len(write_paths)]
        proposal = {
            "task_relation": "same", "goal": "Run independent L1 probes.",
            "goal_basis": "explicit", "stage": "verification",
            "stage_quote": "Verification passed.",
            "stage_status": "in_progress",
            "items": [{
                "key": key,
                "title": key,
                "kind": "verification",
                "stage": "verification",
                "scope": "in_scope",
                "priority": 1,
                "actions": ["create", "test"],
                "write_paths": [path],
                "completion_criteria": ["tests passed"],
                "verification_commands": [[
                    "python3", "-c",
                    f"from pathlib import Path; assert Path({path!r}).read_text() == 'worker output\\n'",
                ]],
                "source_quote": ANCHOR["user_request"],
            } for key, path in zip(keys, write_paths)],
        }
        ledger = self.plans.reconcile(
            SCOPE, "session-one", proposal, ANCHOR, "rev-concurrent", 0,
        )
        task = active_task(ledger)
        run = self.store.create_run(
            run_id="run-concurrent", plan_id="plan-concurrent", task_id=task["id"],
            scope=SCOPE, session_id="session-one", max_workers=max_workers,
            policy={
                "allowed_write_paths": write_paths,
                "auto_accept_l1": False,
                "repo_root": str(self.repo),
                "managed_root": str(self.managed),
                "verification_allowlist": [
                    command for entry in proposal["items"]
                    for command in entry["verification_commands"]
                ],
            },
        )
        self.store.update_run_status("run-concurrent", "created", "running")
        dispatcher = RoutedDispatcher(
            self.bridge, policy=PolicyEngine(), worktree_manager=self.worktrees,
        )
        scheduler = OrchestratorScheduler(
            self.store, self.plans, dispatcher=dispatcher, policy=dispatcher,
        )
        return run, task, dispatcher, scheduler

    def test_l1_creates_worktree_session_runs_verification_and_waits(self) -> None:
        run, _ = self.make_run()
        scheduler, _ = self.scheduler()
        first = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(first.runs[0].dispatched, 1)
        records = self.store.list_worktrees()
        self.assertEqual(len(records), 1)
        worktree = records[0]
        self.assertEqual(worktree["state"], "leased")
        self.assertTrue(Path(worktree["path"]).is_dir())
        worker = self.store.find_worker_session("run-l1", worktree["item_id"])
        self.assertEqual(worker["worktree_id"], worktree["id"])
        self.assertEqual(worker["session_id"], "worker-l1")
        self.assertIn("Sidecar L1", self.bridge.title)
        self.assertEqual(self.bridge.send_calls[0]["model_id"], "")
        self.assertTrue(self.bridge.send_calls[0]["resume"])
        self.assertEqual(self.bridge.envelope["target"]["session_id"], "worker-l1")
        self.assertEqual(self.bridge.envelope["target"]["worktree"], worktree["path"])
        second = scheduler.tick(run_id="run-l1")
        self.assertEqual(second.runs[0].observed, 1)
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertEqual(item["status"], "awaiting_acceptance")
        attempt = self.store.list_attempts("run-l1")[0]
        self.assertEqual(attempt["status"], "accepted")
        self.assertTrue(Path(worktree["path"]).is_dir())
        self.assertEqual(self.git("rev-parse", "HEAD").stdout.strip(), self.initial_head)
        with self.assertRaises(WorktreeError):
            self.worktrees.cleanup(worktree["id"])

    def test_approved_high_risk_item_routes_to_l1_after_explicit_consent(self) -> None:
        run, _ = self.make_run()
        task = active_task(self.plans.get(SCOPE, "session-one"))
        item = {
            **task["items"][0],
            "actions": ["rewrite", "push"],
            "write_paths": [],
            "requires_approval": True,
            "approval_status": "approved",
        }
        dispatcher = RoutedDispatcher(
            self.bridge, policy=PolicyEngine(), worktree_manager=self.worktrees,
        )

        self.assertIs(dispatcher._target(run, task, item), dispatcher.l1)
        self.assertEqual(dispatcher.unavailable_reason(run, task, item), "")

        unapproved = {**item, "approval_status": "pending"}
        with self.assertRaises(RuntimeError):
            dispatcher._target(run, task, unapproved)

    def test_auto_accept_l1_only_when_enabled(self) -> None:
        run, _ = self.make_run(auto_accept=True)
        scheduler, _ = self.scheduler()
        scheduler.tick(run_id=run["run_id"])
        result = scheduler.tick(run_id="run-l1")
        item = active_task(self.plans.get(SCOPE, "session-one"))["items"][0]
        self.assertEqual(item["status"], "completed")
        self.assertFalse(result.runs[0].completed)
        self.assertEqual(self.store.get_run("run-l1")["status"], "waiting_stage_plan")

    def test_resume_warning_does_not_fail_an_accepted_l1_dispatch(self) -> None:
        self.bridge.resume_warning = "Warning: queued but could not resume thread"
        run, _ = self.make_run()
        scheduler, _ = self.scheduler()
        result = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].dispatched, 1)
        attempt = self.store.list_attempts("run-l1")[0]
        self.assertEqual(attempt["status"], "sent")
        self.assertIn("could not resume", attempt["result"]["resume_warning"])

    def test_failed_verification_keeps_worktree_and_does_not_accept(self) -> None:
        run, _ = self.make_run()
        command = ["python3", "-c", "raise SystemExit(3)"]
        self.store.update_run_policy(
            run["run_id"], patch={"verification_allowlist": [command]},
            allowed_statuses={"running"},
        )
        ledger = self.plans.get(SCOPE, "session-one")
        item = ledger["tasks"][0]["items"][0]
        item["verification_commands"] = [command]
        self.plans.store.save(SCOPE, "session-one", ledger, ledger["version"])
        scheduler, _ = self.scheduler()
        scheduler.tick(run_id=run["run_id"])
        scheduler.tick(run_id="run-l1")
        item = next(
            value for value in active_task(self.plans.get(SCOPE, "session-one"))["items"]
            if value["id"] == item["id"]
        )
        self.assertNotIn(item["status"], {"completed", "awaiting_acceptance"})
        attempt = self.store.list_attempts("run-l1")[0]
        self.assertIn(attempt["status"], {"failed", "exception"})
        evidence = json.loads(attempt["result"]["evidence"])
        self.assertEqual(evidence["verification"]["reason"], "Verification command failed")
        self.assertEqual(evidence["verification"]["verification_profile"], "code")
        records = self.store.list_worktrees()
        self.assertEqual(len(records), 1)
        self.assertTrue(Path(records[0]["path"]).exists())

    def test_routed_l1_uses_distinct_worktree_and_path_locks_without_repo_lock(self) -> None:
        run, task, dispatcher, _ = self.concurrent_run(max_workers=2)
        decisions = [dispatcher(run, task, item) for item in task["items"]]
        resource_sets = [set(decision["resources"]) for decision in decisions]
        self.assertTrue(all(not any(value.startswith("repo:") for value in values)
                            for values in resource_sets))
        worktree_locks = {
            next(value for value in values if value.startswith("worktree:"))
            for values in resource_sets
        }
        self.assertEqual(len(worktree_locks), 3)
        self.assertIn("path:probe-a.txt", resource_sets[0])
        self.assertIn("path:probe-b.txt", resource_sets[1])

    def test_two_independent_l1_items_dispatch_in_same_tick_and_third_fills_capacity(self) -> None:
        run, task, _, scheduler = self.concurrent_run(max_workers=2)
        first = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(first.runs[0].dispatched, 2)
        attempts = self.store.list_attempts("run-concurrent")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(len(self.store.list_worktrees()), 2)
        self.assertEqual(len({attempt["session_id"] for attempt in attempts}), 2)
        items = active_task(self.plans.get(SCOPE, "session-one"))["items"]
        self.assertEqual([item["status"] for item in items], [
            "in_progress", "in_progress", "pending",
        ])
        second = scheduler.tick(run_id="run-concurrent")
        self.assertEqual(second.runs[0].dispatched, 1)
        attempts = self.store.list_attempts("run-concurrent")
        self.assertEqual(len(attempts), 3)
        self.assertEqual(len(self.store.list_worktrees()), 3)
        self.assertTrue(any(attempt["status"] == "sent" for attempt in attempts))

    def test_l1_capacity_one_still_serializes_independent_items(self) -> None:
        run, _, _, scheduler = self.concurrent_run(max_workers=1)
        first = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(first.runs[0].dispatched, 1)
        self.assertEqual(len(self.store.list_attempts("run-concurrent")), 1)
        scheduler.tick(run_id="run-concurrent")
        attempts = self.store.list_attempts("run-concurrent")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0]["status"], "accepted")
        self.assertEqual(attempts[1]["status"], "sent")

    def test_conflicting_l1_write_path_still_prevents_parallel_dispatch(self) -> None:
        run, _, _, scheduler = self.concurrent_run(
            max_workers=2, paths=["worker.txt", "worker.txt"],
        )
        result = scheduler.tick(run_id=run["run_id"])
        self.assertEqual(result.runs[0].dispatched, 1)
        self.assertEqual(len(self.store.list_attempts("run-concurrent")), 1)


if __name__ == "__main__":
    unittest.main()
