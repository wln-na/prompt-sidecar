"""Bridge configuration validation and public projection."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from bridges.contracts import BridgeAuthError, ModelSelectionConfig, SessionBridge


DEFAULT_MODEL_SELECTION: ModelSelectionConfig = {
    "mode": "bridge_default",
    "model_id": "",
}

CONFIG_STRING_FIELDS = (
    "acp_cwd",
    "adapter",
    "label",
    "transport",
    "surface",
    "session_binding",
    "home",
    "sessions_dir",
    "workspace_storage",
    "projects_dir",
    "sessions_root",
    "app_name",
    "session_registry",
    "db_path",
    "script",
    "organization_id",
    "repo",
    "api_version",
    "bin",
    "endpoint",
    "auth_ref",
    "bridge_url",
    "token_file",
)

PUBLIC_BRIDGE_FIELDS = {
    "acp_cwd",
    "enabled",
    "adapter",
    "label",
    "transport",
    "surface",
    "session_binding",
    "read_only",
    "timeout_ms",
    "retry_count",
    "model_selection",
    "home",
    "sessions_dir",
    "workspace_storage",
    "projects_dir",
    "sessions_root",
    "app_name",
    "session_registry",
    "db_path",
    "script",
    "organization_id",
    "repo",
    "api_version",
    "bin",
    "endpoint",
    "auth_ref",
    "bridge_url",
    "token_file",
}


def public_bridge_config(config: dict[str, Any]) -> dict[str, Any]:
    """Return only fields safe to expose to the local UI."""
    entry = {key: value for key, value in config.items() if key in PUBLIC_BRIDGE_FIELDS}
    endpoint = str(entry.get("endpoint") or "")
    if endpoint:
        try:
            parts = urlsplit(endpoint)
            safe_netloc = parts.hostname or ""
            if parts.port:
                safe_netloc += f":{parts.port}"
            entry["endpoint"] = urlunsplit((parts.scheme, safe_netloc, parts.path, "", ""))
        except ValueError:
            entry["endpoint"] = ""
    return entry


def bridge_timeout_seconds(config: dict[str, Any], default_ms: int = 30000) -> float:
    try:
        timeout_ms = int(config.get("timeout_ms") or default_ms)
    except (TypeError, ValueError):
        timeout_ms = default_ms
    return max(1.0, timeout_ms / 1000)


def bridge_retry_count(config: dict[str, Any], default: int = 1) -> int:
    try:
        retries = int(config.get("retry_count", default))
    except (TypeError, ValueError):
        retries = default
    return min(max(retries, 0), 5)


def bridge_token(
    config: dict[str, Any],
    default_ref: str = "",
    *,
    environ: Mapping[str, str] | None = None,
) -> str:
    ref = str(config.get("auth_ref", default_ref) or "").strip()
    if not ref:
        return ""
    token = (environ if environ is not None else os.environ).get(ref, "").strip()
    if not token:
        raise BridgeAuthError(f"缺少环境变量 {ref}；请先配置桥接鉴权。")
    return token


def strict_boolean(value: Any, source: str, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"bridge {source} {field} must be a boolean")
    return value


def strict_integer(value: Any, source: str, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"bridge {source} {field} must be an integer")
    return value


def sanitize_model_selection(
    value: Any,
    source: str,
    *,
    default_selection: ModelSelectionConfig | None = None,
) -> ModelSelectionConfig:
    if not isinstance(value, dict):
        raise ValueError(f"bridge {source} model_selection must be an object")
    mode = value.get("mode", "bridge_default")
    if mode not in {"bridge_default", "explicit"}:
        raise ValueError(
            f"bridge {source} model_selection.mode must be bridge_default or explicit"
        )
    model_id = value.get("model_id", "")
    if not isinstance(model_id, str):
        raise ValueError(f"bridge {source} model_selection.model_id must be a string")
    model_id = model_id.strip()
    if mode == "explicit" and not model_id:
        raise ValueError(f"bridge {source} model_selection.model_id is required")
    del default_selection
    return {"mode": mode, "model_id": model_id if mode == "explicit" else ""}


def configured_model_selection(
    config: dict[str, Any],
    source: str,
    *,
    default_selection: ModelSelectionConfig | None = None,
) -> ModelSelectionConfig:
    if "model_selection" not in config:
        return dict(default_selection or DEFAULT_MODEL_SELECTION)
    return sanitize_model_selection(
        config.get("model_selection"),
        source,
        default_selection=default_selection,
    )


def validate_model_selection(source: str, bridge: SessionBridge) -> ModelSelectionConfig:
    selection = configured_model_selection(bridge.config, source)
    capability = bridge.capabilities().get("model_selection")
    if not isinstance(capability, dict):
        raise ValueError(f"bridge {source} does not declare model_selection capability")
    mode = capability.get("mode")
    if mode not in {"dynamic", "fixed", "unsupported"}:
        raise ValueError(f"bridge {source} model_selection capability is invalid")
    if selection["mode"] == "explicit":
        if mode != "dynamic":
            raise ValueError(f"bridge {source} does not support model override")
        if not capability.get("allow_custom", False):
            allowed = {
                str(option.get("id", ""))
                for option in capability.get("options", [])
                if isinstance(option, dict)
            }
            if selection["model_id"] not in allowed:
                raise ValueError(
                    f"bridge {source} does not allow model {selection['model_id']}"
                )
    return selection


def model_plan_for_send(bridge: SessionBridge, source: str) -> tuple[str | None, str]:
    selection = validate_model_selection(source, bridge)
    capability = bridge.capabilities()["model_selection"]
    if selection["mode"] == "explicit":
        model_id = selection["model_id"]
        return model_id, model_id
    effective = (
        str(capability.get("default_model_id") or "")
        or str(capability.get("fixed_model_id") or "")
    )
    return None, effective


def sanitize_bridges(value: Any) -> dict[str, dict[str, Any]]:
    """Validate a client-supplied bridges mapping; empty strings mean 'use default'."""
    if not isinstance(value, dict):
        raise ValueError("bridges must be an object")
    cleaned: dict[str, dict[str, Any]] = {}
    for source, bridge in value.items():
        if not isinstance(source, str) or not source.strip():
            raise ValueError("bridge source names must be non-empty strings")
        if not isinstance(bridge, dict):
            raise ValueError(f"bridge {source} must be an object")
        entry: dict[str, Any] = {
            "enabled": strict_boolean(bridge.get("enabled", True), source, "enabled")
        }
        for field in CONFIG_STRING_FIELDS:
            if field not in bridge:
                continue
            text = str(bridge.get(field, "")).strip()
            if text or field == "auth_ref":
                entry[field] = text
        if "read_only" in bridge:
            entry["read_only"] = strict_boolean(
                bridge.get("read_only"), source, "read_only"
            )
        if "model_selection" in bridge:
            entry["model_selection"] = sanitize_model_selection(
                bridge.get("model_selection"),
                source,
            )
        if "timeout_ms" in bridge:
            timeout_ms = strict_integer(bridge.get("timeout_ms"), source, "timeout_ms")
            if timeout_ms > 0:
                entry["timeout_ms"] = timeout_ms
        if "retry_count" in bridge:
            retry_count = strict_integer(
                bridge.get("retry_count"), source, "retry_count"
            )
            if retry_count >= 0:
                entry["retry_count"] = retry_count
        cleaned[source.strip()] = entry
    return cleaned
