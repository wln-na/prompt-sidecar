from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import server
from prompt_profiles import prompt_profile_path


class PolishApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.PromptSidecarHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.httpd.server_port}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(2)

    def post(self, body: dict, headers: dict | None = None) -> dict:
        request = Request(
            f"{self.base_url}/api/polish",
            data=json.dumps(body).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        try:
            with urlopen(request) as response:
                return {"status": response.status, **json.load(response)}
        except HTTPError as exc:
            return {"status": exc.code, **json.load(exc)}

    def request_json(
        self,
        path: str,
        *,
        method: str = "GET",
        body: dict | None = None,
        headers: dict | None = None,
    ) -> dict:
        data = None
        request_headers = dict(headers or {})
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        request = Request(
            f"{self.base_url}{path}",
            data=data,
            method=method,
            headers=request_headers,
        )
        try:
            with urlopen(request) as response:
                return {"status": response.status, **json.load(response)}
        except HTTPError as exc:
            return {"status": exc.code, **json.load(exc)}

    def test_prompt_config_endpoint_persists_overrides_without_restart(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            config_path.write_text("{}", encoding="utf-8")
            profile_root = Path(temp_dir) / "profiles"
            with patch.object(server, "CONFIG_PATH", config_path), \
                    patch.object(server, "PROMPT_PROFILE_ROOT", profile_root):
                with urlopen(Request(f"{self.base_url}/api/prompt-config")) as response:
                    initial = json.load(response)
                changed = {
                    **initial["effective"],
                    "modes": {
                        **initial["effective"]["modes"],
                        "quick": "接口保存后的模式规则",
                    },
                }
                request = Request(
                    f"{self.base_url}/api/prompt-config",
                    data=json.dumps(changed, ensure_ascii=False).encode("utf-8"),
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(request) as response:
                    saved = json.load(response)

            self.assertEqual(saved["effective"]["modes"]["quick"], "接口保存后的模式规则")
            stored = json.loads(config_path.read_text(encoding="utf-8"))
            self.assertEqual(stored, {})
            profile_path = prompt_profile_path(
                profile_root, server.DEFAULT_PROMPT_USER
            )
            profile = json.loads(profile_path.read_text(encoding="utf-8"))
            self.assertEqual(
                profile["overrides"]["modes"],
                {"quick": "接口保存后的模式规则"},
            )

    def test_prompt_config_api_isolates_users_and_round_trips_json(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            config_path.write_text("{}", encoding="utf-8")
            profile_root = Path(temp_dir) / "profiles"
            with (
                patch.object(server, "CONFIG_PATH", config_path),
                patch.object(server, "PROMPT_PROFILE_ROOT", profile_root),
            ):
                alice = self.request_json(
                    "/api/prompt-config?user=alice",
                    headers={"X-Prompt-Sidecar-User": "alice"},
                )
                changed = {
                    **alice["effective"],
                    "modes": {
                        **alice["effective"]["modes"],
                        "review": "Alice 审查提示词",
                    },
                }
                saved = self.request_json(
                    "/api/prompt-config?user=alice",
                    method="POST",
                    body=changed,
                    headers={"X-Prompt-Sidecar-User": "alice"},
                )
                bob = self.request_json(
                    "/api/prompt-config?user=bob",
                    headers={"X-Prompt-Sidecar-User": "bob"},
                )
                exported = self.request_json(
                    "/api/prompt-config/export?user=alice",
                    headers={"X-Prompt-Sidecar-User": "alice"},
                )
                imported = self.request_json(
                    "/api/prompt-config/import?user=bob",
                    method="POST",
                    body=exported["document"],
                    headers={"X-Prompt-Sidecar-User": "bob"},
                )

            self.assertEqual(saved["user_id"], "alice")
            self.assertEqual(saved["effective"]["modes"]["review"], "Alice 审查提示词")
            self.assertEqual(bob["user_id"], "bob")
            self.assertNotEqual(bob["effective"]["modes"]["review"], "Alice 审查提示词")
            self.assertEqual(exported["document"]["schema_version"], 1)
            self.assertEqual(imported["user_id"], "bob")
            self.assertEqual(imported["effective"]["modes"]["review"], "Alice 审查提示词")

    def test_prompt_config_api_rejects_invalid_user_identity(self) -> None:
        result = self.request_json("/api/prompt-config?user=../private")
        self.assertEqual(result["status"], 400)
        self.assertEqual(result["error_code"], "invalid_prompt_user")

    def test_prompt_preview_uses_candidate_values_without_saving(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            config_path.write_text("{}", encoding="utf-8")
            with patch.object(server, "CONFIG_PATH", config_path):
                request = Request(
                    f"{self.base_url}/api/prompt-preview",
                    data=json.dumps({"modes": {"quick": "尚未保存的模式"}}).encode("utf-8"),
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(request) as response:
                    preview = json.load(response)
            self.assertIn("尚未保存的模式", preview["preview"])
            self.assertEqual(json.loads(config_path.read_text(encoding="utf-8")), {})

    def test_prompt_config_read_failure_returns_json_error(self) -> None:
        with patch.object(
            server, "prompt_config_payload", side_effect=RuntimeError("配置损坏")
        ):
            with self.assertRaises(HTTPError) as caught:
                urlopen(Request(f"{self.base_url}/api/prompt-config"))
        self.assertEqual(caught.exception.code, 500)
        body = json.load(caught.exception)
        self.assertFalse(body["ok"])
        self.assertIn("配置损坏", body["error"])

    def test_standalone_explicit_context_is_headless_and_correlated(self) -> None:
        with patch("server.call_model", return_value="polished") as call_model:
            with patch("server.resolve_bridge", side_effect=AssertionError("bridge lookup")):
                result = self.post(
                    {
                        "draft": "原始提示词",
                        "supplied_context": "supplied context",
                        "source": "codex",
                        "session_id": "session-one",
                        "request_id": "request-123",
                        "correlation_id": "correlation-456",
                    }
                )

        self.assertEqual(result["status"], 200)
        self.assertEqual(result["request_id"], "request-123")
        self.assertEqual(result["correlation_id"], "correlation-456")
        self.assertEqual(result["mode"], "quick")
        self.assertTrue(result["context_used"])
        self.assertEqual(result["context_chars"], len("supplied context"))
        self.assertTrue(result["used_context"])
        self.assertEqual(result["polished"], "polished")
        self.assertIn("supplied context", call_model.call_args.args[0])

    def test_agent_mode_sends_generic_execution_contract_to_polisher(self) -> None:
        with patch("server.call_model", return_value="agent task prompt") as call_model:
            result = self.post(
                {
                    "draft": "完成当前事项",
                    "mode": "agent",
                    "supplied_context": "当前项目上下文",
                }
            )

        self.assertEqual(result["status"], 200)
        self.assertEqual(result["polished"], "agent task prompt")
        prompt = call_model.call_args.args[0]
        for phrase in (
            "Agent 执行协议", "当前执行 Agent", "子 Agent", "完成条件",
            "先审后开工", "非卡点自动推进", "核心功能 100% 达成",
            "同一阻塞最多进行 5 次有效自主尝试",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, prompt)
        self.assertNotIn("Codex", prompt)
        self.assertNotIn("Planner", prompt)
        self.assertNotIn("Agent Team", prompt)
        self.assertNotIn("Subagent", prompt)

    def test_standalone_without_context_can_return_stable_ids_from_headers(self) -> None:
        with patch("server.call_model", return_value="polished"):
            with patch("server.build_context_packet", return_value={"context": ""}):
                result = self.post(
                    {"draft": "原始提示词", "use_context": True},
                    {"X-Request-ID": "header-request", "X-Correlation-ID": "header-correlation"},
                )

        self.assertEqual(result["status"], 200)
        self.assertEqual(result["request_id"], "header-request")
        self.assertEqual(result["correlation_id"], "header-correlation")
        self.assertEqual(result["mode"], "quick")
        self.assertFalse(result["context_used"])
        self.assertEqual(result["context_chars"], 0)

    def test_use_context_false_does_not_count_supplied_context(self) -> None:
        with patch("server.call_model", return_value="polished") as call_model:
            result = self.post(
                {
                    "draft": "原始提示词",
                    "context": "ignored context",
                    "use_context": False,
                    "request_id": "request-no-context",
                }
            )

        self.assertEqual(result["status"], 200)
        self.assertFalse(result["context_used"])
        self.assertEqual(result["context_chars"], 0)
        self.assertEqual(result["request_id"], "request-no-context")
        self.assertEqual(result["correlation_id"], "request-no-context")
        self.assertNotIn("ignored context", call_model.call_args.args[0])

    def test_polish_returns_structured_draft_analysis(self) -> None:
        draft_analysis = {
            "input_type": "bug_report",
            "task_goal": {
                "items": [{"text": "修复登录接口", "source": "draft", "evidence": "登录报错"}],
            },
            "context": {
                "items": [{"text": "沿用 auth 模块", "source": "draft"}],
            },
            "constraints": {
                "items": [{"text": "不要修改数据库", "source": "draft"}],
            },
            "expected_output": {
                "items": [{"text": "给出修改后的 diff", "source": "inferred"}],
            },
            "acceptance_criteria": {"items": []},
            "open_questions": ["旧版客户端是否需要兼容？"],
            "assumptions": [],
        }
        with patch("server.call_model", return_value=json.dumps({
            "polished": "修复登录接口，不要修改数据库。",
            "draft_analysis": draft_analysis,
        })) as call_model:
            result = self.post({"draft": "登录报错，沿用 auth 模块修一下"})

        self.assertEqual(result["status"], 200)
        self.assertEqual(result["polished"], "修复登录接口，不要修改数据库。")
        analysis = result["draft_analysis"]
        self.assertEqual(analysis["status"], "ready")
        self.assertEqual(analysis["input_type"], "bug_report")
        self.assertEqual(analysis["analysis_mode"], "structured_extraction")
        self.assertEqual(analysis["task_goal"]["status"], "explicit")
        self.assertEqual(analysis["expected_output"]["status"], "inferred")
        self.assertEqual(analysis["acceptance_criteria"]["status"], "missing")
        self.assertEqual(analysis["missing_fields"], ["acceptance_criteria"])
        prompt = call_model.call_args.args[0]
        self.assertIn("DRAFT_ANALYSIS_CONTRACT_V1", prompt)
        for field in (
            "task_goal", "context", "constraints", "expected_output", "acceptance_criteria",
        ):
            self.assertIn(field, prompt)

    def test_structured_fallback_keeps_analysis_after_first_response_is_invalid(self) -> None:
        skills = server.SkillMatching({
            "status": "ready",
            "scope": "cwd",
            "items": [{
                "name": "verify-change",
                "description": "Verify a change.",
                "scope": "project",
                "enabled": True,
            }],
        })
        responses = iter([
            "not json",
            json.dumps({
                "polished": "Retry polished prompt",
                "draft_analysis": {
                    "input_type": "general",
                    "task_goal": {
                        "items": [{
                            "text": "整理提示词",
                            "source": "draft",
                            "evidence": "整理提示词",
                        }],
                    },
                },
            }),
        ])

        polished, analysis, _, _ = server.generate_polished_prompt(
            "base prompt", None, lambda _: next(responses), skills,
        )

        self.assertEqual(polished, "Retry polished prompt")
        self.assertEqual(analysis["status"], "ready")
        self.assertEqual(analysis["task_goal"]["status"], "explicit")

    def test_plain_polish_response_keeps_legacy_text_and_marks_analysis_unavailable(self) -> None:
        with patch("server.call_model", return_value="legacy polished prompt"):
            result = self.post({"draft": "整理这段提示词"})

        self.assertEqual(result["status"], 200)
        self.assertEqual(result["polished"], "legacy polished prompt")
        self.assertEqual(result["draft_analysis"]["status"], "unavailable")
        self.assertEqual(result["draft_analysis"]["missing_fields"], [
            "task_goal", "context", "constraints", "expected_output", "acceptance_criteria",
        ])

    def test_invalid_polish_request_preserves_correlation_fields(self) -> None:
        result = self.post(
            {
                "request_id": "invalid-request",
                "correlation_id": "invalid-correlation",
            }
        )

        self.assertEqual(result["status"], 400)
        self.assertEqual(result["request_id"], "invalid-request")
        self.assertEqual(result["correlation_id"], "invalid-correlation")
        self.assertEqual(
            set(result), {"status", "ok", "error", "request_id", "correlation_id"},
        )



if __name__ == "__main__":
    unittest.main()
