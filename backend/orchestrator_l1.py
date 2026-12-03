"""L1 execution and verification in the selected project directory."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Callable

from bridges.contracts import BridgeSendRequest, SessionBridge
from orchestrator_context import build_task_envelope
from orchestrator_policy import PolicyEngine
from orchestrator_result import evaluate_worker_result
from orchestrator_turns import resolve_worker_turn
from verification_profile import (
    default_verification_commands,
    derive_verification_profile,
    filter_verification_commands,
    validate_verification_authorization,
)
from worktree_manager import WorktreeError, WorktreeManager


_FORBIDDEN_RESULT = re.compile(
    r"\b(?:merged|pushed|published|deployed|created\s+pull\s+request)\b",
    re.IGNORECASE,
)


def _truncate(value: str, limit: int = 4000) -> str:
    return value[-limit:] if len(value) > limit else value


class L1Dispatcher:
    """Dispatch a write item and verify its result in its execution directory."""

    def __init__(
        self,
        bridge: SessionBridge,
        worktrees: WorktreeManager | None,
        *,
        policy: PolicyEngine | None = None,
        base_ref: str = "HEAD",
        worker_model_id: str = "",
        verification_runner: (
            Callable[[list[str], str], subprocess.CompletedProcess[str]] | None
        ) = None,
        verification_timeout: int = 300,
        checkout: str = "",
    ) -> None:
        self.bridge = bridge
        self.worktrees = worktrees
        self.policy = policy or PolicyEngine()
        self.base_ref = base_ref
        self.worker_model_id = worker_model_id
        self.verification_runner = verification_runner or self._run_verification
        self.verification_timeout = verification_timeout
        self.checkout = checkout

    def __call__(self, run: dict, task: dict, item: dict) -> dict:
        decision = self.policy.decide(run, task, item).as_dict()
        resources = [
            value for value in decision.get("resources", [])
            if not str(value).startswith("repo:")
        ]
        resources.extend(self.resources(run, task, item))
        decision["resources"] = list(dict.fromkeys(str(value) for value in resources))
        return decision

    def resources(self, run: dict, task: dict, item: dict) -> list[str]:
        return [f"worktree:{run['run_id']}:{item['id']}"]

    def _run_policy(self, run: dict) -> dict:
        value = run.get("policy")
        return value if isinstance(value, dict) else {}

    def _store(self):
        return getattr(self.worktrees.registry, "store", None)

    def _find_worktree(self, run: dict, item: dict) -> dict | None:
        store = self._store()
        if store is None:
            return None
        candidates = [
            record for record in store.list_worktrees()
            if record.get("run_id") == run["run_id"]
            and record.get("item_id") == item["id"]
            and record.get("state") != "deleted"
        ]
        return candidates[-1] if candidates else None

    def check_preparation(self, run: dict, item: dict) -> None:
        if self.bridge.capabilities().get("worker_execution") is not True:
            raise RuntimeError("当前桥接不支持 Worker 执行权限")
        if self._run_policy(run).get("verification_mode") != "worker":
            self._verification_selection(run, item)

    def prepare(self, run: dict, task: dict, item: dict) -> dict:
        self.check_preparation(run, item)
        if self.worktrees is None:
            raise RuntimeError("L1 isolated execution requires a worktree manager")
        policy = self._run_policy(run)
        store = self._store()
        worker = store.find_worker_session(run["run_id"], item["id"]) if store else None
        worktree = self._find_worktree(run, item)
        if worktree is None:
            request = {
                "run_id": run["run_id"],
                "item_id": item["id"],
                "item_key": str(item.get("key") or item["id"]),
                "base_ref": str(policy.get("base_ref") or self.base_ref),
                "copy_paths": item.get("copy_paths") or policy.get("copy_paths") or [],
                "link_paths": item.get("link_paths") or policy.get("link_paths") or [],
                "bootstrap_commands": (
                    item.get("bootstrap_commands") or policy.get("bootstrap_commands") or []
                ),
            }
            worktree = self.worktrees.create(request)
        leased = self.worktrees.lease(worktree["id"], item["id"], "write")
        session_id = str((worker or {}).get("session_id") or "").strip()
        model_id = str(
            (worker or {}).get("model_id") or self.worker_model_id
            or policy.get("worker_model_id") or ""
        ).strip()
        if not session_id:
            capability = self.bridge.capabilities().get("session_creation", {})
            if not capability.get("supported", False):
                raise RuntimeError("Bridge cannot create an L1 Worker session")
            created = self.bridge.create_session(
                model_id=model_id,
                cwd=leased["path"],
                title=f"Sidecar L1 · {str(item.get('title') or item['id'])[:80]}",
            )
            session_id = str(created.get("session_id") or "").strip()
            model_id = str(created.get("model_id") or model_id).strip()
        if not session_id or session_id == run.get("session_id"):
            raise RuntimeError("Bridge returned no dedicated L1 Worker session")
        return {
            "source": self.bridge.source,
            "adapter": getattr(self.bridge, "adapter", ""),
            "session_id": session_id,
            "model_id": model_id,
            "worktree_id": leased["id"],
            "cwd": leased["path"],
        }

    def _worktree(self, run: dict, item: dict, worker: dict) -> dict | None:
        if self.checkout and not worker.get("worktree_id"):
            return None
        store = self._store()
        if store is None:
            raise RuntimeError("L1 requires a persistent worktree registry")
        return store.get_worktree(worker["worktree_id"])

    def _message(self, run: dict, task: dict, item: dict, worker: dict) -> str:
        worktree = self._worktree(run, item, worker)
        decision = self.policy.decide(run, task, item)
        target_run = {
            **run, "source": self.bridge.source, "session_id": worker["session_id"],
        }
        return build_task_envelope(
            run=target_run, task=task, item=item, worktree=worktree, policy=decision,
        )

    def send(
        self, run: dict, task: dict, item: dict, worker: dict, attempt: dict,
    ) -> dict:
        message = self._message(run, task, item, worker)
        model_selection = self.bridge.capabilities().get("model_selection", {})
        send_model_id = (
            str(worker.get("model_id") or "")
            if model_selection.get("mode") == "dynamic" else ""
        )
        request: BridgeSendRequest = {
            "source": self.bridge.source,
            "session_id": worker["session_id"],
            "message": message,
            "mode": "queue",
            "model_id": send_model_id,
            "resume": True,
        }
        if worker["session_id"] == run.get("session_id"):
            raise RuntimeError("Worker execution requires a dedicated session")
        result = self.bridge.send_worker(request)
        if result.get("accepted"):
            return {
                "status": "sent",
                "request_text": message,
                "turn_id": str(result.get("turn_id") or ""),
                "sent_turn_id": str(
                    result.get("turn_id") or result.get("run_id") or result.get("queue_id") or ""
                ),
                "resume_warning": str(result.get("resume_warning") or ""),
                "client_user_message_id": str(
                    result.get("client_user_message_id") or ""
                ),
                "reason": "",
            }
        return {
            "status": "failed",
            "request_text": message,
            "reason": str(result.get("stop_reason") or result.get("delivery") or "send rejected"),
        }

    def _run_verification(
        self, command: list[str], cwd: str,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            command,
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
            shell=False,
            timeout=self.verification_timeout,
        )

    def _verification_selection(
        self, run: dict, item: dict,
    ) -> tuple[list[list[str]], list[dict], str]:
        policy = self._run_policy(run)
        policy_commands = (
            policy.get("verification_commands")
            or policy.get("verification_allowlist")
            or []
        )
        # Existing runs created before verification_commands was persisted still carry
        # the exact user-approved commands in verification_allowlist.
        commands = item.get("verification_commands")
        if not commands and policy.get("verification_by_stage"):
            commands = default_verification_commands(item.get("write_paths") or [])
        commands = commands or policy_commands
        if (item.get("verification_commands_defaulted") and policy_commands
                and not policy.get("verification_by_stage")):
            commands = policy_commands
        if not isinstance(commands, list) or not commands:
            raise ValueError("No verification commands configured")
        # Only the explicit run policy can authorize commands, never a model-proposed item.
        allowlist = policy.get("verification_allowlist", [])
        if not isinstance(allowlist, list):
            raise ValueError("Invalid verification allowlist")
        for command in commands:
            if not isinstance(command, list) or not command or any(
                not isinstance(part, str) or not part or "\x00" in part for part in command
            ):
                raise ValueError("Invalid verification command")
            if not policy.get("verification_by_stage") and command not in allowlist:
                raise ValueError("Verification command is not allowlisted")
        authorized, authorization_error = validate_verification_authorization(policy)
        if not authorized:
            raise ValueError(authorization_error)
        profile_paths = item.get("write_paths") or []
        if not policy.get("verification_by_stage"):
            profile_paths = policy.get("allowed_write_paths") or profile_paths
        profile = derive_verification_profile(profile_paths)
        selected, skipped = filter_verification_commands(commands, profile)
        if not selected:
            raise ValueError("No applicable verification commands configured")
        if any(command not in allowlist for command in selected):
            raise ValueError("Verification command is not allowlisted")
        return selected, skipped, profile

    def _verification_commands(self, run: dict, item: dict) -> list[list[str]]:
        commands, _, _ = self._verification_selection(run, item)
        return commands

    def _verify(self, run: dict, task: dict, item: dict, worktree: dict | None) -> tuple[bool, dict]:
        try:
            commands, skipped, profile = self._verification_selection(run, item)
        except ValueError as exc:
            return False, {
                "reason": str(exc), "results": [], "skipped_commands": [],
            }
        results: list[dict] = []
        # Validate the complete batch before any command can have side effects.
        for command in commands:
            try:
                completed = self.verification_runner(
                    command, worktree["path"] if worktree else self.checkout,
                )
            except Exception as exc:
                results.append({
                    "argv": command, "returncode": None, "stdout": "", "stderr": str(exc),
                })
                return False, {
                    "reason": "Verification command failed to run",
                    "results": results,
                    "verification_profile": profile,
                    "skipped_commands": skipped,
                }
            results.append({
                "argv": command,
                "returncode": completed.returncode,
                "stdout": _truncate(completed.stdout or ""),
                "stderr": _truncate(completed.stderr or ""),
            })
            if completed.returncode != 0:
                return False, {
                    "reason": "Verification command failed",
                    "results": results,
                    "verification_profile": profile,
                    "skipped_commands": skipped,
                }
        return True, {
            "reason": "Verification passed",
            "results": results,
            "verification_profile": profile,
            "skipped_commands": skipped,
        }

    def _mark_dirty_if_needed(self, worktree: dict) -> None:
        status = self.worktrees.runner(["status", "--porcelain"], Path(worktree["path"]))
        if status.returncode == 0 and status.stdout.strip() and worktree["state"] != "dirty":
            try:
                self.worktrees.mark(worktree["id"], "dirty")
            except WorktreeError:
                pass

    def observe(
        self, run: dict, task: dict, item: dict, worker: dict, attempt: dict,
    ) -> dict:
        snapshot = self.bridge.read_turns(worker["session_id"])
        request_text = str((attempt.get("result") or {}).get("request_text") or "").strip()
        if not request_text:
            request_text = self._message(run, task, item, worker)
        correlation = resolve_worker_turn(snapshot, attempt, request_text)
        if correlation["status"] in {"waiting", "in_progress"}:
            return {"status": "started", "turn_id": correlation.get("turn_id") or ""}
        if correlation["status"] != "ready":
            return {
                "status": "unknown",
                "turn_id": correlation.get("turn_id") or "",
                "reason": correlation.get("reason") or "Worker result correlation failed",
            }
        final_result = str(correlation.get("final_result") or "").strip()
        turn_id = str(correlation.get("turn_id") or "")
        completion = evaluate_worker_result(
            final_result,
            run_id=run["run_id"],
            item_id=item["id"],
            completion_criteria=item.get("completion_criteria", []),
        )
        if not completion["valid"]:
            return {
                "status": "failed" if completion.get("conclusion") == "failed" else "unknown",
                "turn_id": turn_id,
                "reason": completion["reason"],
            }
        if _FORBIDDEN_RESULT.search(final_result):
            return {
                "status": "failed", "turn_id": turn_id,
                "reason": "Worker result includes a forbidden merge or publish action",
            }
        worktree = self._worktree(run, item, worker)
        if worktree:
            self._mark_dirty_if_needed(worktree)
        if self._run_policy(run).get("verification_mode") == "worker":
            passed, verification = True, {
                "mode": "worker", "reason": "Worker 已提交逐项验收证据",
            }
        else:
            passed, verification = self._verify(run, task, item, worktree)
        evidence = json.dumps({
            "final_result": _truncate(final_result, 16_000),
            "verification": verification,
        }, ensure_ascii=False, sort_keys=True)
        if not passed:
            return {
                "status": "failed",
                "turn_id": turn_id,
                "reason": verification["reason"],
                "evidence": evidence,
                "item_status": "blocked",
                "auto_accept": False,
            }
        decision = self.policy.decide(run, task, item)
        auto_accept = decision.auto_accept
        return {
            "status": "result_ready",
            "turn_id": turn_id,
            "evidence": evidence,
            "item_status": "completed" if auto_accept else "awaiting_acceptance",
            "auto_accept": auto_accept,
            "reason": verification["reason"],
        }
