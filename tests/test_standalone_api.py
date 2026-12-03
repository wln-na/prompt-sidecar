"""Standalone HTTP contracts using fake bridges and an isolated config file."""

from __future__ import annotations

import http.client
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import server


class StandaloneApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.PromptSidecarHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(2)

    def setUp(self) -> None:
        self.bridge = Mock()
        self.bridge.config = {}
        self.packet = {
            "available": True,
            "source": "codex",
            "session_id": "session-one",
            "session_title": "Fixture task",
            "cwd": "/fixture",
            "context": "USER: complete the task\nASSISTANT: tests remain",
            "messages": [{"role": "user", "text": "complete the task"}],
        }
        self.bridge.build_context_packet.return_value = self.packet
        self.bridge.capabilities.return_value = {
            "send": True,
            "send_modes": ["queue", "steer"],
            "model_selection": server.fixed_model_selection("fixture-model", "Fixture"),
            "session_creation": {"supported": True, "model_discovery": True},
        }
        self.bridge.list_models.return_value = {
            "models": [{"id": "fixture-model", "label": "Fixture"}],
            "default_model_id": "fixture-model",
        }
        self.bridge.create_session.return_value = {
            "session_id": "new-session",
            "session_title": "New session",
            "cwd": "/fixture",
            "model_id": "fixture-model",
            "model_source": "thread/start",
            "model_timestamp": "",
        }
        self.bridge.send.return_value = {"accepted": True, "queue_id": "fixture-receipt"}
        self.resolve = self.enterContext(patch.object(
            server, "resolve_bridge", return_value=self.bridge,
        ))
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.config_path = Path(temporary.name) / "sidecar.config.json"
        self.config_path.write_text("{}", encoding="utf-8")
        self.enterContext(patch.object(server, "CONFIG_PATH", self.config_path))

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        connection = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        try:
            payload = None if body is None else json.dumps(body)
            connection.request(method, path, body=payload, headers=headers or {})
            response = connection.getresponse()
            content = response.read()
            return response.status, json.loads(content) if content else {}
        finally:
            connection.close()

    def test_bootstrap_describes_the_local_connector(self) -> None:
        status, result = self.request("GET", "/api/bootstrap")
        self.assertEqual(status, 200)
        self.assertEqual(result["kind"], "prompt-sidecar-local")
        self.assertEqual(result["panel_mode"], "local")
        self.assertTrue(result["api_base"].startswith("http://127.0.0.1:"))
        self.assertIn("sessions", result["capabilities"])

    def test_theme_bootstrap_is_served_as_javascript(self) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        try:
            connection.request("GET", "/theme.js")
            response = connection.getresponse()
            content = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn("application/javascript", response.getheader("Content-Type"))
            self.assertIn("prompt-sidecar-theme-v1", content)
        finally:
            connection.close()

    def test_frontend_modules_are_served_with_explicit_javascript_paths(self) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        try:
            for name in ("session_model", "settings_model", "plan_model", "plan_graph"):
                with self.subTest(name=name):
                    connection.request("GET", f"/modules/{name}.js")
                    response = connection.getresponse()
                    content = response.read().decode("utf-8")
                    self.assertEqual(response.status, 200)
                    self.assertIn("application/javascript", response.getheader("Content-Type"))
                    self.assertIn("PromptSidecar", content)
        finally:
            connection.close()

    def test_install_status_reports_managed_marker(self) -> None:
        state_path = self.config_path.parent / "install-state.json"
        state_path.write_text(json.dumps({
            "install_mode": "managed-copy",
            "source_dir": "/fixture/prompt-sidecar",
            "installed_at": "2026-11-20T00:00:00+00:00",
            "version": "0.4.0",
        }), encoding="utf-8")
        with patch.object(server, "install_state_path", return_value=state_path):
            result = server.install_status()
        self.assertTrue(result["installed"])
        self.assertTrue(result["marker_detected"])
        self.assertEqual(result["install_mode"], "managed-copy")
        self.assertEqual(result["source_dir"], "/fixture/prompt-sidecar")
        self.assertIn("install-local.sh", result["installer_url"])
        self.assertEqual(result["panel_url"], "http://127.0.0.1:9876/")

    def test_discovery_endpoint_returns_agent_session_summary(self) -> None:
        discovery = {
            "ok": True,
            "agents": [{"source": "codex", "detected": True, "session_count": 2}],
            "detected_count": 1,
            "session_count": 2,
        }
        with patch.object(server, "discover_agents", return_value=discovery):
            status, result = self.request("GET", "/api/discovery")
        self.assertEqual(status, 200)
        self.assertEqual(result["agents"][0]["source"], "codex")
        self.assertEqual(result["session_count"], 2)

    def test_discovery_marks_enabled_agents_and_manual_paths(self) -> None:
        statuses = {
            "codex": {"health": {"available": True, "status": "ready"}, "capabilities": {}},
            "claude": {"health": {"available": False, "status": "unavailable"}, "capabilities": {}},
            "openhands": {"health": {"available": False, "status": "disabled"}, "capabilities": {}},
        }
        config = {"bridges": {
            "codex": {"enabled": True, "adapter": "codex", "label": "Codex", "home": "/tmp/codex"},
            "claude": {"enabled": True, "adapter": "claude", "label": "Claude", "home": "/tmp/claude"},
            "openhands": {"enabled": False, "adapter": "openhands", "label": "OpenHands", "endpoint": "http://127.0.0.1:3000"},
        }}
        sessions = [
            {"source": "codex", "session_id": "one", "title": "One", "updated_at": "now"},
            {"source": "codex", "session_id": "two", "title": "Two", "updated_at": "later"},
        ]
        with patch.object(server, "bridge_statuses", return_value=statuses), \
                patch.object(server, "list_all_sessions", return_value=sessions), \
                patch.object(server, "load_sidecar_config", return_value=config):
            result = server.discover_agents()
        by_source = {item["source"]: item for item in result["agents"]}
        self.assertEqual(by_source["codex"]["session_count"], 2)
        self.assertTrue(by_source["codex"]["detected"])
        self.assertEqual(by_source["claude"]["configured_path"], "/tmp/claude")
        self.assertIn("claude", result["manual_path_sources"])
        self.assertFalse(by_source["openhands"]["enabled"])

    def test_hosted_panel_preflight_returns_cors_contract(self) -> None:
        origin = "https://panel.example"
        with patch.object(server, "panel_allowed_origins", return_value={origin}):
            status, result = self.request(
                "OPTIONS",
                "/api/context",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "content-type",
                },
            )
        self.assertEqual(status, 204)
        self.assertEqual(result, {})

    def test_context_reads_only_the_selected_bridge_session(self) -> None:
        status, result = self.request("GET", "/api/context?source=codex&session_id=session-one")
        self.assertEqual(status, 200)
        self.assertEqual(result, self.packet)
        self.resolve.assert_called_once_with("codex")
        self.bridge.build_context_packet.assert_called_once_with("session-one")
        self.bridge.send.assert_not_called()

    def test_context_without_source_keeps_route_binding(self) -> None:
        with patch.object(server, "build_context_packet", return_value=self.packet) as context:
            status, result = self.request("GET", "/api/context?session_id=session-one")
        self.assertEqual(status, 200)
        self.assertEqual(result["session_id"], "session-one")
        context.assert_called_once_with(session_id="session-one")
        self.resolve.assert_not_called()

    def test_codex_models_are_read_from_the_bridge_catalog(self) -> None:
        status, result = self.request("GET", "/api/models?source=codex")
        self.assertEqual(status, 200)
        self.assertEqual(result["default_model_id"], "fixture-model")
        self.assertEqual(result["models"][0]["label"], "Fixture")
        self.bridge.list_models.assert_called_once()

    def test_create_session_uses_selected_model_and_returns_new_binding(self) -> None:
        status, result = self.request("POST", "/api/sessions/new", {
            "source": "codex",
            "model_id": "fixture-model",
            "cwd": "/fixture",
        })
        self.assertEqual(status, 200)
        self.assertEqual(result["session_id"], "new-session")
        self.bridge.create_session.assert_called_once_with(
            model_id="fixture-model",
            cwd="/fixture",
        )

    def test_send_retains_queue_and_steer_with_effective_model(self) -> None:
        for mode in ("queue", "steer"):
            with self.subTest(mode=mode):
                self.bridge.send.reset_mock()
                status, result = self.request("POST", "/api/send", {
                    "source": "codex", "session_id": "session-one",
                    "message": "Continue the task", "mode": mode,
                })
                self.assertEqual(status, 200)
                self.assertTrue(result["queued"])
                self.assertEqual(result["queue_id"], "fixture-receipt")
                self.assertEqual(result["effective_model"], "fixture-model")
                self.bridge.send.assert_called_once_with({
                    "source": "codex", "session_id": "session-one",
                    "message": "Continue the task", "mode": mode, "model_id": "",
                })

    def test_invalid_send_never_resolves_or_sends(self) -> None:
        for body in (
            {"session_id": "session-one", "message": "text", "mode": "unsupported"},
            {"message": "text"},
            {"session_id": "session-one"},
        ):
            with self.subTest(body=body):
                self.assertEqual(self.request("POST", "/api/send", body)[0], 400)
        self.resolve.assert_not_called()
        self.bridge.send.assert_not_called()

    def test_manual_codex_send_resumes_new_session(self) -> None:
        bridge = server.CodexBridge({"read_only": False, "home": str(self.config_path.parent)})
        self.resolve.return_value = bridge
        completed = subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout="Queued message fixture-receipt for thread new-session.\n", stderr="",
        )
        with patch.object(server, "CODEX_BIN", "codex-test"), \
                patch.object(server, "query_thread", return_value={"id": "new-session"}), \
                patch.object(server, "verified_session_model", return_value={}), \
                patch.object(server, "ensure_codex_app_server_daemon") as daemon, \
                patch.object(server.subprocess, "run", return_value=completed) as run:
            status, result = self.request("POST", "/api/send", {
                "source": "codex", "session_id": "new-session",
                "message": "Start the task", "mode": "queue",
            })
        self.assertEqual(status, 200)
        self.assertTrue(result["accepted"])
        self.assertTrue(result["resumed"])
        self.assertEqual(result["delivery"], "queued")
        daemon.assert_called_once()
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], [
            "codex-test", "queue", "--thread", "new-session",
            "--message=Start the task", "--resume",
        ])
        self.assertEqual(run.call_args.kwargs["env"]["CODEX_HOME"], str(bridge.home))

    def test_rejected_send_is_not_reported_as_success(self) -> None:
        self.bridge.send.return_value = {
            "accepted": False, "delivery": "rejected", "stop_reason": "No queue receipt",
        }
        status, result = self.request("POST", "/api/send", {
            "source": "codex", "session_id": "session-one",
            "message": "Continue the task", "mode": "queue",
        })
        self.assertEqual(status, 200)
        self.assertFalse(result["ok"])
        self.assertFalse(result["queued"])
        self.assertEqual(result["error"], "No queue receipt")

    def test_next_step_uses_session_evidence_and_never_sends(self) -> None:
        analysis = {
            "status": "in_progress", "task_goal": "complete the task",
            "recommended_next_step": {"title": "Run remaining tests"},
        }
        with patch.object(server, "call_model", return_value=json.dumps(analysis)) as model:
            status, result = self.request("POST", "/api/next-step", {
                "source": "dsh", "session_id": "session-one",
            })
        self.assertEqual(status, 200)
        self.assertEqual(result["status"], "in_progress")
        self.assertIn("Run remaining tests", result["final_prompt"])
        self.assertEqual(result["cwd"], "/fixture")
        self.assertIn(self.packet["context"], model.call_args.args[0])
        self.bridge.send.assert_not_called()

    def test_context_based_next_step_uses_selected_model(self) -> None:
        analysis = {"status": "ready", "recommended_next_step": {"title": "Verify"}}
        with patch.object(server, "call_model", return_value=json.dumps(analysis)) as model:
            status, result = self.request("POST", "/api/next-step", {
                "source": "dsh", "session_id": "session-one",
                "polish_provider": "custom", "polish_model": "fast",
            })
        self.assertEqual(status, 200)
        self.assertEqual(model.call_args.kwargs, {"provider_name": "custom", "model_id": "fast"})
        self.assertEqual((result["polish_provider"], result["polish_model"]), ("custom", "fast"))

    def test_next_step_without_context_does_not_call_model(self) -> None:
        self.bridge.build_context_packet.return_value = {"context": "", "messages": []}
        with patch.object(server, "call_model") as model:
            status, result = self.request("POST", "/api/next-step", {})
        self.assertEqual(status, 200)
        self.assertEqual(result["status"], "insufficient_context")
        self.assertEqual(result["final_prompt"], "")
        model.assert_not_called()
        self.bridge.send.assert_not_called()

    def test_next_step_keeps_explicit_context_override(self) -> None:
        analysis = {"status": "ready", "recommended_next_step": {"title": "Verify"}}
        with patch.object(server, "call_model", return_value=json.dumps(analysis)) as model:
            status, result = self.request("POST", "/api/next-step", {
                "context": "explicit task evidence",
            })
        self.assertEqual(status, 200)
        self.assertIn("explicit task evidence", model.call_args.args[0])
        self.assertEqual(result["source"], "codex")

    def test_next_step_ignores_cached_context_for_a_bound_session(self) -> None:
        analysis = {"status": "ready", "recommended_next_step": {"title": "Verify"}}
        self.bridge.build_context_packet.return_value = {
            **self.packet,
            "context": "latest session evidence",
        }
        with patch.object(server, "call_model", return_value=json.dumps(analysis)) as model:
            status, result = self.request("POST", "/api/next-step", {
                "source": "dsh",
                "session_id": "session-one",
                "context": "stale frontend cache",
            })
        self.assertEqual(status, 200)
        self.assertIn("latest session evidence", model.call_args.args[0])
        self.assertNotIn("stale frontend cache", model.call_args.args[0])
        self.bridge.build_context_packet.assert_called_once_with("session-one")
        self.bridge.send.assert_not_called()

    def test_config_read_and_save_use_only_bridge_settings(self) -> None:
        status, result = self.request("GET", "/api/config")
        self.assertEqual(status, 200)
        self.assertEqual(set(result), {"ok", "bridges"})
        status, result = self.request("POST", "/api/config", {
            "bridges": {"codex": {"enabled": False}},
        })
        self.assertEqual(status, 200)
        self.assertFalse(result["bridges"]["codex"]["enabled"])
        self.assertEqual(set(result), {"ok", "bridges"})
        self.assertFalse(json.loads(self.config_path.read_text())["bridges"]["codex"]["enabled"])
        self.bridge.send.assert_not_called()

    def test_polish_model_catalog_exposes_providers_without_credentials(self) -> None:
        config = {
            "model": "active-model",
            "model_provider": "custom",
            "model_providers": {
                "custom": {
                    "base_url": "http://127.0.0.1:15721/v1",
                    "experimental_bearer_token": "secret-value",
                },
                "cloud": {"base_url": "https://models.example/v1", "env_key": "MODEL_KEY"},
            },
        }
        with patch.object(server, "load_codex_config", return_value=config):
            result = server.polish_provider_catalog()
        self.assertEqual(result["active_provider"], "custom")
        self.assertEqual(result["active_model_id"], "active-model")
        self.assertTrue(result["providers"][0]["has_auth"])
        self.assertNotIn("secret-value", str(result))

    def test_unknown_polish_provider_is_rejected(self) -> None:
        with patch.object(server, "load_codex_config", return_value={
            "model": "active-model",
            "model_provider": "custom",
            "model_providers": {"custom": {"base_url": "http://127.0.0.1:1/v1"}},
        }):
            with self.assertRaisesRegex(ValueError, "未知的模型 Provider"):
                server.load_runtime_config(provider_name="missing", model_id="model")

    def test_provider_model_shapes_are_normalized_without_metadata(self) -> None:
        names = server.normalize_provider_models({
            "models": [
                {"id": "custom/b", "display_name": "B", "base_instructions": "secret"},
                {"slug": "custom/a", "label": "A"},
                {"id": "custom/b", "display_name": "duplicate"},
            ]
        })
        self.assertEqual(names, [
            {"id": "custom/a", "label": "A"},
            {"id": "custom/b", "label": "B"},
        ])

    def test_polish_model_catalog_endpoint_reads_provider_models(self) -> None:
        catalog = {
            "active_provider": "custom",
            "active_model_id": "active-model",
            "providers": [{"id": "custom", "label": "custom", "has_auth": True}],
        }
        models = [{"id": "custom/fast", "label": "Fast"}]
        with patch.object(server, "polish_provider_catalog", return_value=catalog), \
                patch.object(server, "list_polish_provider_models", return_value=models):
            status, result = self.request("GET", "/api/polish-models?provider=custom")
        self.assertEqual(status, 200)
        self.assertEqual(result["provider"], "custom")
        self.assertEqual(result["models"], models)

    def test_polish_model_override_reaches_the_model_call(self) -> None:
        runtime = {
            "provider": "custom",
            "model": "custom/fast",
            "base_url": "http://127.0.0.1:15721/v1",
            "token": "redacted",
        }
        with patch.object(server, "load_runtime_config", return_value=runtime), \
                patch.object(server, "call_model", return_value="polished") as model:
            status, result = self.request("POST", "/api/polish", {
                "draft": "polish this",
                "use_context": False,
                "polish_provider": "custom",
                "polish_model": "custom/fast",
            })
        self.assertEqual(status, 200)
        self.assertEqual(result["polish_provider"], "custom")
        self.assertEqual(result["polish_model"], "custom/fast")
        self.assertEqual(model.call_args.kwargs, {
            "provider_name": "custom",
            "model_id": "custom/fast",
        })

    def test_polish_model_failure_returns_a_model_specific_error(self) -> None:
        runtime = {
            "provider": "custom",
            "model": "broken-model",
            "base_url": "http://127.0.0.1:15721/v1",
            "token": "redacted",
        }
        with patch.object(server, "load_runtime_config", return_value=runtime), \
                patch.object(server, "call_model", side_effect=RuntimeError("model failed")):
            status, result = self.request("POST", "/api/polish", {
                "draft": "polish this",
                "use_context": False,
                "polish_provider": "custom",
                "polish_model": "broken-model",
            })
        self.assertEqual(status, 502)
        self.assertEqual(result["error_code"], "polish_model_failed")
        self.assertEqual(result["polish_model"], "broken-model")

    def test_unknown_endpoints_are_not_found(self) -> None:
        for method, path in (
            ("GET", "/api/unknown?request_id=fixture"),
            ("POST", "/api/unknown"),
        ):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.request(method, path, {})[0], 404)
        self.resolve.assert_not_called()
        self.bridge.send.assert_not_called()

    def test_post_rejects_foreign_or_malformed_origin_before_sending(self) -> None:
        for origin in (
            "https://attacker.example", "http://127.0.0.1:1", "null",
            "http://user@127.0.0.1", "http://127.0.0.1:invalid",
        ):
            with self.subTest(origin=origin):
                status, result = self.request("POST", "/api/send", {}, {"Origin": origin})
                self.assertEqual(status, 403)
                self.assertEqual(result["error_code"], "local_request_required")
        self.resolve.assert_not_called()
        self.bridge.send.assert_not_called()

    def test_post_rejects_non_object_body(self) -> None:
        for body in ([], "text", 1):
            with self.subTest(body=body):
                self.assertEqual(self.request("POST", "/api/send", body)[0], 400)
        self.resolve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
