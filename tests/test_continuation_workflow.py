"""Persistent next-step planning through real HTTP routes with a synthetic bridge."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

import test_turn_continuation_api as continuation_tests
from test_turn_continuation_api import ANCHOR
import server
from continuation_plan import active_task
from continuation_store import ContinuationStore


def proposed_plan() -> dict:
    return {
        "task_relation": "same", "goal": "改进下一步规划", "goal_basis": "explicit",
        "stage": "design", "stage_status": "in_progress",
        "stage_quote": "设计方案已完成。",
        "reason": "设计已交付；具体事件核查留在后续阶段。",
        "constraints": ["本轮只设计，不修改实现。"],
        "items": [
            {"key": "design", "title": "编写改造设计", "kind": "proposal", "stage": "design",
             "scope": "in_scope", "priority": 1, "order": 0,
             "depends_on": [], "reason": "先明确待办存储和界面方案", "owner": "agent",
             "completion_criteria": ["写出数据结构和验收用例"],
             "source_quote": "分析问题并提出改进方案"},
            {"key": "incident", "title": "核查具体事件", "kind": "verification",
             "stage": "design", "scope": "in_scope", "priority": 2, "order": 1,
             "depends_on": [], "reason": "独立的证据缺口", "owner": "agent",
             "completion_criteria": ["记录真实输入输出"], "source_quote": "具体事件仍未验证"},
        ], "updates": [],
    }


class ContinuationWorkflowTests(unittest.TestCase):
    setUpClass = classmethod(continuation_tests.TurnContinuationApiTests.setUpClass.__func__)
    tearDownClass = classmethod(continuation_tests.TurnContinuationApiTests.tearDownClass.__func__)
    request = continuation_tests.TurnContinuationApiTests.request
    analyze = continuation_tests.TurnContinuationApiTests.analyze
    send = continuation_tests.TurnContinuationApiTests.send
    def setUp(self) -> None:
        continuation_tests.TurnContinuationApiTests.setUp(self)
        self.db = self.config_path.parent / "continuation.sqlite3"
        server.TURN_CONTINUATION = server.TurnContinuation(ContinuationStore(self.db))
        self.snapshot["anchor"] = {
            **ANCHOR, "user_request": "分析问题并提出改进方案，本轮不修改实现。",
            "final_result": "分析已完成。设计方案已完成。具体事件仍未验证。",
        }

    def model_plan(self, proposal: dict | None = None) -> None:
        self.model.return_value = json.dumps({
            "status": "ready", "request_text": "模型可能优先调查，但代码按计划选择。",
            "reason": "分析已交付", "plan": proposal or proposed_plan(),
        }, ensure_ascii=False)

    def plan(self, user: str = "local") -> dict:
        status, data = self.request("GET", f"/api/next-step/plan?source=codex&session_id=session-one&user={user}")
        self.assertEqual(status, 200, data)
        return data["plan"]

    def action(self, plan: dict, action: str, item: str = "", **extra: object) -> tuple:
        return self.request("POST", "/api/next-step/plan", {
            "source": "codex", "session_id": "session-one", "version": plan["version"],
            "task_id": plan["active_task_id"], "action": action, "item_id": item, **extra,
        })

    def test_plan_selects_design_and_restores_after_restart(self) -> None:
        self.model_plan()
        status, result = self.analyze()
        self.assertEqual(status, 200, result)
        task = result["plan"]["tasks"][0]
        self.assertEqual(result["selected_item_id"], task["items"][0]["id"])
        self.assertIn("编写改造设计", result["request_text"])
        self.assertIn("本轮只设计", result["request_text"])
        self.assertNotIn("INTERNAL_OUTPUT_CONTRACT", result["request_text"])
        self.assertNotIn("This mode only rewrites", result["request_text"])
        self.assertIn("结论 → 变更 → 验证 → 限制 → 下一步", result["request_text"])
        self.assertEqual(len(task["items"]), 2)
        server.TURN_CONTINUATION = server.TurnContinuation(ContinuationStore(self.db))
        self.assertEqual(len(self.plan()["tasks"][0]["items"]), 2)
        self.assertEqual(self.plan("another")["tasks"], [])
        self.bridge.send.assert_not_called()

    def test_plan_responses_include_a_read_only_graph_for_the_active_task(self) -> None:
        self.model_plan()
        status, result = self.analyze()
        self.assertEqual(status, 200, result)
        graph = result["plan"]["graph"]
        self.assertEqual(graph["task_id"], result["plan"]["active_task_id"])
        node_ids = {node["id"] for node in graph["nodes"]}
        self.assertIn("start", node_ids)
        self.assertIn("end", node_ids)

        plan = self.plan()
        self.assertEqual(plan["graph"]["task_id"], plan["active_task_id"])

        updated = self.action(
            plan, "defer", plan["tasks"][0]["items"][1]["id"], reason="稍后处理",
        )
        self.assertEqual(updated[0], 200, updated[1])
        self.assertEqual(updated[1]["plan"]["graph"]["task_id"], plan["active_task_id"])

    def test_direction_and_plan_are_passed_as_evidence_not_automatic_permissions(self) -> None:
        self.model_plan()
        self.analyze(direction="请先写设计")
        prompt = self.model.call_args.args[0]
        self.assertIn('"explicit_direction": "请先写设计"', prompt)
        self.assertIn('"planning_state"', prompt)
        self.assertIn("NEVER permission", prompt)
        self.assertIn("Do not turn every limitation", prompt)
        self.assertIn("highest stage with direct completion evidence", prompt)
        self.assertIn(
            "never repeat a persistent_constraints value", " ".join(prompt.split()),
        )
        self.assertIn("PLAN_ANALYSIS_CONTRACT_V1", prompt)
        self.assertIn("actions (concrete verbs", prompt)
        self.assertIn("write_paths (bounded relative paths", prompt)
        self.assertIn("classify them as L1 instead of read-only L0", prompt)
        self.assertIn("Default to zero new suggested items", prompt)
        self.assertIn("Put routine checks in completion_criteria", prompt)
        self.assertNotIn("Every write item must propose applicable verification commands", prompt)

    def test_persistent_constraints_and_stage_progress_survive_next_analysis(self) -> None:
        proposal = proposed_plan()
        proposal["persistent_constraints"] = ["禁止发布"]
        self.model_plan(proposal)
        _, first = self.analyze()
        self.assertIn("禁止发布", first["request_text"])
        self.snapshot.update(
            revision="rev-two", latest_turn_id="turn-two", status="ready",
            anchor={"turn_id": "turn-two", "user_request": first["request_text"],
                    "final_result": "设计方案已完成。", "evidence": []},
            turns=[*self.snapshot["turns"],
                   {"turn_id": "turn-two", "user_requests": [first["request_text"]]}],
        )
        proposal = proposed_plan()
        proposal.update(stage="design", stage_status="completed",
                        stage_quote="设计方案已完成。", persistent_constraints=[])
        self.model_plan(proposal)
        _, second = self.analyze()
        task = second["plan"]["tasks"][0]
        self.assertEqual(task["stage"], "design")
        self.assertEqual(task["persistent_constraints"], ["禁止发布"])
        self.assertIn("禁止发布", self.model.call_args.args[0])
        self.assertIn("禁止发布", second["request_text"])

    def test_premature_verification_and_duplicate_constraint_are_normalized(self) -> None:
        anchor = {
            "turn_id": "turn-real-failure",
            "user_request": "设计方案已确认，开始实现。不得修改生产配置。本轮只做实现。",
            "final_result": "实现已完成，单元测试通过，发布未执行。",
            "evidence": [],
        }
        self.snapshot.update(
            revision="rev-real-failure", latest_turn_id="turn-real-failure",
            anchor=anchor,
            turns=[{"turn_id": "turn-real-failure", "user_requests": [anchor["user_request"]]}],
        )
        proposal = proposed_plan()
        proposal.update(
            stage="verification", stage_status="in_progress",
            stage_quote=anchor["final_result"],
            constraints=["本轮只做核验，不执行发布。", "不得修改生产配置。"],
            persistent_constraints=["不得修改生产配置。"],
        )
        proposal["items"] = [{
            "key": "verify", "title": "核验实现", "kind": "verification",
            "stage": "verification", "scope": "in_scope", "priority": 1,
            "depends_on": [], "completion_criteria": ["报告核验证据"],
            "source_quote": anchor["final_result"],
        }]
        proposal["updates"] = []
        self.model_plan(proposal)
        status, result = self.analyze()
        self.assertEqual(status, 200, result)
        task = result["plan"]["tasks"][0]
        self.assertEqual(task["stage"], "implementation")
        self.assertEqual(task["stage_status"], "in_progress")
        self.assertEqual(task["constraints"], ["本轮只做核验，不执行发布。"])
        self.assertEqual(task["persistent_constraints"], ["不得修改生产配置。"])
        self.assertEqual(result["status"], "blocked")

    def test_plan_change_invalidates_draft_and_stale_action(self) -> None:
        self.model_plan()
        _, result = self.analyze()
        plan = result["plan"]
        task = plan["tasks"][0]
        status, changed = self.action(plan, "defer", task["items"][1]["id"], reason="稍后核查")
        self.assertEqual(status, 200, changed)
        self.assertEqual(self.send(result["analysis_id"])[1]["error_code"], "plan_conflict")
        self.assertEqual(self.action(plan, "cancel", task["items"][0]["id"], reason="不要")[0], 409)
        self.bridge.send.assert_not_called()

    def test_selected_item_uses_version_and_only_its_scope(self) -> None:
        self.model_plan()
        _, first = self.analyze()
        plan = first["plan"]
        task = plan["tasks"][0]
        incident = task["items"][1]["id"]
        status, chosen = self.analyze(selected_item_id=incident, task_id=task["id"],
                                     plan_version=plan["version"])
        self.assertEqual(status, 200, chosen)
        self.assertEqual(chosen["selected_item_id"], incident)
        self.assertIn("本轮事项：核查具体事件", chosen["request_text"])
        self.assertNotIn("本轮事项：编写改造设计", chosen["request_text"])
        self.assertEqual(self.analyze(selected_item_id=incident, task_id=task["id"], plan_version=0)[0], 409)

    def test_send_and_receipt_survive_restart_without_completion_or_duplicate(self) -> None:
        self.model_plan()
        _, result = self.analyze()
        message = result["request_text"]
        status, receipt = self.send(result["analysis_id"], message)
        self.assertEqual(status, 200, receipt)
        self.assertIn("graph", receipt["plan"])
        task = self.plan()["tasks"][0]
        selected = next(item for item in task["items"] if item["id"] == result["selected_item_id"])
        self.assertEqual(selected["status"], "in_progress")
        status, observed = self.request(
            "GET",
            "/api/next-step/delivery?source=codex&session_id=session-one"
            f"&delivery_id={receipt['delivery_id']}",
        )
        self.assertEqual(status, 200, observed)
        self.assertIn("graph", observed["plan"])
        server.TURN_CONTINUATION = server.TurnContinuation(ContinuationStore(self.db))
        status, retry = self.send(result["analysis_id"], message)
        self.assertEqual(status, 200, retry)
        self.assertEqual(retry["delivery_id"], receipt["delivery_id"])
        self.bridge.send.assert_called_once()

    def test_completed_result_requires_linked_turn_and_explicit_acceptance(self) -> None:
        self.model_plan()
        _, first = self.analyze()
        item_id = first["selected_item_id"]
        _, receipt = self.send(first["analysis_id"], first["request_text"])
        self.snapshot.update(
            revision="rev-two", latest_turn_id="turn-two", status="ready",
            anchor={"turn_id": "turn-two", "user_request": first["request_text"],
                    "final_result": "设计文档已写出数据结构和验收用例。", "evidence": []},
            turns=[*self.snapshot["turns"],
                   {"turn_id": "turn-two", "user_requests": [first["request_text"]]}],
        )
        proposal = proposed_plan()
        proposal["items"] = []
        proposal["updates"] = [{"id": item_id, "status": "awaiting_acceptance",
                                "evidence_quote": "设计文档已写出数据结构和验收用例。",
                                "reason": "完成条件有本轮证据"}]
        self.model_plan(proposal)
        _, checked = self.analyze()
        plan = checked["plan"]
        selected = next(i for i in plan["tasks"][0]["items"] if i["id"] == item_id)
        self.assertEqual(selected["status"], "awaiting_acceptance")
        self.assertEqual(self.action(plan, "complete", item_id)[0], 400)
        status, accepted = self.action(plan, "complete", item_id,
                                       evidence="已查看文档，数据结构和验收用例齐全。",
                                       commit="abc1234")
        self.assertEqual(status, 200, accepted)
        completed = accepted["plan"]["tasks"][0]["items"][0]
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["completion_evidence"], "已查看文档，数据结构和验收用例齐全。")
        self.assertEqual(completed["completion_commit"], "abc1234")
        self.assertTrue(completed["completed_by"])
        self.assertTrue(completed["completed_at"])
        self.assertEqual(len(accepted["plan"]["tasks"][0]["items"]), 2)

    def test_pending_item_accepts_evidence_backed_blocker_from_later_turn(self) -> None:
        self.model_plan()
        _, first = self.analyze()
        incident = first["plan"]["tasks"][0]["items"][1]["id"]
        self.snapshot.update(
            revision="rev-two", latest_turn_id="turn-two", status="ready",
            anchor={"turn_id": "turn-two", "user_request": "继续",
                    "final_result": "凭据失效，核查无法继续。", "evidence": []},
            turns=[*self.snapshot["turns"],
                   {"turn_id": "turn-two", "user_requests": ["继续"]}],
        )
        proposal = proposed_plan()
        proposal["items"] = []
        proposal["updates"] = [{
            "id": incident, "status": "blocked", "reason": "凭据失效",
            "evidence_quote": "凭据失效，核查无法继续。",
        }]
        self.model_plan(proposal)
        status, checked = self.analyze()
        self.assertEqual(status, 200, checked)
        item = next(entry for entry in checked["plan"]["tasks"][0]["items"]
                    if entry["id"] == incident)
        self.assertEqual(item["status"], "blocked")
        self.assertEqual(item["blocker_basis"], "explicit")

    def test_local_send_rejection_does_not_leave_delivery_reservation(self) -> None:
        self.model_plan()
        _, first = self.analyze()
        status, receipt = self.send(first["analysis_id"], first["request_text"])
        self.assertEqual(status, 200, receipt)
        self.bridge.send.assert_called_once()

        self.snapshot["anchor"] = {
            **ANCHOR,
            "user_request": "开始一个新任务：另一个独立任务",
            "final_result": "当前问题需要单独修复。",
        }
        new_plan = proposed_plan()
        new_plan.update(
            task_relation="new", task_relation_quote="开始一个新任务",
            goal="另一个独立任务", stage="analysis",
            stage_quote="开始一个新任务",
            items=[{
                "key": "fresh", "title": "处理新任务", "stage": "analysis",
                "scope": "in_scope", "priority": 1,
                "source_quote": "开始一个新任务",
            }],
        )
        self.model_plan(new_plan)
        _, second = self.analyze()
        self.assertTrue(second["selected_item_id"])
        status, error = self.send(second["analysis_id"], second["request_text"])
        self.assertEqual(status, 409, error)
        self.bridge.send.assert_called_once()
        self.assertEqual(len(self.plan()["deliveries"]), 1)

    def test_new_task_archives_old_pending_items_and_keeps_them_out_of_model_context(self) -> None:
        self.model_plan()
        _, first = self.analyze()
        old_task = first["plan"]["tasks"][0]
        old_title = old_task["items"][0]["title"]

        new_plan = proposed_plan()
        new_plan.update(
            task_relation="new", goal="修复过期待办冲突",
            items=[{
                "key": "fresh", "title": "处理新的当前问题", "kind": "work",
                "stage": "implementation", "scope": "suggested", "priority": 1,
                "reason": "当前轮次的新目标", "completion_criteria": ["问题修复并验证"],
                "source_quote": "点击分析下一步，会话的当前状态和历史的未完成的待办事项有冲突",
            }],
        )
        self.snapshot["anchor"] = {
            **ANCHOR,
            "user_request": "开始一个新任务：点击分析下一步，会话的当前状态和历史的未完成的待办事项有冲突",
            "final_result": "当前问题需要单独修复。",
        }
        new_plan["task_relation_quote"] = "开始一个新任务"
        self.model_plan(new_plan)
        _, second = self.analyze()
        tasks = second["plan"]["tasks"]
        archived = next(task for task in tasks if task["id"] == old_task["id"])
        active = next(task for task in tasks if task["id"] == second["plan"]["active_task_id"])
        self.assertEqual(archived["task_status"], "archived")
        self.assertEqual(active["goal"], "修复过期待办冲突")
        self.assertEqual(active["plan_revision"], 1)

        same_new_task = {**new_plan, "task_relation": "same", "items": []}
        self.model_plan(same_new_task)
        self.analyze()
        prompt = self.model.call_args.args[0]
        saved_plan = prompt.split('"saved_plan":', 1)[1].split(
            ', "explicit_direction"', 1,
        )[0]
        self.assertNotIn(old_title, saved_plan)
        self.assertIn("archived_tasks", saved_plan)

    def test_completed_goal_direction_replans_and_can_create_new_task(self) -> None:
        scope = self.bridge.turn_scope.return_value
        old_anchor = {
            "turn_id": "turn-old-goal",
            "user_request": "请完成升级兼容性验证。",
            "final_result": "验证通过，全部完成。",
            "evidence": ["兼容性验证通过"],
        }
        ledger = server.TURN_CONTINUATION.plans.reconcile(
            scope,
            "session-one",
            {
                "task_relation": "new",
                "goal": "完成升级兼容性验证",
                "stage": "verification",
                "stage_status": "completed",
                "stage_quote": "验证通过",
                "items": [{
                    "key": "old-verification",
                    "title": "完成升级兼容性验证",
                    "stage": "verification",
                    "scope": "in_scope",
                    "source_quote": "请完成升级兼容性验证。",
                }],
            },
            old_anchor,
            "rev-old-goal",
            0,
            user_id="local",
        )
        old_task = active_task(ledger)
        old_item = old_task["items"][0]
        ledger = server.TURN_CONTINUATION.plans.update(
            scope,
            "session-one",
            expected_version=ledger["version"],
            task_id=old_task["id"],
            action="complete",
            item_id=old_item["id"],
            evidence="兼容性验证通过",
            user_id="local",
        )
        self.snapshot = {
            **self.snapshot,
            "revision": "rev-old-goal",
            "anchor": old_anchor,
            "latest_turn_id": old_anchor["turn_id"],
            "turns": [{
                "turn_id": old_anchor["turn_id"],
                "user_requests": [old_anchor["user_request"]],
            }],
        }
        direction = "接下来评估远程 dev 历史重写会改变什么，并给出回滚方案。"
        self.model.return_value = json.dumps({
            "status": "ready",
            "request_text": "评估远程 dev 历史重写影响并给出回滚方案。",
            "reason": "用户提供了新的独立目标。",
            "plan": {
                "task_relation": "new",
                "task_relation_quote": direction,
                "goal": "评估远程 dev 历史重写影响并给出回滚方案",
                "goal_basis": "explicit",
                "stage": "analysis",
                "stage_status": "in_progress",
                "stage_quote": direction,
                "items": [{
                    "key": "assess-rewrite",
                    "title": "评估远程 dev 历史重写影响",
                    "kind": "work",
                    "stage": "analysis",
                    "scope": "in_scope",
                    "completion_criteria": ["列出受影响对象和回滚步骤"],
                    "source_quote": direction,
                }],
            },
        }, ensure_ascii=False)

        status, result = self.analyze(direction=direction)

        self.assertEqual(status, 200, result)
        self.assertEqual(result["planning_mode"], "execute_existing", result)
        self.assertEqual(self.model.call_count, 1)
        self.assertIn(direction, self.model.call_args.args[0])
        self.assertIn('"planning_mode": "direction_review"', self.model.call_args.args[0])
        tasks = result["plan"]["tasks"]
        archived = next(task for task in tasks if task["id"] == old_task["id"])
        active = next(
            task for task in tasks
            if task["id"] == result["plan"]["active_task_id"]
        )
        self.assertEqual(archived["task_status"], "archived")
        self.assertEqual(active["goal"], "评估远程 dev 历史重写影响并给出回滚方案")
        self.assertEqual(active["items"][0]["source_quote"], direction)

    def test_plan_transition_failure_never_reserves_delivery(self) -> None:
        self.model_plan()
        _, analysis = self.analyze()
        with patch.object(server.TURN_CONTINUATION.plans, "transition",
                          side_effect=ValueError("not executable")):
            status, error = self.send(analysis["analysis_id"], analysis["request_text"])
        self.assertEqual(status, 409, error)
        self.bridge.send.assert_not_called()
        self.assertEqual(self.plan()["deliveries"], [])

    def test_delayed_result_check_uses_persisted_delivery_turn(self) -> None:
        self.model_plan()
        _, first = self.analyze()
        item_id = first["selected_item_id"]
        request_text = first["request_text"]
        status, receipt = self.send(first["analysis_id"], request_text)
        self.assertEqual(status, 200, receipt)
        self.snapshot.update(
            revision="rev-two", latest_turn_id="turn-two", status="ready",
            anchor={"turn_id": "turn-two", "user_request": request_text,
                    "final_result": "设计文档已写出数据结构和验收用例。", "evidence": []},
            history=[],
            turns=[*self.snapshot["turns"],
                   {"turn_id": "turn-two", "user_requests": [request_text]}],
        )
        self.plan()
        self.snapshot.update(
            revision="rev-three", latest_turn_id="turn-three", status="ready",
            anchor={"turn_id": "turn-three", "user_request": "继续处理其他工作",
                    "final_result": "其他工作已完成。", "evidence": []},
            history=[{"turn_id": "turn-two", "user_request": request_text,
                      "final_result": "设计文档已写出数据结构和验收用例。"}],
            turns=[*self.snapshot["turns"],
                   {"turn_id": "turn-three", "user_requests": ["继续处理其他工作"]}],
        )
        proposal = proposed_plan()
        proposal["items"] = []
        proposal["updates"] = [{
            "id": item_id, "status": "awaiting_acceptance",
            "evidence_quote": "设计文档已写出数据结构和验收用例。",
            "reason": "对应投递轮次已有结果证据",
        }]
        self.model_plan(proposal)
        status, checked = self.analyze()
        self.assertEqual(status, 200, checked)
        item = next(entry for entry in checked["plan"]["tasks"][0]["items"]
                    if entry["id"] == item_id)
        self.assertEqual(item["status"], "awaiting_acceptance")
        self.assertIn("设计文档已写出数据结构和验收用例。", self.model.call_args.args[0])

    def test_omission_after_long_history_keeps_unfinished_items(self) -> None:
        self.model_plan()
        _, first = self.analyze()
        ids = [item["id"] for item in first["plan"]["tasks"][0]["items"]]
        self.snapshot.update(revision="later", anchor={**self.snapshot["anchor"],
                             "turn_id": "later", "user_request": "继续", "final_result": "".join(["背景"] * 700)})
        proposal = proposed_plan()
        proposal["items"] = []
        self.model_plan(proposal)
        _, later = self.analyze()
        self.assertEqual([item["id"] for item in later["plan"]["tasks"][0]["items"]], ids)
        self.assertIn(ids[0], self.model.call_args.args[0])

    def test_missing_structured_result_never_discards_existing_plan(self) -> None:
        self.model_plan()
        self.analyze()
        self.model.return_value = json.dumps({"status": "completed", "request_text": ""})
        _, second = self.analyze()
        self.assertEqual(second["status"], "insufficient_context")
        self.assertEqual(len(second["plan"]["tasks"][0]["items"]), 2)

    def test_other_profile_cannot_send_or_read_delivery(self) -> None:
        self.model_plan()
        _, result = self.analyze()
        status, error = self.request("POST", "/api/send?user=another", {
            "source": "codex", "session_id": "session-one", "mode": "queue",
            "analysis_id": result["analysis_id"], "message": result["request_text"],
        })
        self.assertEqual(status, 409, error)
        _, receipt = self.send(result["analysis_id"], result["request_text"])
        self.assertEqual(self.request("GET", "/api/next-step/delivery?user=another&delivery_id="
                                     + receipt["delivery_id"])[0], 404)


if __name__ == "__main__":
    unittest.main()
