"""Read-only L0 worker dispatch through an existing SessionBridge."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from bridges.contracts import BridgeSendRequest, SessionBridge
from orchestrator_context import build_task_envelope
from orchestrator_policy import PolicyEngine
from orchestrator_result import evaluate_worker_result
from orchestrator_turns import resolve_worker_turn


_FORBIDDEN_RESULT = re.compile(
    r"\b(?:merged|pushed|published|deployed|deleted|created\s+pull\s+request)\b",
    re.IGNORECASE,
)


class L0Dispatcher:
    """Dispatch a read-only task to a dedicated Worker and verify its evidence."""

    def __init__(
        self,
        bridge: SessionBridge,
        *,
        policy: PolicyEngine | None = None,
        worker_model_id: str = "",
        cwd: str = "",
        find_shared_worker: Callable[[str], dict | None] | None = None,
    ) -> None:
        self.bridge = bridge
        self.policy = policy or PolicyEngine()
        self.worker_model_id = worker_model_id
        self.cwd = cwd
        self.find_shared_worker = find_shared_worker

    def unavailable_reason(self, run: dict, task: dict, item: dict) -> str:
        if self.bridge.capabilities().get("worker_execution") is not True:
            return "当前桥接不支持 Worker 执行权限，已停止自动派发该事项"
        return ""

    def __call__(self, run: dict, task: dict, item: dict) -> dict:
        decision = self.policy.decide(run, task, item).as_dict()
        decision["resources"] = list(dict.fromkeys([
            *decision.get("resources", []), *self.resources(run, task, item),
        ]))
        return decision

    def resources(self, run: dict, task: dict, item: dict) -> list[str]:
        return [f"session:{self.bridge.source}:new:{run['run_id']}"]

    def _run_policy(self, run: dict) -> dict:
        value = run.get("policy")
        return value if isinstance(value, dict) else {}

    def prepare(self, run: dict, task: dict, item: dict) -> dict:
        reason = self.unavailable_reason(run, task, item)
        if reason:
            raise RuntimeError(reason)
        policy = self._run_policy(run)
        model_id = str(
            self.worker_model_id or policy.get("worker_model_id") or ""
        ).strip()
        cwd = str(self.cwd or policy.get("worker_cwd") or "").strip()
        created = self.find_shared_worker(run["run_id"]) if self.find_shared_worker else None
        if not created:
            if not self.bridge.capabilities().get("session_creation", {}).get("supported"):
                raise RuntimeError("Bridge cannot create a dedicated Worker session")
            if self.find_shared_worker:
                title = f"Sidecar · {str(task.get('goal') or task['id'])[:80]}"
            else:
                title = f"Sidecar L0 · {str(item.get('title') or item['id'])[:80]}"
            created = self.bridge.create_session(model_id=model_id, cwd=cwd, title=title)
        session_id = str(created.get("session_id") or "").strip()
        model_id = str(created.get("model_id") or model_id).strip()
        if not session_id or session_id == run.get("session_id"):
            raise RuntimeError("Bridge returned no dedicated L0 Worker session")
        return {
            "source": self.bridge.source,
            "adapter": getattr(self.bridge, "adapter", ""),
            "session_id": session_id,
            "model_id": model_id,
            "worktree_id": "",
            "cwd": cwd,
        }

    def _message(
        self, run: dict, task: dict, item: dict, worker: dict | None = None,
    ) -> str:
        decision = self.policy.decide(run, task, item)
        target_run = (
            {**run, "source": self.bridge.source, "session_id": worker["session_id"]}
            if worker else run
        )
        return build_task_envelope(
            run=target_run, task=task, item=item, worktree=None, policy=decision,
        )

    def send(
        self, run: dict, task: dict, item: dict, worker: dict, attempt: dict,
    ) -> dict:
        reason = self.unavailable_reason(run, task, item)
        if reason:
            raise RuntimeError(reason)
        if worker["session_id"] == run.get("session_id"):
            raise RuntimeError("Worker execution requires a dedicated session")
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
        result = self.bridge.send_worker(request)
        if result.get("accepted"):
            return {
                "status": "sent",
                "turn_id": str(result.get("turn_id") or ""),
                "request_text": message,
                "sent_turn_id": str(
                    result.get("turn_id") or result.get("run_id")
                    or result.get("queue_id") or ""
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
        if not final_result:
            return {
                "status": "unknown", "turn_id": turn_id,
                "reason": "Worker final result is empty",
            }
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
                "reason": "Read-only result appears to include a forbidden write action",
            }
        return {
            "status": "result_ready",
            "turn_id": turn_id,
            "evidence": final_result,
            "item_status": "completed",
            "auto_accept": True,
            "reason": "L0 completion predicate passed",
        }
