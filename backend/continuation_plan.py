"""Incremental continuation planning with evidence and explicit user acceptance."""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
import re
from datetime import datetime, timezone

from continuation_store import ContinuationStore, PlanConflict
from stage_planning import canonical_context_digest, normalize_stage_plan, stage_source_verified
from verification_profile import derive_verification_profile


TERMINAL = {"completed", "cancelled", "superseded", "skipped"}
EXECUTING = {"in_progress", "awaiting_acceptance"}
TASK_STATUSES = {"active", "archived"}
ACTIVATION_CONDITIONS = {"always", "on_dependency_failure", "manual"}
APPROVAL_STATUSES = {"not_required", "pending", "approved", "rejected"}
_HIGH_RISK_ACTIONS = {
    "delete", "deploy", "force_push", "force-push", "merge", "publish",
    "push", "release", "reset", "rewrite",
}
_APPROVAL_TERMS = (
    "明确授权", "人工授权", "等待用户批准", "等待用户授权", "批准执行",
    "approval required",
)
STAGE_SEQUENCE = (
    "analysis", "design", "pre_implementation_verification",
    "implementation", "verification",
)
STAGES = set(STAGE_SEQUENCE)
STAGE_ORDER = {stage: index for index, stage in enumerate(STAGE_SEQUENCE)}
STAGE_GRAPH_VERSION = 2
STAGE_ENTRY_STATUSES = {"planning", "awaiting_approval", "approved", "rejected", "failed"}
PLANNING_MODES = {
    "execute_existing", "replan_same_task", "stage_completion", "goal_complete",
    "new_task", "direction_review",
}
ANALYSIS_STATES = {
    "dispatchable", "executing", "awaiting_acceptance", "stage_completed",
    "waiting_stage_plan", "waiting_stage_approval", "failed", "rejected", "goal_complete",
    "needs_user_decision",
}
_STAGE_COMPLETION_MARKERS = {
    "analysis": (
        "分析已完成", "分析完成", "调查完成", "根因已确认", "根因已定位",
        "analysis completed", "analysis complete", "root cause identified",
    ),
    "design": (
        "设计已完成", "设计完成", "方案已完成", "方案完成", "方案已确认",
        "方案确认", "设计已确认",
        "design completed", "design complete", "design confirmed", "design approved",
    ),
    "pre_implementation_verification": (
        "实施前验证已完成", "实施前验证通过", "前置验证已完成", "前置验证通过",
        "基线核验完成", "就绪验证通过", "pre-implementation verification completed",
        "pre-implementation verification passed", "preflight verification passed",
    ),
    "implementation": (
        "实现已完成", "实现完成", "代码已完成", "代码已合并", "实现已合并",
        "单元测试通过", "implementation completed", "implementation complete",
        "code merged", "unit tests passed",
    ),
    "verification": (
        "验证已完成", "验证完成", "验证通过", "兼容性验证通过", "升级验证通过",
        "验收通过", "verification completed", "verification complete",
        "verification passed", "acceptance passed",
    ),
}
_STAGE_ACTIVITY_PATTERNS = {
    "analysis": (r"(开始|正在|继续|请|需要)[^，,；;。！？\n]{0,12}(分析|调查|核查)",
                 r"本轮(只|仅)(做|做的是)?\s*.{0,4}(分析|调查|核查)",
                 r"(分析|调查|核查)(中|阶段)",
                 r"\b(start|begin|continue|please|need|required).{0,40}analys"),
    "design": (r"(开始|正在|继续|请|需要)[^，,；;。！？\n]{0,12}(设计|方案)",
               r"本轮(只|仅)(做|做的是)?\s*.{0,4}(设计|方案)",
               r"设计(中|阶段)",
               r"\b(start|begin|continue|please|need|required).{0,40}design"),
    "pre_implementation_verification": (
        r"(开始|正在|继续|请|需要)[^，,；;。！？\n]{0,12}(实施前验证|前置验证|基线核验|就绪验证)",
        r"本轮(只|仅)(做|做的是)?\s*.{0,8}(实施前验证|前置验证|基线核验|就绪验证)",
        r"(实施前验证|前置验证|基线核验|就绪验证)(中|阶段)",
        r"\b(start|begin|continue|please|need|required).{0,50}(preflight|pre-implementation verification)",
    ),
    "implementation": (r"(开始|正在|继续|请|需要)[^，,；;。！？\n]{0,12}(实现|实施|编码|开发)",
                       r"本轮(只|仅)(做|做的是)?\s*.{0,4}(实现|实施|编码|开发)",
                       r"(实现|实施|编码|开发)(中|阶段)",
                       r"\b(start|begin|continue|please|need|required).{0,40}(implement|implementation)"),
    "verification": (r"(开始|正在|继续|请|需要)[^，,；;。！？\n]{0,12}(验证|核验|测试|验收)",
                     r"本轮(只|仅)(做|做的是)?\s*.{0,4}(验证|核验|测试|验收)",
                     r"(验证|核验|测试|验收)(中|阶段)", r"兼容性验证",
                     r"\b(start|begin|continue|please|need|required).{0,40}verif"),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(text for entry in value if (text := _text(entry))))


def _commands(value: object) -> list[list[str]]:
    if not isinstance(value, list):
        return []
    result: list[list[str]] = []
    seen: set[tuple[str, ...]] = set()
    for entry in value:
        if not isinstance(entry, list) or not entry or any(
            not isinstance(part, str) or not part.strip() or "\x00" in part for part in entry
        ):
            continue
        command = [part.strip() for part in entry]
        identity = tuple(command)
        if identity not in seen:
            seen.add(identity)
            result.append(command)
    return result


def _union_commands(old: object, new: object) -> list[list[str]]:
    return _commands([*_commands(old), *_commands(new)])


def _union(old: list, new: list) -> list:
    return list(dict.fromkeys([*old, *new]))


def _action_tokens(value: object) -> set[str]:
    """Extract controlled action words from short command-like phrases."""
    tokens: set[str] = set()
    for action in _strings(value):
        normalized = action.casefold().replace("-", "_")
        tokens.update(re.findall(r"[a-z][a-z0-9_]*", normalized))
    return tokens


def _has_high_risk_action(raw: dict) -> bool:
    actions = _action_tokens(raw.get("actions"))
    return bool(actions & {value.replace("-", "_") for value in _HIGH_RISK_ACTIONS})


def _requires_explicit_approval(raw: dict) -> bool:
    """Infer an approval gate from high-risk actions as well as model metadata."""
    if raw.get("requires_approval") is True:
        return True
    return _has_high_risk_action(raw)


def _approval_blocker(raw: dict) -> bool:
    text = " ".join(
        _text(raw.get(key)) for key in ("title", "reason", "blocker")
    ).casefold()
    return any(term.casefold() in text for term in _APPROVAL_TERMS)


def _constraint_identity(value: str) -> str:
    normalized = re.sub(r"\s+", "", value.casefold())
    return normalized.strip("，。；;：:,.!?！？")


def _normalized_text(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().casefold())


def _highest_stage(values: list[str]) -> str | None:
    return max(values, key=lambda stage: STAGE_ORDER[stage]) if values else None


def _stage_completion_hint(text: str) -> str | None:
    normalized = _normalized_text(text)
    matched = [stage for stage, markers in _STAGE_COMPLETION_MARKERS.items()
               if any(marker in normalized for marker in markers)]
    return _highest_stage(matched)


def _stage_activity_hint(text: str) -> str | None:
    # Future conditional clauses describe later work, not the stage reached now.
    current = re.sub(
        r"(?:再(?!次)|然后|之后|后续|下一步)[^，,；;。！？\n]*", "", text,
    )
    normalized = _normalized_text(current)
    matched = [stage for stage, patterns in _STAGE_ACTIVITY_PATTERNS.items()
               if any(re.search(pattern, normalized) for pattern in patterns)]
    return _highest_stage(matched)


def next_stage(stage: str) -> str | None:
    """Return the only legal successor in the fixed stage graph."""
    index = STAGE_ORDER.get(stage)
    if index is None or index + 1 >= len(STAGE_SEQUENCE):
        return None
    return STAGE_SEQUENCE[index + 1]


def _normalize_stage(stage: object, fallback: str = "analysis") -> str:
    value = _text(stage)
    return value if value in STAGES else fallback


def _normalize_task(task: dict) -> None:
    """Fill additive fields without changing a plan's persisted version."""
    previous_graph_version = task.get("stage_graph_version", 1)
    if type(previous_graph_version) is not int:
        previous_graph_version = 1
    stage = _normalize_stage(task.get("stage"))
    task["stage"] = stage
    if task.get("stage_status") not in {"in_progress", "completed"}:
        task["stage_status"] = "in_progress"
    task["stage_graph_version"] = STAGE_GRAPH_VERSION
    if not isinstance(task.get("stage_history"), list):
        task["stage_history"] = []
    if not isinstance(task.get("stage_gate_history"), list):
        task["stage_gate_history"] = []
    raw_plan_revision = task.get("plan_revision", 1)
    task["plan_revision"] = (
        raw_plan_revision if type(raw_plan_revision) is int and raw_plan_revision > 0 else 1
    )
    if not isinstance(task.get("plan_revisions"), list):
        task["plan_revisions"] = []
    entry = task.get("stage_entry")
    if not isinstance(entry, dict):
        entry = {"stage": stage, "approved": True, "basis": "legacy_initial_task"}
        task["stage_entry"] = entry
    if entry.get("stage") not in STAGES:
        entry["stage"] = stage
    entry.setdefault("approved", True)
    if not isinstance(task.get("stage_gate"), dict):
        task["stage_gate"] = {}
    gate = task["stage_gate"]
    expected_next = next_stage(stage)
    if (
        expected_next is None
        and gate.get("status") in {"planning", "awaiting_approval", "failed", "rejected"}
    ):
        reason = "实施后验证是最后一个阶段，旧阶段闸门没有下一阶段可重试。"
        _record_gate_history(task, gate, "retired", reason)
        _audit(task, "stage_gate_retired", reason=reason)
        task["stage_gate"] = {}
        gate = task["stage_gate"]
    if (
        previous_graph_version < STAGE_GRAPH_VERSION
        and gate.get("to_stage")
        and gate.get("to_stage") != expected_next
    ):
        gate.update(
            status="failed",
            from_stage=stage,
            to_stage=expected_next or "",
            error=(
                "阶段图已升级：旧阶段草稿目标不再相邻，"
                f"请重新生成 {expected_next or '下一'} 阶段计划。"
            ),
            draft={}, draft_digest="", context_digest="",
            lease_id="", lease_expires_at="", updated_at=_now(),
        )
        _audit(task, "stage_gate_invalidated", reason=gate["error"])
    for item in task.get("items", []):
        item.setdefault("key", _text(item.get("id")))
        raw_item_stage = _text(item.get("stage"))
        if not raw_item_stage:
            item["stage"] = stage
        item.setdefault("scope", "in_scope")
        item.setdefault("status", "pending")
        item.setdefault("evidence", [])
        item.setdefault("history", [])
        item.setdefault("depends_on", [])
        item.setdefault("completion_criteria", [])
        item.setdefault("actions", [])
        item.setdefault("write_paths", [])
        item["verification_commands"] = _commands(item.get("verification_commands"))
        item.setdefault("approval_scope", "")
        item.setdefault("risk_acknowledged", False)
        item.setdefault("execution_evidence", [])
        if (item.get("status") not in TERMINAL
                and item.get("approval_status") != "approved"
                and (_requires_explicit_approval(item) or _approval_blocker(item))):
            item["requires_approval"] = True
            item["approval_status"] = "pending"
            if item.get("status") == "blocked":
                item["blocker_kind"] = "approval"
        if (
            item.get("requires_approval")
            and item.get("approval_status") == "approved"
            and _has_high_risk_action(item)
            and (
                not _text(item.get("approval_scope"))
                or item.get("risk_acknowledged") is not True
            )
        ):
            item.update(
                approval_status="pending", approval_scope="",
                risk_acknowledged=False, approved_by="", approved_at="",
            )
            if item.get("status") not in TERMINAL:
                item.update(
                    status="blocked",
                    blocker="请先填写本次批准的具体范围，再勾选不可逆影响确认。",
                    blocker_kind="approval", blocker_basis="runtime",
                )
            _audit(
                item, "approval_evidence_required",
                reason="旧批准缺少具体范围或不可逆影响确认。",
            )
        legacy_revision = item.get("plan_revision")
        if type(legacy_revision) is not int or legacy_revision <= 0:
            legacy_revision = task["plan_revision"]
        item.setdefault("added_plan_revision", legacy_revision)
        item.setdefault("last_plan_revision", legacy_revision)
        # Older plans could complete a user-authorized suggestion without promoting it.
        # Treat that historical acceptance as explicit authorization so the current
        # stage can be evaluated consistently after upgrade.
        if (
            item.get("scope") == "suggested"
            and item.get("authorized_by") == "user"
            and item.get("status") in (EXECUTING | {"completed"})
        ):
            item["scope"] = "in_scope"


