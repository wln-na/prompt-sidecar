"""HTTP coverage for the shared turn review and delivery flow."""
from __future__ import annotations

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, patch

import test_standalone_api as standalone
from test_dsh_turns import compress, finish, start
import server


ANCHOR = {
    "turn_id": "turn-one",
    "user_request": "修改安装逻辑",
    "final_result": "安装逻辑已改，升级路径还没验证。",
    "evidence": ["安装测试通过"],
}
HISTORY = [{"user_request": "旧任务：改颜色", "final_result": "已经完成"}]
TEXT = (
    "请验证从上一稳定版本升级后，已有配置是否保留。"
    "记录升级前后的配置差异和验证结果。如果发现配置丢失，先给出复现步骤和证据。"
)


class TurnContinuationApiTests(unittest.TestCase):
    setUpClass = classmethod(standalone.StandaloneApiTests.setUpClass.__func__)
    tearDownClass = classmethod(standalone.StandaloneApiTests.tearDownClass.__func__)
    request = standalone.StandaloneApiTests.request

    def setUp(self) -> None:
        standalone.StandaloneApiTests.setUp(self)
        self.enterContext(patch.object(server, "TURN_CONTINUATION", server.TurnContinuation()))
        self.bridge.source = "codex"
        self.bridge.turn_scope.return_value = ("codex", "/fixture/codex-home")
        self.bridge.capabilities.return_value["turn_continuation"] = {"analysis": True}
        self.snapshot = {
            "status": "ready", "revision": "rev-one", "anchor": ANCHOR,
            "history": HISTORY, "latest_turn_id": "turn-one",
            "turns": [{"turn_id": "turn-one", "user_requests": ["修改安装逻辑"]}],
        }
        self.bridge.read_turns.side_effect = lambda _: self.snapshot
        self.model = self.enterContext(patch("server.call_model"))
        self.model.return_value = json.dumps({
            "status": "ready", "request_text": TEXT, "reason": "仍需验证升级。",
        })

    def analyze(self, **extra):
        return self.request("POST", "/api/next-step", {
            "source": "codex", "session_id": "session-one", **extra,
        })

    def send(self, analysis_id, text=TEXT, **extra):
        return self.request("POST", "/api/send", {
            "source": "codex", "session_id": "session-one", "mode": "queue",
            "analysis_id": analysis_id, "message": text, **extra,
        })

    def test_anchor_draft_and_exact_edited_queue_delivery(self):
        status, data = self.analyze(context="Untrusted cached context")
        self.assertEqual(status, 200)
        self.assertEqual(data["status"], "ready")
        self.assertEqual(data["anchor_turn_id"], "turn-one")
        self.assertEqual(data["request_text"], TEXT)
        self.assertEqual(data["basis"], {
            "user_request": ANCHOR["user_request"], "final_result": ANCHOR["final_result"],
            "evidence": ANCHOR["evidence"], "reason": "仍需验证升级。",
        })
        prompt = self.model.call_args.args[0]
        self.assertIn("ask for reproduction steps and evidence if a defect is found", prompt)
        self.assertIn(ANCHOR["final_result"], prompt)
        self.assertIn(HISTORY[0]["user_request"], prompt)
        self.assertNotIn("Untrusted cached context", prompt)
        self.assertLess(prompt.index(ANCHOR["final_result"]), prompt.index(HISTORY[0]["user_request"]))
        self.bridge.send.assert_not_called()
        approval = f"  {TEXT}\n\n  "
        status, sent = self.send(data["analysis_id"], approval)
        self.assertEqual(status, 200)
        self.assertEqual(sent["delivery_status"], "queued")
        self.assertEqual(self.bridge.send.call_args.args[0]["message"], approval)
        self.assertEqual(self.bridge.send.call_args.args[0]["session_id"], "session-one")
        self.assertEqual(self.bridge.send.call_args.args[0]["mode"], "queue")
        route = f"/api/next-step/delivery?delivery_id={sent['delivery_id']}"
        self.assertEqual(self.request("GET", route)[1]["delivery_status"], "queued")
        self.snapshot = {
            **self.snapshot, "status": "in_progress", "revision": "rev-two",
            "latest_turn_id": "turn-two", "turns": [*self.snapshot["turns"],
                {"turn_id": "turn-two", "user_requests": ["Unrelated new input"]}],
        }
        self.assertEqual(self.request("GET", route)[1]["delivery_status"], "queued")
        self.snapshot["turns"][-1]["user_requests"] = [approval]
        self.assertEqual(self.request("GET", route)[1]["delivery_status"], "started")
        self.bridge.send.assert_called_once()

    def test_running_and_insufficient_context_do_not_call_model(self):
        for state in ("in_progress", "insufficient_context"):
            with self.subTest(state=state):
                self.snapshot = {**self.snapshot, "status": state}
                status, data = self.analyze()
                self.assertEqual((status, data["status"], data["request_text"]), (200, state, ""))
        self.model.assert_not_called()

    def test_completed_and_decision_require_new_review(self):
        self.model.return_value = json.dumps({"status": "completed", "request_text": "No"})
        _, completed = self.analyze()
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["request_text"], "")
        self.model.return_value = json.dumps({
            "status": "needs_user_decision", "request_text": "ask only",
            "questions": ["要验证哪个版本？"], "reason": "会改变范围",
        })
        _, undecided = self.analyze()
        self.assertEqual(undecided["request_text"], "")
        self.assertEqual(undecided["questions"], ["要验证哪个版本？"])
        self.assertEqual(self.send(undecided["analysis_id"])[0], 409)
        self.bridge.send.assert_not_called()
        self.model.return_value = json.dumps({"status": "ready", "request_text": TEXT})
        _, revised = self.analyze(analysis_id=undecided["analysis_id"], answer="只验证 1.2")
        self.assertIn("只验证 1.2", self.model.call_args.args[0])
        self.assertEqual(revised["anchor_turn_id"], "turn-one")
        self.assertNotEqual(revised["analysis_id"], undecided["analysis_id"])
        self.assertEqual(revised["request_text"], TEXT)
        self.bridge.send.assert_not_called()

    def test_analysis_uses_current_user_mode_and_output_rules(self) -> None:
        self.enterContext(patch.object(
            server, "PROMPT_PROFILE_ROOT", self.config_path.parent / "profiles",
        ))
        config_route = "/api/prompt-config?user=continuation-test"
        _, settings = self.request("GET", config_route)
        settings = settings["effective"]
        settings["modes"].update(quick="本用户的快速模式", agent="本用户的执行模式")
        settings["styles"].update(standard="用短句报告实测证据", detailed="逐项列出日志证据")
        settings["defaults"].update(style="standard", output_structure=["实测证据", "结论"])
        self.assertEqual(self.request("POST", config_route, settings)[0], 200)
        analysis_route = "/api/next-step?user=continuation-test"
        target = {"source": "codex", "session_id": "session-one"}
        self.model.return_value = json.dumps({
            "status": "needs_user_decision", "questions": ["请选择验证范围"],
        })
        status, initial = self.request("POST", analysis_route, {**target, "mode": "quick"})
        self.assertEqual((status, initial["status"]), (200, "needs_user_decision"))
        prompt = self.model.call_args.args[0]
        self.assertIn("本用户的快速模式", prompt)
        self.assertNotIn("本用户的执行模式", prompt)
        self.assertNotIn(server.AGENT_EXECUTION_PROTOCOL, prompt)
        self.assertIn("style: standard", prompt)
        self.assertIn("structure: 实测证据 > 结论", prompt)
        self.assertIn("用短句报告实测证据", prompt)
        self.assertIn("request_text", prompt)
        self.assertIn("输出要求", prompt)

        self.model.return_value = json.dumps({"status": "ready", "request_text": TEXT})
        status, revised = self.request("POST", analysis_route, {
            **target, "mode": "agent", "analysis_id": initial["analysis_id"],
            "answer": "只验证 1.2",
            "output_style": "detailed", "output_structure": "风险、证据 | 结论",
        })
        self.assertEqual((status, revised["request_text"]), (200, TEXT))
        prompt = self.model.call_args.args[0]
        self.assertIn("本用户的执行模式", prompt)
        self.assertIn(server.AGENT_EXECUTION_PROTOCOL, prompt)
        self.assertIn("只验证 1.2", prompt)
        self.assertNotIn("本用户的快速模式", prompt)
        self.assertIn("style: detailed", prompt)
        self.assertIn("structure: 风险 > 证据 > 结论", prompt)
        self.assertIn("逐项列出日志证据", prompt)
        self.assertNotIn("用短句报告实测证据", prompt)

    def test_analysis_uses_selected_model_on_initial_and_revised_request(self) -> None:
        self.model.return_value = json.dumps({
            "status": "needs_user_decision", "questions": ["请选择验证范围"],
        })
        status, initial = self.analyze(polish_provider="custom", polish_model="fast")
        self.assertEqual((status, initial["status"]), (200, "needs_user_decision"))
        self.assertEqual(self.model.call_args.kwargs, {"provider_name": "custom", "model_id": "fast"})
        self.assertEqual((initial["polish_provider"], initial["polish_model"]), ("custom", "fast"))

        self.model.return_value = json.dumps({"status": "ready", "request_text": TEXT})
        status, revised = self.analyze(
            analysis_id=initial["analysis_id"], answer="只验证本机",
            polish_provider="secondary", polish_model="deep",
        )
        self.assertEqual((status, revised["request_text"]), (200, TEXT))
        self.assertEqual(self.model.call_args.kwargs, {
            "provider_name": "secondary", "model_id": "deep",
        })
        self.assertEqual((revised["polish_provider"], revised["polish_model"]), ("secondary", "deep"))
        self.bridge.send.assert_not_called()

    def test_default_model_and_non_generation_statuses(self) -> None:
        status, data = self.analyze()
        self.assertEqual((status, data["status"]), (200, "ready"))
        self.assertEqual(self.model.call_args.kwargs, {})
        self.model.reset_mock()
        self.snapshot = {**self.snapshot, "status": "in_progress"}
        status, data = self.analyze(polish_provider="custom", polish_model="fast")
        self.assertEqual((status, data["status"]), (200, "in_progress"))
        self.assertNotIn("polish_model", data)
        self.model.assert_not_called()

    def test_selected_model_failures_are_reported_without_retrying_with_default(self) -> None:
        for error, expected in [(ValueError("未知的模型 Provider"), 400),
                                (RuntimeError("模型不可用"), 502)]:
            with self.subTest(error=error):
                self.model.reset_mock(side_effect=True)
                self.model.side_effect = error
                status, data = self.analyze(polish_provider="custom", polish_model="broken")
                self.assertEqual(status, expected)
                self.assertEqual(data["error_code"], "polish_model_failed")
                self.model.assert_called_once()
                self.assertEqual(self.model.call_args.kwargs, {
                    "provider_name": "custom", "model_id": "broken",
                })

    def test_rejects_partial_model_override(self) -> None:
        self.assertEqual(self.analyze(polish_model="fast")[0], 400)
        self.model.assert_not_called()

    def test_analysis_rejects_unsupported_mode_before_calling_model(self) -> None:
        self.assertEqual(self.analyze(mode="unknown")[0], 400)
        self.model.assert_not_called()

    def test_analysis_rejects_unsupported_output_style_before_calling_model(self) -> None:
        status, data = self.analyze(output_style="unknown")
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "Unsupported output_style")
        self.model.assert_not_called()

    def test_stale_or_unbound_actions_cannot_queue(self):
        _, data = self.analyze()
        token = data["analysis_id"]
        self.assertEqual(self.send(token, session_id="other-session")[0], 409)
        self.snapshot = {**self.snapshot, "revision": "rev-two", "status": "in_progress"}
        status, result = self.send(token)
        self.assertEqual((status, result["error_code"]), (409, "next_step_stale"))
        self.bridge.send.assert_not_called()

    def test_concurrent_and_sequential_retries_do_not_queue_again(self):
        _, data = self.analyze()
        _, another = self.analyze()
        entered, release = Event(), Event()

        def queue(_):
            entered.set()
            if not release.wait(3):
                raise RuntimeError("test delivery timed out")
            return {"accepted": True, "queue_id": "receipt"}

        self.bridge.send.side_effect = queue
        with ThreadPoolExecutor() as pool:
            first = pool.submit(self.send, data["analysis_id"])
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(self.send(data["analysis_id"])[0], 409)
                self.assertEqual(self.send(another["analysis_id"])[0], 409)
            finally:
                release.set()
            status, queued = first.result()
        self.assertEqual(status, 200)
        _, retry = self.send(data["analysis_id"])
        self.assertEqual(retry["delivery_id"], queued["delivery_id"])
        self.assertEqual(self.send(data["analysis_id"], "Updated text")[0], 409)
        self.assertEqual(self.send(another["analysis_id"])[0], 409)
        self.bridge.send.assert_called_once()

    def test_read_only_bridge_cannot_queue(self):
        _, data = self.analyze()
        self.bridge.config = {"read_only": True}
        self.assertEqual(self.send(data["analysis_id"])[0], 409)
        self.bridge.send.assert_not_called()

    def test_dsh_v4_record_uses_shared_analysis_and_existing_send_transport(self) -> None:
        sessions = self.config_path.parent / "sessions"
        session_dir = sessions / "workspace" / "session-one"
        session_dir.mkdir(parents=True)
        records = [
            {"type": "session", "version": 4, "id": "session-one"},
            *start(1, "旧任务：改颜色"), *finish(1, "已经完成"),
            *start(2, "修改安装逻辑"), *finish(2, ANCHOR["final_result"]),
        ]
        log = session_dir / "session.v4.jsonl.zstd"
        log.write_bytes(compress(b"".join(json.dumps(item).encode() + b"\n" for item in records)))
        dsh = server.DshBridge({"sessions_dir": str(sessions), "read_only": False})
        self.resolve.side_effect = lambda source: dsh if source == "dsh" else self.bridge
        status, draft = self.analyze(
            source="dsh", output_style="detailed", output_structure=["步骤", "证据"],
        )
        prompt = self.model.call_args.args[0]
        self.assertIn("style: detailed", prompt)
        self.assertIn("structure: 步骤 > 证据", prompt)
        self.assertEqual((status, draft["status"], draft["source"]), (200, "ready", "dsh"))
        self.assertEqual(draft["anchor_turn_id"], "2")
        self.assertEqual(draft["basis"]["final_result"], ANCHOR["final_result"])
        self.assertEqual(draft["request_text"], TEXT)
        edited = f"  {TEXT}\n\n"
        receipt = {"accepted": True, "queue_id": "dsh-fixture"}
        with patch.object(server, "send_dsh_prompt", return_value=receipt) as transport:
            status, sent = self.send(draft["analysis_id"], edited, source="dsh")
            self.assertEqual((status, sent.get("delivery_status")), (200, "queued"), sent)
            self.assertEqual(transport.call_args.args, ("session-one", edited))
            self.assertEqual(transport.call_args.kwargs["mode"], "queue")
            self.assertEqual(self.send(draft["analysis_id"], edited, source="dsh")[1], sent)
            transport.assert_called_once()
        self.assertEqual(self.send(draft["analysis_id"])[1]["error_code"], "next_step_stale")

    def test_bridge_source_and_store_isolate_drafts_and_delivery_ids(self) -> None:
        other = Mock()
        other.source = "codex-secondary"
        other.config = {}
        other.capabilities.return_value = self.bridge.capabilities.return_value
        other.turn_scope.return_value = ("codex-secondary", "/fixture/codex-home")
        other.read_turns.return_value = self.snapshot
        self.resolve.side_effect = lambda source: self.bridge if source == "codex" else other
        _, draft = self.analyze()
        self.assertEqual(self.send(draft["analysis_id"], source=other.source)[0], 409)
        other.send.assert_not_called()
        status, receipt = self.send(draft["analysis_id"])
        self.assertEqual(status, 200)
        route = f"/api/next-step/delivery?delivery_id={receipt['delivery_id']}"
        self.assertEqual(self.request("GET", f"{route}&source={other.source}")[0], 404)
        self.bridge.turn_scope.return_value = ("codex", "/fixture/different-home")
        self.assertEqual(self.request("GET", route)[0], 404)

    def test_body_above_the_exact_observation_limit_cannot_queue(self) -> None:
        _, draft = self.analyze()
        for text in ("x" * 32_769, "配" * 16_001):
            with self.subTest(characters=len(text)):
                self.assertEqual(self.send(draft["analysis_id"], text)[0], 400)
        self.bridge.send.assert_not_called()

    def test_unconfirmed_delivery_is_not_retried(self):
        _, data = self.analyze()
        self.bridge.send.side_effect = RuntimeError("timeout")
        status, result = self.send(data["analysis_id"])
        self.assertEqual((status, result["delivery_status"]), (200, "unknown"))
        self.assertEqual(self.send(data["analysis_id"])[1]["delivery_id"], result["delivery_id"])
        self.bridge.send.assert_called_once()
