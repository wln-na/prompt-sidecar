"""Incremental continuation planning with evidence and explicit user acceptance."""

from __future__ import annotations

import copy
import uuid
import re
from datetime import datetime, timezone

from continuation_store import ContinuationStore, PlanConflict


TERMINAL = {"completed", "cancelled", "superseded", "skipped"}
EXECUTING = {"in_progress", "awaiting_acceptance"}
TASK_STATUSES = {"active", "archived"}
ACTIVATION_CONDITIONS = {"always", "on_dependency_failure", "manual"}
APPROVAL_STATUSES = {"not_required", "pending", "approved", "rejected"}
STAGES = {"analysis", "design", "implementation", "verification"}
STAGE_ORDER = {stage: index for index, stage in enumerate(
    ("analysis", "design", "implementation", "verification")
)}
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
            not isinstance(part, str) or not part.strip() for part in entry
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


def _normalize_task_statuses(ledger: dict) -> None:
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
    return {
        "version": ledger.get("version", 0),
        "active_task_id": ledger.get("active_task_id", ""),
        "task_relation": ledger.get("task_relation", ""),
        "decision_required": bool(ledger.get("decision_required", False)),
        "decision_reason": ledger.get("decision_reason", ""),
        "tasks": [copy.deepcopy(active)] if active else [],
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


def selectable_items(task: dict, *, allow_parallel: bool = False) -> list[dict]:
    items = task.get("items", [])
    if not allow_parallel and any(item.get("status") == "in_progress" for item in items):
        return []
    indexed = {item["id"]: item for item in items}
    errors = _dependency_errors(items)
    return [item for item in _ordered(task)
            if item.get("status") == "pending"
            and not item.get("blocker") and item["id"] not in errors
            and activation_state(task, item)[0]
            and all(dep in indexed and indexed[dep].get("status") == "completed"
                    for dep in item.get("depends_on", [])
                    if not (item.get("activation_condition") == "on_dependency_failure"
                            and dep == item.get("activation_item_id", "")))]


def _refresh(task: dict) -> None:
    items = task["items"]
    indexed = {item["id"]: item for item in items}
    errors = _dependency_errors(items)
    for item in items:
        before = (item.get("status", "pending"), item.get("blocker", ""))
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
                item.update(
                    status="blocked", blocker=activation_reason,
                    blocker_kind="activation", blocker_basis="explicit",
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
    candidates = selectable_items(task)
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
    def _merge_items(task: dict, rows: object, anchor: dict) -> None:
        if not isinstance(rows, list):
            return
        indexed = {item["id"]: item for item in task["items"]}
        keys = {item["key"]: item for item in task["items"]}
        aliases = {**{key: value["id"] for key, value in keys.items()},
                   **{key: key for key in indexed}}
        pending_dependencies: list[tuple[dict, list[str]]] = []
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
                item["verification_commands"] = _union_commands(
                    item.get("verification_commands", []),
                    raw.get("verification_commands"),
                )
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
                    blocker_quote in _text(anchor.get("user_request"))
                    or blocker_quote in _text(anchor.get("final_result"))
                ))
                if blocker_verified and item["status"] in {"pending", "in_progress", "blocked"}:
                    item.update(status="blocked", blocker=blocker, blocker_kind="model",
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
            user_request = _text(anchor.get("user_request"))
            final_result = _text(anchor.get("final_result"))
            verified = bool(quote and (quote in user_request or quote in final_result))
            authorized = bool(quote and quote in user_request and raw.get("scope") == "in_scope")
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
            )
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
                "write_paths": _strings(raw.get("write_paths")),
                "risk_level": _text(raw.get("risk_level")),
                "verification_commands": _commands(raw.get("verification_commands")),
                "activation_condition": activation_condition,
                "activation_item_id": _text(raw.get("activation_item_id")),
                "requires_approval": requires_approval,
                "approval_status": "pending" if requires_approval else "not_required",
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
                    blocker_quote in user_request or blocker_quote in final_result
                ))
                item.update(
                    status="blocked", blocker=blocker or "阻塞原因待确认。",
                    blocker_kind="external", blocker_basis=(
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
            blocker_valid = bool(quote and (quote in user_request or quote in final_result))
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
        result_evidence: dict[str, str] | None = None,
    ) -> dict:
        ledger = self._load_version(scope, session_id, expected_version, user_id)
        if not isinstance(proposal, dict) or not isinstance(anchor, dict):
            raise ValueError("Invalid proposal or anchor")
        relation = proposal.get("task_relation", "uncertain")
        if relation not in {"same", "new", "uncertain"}:
            relation = "uncertain"
        task = active_task(ledger)
        proposed_id = _text(proposal.get("task_id"))
        if relation == "same" and task and proposed_id and proposed_id != task["id"]:
            relation = "uncertain"
        ledger.update(task_relation=relation, decision_required=relation == "uncertain")
        ledger["decision_reason"] = "请确认当前分析属于哪个任务。" if relation == "uncertain" else ""
        if relation == "uncertain":
            _audit(ledger, "reconcile_uncertain", revision=revision)
            return self.store.save(scope, session_id, ledger, expected_version, user_id)
        proposed_stage = _text(proposal.get("stage"))
        stage_quote = _text(proposal.get("stage_quote"))
        resolved_stage, resolved_status = _resolve_stage(
            proposed_stage, stage_quote, _text(anchor.get("user_request")),
        )
        if relation == "new" or task is None:
            task = {
                "id": "task-" + uuid.uuid4().hex, "goal": _text(proposal.get("goal")),
                "stage": resolved_stage or "analysis",
                "stage_status": resolved_status or "in_progress",
                "goal_basis": "inferred", "reason": _text(proposal.get("reason")),
                "constraints": [], "persistent_constraints": [], "items": [],
                "recommended_item_id": "", "selection_reason": "",
                "task_status": "active",
            }
            goal_quote = _text(proposal.get("source_quote")) or task["goal"]
            if (proposal.get("goal_basis") == "explicit" and goal_quote
                    and goal_quote in _text(anchor.get("user_request"))):
                task["goal_basis"] = "explicit"
            ledger["tasks"].append(task)
            ledger["active_task_id"] = task["id"]
            _archive_other_tasks(ledger, task["id"], revision=revision)
            _audit(task, "created", revision=revision)
        else:
            task["task_status"] = "active"
            _archive_other_tasks(ledger, task["id"], revision=revision)

        stage_reached = any(
            item.get("stage") == resolved_stage
            and item.get("status") in (EXECUTING | {"completed"})
            for item in task["items"]
        )
        stage_evidenced = bool(stage_quote and (
            stage_quote in _text(anchor.get("user_request"))
            or stage_quote in _text(anchor.get("final_result"))
        ))
        if (resolved_stage in STAGES and resolved_stage != task["stage"]
                and (stage_reached or stage_evidenced)):
            previous_stage = task["stage"]
            task["stage"] = resolved_stage
            task["constraints"] = []
            _audit(task, "stage_changed", previous=previous_stage, stage=resolved_stage,
                   proposed_stage=proposed_stage, evidence=stage_quote)
        elif resolved_stage in STAGES and resolved_stage != task["stage"]:
            _audit(task, "stage_change_ignored", proposed_stage=proposed_stage,
                   reason="缺少本任务已到达该阶段的证据")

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
        existing_ids = {item["id"] for item in task["items"]}
        self._merge_items(task, proposal.get("items"), anchor)
        self._model_updates(
            task, proposal.get("updates"), anchor, existing_ids, result_evidence,
        )
        # A model's completed label cannot hide unfinished work in the current stage.
        current = [item for item in task["items"] if item["stage"] == task["stage"]
                   and item["scope"] == "in_scope"]
        if resolved_status == "in_progress":
            task["stage_status"] = "in_progress"
        elif resolved_status == "completed" and all(
            item["status"] in TERMINAL for item in current
        ):
            task["stage_status"] = "completed"
        elif proposal.get("stage_status") == "completed" and all(
            item["status"] in TERMINAL for item in current
        ):
            task["stage_status"] = "completed"
        elif any(item["status"] not in TERMINAL for item in current):
            task["stage_status"] = "in_progress"
        elif not current and proposal.get("stage_status") in {"in_progress", "completed"}:
            task["stage_status"] = proposal["stage_status"]
        task["revision"] = revision
        _refresh(task)
        _audit(task, "reconcile", revision=revision, source_turn_id=_text(anchor.get("turn_id")))
        _audit(ledger, "reconcile", task_id=task["id"], revision=revision, task_relation=relation)
        return self.store.save(scope, session_id, ledger, expected_version, user_id)

    def update(
        self, scope: tuple[str, ...], session_id: str, *, expected_version: int,
        task_id: str, action: str, item_id: str = "", reason: str = "", evidence: str = "",
        commit: str = "", order: list[str] | None = None, user_id: str = "default",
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
        elif action == "reorder":
            ids = {item["id"] for item in task["items"]}
            if (not isinstance(order, list) or any(not isinstance(value, str) for value in order)
                    or len(order) != len(ids) or set(order) != ids):
                raise ValueError("Order must include each item ID exactly once")
            task["user_order"] = list(order)
            for position, value in enumerate(order):
                _item(task, value)["order"] = position
        else:
            item = _item(task, item_id)
            status = item["status"]
            if action == "complete":
                if not evidence:
                    raise ValueError("Completion requires evidence")
                if status not in {"pending", "in_progress", "awaiting_acceptance"}:
                    raise ValueError("Item cannot be completed in its current state")
                completed_at = _now()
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
                item.update(status="pending", blocker="", blocker_kind="")
            elif action == "approve":
                if not item.get("requires_approval"):
                    raise ValueError("This item does not require approval")
                if status in TERMINAL:
                    raise ValueError("Terminal items cannot be approved")
                item.update(
                    approval_status="approved", approved_by=user_id,
                    approved_at=_now(),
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
        allow_parallel: bool = False,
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
                selectable = selectable_items(task, allow_parallel=allow_parallel)
                if item_id not in {entry["id"] for entry in selectable}:
                    raise ValueError("Item is not executable")
                if (not allow_parallel and any(
                    entry["status"] == "in_progress" for other in ledger["tasks"]
                    for entry in other["items"]
                )):
                    raise ValueError("Other work is already executing")
                item["authorized_by"] = "user"
                if task["stage"] != item["stage"]:
                    task["constraints"] = []
                task.update(stage=item["stage"], stage_status="in_progress")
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