def _normalize_ledger(ledger: dict) -> None:
    for task in ledger.get("tasks", []):
        if isinstance(task, dict):
            _normalize_task(task)


def stage_context_digest(task: dict, gate: dict) -> str:
    """Hash the same canonical context used by the planner prompt."""
    _ = gate
    return canonical_context_digest(task)


def stage_is_complete(task: dict) -> bool:
    """Return whether the current executable stage has a non-empty terminal set."""
    current = [
        item for item in task.get("items", [])
        if item.get("stage") == task.get("stage") and item.get("scope") == "in_scope"
    ]
    return bool(current) and all(item.get("status") in TERMINAL for item in current)


def can_skip_stage(task: dict) -> bool:
    stage = task.get("stage")
    return (
        bool(next_stage(stage))
        and (task.get("stage_gate") or {}).get("status") not in {"planning", "awaiting_approval"}
        and not any(
            item.get("stage") == stage
            and (item.get("status") in EXECUTING | {"completed"} or (
                item.get("scope") == "in_scope" and item.get("status") not in TERMINAL
            ))
            for item in task.get("items", [])
        )
    )


def _stage_entry(task: dict) -> dict:
    entry = task.get("stage_entry")
    if not isinstance(entry, dict):
        entry = {"approved": True, "basis": "legacy_initial_task"}
        task["stage_entry"] = entry
    entry.setdefault("stage", task.get("stage", "analysis"))
    entry.setdefault("approved", True)
    entry.setdefault("basis", "legacy_initial_task")
    return entry


def _resolve_stage(
    proposed_stage: str, stage_quote: str, user_request: str,
) -> tuple[str | None, str | None]:
    """Keep model stage only when evidence or explicit activity supports it."""
    if proposed_stage not in STAGES:
        return None, None
    completion = _stage_completion_hint(stage_quote)
    activity = _stage_activity_hint(user_request)
    if completion and activity:
        if STAGE_ORDER[activity] > STAGE_ORDER[completion]:
            return activity, "in_progress"
        if STAGE_ORDER[activity] == STAGE_ORDER[completion]:
            return activity, "completed"
    if completion:
        if completion == proposed_stage and activity == proposed_stage:
            return proposed_stage, "in_progress"
        return completion, "completed"
    if activity:
        return activity, "in_progress"
    return proposed_stage, None


def _audit(target: dict, action: str, **details: object) -> None:
    target["updated_at"] = _now()
    target.setdefault("history", []).append({
        "action": action, "at": target["updated_at"], **details,
    })


def active_task(ledger: dict) -> dict | None:
    return next((task for task in ledger.get("tasks", [])
                 if task.get("id") == ledger.get("active_task_id")), None)


def _evidence_summary(item: dict) -> str:
    value = _text(item.get("completion_evidence"))
    if not value and isinstance(item.get("evidence"), list) and item["evidence"]:
        value = _text(item["evidence"][-1])
    try:
        parsed = json.loads(value) if value.startswith("{") else None
    except (TypeError, ValueError):
        parsed = None
    if isinstance(parsed, dict):
        value = _text(parsed.get("summary")) or value
    return value[:4000]


def _normalize_extracted_tasks(ledger: dict) -> None:
    tasks = {
        _text(task.get("id")): task for task in ledger.get("tasks", [])
        if isinstance(task, dict)
    }
    for task in tasks.values():
        for item in task.get("items", []):
            source_task_id = (
                _text(task.get("extracted_from_task_id"))
                or _text(item.get("extracted_from_task_id"))
            )
            source_task = tasks.get(source_task_id)
            if source_task is None:
                continue
            source_item_id = _text(item.get("extracted_from_item_id"))
            source_item = next(
                (entry for entry in source_task.get("items", [])
                 if _text(entry.get("id")) == source_item_id),
                None,
            )
            if source_item is None:
                continue
            references = []
            for dependency in source_item.get("depends_on", []):
                dependency_item = next(
                    (entry for entry in source_task.get("items", [])
                     if _text(entry.get("id")) == _text(dependency)),
                    None,
                )
                summary = _evidence_summary(dependency_item or {})
                if not summary:
                    continue
                references.append({
                    "item_id": _text((dependency_item or {}).get("id")),
                    "title": _text((dependency_item or {}).get("title")),
                    "turn_id": _text((dependency_item or {}).get("source_turn_id")),
                    "summary": summary,
                })
            if references and item.get("execution_evidence") != references:
                item["execution_evidence"] = references
                item["evidence"] = _union(
                    item.get("evidence", []),
                    [reference["summary"] for reference in references],
                )
                _audit(item, "execution_evidence_linked", references=len(references))
            actions = _action_tokens(item.get("actions"))
            if "rewrite" in actions:
                constraints = list(task.get("persistent_constraints", []))
                dropped = [
                    value for value in constraints
                    if "不改写历史" in value or (
                        "不清理" in value and "历史" in value and "保留" in value
                    )
                ]
                if dropped:
                    task["persistent_constraints"] = [
                        value for value in constraints if value not in dropped
                    ]
                    task["dropped_source_constraints"] = _union(
                        task.get("dropped_source_constraints", []), dropped,
                    )
                    _audit(task, "source_constraints_dropped", constraints=dropped)


def _normalize_task_statuses(ledger: dict) -> None:
    _normalize_ledger(ledger)
    _normalize_extracted_tasks(ledger)
    active_id = ledger.get("active_task_id", "")
    for task in ledger.get("tasks", []):
        if task.get("id") == active_id:
            task["task_status"] = "active"
        elif task.get("task_status") not in TASK_STATUSES:
            task["task_status"] = "archived"


def _archive_other_tasks(ledger: dict, active_task_id: str, *, revision: str) -> None:
    now = _now()
    for task in ledger.get("tasks", []):
        if task.get("id") == active_task_id:
            continue
        if task.get("task_status") == "archived":
            continue
        task.update(
            task_status="archived",
            archived_at=now,
            archive_reason="new_active_task",
            superseded_by=active_task_id,
        )
        _audit(
            task, "archived", reason="new_active_task",
            superseded_by=active_task_id, revision=revision,
        )


def activation_outcome(task: dict, item: dict) -> tuple[str, str]:
    """Return active, blocked, or skipped activation state plus its explanation."""
    condition = item.get("activation_condition", "always")
    if condition not in ACTIVATION_CONDITIONS:
        condition = "always"
    requires_approval = bool(item.get("requires_approval", False))
    approval_status = item.get("approval_status", "pending" if requires_approval else "not_required")
    if condition == "on_dependency_failure":
        dependency_id = item.get("activation_item_id") or next(
            iter(item.get("depends_on", [])), "",
        )
        dependency = next(
            (entry for entry in task.get("items", []) if entry.get("id") == dependency_id),
            None,
        )
        if dependency is None:
            return "blocked", "前置验证事项不存在，条件无法判断。"
        if dependency.get("status") == "completed":
            return "skipped", "前置验证未发现需要修复的问题，无需执行。"
        if dependency.get("status") != "blocked":
            return "blocked", "等待前置验证结果。"
    if condition == "manual" and approval_status != "approved":
        return "blocked", "等待用户批准后执行。"
    if requires_approval and approval_status != "approved":
        return "blocked", "等待用户批准后执行。"
    return "active", ""


def activation_state(task: dict, item: dict) -> tuple[bool, str]:
    """Return whether an item may enter dispatch, and the blocking reason if not."""
    outcome, reason = activation_outcome(task, item)
    return outcome == "active", reason


def _revision_summary(record: object) -> object:
    if not isinstance(record, dict):
        return record
    return {key: value for key, value in record.items() if key != "result_snapshot"}


def prompt_ledger(ledger: dict) -> dict:
    """Return only the active task's work items to the planning model."""
    _normalize_task_statuses(ledger)
    active = active_task(ledger)
    archived = [
        {
            key: task.get(key, "")
            for key in (
                "id", "goal", "task_status", "stage", "stage_status",
                "archived_at", "archive_reason", "superseded_by",
            )
        }
        for task in ledger.get("tasks", [])
        if task.get("id") != ledger.get("active_task_id")
    ]
    active_copy = copy.deepcopy(active) if active else None
    if active_copy:
        active_copy["plan_revisions"] = [
            _revision_summary(record)
            for record in active_copy.get("plan_revisions", [])
        ]
    return {
        "version": ledger.get("version", 0),
        "active_task_id": ledger.get("active_task_id", ""),
        "task_relation": ledger.get("task_relation", ""),
        "decision_required": bool(ledger.get("decision_required", False)),
        "decision_reason": ledger.get("decision_reason", ""),
        "tasks": [{
            **active_copy,
            "stage_gate": {
                key: copy.deepcopy(active.get("stage_gate", {}).get(key, ""))
                for key in ("from_stage", "to_stage", "status", "request_id", "error")
            } if active.get("stage_gate") else {},
        }] if active_copy else [],
        "archived_tasks": archived,
        "deliveries": copy.deepcopy(ledger.get("deliveries", [])),
    }


def _dependency_errors(items: list[dict]) -> dict[str, str]:
    """Walk iteratively so a long persisted plan cannot exceed Python's recursion limit."""
    indexed = {item["id"]: item for item in items}
    errors: dict[str, str] = {}
    colors: dict[str, int] = {}
    for root in indexed:
        if colors.get(root) == 2:
            continue
        stack = [(root, False)]
        path: list[str] = []
        positions: dict[str, int] = {}
        while stack:
            node, leaving = stack.pop()
            if leaving:
                colors[node] = 2
                positions.pop(node, None)
                path.pop()
                continue
            if colors.get(node) == 2:
                continue
            if colors.get(node) == 1:
                for member in path[positions[node]:]:
                    errors[member] = "循环依赖，需调整依赖关系。"
                continue
            colors[node] = 1
            positions[node] = len(path)
            path.append(node)
            stack.append((node, True))
            for dependency in reversed(indexed[node].get("depends_on", [])):
                if dependency not in indexed:
                    errors[node] = "依赖事项缺失，需补充或调整依赖关系。"
                elif colors.get(dependency) == 1:
                    for member in path[positions[dependency]:]:
                        errors[member] = "循环依赖，需调整依赖关系。"
                elif colors.get(dependency) != 2:
                    stack.append((dependency, False))
    return errors


def _sort_key(task: dict, item: dict) -> tuple:
    user_order = {value: index for index, value in enumerate(task.get("user_order", []))}
    return (
        user_order.get(item["id"], len(user_order)),
        item.get("priority", 2), item.get("order", 0), item["id"],
    )


