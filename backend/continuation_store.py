"""Private, lazy SQLite persistence for continuation ledgers and delivery records."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import sqlite3
import stat
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Callable, Iterator


class PlanConflict(ValueError):
    """The caller's ledger version is stale."""


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


class ContinuationStore:
    def __init__(self, path: Path | Callable[[], Path] | None = None) -> None:
        self._path = path
        self._lock = RLock()
        self._memory: sqlite3.Connection | None = None

    def close(self) -> None:
        with self._lock:
            if self._memory is not None:
                self._memory.close()
                self._memory = None

    def __del__(self) -> None:
        if hasattr(self, "_lock"):
            self.close()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if self._path is None:
                if self._memory is None:
                    self._memory = sqlite3.connect(":memory:", check_same_thread=False)
                connection = self._memory
            else:
                path = Path(self._path() if callable(self._path) else self._path)
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
                descriptor = os.open(path, flags, 0o600)
                try:
                    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                        raise ValueError("Continuation storage must be a regular file")
                    os.fchmod(descriptor, 0o600)
                finally:
                    os.close(descriptor)
                connection = sqlite3.connect(path, timeout=30)
            try:
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS plans "
                    "(identity TEXT PRIMARY KEY, version INTEGER NOT NULL, document TEXT NOT NULL)"
                )
                connection.execute(
                    "CREATE TABLE IF NOT EXISTS records "
                    "(identity TEXT PRIMARY KEY, kind TEXT NOT NULL, document TEXT NOT NULL)"
                )
                connection.commit()
                yield connection
            finally:
                connection.rollback()
                if self._path is not None:
                    connection.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Expose one immediate transaction without leaking connection setup details."""
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except Exception:
                connection.rollback()
                raise
            else:
                connection.commit()

    def load(
        self, scope: tuple[str, ...], session_id: str, user_id: str = "default",
    ) -> dict:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT document FROM plans WHERE identity = ?",
                (_digest([scope, session_id, user_id]),),
            ).fetchone()
        return json.loads(row[0]) if row else {"version": 0, "active_task_id": "", "tasks": []}

    @staticmethod
    def _preserve(previous: dict, document: dict) -> None:
        """Even a buggy caller cannot silently drop retained task or item records."""
        tasks = document.get("tasks")
        if not isinstance(tasks, list) or any(not isinstance(task, dict) for task in tasks):
            raise ValueError("Invalid task ledger")
        ids = [task.get("id") for task in tasks]
        if any(not isinstance(value, str) or not value for value in ids):
            raise ValueError("Task IDs are required")
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate task IDs")
        indexed = {task["id"]: task for task in tasks}
        for task in tasks:
            items = task.get("items", [])
            if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                raise ValueError("Invalid task items")
            item_ids = [item.get("id") for item in items]
            if any(not isinstance(value, str) or not value for value in item_ids):
                raise ValueError("Item IDs are required")
            if len(item_ids) != len(set(item_ids)):
                raise ValueError("Duplicate item IDs")
        for task in previous.get("tasks", []):
            replacement = indexed.get(task["id"])
            if replacement is None:
                raise ValueError("Stored tasks must be retained")
            for field in (
                "stage_gate", "stage_gate_history", "stage_entry", "stage_history",
                "stage_graph_version", "plan_revision", "plan_revisions",
            ):
                if field in task and field not in replacement:
                    raise ValueError(f"Stored task field must be retained: {field}")
            for history_field in (
                "stage_history", "stage_gate_history", "plan_revisions",
            ):
                if history_field in task:
                    old_history = task.get(history_field, [])
                    new_history = replacement.get(history_field, [])
                    if any(value not in new_history for value in old_history):
                        raise ValueError(f"Stored {history_field} must be retained")
            old_revision = task.get("plan_revision", 0)
            new_revision = replacement.get("plan_revision", 0)
            if type(old_revision) is int and (
                type(new_revision) is not int or new_revision < old_revision
            ):
                raise ValueError("Stored plan revision must not decrease")
            retained = {item["id"]: item for item in replacement.get("items", [])}
            for item in task.get("items", []):
                updated = retained.get(item["id"])
                if updated is None:
                    raise ValueError("Stored items must be retained")
                if not item.keys() <= updated.keys():
                    raise ValueError("Stored item fields must be retained")
                for field in ("evidence", "history"):
                    if any(value not in updated.get(field, []) for value in item.get(field, [])):
                        raise ValueError("Stored item evidence and history must be retained")
                if "added_plan_revision" in item:
                    if updated.get("added_plan_revision") != item["added_plan_revision"]:
                        raise ValueError("Stored item added revision must not change")
                if "last_plan_revision" in item:
                    old = item["last_plan_revision"]
                    new = updated.get("last_plan_revision", 0)
                    if type(old) is int and (type(new) is not int or new < old):
                        raise ValueError("Stored item last revision must not decrease")

    def save(
        self, scope: tuple[str, ...], session_id: str, document: dict,
        expected_version: int, user_id: str = "default",
    ) -> dict:
        identity = _digest([scope, session_id, user_id])
        result = copy.deepcopy(document)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT version, document FROM plans WHERE identity = ?", (identity,),
            ).fetchone()
            version = row[0] if row else 0
            if type(expected_version) is not int or expected_version != version:
                raise PlanConflict("Plan changed; reload before updating")
            self._preserve(json.loads(row[1]) if row else {}, result)
            result["version"] = version + 1
            connection.execute(
                "INSERT INTO plans VALUES (?, ?, ?) ON CONFLICT(identity) DO UPDATE SET "
                "version = excluded.version, document = excluded.document",
                (identity, result["version"], json.dumps(result, ensure_ascii=False)),
            )
            connection.commit()
        return result

    def put_record(self, kind: str, record_id: str, value: dict) -> None:
        # Records are retained indefinitely; unfinished deliveries must never expire by age.
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO records VALUES (?, ?, ?) ON CONFLICT(identity) DO UPDATE SET "
                "document = excluded.document",
                (_digest([kind, record_id]), _digest(kind), json.dumps(value, ensure_ascii=False)),
            )
            connection.commit()

    def get_record(self, kind: str, record_id: str) -> dict | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT document FROM records WHERE identity = ?", (_digest([kind, record_id]),),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def list_records(self, kind: str) -> list[dict]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT document FROM records WHERE kind = ? ORDER BY rowid", (_digest(kind),),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]
