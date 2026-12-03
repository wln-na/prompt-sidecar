"""Coordination, dispatch routing and optional background loop for orchestrator runs."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from continuation_plan import PlanManager, PlanConflict, active_task, selectable_items
from orchestrator_l0 import L0Dispatcher
from orchestrator_l1 import L1Dispatcher
from orchestrator_policy import PolicyEngine, RiskLevel
from orchestrator_scheduler import (
    APPROVAL_WAIT_REASON,
    OrchestratorScheduler,
    pending_stage_verification_commands,
    RunTickResult,
    TickResult,
)
from orchestrator_store import (
    NON_TERMINAL_RUN_STATUSES,
    OrchestratorStore,
    PersistentWorktreeRegistry,
    StateConflict,
)
from verification_profile import (
    build_verification_authorization,
    is_auto_authorized_verification_command,
)
from worktree_manager import WorktreeManager, WorktreeEventSink


class _StoreWorktreeEvents(WorktreeEventSink):
    def __init__(self, store: OrchestratorStore, run_id: str) -> None:
        self.store = store
        self.run_id = run_id

    def record(self, event: dict) -> None:
        action = str(event.get("action") or "worktree_event")
        self.store.record_event(
            self.run_id,
            "worktree_" + action,
            worktree_id=str(event.get("worktree_id") or ""),
            source_ref=str(event.get("worktree_id") or ""),
            payload={key: value for key, value in event.items() if key not in {"at"}},
        )


class RoutedDispatcher:
    """Route L0 and L1 items to their scoped execution adapters."""

    def __init__(
        self,
        bridge,
        *,
        policy: PolicyEngine,
        worktree_manager: WorktreeManager | None,
        worker_cwd: str = "",
        shared_worker_store: OrchestratorStore | None = None,
    ) -> None:
        self.policy = policy
        self.bridge = bridge
        self.shared_checkout = worker_cwd if shared_worker_store else ""
        self.l0 = L0Dispatcher(
            bridge, policy=policy, cwd=worker_cwd,
            find_shared_worker=(
                lambda run_id: shared_worker_store.find_worker_session(run_id, None)
            ) if shared_worker_store else None,
        )
        self.l1 = (
            L1Dispatcher(bridge, worktree_manager, policy=policy, checkout=self.shared_checkout)
            if worktree_manager is not None or self.shared_checkout else None
        )

    def _decision(self, run: dict, task: dict, item: dict):
        return self.policy.decide(run, task, item)

    def _target(self, run: dict, task: dict, item: dict):
        decision = self._decision(run, task, item)
        if decision.risk_level is RiskLevel.L0:
            return self.l0
        if decision.risk_level is RiskLevel.L1 and self.l1 is not None:
            return self.l1
        if (decision.risk_level in {RiskLevel.L2, RiskLevel.L3}
                and item.get("approval_status") == "approved"
                and self.l1 is not None):
            return self.l1
        raise RuntimeError("Item exceeds the automatic L0/L1 boundary")

    def __call__(self, run: dict, task: dict, item: dict) -> dict:
        decision = self._decision(run, task, item)
        if self.shared_checkout:
            value = decision.as_dict()
            value["resources"] = [*decision.resources, f"checkout:{self.shared_checkout}"]
            return value
        if decision.risk_level is RiskLevel.L0:
            return self.l0(run, task, item)
        if decision.risk_level is RiskLevel.L1 and self.l1 is not None:
            return self.l1(run, task, item)
        return decision.as_dict()

    def unavailable_reason(self, run: dict, task: dict, item: dict) -> str:
        decision = self._decision(run, task, item)
        if (decision.allowed
                and self.bridge.capabilities().get("worker_execution") is not True):
            return "当前桥接不支持 Worker 执行权限，已停止自动派发该事项"
        if decision.risk_level is RiskLevel.L1 and self.l1 is None:
            return "L1 worktree execution is unavailable"
        if (decision.risk_level in {RiskLevel.L2, RiskLevel.L3}
                and item.get("approval_status") == "approved"
                and self.l1 is None):
            return "Approved high-risk worktree execution is unavailable"
        return ""

    def resources(self, run: dict, task: dict, item: dict) -> list[str]:
        return self.__call__(run, task, item).get("resources", [])

    def prepare(self, run: dict, task: dict, item: dict) -> dict:
        target = self._target(run, task, item)
        if self.shared_checkout:
            if target is self.l1:
                target.check_preparation(run, item)
            return self.l0.prepare(run, task, item)
        return target.prepare(run, task, item)

    def send(self, run: dict, task: dict, item: dict, worker: dict, attempt: dict) -> dict:
        return self._target(run, task, item).send(run, task, item, worker, attempt)

    def observe(self, run: dict, task: dict, item: dict, worker: dict, attempt: dict) -> dict:
        return self._target(run, task, item).observe(run, task, item, worker, attempt)


class OrchestratorService:
    """Front door for run creation, status reads and the opt-in background loop."""

    def __init__(
        self,
        store: OrchestratorStore,
        plans: PlanManager,
        bridge_resolver: Callable[[str], object],
        *,
        worktree_root: Path,
        poll_interval: float = 1.0,
        scheduler_factory: Callable[[dict], OrchestratorScheduler] | None = None,
        stage_planner: Callable[[dict, dict, dict], dict] | None = None,
    ) -> None:
        self.store = store
        self.plans = plans
        self.bridge_resolver = bridge_resolver
        self.worktree_root = Path(worktree_root)
        self.poll_interval = max(0.05, float(poll_interval))
        self.scheduler_factory = scheduler_factory or self._build_scheduler
        self.stage_planner = stage_planner
        self._schedulers: dict[str, OrchestratorScheduler] = {}
        self._thread: threading.Thread | None = None
        self._planner_thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._planner_stop = threading.Event()
        self._planner_wake = threading.Event()
        self._action_lock = threading.RLock()

    def create_run(
        self,
        *,
        source: str,
        session_id: str,
        user_id: str = "default",
        task_id: str = "",
        max_workers: int = 1,
        policy: dict | None = None,
    ) -> dict:
        bridge = self.bridge_resolver(source)
        scope = tuple(bridge.turn_scope())
        ledger = self.plans.get(scope, session_id, user_id)
        task = active_task(ledger) if not task_id else next(
            (value for value in ledger.get("tasks", []) if value.get("id") == task_id), None,
        )
        if task is None:
            raise ValueError("Orchestrator task is missing or inactive")
        if not task.get("items"):
            raise ValueError("Orchestrator task has no items")
        if type(max_workers) is not int or max_workers < 1 or max_workers > 16:
            raise ValueError("max_workers must be between 1 and 16")
        policy_value = dict(policy or {})
        policy_value.setdefault(
            "verification_mode",
            "sidecar" if any(
                key in policy_value for key in (
                    "verification_by_stage", "verification_allowlist", "verification_commands",
                )
            ) or policy_value.get("auto_authorize_read_only") else "worker",
        )
        if policy_value["verification_mode"] not in ("sidecar", "worker"):
            raise ValueError("verification_mode must be sidecar or worker")
        policy_value.setdefault("auto_accept_l1", False)
        policy_value.setdefault("attempt_stale_seconds", 300)
        if type(policy_value["auto_accept_l1"]) is not bool:
            raise ValueError("auto_accept_l1 must be a boolean")
        repo_root = str(policy_value.get("repo_root") or "").strip()
        policy_value.setdefault("worker_mode", "shared" if repo_root else "isolated")
        if policy_value["worker_mode"] not in ("shared", "isolated"):
            raise ValueError("worker_mode must be shared or isolated")
        if policy_value["worker_mode"] == "shared":
            checkout = Path(repo_root).expanduser()
            if not checkout.is_absolute() or not checkout.is_dir():
                raise ValueError("共享 Worker 需要有效的项目目录")
            policy_value["repo_root"] = str(checkout.resolve())
        attempt_stale_seconds = policy_value["attempt_stale_seconds"]
        if type(attempt_stale_seconds) is not int or not 30 <= attempt_stale_seconds <= 3600:
            raise ValueError("attempt_stale_seconds must be between 30 and 3600")
        stage_planning = policy_value.get("stage_planning")
        if "stage_planning" in policy_value and not isinstance(stage_planning, dict):
            raise ValueError("stage_planning must be an object")
        policy_value.setdefault("stage_planning", {
            "enabled": True,
            "timeout_seconds": 120,
            "max_attempts": 1,
            "model_id": "",
        })
        stage_planning = policy_value["stage_planning"]
        if type(stage_planning.get("enabled", True)) is not bool:
            raise ValueError("stage_planning.enabled must be a boolean")
        timeout_seconds = stage_planning.get("timeout_seconds", 120)
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 600:
            raise ValueError("stage_planning.timeout_seconds must be between 1 and 600")
        max_attempts = stage_planning.get("max_attempts", 1)
        if type(max_attempts) is not int or not 1 <= max_attempts <= 5:
            raise ValueError("stage_planning.max_attempts must be between 1 and 5")
        auto_authorize_read_only = policy_value.get("auto_authorize_read_only", False)
        if type(auto_authorize_read_only) is not bool:
            raise ValueError("auto_authorize_read_only must be a boolean")
        if auto_authorize_read_only and policy_value["verification_mode"] == "sidecar":
            commands = policy_value.get(
                "verification_allowlist", policy_value.get("verification_commands", []),
            )
            if not isinstance(commands, list) or not commands:
                raise ValueError("Auto authorization requires verification commands")
            if not all(is_auto_authorized_verification_command(command) for command in commands):
                raise ValueError("Only strict read-only git commands can be auto-authorized")
            policy_value["verification_allowlist"] = [list(command) for command in commands]
            policy_value["verification_authorization"] = build_verification_authorization(
                commands,
            )
        run_id = "run-" + uuid.uuid4().hex
        return self.store.create_run(
            run_id=run_id,
            plan_id=str(task["id"]),
            task_id=str(task["id"]),
            scope=scope,
            session_id=session_id,
            user_id=user_id,
            status="created",
            max_workers=max_workers,
            policy=policy_value,
        )

    def _build_scheduler(self, run: dict) -> OrchestratorScheduler:
        source = str(run["scope"][0]) if run.get("scope") else "codex"
        bridge = self.bridge_resolver(source)
        policy_value = run.get("policy") or {}
        policy = PolicyEngine(
            allowed_write_roots=policy_value.get("allowed_write_paths"),
            auto_accept_l1=bool(policy_value.get("auto_accept_l1", False)),
        )
        repo_root = str(policy_value.get("repo_root") or "").strip()
        shared_checkout = repo_root and policy_value.get("worker_mode") == "shared"
        worktree_manager = None
        if repo_root and not shared_checkout:
            managed_root = Path(self.worktree_root) / run["run_id"]
            registry = PersistentWorktreeRegistry(self.store)
            worktree_manager = WorktreeManager(
                registry,
                repo_root=repo_root,
                managed_root=managed_root,
                bootstrap_allowlist={
                    tuple(command) for command in policy_value.get("bootstrap_allowlist", [])
                    if isinstance(command, list) and command
                },
                event_sink=_StoreWorktreeEvents(self.store, run["run_id"]),
            )
        dispatcher = RoutedDispatcher(
            bridge,
            policy=policy,
            worktree_manager=worktree_manager,
            worker_cwd=repo_root,
            shared_worker_store=self.store if shared_checkout else None,
        )
        return OrchestratorScheduler(
            self.store, self.plans, dispatcher=dispatcher, policy=dispatcher,
        )

    def scheduler(self, run: dict) -> OrchestratorScheduler:
        scheduler = self._schedulers.get(run["run_id"])
        if scheduler is None:
            scheduler = self.scheduler_factory(run)
            self._schedulers[run["run_id"]] = scheduler
        return scheduler

    def start_run(
        self, run_id: str, *, worker_verification: bool = False, user_id: str = "default",
    ) -> dict:
        run = self.store.get_run(run_id)
        if worker_verification and run["user_id"] != user_id:
            raise ValueError("Run belongs to another user")
        if run["status"] == "running":
            return run
        if run["status"] != "created":
            raise StateConflict("only created runs can start")
        self.store.record_event(run_id, "run_started")
        started = self.store.update_run_status(
            run_id, "created", "running",
            policy_patch={"verification_mode": "worker"} if worker_verification else None,
        )
        self.wake()
        return started

    def pause_run(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if run["status"] != "running":
            raise StateConflict("only running runs can pause")
        result = self.store.update_run_status(run_id, "running", "paused")
        self.store.record_event(run_id, "run_paused")
        return result

    def resume_run(
        self, run_id: str, *, worker_verification: bool = False, user_id: str = "default",
    ) -> dict:
        with self._action_lock:
            run = self.store.get_run(run_id)
            if worker_verification and run["user_id"] != user_id:
                raise ValueError("Run belongs to another user")
            legacy_verification_wait = (
                worker_verification and run["status"] == "waiting_user"
                and run.get("wait_code") == "verification_approval"
            )
            if not legacy_verification_wait and run["status"] != "paused":
                raise StateConflict("only paused runs or command approval waits can resume")
            result = self.store.update_run_status(
                run_id, run["status"], "running",
                last_error="" if legacy_verification_wait else None,
                policy_patch={"verification_mode": "worker"} if worker_verification else None,
            )
            self.store.record_event(run_id, "run_resumed")
        self.wake()
        return result

    def cancel_run(self, run_id: str, *, user_id: str = "default", reason: str = "") -> dict:
        with self._action_lock:
            run = self.store.get_run(run_id)
            if run["user_id"] != user_id:
                raise ValueError("Run belongs to another user")
            if run["status"] in {"completed", "cancelled"}:
                return run
            attempts = self.store.cancel_active_attempts(run_id, reason)
            for attempt in attempts:
                worker_id = str(attempt.get("worker_id") or "")
                if not worker_id:
                    continue
                try:
                    worker = self.store.get_worker_session(worker_id)
                    worktree_id = str(worker.get("worktree_id") or "")
                    if worktree_id:
                        self.store.release_worktree_lease(
                            worktree_id, str(worker.get("item_id") or ""),
                        )
                except (StateConflict, ValueError):
                    continue
            for worktree in self.store.list_worktrees():
                if str(worktree.get("run_id") or "") != run_id:
                    continue
                for lease in worktree.get("leases", []):
                    try:
                        self.store.release_worktree_lease(
                            str(worktree.get("id") or ""),
                            str(lease.get("item_id") or ""),
                        )
                    except (StateConflict, ValueError):
                        continue
            updated = self.store.update_run_status(
                run_id, set(NON_TERMINAL_RUN_STATUSES), "cancelled",
                last_error=reason[:4000],
            )
            self.store.record_event(
                run_id, "run_cancelled",
                payload={"reason": reason[:4000]},
            )
            return updated

    def set_auto_accept_l1(self, run_id: str, enabled: bool) -> dict:
        if type(enabled) is not bool:
            raise ValueError("auto_accept_l1 must be a boolean")
        with self._action_lock:
            run = self.store.update_run_policy(
                run_id,
                patch={"auto_accept_l1": enabled},
                allowed_statuses={"created", "running", "paused"},
            )
            self._schedulers.pop(run_id, None)
            self.store.record_event(
                run_id,
                "run_policy_updated",
                payload={"auto_accept_l1": enabled},
            )
            self.wake()
            return run

    def set_stage_planning(
        self, run_id: str, *, enabled: bool, user_id: str = "default",
        provider: str = "", model_id: str = "", timeout_seconds: int = 120,
    ) -> dict:
        if type(enabled) is not bool:
            raise ValueError("stage_planning.enabled must be a boolean")
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 600:
            raise ValueError("stage_planning.timeout_seconds must be between 1 and 600")
        with self._action_lock:
            run = self.store.get_run(run_id)
            if run["user_id"] != user_id:
                raise ValueError("Stage planning belongs to another user")
            current = run.get("policy", {}).get("stage_planning") or {}
            updated_policy = {
                **current,
                "enabled": enabled,
                "provider": provider.strip(),
                "model_id": model_id.strip(),
                "timeout_seconds": timeout_seconds,
            }
            updated = self.store.update_run_policy(
                run_id,
                patch={"stage_planning": updated_policy},
                allowed_statuses={
                    "created", "running", "paused", "waiting_stage_plan",
                    "waiting_stage_approval", "waiting_user",
                },
            )
            self._schedulers.pop(run_id, None)
            self.store.record_event(
                run_id, "stage_planning_policy_updated",
                payload={"stage_planning": updated_policy},
            )
            self._planner_wake.set()
            self.wake()
            return updated

    def skip_stage(
        self, run_id: str, *, expected_version: int, reason: str, user_id: str,
    ) -> dict:
        with self._action_lock:
            run = self.store.get_run(run_id)
            if run["user_id"] != user_id:
                raise ValueError("Run belongs to another user")
            waiting = run["status"] == "waiting_user" and run.get("wait_code") == "no_items"
            if run["status"] not in {"created", "paused"} and not waiting:
                raise StateConflict("运行暂停或等待补充阶段事项时才能跳过。")
            if self.store.list_active_attempts(run_id):
                raise StateConflict("请先等待运行中的派发结束。")
            try:
                plan = self.plans.update(
                    tuple(run["scope"]), run["session_id"], expected_version=expected_version,
                    task_id=run["task_id"], action="skip_stage", reason=reason, user_id=user_id,
                )
            except PlanConflict as exc:
                raise StateConflict(str(exc)) from exc
            if waiting:
                run = self.store.update_run_status(
                    run_id, "waiting_user", "paused", last_error="", wait_code="",
                )
            self.store.record_event(run_id, "stage_skipped", payload={"reason": reason})
            return {"run": run, "plan": plan}

    def approve_verification_commands(self, run_id: str, *, commands: object, user_id: str) -> dict:
        with self._action_lock:
            run = self.store.get_run(run_id)
            if run["user_id"] != user_id:
                raise ValueError("Run belongs to another user")
            if run["status"] != "waiting_user" or run.get("wait_code") != "verification_approval":
                raise StateConflict("当前运行没有等待授权的验证命令。")
            task = self.detail(run_id)["task"]
            policy = run["policy"]
            pending = pending_stage_verification_commands(task, policy)
            if not pending or commands != pending:
                raise StateConflict("验证命令已有变化，请刷新后重新审核。")
            allowlist = [*policy.get("verification_allowlist", []), *pending]
            still_auto = policy.get("auto_authorize_read_only") is True and all(
                is_auto_authorized_verification_command(command) for command in allowlist
            )
            run = self.store.update_run_status(
                run_id, "waiting_user", "running", last_error="", wait_code="", policy_patch={
                    "verification_allowlist": allowlist, "verification_commands": allowlist,
                    "auto_authorize_read_only": still_auto,
                    "verification_authorization": (
                        build_verification_authorization(allowlist) if still_auto else {}
                    ),
                },
            )
            self.store.record_event(
                run_id, "verification_commands_approved", payload={"commands": pending},
            )
            self.wake()
            return run

    def recover_run(self, run_id: str, *, reason: str) -> dict:
        reason = reason.strip()
        if not reason:
            raise ValueError("Recovery requires a reason")
        with self._action_lock:
            run, reset_attempts = self.store.recover_failed_run(run_id)
            self._schedulers.pop(run_id, None)
            self.store.record_event(
                run_id,
                "run_recovered",
                payload={"reason": reason, "reset_attempts": reset_attempts},
            )
            self.wake()
            return run

    def retry(
        self, run_id: str, item_id: str, *, reason: str, user_id: str = "default",
    ) -> dict:
        with self._action_lock:
            run = self.store.get_run(run_id)
            if run["user_id"] != user_id:
                raise ValueError("Run belongs to another user")
            if run["status"] not in {"running", "paused", "waiting_user"}:
                raise StateConflict("Failed runs must be recovered before retrying an item")
            attempt = self.scheduler(run).retry(run_id, item_id, reason=reason)
            current = self.store.get_run(run_id)
            if (current["status"] == "waiting_user"
                    and current.get("wait_code") == "attempt_abandoned"):
                self.store.update_run_status(
                    run_id, "waiting_user", "running", last_error="",
                )
                self.store.record_event_once(
                    run_id, "run_recovered", request_id=f"attempt-retry:{item_id}",
                    payload={"reason": "用户重新派发已放弃的 attempt"},
                )
            self.wake()
            return attempt

    def abandon_item(
        self, run_id: str, item_id: str, *, reason: str, user_id: str = "default",
    ) -> dict:
        with self._action_lock:
            run = self.store.get_run(run_id)
            if run["user_id"] != user_id:
                raise ValueError("Run belongs to another user")
            return self.scheduler(run).abandon(run_id, item_id, reason=reason)

    def approve_item(
        self, run_id: str, item_id: str, *, reason: str = "",
        risk_acknowledged: bool = False, user_id: str = "default",
    ) -> dict:
        with self._action_lock:
            run = self.store.get_run(run_id)
            if run["user_id"] != user_id:
                raise ValueError("Run belongs to another user")
            ledger = self.plans.get(
                tuple(run["scope"]), run["session_id"], run["user_id"],
            )
            task = next(
                (value for value in ledger.get("tasks", [])
                 if value.get("id") == run["task_id"]),
                None,
            )
            if task is None:
                raise StateConflict("task not found")
            item = next(
                (value for value in task.get("items", [])
                 if value.get("id") == item_id),
                None,
            )
            if item is None or not item.get("requires_approval"):
                raise ValueError("Item does not require an explicit execution approval")
            plan = self.plans.update(
                tuple(run["scope"]), run["session_id"], expected_version=ledger["version"],
                task_id=task["id"], action="approve", item_id=item_id,
                reason=reason or "用户在目标与待办中批准执行",
                risk_acknowledged=risk_acknowledged, user_id=run["user_id"],
            )
            self.store.record_event(
                run_id, "item_approved", item_id=item_id,
                payload={"reason": reason or "用户在目标与待办中批准执行"},
            )
            if (
                run["status"] == "waiting_user"
                and (
                    run.get("last_error") == APPROVAL_WAIT_REASON
                    or run.get("wait_code") in {
                        "approval_pending", "no_items", "no_dispatchable_items",
                    }
                )
            ):
                self.store.update_run_status(
                    run_id, "waiting_user", "running", last_error="",
                )
                self.store.record_event_once(
                    run_id, "run_recovered", request_id=f"item-approved:{item_id}",
                    payload={"reason": "用户批准事项，恢复调度"},
                )
            self.wake()
            return plan

    def complete_item(
        self, run_id: str, item_id: str, *, evidence: str, commit: str = "",
        user_id: str = "default",
    ) -> dict:
        """Apply a manual acceptance without bypassing the run ownership boundary."""
        evidence = evidence.strip()
        if not evidence:
            raise ValueError("Completion requires evidence")
        with self._action_lock:
            run = self.store.get_run(run_id)
            if run["user_id"] != user_id:
                raise ValueError("Run belongs to another user")
            ledger = self.plans.get(
                tuple(run["scope"]), run["session_id"], run["user_id"],
            )
            task = next(
                (value for value in ledger.get("tasks", [])
                 if value.get("id") == run["task_id"]),
                None,
            )
            if task is None:
                raise StateConflict("task not found")
            item = next(
                (value for value in task.get("items", [])
                 if value.get("id") == item_id),
                None,
            )
            if item is None:
                raise ValueError("Item not found")
            plan = self.plans.update(
                tuple(run["scope"]), run["session_id"], expected_version=ledger["version"],
                task_id=task["id"], action="complete", item_id=item_id,
                evidence=evidence, commit=commit, user_id=run["user_id"],
            )
            self.store.record_event(
                run_id, "item_completed", item_id=item_id,
                payload={"evidence": evidence[:2000], "commit": commit[:200]},
            )
            if run["status"] == "waiting_user":
                self.store.update_run_status(
                    run_id, "waiting_user", "running", last_error="",
                )
                self.store.record_event_once(
                    run_id, "run_recovered", request_id=f"item-completed:{item_id}",
                    payload={"reason": "用户确认事项结果，恢复调度"},
                )
            self.wake()
            return plan

    @staticmethod
    def _stage_policy(run: dict) -> dict:
        value = (run.get("policy") or {}).get("stage_planning")
        return value if isinstance(value, dict) else {}

    def _stage_snapshot(self, run_id: str) -> tuple[dict, dict, dict, dict]:
        run = self.store.get_run(run_id)
        ledger = self.plans.get(
            tuple(run["scope"]), run["session_id"], run["user_id"],
        )
        task = next(
            (value for value in ledger.get("tasks", []) if value.get("id") == run["task_id"]),
            None,
        )
        if task is None:
            raise StateConflict("task not found")
        gate = task.get("stage_gate") if isinstance(task.get("stage_gate"), dict) else {}
        return run, ledger, task, gate

    def _repair_stage_run_projection(self, run: dict) -> None:
        """Make the run status follow the task ledger's stage gate."""
        try:
            current, _ledger, _task, gate = self._stage_snapshot(run["run_id"])
        except (StateConflict, ValueError, PlanConflict):
            return
        if current["status"] not in {
            "waiting_stage_plan", "waiting_stage_approval", "waiting_user",
        }:
            return
        target = current["status"]
        if gate.get("status") == "awaiting_approval":
            target = "waiting_stage_approval"
        elif gate.get("status") in {"failed", "rejected"}:
            target = "waiting_user"
        elif gate.get("status") == "approved" and current["status"] == "waiting_stage_approval":
            target = "running"
        elif gate.get("status") == "planning" and current["status"] == "waiting_user":
            target = "waiting_stage_plan"
        if target != current["status"]:
            try:
                self.store.update_run_status(
                    run["run_id"], current["status"], target,
                    last_error=str(gate.get("error") or ""),
                )
            except StateConflict:
                pass

    def process_pending_stage_plans(self) -> int:
        """Run model stage planning outside the scheduler action lock."""
        processed = 0
        waiting = self.store.list_runs([
            "waiting_stage_plan", "waiting_stage_approval", "waiting_user",
        ])
        for run in waiting:
            try:
                self._repair_stage_run_projection(run)
                if run["status"] == "waiting_stage_plan":
                    processed += self._process_stage_plan(run)
            except Exception:
                # The durable gate remains recoverable; never kill the planner loop.
                continue
        return processed

    def _process_stage_plan(self, run: dict) -> int:
        policy = self._stage_policy(run)
        if policy.get("enabled") is not True or self.stage_planner is None:
            return 0
        with self._action_lock:
            run, ledger, task, gate = self._stage_snapshot(run["run_id"])
            if run["status"] != "waiting_stage_plan":
                return 0
            if gate.get("status") == "awaiting_approval":
                self._repair_stage_run_projection(run)
                return 0
            if gate.get("status") in {"failed", "rejected"}:
                self._repair_stage_run_projection(run)
                return 0
            if gate.get("status") != "planning":
                return 0
            timeout = int(policy.get("timeout_seconds", 120))
            lease_id = "lease-" + uuid.uuid4().hex
            expires = (
                datetime.now(timezone.utc) + timedelta(seconds=max(timeout, 1) + 30)
            ).isoformat()
            try:
                ledger = self.plans.claim_stage_plan(
                    tuple(run["scope"]), run["session_id"],
                    expected_version=ledger["version"], task_id=task["id"],
                    request_id=str(gate.get("request_id") or ""),
                    lease_id=lease_id, lease_expires_at=expires,
                    max_attempts=int(policy.get("max_attempts", 1)),
                    user_id=run["user_id"],
                )
            except (PlanConflict, ValueError):
                return 0
            claimed_task = next(
                value for value in ledger["tasks"] if value["id"] == task["id"]
            )
            claimed_gate = dict(claimed_task.get("stage_gate") or {})
        try:
            executor = ThreadPoolExecutor(max_workers=1)
            try:
                future = executor.submit(
                    self.stage_planner, run, claimed_task, claimed_gate,
                )
                proposal = future.result(timeout=max(timeout, 1))
            except FutureTimeoutError as exc:
                raise TimeoutError("stage planner timed out") from exc
            finally:
                executor.shutdown(wait=False, cancel_futures=True)
            if not isinstance(proposal, dict):
                raise ValueError("stage planner did not return an object")
        except Exception as exc:
            with self._action_lock:
                try:
                    current_run, current_ledger, current_task, current_gate = (
                        self._stage_snapshot(run["run_id"])
                    )
                    self.plans.fail_stage_plan(
                        tuple(current_run["scope"]), current_run["session_id"],
                        expected_version=current_ledger["version"],
                        task_id=current_task["id"],
                        request_id=str(current_gate.get("request_id") or ""),
                        reason=str(exc), user_id=current_run["user_id"],
                    )
                    self.store.update_run_status(
                        run["run_id"], "waiting_stage_plan", "waiting_user",
                        last_error=str(exc),
                    )
                    self.store.record_event_once(
                        run["run_id"], "stage_plan_failed",
                        request_id=str(current_gate.get("request_id") or ""),
                        payload={"reason": str(exc)[:2000]},
                    )
                except Exception:
                    pass
            return 0
        with self._action_lock:
            try:
                current_run, current_ledger, current_task, current_gate = (
                    self._stage_snapshot(run["run_id"])
                )
                if current_run["status"] != "waiting_stage_plan":
                    raise ValueError("run left stage-plan wait state")
                request_id = str(current_gate.get("request_id") or "")
                ledger = self.plans.save_stage_plan(
                    tuple(current_run["scope"]), current_run["session_id"],
                    expected_version=current_ledger["version"],
                    task_id=current_task["id"], request_id=request_id,
                    lease_id=lease_id, draft=proposal,
                    user_id=current_run["user_id"],
                )
                self.store.update_run_status(
                    run["run_id"], "waiting_stage_plan", "waiting_stage_approval",
                )
                self.store.record_event_once(
                    run["run_id"], "stage_plan_ready", request_id=request_id,
                    payload={"to_stage": current_gate.get("to_stage", "")},
                )
                return 1
            except Exception as exc:
                request_id = ""
                try:
                    current_run, current_ledger, current_task, current_gate = (
                        self._stage_snapshot(run["run_id"])
                    )
                    request_id = str(current_gate.get("request_id") or "")
                    if current_gate.get("status") == "planning":
                        self.plans.fail_stage_plan(
                            tuple(current_run["scope"]), current_run["session_id"],
                            expected_version=current_ledger["version"],
                            task_id=current_task["id"], request_id=request_id,
                            reason=str(exc), user_id=current_run["user_id"],
                        )
                        self.store.update_run_status(
                            run["run_id"], "waiting_stage_plan", "waiting_user",
                            last_error=str(exc),
                        )
                    elif (current_gate.get("status") == "awaiting_approval"
                          and current_run.get("status") == "waiting_stage_plan"):
                        self.store.update_run_status(
                            run["run_id"], "waiting_stage_plan", "waiting_stage_approval",
                        )
                except Exception:
                    pass
                try:
                    self.store.record_event_once(
                        run["run_id"], "stage_plan_result_discarded",
                        request_id=request_id,
                        payload={"reason": str(exc)[:2000]},
                    )
                except Exception:
                    pass
                return 0

    def approve_stage_plan(
        self, run_id: str, *, request_id: str, draft_digest: str,
        user_id: str = "default", reason: str = "", worker_verification: bool = False,
    ) -> dict:
        with self._action_lock:
            run = self.store.get_run(run_id)
            if run["user_id"] != user_id:
                raise ValueError("Stage plan belongs to another user")
            self._repair_stage_run_projection(run)
            run = self.store.get_run(run_id)
            ledger = self.plans.get(
                tuple(run["scope"]), run["session_id"], run["user_id"],
            )
            task = next(
                (value for value in ledger.get("tasks", []) if value["id"] == run["task_id"]),
                None,
            )
            if task is None:
                raise StateConflict("task not found")
            gate = task.get("stage_gate") or {}
            if run["status"] not in {"waiting_stage_approval", "waiting_user"}:
                if (gate.get("status") == "approved"
                        and gate.get("request_id") == request_id
                        and gate.get("draft_digest") == draft_digest
                        and task.get("stage") == gate.get("to_stage")):
                    return {"run": run, "plan": ledger}
                raise StateConflict("run is not waiting for stage approval")
            policy = dict(run.get("policy") or {})
            policy_patch: dict[str, object] = {}
            if worker_verification:
                policy_patch["verification_mode"] = "worker"
            elif policy.get("verification_mode") != "worker":
                draft_commands = []
                for item in gate.get("draft", {}).get("items", []):
                    if not isinstance(item, dict):
                        continue
                    for command in item.get("verification_commands", []):
                        if (isinstance(command, list) and command
                                and all(isinstance(part, str) and part for part in command)
                                and command not in draft_commands):
                            draft_commands.append(command)
                allowlist = policy.get("verification_allowlist", [])
                merged_allowlist = [
                    list(command) for command in allowlist if isinstance(command, list)
                ]
                for command in draft_commands:
                    if command not in merged_allowlist:
                        merged_allowlist.append(command)
                if merged_allowlist != allowlist:
                    policy_patch.update({
                        "verification_allowlist": merged_allowlist,
                        "verification_commands": merged_allowlist,
                    })
                if policy.get("auto_authorize_read_only") is True:
                    if all(is_auto_authorized_verification_command(command)
                           for command in merged_allowlist):
                        policy_patch["verification_authorization"] = (
                            build_verification_authorization(merged_allowlist)
                        )
                    elif policy.get("verification_by_stage"):
                        # Stage approval includes explicit review of the draft's commands.
                        policy_patch.update(
                            auto_authorize_read_only=False, verification_authorization={},
                        )
                    else:
                        raise ValueError(
                            "Stage plan contains commands outside the read-only auto-authorization policy"
                        )
            plan = self.plans.approve_stage_plan(
                tuple(run["scope"]), run["session_id"],
                expected_version=ledger["version"], task_id=task["id"],
                request_id=request_id, draft_digest=draft_digest,
                owner_run_id=run_id, user_id=user_id, reason=reason,
            )
            updated = self.store.update_run_status(
                run_id, {"waiting_stage_approval", "waiting_user"}, "running",
                policy_patch=policy_patch,
            )
            self.store.record_event_once(
                run_id, "stage_plan_approved", request_id=request_id,
                payload={"approved_by": user_id, "reason": reason[:4000]},
            )
            self.wake()
            self._planner_wake.set()
            return {"run": updated, "plan": plan}

    def reject_stage_plan(
        self, run_id: str, *, request_id: str, draft_digest: str,
        user_id: str = "default", reason: str,
    ) -> dict:
        with self._action_lock:
            run = self.store.get_run(run_id)
            if run["user_id"] != user_id:
                raise ValueError("Stage plan belongs to another user")
            self._repair_stage_run_projection(run)
            run = self.store.get_run(run_id)
            ledger = self.plans.get(
                tuple(run["scope"]), run["session_id"], run["user_id"],
            )
            task = next(
                (value for value in ledger.get("tasks", []) if value["id"] == run["task_id"]),
                None,
            )
            if task is None:
                raise StateConflict("task not found")
            gate = task.get("stage_gate") or {}
            if (gate.get("status") == "rejected"
                    and gate.get("request_id") == request_id
                    and gate.get("draft_digest") == draft_digest):
                return {"run": run, "plan": ledger}
            plan = self.plans.reject_stage_plan(
                tuple(run["scope"]), run["session_id"],
                expected_version=ledger["version"], task_id=task["id"],
                request_id=request_id, draft_digest=draft_digest, reason=reason,
                user_id=user_id,
            )
            updated = self.store.update_run_status(
                run_id, "waiting_stage_approval", "waiting_user", last_error=reason,
            )
            self.store.record_event_once(
                run_id, "stage_plan_rejected", request_id=request_id,
                payload={"reason": reason[:4000]},
            )
            return {"run": updated, "plan": plan}

    def retry_stage_plan(
        self, run_id: str, *, request_id: str, draft_digest: str = "",
        user_id: str = "default", reason: str = "",
    ) -> dict:
        with self._action_lock:
            run = self.store.get_run(run_id)
            if run["user_id"] != user_id:
                raise ValueError("Stage plan belongs to another user")
            self._repair_stage_run_projection(run)
            run = self.store.get_run(run_id)
            ledger = self.plans.get(
                tuple(run["scope"]), run["session_id"], run["user_id"],
            )
            task = next(
                (value for value in ledger.get("tasks", []) if value["id"] == run["task_id"]),
                None,
            )
            if task is None:
                raise StateConflict("task not found")
            gate = task.get("stage_gate") or {}
            if gate.get("last_retry_request_id") == request_id:
                return {"run": run, "plan": ledger}
            if request_id and gate.get("request_id") != request_id:
                raise ValueError("Stage plan request changed")
            plan = self.plans.reset_stage_gate(
                tuple(run["scope"]), run["session_id"],
                expected_version=ledger["version"], task_id=task["id"],
                reason=reason, retry_request_id=request_id, user_id=user_id,
            )
            expected = {"waiting_user", "waiting_stage_plan"}
            updated = self.store.update_run_status(
                run_id, expected, "waiting_stage_plan",
            )
            self.store.record_event_once(
                run_id, "stage_plan_retry_requested", request_id=request_id,
                payload={"reason": reason[:4000], "draft_digest": draft_digest},
            )
            self._planner_wake.set()
            return {"run": updated, "plan": plan}

    def tick_once(self, run_id: str | None = None) -> TickResult:
        with self._action_lock:
            result = self._tick_once(run_id)
        self._planner_wake.set()
        return result

    def _tick_once(self, run_id: str | None = None) -> TickResult:
        if run_id is not None:
            run = self.store.get_run(run_id)
            if run["status"] not in {"running", "paused", "waiting_user"}:
                return TickResult()
            try:
                return self.scheduler(run).tick(run_id=run_id)
            except Exception as exc:
                self.store.record_event(
                    run_id, "run_failed", payload={"reason": str(exc)},
                )
                self.store.update_run_status(
                    run_id, {"running", "paused"}, "failed", last_error=str(exc),
                )
                return TickResult([RunTickResult(run_id, "failed", exceptions=1)])
        result = TickResult()
        for run in self.store.list_runs(["running", "paused", "waiting_user"]):
            try:
                current = self.scheduler(run).tick(run_id=run["run_id"])
                result.runs.extend(current.runs)
            except Exception as exc:
                self.store.record_event(
                    run["run_id"], "run_failed", payload={"reason": str(exc)},
                )
                self.store.update_run_status(
                    run["run_id"], {"running", "paused"}, "failed", last_error=str(exc),
                )
                result.runs.append(RunTickResult(run["run_id"], "failed", exceptions=1))
        return result

    def detail(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        try:
            ledger = self.plans.get(tuple(run["scope"]), run["session_id"], run["user_id"])
            task = next(
                (value for value in ledger.get("tasks", []) if value.get("id") == run["task_id"]),
                None,
            )
            plan_error = ""
        except Exception as exc:
            task = None
            plan_error = str(exc)
        return {
            "run": run,
            "task": task,
            "attempts": self.store.list_attempts(run_id),
            "worktrees": [
                record for record in self.store.list_worktrees()
                if record.get("run_id") == run_id
            ],
            "events": self.store.list_events(run_id),
            "plan_error": plan_error,
            "pending_verification_commands": (
                pending_stage_verification_commands(task, run["policy"])
                if task and run.get("wait_code") == "verification_approval" else []
            ),
        }

    def delete_worktree(self, worktree_id: str, *, backup_dirty: bool = False) -> dict:
        record = self.store.get_worktree(worktree_id)
        managed_root = record.get("managed_root")
        repo_root = record.get("repo_root")
        if not managed_root or not repo_root:
            raise ValueError("Worktree record lacks safe cleanup roots")
        manager = WorktreeManager(
            PersistentWorktreeRegistry(self.store),
            repo_root=repo_root,
            managed_root=managed_root,
            event_sink=_StoreWorktreeEvents(self.store, str(record.get("run_id") or "")),
        )
        return manager.cleanup(worktree_id, backup_dirty=backup_dirty)

    def wake(self) -> None:
        self._wake.set()

    def start_background(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._planner_stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="prompt-sidecar-orchestrator", daemon=True,
        )
        self._thread.start()
        self._planner_thread = threading.Thread(
            target=self._planner_loop, name="prompt-sidecar-stage-planner", daemon=True,
        )
        self._planner_thread.start()

    def stop_background(self) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5)
        self._thread = None
        self._planner_stop.set()
        self._planner_wake.set()
        planner_thread = self._planner_thread
        if planner_thread is not None:
            planner_thread.join(timeout=5)
        self._planner_thread = None

    @property
    def background_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick_once()
            except Exception:
                # Durable run errors are recorded by the scheduler; a loop failure must not kill
                # the resident service. The next tick re-reads authoritative state.
                pass
            self._wake.wait(self.poll_interval)
            self._wake.clear()

    def _planner_loop(self) -> None:
        while not self._planner_stop.is_set():
            try:
                self.process_pending_stage_plans()
            except Exception:
                # Durable stage-plan failures are recorded by the processor.
                pass
            self._planner_wake.wait(self.poll_interval)
            self._planner_wake.clear()
