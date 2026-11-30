"""Provider credentials must follow the same origin policy in calls and discovery."""

from __future__ import annotations

import os
import sys
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import server


class RuntimeCredentialTests(unittest.TestCase):
    def resolve(self, base_url: str, **credentials: str) -> tuple[str, bool]:
        config = {
            "model_provider": "fixture",
            "model": "fixture-model",
            "model_providers": {"fixture": {"base_url": base_url, **credentials}},
        }
        with patch.object(server, "load_codex_config", return_value=config):
            runtime = server.load_runtime_config()
            catalog = server.polish_provider_catalog()
        self.assertNotIn("fixture-implicit", str(catalog))
        return runtime["token"], catalog["providers"][0]["has_auth"]

    def test_implicit_key_is_restricted_to_openai_https_origin(self) -> None:
        with patch.dict(os.environ, {"OPENAI_API_KEY": "fixture-implicit"}, clear=True):
            for url in (
                "https://api.openai.com/v1",
                "https://API.OPENAI.COM:443/v1/",
            ):
                with self.subTest(url=url):
                    self.assertEqual(self.resolve(url), ("fixture-implicit", True))
            for url in (
                "https://api.openai.com.attacker.invalid/v1",
                "https://api.openai.com@attacker.invalid/v1",
                "https://api.openai.com:8443/v1",
                "http://api.openai.com/v1",
                "https://user@api.openai.com/v1",
                "https://api.openai.com:invalid/v1",
                "https://api.openai.com\n/v1",
                "https://[invalid",
                "http://127.0.0.1:12345/v1",
            ):
                with self.subTest(url=url):
                    self.assertEqual(self.resolve(url), ("", False))

    def test_explicit_provider_credentials_keep_precedence(self) -> None:
        with patch.dict(os.environ, {
            "OPENAI_API_KEY": "fixture-implicit", "FIXTURE_PROVIDER_KEY": "fixture-env",
        }, clear=True):
            for url in ("https://api.openai.com/v1", "https://proxy.example/v1"):
                with self.subTest(url=url):
                    self.assertEqual(self.resolve(
                        url, experimental_bearer_token="fixture-explicit",
                        env_key="FIXTURE_PROVIDER_KEY",
                    ), ("fixture-explicit", True))
                    self.assertEqual(self.resolve(
                        url, env_key="FIXTURE_PROVIDER_KEY",
                    ), ("fixture-env", True))

    def test_model_calls_and_discovery_never_forward_credentials_on_redirect(self) -> None:
        received: list[str | None] = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/destination":
                    received.append(self.headers.get("Authorization"))
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"data": [], "output_text": "unexpected redirect"}')
                else:
                    self.send_response(302)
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
                    "token": "fixture-explicit", "model": "fixture-model", "provider": "fixture",
                }
                with patch.object(server, "load_runtime_config", return_value=runtime):
                    for call in (
                        lambda: server.call_model("fixture prompt"),
                        lambda: server.list_polish_provider_models("fixture"),
                    ):
                        with self.subTest(call=call):
                            with self.assertRaisesRegex(server.RequestError, "重定向"):
                                call()
                            self.assertEqual(received, [])
            finally:
                httpd.shutdown()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
