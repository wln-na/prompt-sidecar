"""Deterministic orchestrator state machine driven by an external loop."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Protocol

from continuation_plan import (
    PlanConflict,
    PlanManager,
    next_stage,
    selectable_items,
    stage_is_complete,
)
from orchestrator_policy import PolicyEngine
from orchestrator_store import (
    DispatchConflict,
    OrchestratorStore,
    StateConflict,
)
from verification_profile import (
    default_verification_commands,
    derive_verification_profile,
    filter_verification_commands,
)


def _unapproved_item_commands(item: dict, policy: dict) -> list[list[str]]:
    if policy.get("verification_mode") == "worker" or not item.get("write_paths"):
        return []
    allowlist = policy.get("verification_allowlist") or []
    applicable, _ = filter_verification_commands(
        item.get("verification_commands") or default_verification_commands(item["write_paths"]),
        derive_verification_profile(item["write_paths"]),
    )
    return [command for command in applicable if command not in allowlist]


def pending_stage_verification_commands(task: dict, policy: dict) -> list[list[str]]:
    if not task:
        return []
    commands = []
    for item in selectable_items(
        task, allow_parallel=True, stage=task["stage"], scope="in_scope",
    ):
        for command in _unapproved_item_commands(item, policy):
            if command not in commands:
                commands.append(command)
    return commands


TERMINAL_ITEM_STATUSES = {"completed", "cancelled", "superseded", "skipped"}
DISPATCH_BIND_GRACE_SECONDS = 180
ATTEMPT_STALE_SECONDS = 300
ATTEMPT_RECOVERY_REASON = (
    "有事项的派发结果无法确认，需要人工检查或决定是否重试。"
)
APPROVAL_WAIT_REASON = "有事项等待人工批准后执行。"


def _attempt_age_seconds(attempt: dict) -> float:
    try:
        created = datetime.fromisoformat(str(attempt.get("created_at") or ""))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - created).total_seconds())
    except (TypeError, ValueError):
        return 0.0


def _attempt_dispatch_age_seconds(attempt: dict) -> float:
    value = attempt.get("dispatched_at") or attempt.get("updated_at") or attempt.get("created_at")
    try:
        created = datetime.fromisoformat(str(value or ""))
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
    blocked: int = 0
    completed: bool = False
    progress: bool = False
    stalled: bool = False


@dataclass
class TickResult:
    runs: list[RunTickResult] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return any(
            result.dispatched or result.observed or result.exceptions
            or result.blocked or result.completed
            for result in self.runs
        )

    @property
    def progress(self) -> bool:
        return any(result.progress for result in self.runs)

    @property
    def stalled(self) -> bool:
        return any(result.stalled for result in self.runs)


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
            runs = self.store.list_runs(["running", "paused", "waiting_user"])
        result = TickResult()
        for run in runs:
            if run["status"] not in {"running", "paused", "waiting_user"}:
                continue
            result.runs.append(self._tick_run(run))
        return result

    def _tick_run(self, run: dict) -> RunTickResult:
        before = self._progress_snapshot(run["run_id"])
        try:
            result = self._tick_run_inner(run)
        finally:
            self._record_tick_progress(run["run_id"], before)
        current = self.store.get_run(run["run_id"])
        after = self._progress_snapshot(run["run_id"])
        result.status = current["status"]
        result.progress = before != after
        result.stalled = not result.progress and current["status"] in {"running", "waiting_user"}
        return result

    def _tick_run_inner(self, run: dict) -> RunTickResult:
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
        if (run["status"] == "waiting_user"
                and run.get("last_error") == APPROVAL_WAIT_REASON):
            if self._requires_approval_wait(task, run, set()):
                summary.status = run["status"]
                return summary
            run = self.store.update_run_status(
                run["run_id"], "waiting_user", "running", last_error="",
            )
            self.store.record_event_once(
                run["run_id"], "run_recovered", request_id="item-approval",
                payload={"reason": "approved item is ready for dispatch"},
            )
        if (run["status"] == "waiting_user"
                and run.get("last_error") == ATTEMPT_RECOVERY_REASON):
            attempted = {
                attempt["item_id"] for attempt in self.store.list_attempts(run["run_id"])
            }
            if self._requires_attempt_recovery(run, task, attempted):
                summary.status = run["status"]
                return summary
            run = self.store.update_run_status(
                run["run_id"], "waiting_user", "running", last_error="",
            )
            self.store.record_event_once(
                run["run_id"], "run_recovered", request_id="attempt-observation",
                payload={"reason": "late attempt evidence resolved the wait"},
            )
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

        stage_entry = task.get("stage_entry") or {}
        if not stage_entry.get("approved", True):
            self._wait_for_user(
                run, task, "当前阶段尚未获得自动执行批准。",
                wait_code="stage_not_approved",
            )
            summary.status = self.store.get_run(run["run_id"])["status"]
            return summary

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
        candidates = selectable_items(
            task, allow_parallel=True, stage=task["stage"], scope="in_scope",
        )
        verification_wait = False
        for item in candidates:
            if capacity <= 0:
                break
            if item["id"] in attempted_items:
                continue
            unavailable = getattr(self.dispatcher, "unavailable_reason", None)
            unavailable_reason = (
                unavailable(run, task, item) if callable(unavailable) else ""
            )
            if unavailable_reason:
                if self._block_unavailable_item(run, item, unavailable_reason):
                    summary.blocked += 1
                attempted_items.add(item["id"])
                continue
            decision = self.policy(run, task, item)
            resources = [str(value) for value in decision.get("resources", [])]
            if not decision.get("allowed", False) or decision.get("requires_approval", False):
                self._record_approval_required(run, item, decision)
                summary.exceptions += 1
                continue
            policy = run.get("policy") or {}
            if policy.get("verification_by_stage") and _unapproved_item_commands(item, policy):
                verification_wait = True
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

        if self._requires_attempt_recovery(run, task, attempted_items):
            self._wait_for_user(
                run, task, ATTEMPT_RECOVERY_REASON,
                wait_code="ambiguous_dispatch",
            )
            summary.status = self.store.get_run(run["run_id"])["status"]
            return summary
        if self._requires_approval_wait(task, run, attempted_items):
            self._wait_for_user(
                run, task, APPROVAL_WAIT_REASON, wait_code="approval_pending",
            )
            summary.status = self.store.get_run(run["run_id"])["status"]
            return summary

        if verification_wait and not self.store.list_active_attempts(run["run_id"]):
            self._wait_for_user(
                run, task, "请审核当前阶段的验证命令。", wait_code="verification_approval",
            )
        else:
            self._complete_run_if_finished(run["run_id"], task, summary)
        summary.status = self.store.get_run(run["run_id"])["status"]
        return summary

    def _progress_snapshot(self, run_id: str) -> dict:
        try:
            run = self.store.get_run(run_id)
            ledger = self.plans.get(
                tuple(run["scope"]), run["session_id"], run["user_id"],
            )
            task = _task(ledger, run["task_id"])
            attempts = self.store.list_attempts(run_id)
            items = [
                {
                    "id": item.get("id", ""),
                    "status": item.get("status", ""),
                    "scope": item.get("scope", ""),
                    "approval_status": item.get("approval_status", ""),
                    "blocker_kind": item.get("blocker_kind", ""),
                }
                for item in task.get("items", [])
                if item.get("stage") == task.get("stage")
            ]
            return {
                "status": run["status"],
                "attempts": [
                    [attempt.get("attempt_id", ""), attempt.get("status", "")]
                    for attempt in attempts
                ],
                "plan_version": ledger.get("version", 0),
                "stage": task.get("stage", ""),
                "stage_status": task.get("stage_status", ""),
                "items": sorted(items, key=lambda item: item["id"]),
            }
        except (StateConflict, ValueError):
            return {"status": "unreadable"}

    def _record_tick_progress(self, run_id: str, before: dict) -> None:
        try:
            run = self.store.get_run(run_id)
            after = self._progress_snapshot(run_id)
            if run["status"] != "running":
                self.store.update_run_progress(run_id, progress=after, stall_count=0)
                return
            if before != after:
                self.store.update_run_progress(run_id, progress=after, stall_count=0)
                return
            stall_count = int(run.get("stall_count", 0)) + 1
            active = sum(
                attempt.get("status") in {"reserved", "sent", "started", "result_ready"}
                for attempt in self.store.list_attempts(run_id)
            )
            if stall_count >= 3 and active == 0:
                policy = run.get("policy") or {}
                checkout = policy.get("repo_root")
                if policy.get("worker_mode") == "shared" and checkout:
                    if self.store.checkout_busy(checkout):
                        return
                wait_code = self._progress_wait_code(run)
                self.store.record_event_once(
                    run_id, "run_stalled",
                    request_id=f"stalled:{wait_code}:{run.get('plan_id', '')}",
                    payload={
                        "wait_code": wait_code,
                        "stall_count": stall_count,
                        "snapshot": after,
                    },
                )
                self._wait_for_user(
                    run, {}, "运行连续三轮没有进展，需要人工处理。",
                    wait_code=wait_code,
                )
                self.store.update_run_progress(
                    run_id, progress=after, stall_count=stall_count,
                )
                return
            self.store.update_run_progress(
                run_id, progress=after, stall_count=stall_count,
            )
        except (StateConflict, ValueError):
            return

    def _progress_wait_code(self, run: dict) -> str:
        try:
            ledger = self.plans.get(
                tuple(run["scope"]), run["session_id"], run["user_id"],
            )
            task = _task(ledger, run["task_id"])
        except (StateConflict, ValueError):
            return "no_dispatchable_items"
        current = [
            item for item in task.get("items", [])
            if item.get("stage") == task.get("stage")
            and item.get("scope") == "in_scope"
        ]
        if any(item.get("status") == "awaiting_acceptance" for item in current):
            return "awaiting_acceptance"
        latest: dict[str, dict] = {}
        for attempt in self.store.list_attempts(run["run_id"]):
            value = latest.get(attempt["item_id"])
            if value is None or attempt["attempt_number"] > value["attempt_number"]:
                latest[attempt["item_id"]] = attempt
        if any(
            item.get("status") not in TERMINAL_ITEM_STATUSES
            and latest.get(item.get("id"), {}).get("status") in {"unknown", "failed", "exception"}
            for item in current
        ):
            return "ambiguous_dispatch"
        if not current:
            return "no_items"
        if (task.get("stage") == "verification"
                and all(item.get("status") in TERMINAL_ITEM_STATUSES for item in current)
                and not any(
                    item.get("status") == "completed"
                    and item.get("completion_evidence") for item in current
                )):
            return "missing_evidence"
        if (task.get("stage_gate") or {}).get("status") == "rejected":
            return "gate_rejected"
        if (task.get("stage_entry") or {}).get("approved") is False:
            return "stage_not_approved"
        return "no_dispatchable_items"

    def _block_unavailable_item(self, run: dict, item: dict, reason: str) -> bool:
        ledger = self.plans.get(
            tuple(run["scope"]), run["session_id"], run["user_id"],
        )
        task = _task(ledger, run["task_id"])
        current = _item(task, item["id"])
        if current["status"] == "blocked" and current.get("blocker") == reason:
            return False
        self.plans.update(
            tuple(run["scope"]), run["session_id"],
            expected_version=ledger["version"], task_id=task["id"],
            action="block", item_id=item["id"], reason=reason, user_id=run["user_id"],
        )
        self.store.record_event(
            run["run_id"], "dispatch_unavailable", item_id=item["id"],
            payload={"reason": reason},
        )
        return True

    def _wait_for_user(
        self, run: dict, task: dict, reason: str, *, wait_code: str = "",
    ) -> None:
        try:
            self.store.update_run_status(
                run["run_id"], "running", "waiting_user", last_error=reason,
                wait_code=wait_code,
            )
        except StateConflict:
            return
        self.store.record_event(
            run["run_id"], "waiting_user",
            payload={"reason": reason, "wait_code": wait_code},
        )
        _ = task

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
            self.store.record_event_once(
                run["run_id"], "dispatch_exception",
                request_id=f"prepare-failed:{attempt['attempt_id']}",
                item_id=item["id"], source_ref=attempt["attempt_id"],
                payload={"reason": str(exc)},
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
            self.store.record_event_once(
                run["run_id"], "dispatch_exception",
                request_id=f"send-result:{attempt['attempt_id']}:{mapped}",
                item_id=item["id"], source_ref=attempt["attempt_id"],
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
            self.store.record_event_once(
                run["run_id"], "dispatch_exception",
                request_id=f"send-exception:{attempt['attempt_id']}",
                item_id=item["id"], source_ref=attempt["attempt_id"],
                payload={"reason": str(exc)},
            )
            summary.exceptions += 1
            return False

    @staticmethod
    def _merged_attempt_result(attempt: dict, response: dict) -> dict:
        merged = dict(attempt.get("result") or {})
        merged.update(response)
        return merged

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
                self.store.record_event_once(
                    run["run_id"], "dispatch_exception",
                    request_id=f"reservation-expired:{attempt['attempt_id']}",
                    item_id=attempt["item_id"],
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
            if attempt["status"] == "sent":
                stale_seconds = self._attempt_stale_seconds(run)
                if _attempt_dispatch_age_seconds(attempt) >= stale_seconds:
                    reason = "dispatch attempt exceeded the start/result timeout"
                    self.store.observe_dispatch(
                        attempt["attempt_id"], "unknown", reason=reason,
                    )
                    self.store.record_event_once(
                        run["run_id"], "attempt_stale",
                        request_id=f"attempt-stale:{attempt['attempt_id']}",
                        item_id=item["id"], source_ref=attempt["attempt_id"],
                        payload={
                            "reason": reason,
                            "dispatched_at": attempt.get("dispatched_at", ""),
                            "threshold_seconds": stale_seconds,
                        },
                    )
                    summary.exceptions += 1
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
                self.store.record_event_once(
                    run["run_id"], "observe_exception",
                    request_id=f"observe-exception:{attempt['attempt_id']}",
                    item_id=item["id"],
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
                    result=self._merged_attempt_result(attempt, response),
                )
                self._apply_result(run, task, item, updated)
                continue
            mapped = status if status in {"unknown", "failed", "exception"} else "unknown"
            self.store.observe_dispatch(
                attempt["attempt_id"], mapped,
                turn_id=str(response.get("turn_id") or "") or None,
                reason=str(response.get("reason") or "observation result is uncertain"),
                result=self._merged_attempt_result(attempt, response),
            )
            reason = str(response.get("reason") or "observation result is uncertain")
            reason_digest = hashlib.sha256(reason.encode("utf-8")).hexdigest()[:16]
            self.store.record_event_once(
                run["run_id"], "dispatch_exception",
                request_id=f"observe-result:{attempt['attempt_id']}:{mapped}:{reason_digest}",
                item_id=item["id"],
                source_ref=attempt["attempt_id"],
                payload={"status": mapped, "reason": reason},
            )
            summary.exceptions += 1

    @staticmethod
    def _attempt_stale_seconds(run: dict) -> int:
        value = (run.get("policy") or {}).get("attempt_stale_seconds", ATTEMPT_STALE_SECONDS)
        return value if type(value) is int and 30 <= value <= 3600 else ATTEMPT_STALE_SECONDS

    def _requires_attempt_recovery(
        self, run: dict, task: dict, attempted_items: set[str],
    ) -> bool:
        if self.store.list_active_attempts(run["run_id"]):
            return False
        latest: dict[str, dict] = {}
        for attempt in self.store.list_attempts(run["run_id"]):
            current = latest.get(attempt["item_id"])
            if current is None or attempt["attempt_number"] > current["attempt_number"]:
                latest[attempt["item_id"]] = attempt
        terminal = {"completed", "cancelled", "superseded", "skipped"}
        unresolved = any(
            item.get("status") not in terminal
            and item["id"] in latest
            and latest[item["id"]]["status"] in {"unknown", "failed", "exception"}
            for item in task.get("items", [])
            if item.get("stage") == task.get("stage")
        )
        if not unresolved:
            return False
        unattempted = [
            item for item in selectable_items(
                task, allow_parallel=True, stage=task.get("stage"), scope="in_scope",
            )
            if item["id"] not in attempted_items
        ]
        return not unattempted

    def _requires_approval_wait(
        self, task: dict, run: dict, attempted_items: set[str],
    ) -> bool:
        current = [
            item for item in task.get("items", [])
            if item.get("stage") == task.get("stage")
            and item.get("scope") == "in_scope"
            and item.get("status") not in TERMINAL_ITEM_STATUSES
        ]
        waiting = any(
            item.get("requires_approval")
            and item.get("approval_status") != "approved"
            for item in current
        )
        if not waiting:
            return False
        unattempted = [
            item for item in selectable_items(
                task, allow_parallel=True, stage=task.get("stage"), scope="in_scope",
            )
            if item["id"] not in attempted_items
        ]
        return not unattempted and not self.store.list_active_attempts(run["run_id"])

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
        self.store.record_event_once(
            run["run_id"], "result_accepted", item_id=item["id"],
            request_id=f"result-accepted:{attempt['attempt_id']}",
            source_ref=attempt["attempt_id"], payload={"evidence": evidence[:2000]},
        )

    def _complete_run_if_finished(self, run_id: str, task: dict, summary: RunTickResult) -> None:
        if self.store.list_active_attempts(run_id):
            return
        run = self.store.get_run(run_id)
        ledger = self.plans.get(
            tuple(run["scope"]), run["session_id"], run["user_id"],
        )
        task = _task(ledger, run["task_id"])
        current = [
            item for item in task.get("items", [])
            if item.get("stage") == task.get("stage") and item.get("scope") == "in_scope"
        ]
        if not current:
            self._wait_for_user(
                run, task, "当前阶段没有可执行事项，请先生成或补充该阶段事项。",
                wait_code="no_items",
            )
            summary.status = self.store.get_run(run_id)["status"]
            return
        if not stage_is_complete(task):
            return
        stage_entry = task.get("stage_entry") or {}
        if not stage_entry.get("approved", True):
            self._wait_for_user(
                run, task, "当前阶段尚未获得自动执行批准。",
                wait_code="stage_not_approved",
            )
            summary.status = self.store.get_run(run_id)["status"]
            return
        target = next_stage(task["stage"])
        if target is None:
            completed = any(
                item.get("status") == "completed" and item.get("completion_evidence")
                for item in current
            )
            if not completed:
                self._wait_for_user(
                    run, task, "验证阶段没有带验收证据的 completed 事项。",
                    wait_code="missing_evidence",
                )
                summary.status = self.store.get_run(run_id)["status"]
                return
            try:
                updated = self.store.update_run_status(run_id, "running", "completed")
            except StateConflict:
                return
            self.store.record_event(run_id, "run_completed")
            summary.status = updated["status"]
            summary.completed = True
            return
        try:
            updated_ledger = self.plans.begin_stage_gate(
                tuple(run["scope"]), run["session_id"],
                expected_version=ledger["version"], task_id=task["id"],
                from_stage=task["stage"], to_stage=target,
                owner_run_id=run_id, user_id=run["user_id"],
            )
        except (PlanConflict, ValueError):
            return
        gate = _task(updated_ledger, task["id"]).get("stage_gate") or {}
        gate_status = str(gate.get("status") or "planning")
        target_status = (
            "waiting_stage_approval" if gate_status == "awaiting_approval"
            else "waiting_user" if gate_status in {"failed", "rejected"}
            else "waiting_stage_plan"
        )
        try:
            updated = self.store.update_run_status(
                run_id, "running", target_status,
            )
        except StateConflict:
            return
        request_id = str(gate.get("request_id") or "")
        if request_id:
            self.store.record_event_once(
                run_id, "stage_exit_ready", request_id=request_id,
                payload={"from_stage": task["stage"], "to_stage": target},
            )
        summary.status = updated["status"]

    def retry(self, run_id: str, item_id: str, *, reason: str) -> dict:
        if not reason.strip():
            raise ValueError("Manual retry requires a reason")
        run = self.store.get_run(run_id)
        if run["status"] not in {"running", "paused", "waiting_user"}:
            raise StateConflict("Failed runs must be recovered before retrying an item")
        ledger = self.plans.get(tuple(run["scope"]), run["session_id"], run["user_id"])
        task = _task(ledger, run["task_id"])
        item = _item(task, item_id)
        stage_entry = task.get("stage_entry") or {}
        if (item.get("stage") != task.get("stage")
                or item.get("scope") != "in_scope"
                or not stage_entry.get("approved", True)):
            raise ValueError(
                "该事项不在当前自动调度阶段，不能重试派发；请先完成阶段计划批准。"
            )
        attempts = [attempt for attempt in self.store.list_attempts(run_id)
                    if attempt["item_id"] == item_id]
        if not attempts:
            raise StateConflict("item has no failed attempt to retry")
        if any(attempt["status"] in {"reserved", "sent", "started", "result_ready"}
               for attempt in attempts):
            raise StateConflict("active attempts cannot be retried")
        latest = max(attempts, key=lambda attempt: attempt["attempt_number"])
        if latest["status"] not in {"unknown", "failed", "exception", "cancelled"}:
            raise StateConflict("latest attempt is not retryable")
        unavailable = getattr(self.dispatcher, "unavailable_reason", None)
        unavailable_reason = (
            unavailable(run, task, item) if callable(unavailable) else ""
        )
        if unavailable_reason:
            self._block_unavailable_item(run, item, unavailable_reason)
            raise StateConflict(unavailable_reason)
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
            current_ledger = self.plans.get(
                tuple(run["scope"]), run["session_id"], run["user_id"],
            )
            current_task = _task(current_ledger, run["task_id"])
            current_item = _item(current_task, item["id"])
            if current_item["status"] in {"blocked", "deferred"}:
                self.plans.update(
                    tuple(run["scope"]), run["session_id"],
                    expected_version=current_ledger["version"], task_id=current_task["id"],
                    action="resume", item_id=current_item["id"], reason=reason,
                    user_id=run["user_id"],
                )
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
                    result={
                        "request_text": str(response.get("request_text") or ""),
                        "sent_turn_id": str(response.get("sent_turn_id") or ""),
                        "resume_warning": str(response.get("resume_warning") or ""),
                        "client_user_message_id": str(
                            response.get("client_user_message_id") or ""
                        ),
                    },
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

    def abandon(self, run_id: str, item_id: str, *, reason: str) -> dict:
        if not reason.strip():
            raise ValueError("Abandoning an attempt requires a reason")
        run = self.store.get_run(run_id)
        ledger = self.plans.get(tuple(run["scope"]), run["session_id"], run["user_id"])
        task = _task(ledger, run["task_id"])
        item = _item(task, item_id)
        attempts = [
            attempt for attempt in self.store.list_attempts(run_id)
            if attempt["item_id"] == item_id
        ]
        if not attempts:
            raise StateConflict("item has no dispatch attempt")
        if any(attempt["status"] in {"reserved", "sent", "started", "result_ready"}
               for attempt in attempts):
            raise StateConflict("active attempts cannot be abandoned")
        latest = max(attempts, key=lambda attempt: attempt["attempt_number"])
        if latest["status"] != "unknown":
            raise StateConflict("only an unknown attempt can be abandoned")
        abandoned = self.store.observe_dispatch(
            latest["attempt_id"], "cancelled", reason=reason[:2000],
        )
        if item["status"] in {"in_progress", "awaiting_acceptance"}:
            self.plans.update(
                tuple(run["scope"]), run["session_id"],
                expected_version=ledger["version"], task_id=task["id"],
                action="release", item_id=item_id, reason=reason,
                user_id=run["user_id"],
            )
        self.store.record_event(
            run_id, "attempt_abandoned", item_id=item_id,
            source_ref=latest["attempt_id"], payload={"reason": reason[:2000]},
        )
        if run["status"] == "waiting_user":
            try:
                self.store.update_run_status(
                    run_id, "waiting_user", "waiting_user",
                    last_error="上一次派发已被放弃，可由人工决定是否重新派发。",
                    wait_code="attempt_abandoned",
                )
            except StateConflict:
                pass
        return abandoned
