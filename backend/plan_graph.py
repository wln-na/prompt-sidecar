"""Read-only graph projection for the fixed stage plan and dynamic work items."""

from __future__ import annotations

from typing import Any

from continuation_plan import (
    STAGE_ORDER,
    STAGE_SEQUENCE,
    TERMINAL,
    activation_state,
)


GRAPH_VERSION = 1


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _item_sort(item: dict[str, Any]) -> tuple:
    order = item.get("order")
    priority = item.get("priority")
    return (
        order if type(order) is int else 10_000,
        priority if type(priority) is int else 9,
        _text(item.get("id")),
    )


def _stage_state(task: dict[str, Any], stage: str) -> str:
    current = _text(task.get("stage"))
    status = _text(task.get("stage_status"))
    if stage not in STAGE_ORDER:
        return "future"
    if current not in STAGE_ORDER:
        return "future"
    if STAGE_ORDER[stage] < STAGE_ORDER[current]:
        if any(
            entry.get("from_stage") == stage and entry.get("status") == "skipped"
            for entry in task.get("stage_history", [])
        ):
            return "skipped"
        return "completed"
    if STAGE_ORDER[stage] > STAGE_ORDER[current]:
        return "future"
    if status == "completed":
        return "completed"
    return "in_progress"


def _gate_state(task: dict[str, Any], stage: str) -> str:
    current = _text(task.get("stage"))
    state = _stage_state(task, stage)
    if stage == current:
        gate = task.get("stage_gate")
        if (isinstance(gate, dict)
                and _text(gate.get("from_stage")) == stage
                and _text(gate.get("status"))):
            return _text(gate.get("status"))
        return "completed" if state == "completed" else "pending"
    if state == "completed":
        return "approved"
    return "pending"


def _ready_items(task: dict[str, Any], items: list[dict[str, Any]]) -> set[str]:
    current = _text(task.get("stage"))
    indexed = {_text(item.get("id")): item for item in items}
    ready: set[str] = set()
    for item in items:
        if (
            item.get("stage") != current
            or item.get("scope", "in_scope") != "in_scope"
            or item.get("status") != "pending"
            or item.get("blocker")
            or not activation_state(task, item)[0]
        ):
            continue
        dependencies = [
            dependency for dependency in item.get("depends_on", [])
            if not (
                item.get("activation_condition") == "on_dependency_failure"
                and dependency == item.get("activation_item_id")
            )
        ]
        if all(indexed.get(dependency, {}).get("status") == "completed"
               for dependency in dependencies):
            ready.add(_text(item.get("id")))
    return ready


def _node_state(task: dict[str, Any], item: dict[str, Any], ready: set[str]) -> str:
    status = _text(item.get("status")) or "pending"
    item_id = _text(item.get("id"))
    if status in TERMINAL:
        return "terminal"
    if status == "blocked" or item.get("blocker"):
        return "blocked"
    if item.get("scope", "in_scope") == "suggested":
        return "suggested"
    if item.get("stage") != task.get("stage"):
        return "future"
    if status == "pending" and item_id in ready:
        return "ready"
    return status


def _edge(edge_id: str, edge_type: str, source: str, target: str, state: str) -> dict:
    return {"id": edge_id, "type": edge_type, "from": source, "to": target, "state": state}


