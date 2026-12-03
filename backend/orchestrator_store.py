"""Durable orchestrator runs, worker sessions, dispatches and audit events."""

from __future__ import annotations

import json
import hashlib
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable

from continuation_store import ContinuationStore


RUN_STATUSES = {
    "created", "running", "paused", "waiting_stage_plan",
    "waiting_stage_approval", "waiting_user", "completed", "cancelled", "failed",
}
NON_TERMINAL_RUN_STATUSES = RUN_STATUSES - {"completed", "cancelled"}
ACTIVE_ATTEMPT_STATUSES = {"reserved", "sent", "started", "result_ready"}
ATTEMPT_STATUSES = ACTIVE_ATTEMPT_STATUSES | {
    "accepted", "unknown", "failed", "exception", "cancelled",
}
ATTEMPT_TRANSITIONS = {
    "reserved": {"sent", "unknown", "failed", "exception", "cancelled"},
    "sent": {"started", "result_ready", "unknown", "failed", "exception"},
    "started": {"result_ready", "unknown", "failed", "exception"},
    "result_ready": {"accepted", "unknown", "failed", "exception"},
    "accepted": set(),
    "unknown": {"started", "result_ready", "failed", "exception", "cancelled"},
    "failed": set(),
    "exception": {"failed"},
    "cancelled": set(),
}
WORKTREE_STATES = {
    "creating", "ready", "leased", "in_use", "dirty", "merge_pending",
    "merged", "failed", "cleanup_pending", "deleted",
}


class OrchestratorStoreError(RuntimeError):
    """Base error for durable orchestrator state."""


class StateConflict(OrchestratorStoreError):
    """A row changed or was not in the expected state."""


