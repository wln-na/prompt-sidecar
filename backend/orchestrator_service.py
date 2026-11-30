"""Coordination, dispatch routing and optional background loop for orchestrator runs."""

from __future__ import annotations

import threading
import uuid
from pathlib import Path
from typing import Callable

from continuation_plan import PlanManager, active_task, selectable_items
from orchestrator_l0 import L0Dispatcher
from orchestrator_l1 import L1Dispatcher
from orchestrator_policy import PolicyEngine, RiskLevel
from orchestrator_scheduler import OrchestratorScheduler, RunTickResult, TickResult
from orchestrator_store import OrchestratorStore, PersistentWorktreeRegistry, StateConflict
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
    ) -> None:
        self.policy = policy
        self.l0 = L0Dispatcher(bridge, policy=policy)
        self.l1 = (
            L1Dispatcher(bridge, worktree_manager, policy=policy)
            if worktree_manager is not None else None
        )

    def _decision(self, run: dict, task: dict, item: dict):
        return self.policy.decide(run, task, item)

    def _target(self, run: dict, task: dict, item: dict):
        decision = self._decision(run, task, item)
        if decision.risk_level is RiskLevel.L0:
            return self.l0
        if decision.risk_level is RiskLevel.L1 and self.l1 is not None:
            return self.l1
        raise RuntimeError("Item exceeds the automatic L0/L1 boundary")

    def __call__(self, run: dict, task: dict, item: dict) -> dict:
        decision = self._decision(run, task, item)
        if decision.risk_level is RiskLevel.L0:
            return self.l0(run, task, item)
        if decision.risk_level is RiskLevel.L1 and self.l1 is not None:
            return self.l1(run, task, item)
        return decision.as_dict()

    def resources(self, run: dict, task: dict, item: dict) -> list[str]:
        return self.__call__(run, task, item).get("resources", [])

    def prepare(self, run: dict, task: dict, item: dict) -> dict:
        return self._target(run, task, item).prepare(run, task, item)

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
    ) -> None:
        self.store = store
        self.plans = plans
        self.bridge_resolver = bridge_resolver
        self.worktree_root = Path(worktree_root)
        self.poll_interval = max(0.05, float(poll_interval))
        self.scheduler_factory = scheduler_factory or self._build_scheduler
        self._schedulers: dict[str, OrchestratorScheduler] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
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
        policy_value.setdefault("auto_accept_l1", False)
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
        worktree_manager = None
        if repo_root:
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
            bridge, policy=policy, worktree_manager=worktree_manager,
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

    def start_run(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if run["status"] == "running":
            return run
        if run["status"] != "created":
            raise StateConflict("only created runs can start")
        self.store.record_event(run_id, "run_started")
        started = self.store.update_run_status(run_id, "created", "running")
        self.wake()
        return started

    def pause_run(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if run["status"] != "running":
            raise StateConflict("only running runs can pause")
        result = self.store.update_run_status(run_id, "running", "paused")
        self.store.record_event(run_id, "run_paused")
        return result

    def resume_run(self, run_id: str) -> dict:
        run = self.store.get_run(run_id)
        if run["status"] != "paused":
            raise StateConflict("only paused runs can resume")
        result = self.store.update_run_status(run_id, "paused", "running")
        self.store.record_event(run_id, "run_resumed")
        self.wake()
        return result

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

    def retry(self, run_id: str, item_id: str, *, reason: str) -> dict:
        with self._action_lock:
            run = self.store.get_run(run_id)
            return self.scheduler(run).retry(run_id, item_id, reason=reason)

    def approve_item(self, run_id: str, item_id: str, *, reason: str = "") -> dict:
        run = self.store.get_run(run_id)
        ledger = self.plans.get(tuple(run["scope"]), run["session_id"], run["user_id"])
        task = next(
            (value for value in ledger.get("tasks", []) if value.get("id") == run["task_id"]),
            None,
        )
        if task is None:
            raise StateConflict("task not found")
        item = next((value for value in task.get("items", []) if value.get("id") == item_id), None)
        if item is None or not item.get("requires_approval"):
            raise ValueError("Item does not require an explicit execution approval")
        plan = self.plans.update(
            tuple(run["scope"]), run["session_id"], expected_version=ledger["version"],
            task_id=task["id"], action="approve", item_id=item_id,
            reason=reason or "用户在目标与待办中批准执行", user_id=run["user_id"],
        )
        self.store.record_event(
            run_id, "item_approved", item_id=item_id,
            payload={"reason": reason or "用户在目标与待办中批准执行"},
        )
        self.wake()
        return plan

    def tick_once(self, run_id: str | None = None) -> TickResult:
        with self._action_lock:
            return self._tick_once(run_id)

    def _tick_once(self, run_id: str | None = None) -> TickResult:
        if run_id is not None:
            run = self.store.get_run(run_id)
            if run["status"] not in {"running", "paused"}:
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
        for run in self.store.list_runs(["running", "paused"]):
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
        self._thread = threading.Thread(
            target=self._loop, name="prompt-sidecar-orchestrator", daemon=True,
        )
        self._thread.start()

    def stop_background(self) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5)
        self._thread = None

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
