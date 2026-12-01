"""Exercise the transport without importing or patching the application server."""

from __future__ import annotations

import http.client
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from http_transport import HttpPolicy, LocalHttpHandler, LocalThreadingHTTPServer
from request_errors import RequestError


class HttpTransportTests(unittest.TestCase):
    def start_server(self, root: Path, origins: set[str]) -> ThreadingHTTPServer:
        class Handler(LocalHttpHandler):
            policy = HttpPolicy(lambda: root, lambda: origins)

            def do_GET(self) -> None:
                try:
                    self.require_local_request()
                    if self.path == "/api/check":
                        self.respond_json({"hosted": self.is_hosted_origin()})
                    elif self.path == "/api/project":
                        self.require_project_origin()
                        self.respond_json({"ok": True})
                    else:
                        self.serve_static(self.path)
                except RequestError as exc:
                    self.respond_json({"error_code": exc.code}, exc.status)

            def log_message(self, format: str, *args: object) -> None:
                pass

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=httpd.serve_forever, daemon=True)
        worker.start()

        def stop() -> None:
            httpd.shutdown()
            httpd.server_close()
            worker.join(2)

        self.addCleanup(stop)
        return httpd

    def request(
        self, httpd: ThreadingHTTPServer, path: str, *, method: str = "GET",
        headers: dict[str, str] | None = None,
    ) -> tuple[int, bytes, dict[str, str]]:
        connection = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=5)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read(), dict(response.getheaders())
        finally:
            connection.close()

    def test_two_instances_keep_roots_and_origin_policies_separate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            roots = [Path(directory) / "first", Path(directory) / "second"]
            for index, root in enumerate(roots):
                (root / "frontend").mkdir(parents=True)
                (root / "frontend" / "index.html").write_text(str(index))
            origins = {"https://panel.example"}
            first = self.start_server(roots[0], origins)
            second = self.start_server(roots[1], set())
            self.assertEqual(self.request(first, "/")[1], b"0")
            self.assertEqual(self.request(second, "/")[1], b"1")
            headers = {"Origin": "https://panel.example"}
            status, body, response_headers = self.request(first, "/api/check", headers=headers)
            self.assertEqual(status, 200)
            self.assertEqual(body, b'{"hosted": true}')
            self.assertEqual(response_headers["Access-Control-Allow-Origin"], headers["Origin"])
            self.assertEqual(self.request(second, "/api/check", headers=headers)[0], 403)
            origins.clear()
            self.assertEqual(self.request(first, "/api/check", headers=headers)[0], 403)

    def test_hosted_access_cannot_read_project_or_unknown_static_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "frontend").mkdir()
            (root / "frontend" / "private.js").write_text("secret")
            (root / "frontend" / "app.js").symlink_to(root / "frontend" / "private.js")
            httpd = self.start_server(root, {"https://panel.example"})
            headers = {"Origin": "https://panel.example"}
            self.assertEqual(self.request(httpd, "/api/project", headers=headers)[0], 403)
            for path in ("/private.js", "/app.js", "/../private.js"):
                with self.subTest(path=path):
                    self.assertEqual(self.request(httpd, path)[0], 404)
            self.assertEqual(self.request(httpd, "/api/project")[0], 200)

    def test_server_bind_does_not_require_reverse_dns(self) -> None:
        httpd = LocalThreadingHTTPServer(("127.0.0.1", 0), LocalHttpHandler)
        self.addCleanup(httpd.server_close)
        self.assertEqual(httpd.server_name, "127.0.0.1")
        self.assertGreater(httpd.server_port, 0)

    def test_preflight_enforces_local_request_before_cors_headers(self) -> None:
        httpd = self.start_server(Path("/unused"), {"https://panel.example"})
        headers = {"Origin": "https://panel.example",
                   "Access-Control-Request-Private-Network": "true"}
        status, _, response_headers = self.request(
            httpd, "/api/check", method="OPTIONS", headers=headers,
        )
        self.assertEqual(status, 204)
        self.assertEqual(response_headers["Access-Control-Allow-Private-Network"], "true")
        status, _, response_headers = self.request(
            httpd, "/api/check", method="OPTIONS", headers={"Origin": "https://other.example"},
        )
        self.assertEqual(status, 403)
        self.assertNotIn("Access-Control-Allow-Origin", response_headers)


if __name__ == "__main__":
    unittest.main()
