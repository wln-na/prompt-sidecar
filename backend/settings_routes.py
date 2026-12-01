"""Settings endpoints with explicit services, independent of the HTTP server."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


Payload = dict[str, Any]
Reply = tuple[int, Payload]


@dataclass(frozen=True)
class SettingsServices:
    """Application operations used by settings routes; no process-global lookup."""

    public_bridges: Callable[[], Payload]
    save_bridges: Callable[[Any], Any]
    resolve_user: Callable[[Mapping[str, str], dict[str, list[str]]], str]
    export_prompt: Callable[[str], str]
    prompt_config: Callable[[str], Payload]
    save_prompt: Callable[[Payload, str], Payload]
    import_prompt: Callable[[Payload, str], Payload]
    preview_prompt: Callable[[Payload, str], Payload]


class SettingsRoutes:
    """Return HTTP status and payload; the transport handles origin checks and I/O."""

    get_paths = frozenset({"/api/config", "/api/prompt-config", "/api/prompt-config/export"})
    post_paths = frozenset({
        "/api/config", "/api/prompt-config", "/api/prompt-config/import", "/api/prompt-preview",
    })

    def __init__(self, services: SettingsServices) -> None:
        self.services = services

    def get(
        self, path: str, headers: Mapping[str, str], query: dict[str, list[str]],
    ) -> Reply:
        services = self.services
        if path == "/api/config":
            return 200, {"ok": True, "bridges": services.public_bridges()}
        if path not in self.get_paths:
            raise ValueError(f"Unsupported settings route: {path}")
        try:
            user = services.resolve_user(headers, query)
        except ValueError as exc:
            return 400, {"ok": False, "error": str(exc), "error_code": "invalid_prompt_user"}
        try:
            if path == "/api/prompt-config/export":
                document = services.export_prompt(user)
                return 200, {"ok": True, "user_id": user, "document": document}
            payload = services.prompt_config(user)
        except (OSError, ValueError, RuntimeError) as exc:
            return 500, {
                "ok": False, "error": str(exc), "error_code": "prompt_config_unavailable",
            }
        return 200, {"ok": True, **payload}

    def post(self, path: str, body: Payload, user: str) -> Reply:
        services = self.services
        if path == "/api/config":
            services.save_bridges(body.get("bridges"))
            return 200, {"ok": True, "bridges": services.public_bridges()}
        operations = {
            "/api/prompt-config": services.save_prompt,
            "/api/prompt-config/import": services.import_prompt,
            "/api/prompt-preview": services.preview_prompt,
        }
        if path not in operations:
            raise ValueError(f"Unsupported settings route: {path}")
        return 200, {"ok": True, **operations[path](body, user)}
