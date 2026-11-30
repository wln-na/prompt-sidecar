"""Deterministic orchestrator state machine driven by an external loop."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Protocol

from continuation_plan import PlanManager, selectable_items
from orchestrator_policy import PolicyEngine
from orchestrator_store import (
    DispatchConflict,
    OrchestratorStore,
    StateConflict,
)


TERMINAL_ITEM_STATUSES = {"completed", "cancelled", "superseded", "skipped"}
DISPATCH_BIND_GRACE_SECONDS = 180


def _attempt_age_seconds(attempt: dict) -> float:
    try:
        created = datetime.fromisoformat(str(attempt.get("created_at") or ""))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - created).total_seconds())
    except (TypeError, ValueError):
        return 0.0


class Dispatcher(Protocol):
    def resources(self, run: dict, task: dict, item: dict) -> list[str]: ...

    def prepare(self, run: dict, task: dict, item: dict) -> dict: ...

    def send(
        self, run: dict, task: dict, item: dict, worker: dict, attempt: dict,
    ) -> dict: ...

    def observe(
        self, run: dict, task: dict, item: dict, worker: dict, attempt: dict,
    ) -> dict: ...


@dataclass
class RunTickResult:
    run_id: str
    status: str
    dispatched: int = 0
    observed: int = 0
    exceptions: int = 0
    completed: bool = False


@dataclass
class TickResult:
    runs: list[RunTickResult] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return any(
            result.dispatched or result.observed or result.exceptions or result.completed
            for result in self.runs
        )


def _task(ledger: dict, task_id: str) -> dict:
    task = next((value for value in ledger.get("tasks", []) if value.get("id") == task_id), None)
    if task is None:
        raise ValueError("Scheduler task is missing from the plan ledger")
    return task


def _item(task: dict, item_id: str) -> dict:
    item = next((value for value in task.get("items", []) if value.get("id") == item_id), None)
    if item is None:
        raise ValueError("Scheduler item is missing from the plan ledger")
    return item


class OrchestratorScheduler:
    """Advance runs with one re-entrant ``tick`` and no sleeping inside it."""

    def __init__(
        self,
        store: OrchestratorStore,
        plans: PlanManager,
        *,
        dispatcher: Dispatcher,
        policy: Callable[[dict, dict, dict], dict] | None = None,
    ) -> None:
        self.store = store
        self.plans = plans
        self.dispatcher = dispatcher
        self.policy = policy or self._default_policy

    @staticmethod
    def _default_policy(run: dict, task: dict, item: dict) -> dict:
        return PolicyEngine()(run, task, item)

    def start(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if run["status"] == "running":
            return run
        if run["status"] != "created":
            raise StateConflict("only created runs can start")
        self.store.record_event(run_id, "run_started")
        return self.store.update_run_status(run_id, "created", "running")

    def pause(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if run["status"] == "paused":
            return run
        if run["status"] != "running":
            raise StateConflict("only running runs can pause")
        self.store.record_event(run_id, "run_paused")
        return self.store.update_run_status(run_id, "running", "paused")

    def resume(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if run["status"] == "running":
            return run
        if run["status"] != "paused":
            raise StateConflict("only paused runs can resume")
        self.store.record_event(run_id, "run_resumed")
        return self.store.update_run_status(run_id, "paused", "running")

    def tick(self, *, run_id: str | None = None) -> TickResult:
        if run_id is not None:
            runs = [self.store.get_run(run_id)]
        else:
            runs = self.store.list_runs(["running", "paused"])
        result = TickResult()
        for run in runs:
            if run["status"] not in {"running", "paused"}:
                continue
            result.runs.append(self._tick_run(run))
        return result

    def _tick_run(self, run: dict) -> RunTickResult:
        summary = RunTickResult(run_id=run["run_id"], status=run["status"])
        try:
            ledger = self.plans.get(
                tuple(run["scope"]), run["session_id"], run["user_id"],
            )
            task = _task(ledger, run["task_id"])
        except Exception as exc:
            self.store.record_event(
                run["run_id"], "run_failed", payload={"reason": str(exc)},
            )
            failed = self.store.update_run_status(
                run["run_id"], run["status"], "failed", last_error=str(exc),
            )
            summary.status = failed["status"]
            summary.exceptions += 1
            return summary

        # Observation is allowed while paused or after restart.
        self._observe_attempts(run, task, summary)
        run = self.store.get_run(run["run_id"])
        if run["status"] == "paused":
            summary.status = run["status"]
            return summary
        if run["status"] != "running":
            summary.status = run["status"]
            return summary

        ledger = self.plans.get(
            tuple(run["scope"]), run["session_id"], run["user_id"],
        )
        task = _task(ledger, run["task_id"])

        attempts = self.store.list_attempts(run["run_id"])
        used_resources = {
            resource for attempt in attempts
            if attempt["status"] in {"reserved", "sent", "started", "result_ready"}
            for resource in attempt.get("resources", [])
        }
        attempted_items = {attempt["item_id"] for attempt in attempts}
        active_count = sum(
            attempt["status"] in {"reserved", "sent", "started", "result_ready"}
            for attempt in attempts
        )
        capacity = max(0, int(run["max_workers"]) - active_count)
        candidates = selectable_items(task, allow_parallel=True)
        for item in candidates:
            if capacity <= 0:
                break
            if item["id"] in attempted_items:
                continue
            decision = self.policy(run, task, item)
            resources = [str(value) for value in decision.get("resources", [])]
            if not decision.get("allowed", False) or decision.get("requires_approval", False):
                self._record_approval_required(run, item, decision)
                summary.exceptions += 1
                continue
            if used_resources.intersection(resources):
                continue
            ledger = self.plans.get(
                tuple(run["scope"]), run["session_id"], run["user_id"],
            )
            task = _task(ledger, run["task_id"])
            item = _item(task, item["id"])
            dispatched = self._dispatch_item(
                run, ledger, task, item, resources, summary,
            )
            if dispatched:
                capacity -= 1
                attempted_items.add(item["id"])
                used_resources.update(resources)

        self._complete_run_if_finished(run["run_id"], task, summary)
        summary.status = self.store.get_run(run["run_id"])["status"]
        return summary

    def _record_approval_required(self, run: dict, item: dict, decision: dict) -> None:
        pending = self.store.get_pending_approval(run["run_id"], item["id"])
        if pending is None:
            pending = self.store.create_approval(
                run_id=run["run_id"],
                item_id=item["id"],
                risk_level=str(decision.get("risk_level") or "L2"),
                request={
                    "title": item.get("title", ""),
                    "reason": decision.get("reason", ""),
                    "allowed": bool(decision.get("allowed", False)),
                },
            )
            self.store.record_event(
                run["run_id"], "approval_required", item_id=item["id"],
                source_ref=pending["approval_id"], payload=pending["request"],
            )

    def _dispatch_item(
        self,
        run: dict,
        ledger: dict,
        task: dict,
        item: dict,
        resources: list[str],
        summary: RunTickResult,
    ) -> bool:
        prior = [attempt for attempt in self.store.list_attempts(run["run_id"])
                 if attempt["item_id"] == item["id"]]
        attempt_number = max((attempt["attempt_number"] for attempt in prior), default=0) + 1
        idempotency_key = (
            f"{run['run_id']}:{item['id']}:{attempt_number}:{ledger.get('version', 0)}"
        )
        try:
            attempt, claimed = self.store.claim_dispatch_once(
                run_id=run["run_id"], item_id=item["id"],
                idempotency_key=idempotency_key, resources=resources,
            )
        except DispatchConflict:
            return False
        if not claimed:
            return False
        self.store.record_event(
            run["run_id"], "dispatch_reserved", item_id=item["id"],
            source_ref=attempt["attempt_id"],
            payload={"attempt_number": attempt_number, "resources": resources},
        )
        try:
            # Preparation can reject an unsupported capability before any message is sent.
            # Keep the item pending unless a prepared Worker can actually be dispatched.
            prepared = self.dispatcher.prepare(run, task, item)
            self.plans.transition(
                tuple(run["scope"]), run["session_id"], task_id=task["id"],
                item_id=item["id"], status="in_progress", user_id=run["user_id"],
                allow_parallel=True,
            )
        except Exception as exc:
            self.store.observe_dispatch(attempt["attempt_id"], "failed", reason=str(exc))
            self.store.record_event(
                run["run_id"], "dispatch_exception", item_id=item["id"],
                source_ref=attempt["attempt_id"], payload={"reason": str(exc)},
            )
            summary.exceptions += 1
            return False

        try:
            worker = self.store.create_worker_session(
                run_id=run["run_id"], item_id=item["id"],
                source=str(prepared.get("source") or ""),
                adapter=str(prepared.get("adapter") or ""),
                session_id=str(prepared.get("session_id") or ""),
                model_id=str(prepared.get("model_id") or ""),
                worktree_id=str(prepared.get("worktree_id") or ""),
                status="running",
            )
            self.store.bind_dispatch_worker(
                attempt["attempt_id"], worker_id=worker["worker_id"],
                source=worker["source"], session_id=worker["session_id"],
            )
            response = self.dispatcher.send(run, task, item, worker, attempt)
            status = str(response.get("status") or "unknown")
            if status == "sent":
                self.store.observe_dispatch(
                    attempt["attempt_id"], "sent", turn_id=str(response.get("turn_id") or ""),
                    reason=str(response.get("reason") or ""),
                    result={
                        "request_text": str(response.get("request_text") or ""),
                        "sent_turn_id": str(response.get("sent_turn_id") or ""),
                        "resume_warning": str(response.get("resume_warning") or ""),
                        "client_user_message_id": str(
                            response.get("client_user_message_id") or ""
                        ),
                    },
                )
                self.store.record_event(
                    run["run_id"], "dispatch_sent", item_id=item["id"],
                    source_ref=attempt["attempt_id"],
                    payload={
                        "turn_id": response.get("turn_id", ""),
                        "resume_warning": response.get("resume_warning", ""),
                    },
                )
                summary.dispatched += 1
                return True
            mapped = status if status in {"unknown", "failed", "exception"} else "unknown"
            self.store.observe_dispatch(
                attempt["attempt_id"], mapped,
                turn_id=str(response.get("turn_id") or ""),
                reason=str(response.get("reason") or "send result is uncertain"),
            )
            self.store.record_event(
                run["run_id"], "dispatch_exception", item_id=item["id"],
                source_ref=attempt["attempt_id"],
                payload={"status": mapped, "reason": response.get("reason", "")},
            )
            summary.exceptions += 1
            return False
        except Exception as exc:
            try:
                self.store.observe_dispatch(
                    attempt["attempt_id"], "exception", reason=str(exc),
                )
            except StateConflict:
                pass
            self.store.record_event(
                run["run_id"], "dispatch_exception", item_id=item["id"],
                source_ref=attempt["attempt_id"], payload={"reason": str(exc)},
            )
            summary.exceptions += 1
            return False

    def _observe_attempts(self, run: dict, task: dict, summary: RunTickResult) -> None:
        attempts = self.store.list_active_attempts(run["run_id"])
        attempts.extend(self.store.list_reconcilable_attempts(run["run_id"]))
        for attempt in attempts:
            if attempt["status"] == "reserved":
                if _attempt_age_seconds(attempt) < DISPATCH_BIND_GRACE_SECONDS:
                    continue
                self.store.observe_dispatch(
                    attempt["attempt_id"], "unknown",
                    reason="dispatch reservation expired before send confirmation",
                )
                self.store.record_event(
                    run["run_id"], "dispatch_exception", item_id=attempt["item_id"],
                    source_ref=attempt["attempt_id"],
                    payload={"reason": "dispatch reservation expired before send confirmation"},
                )
                summary.exceptions += 1
                continue
            item = next(
                (value for value in task.get("items", []) if value["id"] == attempt["item_id"]),
                None,
            )
            if item is None:
                self.store.observe_dispatch(
                    attempt["attempt_id"], "exception", reason="item no longer exists",
                )
                summary.exceptions += 1
                continue
            if attempt["status"] == "result_ready":
                self._apply_result(run, task, item, attempt)
                summary.observed += 1
                continue
            try:
                worker = self.store.get_worker_session(attempt["worker_id"])
                response = self.dispatcher.observe(run, task, item, worker, attempt)
            except Exception as exc:
                try:
                    self.store.observe_dispatch(
                        attempt["attempt_id"], "exception", reason=str(exc),
                    )
                except StateConflict:
                    pass
                self.store.record_event(
                    run["run_id"], "observe_exception", item_id=item["id"],
                    source_ref=attempt["attempt_id"], payload={"reason": str(exc)},
                )
                summary.exceptions += 1
                continue
            status = str(response.get("status") or "unknown")
            summary.observed += 1
            if status == "started":
                self.store.observe_dispatch(
                    attempt["attempt_id"], "started",
                    turn_id=str(response.get("turn_id") or "") or None,
                )
                continue
            if status == "result_ready":
                updated = self.store.observe_dispatch(
                    attempt["attempt_id"], "result_ready",
                    turn_id=str(response.get("turn_id") or "") or None,
                    result=response,
                )
                self._apply_result(run, task, item, updated)
                continue
            mapped = status if status in {"unknown", "failed", "exception"} else "unknown"
            self.store.observe_dispatch(
                attempt["attempt_id"], mapped,
                turn_id=str(response.get("turn_id") or "") or None,
                reason=str(response.get("reason") or "observation result is uncertain"),
            )
            self.store.record_event(
                run["run_id"], "dispatch_exception", item_id=item["id"],
                source_ref=attempt["attempt_id"],
                payload={"status": mapped, "reason": response.get("reason", "")},
            )
            summary.exceptions += 1

    def _apply_result(self, run: dict, task: dict, item: dict, attempt: dict) -> None:
        result = attempt.get("result") or {}
        evidence = str(result.get("evidence") or result.get("summary") or "").strip()
        if not evidence:
            self.store.observe_dispatch(
                attempt["attempt_id"], "exception", reason="result evidence is missing",
            )
            self.store.record_event(
                run["run_id"], "result_rejected", item_id=item["id"],
                source_ref=attempt["attempt_id"], payload={"reason": "missing evidence"},
            )
            return
        try:
            ledger = self.plans.get(
                tuple(run["scope"]), run["session_id"], run["user_id"],
            )
            task = _task(ledger, run["task_id"])
            item = _item(task, item["id"])
            if result.get("auto_accept") and result.get("item_status") == "completed":
                if item["status"] != "completed":
                    self.plans.update(
                        tuple(run["scope"]), run["session_id"],
                        expected_version=ledger["version"], task_id=task["id"],
                        action="complete", item_id=item["id"], evidence=evidence,
                        user_id=run["user_id"],
                    )
            elif item["status"] not in {"awaiting_acceptance", "completed"}:
                self.plans.transition(
                    tuple(run["scope"]), run["session_id"], task_id=task["id"],
                    item_id=item["id"], status="awaiting_acceptance",
                    evidence=evidence, user_id=run["user_id"], allow_parallel=True,
                )
            self.store.update_worker_session(
                attempt["worker_id"], status="result_ready", item_id=item["id"],
            )
        except Exception as exc:
            self.store.record_event(
                run["run_id"], "result_reconcile_failed", item_id=item["id"],
                source_ref=attempt["attempt_id"], payload={"reason": str(exc)},
            )
            return
        self.store.observe_dispatch(attempt["attempt_id"], "accepted")
        self.store.record_event(
            run["run_id"], "result_accepted", item_id=item["id"],
            source_ref=attempt["attempt_id"], payload={"evidence": evidence[:2000]},
        )

    def _complete_run_if_finished(self, run_id: str, task: dict, summary: RunTickResult) -> None:
        if self.store.list_active_attempts(run_id):
            return
        current = [
            item for item in task.get("items", [])
            if item.get("stage") == task.get("stage") and item.get("scope") == "in_scope"
        ]
        if not current or any(item.get("status") not in TERMINAL_ITEM_STATUSES for item in current):
            return
        try:
            run = self.store.update_run_status(run_id, "running", "completed")
        except StateConflict:
            return
        self.store.record_event(run_id, "run_completed")
        summary.status = run["status"]
        summary.completed = True

    def retry(self, run_id: str, item_id: str, *, reason: str) -> dict:
        if not reason.strip():
            raise ValueError("Manual retry requires a reason")
        run = self.store.get_run(run_id)
        ledger = self.plans.get(tuple(run["scope"]), run["session_id"], run["user_id"])
        task = _task(ledger, run["task_id"])
        item = _item(task, item_id)
        attempts = [attempt for attempt in self.store.list_attempts(run_id)
                    if attempt["item_id"] == item_id]
        if not attempts:
            raise StateConflict("item has no failed attempt to retry")
        if any(attempt["status"] in {"reserved", "sent", "started", "result_ready"}
               for attempt in attempts):
            raise StateConflict("active attempts cannot be retried")
        latest = max(attempts, key=lambda attempt: attempt["attempt_number"])
        if latest["status"] not in {"unknown", "failed", "exception"}:
            raise StateConflict("latest attempt is not retryable")
        decision = self.policy(run, task, item)
        if not decision.get("allowed", False) or decision.get("requires_approval", False):
            raise StateConflict("policy does not allow retry")
        resources = [str(value) for value in decision.get("resources", [])]
        attempt_number = latest["attempt_number"] + 1
        attempt, claimed = self.store.claim_dispatch_once(
            run_id=run_id, item_id=item_id,
            idempotency_key=f"{run_id}:{item_id}:retry:{attempt_number}",
            resources=resources, attempt_number=attempt_number, reason=reason,
        )
        if not claimed:
            return attempt
        self.store.record_event(
            run_id, "retry_requested", item_id=item_id, source_ref=attempt["attempt_id"],
            payload={"attempt_number": attempt_number, "reason": reason},
        )
        try:
            prepared = self.dispatcher.prepare(run, task, item)
            self.plans.transition(
                tuple(run["scope"]), run["session_id"], task_id=task["id"],
                item_id=item["id"], status="in_progress", user_id=run["user_id"],
                allow_parallel=True,
            )
            worker = self.store.create_worker_session(
                run_id=run_id, item_id=item_id,
                source=str(prepared.get("source") or ""),
                adapter=str(prepared.get("adapter") or ""),
                session_id=str(prepared.get("session_id") or ""),
                model_id=str(prepared.get("model_id") or ""),
                worktree_id=str(prepared.get("worktree_id") or ""),
                status="running",
            )
            self.store.bind_dispatch_worker(
                attempt["attempt_id"], worker_id=worker["worker_id"],
                source=worker["source"], session_id=worker["session_id"],
            )
            response = self.dispatcher.send(run, task, item, worker, attempt)
            status = str(response.get("status") or "unknown")
            if status == "sent":
                return self.store.observe_dispatch(
                    attempt["attempt_id"], "sent",
                    turn_id=str(response.get("turn_id") or ""), reason=reason,
                    result={"request_text": str(response.get("request_text") or "")},
                )
            mapped = status if status in {"unknown", "failed", "exception"} else "unknown"
            return self.store.observe_dispatch(
                attempt["attempt_id"], mapped,
                turn_id=str(response.get("turn_id") or ""), reason=reason,
            )
        except Exception as exc:
            self.store.observe_dispatch(attempt["attempt_id"], "exception", reason=str(exc))
            self.store.record_event(
                run_id, "dispatch_exception", item_id=item_id,
                source_ref=attempt["attempt_id"], payload={"reason": str(exc)},
            )
            raise
