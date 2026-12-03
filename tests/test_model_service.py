"""Direct model-service contracts; network access is limited to a loopback fixture."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import tomllib
import unittest
from collections.abc import Mapping
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import MappingProxyType
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from bridges import BridgeAuthError
from model_service import (
    DEFAULT_OPENAI_BASE_URL,
    DEFAULT_POLISH_MODEL,
    DEFAULT_POLISH_PROVIDER,
    MODEL_STREAM_IDLE_TIMEOUT_SECONDS,
    ModelService,
    NoRequestRedirect,
    load_codex_config,
    normalize_provider_models,
    parse_response_text,
)
from request_errors import RequestError


def fixture_config(name: str = "fixture") -> dict[str, Any]:
    return {
        "model_provider": name,
        "model": f"{name}-model",
        "model_providers": {
            name: {"base_url": f"https://{name}.invalid/v1/", "env_key": "MODEL_KEY"},
        },
    }


class FakeOpener:
    def __init__(
        self, payload: bytes = b'{"output_text": "fixture response"}',
        content_type: str = "application/json",
    ) -> None:
        self.payload = payload
        self.content_type = content_type
        self.error: Exception | None = None
        self.calls: list[tuple[Request, float]] = []
        self.handlers: list[HTTPRedirectHandler] = []

    def factory(self, handler: HTTPRedirectHandler) -> FakeOpener:
        self.handlers.append(handler)
        return self

    def open(self, request: Request, *, timeout: float) -> io.BytesIO:
        self.calls.append((request, timeout))
        if self.error is not None:
            raise self.error
        response = io.BytesIO(self.payload)
        response.headers = Message()  # type: ignore[attr-defined]
        response.headers["Content-Type"] = self.content_type
        return response


class ModelServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = fixture_config()
        self.environ = {"MODEL_KEY": "fixture-key"}
        self.loader = Mock(side_effect=lambda: self.config)
        self.opener = FakeOpener()
        self.service = ModelService(
            config_loader=self.loader,
            environ=self.environ,
            opener_factory=self.opener.factory,
        )

    def test_instances_isolate_config_environment_and_transport(self) -> None:
        other_opener = FakeOpener(b'{"output_text": "other response"}')
        other = ModelService(
            config_loader=lambda: fixture_config("other"),
            environ=MappingProxyType({"MODEL_KEY": "other-key"}),
            opener_factory=other_opener.factory,
        )
        self.assertEqual(self.service.call_model("one"), "fixture response")
        self.assertEqual(other.call_model("two"), "other response")
        first_request = self.opener.calls[0][0]
        second_request = other_opener.calls[0][0]
        self.assertEqual(first_request.full_url, "https://fixture.invalid/v1/responses")
        self.assertEqual(second_request.full_url, "https://other.invalid/v1/responses")
        self.assertEqual(first_request.get_header("Authorization"), "Bearer fixture-key")
        self.assertEqual(second_request.get_header("Authorization"), "Bearer other-key")
        self.assertEqual(json.loads(first_request.data)["model"], "fixture-model")
        self.assertEqual(json.loads(second_request.data)["model"], "other-model")
        self.environ["MODEL_KEY"] = "changed-key"
        self.config["model"] = "changed-model"
        self.assertEqual(other.load_runtime_config()["token"], "other-key")
        self.assertEqual(other.load_runtime_config()["model"], "other-model")
        self.assertEqual(len(other_opener.calls), 1)

    def test_configuration_and_environment_are_read_again_without_recreation(self) -> None:
        self.assertEqual(self.service.load_runtime_config()["model"], "fixture-model")
        self.config = fixture_config("replacement")
        self.environ["MODEL_KEY"] = "replacement-key"
        self.service.call_model("changed")
        request = self.opener.calls[-1][0]
        self.assertEqual(request.full_url, "https://replacement.invalid/v1/responses")
        self.assertEqual(request.get_header("Authorization"), "Bearer replacement-key")
        self.assertEqual(json.loads(request.data)["model"], "replacement-model")
        self.assertEqual(self.service.polish_provider_catalog()["active_provider"], "replacement")
        self.assertEqual(self.loader.call_count, 3)

    def test_toml_reader_handles_missing_changes_and_invalid_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            service = ModelService(
                config_loader=lambda: load_codex_config(path),
                environ={}, opener_factory=self.opener.factory,
            )
            self.assertEqual(service.load_codex_config(), {})
            self.assertEqual(service.load_runtime_config(), {
                "provider": DEFAULT_POLISH_PROVIDER, "model": DEFAULT_POLISH_MODEL,
                "base_url": DEFAULT_OPENAI_BASE_URL, "token": "",
            })
            path.write_text('model = "first"\n', encoding="utf-8")
            self.assertEqual(service.load_runtime_config()["model"], "first")
            path.write_text('model = "second"\n', encoding="utf-8")
            self.assertEqual(service.load_runtime_config()["model"], "second")
            path.write_text('model = [', encoding="utf-8")
            with self.assertRaises(tomllib.TOMLDecodeError):
                service.load_runtime_config()
            path.unlink()
            self.assertEqual(service.load_codex_config(), {})

    def test_explicit_selection_and_unknown_provider(self) -> None:
        self.assertEqual(
            self.service.load_runtime_config(" fixture ", " selected "),
            {"base_url": "https://fixture.invalid/v1", "model": "selected",
             "provider": "fixture", "token": "fixture-key"},
        )
        for providers in ({}, [], {"fixture": {}}):
            with self.subTest(providers=providers):
                self.config["model_providers"] = providers
                with self.assertRaises(ValueError) as raised:
                    self.service.load_runtime_config("missing")
                self.assertEqual(str(raised.exception), "未知的模型 Provider：missing")
        self.config["model_providers"] = {"fixture": "invalid"}
        self.assertEqual(self.service.load_runtime_config()["base_url"], DEFAULT_OPENAI_BASE_URL)

    def test_implicit_credentials_require_exact_https_origin(self) -> None:
        self.environ = {"OPENAI_API_KEY": " fixture-implicit "}
        service = ModelService(
            config_loader=lambda: self.config, environ=self.environ,
            opener_factory=self.opener.factory,
        )
        accepted = ("https://api.openai.com/v1", "https://API.OPENAI.COM:443/v1/")
        rejected = (
            "https://api.openai.com.attacker.invalid/v1",
            "https://api.openai.com@attacker.invalid/v1",
            "https://api.openai.com:8443/v1", "http://api.openai.com/v1",
            "https://user@api.openai.com/v1", "https://user:password@api.openai.com/v1",
            "https://api.openai.com:invalid/v1", "https://api.openai.com\n/v1",
            "https://api.openai.com/\x00v1", "https://api.openai.com/with space",
            "https://[invalid", "http://127.0.0.1:12345/v1",
        )
        for url in (*accepted, *rejected):
            with self.subTest(url=url):
                self.config["model_providers"]["fixture"] = {"base_url": url}
                expected = "fixture-implicit" if url in accepted else ""
                self.assertEqual(service.load_runtime_config()["token"], expected)
                catalog = service.polish_provider_catalog()
                self.assertEqual(catalog["providers"][0]["has_auth"], bool(expected))
                self.assertNotIn("fixture-implicit", str(catalog))

    def test_explicit_credentials_take_precedence_and_mapping_stays_live(self) -> None:
        self.environ.update({"OPENAI_API_KEY": "implicit", "MODEL_KEY": " env-token "})
        for url in ("https://api.openai.com/v1", "https://proxy.invalid/v1"):
            with self.subTest(url=url):
                provider = {"env_key": " MODEL_KEY ", "experimental_bearer_token": " direct "}
                self.assertEqual(self.service.provider_token(provider, url), "direct")
                provider["experimental_bearer_token"] = " "
                self.assertEqual(self.service.provider_token(provider, url), "env-token")
        self.environ["MODEL_KEY"] = " "
        self.assertEqual(
            self.service.provider_token({"env_key": "MODEL_KEY"}, DEFAULT_OPENAI_BASE_URL),
            "implicit",
        )
        self.assertEqual(
            self.service.provider_token({"env_key": "MODEL_KEY"}, "https://proxy.invalid"), "",
        )

    def test_catalog_defaults_and_invalid_entries_preserve_shape(self) -> None:
        self.config = {"model_provider": "unlisted", "model": "active",
                       "model_providers": {"bad": None, "valid": {}}}
        self.environ["OPENAI_API_KEY"] = "implicit"
        self.assertEqual(self.service.polish_provider_catalog(), {
            "active_provider": "unlisted", "active_model_id": "active", "providers": [
                {"id": "unlisted", "label": "unlisted", "base_url": DEFAULT_OPENAI_BASE_URL,
                 "active": True, "has_auth": True},
                {"id": "valid", "label": "valid", "base_url": DEFAULT_OPENAI_BASE_URL,
                 "active": False, "has_auth": True},
            ],
        })
        self.config = {"model_providers": []}
        self.assertEqual(len(self.service.polish_provider_catalog()["providers"]), 1)

    def test_runtime_override_skips_loader_for_legacy_wrapper_patches(self) -> None:
        self.loader.side_effect = AssertionError("runtime override must bypass config reader")
        runtime: Mapping[str, str] = MappingProxyType({
            "base_url": "https://override.invalid/v1", "token": "override-token",
            "model": "override-model", "provider": "override",
        })
        self.service.call_model("prompt", "unknown", "ignored", runtime=runtime)
        self.opener.payload = b'{"data": ["listed"]}'
        self.assertEqual(
            self.service.list_polish_provider_models("unknown", runtime=runtime),
            [{"id": "listed", "label": "listed"}],
        )
        self.loader.assert_not_called()
        self.assertEqual(json.loads(self.opener.calls[0][0].data)["model"], "override-model")
        self.assertEqual(self.opener.calls[1][0].full_url, "https://override.invalid/v1/models")
        for request, _ in self.opener.calls:
            self.assertEqual(request.get_header("Authorization"), "Bearer override-token")
        with self.assertRaises(KeyError):
            self.service.call_model("empty override", runtime={})
        self.loader.assert_not_called()

    def test_budget_precedence_and_http_request_contract(self) -> None:
        cases = (
            ("普通提示词", 1600), ("DRAFT_ANALYSIS_CONTRACT_V1", 2800),
            ("PLAN_ANALYSIS_CONTRACT_V1", 8000),
            ("PLAN_ANALYSIS_CONTRACT_V1 DRAFT_ANALYSIS_CONTRACT_V1", 8000),
        )
        for prompt, budget in cases:
            with self.subTest(prompt=prompt):
                self.assertEqual(self.service.call_model(prompt), "fixture response")
                request, timeout = self.opener.calls[-1]
                self.assertEqual(json.loads(request.data), {
                    "model": "fixture-model", "input": prompt,
                    "max_output_tokens": budget, "store": False, "stream": True,
                })
                self.assertIn(prompt.encode("utf-8"), request.data)
                self.assertEqual(timeout, MODEL_STREAM_IDLE_TIMEOUT_SECONDS)
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.get_header("Content-type"), "application/json")
                self.assertEqual(request.get_header("Accept"), "text/event-stream")
                self.assertIsInstance(self.opener.handlers[-1], NoRequestRedirect)
        self.opener.payload = b'{"models": ["z", "A"]}'
        self.assertEqual(self.service.list_polish_provider_models("fixture"), [
            {"id": "A", "label": "A"}, {"id": "z", "label": "z"},
        ])
        request, timeout = self.opener.calls[-1]
        self.assertEqual(request.get_method(), "GET")
        self.assertIsNone(request.data)
        self.assertEqual(request.get_header("Accept"), "application/json")
        self.assertEqual(timeout, 10)
        self.assertIsInstance(self.opener.handlers[-1], NoRequestRedirect)

    def test_stream_success_parses_deltas_through_completion(self) -> None:
        self.opener.content_type = "text/event-stream; charset=utf-8"
        self.opener.payload = b"\n".join((
            b"event: response.created",
            b'data: {"type":"response.created"}',
            b"",
            b"event: response.output_text.delta",
            b'data: {"type":"response.output_text.delta","delta":"{\\"polished\\":\\""}',
            b"",
            b"event: response.output_text.delta",
            b'data: {"type":"response.output_text.delta","delta":"ok\\"}"}',
            b"",
            b"event: response.completed",
            b'data: {"type":"response.completed","response":{"status":"completed"}}',
            b"",
        ))
        self.assertEqual(self.service.call_model("prompt"), '{"polished":"ok"}')
        request, timeout = self.opener.calls[-1]
        self.assertTrue(json.loads(request.data)["stream"])
        self.assertEqual(request.get_header("Accept"), "text/event-stream")
        self.assertEqual(timeout, MODEL_STREAM_IDLE_TIMEOUT_SECONDS)

    def test_stream_failure_and_incomplete_events_raise_sanitized_errors(self) -> None:
        cases = (
            (
                '{"type":"response.failed","response":{"error":{"message":"upstream failed"}}}',
                "Model stream failed: upstream failed",
            ),
            (
                '{"type":"error","message":"proxy reset"}',
                "Model stream failed: proxy reset",
            ),
            (
                '{"type":"response.incomplete","response":'
                '{"incomplete_details":{"reason":"max_output_tokens"}}}',
                "Model stream incomplete: max_output_tokens",
            ),
        )
        self.opener.content_type = "text/event-stream"
        for payload, message in cases:
            with self.subTest(message=message):
                self.opener.payload = f"data: {payload}\n\n".encode()
                with self.assertRaises(RuntimeError) as raised:
                    self.service.call_model("prompt")
                self.assertEqual(str(raised.exception), message)

    def test_stream_early_eof_requires_completion_event(self) -> None:
        self.opener.content_type = "text/event-stream"
        self.opener.payload = (
            b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n'
        )
        with self.assertRaises(RuntimeError) as raised:
            self.service.call_model("prompt")
        self.assertEqual(
            str(raised.exception), "Model stream ended before response.completed.",
        )

    def test_non_stream_json_fallback_and_explicit_non_stream_request(self) -> None:
        self.assertEqual(self.service.call_model("prompt"), "fixture response")
        request, timeout = self.opener.calls[-1]
        self.assertTrue(json.loads(request.data)["stream"])
        self.assertEqual(request.get_header("Accept"), "text/event-stream")
        self.assertEqual(timeout, MODEL_STREAM_IDLE_TIMEOUT_SECONDS)

        self.assertEqual(self.service.call_model("prompt", stream=False), "fixture response")
        request, timeout = self.opener.calls[-1]
        self.assertNotIn("stream", json.loads(request.data))
        self.assertEqual(request.get_header("Accept"), "application/json")
        self.assertEqual(timeout, 90)

    def test_missing_credentials_keep_distinct_error_types(self) -> None:
        self.environ.clear()
        with self.assertRaises(RuntimeError) as raised:
            self.service.call_model("prompt")
        self.assertIs(type(raised.exception), RuntimeError)
        self.assertEqual(
            str(raised.exception), "No bearer token is available for the local model proxy.",
        )
        with self.assertRaises(BridgeAuthError) as raised:
            self.service.list_polish_provider_models("fixture")
        self.assertEqual(str(raised.exception), "Provider fixture 缺少可用认证。")
        self.assertEqual(self.opener.calls, [])
        self.assertEqual(self.opener.handlers, [])

    def test_model_http_error_detail_is_decoded_and_truncated(self) -> None:
        self.opener.error = HTTPError(
            "https://fixture.invalid", 429, "rate limited", {}, io.BytesIO(b"\xff" + b"x" * 900),
        )
        with self.assertRaises(RuntimeError) as raised:
            self.service.call_model("prompt")
        self.assertIs(type(raised.exception), RuntimeError)
        self.assertEqual(
            str(raised.exception),
            "Model proxy returned HTTP 429: " + "\ufffd" + "x" * 799,
        )
        self.assertIs(raised.exception.__cause__, self.opener.error)

    def test_model_url_error_and_passthrough_failures(self) -> None:
        self.opener.error = URLError("offline")
        with self.assertRaises(RuntimeError) as raised:
            self.service.call_model("prompt")
        self.assertEqual(str(raised.exception), "Model proxy is unavailable: offline")
        self.assertIs(raised.exception.__cause__, self.opener.error)
        for error in (TimeoutError("slow"), OSError("socket"),
                      RequestError("redirect_rejected", "请求不允许重定向", 502)):
            with self.subTest(error=error):
                self.opener.error = error
                with self.assertRaises(type(error)) as raised:
                    self.service.call_model("prompt")
                self.assertIs(raised.exception, error)
        self.opener.error = None
        self.opener.payload = b"not-json"
        with self.assertRaises(json.JSONDecodeError):
            self.service.call_model("prompt")
        self.opener.payload = b"{}"
        with self.assertRaises(RuntimeError) as raised:
            self.service.call_model("prompt")
        self.assertEqual(str(raised.exception), "The model returned an empty response.")

    def test_model_list_errors_preserve_messages_and_causes(self) -> None:
        errors = (
            HTTPError("https://fixture.invalid", 403, "denied", {}, io.BytesIO(b"private")),
            URLError("offline"), TimeoutError("slow"), OSError("socket"),
            json.JSONDecodeError("bad json", "", 0),
        )
        for error in errors:
            with self.subTest(error=error):
                self.opener.error = error
                with self.assertRaises(RuntimeError) as raised:
                    self.service.list_polish_provider_models("fixture")
                expected = (
                    "Provider fixture 的模型列表返回 HTTP 403"
                    if isinstance(error, HTTPError)
                    else f"Provider fixture 的模型列表不可用：{error}"
                )
                self.assertIs(type(raised.exception), RuntimeError)
                self.assertEqual(str(raised.exception), expected)
                self.assertIs(raised.exception.__cause__, error)
        self.opener.error = RequestError("redirect_rejected", "请求不允许重定向", 502)
        with self.assertRaises(RequestError) as raised:
            self.service.list_polish_provider_models("fixture")
        self.assertIs(raised.exception, self.opener.error)
        self.opener.error = None
        self.opener.payload = b"not-json"
        with self.assertRaises(RuntimeError) as raised:
            self.service.list_polish_provider_models("fixture")
        self.assertIsInstance(raised.exception.__cause__, json.JSONDecodeError)

    def test_response_text_shapes(self) -> None:
        self.assertEqual(parse_response_text({"output_text": " direct ", "output": []}), "direct")
        self.assertEqual(parse_response_text({"output_text": " ", "output": [
            "ignored", {"content": [
                {"type": "output_text", "text": " first "},
                {"type": "other", "text": "ignored"}, None,
                {"type": "output_text", "text": 123},
                {"type": "output_text", "text": " "},
            ]}, {"content": [{"type": "output_text", "text": " second "}]},
        ]}), "first\nsecond")
        self.assertEqual(parse_response_text({}), "")

    def test_model_normalization_shapes_deduplication_and_sorting(self) -> None:
        items = [
            " z ", {"id": "b", "display_name": "Bee", "secret": "discard"},
            {"slug": "A", "displayName": "Upper"}, {"model": "a", "label": "Lower"},
            {"id": "b", "label": "duplicate"}, {"id": "blank", "label": " "},
            "", {}, None, 123,
        ]
        expected = [
            {"id": "A", "label": "Upper"}, {"id": "a", "label": "Lower"},
            {"id": "b", "label": "Bee"}, {"id": "blank", "label": "blank"},
            {"id": "z", "label": "z"},
        ]
        for payload in (items, {"data": items}, {"models": items}):
            self.assertEqual(normalize_provider_models(payload), expected)
        for payload in (None, {}, {"data": None, "models": items}, "invalid"):
            self.assertEqual(normalize_provider_models(payload), [])

    def test_shared_request_error_signature(self) -> None:
        error = RequestError(code="fixture", message="message")
        self.assertIsInstance(error, RuntimeError)
        self.assertEqual((error.code, str(error), error.status), ("fixture", "message", 409))

    def test_real_opener_refuses_redirects_without_forwarding_credentials(self) -> None:
        received: list[tuple[str, str | None]] = []
        redirect_status = [302]

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                received.append((self.path, self.headers.get("Authorization")))
                if self.path == "/destination":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"output_text":"unexpected", "data": []}')
                else:
                    self.send_response(redirect_status[0])
                    self.send_header("Location", "/destination")
                    self.end_headers()

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                self.do_GET()

            def log_message(self, format: str, *args: object) -> None:
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
            thread = Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                runtime = {
                    "base_url": f"http://127.0.0.1:{httpd.server_port}",
                    "token": "fixture-token", "model": "fixture", "provider": "fixture",
                }
                service = ModelService(
                    config_loader=lambda: {}, environ={}, opener_factory=build_opener,
                )
                for status in (301, 302, 303, 307, 308):
                    redirect_status[0] = status
                    for operation in (
                        lambda: service.call_model("prompt", runtime=runtime),
                        lambda: service.list_polish_provider_models("fixture", runtime=runtime),
                    ):
                        with self.subTest(status=status, operation=operation):
                            with self.assertRaises(RequestError) as raised:
                                operation()
                            self.assertEqual(raised.exception.code, "redirect_rejected")
                            self.assertEqual(raised.exception.status, 502)
                            self.assertEqual(str(raised.exception), "请求不允许重定向")
                self.assertEqual(len(received), 10)
                self.assertFalse(any(path == "/destination" for path, _ in received))
                self.assertTrue(all(token == "Bearer fixture-token" for _, token in received))
            finally:
                httpd.shutdown()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
