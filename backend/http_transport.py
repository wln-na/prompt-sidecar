"""HTTP transport and local-access policy, independent of application services."""

from __future__ import annotations

import ipaddress
import json
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from typing import Any
from urllib.parse import urlparse, urlsplit

from request_errors import RequestError


def normalized_origin(value: Any) -> str:
    text = str(value or "").strip().rstrip("/")
    if not text:
        return ""
    parsed = urlsplit(text)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        return ""
    try:
        parsed.port
    except ValueError:
        return ""
    return text


def request_path_without_query(target: str) -> str:
    return urlparse(target).path or "/"


@dataclass(frozen=True)
class HttpPolicy:
    """Late-bound local configuration; each handler can use an independent policy."""

    app_root: Callable[[], Path]
    allowed_origins: Callable[[], set[str]]


class LocalThreadingHTTPServer(ThreadingHTTPServer):
    """Loopback HTTP server that never blocks startup on reverse DNS."""

    daemon_threads = True
    allow_reuse_address = True

    def server_bind(self) -> None:
        TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = port


class LocalHttpHandler(BaseHTTPRequestHandler):
    """Transport shared by application routes; no access to application globals."""

    policy: HttpPolicy

    def do_OPTIONS(self) -> None:
        if not urlparse(self.path).path.startswith("/api/"):
            self.respond_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        try:
            self.require_local_request()
        except RequestError as exc:
            self.respond_json(
                {"ok": False, "error": str(exc), "error_code": exc.code}, exc.status
            )
            return
        origin = self.headers.get("Origin", "")
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            self.headers.get("Access-Control-Request-Headers", "Content-Type"),
        )
        if self.headers.get("Access-Control-Request-Private-Network") == "true":
            self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Vary", "Origin")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def require_local_request(self) -> None:
        try:
            peer = ipaddress.ip_address(self.client_address[0])
            if not peer.is_loopback:
                raise ValueError("non-loopback peer")
            host = urlsplit(f"http://{self.headers.get('Host', '')}")
            if host.hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError("invalid host")
            origin = self.headers.get("Origin")
            if origin:
                parsed = urlsplit(origin)
                normalized = normalized_origin(origin)
                loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
                same_origin = loopback and parsed.netloc == host.netloc
                hosted_origin = normalized in self.policy.allowed_origins()
                if not same_origin and not hosted_origin:
                    raise ValueError("invalid origin")
        except ValueError as exc:
            raise RequestError(
                "local_request_required", "仅允许同源本机请求", 403
            ) from exc

    def is_hosted_origin(self) -> bool:
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        if not origin:
            return False
        try:
            return (
                urlsplit(origin).netloc != host
                and normalized_origin(origin) in self.policy.allowed_origins()
            )
        except ValueError:
            return False

    def require_project_origin(self) -> None:
        """Project file access is limited to the connector's own local UI/clients."""
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        fetch_site = self.headers.get("Sec-Fetch-Site")
        if (
            (origin and urlsplit(origin).netloc != host)
            or fetch_site not in (None, "same-origin")
        ):
            raise RequestError(
                "project_local_only", "请在本机 Sidecar 页面使用项目空间", 403
            )

    def serve_static(self, path: str) -> None:
        relative = "index.html" if path in {"", "/"} else path.lstrip("/")
        ui_assets = {
            "index.html",
            "app.js",
            "theme.js",
            "styles.css",
            "favicon.svg",
            "prompt-flow.svg",
            "modules/session_model.js",
            "modules/settings_model.js",
            "modules/plan_model.js",
            "modules/plan_graph.js",
        }
        if relative not in ui_assets:
            self.respond_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        web_root = (self.policy.app_root() / "frontend").resolve()
        target = (web_root / relative).resolve()
        if target != web_root / relative:
            self.respond_json({"error": "Invalid path"}, status=HTTPStatus.NOT_FOUND)
            return
        if not target.is_file():
            self.respond_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        types = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
        }
        body = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", types.get(target.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def respond_json(self, data: dict[str, Any], status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            origin = normalized_origin(self.headers.get("Origin", ""))
            if origin and self._request_origin_is_allowed(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _request_origin_is_allowed(self, origin: str) -> bool:
        parsed = urlsplit(origin)
        host = urlsplit(f"http://{self.headers.get('Host', '')}")
        loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        return (
            (loopback and parsed.netloc == host.netloc)
            or origin in self.policy.allowed_origins()
        )

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        safe_path = request_path_without_query(self.path)
        requestline = f"{self.command} {safe_path} {self.request_version}"
        self.log_message('"%s" %s %s', requestline, str(code), str(size))

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[prompt-sidecar] {self.address_string()} {format % args}")
