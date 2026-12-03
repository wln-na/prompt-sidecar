"""Persistence, idempotency and restart tests for orchestrator state."""

from __future__ import annotations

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

from continuation_store import ContinuationStore
from orchestrator_store import (
    DispatchConflict,
    OrchestratorStore,
    PersistentWorktreeRegistry,
    StateConflict,
)


SCOPE = ("codex", "/private/worktree")


class OrchestratorStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(self.directory) / "private" / "continuation.sqlite3"
        self.continuation = ContinuationStore(self.path)
        self.store = OrchestratorStore(self.continuation)
        self.addCleanup(self.continuation.close)

    def create_run(self, run_id: str = "run-one", *, task_id: str = "task-one") -> dict:
        return self.store.create_run(
            run_id=run_id,
            plan_id="plan-one",
            task_id=task_id,
            scope=SCOPE,
            session_id="session-one",
            user_id="local",
            max_workers=2,
            policy={"max_workers": 2, "auto_accept_l1": False},
        )

    def create_worker(self, run_id: str = "run-one") -> dict:
        return self.store.create_worker_session(
            run_id=run_id,
            item_id="item-one",
            source="codex",
            adapter="codex",
            session_id="worker-one",
            model_id="model-one",
            worktree_id="wt-one",
            status="ready",
        )

    def test_schema_permissions_and_restart_recovery(self) -> None:
        run = self.create_run()
        worker = self.create_worker()
        worktree = self.store.save_worktree_record({
            "id": "wt-one",
            "repo_root": "/repo",
            "path": "/managed/run/item",
            "branch": "codex/orchestrator/run-one/item",
            "base_ref": "HEAD",
            "base_commit": "abc1234",
            "state": "ready",
            "owner": "sidecar",
            "leases": [],
            "lease_count": 0,
        })
        leased = self.store.lease_worktree("wt-one", "item-one", "write")
        attempt = self.store.claim_dispatch(
            run_id=run["run_id"],
            item_id="item-one",
            worker_id=worker["worker_id"],
            source="codex",
            session_id="worker-one",
            idempotency_key="run-one/item-one/1",
            resources=["repo:/repo", "worktree:wt-one"],
        )
        event = self.store.record_event(
            run["run_id"], "dispatch_reserved", item_id="item-one",
            source_ref=attempt["attempt_id"], payload={"attempt": 1},
        )

        self.continuation.close()
        restarted = OrchestratorStore(ContinuationStore(self.path))
        self.addCleanup(restarted.store.close)
        self.assertEqual(restarted.get_run("run-one"), run)
        self.assertEqual(restarted.get_worktree("wt-one")["lease_count"], 1)
        self.assertEqual(restarted.get_worktree("wt-one")["state"], "leased")
        self.assertEqual(restarted.get_dispatch(attempt["attempt_id"])["status"], "reserved")
        self.assertEqual(restarted.list_events("run-one")[0]["event_id"], event["event_id"])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.assertEqual(worktree["lease_count"], 0)
        self.assertEqual(leased["lease_count"], 1)

        with closing(sqlite3.connect(self.path)) as connection:
            tables = {
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        self.assertTrue({
            "orchestrator_runs", "worker_sessions", "worktrees",
            "dispatch_attempts", "approvals", "merge_jobs", "orchestrator_events",
        } <= tables)

    def test_shared_checkout_serializes_workers_across_runs(self) -> None:
        self.create_run("run-one")
        self.create_run("run-two", task_id="task-two")
        resource = ["checkout:/repo"]
        first = self.store.claim_dispatch(
            run_id="run-one", item_id="item-one", idempotency_key="one", resources=resource,
        )
        self.assertTrue(self.store.checkout_busy("/repo"))
        with self.assertRaises(DispatchConflict):
            self.store.claim_dispatch(
                run_id="run-two", item_id="item-two", idempotency_key="two", resources=resource,
            )
        self.store.observe_dispatch(first["attempt_id"], "failed", reason="send rejected")
        self.assertFalse(self.store.checkout_busy("/repo"))
        second = self.store.claim_dispatch(
            run_id="run-two", item_id="item-two", idempotency_key="two", resources=resource,
        )
        self.assertEqual(second["status"], "reserved")

    def test_dispatch_is_idempotent_and_one_active_attempt_per_item(self) -> None:
        self.create_run()
        first = self.store.claim_dispatch(
            run_id="run-one", item_id="item-one", idempotency_key="same-key",
        )
        duplicate = self.store.claim_dispatch(
            run_id="run-one", item_id="item-one", idempotency_key="same-key",
        )
        self.assertEqual(first["attempt_id"], duplicate["attempt_id"])
        self.assertEqual(self.store.list_attempts("run-one"), [first])
        with self.assertRaises(DispatchConflict):
            self.store.claim_dispatch(
                run_id="run-one", item_id="item-one", idempotency_key="other-key",
            )
        self.store.observe_dispatch(first["attempt_id"], "failed", reason="send rejected")
        second = self.store.claim_dispatch(
            run_id="run-one", item_id="item-one", idempotency_key="other-key",
            reason="manual retry",
        )
        self.assertEqual(second["attempt_number"], 2)
        self.assertEqual(second["reason"], "manual retry")

    def test_concurrent_claim_has_exactly_one_winner(self) -> None:
        self.create_run()
        barrier = Barrier(2)
        stores = [
            OrchestratorStore(ContinuationStore(self.path)),
            OrchestratorStore(ContinuationStore(self.path)),
        ]
        for store in stores:
            self.addCleanup(store.store.close)

        def claim(index: int) -> str:
            barrier.wait()
            try:
                stores[index].claim_dispatch(
                    run_id="run-one", item_id="item-one", idempotency_key=f"key-{index}",
                )
                return "claimed"
            except DispatchConflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(claim, range(2)))
        self.assertCountEqual(outcomes, ["claimed", "conflict"])
        self.assertEqual(len(self.store.list_attempts("run-one")), 1)

    def test_concurrent_schema_upgrade_is_idempotent_from_legacy_table(self) -> None:
        legacy_path = Path(self.directory) / "legacy" / "continuation.sqlite3"
        legacy_path.parent.mkdir()
        legacy_store = ContinuationStore(legacy_path)
        legacy_store.close()
        with closing(sqlite3.connect(legacy_path)) as connection:
            connection.execute(
                """
                CREATE TABLE orchestrator_runs (
                    run_id TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    scope_json TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    max_workers INTEGER NOT NULL,
                    policy_json TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE dispatch_attempts (
                    attempt_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    worker_id TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT '',
                    session_id TEXT NOT NULL DEFAULT '',
                    idempotency_key TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    turn_id TEXT NOT NULL DEFAULT '',
                    attempt_number INTEGER NOT NULL,
                    resources_json TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.commit()

        barrier = Barrier(2)

        def initialize(_index: int) -> str:
            barrier.wait()
            try:
                store = OrchestratorStore(ContinuationStore(legacy_path))
                store.store.close()
                return "ok"
            except Exception as exc:  # pragma: no cover - failure detail is asserted
                return type(exc).__name__ + ": " + str(exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(initialize, range(2)))

        self.assertEqual(outcomes, ["ok", "ok"])
        with closing(sqlite3.connect(legacy_path)) as connection:
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(orchestrator_runs)")
            }
            attempt_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(dispatch_attempts)")
            }
        self.assertTrue({
            "wait_code", "stall_count", "progress_json", "dispatched_at",
        } <= columns)
        self.assertIn("dispatched_at", attempt_columns)
        migrated = OrchestratorStore(ContinuationStore(legacy_path))
        self.addCleanup(migrated.store.close)
        migrated.create_run(
            run_id="legacy-run", plan_id="plan", task_id="task", scope=SCOPE,
            session_id="session", user_id="local", max_workers=1, policy={},
        )
        attempt = migrated.claim_dispatch(
            run_id="legacy-run", item_id="item", idempotency_key="legacy-attempt",
        )
        self.assertTrue(attempt["created_at"])
        sent = migrated.observe_dispatch(attempt["attempt_id"], "sent")
        self.assertTrue(sent["dispatched_at"])

    def test_state_cas_attempt_transitions_and_event_order(self) -> None:
        self.create_run()
        started = self.store.update_run_status("run-one", "created", "running")
        self.assertEqual(started["status"], "running")
        with self.assertRaises(StateConflict):
            self.store.update_run_status("run-one", "created", "running")
        attempt = self.store.claim_dispatch(
            run_id="run-one", item_id="item-one", idempotency_key="attempt",
        )
        self.store.observe_dispatch(attempt["attempt_id"], "sent", turn_id="turn-1")
        self.assertTrue(self.store.get_dispatch(attempt["attempt_id"])["dispatched_at"])
        self.store.observe_dispatch(attempt["attempt_id"], "started", turn_id="turn-1")
        result = self.store.observe_dispatch(
            attempt["attempt_id"], "result_ready", turn_id="turn-1",
            result={"summary": "done", "evidence": ["tests passed"]},
        )
        self.assertEqual(result["result"]["summary"], "done")
        self.assertEqual(result["status"], "result_ready")
        with self.assertRaises(StateConflict):
            self.store.observe_dispatch(attempt["attempt_id"], "sent")

    def test_wait_code_stall_progress_persist_and_clear_on_resume(self) -> None:
        self.create_run()
        self.store.update_run_status("run-one", "created", "running")
        waiting = self.store.update_run_status(
            "run-one", "running", "waiting_user",
            last_error="派发结果不确定", wait_code="ambiguous_dispatch",
        )
        self.store.update_run_progress(
            "run-one", progress={"step": "observe", "attempts": 1}, stall_count=3,
        )
        self.continuation.close()
        restarted = OrchestratorStore(ContinuationStore(self.path))
        self.addCleanup(restarted.store.close)
        loaded = restarted.get_run("run-one")
        self.assertEqual(loaded["wait_code"], "ambiguous_dispatch")
        self.assertEqual(loaded["stall_count"], 3)
        self.assertEqual(loaded["progress"]["step"], "observe")

        resumed = restarted.update_run_status("run-one", "waiting_user", "running")
        self.assertEqual(resumed["wait_code"], "")
        first = self.store.record_event("run-one", "first", payload={"order": 1})
        second = self.store.record_event("run-one", "second", payload={"order": 2})
        self.assertEqual(
            [event["event_id"] for event in self.store.list_events("run-one")],
            [first["event_id"], second["event_id"]],
        )

    def test_unknown_dispatch_with_submission_id_is_reconcilable(self) -> None:
        self.create_run()
        attempt = self.store.claim_dispatch(
            run_id="run-one", item_id="item-one", idempotency_key="late-result",
        )
        worker = self.store.create_worker_session(
            run_id="run-one", item_id="item-one", source="codex",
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
        self.assertEqual(
            [item["attempt_id"] for item in self.store.list_reconcilable_attempts("run-one")],
            [attempt["attempt_id"]],
        )

    def test_run_policy_updates_only_before_terminal_state(self) -> None:
        created = self.create_run()
        updated = self.store.update_run_policy(
            "run-one",
            patch={"auto_accept_l1": True},
            allowed_statuses={"created", "running", "paused"},
        )
        self.assertTrue(updated["policy"]["auto_accept_l1"])
        self.assertEqual(updated["version"], created["version"] + 1)
        self.store.update_run_status("run-one", "created", "running")
        changed = self.store.update_run_policy(
            "run-one",
            patch={"auto_accept_l1": False},
            allowed_statuses={"created", "running", "paused"},
        )
        self.assertFalse(changed["policy"]["auto_accept_l1"])
        self.store.update_run_status("run-one", "running", "completed")
        with self.assertRaises(StateConflict):
            self.store.update_run_policy(
                "run-one",
                patch={"auto_accept_l1": True},
                allowed_statuses={"created", "running", "paused"},
            )

    def test_failed_run_recovery_preserves_ready_results_and_marks_unconfirmed_unknown(self) -> None:
        self.create_run()
        self.store.update_run_status("run-one", "created", "running")
        sent = self.store.claim_dispatch(
            run_id="run-one", item_id="item-one", idempotency_key="sent-before-failure",
        )
        self.store.observe_dispatch(sent["attempt_id"], "sent", turn_id="turn-sent")
        ready = self.store.claim_dispatch(
            run_id="run-one", item_id="item-two", idempotency_key="ready-before-failure",
        )
        self.store.observe_dispatch(ready["attempt_id"], "sent", turn_id="turn-ready")
        self.store.observe_dispatch(ready["attempt_id"], "started", turn_id="turn-ready")
        self.store.observe_dispatch(
            ready["attempt_id"], "result_ready", turn_id="turn-ready",
            result={"evidence": "verification passed"},
        )
        self.store.update_run_status("run-one", "running", "failed")
        recovered, reset_attempts = self.store.recover_failed_run("run-one")
        self.assertEqual(recovered["status"], "paused")
        self.assertEqual(recovered["last_error"], "")
        self.assertEqual(reset_attempts, [sent["attempt_id"]])
        self.assertEqual(
            self.store.get_dispatch(sent["attempt_id"])["status"], "unknown",
        )
        self.assertEqual(
            self.store.get_dispatch(ready["attempt_id"])["status"], "result_ready",
        )

    def test_persistent_worktree_registry_serializes_write_and_read_leases(self) -> None:
        registry = PersistentWorktreeRegistry(self.store)
        registry.save({
            "id": "wt-leases", "repo_root": "/repo", "path": "/managed/wt-leases",
            "branch": "codex/orchestrator/run/wt", "base_ref": "HEAD",
            "base_commit": "abc1234", "state": "ready", "owner": "sidecar",
            "leases": [], "lease_count": 0,
        })
        writer = registry.lease("wt-leases", "item-write", "write")
        self.assertEqual(writer["lease_count"], 1)
        with self.assertRaises(Exception):
            registry.lease("wt-leases", "item-read", "read")
        registry.release("wt-leases", "item-write")
        first = registry.lease("wt-leases", "item-read-a", "read")
        second = registry.lease("wt-leases", "item-read-b", "read")
        self.assertEqual(first["lease_count"], 1)
        self.assertEqual(second["lease_count"], 2)
        restarted = PersistentWorktreeRegistry(
            OrchestratorStore(ContinuationStore(self.path))
        )
        self.addCleanup(restarted.store.store.close)
        self.assertEqual(restarted.get("wt-leases")["lease_count"], 2)

    def test_worker_session_identity_is_reused_across_calls(self) -> None:
        self.create_run()
        first = self.create_worker()
        second = self.store.create_worker_session(
            run_id="run-one", item_id="item-one", source="codex", adapter="codex",
            session_id="worker-one", model_id="changed", worktree_id="wt-one",
            status="running",
        )
        self.assertEqual(second["worker_id"], first["worker_id"])
        self.assertEqual(second["status"], "running")
        self.assertEqual(second["model_id"], "changed")


if __name__ == "__main__":
    unittest.main()