def _ordered(task: dict) -> list[dict]:
    """Stable topological order; user ordering is the first tie breaker for ready nodes."""
    indexed = {item["id"]: item for item in task.get("items", [])}
    remaining = set(indexed)
    ordered: list[dict] = []
    while remaining:
        ready = [indexed[value] for value in remaining
                 if not any(dep in remaining for dep in indexed[value].get("depends_on", []))]
        # Invalid cycles still remain visible in the ledger.
        chosen = min(ready or [indexed[value] for value in remaining],
                     key=lambda item: _sort_key(task, item))
        ordered.append(chosen)
        remaining.remove(chosen["id"])
    return ordered


def selectable_items(
    task: dict, *, allow_parallel: bool = False, stage: str | None = None,
    scope: str | None = None,
) -> list[dict]:
    """Select executable items without crossing the current stage boundary."""
    _normalize_task(task)
    items = task.get("items", [])
    if not allow_parallel and any(item.get("status") == "in_progress" for item in items):
        return []
    indexed = {item["id"]: item for item in items}
    errors = _dependency_errors(items)
    wanted_stage = stage if stage in STAGES else ""
    return [item for item in _ordered(task)
            if item.get("status") == "pending"
            and item.get("stage") in STAGES
            and (not wanted_stage or item.get("stage") == wanted_stage)
            and (scope is None or item.get("scope", "in_scope") == scope)
            and not item.get("blocker") and item["id"] not in errors
            and activation_state(task, item)[0]
            and all(dep in indexed and indexed[dep].get("status") == "completed"
                    for dep in item.get("depends_on", [])
                    if not (item.get("activation_condition") == "on_dependency_failure"
                            and dep == item.get("activation_item_id", "")))]


def _refresh(task: dict) -> None:
    _normalize_task(task)
    items = task["items"]
    indexed = {item["id"]: item for item in items}
    errors = _dependency_errors(items)
    for item in items:
        before = (item.get("status", "pending"), item.get("blocker", ""))
        if item.get("stage") not in STAGES:
            if item.get("status") not in TERMINAL:
                item.update(
                    status="blocked", blocker="未知阶段，需先修正计划。",
                    blocker_kind="invalid_stage", blocker_basis="runtime",
                )
            continue
        if item.get("blocker_kind") == "dependency":
            item["blocker"] = ""
            item["blocker_kind"] = ""
            if item.get("status") == "blocked":
                item["status"] = "pending"
        if item.get("status") == "pending":
            problem = errors.get(item["id"], "")
            required_dependencies = [
                dep for dep in item.get("depends_on", [])
                if not (item.get("activation_condition") == "on_dependency_failure"
                        and dep == item.get("activation_item_id", ""))
            ]
            if not problem and any(indexed.get(dep, {}).get("status") != "completed"
                                   for dep in required_dependencies):
                problem = "依赖事项尚未完成。"
            if problem:
                item.update(status="blocked", blocker=problem, blocker_kind="dependency")
        if item.get("status") in {"pending", "blocked", "in_progress"}:
            outcome, activation_reason = activation_outcome(task, item)
            if outcome == "skipped":
                item.update(
                    status="skipped", blocker="", blocker_kind="", blocker_basis="",
                    skip_reason=activation_reason,
                )
            elif outcome == "blocked":
                approval_wait = bool(
                    item.get("requires_approval")
                    and item.get("approval_status") != "approved"
                    and item.get("activation_condition") != "on_dependency_failure"
                )
                item.update(
                    status="blocked",
                    blocker=activation_reason if approval_wait and not item.get("blocker")
                    else item.get("blocker") or activation_reason,
                    blocker_kind="approval" if approval_wait else "activation",
                    blocker_basis="explicit",
                )
            elif item.get("blocker_kind") == "activation":
                item.update(status="pending", blocker="", blocker_kind="", blocker_basis="")
        if item.get("status") in TERMINAL:
            previous_blocker = item.get("blocker", "")
            item["blocker"] = ""
            item["blocker_kind"] = ""
            item["blocker_basis"] = ""
            if previous_blocker:
                _audit(item, "terminal_blocker_cleared", reason=previous_blocker)
        status = item.get("status", "pending")
        changed = before != (status, item.get("blocker", ""))
        if changed and (status not in TERMINAL or before[0] != status):
            action = "activation_skipped" if status == "skipped" else "dependency"
            _audit(
                item, action, status=status,
                reason=item.get("skip_reason") if action == "activation_skipped"
                else item.get("blocker", ""),
            )
    task["items"] = _ordered(task)
    current_items = [
        item for item in task["items"]
        if item.get("stage") == task.get("stage") and item.get("scope") == "in_scope"
    ]
    if current_items:
        task["stage_status"] = (
            "completed" if all(item.get("status") in TERMINAL for item in current_items)
            else "in_progress"
        )
    candidates = selectable_items(task, stage=task["stage"])
    task["recommended_item_id"] = candidates[0]["id"] if candidates else ""
    if candidates:
        item = candidates[0]
        rule = "用户排序" if task.get("user_order") else "依赖就绪后按优先级及原有顺序"
        task["selection_reason"] = (
            f"按{rule}选择「{item.get('title', item['id'])}」；依赖均已完成，优先级 {item.get('priority', 2)}。"
        )
    elif any(item.get("status") == "in_progress" for item in items):
        task["selection_reason"] = "已有事项执行中，暂不选择其他事项。"
    else:
        task["selection_reason"] = "暂无可执行事项；请检查依赖、阻塞及延期状态。"


def _explicit_new_task_quote(value: object) -> str:
    """Return the first explicit independent-goal sentence, if any."""
    text = _text(value)
    if not text:
        return ""
    markers = re.compile(
        r"(新任务|新建任务|另一个任务|另一个目标|独立目标|独立任务|"
        r"separate task|separate goal|new task|another task|unrelated goal)",
        re.IGNORECASE,
    )
    negations = re.compile(r"(不是|并非|不要|not|no)", re.IGNORECASE)
    for sentence in re.split(r"(?<=[。！？!?；;])|\n", text):
        sentence = sentence.strip()
        if not sentence or not markers.search(sentence):
            continue
        if negations.search(sentence) and not re.search(
            r"(但|但是|而是|instead|but)", sentence, re.IGNORECASE,
        ):
            continue
        return sentence
    return ""


def _current_stage_items(task: dict, scope: str = "in_scope") -> list[dict]:
    stage = _text(task.get("stage"))
    return [
        item for item in task.get("items", [])
        if item.get("stage") == stage and item.get("scope", "in_scope") == scope
    ]


def _planning_result(
    ledger: dict, mode: str, analysis_state: str, reason: str,
    *, stage: str = "", stage_status: str = "", executable: list[str] | None = None,
    recommended: str = "", required_action: str = "", can_replan: bool = False,
    can_create_task: bool = False,
) -> dict:
    return {
        "planning_mode": mode,
        "analysis_state": analysis_state,
        "mode_reason": reason,
        "stage": stage,
        "stage_status": stage_status,
        "executable_item_ids": executable or [],
        "recommended_item_id": recommended,
        "required_action": required_action,
        "can_replan": can_replan,
        "can_create_task": can_create_task,
    }


def planning_state(ledger: dict, selected_item_id: str = "", direction: str = "") -> dict:
    """Return the deterministic planning mode without mutating the supplied ledger."""
    working = copy.deepcopy(ledger)
    _normalize_task_statuses(working)
    task = active_task(working)
    if not task:
        return _planning_result(
            working, "new_task", "dispatchable", "当前没有长期任务，需要建立第一个目标。",
            can_create_task=True,
        )

    stage = _text(task.get("stage"))
    stage_status = _text(task.get("stage_status"))
    entry = task.get("stage_entry") or {}
    if entry.get("approved") is False:
        return _planning_result(
            working, "stage_completion", "needs_user_decision",
            "当前阶段入口尚未获得人工批准。", stage=stage, stage_status=stage_status,
            required_action="needs_user_decision",
        )

    gate = task.get("stage_gate") if isinstance(task.get("stage_gate"), dict) else {}
    gate_status = _text(gate.get("status"))
    gate_actions = {
        "planning": ("waiting_stage_plan", "wait_stage_plan", "阶段计划正在生成。"),
        "awaiting_approval": (
            "waiting_stage_approval", "approve_stage_plan", "下一阶段计划等待人工批准。",
        ),
        "failed": ("failed", "retry_stage_plan", "下一阶段计划生成失败，需要人工重试。"),
        "rejected": ("rejected", "needs_user_decision", "下一阶段计划已被拒绝，需要人工决定。"),
    }
    if gate_status in gate_actions:
        analysis_state, required_action, reason = gate_actions[gate_status]
        return _planning_result(
            working, "stage_completion", analysis_state, reason,
            stage=stage, stage_status=stage_status, required_action=required_action,
        )

    current = _current_stage_items(task)
    in_progress = [item for item in current if item.get("status") == "in_progress"]
    awaiting = [item for item in current if item.get("status") == "awaiting_acceptance"]
    if in_progress or awaiting:
        items = in_progress or awaiting
        state = "executing" if in_progress else "awaiting_acceptance"
        action = "wait_for_result" if in_progress else "accept_result"
        reason = "当前阶段已有事项正在执行。" if in_progress else "当前阶段已有事项等待验收。"
        return _planning_result(
            working, "execute_existing", state, reason,
            stage=stage, stage_status=stage_status,
            executable=[_text(item.get("id")) for item in items],
            recommended=_text(items[0].get("id")), required_action=action,
        )

    stage_candidates = selectable_items(task, stage=stage)
    selected_id = _text(selected_item_id)
    if selected_id:
        selected = next(
            (item for item in stage_candidates if item.get("id") == selected_id),
            None,
        )
        if selected is not None:
            return _planning_result(
                working, "execute_existing", "dispatchable",
                "用户已明确选择当前阶段事项，优先生成该事项请求。",
                stage=stage, stage_status=stage_status,
                executable=[selected["id"]], recommended=selected["id"],
            )

    candidates = [item for item in stage_candidates if item.get("scope") == "in_scope"]
    if candidates:
        ids = [_text(item.get("id")) for item in candidates]
        return _planning_result(
            working, "execute_existing", "dispatchable",
            "当前阶段已有可执行事项，直接复用，不新增泛化建议。",
            stage=stage, stage_status=stage_status, executable=ids, recommended=ids[0],
        )

    if current and all(item.get("status") in TERMINAL for item in current):
        if stage == "verification":
            completed = any(
                item.get("status") == "completed" and _text(item.get("completion_evidence"))
                for item in current
            )
            if completed:
                if _text(direction):
                    return _planning_result(
                        working, "direction_review", "dispatchable",
                        "目标已完成，但本轮提供了新的补充方向；需要复核任务关系。",
                        stage=stage, stage_status=stage_status,
                        can_replan=True, can_create_task=True,
                    )
                return _planning_result(
                    working, "goal_complete", "goal_complete",
                    "验证阶段已有带验收证据的完成事项，目标完成。",
                    stage=stage, stage_status=stage_status, required_action="complete",
                )
            return _planning_result(
                working, "replan_same_task", "dispatchable",
                "验证阶段没有带验收证据的完成事项，需要在原任务内补齐验证。",
                stage=stage, stage_status=stage_status, can_replan=True,
            )
        if next_stage(stage):
            return _planning_result(
                working, "stage_completion", "stage_completed",
                "当前阶段已完成；下一阶段需要生成计划并由人工批准。",
                stage=stage, stage_status=stage_status,
                required_action="start_orchestrator",
            )

    suggested_current = _current_stage_items(task, scope="suggested")
    if not current:
        reason = "当前阶段没有事项，需要在原任务内补充本阶段计划。"
    elif not any(item.get("status") not in TERMINAL for item in current) and suggested_current:
        reason = "当前阶段只有建议事项，需要用户选择或在原任务内补充可执行事项。"
    else:
        reason = "当前阶段暂时没有可执行事项，需要在原任务内修正依赖或补充计划。"
    return _planning_result(
        working, "replan_same_task", "dispatchable", reason,
        stage=stage, stage_status=stage_status, can_replan=True,
    )


