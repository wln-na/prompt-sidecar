"""Read-only L0 worker dispatch through an existing SessionBridge."""

from __future__ import annotations

import json
import re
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
    """Create/reuse a read-only Worker session and verify deterministic evidence."""

    def __init__(
        self,
        bridge: SessionBridge,
        *,
        policy: PolicyEngine | None = None,
        worker_session_id: str = "",
        worker_model_id: str = "",
        cwd: str = "",
    ) -> None:
        self.bridge = bridge
        self.policy = policy or PolicyEngine()
        self.worker_session_id = worker_session_id
        self.worker_model_id = worker_model_id
        self.cwd = cwd

    def __call__(self, run: dict, task: dict, item: dict) -> dict:
        decision = self.policy.decide(run, task, item).as_dict()
        decision["resources"] = list(dict.fromkeys([
            *decision.get("resources", []), *self.resources(run, task, item),
        ]))
        return decision

    def resources(self, run: dict, task: dict, item: dict) -> list[str]:
        session_id = self._configured_session_id(run)
        return [f"session:{self.bridge.source}:{session_id or 'new:' + run['run_id']}"]

    def _run_policy(self, run: dict) -> dict:
        value = run.get("policy")
        return value if isinstance(value, dict) else {}

    def _configured_session_id(self, run: dict) -> str:
        return str(
            self.worker_session_id or self._run_policy(run).get("worker_session_id") or ""
        ).strip()

    def prepare(self, run: dict, task: dict, item: dict) -> dict:
        self._require_read_only_execution()
        policy = self._run_policy(run)
        model_id = str(
            self.worker_model_id or policy.get("worker_model_id") or ""
        ).strip()
        cwd = str(self.cwd or policy.get("worker_cwd") or "").strip()
        session_id = self._configured_session_id(run)
        if not session_id and policy.get("use_parent_session") is True:
            session_id = str(run.get("session_id") or "").strip()
        if not session_id:
            capability = self.bridge.capabilities().get("session_creation", {})
            if capability.get("supported", False):
                created = self.bridge.create_session(
                    model_id=model_id,
                    cwd=cwd,
                    title=f"Sidecar L0 · {str(item.get('title') or item['id'])[:80]}",
                )
                session_id = str(created.get("session_id") or "").strip()
                model_id = str(created.get("model_id") or model_id).strip()
                if not session_id:
                    raise RuntimeError("Bridge returned no Worker session ID")
            elif policy.get("allow_parent_session_fallback") is True:
                session_id = str(run.get("session_id") or "").strip()
            if not session_id:
                raise RuntimeError("Bridge cannot create or safely reuse an L0 Worker session")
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
        self._require_read_only_execution()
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
        result = self.bridge.send_read_only(request)
        if result.get("accepted"):
            return {
                "status": "sent",
                "request_text": message,
                "sent_turn_id": str(result.get("run_id") or result.get("queue_id") or ""),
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

    def _require_read_only_execution(self) -> None:
        if self.bridge.capabilities().get("read_only_execution") is not True:
            raise RuntimeError("Bridge cannot enforce read-only Worker execution")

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