def build_plan_graph(task: dict[str, Any] | None) -> dict[str, Any]:
    """Build a deterministic, read-only graph without changing the plan."""
    if not isinstance(task, dict):
        return {
            "version": GRAPH_VERSION,
            "task_id": "",
            "plan_revision": 1,
            "lanes": [],
            "nodes": [],
            "edges": [],
            "meta": {
                "current_stage": "",
                "stage_status": "",
                "goal_complete": False,
                "stage_gate_status": "",
                "revisions": [],
                "stage_gate_history": [],
                "broken_dependencies": [],
            },
        }

    items = [
        item for item in task.get("items", [])
        if isinstance(item, dict)
    ]
    items.sort(key=_item_sort)
    task_stage = _text(task.get("stage"))
    task_status = _text(task.get("stage_status"))
    current_items = [
        item for item in items
        if item.get("stage") == task_stage and item.get("scope") == "in_scope"
    ]
    goal_complete = (
        task_stage == "verification"
        and task_status == "completed"
        and any(
            item.get("status") == "completed"
            and _text(item.get("completion_evidence"))
            for item in current_items
        )
    )
    ready = _ready_items(task, items)
    current_index = STAGE_ORDER.get(task_stage, -1)
    lanes: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = [
        {"id": "start", "type": "start", "label": "开始", "state": "start"},
    ]
    edges: list[dict[str, Any]] = []

    for stage in STAGE_SEQUENCE:
        stage_items = [item for item in items if item.get("stage") == stage]
        state = _stage_state(task, stage)
        lanes.append({
            "id": stage,
            "state": state,
            "stage_status": task_status if stage == task_stage else "",
            "item_ids": [
                "item:" + (_text(item.get("id")) or f"unknown-{index}")
                for index, item in enumerate(stage_items)
            ],
        })
        stage_id = "stage:" + stage
        gate_id = "gate:" + stage
        nodes.append({
            "id": stage_id, "type": "stage", "label": stage,
            "stage": stage, "state": state, "added_plan_revision": 0,
            "last_plan_revision": 0,
        })
        nodes.append({
            "id": gate_id, "type": "gate", "label": "阶段闸门",
            "stage": stage, "state": _gate_state(task, stage),
            "added_plan_revision": 0, "last_plan_revision": 0,
        })
        edges.append(_edge(
            f"edge:start:{stage_id}" if stage == STAGE_SEQUENCE[0]
            else f"edge:gate:{STAGE_SEQUENCE[STAGE_ORDER[stage] - 1]}:{stage_id}",
            "stage_flow", "start" if stage == STAGE_SEQUENCE[0]
            else f"gate:{STAGE_SEQUENCE[STAGE_ORDER[stage] - 1]}",
            stage_id, state,
        ))
        edges.append(_edge(
            f"edge:{stage_id}:{gate_id}", "stage_exit", stage_id, gate_id, state,
        ))
        dependencies_by_item = {
            _text(item.get("id")): [value for value in item.get("depends_on", [])
                                    if _text(value)]
            for item in stage_items
        }
        for item in stage_items:
            item_id = _text(item.get("id")) or "unknown"
            node_id = "item:" + item_id
            item_state = _node_state(task, item, ready)
            added_revision = item.get("added_plan_revision", task.get("plan_revision", 1))
            last_revision = item.get("last_plan_revision", added_revision)
            nodes.append({
                "id": node_id,
                "type": "item",
                "label": _text(item.get("title")) or item_id,
                "item_id": item_id,
                "stage": stage,
                "scope": _text(item.get("scope")) or "in_scope",
                "status": _text(item.get("status")) or "pending",
                "state": item_state,
                "kind": _text(item.get("kind")) or "work",
                "ready": item_id in ready,
                "parallel": item_id in ready and len(ready) > 1,
                "blocker": _text(item.get("blocker")),
                "added_plan_revision": added_revision,
                "last_plan_revision": last_revision,
            })
            has_same_stage_predecessor = any(
                dependency in {
                    _text(other.get("id")) for other in stage_items
                }
                for dependency in dependencies_by_item[item_id]
            )
            if not has_same_stage_predecessor:
                edges.append(_edge(
                    f"edge:{stage_id}:{node_id}:stage_entry",
                    "stage_entry", stage_id, node_id, item_state,
                ))
            edges.append(_edge(
                f"edge:{node_id}:{gate_id}:stage_exit",
                "stage_exit", node_id, gate_id, item_state,
            ))
        for item in stage_items:
            item_id = _text(item.get("id"))
            for dependency in item.get("depends_on", []):
                dependency_id = "item:" + _text(dependency)
                if not any(
                    _text(item.get("id")) == _text(dependency)
                    for item in items
                ):
                    continue
                edges.append(_edge(
                    f"edge:{dependency_id}:item:{item_id}:depends_on",
                    "depends_on", dependency_id, "item:" + item_id, item.get("status", "pending"),
                ))

    unassigned = [item for item in items if item.get("stage") not in STAGE_ORDER]
    if unassigned:
        lanes.append({
            "id": "unassigned",
            "state": "invalid",
            "stage_status": "",
            "item_ids": [
                "item:" + (_text(item.get("id")) or f"unknown-{index}")
                for index, item in enumerate(unassigned)
            ],
        })
        for index, item in enumerate(unassigned):
            item_id = _text(item.get("id")) or f"unknown-{index}"
            node_id = "item:" + item_id
            nodes.append({
                "id": node_id, "type": "item",
                "label": _text(item.get("title")) or item_id,
                "item_id": item_id, "stage": _text(item.get("stage")),
                "scope": _text(item.get("scope")) or "in_scope",
                "status": _text(item.get("status")) or "pending",
                "state": "blocked", "kind": _text(item.get("kind")) or "work",
                "ready": False, "parallel": False,
                "blocker": _text(item.get("blocker")) or "未知阶段",
                "added_plan_revision": item.get("added_plan_revision", 1),
                "last_plan_revision": item.get("last_plan_revision", 1),
            })
            edges.append(_edge(
                f"edge:start:{node_id}:unassigned", "unassigned", "start", node_id, "blocked",
            ))

    nodes.append({"id": "end", "type": "end", "label": "结束", "state": "end"})
    if goal_complete:
        edges.append(_edge(
            "edge:gate:verification:end:goal_complete", "goal_complete",
            "gate:verification", "end", "completed",
        ))
    else:
        edges.append(_edge(
            "edge:gate:verification:end:pending", "goal_complete",
            "gate:verification", "end", "pending",
        ))

    broken_dependencies = []
    item_ids = {_text(item.get("id")) for item in items if _text(item.get("id"))}
    for item in items:
        item_id = _text(item.get("id"))
        for dependency in item.get("depends_on", []):
            dependency_id = _text(dependency)
            if dependency_id and dependency_id not in item_ids:
                broken_dependencies.append({
                    "item_id": item_id,
                    "dependency_id": dependency_id,
                })

    # Deduplicate and sort for stable API responses and SVG layout.
    nodes_by_id = {node["id"]: node for node in nodes}
    edges_by_id = {edge["id"]: edge for edge in edges}
    sorted_nodes = sorted(nodes_by_id.values(), key=lambda node: (
        0 if node["type"] == "start" else 1 if node["type"] == "stage" else
        2 if node["type"] == "gate" else 3 if node["type"] == "item" else 4,
        _text(node.get("stage")), node["id"],
    ))
    sorted_edges = sorted(edges_by_id.values(), key=lambda edge: edge["id"])
    return {
        "version": GRAPH_VERSION,
        "task_id": _text(task.get("id")),
        "plan_revision": task.get("plan_revision", 1),
        "lanes": lanes,
        "nodes": sorted_nodes,
        "edges": sorted_edges,
        "meta": {
            "current_stage": task_stage,
            "stage_status": task_status,
            "goal_complete": goal_complete,
            "stage_gate_status": _gate_state(task, task_stage) if task_stage else "",
            "revisions": [
                {key: value for key, value in record.items() if key != "result_snapshot"}
                if isinstance(record, dict) else record
                for record in task.get("plan_revisions", [])
            ],
            "stage_gate_history": list(task.get("stage_gate_history", [])),
            "broken_dependencies": broken_dependencies,
            "ready_item_ids": sorted(ready),
            "current_stage_index": current_index,
        },
    }