def _item_content(item: dict) -> dict:
    """Compare plan content without volatile audit fields."""
    return {
        key: copy.deepcopy(value) for key, value in item.items()
        if key not in {"history", "updated_at"}
    }


def _revision_snapshot(document: dict, version: int) -> dict:
    """Copy a ledger result without embedding older result snapshots."""
    snapshot = copy.deepcopy(document)
    snapshot["version"] = version
    for task in snapshot.get("tasks", []):
        if not isinstance(task, dict):
            continue
        for record in task.get("plan_revisions", []):
            if isinstance(record, dict):
                record.pop("result_snapshot", None)
    return snapshot


def _record_plan_revision(
    task: dict, *, revision: int, source_turn_id: str, planning_mode: str,
    task_relation: str, reason: str, stage_before: str, stage_after: str,
    added_item_ids: list[str], updated_item_ids: list[str],
    base_ledger_version: int, result_ledger_version: int, input_digest: str,
    result_snapshot: dict | None = None,
) -> None:
    records = task.setdefault("plan_revisions", [])
    record = {
        "revision": revision,
        "source_turn_id": _text(source_turn_id),
        "planning_mode": _text(planning_mode) or "legacy",
        "task_relation": _text(task_relation) or "same",
        "reason": _text(reason)[:4000],
        "stage_before": stage_before,
        "stage_after": stage_after,
        "added_item_ids": list(dict.fromkeys(added_item_ids)),
        "updated_item_ids": list(dict.fromkeys(updated_item_ids)),
        "added_titles": [
            _text(item.get("title")) for item in task.get("items", [])
            if _text(item.get("id")) in set(added_item_ids)
        ],
        "base_ledger_version": base_ledger_version,
        "result_ledger_version": result_ledger_version,
        "input_digest": input_digest,
        "recorded_at": _now(),
        **({
            "result_snapshot": _revision_snapshot(
                result_snapshot, int(result_snapshot.get("version", result_ledger_version)),
            )
        } if result_snapshot is not None else {}),
    }
    if not any(
        entry.get("input_digest") == input_digest
        and entry.get("source_turn_id") == record["source_turn_id"]
        and entry.get("planning_mode") == record["planning_mode"]
        and entry.get("base_ledger_version") == record["base_ledger_version"]
        for entry in records
    ):
        records.append(record)


def _record_gate_history(task: dict, gate: dict, status: str, reason: str = "") -> None:
    history = task.setdefault("stage_gate_history", [])
    entry = {
        "request_id": _text(gate.get("request_id")),
        "from_stage": _text(gate.get("from_stage")),
        "to_stage": _text(gate.get("to_stage")),
        "status": status,
        "attempts": int(gate.get("attempts", 0) or 0),
        "error": _text(gate.get("error"))[:4000],
        "approved_by": _text(gate.get("approved_by")),
        "approved_at": _text(gate.get("approved_at")),
        "reason": _text(reason)[:4000],
        "recorded_at": _now(),
    }
    if not any(
        value.get("request_id") == entry["request_id"]
        and value.get("status") == entry["status"]
        for value in history
    ):
        history.append(entry)


def _task(ledger: dict, task_id: str) -> dict:
    task = next((task for task in ledger["tasks"] if task["id"] == task_id), None)
    if task is None:
        raise ValueError("Unknown task")
    return task


def _item(task: dict, item_id: str) -> dict:
    item = next((item for item in task["items"] if item["id"] == item_id), None)
    if item is None:
        raise ValueError("Unknown item")
    return item


