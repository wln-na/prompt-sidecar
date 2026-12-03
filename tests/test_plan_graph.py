"""The SVG graph projection is deterministic and retains abandoned history."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from plan_graph import build_plan_graph


def fixture() -> dict:
    return {
        "id": "task-graph",
        "stage": "design",
        "stage_status": "in_progress",
        "plan_revision": 2,
        "stage_gate": {"status": "awaiting_approval", "from_stage": "analysis"},
        "stage_gate_history": [
            {"request_id": "old", "from_stage": "analysis", "to_stage": "design",
             "status": "approved"},
        ],
        "plan_revisions": [{"revision": 1}, {"revision": 2}],
        "items": [
            {
                "id": "item-a", "title": "Done <analysis>", "stage": "analysis",
                "scope": "in_scope", "status": "completed", "depends_on": [],
                "order": 0, "priority": 1, "added_plan_revision": 1,
                "last_plan_revision": 1, "completion_evidence": "verified",
            },
            {
                "id": "item-b", "title": "Design API", "stage": "design",
                "scope": "in_scope", "status": "pending", "depends_on": ["item-a"],
                "order": 1, "priority": 1, "added_plan_revision": 2,
                "last_plan_revision": 2,
            },
            {
                "id": "item-c", "title": "Future proposal", "stage": "implementation",
                "scope": "suggested", "status": "pending", "depends_on": [],
                "order": 2, "priority": 2, "added_plan_revision": 2,
                "last_plan_revision": 2,
            },
            {
                "id": "item-blocked", "title": "Blocked work", "stage": "design",
                "scope": "in_scope", "status": "blocked", "depends_on": [],
                "order": 3, "priority": 2, "blocker": "Need approval",
                "added_plan_revision": 2, "last_plan_revision": 2,
            },
        ],
    }


class PlanGraphTests(unittest.TestCase):
    def test_graph_has_stable_top_level_shape_and_endpoints(self) -> None:
        graph = build_plan_graph(fixture())
        self.assertEqual(
            set(graph),
            {"version", "task_id", "plan_revision", "lanes", "nodes", "edges", "meta"},
        )
        ids = {node["id"] for node in graph["nodes"]}
        self.assertIn("start", ids)
        self.assertIn("end", ids)
        self.assertIn("stage:analysis", ids)
        self.assertIn("gate:analysis", ids)
        self.assertIn("item:item-b", ids)
        self.assertEqual(graph["task_id"], "task-graph")
        self.assertEqual(graph["plan_revision"], 2)

    def test_items_keep_dependencies_blockers_suggestions_and_revisions(self) -> None:
        graph = build_plan_graph(fixture())
        nodes = {node["id"]: node for node in graph["nodes"]}
        self.assertEqual(nodes["item:item-a"]["state"], "terminal")
        self.assertEqual(nodes["item:item-b"]["added_plan_revision"], 2)
        self.assertEqual(nodes["item:item-c"]["state"], "suggested")
        self.assertEqual(nodes["item:item-blocked"]["state"], "blocked")
        edge_ids = {edge["id"] for edge in graph["edges"]}
        self.assertIn("edge:item:item-a:item:item-b:depends_on", edge_ids)
        self.assertIn("edge:item:item-b:gate:design:stage_exit", edge_ids)
        self.assertEqual(graph["meta"]["current_stage"], "design")
        self.assertEqual(len(graph["meta"]["revisions"]), 2)

    def test_parallel_ready_siblings_are_marked_without_dependency_edges(self) -> None:
        task = fixture()
        task["items"] = [
            {"id": "one", "title": "One", "stage": "design", "scope": "in_scope",
             "status": "pending", "depends_on": [], "order": 0, "priority": 1},
            {"id": "two", "title": "Two", "stage": "design", "scope": "in_scope",
             "status": "pending", "depends_on": [], "order": 1, "priority": 1},
        ]
        graph = build_plan_graph(task)
        nodes = {node["id"]: node for node in graph["nodes"]}
        self.assertTrue(nodes["item:one"]["ready"])
        self.assertTrue(nodes["item:one"]["parallel"])
        self.assertTrue(nodes["item:two"]["parallel"])
        self.assertEqual(graph["meta"]["ready_item_ids"], ["one", "two"])
        self.assertFalse(any(edge["type"] == "depends_on" for edge in graph["edges"]))

    def test_goal_completion_requires_current_verification_evidence(self) -> None:
        task = fixture()
        task["stage"] = "verification"
        task["stage_status"] = "completed"
        task["items"] = [
            {
                "id": "old-evidence", "title": "Old implementation evidence",
                "stage": "implementation", "scope": "in_scope", "status": "completed",
                "completion_evidence": "old evidence", "depends_on": [],
            },
            {
                "id": "cancelled-verification", "title": "Cancelled verification",
                "stage": "verification", "scope": "in_scope", "status": "cancelled",
                "depends_on": [],
            },
        ]

        graph = build_plan_graph(task)

        self.assertFalse(graph["meta"]["goal_complete"])

    def test_unknown_stage_missing_dependency_and_cycle_do_not_raise(self) -> None:
        task = fixture()
        task["items"].extend([
            {"id": "bad", "title": "Bad stage", "stage": "unknown", "scope": "in_scope",
             "status": "pending", "depends_on": ["missing"]},
            {"id": "loop-a", "title": "Loop A", "stage": "design", "scope": "in_scope",
             "status": "pending", "depends_on": ["loop-b"]},
            {"id": "loop-b", "title": "Loop B", "stage": "design", "scope": "in_scope",
             "status": "pending", "depends_on": ["loop-a"]},
        ])
        graph = build_plan_graph(task)
        self.assertIn("unassigned", {lane["id"] for lane in graph["lanes"]})
        self.assertTrue(graph["meta"]["broken_dependencies"])
        self.assertIn("item:bad", {node["id"] for node in graph["nodes"]})

    def test_graph_is_pure_and_empty_task_is_safe(self) -> None:
        task = fixture()
        before = copy.deepcopy(task)
        build_plan_graph(task)
        self.assertEqual(task, before)
        empty = build_plan_graph(None)
        self.assertEqual(empty["nodes"], [])
        self.assertEqual(empty["edges"], [])


if __name__ == "__main__":
    unittest.main()