class DispatchConflict(OrchestratorStoreError):
    """The item already has an active dispatch attempt."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: object, *, limit: int = 64_000) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if len(encoded) > limit:
        raise ValueError("Orchestrator payload is too large")
    return encoded


def _loads(value: str | None, default: Any) -> Any:
    if not value:
        return default
    return json.loads(value)


def _required_text(value: object, field: str, limit: int = 200) -> str:
    text = str(value or "").strip()
    if not text or len(text) > limit:
        raise ValueError(f"{field} is required")
    return text


class OrchestratorStore:
    """SQLite-backed state that can be reopened without losing reservations."""

    def __init__(self, store: ContinuationStore) -> None:
        self.store = store
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        with self.store.transaction() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS orchestrator_runs (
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
                    wait_code TEXT NOT NULL DEFAULT '',
                    stall_count INTEGER NOT NULL DEFAULT 0,
                    progress_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS orchestrator_runs_status
                    ON orchestrator_runs(status, updated_at);

                CREATE TABLE IF NOT EXISTS worker_sessions (
                    worker_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    item_id TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL,
                    adapter TEXT NOT NULL DEFAULT '',
                    session_id TEXT NOT NULL,
                    model_id TEXT NOT NULL DEFAULT '',
                    worktree_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(source, session_id)
                );
                CREATE INDEX IF NOT EXISTS worker_sessions_run
                    ON worker_sessions(run_id, status);

                CREATE TABLE IF NOT EXISTS worktrees (
                    worktree_id TEXT PRIMARY KEY,
                    repo_root TEXT NOT NULL,
                    path TEXT NOT NULL UNIQUE,
                    branch TEXT NOT NULL,
                    base_ref TEXT NOT NULL,
                    base_commit TEXT NOT NULL,
                    state TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    lease_count INTEGER NOT NULL,
                    record_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS worktrees_state
                    ON worktrees(state, updated_at);

                CREATE TABLE IF NOT EXISTS dispatch_attempts (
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
                    dispatched_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS dispatch_attempts_one_active_item
                    ON dispatch_attempts(item_id)
                    WHERE status IN ('reserved', 'sent', 'started', 'result_ready');
                CREATE INDEX IF NOT EXISTS dispatch_attempts_run
                    ON dispatch_attempts(run_id, status, updated_at);

                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    decision TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS approvals_run
                    ON approvals(run_id, status, created_at);

                CREATE TABLE IF NOT EXISTS merge_jobs (
                    merge_job_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    branch TEXT NOT NULL,
                    target_branch TEXT NOT NULL,
                    status TEXT NOT NULL,
                    merge_commit TEXT NOT NULL DEFAULT '',
                    evidence_ref TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS merge_jobs_run
                    ON merge_jobs(run_id, status, updated_at);

                CREATE TABLE IF NOT EXISTS orchestrator_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL DEFAULT '',
                    worktree_id TEXT NOT NULL DEFAULT '',
                    item_id TEXT NOT NULL DEFAULT '',
                    event_type TEXT NOT NULL,
                    source_ref TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS orchestrator_events_run
                    ON orchestrator_events(run_id, event_id);
                """
            )
        # Keep additive ALTERs in a separate transaction. ``executescript`` commits the
        # current transaction, so doing both in one context can let two initializers race
        # between PRAGMA and ALTER. SQLite serializes this second transaction and the
        # loser observes the columns added by its peer.
        with self.store.transaction() as connection:
            columns = {
                row[1] for row in connection.execute("PRAGMA table_info(orchestrator_runs)")
            }
            for name, declaration in (
                ("wait_code", "TEXT NOT NULL DEFAULT ''"),
                ("stall_count", "INTEGER NOT NULL DEFAULT 0"),
                ("progress_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("dispatched_at", "TEXT NOT NULL DEFAULT ''"),
            ):
                if name not in columns:
                    connection.execute(
                        f"ALTER TABLE orchestrator_runs ADD COLUMN {name} {declaration}"
                    )
            attempt_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(dispatch_attempts)")
            }
            if "dispatched_at" not in attempt_columns:
                connection.execute(
                    "ALTER TABLE dispatch_attempts ADD COLUMN dispatched_at TEXT NOT NULL DEFAULT ''"
                )

    @staticmethod
    def _run(row: tuple) -> dict:
        return {
            "run_id": row[0],
            "plan_id": row[1],
            "task_id": row[2],
            "scope": _loads(row[3], []),
            "session_id": row[4],
            "user_id": row[5],
            "status": row[6],
            "max_workers": row[7],
            "policy": _loads(row[8], {}),
            "version": row[9],
            "last_error": row[10],
            "wait_code": row[11],
            "stall_count": row[12],
            "progress": _loads(row[13], {}),
            "created_at": row[14],
            "updated_at": row[15],
        }

    @staticmethod
    def _worker(row: tuple) -> dict:
        return {
            "worker_id": row[0],
            "run_id": row[1],
            "item_id": row[2],
            "source": row[3],
            "adapter": row[4],
            "session_id": row[5],
            "model_id": row[6],
            "worktree_id": row[7],
            "status": row[8],
            "last_seen_at": row[9],
            "created_at": row[10],
            "updated_at": row[11],
        }

    @staticmethod
    def _attempt(row: tuple) -> dict:
        return {
            "attempt_id": row[0],
            "run_id": row[1],
            "item_id": row[2],
            "worker_id": row[3],
            "source": row[4],
            "session_id": row[5],
            "idempotency_key": row[6],
            "status": row[7],
            "turn_id": row[8],
            "attempt_number": row[9],
            "resources": _loads(row[10], []),
            "reason": row[11],
            "result": _loads(row[12], {}),
            "dispatched_at": row[13],
            "created_at": row[14],
            "updated_at": row[15],
        }

    @staticmethod
    def _event(row: tuple) -> dict:
        return {
            "event_id": row[0],
            "run_id": row[1],
            "worktree_id": row[2],
            "item_id": row[3],
            "event_type": row[4],
            "source_ref": row[5],
            "payload": _loads(row[6], {}),
            "created_at": row[7],
        }

    def create_run(
        self,
        *,
        run_id: str,
        plan_id: str,
        task_id: str,
        scope: Iterable[str],
        session_id: str,
        user_id: str = "default",
        status: str = "created",
        max_workers: int = 1,
        policy: dict | None = None,
    ) -> dict:
        run_id = _required_text(run_id, "run_id")
        if status not in RUN_STATUSES:
            raise ValueError("Invalid run status")
        if type(max_workers) is not int or max_workers < 1 or max_workers > 64:
            raise ValueError("max_workers must be between 1 and 64")
        now = _now()
        active_statuses = tuple(sorted(NON_TERMINAL_RUN_STATUSES))
        placeholders = ",".join("?" for _ in active_statuses)
        values = (
            run_id, _required_text(plan_id, "plan_id"), _required_text(task_id, "task_id"),
            _json(list(scope)), _required_text(session_id, "session_id"),
            _required_text(user_id, "user_id"), status, max_workers,
            _json(policy or {}), 1, "", now, now,
        )
        with self.store.transaction() as connection:
            existing = connection.execute(
                f"SELECT run_id FROM orchestrator_runs WHERE task_id = ? "
                f"AND status IN ({placeholders}) LIMIT 1",
                (task_id, *active_statuses),
            ).fetchone()
            if existing is not None:
                raise StateConflict("task already has a non-terminal run")
            try:
                connection.execute(
                    "INSERT INTO orchestrator_runs "
                    "(run_id,plan_id,task_id,scope_json,session_id,user_id,status,"
                    "max_workers,policy_json,version,last_error,created_at,updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    values,
                )
            except sqlite3.IntegrityError as exc:
                raise StateConflict("run already exists") from exc
        return self.get_run(run_id)

    def find_active_run_for_task(
        self, scope: Iterable[str], task_id: str,
    ) -> dict | None:
        """Return a run that still owns or can resume work for this task."""
        statuses = tuple(sorted(NON_TERMINAL_RUN_STATUSES))
        placeholders = ",".join("?" for _ in statuses)
        with self.store.transaction() as connection:
            row = connection.execute(
                f"SELECT run_id FROM orchestrator_runs WHERE scope_json = ? "
                f"AND task_id = ? AND status IN ({placeholders}) "
                f"ORDER BY updated_at DESC LIMIT 1",
                (json.dumps(list(scope)), task_id, *statuses),
            ).fetchone()
        return self.get_run(row[0]) if row else None

    def get_run(self, run_id: str) -> dict:
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT run_id, plan_id, task_id, scope_json, session_id, user_id, status, "
                "max_workers, policy_json, version, last_error, wait_code, stall_count, "
                "progress_json, created_at, updated_at "
                "FROM orchestrator_runs WHERE run_id = ?", (run_id,),
            ).fetchone()
        if row is None:
            raise StateConflict("run not found")
        return self._run(row)

    def list_runs(self, statuses: Iterable[str] | None = None) -> list[dict]:
        status_values = list(statuses or [])
        with self.store.transaction() as connection:
            if status_values:
                placeholders = ",".join("?" for _ in status_values)
                rows = connection.execute(
                    "SELECT run_id, plan_id, task_id, scope_json, session_id, user_id, status, "
                    "max_workers, policy_json, version, last_error, wait_code, stall_count, "
                    "progress_json, created_at, updated_at "
                    f"FROM orchestrator_runs WHERE status IN ({placeholders}) "
                    "ORDER BY created_at, run_id", status_values,
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT run_id, plan_id, task_id, scope_json, session_id, user_id, status, "
                    "max_workers, policy_json, version, last_error, wait_code, stall_count, "
                    "progress_json, created_at, updated_at "
                    "FROM orchestrator_runs ORDER BY created_at, run_id"
                ).fetchall()
        return [self._run(row) for row in rows]

    def update_run_status(
        self,
        run_id: str,
        expected_status: str | Iterable[str],
        status: str,
        *,
        last_error: str | None = None,
        wait_code: str | None = None,
        policy_patch: dict | None = None,
    ) -> dict:
        if status not in RUN_STATUSES:
            raise ValueError("Invalid run status")
        expected = {expected_status} if isinstance(expected_status, str) else set(expected_status)
        unchanged = False
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT status, version, last_error, wait_code, policy_json "
                "FROM orchestrator_runs WHERE run_id = ?", (run_id,),
            ).fetchone()
            if row is None:
                raise StateConflict("run not found")
            if row[0] not in expected:
                raise StateConflict(f"run state changed: expected {sorted(expected)}, got {row[0]}")
            next_error = row[2] if last_error is None else (
                _required_text(last_error, "last_error", 4000) if last_error else ""
            )
            next_wait_code = (
                (row[3] if wait_code is None else wait_code.strip())
                if status == "waiting_user" else ""
            )
            if (row[0] == status and row[2] == next_error and row[3] == next_wait_code
                    and not policy_patch):
                unchanged = True
            else:
                assignments = (
                    "status = ?, version = version + 1, updated_at = ?, "
                    "last_error = ?, wait_code = ?"
                )
                params: list[object] = [
                    status, _now(), next_error, next_wait_code,
                ]
                if policy_patch:
                    assignments += ", policy_json = ?"
                    params.append(_json({**_loads(row[4], {}), **policy_patch}))
                params.append(run_id)
                connection.execute(
                    f"UPDATE orchestrator_runs SET {assignments} WHERE run_id = ?", params,
                )
        if unchanged:
            return self.get_run(run_id)
        return self.get_run(run_id)

    def update_run_progress(
        self,
        run_id: str,
        *,
        progress: dict,
        stall_count: int,
    ) -> dict:
        if type(stall_count) is not int or stall_count < 0:
            raise ValueError("stall_count must be a non-negative integer")
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT progress_json, stall_count FROM orchestrator_runs "
                "WHERE run_id = ?", (run_id,),
            ).fetchone()
            if row is None:
                raise StateConflict("run not found")
            serialized = _json(progress, limit=32_000)
            if row[0] != serialized or row[1] != stall_count:
                connection.execute(
                    "UPDATE orchestrator_runs SET progress_json = ?, stall_count = ?, "
                    "updated_at = ? WHERE run_id = ?",
                    (serialized, stall_count, _now(), run_id),
                )
        return self.get_run(run_id)

    def update_run_policy(
        self,
        run_id: str,
        *,
        patch: dict,
        allowed_statuses: Iterable[str],
    ) -> dict:
        if not isinstance(patch, dict) or not patch:
            raise ValueError("policy patch is required")
        allowed = set(allowed_statuses)
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT status, policy_json FROM orchestrator_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise StateConflict("run not found")
            if row[0] not in allowed:
                raise StateConflict(f"run policy cannot change while {row[0]}")
            policy = _loads(row[1], {})
            updated = {**policy, **patch}
            if updated != policy:
                connection.execute(
                    "UPDATE orchestrator_runs SET policy_json = ?, version = version + 1, "
                    "updated_at = ? WHERE run_id = ?",
                    (_json(updated), _now(), run_id),
                )
        return self.get_run(run_id)

    def recover_failed_run(self, run_id: str) -> tuple[dict, list[str]]:
        reset_attempts: list[str] = []
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT status FROM orchestrator_runs WHERE run_id = ?", (run_id,),
            ).fetchone()
            if row is None:
                raise StateConflict("run not found")
            if row[0] != "failed":
                raise StateConflict("only failed runs can be recovered")
            rows = connection.execute(
                "SELECT attempt_id, status FROM dispatch_attempts "
                "WHERE run_id = ? AND status IN ('reserved', 'sent', 'started')",
                (run_id,),
            ).fetchall()
            now = _now()
            for attempt_id, _status in rows:
                reset_attempts.append(attempt_id)
                connection.execute(
                    "UPDATE dispatch_attempts SET status = 'unknown', reason = ?, "
                    "updated_at = ? WHERE attempt_id = ?",
                    ("run recovered before delivery confirmation", now, attempt_id),
                )
            connection.execute(
                "UPDATE orchestrator_runs SET status = 'paused', last_error = '', "
                "version = version + 1, updated_at = ? WHERE run_id = ?",
                (now, run_id),
            )
        return self.get_run(run_id), reset_attempts

    def create_worker_session(
        self,
        *,
        run_id: str,
        item_id: str = "",
        source: str,
        adapter: str = "",
        session_id: str,
        model_id: str = "",
        worktree_id: str = "",
        status: str = "ready",
        worker_id: str = "",
    ) -> dict:
        worker_id = worker_id or "worker-" + uuid.uuid4().hex
        now = _now()
        with self.store.transaction() as connection:
            connection.execute(
                "INSERT INTO worker_sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(source, session_id) DO UPDATE SET "
                "run_id = excluded.run_id, item_id = excluded.item_id, "
                "adapter = excluded.adapter, model_id = excluded.model_id, "
                "worktree_id = excluded.worktree_id, status = excluded.status, "
                "last_seen_at = excluded.last_seen_at, updated_at = excluded.updated_at",
                (
                    worker_id, _required_text(run_id, "run_id"), item_id,
                    _required_text(source, "source"), adapter,
                    _required_text(session_id, "session_id"), model_id, worktree_id,
                    status, now, now, now,
                ),
            )
            row = connection.execute(
                "SELECT worker_id, run_id, item_id, source, adapter, session_id, model_id, "
                "worktree_id, status, last_seen_at, created_at, updated_at "
                "FROM worker_sessions WHERE source = ? AND session_id = ?",
                (source, session_id),
            ).fetchone()
        if row is None:
            raise StateConflict("worker session could not be saved")
        return self._worker(row)

    def get_worker_session(self, worker_id: str) -> dict:
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT worker_id, run_id, item_id, source, adapter, session_id, model_id, "
                "worktree_id, status, last_seen_at, created_at, updated_at "
                "FROM worker_sessions WHERE worker_id = ?", (worker_id,),
            ).fetchone()
        if row is None:
            raise StateConflict("worker session not found")
        return self._worker(row)

    def find_worker_session(
        self, run_id: str, item_id: str | None, statuses: Iterable[str] | None = None,
    ) -> dict | None:
        status_values = list(statuses or [])
        where = ["run_id = ?"]
        params = [run_id]
        if item_id is None:
            where.append("worktree_id = ''")
        else:
            where.append("item_id = ?")
            params.append(item_id)
        if status_values:
            placeholders = ",".join("?" for _ in status_values)
            where.append(f"status IN ({placeholders})")
            params.extend(status_values)
        conditions = " AND ".join(where)
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT worker_id, run_id, item_id, source, adapter, session_id, model_id, "
                "worktree_id, status, last_seen_at, created_at, updated_at "
                f"FROM worker_sessions WHERE {conditions} ORDER BY updated_at DESC LIMIT 1",
                params,
            ).fetchone()
        return self._worker(row) if row is not None else None

    def update_worker_session(
        self, worker_id: str, *, status: str, item_id: str | None = None,
        worktree_id: str | None = None,
    ) -> dict:
        fields = ["status = ?", "last_seen_at = ?", "updated_at = ?"]
        now = _now()
        params: list[object] = [status, now, now]
        if item_id is not None:
            fields.append("item_id = ?")
            params.append(item_id)
        if worktree_id is not None:
            fields.append("worktree_id = ?")
            params.append(worktree_id)
        params.append(worker_id)
        with self.store.transaction() as connection:
            cursor = connection.execute(
                f"UPDATE worker_sessions SET {', '.join(fields)} WHERE worker_id = ?", params,
            )
            if cursor.rowcount != 1:
                raise StateConflict("worker session not found")
        return self.get_worker_session(worker_id)

    def save_worktree_record(self, record: dict) -> dict:
        saved = dict(record)
        worktree_id = _required_text(saved.get("id"), "worktree_id")
        state = str(saved.get("state") or "")
        if state not in WORKTREE_STATES:
            raise ValueError("Invalid worktree state")
        now = _now()
        saved["lease_count"] = len(saved.get("leases", []))
        saved["updated_at"] = now
        saved.setdefault("created_at", now)
        with self.store.transaction() as connection:
            connection.execute(
                "INSERT INTO worktrees VALUES (?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(worktree_id) DO UPDATE SET "
                "repo_root=excluded.repo_root, path=excluded.path, branch=excluded.branch, "
                "base_ref=excluded.base_ref, base_commit=excluded.base_commit, "
                "state=excluded.state, owner=excluded.owner, lease_count=excluded.lease_count, "
                "record_json=excluded.record_json, updated_at=excluded.updated_at",
                (
                    worktree_id, str(saved.get("repo_root") or ""),
                    _required_text(saved.get("path"), "worktree path"),
                    _required_text(saved.get("branch"), "branch"),
                    _required_text(saved.get("base_ref"), "base_ref"),
                    _required_text(saved.get("base_commit"), "base_commit"),
                    state, _required_text(saved.get("owner"), "owner"),
                    saved["lease_count"], _json(saved, limit=128_000),
                    saved["created_at"], now,
                ),
            )
        return saved

    def get_worktree(self, worktree_id: str) -> dict:
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT record_json FROM worktrees WHERE worktree_id = ?", (worktree_id,),
            ).fetchone()
        if row is None:
            raise StateConflict("worktree not found")
        return _loads(row[0], {})

    def list_worktrees(self, states: Iterable[str] | None = None) -> list[dict]:
        state_values = list(states or [])
        with self.store.transaction() as connection:
            if state_values:
                placeholders = ",".join("?" for _ in state_values)
                rows = connection.execute(
                    f"SELECT record_json FROM worktrees WHERE state IN ({placeholders}) "
                    "ORDER BY created_at, worktree_id", state_values,
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT record_json FROM worktrees ORDER BY created_at, worktree_id"
                ).fetchall()
        return [_loads(row[0], {}) for row in rows]

    def lease_worktree(self, worktree_id: str, item_id: str, mode: str) -> dict:
        if mode not in {"read", "write"}:
            raise ValueError("lease mode must be read or write")
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT record_json FROM worktrees WHERE worktree_id = ?", (worktree_id,),
            ).fetchone()
            if row is None:
                raise StateConflict("worktree not found")
            record = _loads(row[0], {})
            if record.get("state") in {"deleted", "cleanup_pending", "failed"}:
                raise StateConflict("worktree is not available for leasing")
            leases = list(record.get("leases", []))
            existing = next((lease for lease in leases if lease.get("item_id") == item_id), None)
            if existing:
                if existing.get("mode") != mode:
                    raise StateConflict("item already has a different lease mode")
                return record
            if mode == "write" and leases:
                raise StateConflict("worktree already has an active lease")
            if mode == "read" and any(lease.get("mode") == "write" for lease in leases):
                raise StateConflict("worktree is write-leased")
            leases.append({"item_id": item_id, "mode": mode, "leased_at": _now()})
            record["leases"] = leases
            record["lease_count"] = len(leases)
            record["state"] = "leased"
            self._update_worktree_tx(connection, record)
        return record

    def release_worktree_lease(self, worktree_id: str, item_id: str) -> dict:
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT record_json FROM worktrees WHERE worktree_id = ?", (worktree_id,),
            ).fetchone()
            if row is None:
                raise StateConflict("worktree not found")
            record = _loads(row[0], {})
            leases = list(record.get("leases", []))
            remaining = [lease for lease in leases if lease.get("item_id") != item_id]
            if len(remaining) == len(leases):
                raise StateConflict("lease does not exist")
            record["leases"] = remaining
            record["lease_count"] = len(remaining)
            if not remaining and record.get("state") in {"leased", "in_use"}:
                record["state"] = "ready"
            self._update_worktree_tx(connection, record)
        return record

    def _update_worktree_tx(self, connection: sqlite3.Connection, record: dict) -> None:
        record["lease_count"] = len(record.get("leases", []))
        record["updated_at"] = _now()
        connection.execute(
            "UPDATE worktrees SET state = ?, lease_count = ?, record_json = ?, updated_at = ? "
            "WHERE worktree_id = ?",
            (
                record["state"], record["lease_count"], _json(record, limit=128_000),
                record["updated_at"], record["id"],
            ),
        )

    def claim_dispatch(
        self,
        *,
        run_id: str,
        item_id: str,
        idempotency_key: str,
        worker_id: str = "",
        source: str = "",
        session_id: str = "",
        resources: Iterable[str] | None = None,
        attempt_number: int | None = None,
        reason: str = "",
    ) -> dict:
        attempt, _ = self.claim_dispatch_once(
            run_id=run_id,
            item_id=item_id,
            idempotency_key=idempotency_key,
            worker_id=worker_id,
            source=source,
            session_id=session_id,
            resources=resources,
            attempt_number=attempt_number,
            reason=reason,
        )
        return attempt

    def claim_dispatch_once(
        self,
        *,
        run_id: str,
        item_id: str,
        idempotency_key: str,
        worker_id: str = "",
        source: str = "",
        session_id: str = "",
        resources: Iterable[str] | None = None,
        attempt_number: int | None = None,
        reason: str = "",
    ) -> tuple[dict, bool]:
        idempotency_key = _required_text(idempotency_key, "idempotency_key", 400)
        resource_values = list(resources or [])
        with self.store.transaction() as connection:
            existing = connection.execute(
                "SELECT attempt_id, run_id, item_id, worker_id, source, session_id, "
                "idempotency_key, status, turn_id, attempt_number, resources_json, reason, "
                "result_json, dispatched_at, created_at, updated_at FROM dispatch_attempts "
                "WHERE idempotency_key = ?", (idempotency_key,),
            ).fetchone()
            if existing is not None:
                return self._attempt(existing), False
            active = connection.execute(
                "SELECT attempt_id FROM dispatch_attempts WHERE item_id = ? AND status IN "
                "('reserved','sent','started','result_ready')", (item_id,),
            ).fetchone()
            if active is not None:
                raise DispatchConflict("item already has an active dispatch attempt")
            for resource in resource_values:
                if resource.startswith("checkout:") and self._checkout_busy(connection, resource):
                    raise DispatchConflict("another Worker is using the project directory")
            if attempt_number is None:
                row = connection.execute(
                    "SELECT COALESCE(MAX(attempt_number), 0) FROM dispatch_attempts "
                    "WHERE item_id = ?", (item_id,),
                ).fetchone()
                attempt_number = int(row[0]) + 1
            if type(attempt_number) is not int or attempt_number < 1:
                raise ValueError("attempt_number must be positive")
            attempt_id = "attempt-" + uuid.uuid4().hex
            now = _now()
            connection.execute(
                "INSERT INTO dispatch_attempts (attempt_id, run_id, item_id, worker_id, "
                "source, session_id, idempotency_key, status, turn_id, attempt_number, "
                "resources_json, reason, result_json, dispatched_at, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    attempt_id, _required_text(run_id, "run_id"), _required_text(item_id, "item_id"),
                    worker_id, source, session_id, idempotency_key, "reserved", "",
                    attempt_number, _json(resource_values), reason, "{}", "", now, now,
                ),
            )
        return self.get_dispatch(attempt_id), True

    @staticmethod
    def _checkout_busy(connection: sqlite3.Connection, resource: str) -> bool:
        return connection.execute(
            "SELECT 1 FROM dispatch_attempts, json_each(resources_json) "
            "WHERE json_each.value = ? AND status IN "
            "('reserved','sent','started','result_ready') LIMIT 1", (resource,),
        ).fetchone() is not None

    def checkout_busy(self, checkout: str) -> bool:
        with self.store.transaction() as connection:
            return self._checkout_busy(connection, f"checkout:{checkout}")

    def get_dispatch(self, attempt_id: str) -> dict:
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT attempt_id, run_id, item_id, worker_id, source, session_id, "
                "idempotency_key, status, turn_id, attempt_number, resources_json, reason, "
                "result_json, dispatched_at, created_at, updated_at FROM dispatch_attempts "
                "WHERE attempt_id = ?", (attempt_id,),
            ).fetchone()
        if row is None:
            raise StateConflict("dispatch attempt not found")
        return self._attempt(row)

    def bind_dispatch_worker(
        self,
        attempt_id: str,
        *,
        worker_id: str,
        source: str,
        session_id: str,
    ) -> dict:
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT status FROM dispatch_attempts WHERE attempt_id = ?", (attempt_id,),
            ).fetchone()
            if row is None:
                raise StateConflict("dispatch attempt not found")
            if row[0] not in {"reserved", "sent", "started", "result_ready"}:
                raise StateConflict("dispatch attempt is not active")
            connection.execute(
                "UPDATE dispatch_attempts SET worker_id = ?, source = ?, session_id = ?, "
                "updated_at = ? WHERE attempt_id = ?",
                (worker_id, source, session_id, _now(), attempt_id),
            )
        return self.get_dispatch(attempt_id)

    def list_attempts(self, run_id: str) -> list[dict]:
        with self.store.transaction() as connection:
            rows = connection.execute(
                "SELECT attempt_id, run_id, item_id, worker_id, source, session_id, "
                "idempotency_key, status, turn_id, attempt_number, resources_json, reason, "
                "result_json, dispatched_at, created_at, updated_at FROM dispatch_attempts "
                "WHERE run_id = ? ORDER BY created_at, attempt_number, attempt_id", (run_id,),
            ).fetchall()
        return [self._attempt(row) for row in rows]

    def list_active_attempts(self, run_id: str) -> list[dict]:
        return [
            attempt for attempt in self.list_attempts(run_id)
            if attempt["status"] in ACTIVE_ATTEMPT_STATUSES
        ]

    def list_reconcilable_attempts(self, run_id: str) -> list[dict]:
        attempts = []
        for attempt in self.list_attempts(run_id):
            result = attempt.get("result") or {}
            if (
                attempt["status"] == "unknown"
                and attempt.get("worker_id")
                and attempt.get("session_id")
                and result.get("request_text")
                and (
                    result.get("sent_turn_id")
                    or result.get("client_user_message_id")
                )
            ):
                attempts.append(attempt)
        return attempts

    def cancel_active_attempts(self, run_id: str, reason: str = "") -> list[dict]:
        """Stop observing live attempts when the operator cancels the run."""
        now = _now()
        with self.store.transaction() as connection:
            rows = connection.execute(
                "SELECT attempt_id FROM dispatch_attempts WHERE run_id = ? "
                "AND status IN ('reserved', 'sent', 'started', 'result_ready')",
                (run_id,),
            ).fetchall()
            for (attempt_id,) in rows:
                connection.execute(
                    "UPDATE dispatch_attempts SET status = 'cancelled', reason = ?, "
                    "updated_at = ? WHERE attempt_id = ?",
                    (reason[:2000], now, attempt_id),
                )
            connection.execute(
                "UPDATE worker_sessions SET status = 'cancelled', updated_at = ? "
                "WHERE run_id = ? AND status IN ('running', 'result_ready')",
                (now, run_id),
            )
        return [self.get_dispatch(attempt_id) for (attempt_id,) in rows]

    def observe_dispatch(
        self,
        attempt_id: str,
        status: str,
        *,
        turn_id: str | None = None,
        reason: str = "",
        result: dict | None = None,
    ) -> dict:
        if status not in ATTEMPT_STATUSES:
            raise ValueError("Invalid dispatch status")
        unchanged = False
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT status, turn_id, reason, result_json, dispatched_at, updated_at "
                "FROM dispatch_attempts "
                "WHERE attempt_id = ?", (attempt_id,),
            ).fetchone()
            if row is None:
                raise StateConflict("dispatch attempt not found")
            current = row[0]
            dispatched_at = row[4]
            if current == status:
                unchanged = True
                update_turn = row[1] if turn_id is None else turn_id
                update_reason = reason or row[2]
                update_result = row[3] if result is None else _json(result)
                if status == "sent" and not row[4]:
                    dispatched_at = _now()
                if (update_turn != row[1] or update_reason != row[2]
                        or update_result != row[3] or dispatched_at != row[4]):
                    connection.execute(
                        "UPDATE dispatch_attempts SET turn_id = ?, reason = ?, "
                        "result_json = ?, dispatched_at = ?, updated_at = ? "
                        "WHERE attempt_id = ?",
                        (
                            update_turn, update_reason, update_result, dispatched_at,
                            _now(), attempt_id,
                        ),
                    )
            elif status not in ATTEMPT_TRANSITIONS.get(current, set()):
                raise StateConflict(f"invalid dispatch transition: {current} -> {status}")
            else:
                update_turn = row[1] if turn_id is None else turn_id
                update_reason = reason or row[2]
                update_result = row[3] if result is None else _json(result)
                if status == "sent" and not row[4]:
                    dispatched_at = _now()
                connection.execute(
                    "UPDATE dispatch_attempts SET status = ?, turn_id = ?, reason = ?, "
                    "result_json = ?, dispatched_at = ?, updated_at = ? WHERE attempt_id = ?",
                    (
                        status, update_turn, update_reason, update_result,
                        dispatched_at, _now(), attempt_id,
                    ),
                )
        if unchanged:
            return self.get_dispatch(attempt_id)
        return self.get_dispatch(attempt_id)

    def create_approval(
        self,
        *,
        run_id: str,
        item_id: str,
        risk_level: str,
        request: dict,
        approval_id: str = "",
    ) -> dict:
        approval_id = approval_id or "approval-" + uuid.uuid4().hex
        now = _now()
        with self.store.transaction() as connection:
            connection.execute(
                "INSERT INTO approvals VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    approval_id, run_id, item_id, risk_level, _json(request), "pending", "",
                    now, "",
                ),
            )
        return self.get_approval(approval_id)

    def get_approval(self, approval_id: str) -> dict:
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT approval_id, run_id, item_id, risk_level, request_json, status, "
                "decision, created_at, resolved_at FROM approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
        if row is None:
            raise StateConflict("approval not found")
        return {
            "approval_id": row[0], "run_id": row[1], "item_id": row[2],
            "risk_level": row[3], "request": _loads(row[4], {}), "status": row[5],
            "decision": row[6], "created_at": row[7], "resolved_at": row[8],
        }

    def get_pending_approval(self, run_id: str, item_id: str) -> dict | None:
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT approval_id FROM approvals WHERE run_id = ? AND item_id = ? "
                "AND status = 'pending' ORDER BY created_at DESC LIMIT 1",
                (run_id, item_id),
            ).fetchone()
        if row is None:
            return None
        return self.get_approval(row[0])

    def create_merge_job(
        self,
        *,
        run_id: str,
        item_id: str,
        branch: str,
        target_branch: str,
        status: str = "pending",
        merge_job_id: str = "",
    ) -> dict:
        merge_job_id = merge_job_id or "merge-" + uuid.uuid4().hex
        now = _now()
        with self.store.transaction() as connection:
            connection.execute(
                "INSERT INTO merge_jobs VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    merge_job_id, run_id, item_id, branch, target_branch, status, "", "",
                    now, now,
                ),
            )
        return self.get_merge_job(merge_job_id)

    def get_merge_job(self, merge_job_id: str) -> dict:
        with self.store.transaction() as connection:
            row = connection.execute(
                "SELECT merge_job_id, run_id, item_id, branch, target_branch, status, "
                "merge_commit, evidence_ref, created_at, updated_at FROM merge_jobs "
                "WHERE merge_job_id = ?", (merge_job_id,),
            ).fetchone()
        if row is None:
            raise StateConflict("merge job not found")
        return {
            "merge_job_id": row[0], "run_id": row[1], "item_id": row[2], "branch": row[3],
            "target_branch": row[4], "status": row[5], "merge_commit": row[6],
            "evidence_ref": row[7], "created_at": row[8], "updated_at": row[9],
        }

    def record_event(
        self,
        run_id: str,
        event_type: str,
        *,
        worktree_id: str = "",
        item_id: str = "",
        source_ref: str = "",
        payload: dict | None = None,
    ) -> dict:
        now = _now()
        with self.store.transaction() as connection:
            cursor = connection.execute(
                "INSERT INTO orchestrator_events "
                "(run_id, worktree_id, item_id, event_type, source_ref, payload_json, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    run_id, worktree_id, item_id, _required_text(event_type, "event_type"),
                    source_ref, _json(payload or {}, limit=32_000), now,
                ),
            )
            event_id = int(cursor.lastrowid)
            row = connection.execute(
                "SELECT event_id, run_id, worktree_id, item_id, event_type, source_ref, "
                "payload_json, created_at FROM orchestrator_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
        return self._event(row)

    def record_event_once(
        self,
        run_id: str,
        event_type: str,
        *,
        request_id: str,
        worktree_id: str = "",
        item_id: str = "",
        source_ref: str = "",
        payload: dict | None = None,
    ) -> dict:
        """Insert a stage event once for a run/request pair."""
        marker = ":".join((run_id, event_type, request_id))
        marker_kind = hashlib.sha256(
            json.dumps("orchestrator_event_once").encode()
        ).hexdigest()
        marker_identity = hashlib.sha256(
            json.dumps(["orchestrator_event_once", marker], ensure_ascii=False).encode()
        ).hexdigest()
        now = _now()
        with self.store.transaction() as connection:
            existing = connection.execute(
                "SELECT document FROM records WHERE identity = ?", (marker_identity,),
            ).fetchone()
            if existing is not None:
                event_id = json.loads(existing[0]).get("event_id")
                row = connection.execute(
                    "SELECT event_id, run_id, worktree_id, item_id, event_type, "
                    "source_ref, payload_json, created_at FROM orchestrator_events "
                    "WHERE event_id = ?", (event_id,),
                ).fetchone()
                if row is not None:
                    return self._event(row)
            cursor = connection.execute(
                "INSERT INTO orchestrator_events "
                "(run_id, worktree_id, item_id, event_type, source_ref, payload_json, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    run_id, worktree_id, item_id, _required_text(event_type, "event_type"),
                    source_ref, _json(payload or {}, limit=32_000), now,
                ),
            )
            event_id = int(cursor.lastrowid)
            connection.execute(
                "INSERT INTO records VALUES (?, ?, ?)",
                (marker_identity, marker_kind, json.dumps({"event_id": event_id})),
            )
            row = connection.execute(
                "SELECT event_id, run_id, worktree_id, item_id, event_type, source_ref, "
                "payload_json, created_at FROM orchestrator_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
        return self._event(row)

    def list_events(self, run_id: str, limit: int = 500) -> list[dict]:
        if type(limit) is not int or limit < 1 or limit > 10_000:
            raise ValueError("limit must be between 1 and 10000")
        with self.store.transaction() as connection:
            rows = connection.execute(
                "SELECT event_id, run_id, worktree_id, item_id, event_type, source_ref, "
                "payload_json, created_at FROM orchestrator_events WHERE run_id = ? "
                "ORDER BY event_id LIMIT ?", (run_id, limit),
            ).fetchall()
        return [self._event(row) for row in rows]


class PersistentWorktreeRegistry:
    """Adapter from WorktreeManager's registry protocol to durable SQLite rows."""

    def __init__(self, store: OrchestratorStore) -> None:
        self.store = store

    def save(self, record: dict) -> dict:
        return self.store.save_worktree_record(record)

    def get(self, worktree_id: str) -> dict | None:
        try:
            return self.store.get_worktree(worktree_id)
        except StateConflict:
            return None

    def lease(self, worktree_id: str, item_id: str, mode: str) -> dict:
        return self.store.lease_worktree(worktree_id, item_id, mode)

    def release(self, worktree_id: str, item_id: str) -> dict:
        return self.store.release_worktree_lease(worktree_id, item_id)
