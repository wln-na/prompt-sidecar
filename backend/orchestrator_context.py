"""Minimal deterministic task envelopes for Worker sessions."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import PurePosixPath
from typing import Mapping

from orchestrator_result import completion_criteria_contract


_SENSITIVE_NAMES = {
    ".env", ".netrc", "credentials", "credentials.json", "id_dsa", "id_ecdsa",
    "id_ed25519", "id_rsa", "secrets", "secrets.json", "token", "token.json",
}
_SENSITIVE_SUFFIXES = {".key", ".p12", ".pem", ".pfx", ".token"}


def _strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(
        item.strip() for item in value if isinstance(item, str) and item.strip()
    ))


def _safe_relative(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        return ""
    if any(
        part.casefold() in _SENSITIVE_NAMES
        or part.casefold().startswith(".env.")
        or part.casefold().endswith(tuple(_SENSITIVE_SUFFIXES))
        for part in path.parts
    ):
        return ""
    return path.as_posix()


def _policy_dict(policy: object) -> dict:
    if isinstance(policy, dict):
        return policy
    if hasattr(policy, "as_dict"):
        return policy.as_dict()
    if hasattr(policy, "__dataclass_fields__"):
        value = asdict(policy)
        risk = value.get("risk_level")
        value["risk_level"] = getattr(risk, "value", str(risk))
        value["resources"] = list(value.get("resources", ()))
        return value
    raise ValueError("policy must be a dict or PolicyDecision")


def build_task_envelope(
    *,
    run: dict,
    task: dict,
    item: dict,
    worktree: dict | None,
    policy: object,
    dependency_results: Mapping[str, dict] | None = None,
) -> str:
    """Return a compact JSON envelope with refs and summaries, never full history."""
    decision = _policy_dict(policy)
    dependencies = dependency_results or {}
    input_refs: list[str] = []
    source_turn = str(item.get("source_turn_id") or "").strip()
    if source_turn:
        input_refs.append(source_turn)
    summaries: list[dict] = []
    for dependency_id in _strings(item.get("depends_on")):
        result = dependencies.get(dependency_id)
        if not isinstance(result, dict):
            continue
        ref = str(result.get("ref") or "").strip()
        summary = str(result.get("summary") or "").strip()[:500]
        if ref:
            input_refs.append(ref)
        if ref or summary:
            summaries.append({
                "item_id": dependency_id,
                "ref": ref,
                "summary": summary,
            })
    constraints = list(dict.fromkeys([
        *_strings(task.get("persistent_constraints")),
        *_strings(task.get("constraints")),
    ]))
    if decision.get("risk_level") == "L0":
        constraints.append("此事项授权范围为读取和验证，保持项目文件和远端状态不变。")
    if (run.get("policy") or {}).get("worker_mode") == "shared":
        constraints.append(
            "沿用此前事项已核实的上下文。宿主提供原生 subagent 时，可委派相互独立的"
            "调查或审查工作，由当前 Worker 汇总结果并负责本事项验收。"
        )
    criteria = _strings(item.get("completion_criteria"))
    criteria_contract = completion_criteria_contract(criteria)
    envelope = {
        "run_id": str(run.get("run_id") or ""),
        "item_id": str(item.get("id") or ""),
        "goal": str(task.get("goal") or ""),
        "scope": str(item.get("reason") or item.get("title") or ""),
        "input_refs": list(dict.fromkeys(input_refs)),
        "dependency_results": summaries,
        "constraints": constraints,
        "completion_criteria": criteria,
        "completion_criteria_contract": criteria_contract,
        "reporting_requirements": [
            f"最终结果必须包含事项 ID：{item.get('id') or ''}",
            "最终结果必须是单个 JSON 对象，字段包含 run_id、item_id、status、summary、completion_criteria。",
            "completion_criteria 必须逐项返回 criterion_id、passed、evidence；所有完成条件通过时 status 必须为 completed。",
            "按完成条件执行必要检查，并在 evidence 写明实际检查和结果或可核对的出处。",
            "不得只返回自然语言总结；无法满足的条件必须标记 passed=false 并说明证据。",
        ],
        "write_paths": [
            value for value in (_safe_relative(path) for path in _strings(item.get("write_paths")))
            if value
        ],
        "target": {
            "source": str(run.get("source") or ""),
            "session_id": str(run.get("session_id") or ""),
            "worktree": str((worktree or {}).get("path") or ""),
        },
        "risk_level": str(decision.get("risk_level") or ""),
        "execution_policy": (
            "approval_required"
            if decision.get("requires_approval") or not decision.get("allowed")
            else "auto_local"
        ),
        "resource_locks": [str(value) for value in decision.get("resources", [])],
        "result_contract": {
            "format": "json_object",
            "status": "completed|failed|blocked",
            "completion_criteria": criteria_contract,
        },
    }
    return json.dumps(envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