class PlanManager:
    def __init__(self, store: ContinuationStore) -> None:
        self.store = store

    def get(
        self, scope: tuple[str, ...], session_id: str, user_id: str = "default",
    ) -> dict:
        ledger = self.store.load(scope, session_id, user_id)
        _normalize_task_statuses(ledger)
        for task in ledger.get("tasks", []):
            _refresh(task)
        return ledger

    def _load_version(
        self, scope: tuple[str, ...], session_id: str, expected_version: int, user_id: str,
    ) -> dict:
        ledger = self.get(scope, session_id, user_id)
        if type(expected_version) is not int or ledger["version"] != expected_version:
            raise PlanConflict("Plan changed; reload before updating")
        return ledger

    @staticmethod
    def _gate_evidence_refs(task: dict, stage: str) -> list[dict]:
        refs: list[dict] = []
        for item in task.get("items", []):
            if item.get("stage") != stage or item.get("scope") != "in_scope":
                continue
            quote = _text(item.get("completion_evidence"))
            if not quote and item.get("evidence"):
                quote = _text(item["evidence"][-1])
            refs.append({
                "item_id": _text(item.get("id")),
                "turn_id": _text(item.get("source_turn_id")),
                "quote": quote[:4000],
            })
        return refs[:16]

    def begin_stage_gate(
        self, scope: tuple[str, ...], session_id: str, *, expected_version: int,
        task_id: str, from_stage: str, to_stage: str, owner_run_id: str,
        user_id: str = "default",
    ) -> dict:
        """Create one idempotent gate after a stage has an evidence-backed exit."""
        ledger = self._load_version(scope, session_id, expected_version, user_id)
        task = _task(ledger, task_id)
        _normalize_task(task)
        if _normalize_stage(from_stage) != task["stage"]:
            raise ValueError("Stage gate source does not match the current stage")
        if next_stage(task["stage"]) != to_stage:
            raise ValueError("Stage gate must target the next stage")
        if not stage_is_complete(task):
            raise ValueError("The current stage is not complete")
        existing = task.get("stage_gate")
        if isinstance(existing, dict) and existing.get("status") in STAGE_ENTRY_STATUSES:
            if existing.get("status") in {"planning", "awaiting_approval"}:
                if existing.get("owner_run_id") != owner_run_id:
                    _audit(
                        task, "stage_gate_owner_conflict",
                        owner_run_id=owner_run_id,
                        existing_owner_run_id=_text(existing.get("owner_run_id")),
                    )
                    raise ValueError("Stage gate belongs to another run")
            if (existing.get("owner_run_id") == owner_run_id
                    and existing.get("from_stage") == from_stage
                    and existing.get("to_stage") == to_stage):
                return ledger
        now = _now()
        gate = {
            "owner_run_id": owner_run_id,
            "from_stage": from_stage,
            "to_stage": to_stage,
            "status": "planning",
            "attempts": 0,
            "request_id": "stage-plan-" + uuid.uuid4().hex,
            "lease_id": "",
            "lease_expires_at": "",
            "created_at": now,
            "updated_at": now,
            "error": "",
            "context_digest": "",
            "draft_digest": "",
            "evidence_refs": self._gate_evidence_refs(task, from_stage),
            "draft": {},
        }
        task["stage_gate"] = gate
        _audit(task, "stage_exit_ready", from_stage=from_stage, to_stage=to_stage,
               owner_run_id=owner_run_id, request_id=gate["request_id"])
        _audit(ledger, "stage_exit_ready", task_id=task_id, from_stage=from_stage,
               to_stage=to_stage, owner_run_id=owner_run_id)
        return self.store.save(scope, session_id, ledger, expected_version, user_id)

    def claim_stage_plan(
        self, scope: tuple[str, ...], session_id: str, *, expected_version: int,
        task_id: str, request_id: str, lease_id: str, lease_expires_at: str,
        max_attempts: int = 1, user_id: str = "default",
    ) -> dict:
        ledger = self._load_version(scope, session_id, expected_version, user_id)
        task = _task(ledger, task_id)
        gate = task.get("stage_gate")
        if not isinstance(gate, dict) or gate.get("status") != "planning":
            raise ValueError("Stage plan is not waiting to be claimed")
        if gate.get("request_id") != request_id:
            raise ValueError("Stage plan request changed")
        if gate.get("lease_id") and gate.get("lease_expires_at"):
            try:
                expires = datetime.fromisoformat(str(gate["lease_expires_at"]))
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=timezone.utc)
                if expires > datetime.now(timezone.utc):
                    raise ValueError("Stage plan is already leased")
                gate.update(
                    status="failed", error="Stage plan lease expired; retry explicitly.",
                    lease_id="", lease_expires_at="", updated_at=_now(),
                )
                _record_gate_history(task, gate, "failed", reason="Stage plan lease expired")
                _audit(task, "stage_plan_lease_expired", request_id=request_id)
                self.store.save(scope, session_id, ledger, expected_version, user_id)
                raise ValueError("Stage plan lease expired")
            except (TypeError, ValueError) as exc:
                if isinstance(exc, ValueError) and str(exc) == "Stage plan is already leased":
                    raise
                gate.update(
                    status="failed", error="Invalid stage plan lease; retry explicitly.",
                    lease_id="", lease_expires_at="", updated_at=_now(),
                )
                _record_gate_history(task, gate, "failed", reason="Stage plan lease invalid")
                _audit(task, "stage_plan_lease_invalid", request_id=request_id)
                self.store.save(scope, session_id, ledger, expected_version, user_id)
                raise ValueError("Stage plan lease is invalid") from exc
        if int(gate.get("attempts", 0)) >= max_attempts:
            gate.update(
                status="failed", error="Stage plan attempt limit reached.",
                updated_at=_now(),
            )
            _record_gate_history(task, gate, "failed", reason="Stage plan attempt limit reached")
            _audit(task, "stage_plan_attempt_limit", request_id=request_id)
            self.store.save(scope, session_id, ledger, expected_version, user_id)
            raise ValueError("Stage plan attempt limit reached")
        gate["context_digest"] = stage_context_digest(task, gate)
        gate.update(
            lease_id=lease_id, lease_expires_at=lease_expires_at,
            attempts=int(gate.get("attempts", 0)) + 1, updated_at=_now(),
        )
        _audit(task, "stage_plan_claimed", request_id=request_id, lease_id=lease_id)
        return self.store.save(scope, session_id, ledger, expected_version, user_id)

    def save_stage_plan(
        self, scope: tuple[str, ...], session_id: str, *, expected_version: int,
        task_id: str, request_id: str, lease_id: str, draft: dict,
        user_id: str = "default",
    ) -> dict:
        ledger = self._load_version(scope, session_id, expected_version, user_id)
        task = _task(ledger, task_id)
        gate = task.get("stage_gate")
        if not isinstance(gate, dict) or gate.get("status") != "planning":
            raise ValueError("Stage plan is not being generated")
        if gate.get("request_id") != request_id or gate.get("lease_id") != lease_id:
            raise ValueError("Stage plan lease is stale")
        current_digest = stage_context_digest(task, gate)
        if gate.get("context_digest") and gate["context_digest"] != current_digest:
            raise ValueError("Stage plan context changed during generation")
        snapshot_revision = _text(draft.get("snapshot_revision")) if isinstance(draft, dict) else ""
        if not snapshot_revision:
            raise ValueError("Stage plan snapshot revision is required")
        if snapshot_revision != current_digest:
            raise ValueError("Stage plan snapshot is stale")
        if not isinstance(draft, dict) or not isinstance(draft.get("items"), list):
            raise ValueError("Stage plan draft is invalid")
        normalized = normalize_stage_plan(draft, task, gate)
        if not normalized["ok"] or not isinstance(normalized["plan"], dict):
            messages = "；".join(
                _text(issue.get("message")) for issue in normalized.get("errors", [])
            )
            raise ValueError(messages or "Stage plan draft is invalid")
        draft = normalized["plan"]
        if not any(
            item["scope"] == "in_scope" and item["source_verified"]
            for item in draft["items"]
        ):
            raise ValueError("Stage plan has no verified in-scope item")
        digest = hashlib.sha256(
            json.dumps(draft, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        gate.update(
            status="awaiting_approval",
            draft=draft,
            draft_digest=digest,
            context_digest=current_digest,
            updated_at=_now(),
            lease_id="",
            lease_expires_at="",
            error="",
        )
        _audit(task, "stage_plan_ready", request_id=request_id, draft_digest=digest,
               to_stage=gate.get("to_stage", ""))
        _audit(ledger, "stage_plan_ready", task_id=task_id, request_id=request_id)
        return self.store.save(scope, session_id, ledger, expected_version, user_id)

    def fail_stage_plan(
        self, scope: tuple[str, ...], session_id: str, *, expected_version: int,
        task_id: str, request_id: str, reason: str, user_id: str = "default",
    ) -> dict:
        ledger = self._load_version(scope, session_id, expected_version, user_id)
        task = _task(ledger, task_id)
        gate = task.get("stage_gate")
        if not isinstance(gate, dict) or gate.get("request_id") != request_id:
            raise ValueError("Stage plan request changed")
        gate.update(status="failed", error=reason[:4000], updated_at=_now(),
                    lease_id="", lease_expires_at="")
        _record_gate_history(task, gate, "failed", reason=reason)
        _audit(task, "stage_plan_failed", request_id=request_id, reason=reason[:4000])
        _audit(ledger, "stage_plan_failed", task_id=task_id, request_id=request_id)
        return self.store.save(scope, session_id, ledger, expected_version, user_id)

    def reset_stage_gate(
        self, scope: tuple[str, ...], session_id: str, *, expected_version: int,
        task_id: str, reason: str = "", retry_request_id: str = "",
        user_id: str = "default",
    ) -> dict:
        ledger = self._load_version(scope, session_id, expected_version, user_id)
        task = _task(ledger, task_id)
        gate = task.get("stage_gate")
        if not isinstance(gate, dict) or gate.get("status") not in {
            "failed", "rejected", "planning",
        }:
            raise ValueError("Stage plan cannot be regenerated in its current state")
        expected_next = next_stage(task["stage"])
        if expected_next is None:
            raise ValueError("Verification stage has no next stage plan")
        gate.update(
            status="planning", error="", lease_id="", lease_expires_at="",
            from_stage=task["stage"], to_stage=expected_next,
            request_id="stage-plan-" + uuid.uuid4().hex,
            draft={}, draft_digest="", context_digest="", attempts=0,
            last_retry_request_id=retry_request_id, updated_at=_now(),
        )
        _audit(task, "stage_plan_retry_requested", reason=reason[:4000],
               request_id=gate["request_id"])
        _audit(ledger, "stage_plan_retry_requested", task_id=task_id)
        return self.store.save(scope, session_id, ledger, expected_version, user_id)

    def reject_stage_plan(
        self, scope: tuple[str, ...], session_id: str, *, expected_version: int,
        task_id: str, request_id: str, draft_digest: str, reason: str,
        user_id: str = "default",
    ) -> dict:
        ledger = self._load_version(scope, session_id, expected_version, user_id)
        task = _task(ledger, task_id)
        gate = task.get("stage_gate")
        if not isinstance(gate, dict) or gate.get("status") != "awaiting_approval":
            raise ValueError("Stage plan is not awaiting approval")
        if gate.get("request_id") != request_id or gate.get("draft_digest") != draft_digest:
            raise ValueError("Stage plan draft is stale")
        if not reason.strip():
            raise ValueError("Rejecting a stage plan requires a reason")
        gate.update(status="rejected", error=reason[:4000], updated_at=_now(),
                    rejected_by=user_id, rejected_at=_now())
        _record_gate_history(task, gate, "rejected", reason=reason)
        _audit(task, "stage_plan_rejected", request_id=request_id, reason=reason[:4000])
        _audit(ledger, "stage_plan_rejected", task_id=task_id, request_id=request_id)
        return self.store.save(scope, session_id, ledger, expected_version, user_id)

    @staticmethod
    def _materialize_stage_items(
        task: dict, draft_items: list[dict], request_id: str,
    ) -> tuple[list[str], list[str]]:
        existing_ids = {item["id"] for item in task.get("items", [])}
        aliases = {
            value: item["id"]
            for item in task.get("items", [])
            for value in (item.get("id"), item.get("key"))
            if _text(value)
        }
        existing_by_key = {
            _text(item.get("key")): item
            for item in task.get("items", [])
            if _text(item.get("key"))
        }
        created: list[tuple[dict, dict]] = []
        updated: list[str] = []
        for raw in draft_items:
            key = _text(raw.get("key")) or "stage-" + uuid.uuid4().hex
            source_item = _text(raw.get("source_item_id"))
            source_turn = _text(raw.get("source_turn_id"))
            quote = _text(raw.get("source_quote"))
            existing = existing_by_key.get(key)
            if existing is not None:
                # Stage planning may revisit an existing key to refine the task. Treat it as
                # idempotent input instead of creating a duplicate or failing the approval.
                existing["completion_criteria"] = _union(
                    existing.get("completion_criteria", []),
                    _strings(raw.get("completion_criteria")),
                )
                existing["actions"] = _union(
                    existing.get("actions", []),
                    _strings(raw.get("actions")),
                )
                existing["write_paths"] = _union(
                    existing.get("write_paths", []),
                    _strings(raw.get("write_paths")),
                )
                existing["verification_commands"] = _union_commands(
                    existing.get("verification_commands", []),
                    raw.get("verification_commands"),
                )
                existing["verification_profile"] = derive_verification_profile(
                    existing["write_paths"],
                )
                if raw.get("scope") == "suggested":
                    existing["scope"] = "suggested"
                _audit(existing, "stage_task_reused", request_id=request_id, key=key)
                if existing["id"] not in updated:
                    updated.append(existing["id"])
                continue
            item_id = "item-" + uuid.uuid4().hex
            while item_id in existing_ids:
                item_id = "item-" + uuid.uuid4().hex
            write_paths = _strings(raw.get("write_paths"))
            activation_condition = _text(
                raw.get("activation_condition") or "always",
            )
            if activation_condition not in ACTIVATION_CONDITIONS:
                activation_condition = "always"
            requires_approval = bool(
                raw.get("requires_approval") is True
                or activation_condition in {"on_dependency_failure", "manual"}
                or _requires_explicit_approval(raw)
            )
            item = {
                "id": item_id, "key": key, "title": _text(raw.get("title")) or key,
                "kind": (
                    raw.get("kind")
                    if raw.get("kind") in {"work", "verification", "proposal"}
                    else "work"
                ),
                "stage": task.get("stage_gate", {}).get("to_stage", task["stage"]),
                "scope": "suggested" if raw.get("scope") == "suggested" else "in_scope",
                "status": "pending",
                "priority": (
                    raw.get("priority", 2)
                    if raw.get("priority") in (1, 2, 3)
                    else 2
                ),
                "order": len(task["items"]), "depends_on": [],
                "reason": _text(raw.get("reason")), "blocker": "",
                "owner": _text(raw.get("owner")),
                "completion_criteria": _strings(raw.get("completion_criteria")),
                "actions": _strings(raw.get("actions")), "write_paths": write_paths,
                "verification_profile": derive_verification_profile(write_paths),
                "verification_commands": _commands(raw.get("verification_commands")),
                "risk_level": _text(raw.get("risk_level")),
                "activation_condition": activation_condition,
                "activation_item_id": _text(raw.get("activation_item_id")),
                "requires_approval": requires_approval,
                "approval_status": "pending" if requires_approval else "not_required",
                "approval_scope": "", "risk_acknowledged": False,
                "execution_evidence": [],
                "approved_by": "", "approved_at": "", "source_turn_id": source_turn,
                "source_quote": quote, "source_basis": "stage_gate",
                "goal_basis": "stage_gate", "evidence": [],
                "source_item_id": source_item, "authorized_by": f"stage_plan:{request_id}",
            }
            _audit(item, "stage_task_created", request_id=request_id)
            task["items"].append(item)
            existing_ids.add(item_id)
            existing_by_key[key] = item
            aliases[item_id] = item_id
            aliases[key] = item_id
            created.append((item, raw))
        for item, raw in created:
            item["depends_on"] = [
                aliases.get(value, value) for value in _strings(raw.get("depends_on"))
            ]
            activation_id = _text(raw.get("activation_item_id"))
            item["activation_item_id"] = aliases.get(activation_id, activation_id)
        return [item["id"] for item, _raw in created], updated

    def approve_stage_plan(
        self, scope: tuple[str, ...], session_id: str, *, expected_version: int,
        task_id: str, request_id: str, draft_digest: str, owner_run_id: str,
        user_id: str = "default", reason: str = "",
    ) -> dict:
        ledger = self._load_version(scope, session_id, expected_version, user_id)
        task = _task(ledger, task_id)
        gate = task.get("stage_gate")
        if not isinstance(gate, dict) or gate.get("status") != "awaiting_approval":
            raise ValueError("Stage plan is not awaiting approval")
        if gate.get("owner_run_id") != owner_run_id:
            raise ValueError("Stage plan belongs to another run")
        if gate.get("request_id") != request_id or gate.get("draft_digest") != draft_digest:
            raise ValueError("Stage plan draft is stale")
        draft_items: list[dict] = []
        for item in gate.get("draft", {}).get("items", []):
            if not isinstance(item, dict):
                continue
            if item.get("scope") == "in_scope" and not stage_source_verified(item, task, gate):
                item = {**item, "scope": "suggested"}
            draft_items.append(item)
        if not any(item.get("scope") == "in_scope" for item in draft_items):
            raise ValueError("Stage plan has no verified in-scope item")
        digest = stage_context_digest(task, gate)
        if digest != gate.get("context_digest"):
            raise ValueError("Stage plan context changed; regenerate the draft")
        before_items = {
            item["id"]: _item_content(item) for item in task.get("items", [])
        }
        stage_before = task.get("stage", "")
        added_ids, updated_ids = self._materialize_stage_items(
            task, draft_items, request_id,
        )
        added_ids = [item_id for item_id in added_ids if item_id not in before_items]
        if not any(
            item.get("scope") == "in_scope"
            and item.get("id") in added_ids
            for item in task.get("items", [])
        ):
            raise ValueError("Stage plan materialization produced no verified in-scope item")
        if added_ids or updated_ids:
            task["plan_revision"] = int(task.get("plan_revision", 1)) + 1
            revision = task["plan_revision"]
            for item in task.get("items", []):
                if item["id"] in added_ids:
                    item["added_plan_revision"] = revision
                if item["id"] in added_ids or item["id"] in updated_ids:
                    item["last_plan_revision"] = revision
            _record_plan_revision(
                task, revision=revision,
                source_turn_id=next(
                    (_text(ref.get("turn_id")) for ref in gate.get("evidence_refs", [])
                     if _text(ref.get("turn_id"))), "",
                ),
                planning_mode="stage_gate_approved", task_relation="same",
                reason=reason or "用户批准下一阶段计划",
                stage_before=stage_before, stage_after=gate.get("to_stage", ""),
                added_item_ids=added_ids, updated_item_ids=updated_ids,
                base_ledger_version=expected_version,
                result_ledger_version=ledger.get("version", expected_version) + 1,
                input_digest=f"stage-gate:{request_id}",
            )
        task["last_planning_mode"] = "stage_gate_approved"
        task["last_mode_reason"] = reason or "用户批准下一阶段计划"
        task["stage"] = gate["to_stage"]
        task["stage_status"] = "in_progress"
        task["stage_entry"] = {
            "stage": gate["to_stage"], "approved": True, "basis": "stage_gate",
        }
        task.setdefault("stage_history", []).append({
            "from_stage": gate.get("from_stage", ""),
            "to_stage": gate.get("to_stage", ""),
            "approved_by": user_id, "approved_at": _now(),
            "reason": reason[:4000], "request_id": request_id,
        })
        gate.update(status="approved", approved_by=user_id, approved_at=_now(),
                    error="", updated_at=_now())
        _record_gate_history(task, gate, "approved", reason=reason)
        _audit(task, "stage_plan_approved", request_id=request_id,
               to_stage=gate["to_stage"], approved_by=user_id)
        _audit(ledger, "stage_plan_approved", task_id=task_id, request_id=request_id)
        _refresh(task)
        return self.store.save(scope, session_id, ledger, expected_version, user_id)

    @staticmethod
    def _merge_items(task: dict, rows: object, anchor: dict) -> None:
        if not isinstance(rows, list):
            return
        indexed = {item["id"]: item for item in task["items"]}
        keys = {item["key"]: item for item in task["items"]}
        aliases = {**{key: value["id"] for key, value in keys.items()},
                   **{key: key for key in indexed}}
        pending_dependencies: list[tuple[dict, list[str]]] = []
        user_request = _text(anchor.get("user_request"))
        final_result = _text(anchor.get("final_result"))
        current_input = "\n".join(value for value in (
            user_request, _text(anchor.get("direction")),
        ) if value)
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            raw_id, raw_key = _text(raw.get("id")), _text(raw.get("key"))
            by_id, by_key = indexed.get(raw_id), keys.get(raw_key)
            if by_id is not None and by_key is not None and by_id is not by_key:
                raise ValueError("Item ID and key identify different items")
            item = by_id if by_id is not None else by_key
            if item is not None:
                # A proposal cannot erase prior intent, provenance, authorization, or status.
                additions = _strings(raw.get("completion_criteria"))
                item["completion_criteria"] = _union(item["completion_criteria"], additions)
                item["actions"] = _union(item.get("actions", []), _strings(raw.get("actions")))
                item["write_paths"] = _union(
                    item.get("write_paths", []), _strings(raw.get("write_paths")),
                )
                item["verification_profile"] = derive_verification_profile(
                    item["write_paths"],
                )
                proposed_commands = _commands(raw.get("verification_commands"))
                if proposed_commands:
                    existing_commands = item.get("verification_commands", [])
                    if item.pop("verification_commands_defaulted", False):
                        existing_commands = []
                    item["verification_commands"] = _union_commands(
                        existing_commands, proposed_commands,
                    )
                if _requires_explicit_approval(raw):
                    item["requires_approval"] = True
                    if item.get("approval_status") != "approved":
                        item["approval_status"] = "pending"
                condition = _text(raw.get("activation_condition"))
                if condition in ACTIVATION_CONDITIONS:
                    item["activation_condition"] = condition
                activation_item_id = _text(raw.get("activation_item_id"))
                if activation_item_id:
                    item["activation_item_id"] = activation_item_id
                if raw.get("requires_approval") is True:
                    item["requires_approval"] = True
                    if item.get("approval_status") != "approved":
                        item["approval_status"] = "pending"
                reported_risk = _text(raw.get("risk_level"))
                if reported_risk and not item.get("risk_level"):
                    item["risk_level"] = reported_risk
                blocker = _text(raw.get("blocker"))
                blocker_quote = _text(
                    raw.get("blocker_evidence_quote") or raw.get("evidence_quote")
                )
                blocker_verified = bool(blocker and blocker_quote and (
                    blocker_quote in current_input or blocker_quote in final_result
                ))
                if blocker_verified and item["status"] in {"pending", "in_progress", "blocked"}:
                    blocker_kind = (
                        "approval"
                        if item.get("requires_approval")
                        and item.get("approval_status") != "approved"
                        and (_approval_blocker(raw) or _requires_explicit_approval(raw))
                        else "model"
                    )
                    item.update(status="blocked", blocker=blocker, blocker_kind=blocker_kind,
                                blocker_basis="explicit")
                    item["evidence"] = _union(item["evidence"], [blocker_quote])
                    _audit(item, "blocker_updated", source_turn_id=_text(anchor.get("turn_id")),
                           reason=blocker, evidence=blocker_quote)
                elif blocker and item["status"] != "blocked":
                    _audit(item, "blocker_ignored", reason="缺少当前轮次原文证据")
                if raw_id and raw_id not in indexed:
                    aliases[raw_id] = item["id"]
                pending_dependencies.append((item, _strings(raw.get("depends_on"))))
                _audit(item, "reconciled", source_turn_id=_text(anchor.get("turn_id")))
                continue
            title = _text(raw.get("title"))
            if not title:
                continue
            item_id = raw_id or "item-" + uuid.uuid4().hex
            key = raw_key or item_id
            if item_id in aliases or key in aliases:
                raise ValueError("Ambiguous item identity")
            quote = _text(raw.get("source_quote"))
            verified = bool(quote and (quote in current_input or quote in final_result))
            authorized = bool(
                quote and quote in current_input and raw.get("scope") == "in_scope"
            )
            priority = raw.get("priority", 2)
            if type(priority) is not int or priority not in (1, 2, 3):
                priority = 2
            kind = raw.get("kind", "work")
            activation_condition = _text(raw.get("activation_condition"))
            if activation_condition not in ACTIVATION_CONDITIONS:
                activation_condition = "always"
            requires_approval = bool(
                raw.get("requires_approval") is True
                or activation_condition in {"on_dependency_failure", "manual"}
                or _requires_explicit_approval(raw)
                or _approval_blocker(raw)
            )
            write_paths = _strings(raw.get("write_paths"))
            item = {
                "id": item_id, "key": key, "title": title,
                "kind": kind if kind in {"work", "verification", "proposal"} else "work",
                "stage": _text(raw.get("stage")) or task["stage"],
                "scope": "in_scope" if authorized else "suggested", "status": "pending",
                "priority": priority, "order": len(task["items"]), "depends_on": [],
                "reason": _text(raw.get("reason")), "blocker": "",
                "owner": _text(raw.get("owner")),
                "completion_criteria": _strings(raw.get("completion_criteria")),
                "actions": _strings(raw.get("actions")),
                "write_paths": write_paths,
                "verification_profile": derive_verification_profile(write_paths),
                "risk_level": _text(raw.get("risk_level")),
                "verification_commands": _commands(raw.get("verification_commands")),
                "activation_condition": activation_condition,
                "activation_item_id": _text(raw.get("activation_item_id")),
                "requires_approval": requires_approval,
                "approval_status": "pending" if requires_approval else "not_required",
                "approval_scope": "", "risk_acknowledged": False,
                "execution_evidence": [],
                "approved_by": "", "approved_at": "",
                "source_turn_id": _text(anchor.get("turn_id")),
                "source_quote": quote if verified else "",
                "source_basis": "explicit" if authorized else "inferred",
                "goal_basis": "explicit" if authorized else "inferred", "evidence": [],
            }
            blocker = _text(raw.get("blocker"))
            if blocker or raw.get("status") == "blocked":
                blocker_quote = _text(
                    raw.get("blocker_evidence_quote") or raw.get("evidence_quote")
                )
                blocker_verified = bool(blocker_quote and (
                    blocker_quote in current_input or blocker_quote in final_result
                ))
                item.update(
                    status="blocked", blocker=blocker or "阻塞原因待确认。",
                    blocker_kind=(
                        "approval"
                        if requires_approval
                        and (_approval_blocker(raw) or _requires_explicit_approval(raw))
                        else "external"
                    ), blocker_basis=(
                        "explicit" if blocker_verified else "inferred"
                    ),
                )
                if blocker_verified:
                    item["evidence"].append(blocker_quote)
            _audit(item, "created", source_turn_id=item["source_turn_id"])
            task["items"].append(item)
            indexed[item_id] = item
            keys[key] = item
            aliases[item_id] = aliases[key] = item_id
            pending_dependencies.append((item, _strings(raw.get("depends_on"))))
        for item, dependencies in pending_dependencies:
            item["depends_on"] = _union(
                item["depends_on"], [aliases.get(value, value) for value in dependencies],
            )
        # Resolve previously missing keys when a later analysis introduces the dependency.
        for item in task["items"]:
            item["depends_on"] = [aliases.get(value, value) for value in item["depends_on"]]
            activation_id = _text(item.get("activation_item_id"))
            if activation_id:
                item["activation_item_id"] = aliases.get(activation_id, activation_id)

    @staticmethod
    def _model_updates(
        task: dict, rows: object, anchor: dict, existing_ids: set[str],
        result_evidence: dict[str, str] | None = None,
    ) -> None:
        if not isinstance(rows, list):
            return
        lookup = {value: item for item in task["items"] for value in (item["id"], item["key"])
                  if item["id"] in existing_ids}
        final_result = _text(anchor.get("final_result"))
        user_request = _text(anchor.get("user_request"))
        current_input = "\n".join(value for value in (
            user_request, _text(anchor.get("direction")),
        ) if value)
        result_evidence = result_evidence or {}
        for raw in rows:
            if not isinstance(raw, dict):
                continue
            item = lookup.get(_text(raw.get("item_id") or raw.get("id") or raw.get("key")))
            if item is None:
                continue
            quote, reason = _text(raw.get("evidence_quote")), _text(raw.get("reason"))
            status = _text(raw.get("status"))
            completion_evidence = result_evidence.get(item["id"], "")
            completion_valid = bool(quote and (
                quote in completion_evidence or quote in final_result
            ))
            blocker_valid = bool(quote and (quote in current_input or quote in final_result))
            target = status
            if status in {"completed", "awaiting_acceptance"}:
                target = "awaiting_acceptance"
            if (completion_valid and target == "awaiting_acceptance"
                    and item["status"] in EXECUTING):
                item["status"] = target
            elif (blocker_valid and reason and target in {"blocked", "failed"}
                  and item["status"] in {"pending", "in_progress", "blocked"}):
                item.update(status="blocked", blocker=reason, blocker_kind="model",
                            blocker_basis="explicit")
            elif (blocker_valid and target == "pending" and item["status"] == "blocked"):
                item.update(status="pending", blocker="", blocker_kind="", blocker_basis="")
            else:
                _audit(item, "model_update_ignored", requested_status=status,
                       reason="状态变更缺少有效结果证据，或当前状态不允许该变更。")
                continue
            item["evidence"] = _union(item["evidence"], [quote])
            _audit(item, "model_update", status=item["status"], reason=reason, evidence=quote,
                   source_turn_id=_text(anchor.get("turn_id")))

    def reconcile(
        self, scope: tuple[str, ...], session_id: str, proposal: dict, anchor: dict,
        revision: str, expected_version: int, user_id: str = "default",
        result_evidence: dict[str, str] | None = None, planning_mode: str = "",
        direction: str = "",
    ) -> dict:
        if not isinstance(proposal, dict) or not isinstance(anchor, dict):
            raise ValueError("Invalid proposal or anchor")
        ledger = self.get(scope, session_id, user_id)
        base_ledger_version = expected_version
        effective_mode = planning_mode if planning_mode in PLANNING_MODES else ""
        relation = proposal.get("task_relation", "uncertain")
        if relation not in {"same", "new", "uncertain"}:
            relation = "uncertain"
        task = active_task(ledger)
        was_existing = task is not None
        proposed_id = _text(proposal.get("task_id"))
        if relation == "same" and task and proposed_id and proposed_id != task["id"]:
            relation = "uncertain"

        relation_quote = _text(proposal.get("task_relation_quote"))
        user_request = _text(anchor.get("user_request"))
        direction = _text(direction)
        current_input = "\n".join(value for value in (user_request, direction) if value)
        direction_review_mode = planning_mode == "direction_review"
        stage_input = direction if direction_review_mode and direction else current_input
        planning_anchor = {**anchor, "direction": direction}
        if relation == "new" and task is not None:
            explicit_quote = _explicit_new_task_quote(current_input)
            direction_quote = bool(
                effective_mode == "direction_review"
                and relation_quote
                and relation_quote in direction
                and len(relation_quote.strip()) >= 4
            )
            if (relation_quote and relation_quote in current_input
                    and ((explicit_quote and relation_quote in explicit_quote)
                         or direction_quote)):
                effective_mode = "new_task"
            else:
                relation = "uncertain"
        if effective_mode in {
            "execute_existing", "replan_same_task", "stage_completion", "goal_complete",
        } and task is not None:
            relation = "same"
        if effective_mode == "new_task" and task is not None and relation != "new":
            relation = "uncertain"

        ledger.update(task_relation=relation, decision_required=relation == "uncertain")
        ledger["decision_reason"] = "请确认当前分析属于哪个任务。" if relation == "uncertain" else ""
        if relation == "uncertain":
            _audit(ledger, "reconcile_uncertain", revision=revision)
            return self.store.save(scope, session_id, ledger, expected_version, user_id)

        # A repeated analysis for the same base version is a result lookup, not a write.
        digest_input = {
            "proposal": proposal,
            "anchor": {
                "turn_id": _text(anchor.get("turn_id")),
                "user_request": user_request,
                "final_result": _text(anchor.get("final_result")),
                "direction": direction,
            },
            "planning_mode": effective_mode,
        }
        input_digest = hashlib.sha256(
            json.dumps(
                digest_input, ensure_ascii=False, sort_keys=True, default=str,
            ).encode("utf-8")
        ).hexdigest()
        if was_existing:
            for record in reversed(task.setdefault("plan_revisions", [])):
                if (
                    record.get("input_digest") == input_digest
                    and record.get("source_turn_id") == _text(anchor.get("turn_id"))
                    and record.get("planning_mode") == (effective_mode or "legacy")
                    and record.get("base_ledger_version") == base_ledger_version
                ):
                    snapshot = record.get("result_snapshot")
                    if isinstance(snapshot, dict):
                        return copy.deepcopy(snapshot)
                    if ledger["version"] != record.get("result_ledger_version"):
                        raise PlanConflict("Plan changed; reload before updating")
                    return ledger
        if ledger["version"] != expected_version:
            raise PlanConflict("Plan changed; reload before updating")
        if effective_mode in {"stage_completion", "goal_complete"} and task is not None:
            return ledger

        proposed_stage = _text(proposal.get("stage"))
        stage_quote = _text(proposal.get("stage_quote"))
        resolved_stage, resolved_status = _resolve_stage(
            proposed_stage, stage_quote, stage_input,
        )
        stage_evidenced = bool(stage_quote and (
            stage_quote in stage_input
            or (not direction_review_mode and stage_quote in _text(anchor.get("final_result")))
        ))
        activity_stage = _stage_activity_hint(stage_input)
        initial_stage = (
            resolved_stage
            if (resolved_stage in STAGES
                and (stage_evidenced or resolved_stage == activity_stage))
            else "analysis"
        )
        initial_status = (
            resolved_status or "in_progress"
            if initial_stage == resolved_stage else "in_progress"
        )
        before_items = {
            item["id"]: _item_content(item) for item in task.get("items", [])
        } if task is not None else {}
        stage_before = _text(task.get("stage")) if task is not None else ""
        created_task = relation == "new" or task is None
        if created_task:
            task = {
                "id": "task-" + uuid.uuid4().hex, "goal": _text(proposal.get("goal")),
                "stage": initial_stage,
                "stage_status": initial_status,
                "goal_basis": "inferred", "reason": _text(proposal.get("reason")),
                "constraints": [], "persistent_constraints": [], "items": [],
                "recommended_item_id": "", "selection_reason": "",
                "task_status": "active",
                "stage_graph_version": STAGE_GRAPH_VERSION,
                "stage_gate": {},
                "stage_gate_history": [],
                "plan_revision": 1,
                "plan_revisions": [],
                "stage_entry": {
                    "stage": initial_stage,
                    "approved": True,
                    "basis": "initial_task",
                },
                "stage_history": [],
            }
            goal_quote = _text(proposal.get("source_quote")) or task["goal"]
            if (proposal.get("goal_basis") == "explicit" and goal_quote
                    and goal_quote in current_input):
                task["goal_basis"] = "explicit"
            ledger["tasks"].append(task)
            ledger["active_task_id"] = task["id"]
            _archive_other_tasks(ledger, task["id"], revision=revision)
            _audit(task, "created", revision=revision)
        else:
            task["task_status"] = "active"
            _archive_other_tasks(ledger, task["id"], revision=revision)

        # Ordinary analysis never advances the stage cursor. Only an approved stage gate may.
        stage_reached = any(
            item.get("stage") == resolved_stage
            and item.get("status") in (EXECUTING | {"completed"})
            for item in task["items"]
        )
        # Standard reconcile may only choose an initial stage for a new task.
        # Existing tasks move through an explicit stage gate approval.
        allow_stage_change = not was_existing
        if (allow_stage_change and resolved_stage in STAGES
                and resolved_stage != task["stage"]
                and (stage_reached or stage_evidenced)):
            previous_stage = task["stage"]
            if STAGE_ORDER[resolved_stage] != STAGE_ORDER[previous_stage] + 1:
                _audit(
                    task, "stage_change_ignored", proposed_stage=resolved_stage,
                    current_stage=previous_stage,
                    reason="固定阶段图只允许进入紧邻的下一阶段。",
                    evidence=stage_quote,
                )
            else:
                task["stage"] = resolved_stage
                task["constraints"] = []
                task["stage_entry"] = {
                    "stage": resolved_stage,
                    "approved": False,
                    "basis": "manual_or_model_stage_change",
                }
                gate = task.get("stage_gate")
                if isinstance(gate, dict) and gate.get("status") in {
                    "planning", "awaiting_approval",
                }:
                    gate.update(
                        status="failed",
                        error="阶段 cursor 已被手动分析改变，旧草稿失效。",
                    )
                    _audit(task, "stage_gate_invalidated", stage=resolved_stage)
                _audit(task, "stage_changed", previous=previous_stage, stage=resolved_stage,
                       proposed_stage=proposed_stage, evidence=stage_quote,
                       approval_required=True)
        elif resolved_stage in STAGES and resolved_stage != task["stage"]:
            _audit(
                task, "stage_change_ignored", proposed_stage=proposed_stage,
                current_stage=task["stage"],
                reason="阶段推进必须通过阶段闸门批准。", evidence=stage_quote,
            )

        # Validate persistent constraints first so a duplicated task-scoped value cannot
        # remain active as a turn-scoped constraint.
        persistent = _strings(proposal.get("persistent_constraints"))
        removed = set(_strings(proposal.get("removed_persistent_constraints")))
        if removed:
            task["persistent_constraints"] = [
                value for value in task.setdefault("persistent_constraints", [])
                if value not in removed
            ]
            _audit(task, "persistent_constraints_removed", constraints=sorted(removed))
        task["persistent_constraints"] = _union(
            task.setdefault("persistent_constraints", []), persistent,
        )
        for constraint in persistent:
            record = {"text": constraint, "scope": "task", "revision": revision,
                      "stage": task["stage"], "source_turn_id": _text(anchor.get("turn_id"))}
            history = task.setdefault("constraint_history", [])
            if record not in history:
                history.append(record)
        persistent_keys = {
            _constraint_identity(value) for value in task["persistent_constraints"]
        }
        constraints = _strings(proposal.get("constraints"))
        if task.get("constraints_revision") == revision:
            constraints = _union(task.get("constraints", []), constraints)
        deduplicated = [
            value for value in constraints if _constraint_identity(value) not in persistent_keys
        ]
        if len(deduplicated) != len(constraints):
            _audit(task, "turn_constraint_deduplicated", constraints=[
                value for value in constraints if value not in deduplicated
            ])
        task.update(constraints=deduplicated, constraints_scope="turn",
                    constraints_revision=revision, constraints_stage=task["stage"])
        for constraint in deduplicated:
            record = {"text": constraint, "scope": "turn", "revision": revision,
                      "stage": task["stage"], "source_turn_id": _text(anchor.get("turn_id"))}
            history = task.setdefault("constraint_history", [])
            if record not in history:
                history.append(record)

        working_proposal = copy.deepcopy(proposal)
        ignored_new_items: list[str] = []
        if effective_mode == "execute_existing":
            allowed = {
                value for item in task.get("items", [])
                for value in (item.get("id"), item.get("key")) if _text(value)
            }
            kept = []
            for raw in working_proposal.get("items", []):
                if not isinstance(raw, dict):
                    continue
                if (_text(raw.get("id")) in allowed or _text(raw.get("key")) in allowed):
                    kept.append(raw)
                else:
                    ignored_new_items.append(_text(raw.get("title")) or _text(raw.get("key")))
            working_proposal["items"] = kept
            if ignored_new_items:
                _audit(task, "new_items_ignored", titles=ignored_new_items,
                       reason="当前阶段已有可执行事项，禁止追加泛化事项。")

        existing_ids = {item["id"] for item in task["items"]}
        self._merge_items(task, working_proposal.get("items"), planning_anchor)
        self._model_updates(
            task, working_proposal.get("updates"), anchor, existing_ids, result_evidence,
        )
        new_ids = [item["id"] for item in task["items"] if item["id"] not in before_items]
        if effective_mode == "replan_same_task" and task.get("stage"):
            for item in task.get("items", []):
                if item["id"] in new_ids and item.get("stage") != task["stage"]:
                    item["scope"] = "suggested"
                    _audit(
                        item, "future_item_downgraded",
                        reason="同阶段重规划不能把未来阶段事项加入执行队列。",
                    )
        after_items = {item["id"]: _item_content(item) for item in task.get("items", [])}
        updated_ids = [
            item_id for item_id in after_items
            if item_id in before_items and before_items[item_id] != after_items[item_id]
        ]
        changed = bool(new_ids or updated_ids or relation == "new")
        if changed and created_task:
            plan_revision = 1
        elif changed:
            plan_revision = int(task.get("plan_revision", 1)) + 1
        else:
            plan_revision = int(task.get("plan_revision", 1))
        if changed:
            task["plan_revision"] = plan_revision
            for item in task.get("items", []):
                if item["id"] in new_ids:
                    item["added_plan_revision"] = plan_revision
                    item["last_plan_revision"] = plan_revision
                elif item["id"] in updated_ids:
                    item["last_plan_revision"] = plan_revision
            _record_plan_revision(
                task, revision=plan_revision,
                source_turn_id=_text(anchor.get("turn_id")),
                planning_mode=effective_mode or "legacy", task_relation=relation,
                reason=_text(proposal.get("reason")),
                stage_before=stage_before, stage_after=task.get("stage", ""),
                added_item_ids=new_ids, updated_item_ids=updated_ids,
                base_ledger_version=base_ledger_version,
                result_ledger_version=base_ledger_version + 1,
                input_digest=input_digest,
            )

        current = [item for item in task["items"] if item["stage"] == task["stage"]
                   and item["scope"] == "in_scope"]
        if current and resolved_status == "in_progress":
            task["stage_status"] = "in_progress"
        elif current and resolved_status == "completed" and all(
            item["status"] in TERMINAL for item in current
        ):
            task["stage_status"] = "completed"
        elif current and proposal.get("stage_status") == "completed" and all(
            item["status"] in TERMINAL for item in current
        ):
            task["stage_status"] = "completed"
        elif any(item["status"] not in TERMINAL for item in current):
            task["stage_status"] = "in_progress"
        elif not current:
            task["stage_status"] = "in_progress"
        task["last_planning_mode"] = effective_mode or "legacy"
        task["last_mode_reason"] = _text(proposal.get("reason"))
        task["revision"] = revision
        _refresh(task)
        for record in task.get("plan_revisions", []):
            if (record.get("input_digest") == input_digest
                    and record.get("source_turn_id") == _text(anchor.get("turn_id"))
                    and record.get("planning_mode") == (effective_mode or "legacy")
                    and record.get("base_ledger_version") == base_ledger_version):
                record["result_snapshot"] = _revision_snapshot(
                    ledger, base_ledger_version + 1,
                )
                break
        _audit(task, "reconcile", revision=revision, source_turn_id=_text(anchor.get("turn_id")))
        _audit(ledger, "reconcile", task_id=task["id"], revision=revision, task_relation=relation)
        return self.store.save(scope, session_id, ledger, expected_version, user_id)

    def update(
        self, scope: tuple[str, ...], session_id: str, *, expected_version: int,
        task_id: str, action: str, item_id: str = "", reason: str = "", evidence: str = "",
        commit: str = "", order: list[str] | None = None, user_id: str = "default",
        risk_acknowledged: bool = False,
    ) -> dict:
        ledger = self._load_version(scope, session_id, expected_version, user_id)
        task = _task(ledger, task_id)
        reason, evidence, commit = _text(reason), _text(evidence), _text(commit)
        completion: dict[str, str] = {}
        if action == "activate":
            previous = ledger.get("active_task_id", "")
            ledger.update(active_task_id=task_id, decision_required=False, decision_reason="")
            for entry in ledger.get("tasks", []):
                if entry.get("id") == task_id:
                    entry.update(task_status="active", reactivated_at=_now())
                    entry.pop("archived_at", None)
                    entry.pop("archive_reason", None)
                    entry.pop("superseded_by", None)
            if previous and previous != task_id:
                _archive_other_tasks(ledger, task_id, revision=_text(ledger.get("revision")))
        elif action == "skip_stage":
            if not reason:
                raise ValueError("请填写跳过阶段的原因。")
            if (ledger.get("active_task_id") != task_id or ledger.get("decision_required")
                    or not can_skip_stage(task)):
                raise ValueError("只有当前任务中没有待执行事项的非最终阶段可以跳过。")
            source = task["stage"]
            target = next_stage(source)
            task["stage_history"].append({
                "from_stage": source, "to_stage": target, "status": "skipped",
                "approved_by": user_id, "approved_at": _now(), "reason": reason,
            })
            task.update(
                stage=target, stage_status="in_progress", stage_gate={},
                stage_entry={"stage": target, "approved": True, "basis": "user_skipped_stage"},
            )
        elif action == "extract_task":
            item = _item(task, item_id)
            if item.get("status") in TERMINAL | EXECUTING:
                raise ValueError("Only pending or blocked items can become a separate task")
            source_stage = _text(item.get("stage")) or task["stage"]
            if source_stage not in STAGES:
                raise ValueError("Item stage is not valid for a separate task")
            new_task_id = "task-" + uuid.uuid4().hex
            new_item = copy.deepcopy(item)
            dropped_dependencies = _strings(new_item.get("depends_on"))
            new_item.update({
                "id": "item-" + uuid.uuid4().hex,
                "stage": source_stage,
                "order": 0,
                "depends_on": [],
                "activation_item_id": "",
                "added_plan_revision": 1,
                "last_plan_revision": 1,
                "extracted_from_task_id": task_id,
                "extracted_from_item_id": item_id,
            })
            if dropped_dependencies:
                _audit(new_item, "dependencies_dropped", dependencies=dropped_dependencies)
            new_task = {
                "id": new_task_id, "goal": _text(item.get("title")) or task["goal"],
                "stage": source_stage, "stage_status": "in_progress",
                "goal_basis": "explicit", "reason": reason or "用户将事项转为独立后续任务",
                "constraints": [],
                "persistent_constraints": copy.deepcopy(
                    task.get("persistent_constraints", []),
                ),
                "items": [new_item], "recommended_item_id": "", "selection_reason": "",
                "extracted_from_task_id": task_id,
                "task_status": "active", "stage_graph_version": STAGE_GRAPH_VERSION,
                "stage_gate": {}, "stage_gate_history": [], "plan_revision": 1,
                "plan_revisions": [], "stage_entry": {
                    "stage": source_stage, "approved": True,
                    "basis": "extracted_item",
                },
                "stage_history": [],
            }
            ledger["tasks"].append(new_task)
            ledger["active_task_id"] = new_task_id
            ledger["decision_required"] = False
            ledger["decision_reason"] = ""
            _archive_other_tasks(ledger, new_task_id, revision=_text(ledger.get("revision")))
            item.update(
                status="superseded", superseded_by=new_task_id,
                superseded_at=_now(), superseded_reason=reason or "已转为独立后续任务",
            )
            _audit(item, "extract_task", superseded_by=new_task_id, reason=reason)
            _audit(task, "extract_task", item_id=item_id, new_task_id=new_task_id)
            _audit(new_task, "created", basis="extracted_item", source_task_id=task_id)
            _normalize_extracted_tasks(ledger)
            _refresh(new_task)
            digest = hashlib.sha256(json.dumps(
                {"task_id": task_id, "item_id": item_id, "new_task_id": new_task_id},
                ensure_ascii=False, sort_keys=True,
            ).encode("utf-8")).hexdigest()
            _record_plan_revision(
                new_task, revision=1, source_turn_id=_text(item.get("source_turn_id")),
                planning_mode="extract_item_task", task_relation="new",
                reason=new_task["reason"], stage_before=task["stage"],
                stage_after=source_stage, added_item_ids=[new_item["id"]],
                updated_item_ids=[], base_ledger_version=expected_version,
                result_ledger_version=expected_version + 1, input_digest=digest,
            )
            _audit(
                ledger, "extract_task", task_id=task_id, item_id=item_id,
                new_task_id=new_task_id, reason=reason,
            )
            return self.store.save(scope, session_id, ledger, expected_version, user_id)
        elif action == "reorder":
            ids = {item["id"] for item in task["items"]}
            if (not isinstance(order, list) or any(not isinstance(value, str) for value in order)
                    or len(order) != len(ids) or set(order) != ids):
                raise ValueError("Order must include each item ID exactly once")
            previous_order = list(task.get("user_order", []))
            task["user_order"] = list(order)
            for position, value in enumerate(order):
                _item(task, value)["order"] = position
            if previous_order != order:
                task["plan_revision"] = int(task.get("plan_revision", 1)) + 1
                revision = task["plan_revision"]
                changed_ids = list(order)
                for value in changed_ids:
                    _item(task, value)["last_plan_revision"] = revision
                digest = hashlib.sha256(
                    json.dumps(
                        {"task_id": task_id, "order": order},
                        ensure_ascii=False, sort_keys=True,
                    ).encode("utf-8")
                ).hexdigest()
                _record_plan_revision(
                    task, revision=revision, source_turn_id="",
                    planning_mode="user_reorder", task_relation="same",
                    reason=reason or "用户调整事项顺序",
                    stage_before=task["stage"], stage_after=task["stage"],
                    added_item_ids=[], updated_item_ids=changed_ids,
                    base_ledger_version=expected_version,
                    result_ledger_version=ledger.get("version", expected_version) + 1,
                    input_digest=digest,
                )
        else:
            item = _item(task, item_id)
            status = item["status"]
            if action == "complete":
                if not evidence:
                    raise ValueError("Completion requires evidence")
                if status not in {"pending", "in_progress", "awaiting_acceptance"}:
                    raise ValueError("Item cannot be completed in its current state")
                completed_at = _now()
                if item.get("scope", "in_scope") == "suggested":
                    item["scope"] = "in_scope"
                    item["authorized_by"] = "user"
                item.update(
                    status="completed", completion_evidence=evidence,
                    completed_by=user_id, completed_at=completed_at,
                    completion_commit=commit,
                )
                completion = {
                    "completed_by": user_id, "completed_at": completed_at, "commit": commit,
                }
            elif action in {"cancel", "defer", "supersede"}:
                if not reason:
                    raise ValueError("This action requires a reason")
                if status in TERMINAL or (action == "defer" and status in EXECUTING):
                    raise ValueError("Item cannot change in its current state")
                item["status"] = {"cancel": "cancelled", "defer": "deferred",
                                  "supersede": "superseded"}[action]
            elif action == "resume":
                if status not in {"deferred", "blocked"}:
                    raise ValueError("Only deferred or blocked work can resume")
                item.update(status="pending", blocker="", blocker_kind="", blocker_basis="")
            elif action == "release":
                if not reason:
                    raise ValueError("Releasing an item requires a reason")
                if status not in {"in_progress", "awaiting_acceptance"}:
                    raise ValueError("Only active work can be released")
                item.update(
                    status="pending", blocker="", blocker_kind="", blocker_basis="",
                )
            elif action == "block":
                if not reason:
                    raise ValueError("Blocking an item requires a reason")
                if status in TERMINAL:
                    raise ValueError("Terminal items cannot be blocked")
                item.update(
                    status="blocked", blocker=reason,
                    blocker_kind="capability", blocker_basis="runtime",
                )
            elif action == "approve":
                if not item.get("requires_approval"):
                    raise ValueError("This item does not require approval")
                if status in TERMINAL:
                    raise ValueError("Terminal items cannot be approved")
                high_risk = _has_high_risk_action(item)
                if high_risk and (not reason or risk_acknowledged is not True):
                    raise ValueError(
                        "High-risk approval requires a concrete scope and irreversible-impact acknowledgement"
                    )
                if item.get("scope", "in_scope") == "suggested":
                    item["scope"] = "in_scope"
                    item["authorized_by"] = "user"
                item.update(
                    approval_status="approved", approved_by=user_id,
                    approved_at=_now(), approval_scope=reason if high_risk else "",
                    risk_acknowledged=bool(high_risk and risk_acknowledged),
                )
                if item.get("blocker_kind") == "approval":
                    item.update(
                        status="pending", blocker="", blocker_kind="", blocker_basis="",
                    )
            else:
                raise ValueError("Unknown plan action")
            if evidence:
                item["evidence"] = _union(item["evidence"], [evidence])
            _audit(
                item, action, reason=reason, evidence=evidence, status=item["status"], **completion,
            )
        _refresh(task)
        _audit(
            task, action, item_id=item_id, reason=reason, evidence=evidence,
            order=order, **completion,
        )
        _audit(
            ledger, action, task_id=task_id, item_id=item_id, reason=reason,
            evidence=evidence, **completion,
        )
        return self.store.save(scope, session_id, ledger, expected_version, user_id)

    def transition(
        self, scope: tuple[str, ...], session_id: str, *, task_id: str, item_id: str,
        status: str, reason: str = "", evidence: str = "", user_id: str = "default",
        allow_parallel: bool = False, authorize_suggested: bool = False,
    ) -> dict:
        if status not in EXECUTING:
            raise ValueError("Delivery can only mark in_progress or awaiting_acceptance")
        # Retrying a CAS conflict recomputes eligibility from the winning transaction.
        for attempt in range(8):
            ledger = self.get(scope, session_id, user_id)
            task = _task(ledger, task_id)
            item = _item(task, item_id)
            if item["status"] == status:
                return ledger
            if status == "in_progress":
                if ledger["active_task_id"] != task_id:
                    raise ValueError("Only the active task can start work")
                selectable = selectable_items(
                    task, allow_parallel=allow_parallel, stage=task["stage"],
                )
                if item_id not in {entry["id"] for entry in selectable}:
                    raise ValueError("Item is not executable")
                if (not allow_parallel and any(
                    entry["status"] == "in_progress" for other in ledger["tasks"]
                    for entry in other["items"]
                )):
                    raise ValueError("Other work is already executing")
                if item.get("scope", "in_scope") == "suggested":
                    if not authorize_suggested:
                        raise ValueError("建议事项需要用户显式选择后才能执行")
                    item["scope"] = "in_scope"
                item["authorized_by"] = "user"
                if task["stage"] != item["stage"]:
                    raise ValueError("Item is not in the current stage")
                task.update(stage_status="in_progress")
            elif item["status"] != "in_progress" or not _text(evidence):
                raise ValueError("Acceptance requires an executed item and result evidence")
            item["status"] = status
            if _text(evidence):
                item["evidence"] = _union(item["evidence"], [_text(evidence)])
            _audit(item, "transition", status=status, reason=_text(reason),
                   evidence=_text(evidence))
            _refresh(task)
            _audit(task, "transition", item_id=item_id, status=status)
            _audit(ledger, "transition", task_id=task_id, item_id=item_id, status=status)
            try:
                return self.store.save(scope, session_id, ledger, ledger["version"], user_id)
            except PlanConflict:
                if attempt == 7:
                    raise
        raise PlanConflict("Plan changed; retry delivery observation")
