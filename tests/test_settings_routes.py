"""Direct settings-route contracts without an HTTP server or global application."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from settings_routes import SettingsRoutes, SettingsServices


class SettingsRoutesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.calls: list[tuple[str, object]] = []
        self.services = SettingsServices(
            public_bridges=lambda: {"codex": {"adapter": "codex"}},
            save_bridges=lambda value: self.calls.append(("save_bridges", value)),
            resolve_user=lambda headers, query: query.get("user", ["local"])[0],
            export_prompt=lambda user: f"export:{user}",
            prompt_config=lambda user: {"effective": {"user": user}},
            save_prompt=lambda body, user: self.record("save_prompt", body, user),
            import_prompt=lambda body, user: self.record("import_prompt", body, user),
            preview_prompt=lambda body, user: self.record("preview_prompt", body, user),
        )
        self.routes = SettingsRoutes(self.services)

    def record(self, name: str, body: dict, user: str) -> dict:
        self.calls.append((name, (body, user)))
        return {"saved": True, "user": user}

    def test_get_routes_project_config_and_export(self) -> None:
        self.assertEqual(self.routes.get("/api/config", {}, {}), (
            200, {"ok": True, "bridges": {"codex": {"adapter": "codex"}}},
        ))
        self.assertEqual(self.routes.get(
            "/api/prompt-config", {}, {"user": ["alice"]},
        ), (200, {"ok": True, "effective": {"user": "alice"}}))
        self.assertEqual(self.routes.get(
            "/api/prompt-config/export", {}, {"user": ["bob"]},
        ), (200, {"ok": True, "user_id": "bob", "document": "export:bob"}))

    def test_get_route_maps_invalid_user_and_io_failures(self) -> None:
        def invalid_user(headers: object, query: object) -> str:
            del headers, query
            raise ValueError("invalid user")

        routes = SettingsRoutes(SettingsServices(
            **{
                **self.services.__dict__,
                "resolve_user": invalid_user,
            }
        ))
        self.assertEqual(routes.get("/api/prompt-config", {}, {}), (
            400,
            {
                "ok": False,
                "error": "invalid user",
                "error_code": "invalid_prompt_user",
            },
        ))

    def test_post_routes_use_injected_services(self) -> None:
        self.assertEqual(self.routes.post(
            "/api/config", {"bridges": {"codex": {"enabled": True}}}, "alice",
        ), (200, {"ok": True, "bridges": {"codex": {"adapter": "codex"}}}))
        self.assertEqual(self.routes.post(
            "/api/prompt-config", {"modes": {}}, "alice",
        ), (200, {"ok": True, "saved": True, "user": "alice"}))
        self.assertEqual(self.routes.post(
            "/api/prompt-preview", {"modes": {}}, "alice",
        ), (200, {"ok": True, "saved": True, "user": "alice"}))
        self.assertEqual(self.calls[0], ("save_bridges", {"codex": {"enabled": True}}))
        self.assertEqual(self.calls[1][0], "save_prompt")
        self.assertEqual(self.calls[2][0], "preview_prompt")


if __name__ == "__main__":
    unittest.main()
