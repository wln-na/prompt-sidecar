"""Stage-gate integration tests for the orchestrator boundary."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from continuation_plan import PlanManager, active_task
from continuation_store import ContinuationStore
from orchestrator_scheduler import OrchestratorScheduler
from orchestrator_service import OrchestratorService
from orchestrator_store import OrchestratorStore
from stage_planning import canonical_context_digest
from verification_profile import build_verification_authorization


SCOPE = ("codex", "stage-gate")
ANCHOR = {
    "turn_id": "turn-analysis",
    "user_request": "完成分析，再开始设计。",
    "final_result": "分析已经完成，设计尚未开始。",
}


class FakeDispatcher:
    def __init__(self) -> None:
        self.sends: list[dict] = []
        self.observations: list[dict] = []

    def resources(self, run: dict, task: dict, item: dict) -> list[str]:
        return []

    def prepare(self, run: dict, task: dict, item: dict) -> dict:
        return {
            "source": "codex", "adapter": "codex",
            "session_id": "worker-stage", "model_id": "",
        }

    def send(self, run: dict, task: dict, item: dict, worker: dict, attempt: dict) -> dict:
        self.sends.append({"item_id": item["id"], "attempt": attempt})
        return {
            "status": "sent", "turn_id": "worker-turn",
            "request_text": "stage-gate-item",
            "sent_turn_id": "stage-gate-item",
        }

    def observe(self, run: dict, task: dict, item: dict, worker: dict, attempt: dict) -> dict:
        self.observations.append({"item_id": item["id"]})
        return {"status": "started", "turn_id": "worker-turn"}


class StageGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.continuation = ContinuationStore(
            Path(self.directory) / "continuation.sqlite3",
        )
        self.addCleanup(self.continuation.close)
        self.plans = PlanManager(self.continuation)
        self.store = OrchestratorStore(self.continuation)
        self.dispatcher = FakeDispatcher()

    def make_task(self, *, stage: str = "analysis") -> dict:
        ledger = self.plans.reconcile(
            SCOPE,
            "session-stage",
            {
                "task_relation": "same",
                "goal": ANCHOR["user_request"],
                "goal_basis": "explicit",
                "stage": stage,
                "items": [{
                    "key": "analysis", "title": "完成分析", "stage": stage,
                    "scope": "in_scope", "source_quote": ANCHOR["user_request"],
                    "completion_criteria": ["报告分析结果"],
                }],
            },
            ANCHOR,
            "rev-analysis",
            0,
        )
        task = active_task(ledger)
        item = task["items"][0]
        return active_task(self.plans.update(
            SCOPE, "session-stage", expected_version=ledger["version"],
            task_id=task["id"], action="complete", item_id=item["id"],
            evidence="分析证据已记录。",
        ))

    def make_run(self, task: dict) -> dict:
        run = self.store.create_run(
            run_id="run-stage",
            plan_id=task["id"],
            task_id=task["id"],
            scope=SCOPE,
            session_id="session-stage",
            max_workers=1,
            policy={
                "stage_planning": {
                    "enabled": True, "timeout_seconds": 10, "max_attempts": 1,
                },
            },
        )
        return self.store.update_run_status(run["run_id"], "created", "running")

    def scheduler(self) -> OrchestratorScheduler:
        return OrchestratorScheduler(
            self.store,
            self.plans,
            dispatcher=self.dispatcher,
            policy=lambda run, task, item: {
                "allowed": True,
                "requires_approval": False,
                "risk_level": "L0",
                "resources": [],
            },
        )

    def test_completed_stage_creates_gate_and_waits_for_approval(self) -> None:
        task = self.make_task()
        run = self.make_run(task)

        result = self.scheduler().tick(run_id=run["run_id"])

        self.assertEqual(self.dispatcher.sends, [])
        self.assertEqual(self.store.get_run(run["run_id"])["status"], "waiting_stage_plan")
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        self.assertEqual(current["stage_gate"]["status"], "planning")
        self.assertEqual(result.runs[0].status, "waiting_stage_plan")

    def test_stage_planner_draft_requires_explicit_approval(self) -> None:
        task = self.make_task()
        run = self.make_run(task)
        self.scheduler().tick(run_id=run["run_id"])
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        source_id = current["items"][0]["id"]

        def planner(_run: dict, _task: dict, gate: dict) -> dict:
            self.assertEqual(gate["status"], "planning")
            self.assertEqual(gate["evidence_refs"][0]["quote"], "分析证据已记录。")
            return {
                "task_relation": "same",
                "stage": "design",
                "snapshot_revision": canonical_context_digest(_task),
                "items": [{
                    "key": "design", "title": "完成设计", "stage": "design",
                    "scope": "in_scope", "source_item_id": source_id,
                    "source_turn_id": ANCHOR["turn_id"],
                    "source_quote": ANCHOR["user_request"],
                    "completion_criteria": ["给出设计方案"],
                    "verification_commands": [["python3", "-m", "unittest"]],
                    "risk_level": "L3",
                    "activation_condition": "manual",
                    "requires_approval": True,
                }],
            }

        service = OrchestratorService(
            self.store, self.plans, lambda _source: object(),
            worktree_root=Path(self.directory) / "worktrees",
            stage_planner=planner,
        )
        self.assertEqual(service.process_pending_stage_plans(), 1)
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        gate = current["stage_gate"]
        self.assertEqual(gate["status"], "awaiting_approval")
        self.assertEqual(self.store.get_run(run["run_id"])["status"], "waiting_stage_approval")
        self.assertEqual(len(current["items"]), 1)
        self.assertEqual(self.dispatcher.sends, [])

        approved = service.approve_stage_plan(
            run["run_id"], request_id=gate["request_id"],
            draft_digest=gate["draft_digest"], user_id="default",
        )
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        self.assertEqual(current["stage"], "design")
        self.assertEqual(len(current["items"]), 2)
        self.assertEqual(approved["run"]["status"], "running")
        self.assertEqual(current["plan_revision"], 2)
        self.assertEqual(current["plan_revisions"][-1]["planning_mode"], "stage_gate_approved")
        run_policy = self.store.get_run(run["run_id"])["policy"]
        self.assertIn(
            ["python3", "-m", "unittest"], run_policy["verification_allowlist"],
        )
        self.assertTrue(any(
            entry["request_id"] == gate["request_id"] and entry["status"] == "approved"
            for entry in current["stage_gate_history"]
        ))
        materialized = current["items"][-1]
        self.assertEqual(materialized["scope"], "in_scope")
        self.assertEqual(materialized["source_quote"], ANCHOR["user_request"])
        self.assertEqual(materialized["added_plan_revision"], 2)
        self.assertEqual(materialized["risk_level"], "L3")
        self.assertEqual(materialized["activation_condition"], "manual")
        self.assertTrue(materialized["requires_approval"])
        self.assertEqual(materialized["approval_status"], "pending")

    def test_stage_plan_reuses_existing_item_key_instead_of_duplicate(self) -> None:
        task = self.make_task()
        run = self.make_run(task)
        self.scheduler().tick(run_id=run["run_id"])
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        source_id = current["items"][0]["id"]

        def planner(_run: dict, _task: dict, _gate: dict) -> dict:
            evidence = {
                "stage": "design",
                "scope": "in_scope",
                "source_item_id": source_id,
                "source_turn_id": ANCHOR["turn_id"],
                "source_quote": "分析证据已记录。",
            }
            return {
                "task_relation": "same",
                "stage": "design",
                "snapshot_revision": canonical_context_digest(_task),
                "items": [
                    {
                        **evidence,
                        "key": "analysis",
                        "title": "复用已完成事项",
                        "completion_criteria": ["补充复用证据"],
                    },
                    {
                        **evidence,
                        "key": "design",
                        "title": "创建设计事项",
                        "completion_criteria": ["给出设计方案"],
                    },
                ],
            }

        service = OrchestratorService(
            self.store, self.plans, lambda _source: object(),
            worktree_root=Path(self.directory) / "worktrees",
            stage_planner=planner,
        )
        self.assertEqual(service.process_pending_stage_plans(), 1)
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        gate = current["stage_gate"]

        approved = service.approve_stage_plan(
            run["run_id"], request_id=gate["request_id"],
            draft_digest=gate["draft_digest"], user_id="default",
        )

        current = active_task(self.plans.get(SCOPE, "session-stage"))
        reused = next(item for item in current["items"] if item["key"] == "analysis")
        design = next(item for item in current["items"] if item["key"] == "design")
        self.assertEqual(approved["run"]["status"], "running")
        self.assertEqual(len(current["items"]), 2)
        self.assertEqual(reused["status"], "completed")
        self.assertIn("补充复用证据", reused["completion_criteria"])
        self.assertEqual(design["added_plan_revision"], 2)
        self.assertEqual(current["plan_revisions"][-1]["updated_item_ids"], [reused["id"]])

    def test_stage_plan_rebuilds_auto_read_only_authorization_for_safe_commands(self) -> None:
        task = self.make_task()
        run = self.make_run(task)
        initial = [["git", "status", "--short"]]
        self.store.update_run_policy(
            run["run_id"], patch={
                "auto_authorize_read_only": True,
                "verification_allowlist": initial,
                "verification_commands": initial,
                "verification_authorization": build_verification_authorization(initial),
            },
            allowed_statuses={"running"},
        )
        self.scheduler().tick(run_id=run["run_id"])
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        source_id = current["items"][0]["id"]

        def planner(_run: dict, _task: dict, _gate: dict) -> dict:
            return {
                "task_relation": "same", "stage": "design",
                "snapshot_revision": canonical_context_digest(_task),
                "items": [{
                    "key": "design", "title": "Inspect diff", "stage": "design",
                    "scope": "in_scope", "source_item_id": source_id,
                    "source_turn_id": ANCHOR["turn_id"],
                    "source_quote": "分析证据已记录。",
                    "verification_commands": [["git", "diff", "--check"]],
                }],
            }

        service = OrchestratorService(
            self.store, self.plans, lambda _source: object(),
            worktree_root=Path(self.directory) / "worktrees",
            stage_planner=planner,
        )
        self.assertEqual(service.process_pending_stage_plans(), 1)
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        gate = current["stage_gate"]

        service.approve_stage_plan(
            run["run_id"], request_id=gate["request_id"],
            draft_digest=gate["draft_digest"], user_id="default",
        )

        policy = self.store.get_run(run["run_id"])["policy"]
        self.assertEqual(policy["verification_allowlist"], [
            ["git", "status", "--short"], ["git", "diff", "--check"],
        ])
        self.assertEqual(
            policy["verification_authorization"]["command_digest"],
            build_verification_authorization(policy["verification_allowlist"])["command_digest"],
        )

    def test_scheduler_does_not_dispatch_future_or_suggested_items(self) -> None:
        ledger = self.plans.reconcile(
            SCOPE, "session-stage", {
                "task_relation": "same", "goal": "固定当前阶段",
                "goal_basis": "explicit", "stage": "analysis",
                "items": [
                    {
                        "key": "current", "title": "当前事项",
                        "stage": "analysis", "scope": "in_scope",
                        "source_quote": ANCHOR["user_request"],
                    },
                    {
                        "key": "future", "title": "未来事项",
                        "stage": "verification", "scope": "in_scope",
                        "source_quote": ANCHOR["user_request"],
                    },
                    {
                        "key": "suggested", "title": "建议事项",
                        "stage": "analysis", "scope": "suggested",
                        "source_quote": "未授权",
                    },
                ],
            }, ANCHOR, "rev-filter", 0,
        )
        task = active_task(ledger)
        run = self.make_run(task)

        self.scheduler().tick(run_id=run["run_id"])

        self.assertEqual([value["item_id"] for value in self.dispatcher.sends], [
            next(item["id"] for item in task["items"] if item["key"] == "current"),
        ])

    def test_verification_without_completed_evidence_waits_for_user(self) -> None:
        ledger = self.plans.reconcile(
            SCOPE, "session-stage", {
                "task_relation": "same", "goal": "验证目标",
                "goal_basis": "explicit", "stage": "verification",
                "items": [{
                    "key": "verify", "title": "验证", "stage": "verification",
                    "scope": "in_scope", "source_quote": ANCHOR["user_request"],
                }],
            }, ANCHOR, "rev-verification", 0,
        )
        task = active_task(ledger)
        item = task["items"][0]
        self.plans.update(
            SCOPE, "session-stage", expected_version=ledger["version"],
            task_id=task["id"], action="cancel", item_id=item["id"],
            reason="用户取消验证",
        )
        run = self.make_run(task)

        self.scheduler().tick(run_id=run["run_id"])

        self.assertEqual(self.store.get_run(run["run_id"])["status"], "waiting_user")

    def test_stage_plan_requires_item_turn_and_quote_evidence(self) -> None:
        task = self.make_task()
        run = self.make_run(task)
        self.scheduler().tick(run_id=run["run_id"])
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        source_id = current["items"][0]["id"]

        def planner(_run: dict, _task: dict, _gate: dict) -> dict:
            return {
                "task_relation": "same", "stage": "design",
                "snapshot_revision": canonical_context_digest(_task),
                "items": [{
                    "key": "design", "title": "只带事项 ID 的设计",
                    "stage": "design", "scope": "in_scope",
                    "source_item_id": source_id,
                }],
            }

        service = OrchestratorService(
            self.store, self.plans, lambda _source: object(),
            worktree_root=Path(self.directory) / "worktrees",
            stage_planner=planner,
        )
        self.assertEqual(service.process_pending_stage_plans(), 0)
        self.assertEqual(self.store.get_run(run["run_id"])["status"], "waiting_user")
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        self.assertEqual(current["stage_gate"]["status"], "failed")

    def test_stage_plan_same_batch_dependency_is_resolved(self) -> None:
        task = self.make_task()
        run = self.make_run(task)
        self.scheduler().tick(run_id=run["run_id"])
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        source_id = current["items"][0]["id"]

        def planner(_run: dict, _task: dict, _gate: dict) -> dict:
            return {
                "task_relation": "same", "stage": "design",
                "snapshot_revision": canonical_context_digest(_task),
                "items": [
                    {
                        "key": "design-a", "title": "先设计", "stage": "design",
                        "scope": "in_scope", "source_item_id": source_id,
                        "source_turn_id": ANCHOR["turn_id"],
                        "source_quote": "分析证据已记录。",
                    },
                    {
                        "key": "design-b", "title": "再实现", "stage": "design",
                        "scope": "in_scope", "source_item_id": source_id,
                        "source_turn_id": ANCHOR["turn_id"],
                        "source_quote": "分析证据已记录。",
                        "depends_on": ["design-a"],
                    },
                ],
            }

        service = OrchestratorService(
            self.store, self.plans, lambda _source: object(),
            worktree_root=Path(self.directory) / "worktrees",
            stage_planner=planner,
        )
        service.process_pending_stage_plans()
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        gate = current["stage_gate"]
        service.approve_stage_plan(
            run["run_id"], request_id=gate["request_id"],
            draft_digest=gate["draft_digest"], user_id="default",
        )
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        design_a = next(item for item in current["items"] if item["key"] == "design-a")
        design_b = next(item for item in current["items"] if item["key"] == "design-b")
        self.assertEqual(design_b["depends_on"], [design_a["id"]])

    def test_changed_context_rejects_stale_stage_plan(self) -> None:
        task = self.make_task()
        run = self.make_run(task)
        self.scheduler().tick(run_id=run["run_id"])
        current = active_task(self.plans.get(SCOPE, "session-stage"))
        source_id = current["items"][0]["id"]
        service = OrchestratorService(
            self.store, self.plans, lambda _source: object(),
            worktree_root=Path(self.directory) / "worktrees",
            stage_planner=lambda _run, task, _gate: {
                "task_relation": "same", "stage": "design",
                "snapshot_revision": canonical_context_digest(task),
                "items": [{
                    "key": "design", "title": "设计", "stage": "design",
                    "scope": "in_scope", "source_item_id": source_id,
                    "source_turn_id": ANCHOR["turn_id"],
                    "source_quote": "分析证据已记录。",
                }],
            },
        )
        service.process_pending_stage_plans()
        ledger = self.plans.get(SCOPE, "session-stage")
        current = active_task(ledger)
        self.plans.reconcile(
            SCOPE, "session-stage", {
                "task_relation": "same", "stage": "analysis",
                "items": [{"key": "analysis-extra", "title": "补充分析"}],
            }, ANCHOR, "rev-changed", ledger["version"],
        )
        gate = active_task(self.plans.get(SCOPE, "session-stage"))["stage_gate"]
        with self.assertRaises(ValueError):
            service.approve_stage_plan(
                run["run_id"], request_id=gate["request_id"],
                draft_digest=gate["draft_digest"], user_id="default",
            )

    def test_expired_planner_lease_fails_instead_of_reclaiming(self) -> None:
        task = self.make_task()
        run = self.make_run(task)
        self.scheduler().tick(run_id=run["run_id"])
        ledger = self.plans.get(SCOPE, "session-stage")
        current = active_task(ledger)
        gate = current["stage_gate"]
        self.plans.claim_stage_plan(
            SCOPE, "session-stage", expected_version=ledger["version"],
            task_id=current["id"], request_id=gate["request_id"],
            lease_id="lease-expired", lease_expires_at="2000-01-01T00:00:00+00:00",
            user_id="default",
        )
        with self.assertRaises(ValueError):
            self.plans.claim_stage_plan(
                SCOPE, "session-stage",
                expected_version=self.plans.get(SCOPE, "session-stage")["version"],
                task_id=current["id"], request_id=gate["request_id"],
                lease_id="lease-new", lease_expires_at="2099-01-01T00:00:00+00:00",
                user_id="default",
            )
        refreshed = active_task(self.plans.get(SCOPE, "session-stage"))
        self.assertEqual(refreshed["stage_gate"]["status"], "failed")

    def test_approved_gate_does_not_revive_verification_waiting_user(self) -> None:
        ledger = self.plans.reconcile(
            SCOPE, "session-stage", {
                "task_relation": "same", "goal": "验证目标",
                "goal_basis": "explicit", "stage": "verification",
                "stage_quote": "Verification passed.",
                "items": [{
                    "key": "verify", "title": "验证", "stage": "verification",
                    "scope": "in_scope", "source_quote": "Verification passed.",
                }],
            }, ANCHOR, "rev-verification-wait", 0,
        )
        task = active_task(ledger)
        item = task["items"][0]
        ledger = self.plans.update(
            SCOPE, "session-stage", expected_version=ledger["version"],
            task_id=task["id"], action="cancel", item_id=item["id"],
            reason="取消全部验证",
        )
        task = active_task(ledger)
        task["stage_gate"] = {"status": "approved", "to_stage": "verification"}
        self.plans.store.save(
            SCOPE, "session-stage", ledger, ledger["version"],
        )
        run = self.store.create_run(
            run_id="run-verification-wait", plan_id=task["id"], task_id=task["id"],
            scope=SCOPE, session_id="session-stage", status="waiting_user",
        )
        service = OrchestratorService(
            self.store, self.plans, lambda _source: object(),
            worktree_root=Path(self.directory) / "worktrees",
            stage_planner=lambda _run, _task, _gate: {},
        )
        service.process_pending_stage_plans()
        self.assertEqual(
            self.store.get_run(run["run_id"])["status"], "waiting_user",
        )

    def test_retry_rejects_a_future_or_suggested_item(self) -> None:
        ledger = self.plans.reconcile(
            SCOPE, "session-stage", {
                "task_relation": "same", "goal": "固定阶段重试边界",
                "goal_basis": "explicit", "stage": "analysis",
                "items": [
                    {
                        "key": "current", "title": "当前分析", "stage": "analysis",
                        "scope": "in_scope", "source_quote": ANCHOR["user_request"],
                    },
                    {
                        "key": "future", "title": "未来验证", "stage": "verification",
                        "scope": "suggested", "source_quote": "未授权",
                    },
                ],
            }, ANCHOR, "rev-retry-boundary", 0,
        )
        task = active_task(ledger)
        future = next(item for item in task["items"] if item["key"] == "future")
        run = self.store.create_run(
            run_id="run-retry-boundary", plan_id=task["id"], task_id=task["id"],
            scope=SCOPE, session_id="session-stage", status="running",
        )
        attempt = self.store.claim_dispatch(
            run_id=run["run_id"], item_id=future["id"],
            idempotency_key="retry-boundary",
        )
        self.store.observe_dispatch(attempt["attempt_id"], "exception", reason="old")
        with self.assertRaisesRegex(ValueError, "不在当前自动调度阶段"):
            self.scheduler().retry(
                run["run_id"], future["id"], reason="不应允许跨阶段重试",
            )


if __name__ == "__main__":
    unittest.main()
