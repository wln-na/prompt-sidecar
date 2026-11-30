#!/usr/bin/env python3
"""Local Prompt Sidecar server with explicit Codex thread binding."""

from __future__ import annotations

import argparse
import base64
import json
import ipaddress
import os
import re
import selectors
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import tomllib
import uuid
from collections.abc import Callable
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from bridges import (
    BRIDGE_REGISTRY,
    BridgeAuthError,
    BridgeCapabilities,
    BridgeSendRequest,
    BridgeHealth,
    BridgeUnavailableError,
    ContextPacket,
    ModelSelectionConfig,
    SendResult,
    SessionBridge,
    SessionRecord,
    dynamic_model_selection,
    empty_context_packet,
    fixed_model_selection,
    retag_context,
    retag_sessions,
    unsupported_model_selection,
)
from bridges.contracts import DiscoveredSkill, ProjectRuntime, SkillCatalogScope
from skill_catalog import SkillCatalogCache, SkillCatalogUnavailable, local_cwd, skill_entry
from skill_matching import PRESERVE_NAMED_SKILLS, SkillMatching
from draft_analysis import (
    DRAFT_ANALYSIS_CONTRACT,
    DRAFT_ANALYSIS_CONTRACT_VERSION,
    normalize_draft_analysis,
    unavailable_draft_analysis,
)
from context_runtime import build_runtime_context
from memory_context import build_memory_context
from claude_rule_loads import load_records as load_claude_rule_records
from project_space import (
    append_project_uses,
    model_evidence,
    prepare_preview,
    project_fingerprint,
    resolve_project_space,
)
from prompt_profiles import (
    DEFAULT_PROMPT_USER,
    export_prompt_document,
    imported_prompt_overrides,
    normalize_prompt_user,
    prompt_profile_path,
    read_prompt_profile,
    resolve_prompt_user,
    write_prompt_profile,
)
from prompt_templates import BUILTIN_MODE_TEMPLATES, BUILTIN_STYLE_TEMPLATES
from turn_continuation import NextStepError, TurnContinuation
from orchestrator_service import OrchestratorService
from orchestrator_store import OrchestratorStore, StateConflict
from worktree_manager import WorktreeError
from continuation_store import ContinuationStore
from bridges.contracts import TurnSnapshot, empty_turn_snapshot
from codex_turns import read_codex_turns
from dsh_turns import read_dsh_turns


APP_ROOT = Path(__file__).resolve().parents[1]
CODEX_HOME = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
STATE_DB = CODEX_HOME / "state_5.sqlite"
GLOBAL_STATE = CODEX_HOME / ".codex-global-state.json"
SIDECAR_URL_MARKER = "127.0.0.1:9876"
DEFAULT_POLISH_PROVIDER = "openai"
DEFAULT_POLISH_MODEL = "gpt-5.2"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
CLAUDE_DESKTOP_SESSIONS_ROOT = (
    Path.home()
    / "Library"
    / "Application Support"
    / "Claude-3p"
    / "local-agent-mode-sessions"
)
APP_VERSION = "0.4.0"
CODEX_BIN = os.environ.get("CODEX_BIN") or shutil.which("codex") or ""
SKILL_CATALOGS = SkillCatalogCache()
ALLOWED_MODES = set(BUILTIN_MODE_TEMPLATES)
ALLOWED_OUTPUT_STYLES = {"concise", "standard", "detailed"}
ALLOWED_SEND_MODES = {"queue", "steer"}
CONTINUATION_STATUSES = {
    "ready",
    "in_progress",
    "blocked",
    "needs_user_decision",
    "completed",
    "insufficient_context",
}
CONTINUATION_DECISION_TYPES = {
    "ordinary_implementation",
    "goal_conflict",
    "scope_expansion",
    "production_or_destructive",
    "permission_or_secret",
    "external_message",
    "insufficient_context",
    "explicit_human_gate",
}
HUMAN_DECISION_TYPES = {
    "goal_conflict",
    "scope_expansion",
    "production_or_destructive",
    "permission_or_secret",
    "external_message",
    "insufficient_context",
    "explicit_human_gate",
}
DEFAULT_OUTPUT_STRUCTURE = ["结论", "变更", "验证", "限制", "下一步"]
DEFAULT_PROMPT_SELECTION = {
    "mode": "quick",
    "style": "concise",
    "output_structure": DEFAULT_OUTPUT_STRUCTURE,
}
PROMPT_CONFIG_MAX_CHARS = 8_000
AGENT_EXECUTION_PROTOCOL = """Agent 执行协议：
1. 当前执行 Agent 是任务总指挥，负责理解目标、组织执行、统一决策和最终交付。
2. 使用当前运行时实际提供的规划、任务拆分、委派、子 Agent 和独立会话能力，
   不假定特定产品或接口存在。
3. 先确认任务目标、当前现状、约束、完成条件和可验证证据，再开始执行。
4. 将任务拆分为可独立执行的子任务；对可并行的子任务，在运行时支持时分派处理，
   否则按依赖顺序执行。
5. 使用多个 Agent 或会话时，通过当前运行时可用的通信方式传递上下文、同步进度、
   收集结果、处理阻塞并避免重复工作。
6. 主 Agent 负责统一决策、合并结果、解决冲突，并对最终结果负责。
7. 普通方案选择、任务拆分、执行顺序、实现细节和验证方式由主 Agent 自主决定，
   不要因为这些事项逐项询问用户。
8. 持续执行，直到完成条件满足；验证失败时，在原任务范围内继续修复和验证。
9. 对工具、MCP、权限、审批和沙箱遵守当前运行时的实际边界；资源或权限不足时，
   明确报告阻塞原因和已经完成的部分。
10. 最后报告实际完成内容、验证结果、失败项和遗留问题。

只有以下情况才请求人类决策：
- 用户目标存在互相冲突的解释；
- 需要扩大原始任务范围；
- 需要删除、发布、部署或修改生产环境；
- 需要新增权限、使用秘密或向外部系统发送消息；
- 当前信息不足以判断业务目标或完成条件。"""
MAX_BODY_BYTES = 1_000_000
MAX_CONTEXT_CHARS = 18_000
MAX_MESSAGES = 18
RECENT_DIALOGUE_LIMIT = 6
RECENT_DIALOGUE_TEXT_CHARS = 600
MAX_OUTPUT_TOKENS = 1_600
class RequestError(RuntimeError):
    def __init__(self, code: str, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


CONFIG_PATH = APP_ROOT / "config" / "sidecar.config.json"
TURN_CONTINUATION = TurnContinuation(
    ContinuationStore(lambda: CONFIG_PATH.parent / "continuation.sqlite3")
)
ORCHESTRATOR_STORE = OrchestratorStore(TURN_CONTINUATION.store)
ORCHESTRATOR_SERVICE: OrchestratorService | None = None
CONFIG_EXAMPLE_PATH = APP_ROOT / "config" / "sidecar.config.example.json"
PROMPT_PROFILE_ROOT = CODEX_HOME / "prompt-sidecar" / "profiles"


try:  # Python 3.14+: standard-library zstd
    from compression import zstd as _zstd_stdlib

    def decompress_zstd(data: bytes) -> bytes:
        return _zstd_stdlib.decompress(data)

except ImportError:  # pragma: no cover - depends on interpreter version
    try:
        import io as _io
        import zstandard as _zstandard

        def decompress_zstd(data: bytes) -> bytes:
            reader = _zstandard.ZstdDecompressor().stream_reader(_io.BytesIO(data))
            return reader.read()

    except ImportError:
        decompress_zstd = None  # type: ignore[assignment]

DEFAULT_MODEL_SELECTION: ModelSelectionConfig = {
    "mode": "bridge_default",
    "model_id": "",
}

DEFAULT_SIDECAR_CONFIG: dict[str, Any] = {
    "panel": {
        "allowed_origins": [
            "https://wln-na.github.io",
            "https://app.promptsidecar.com",
        ],
    },
    "orchestrator": {
        "poll_interval_seconds": 1.0,
    },
    "bridges": {
        "codex": {
            "enabled": True,
            "adapter": "codex",
            "label": "Codex",
            "transport": "auto",
            "session_binding": "route",
            "read_only": False,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 30000,
            "retry_count": 1,
            "home": str(CODEX_HOME),
        },
        "dsh": {
            "enabled": True,
            "adapter": "dsh",
            "label": "DSH",
            "transport": "http",
            "session_binding": "explicit",
            "read_only": False,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 30000,
            "retry_count": 1,
            "home": str(Path.home() / ".dsh"),
            "sessions_dir": str(Path.home() / ".dsh" / "sessions"),
            "workspace_storage": str(Path.home() / ".dsh" / "storages" / "workspace.json"),
            "bridge_url": "http://127.0.0.1:8766",
            "token_file": str(Path.home() / ".dsh" / "prompt-sidecar-bridge.token"),
        },
        "claude": {
            "enabled": True,
            "adapter": "claude",
            "label": "Claude CLI",
            "transport": "cli",
            "session_binding": "explicit",
            "read_only": False,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 120000,
            "retry_count": 1,
            "home": str(Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")),
            "projects_dir": str(Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"),
            "bin": "claude",
        },
        "claude_desktop": {
            "enabled": True,
            "adapter": "claude_desktop",
            "label": "Claude 桌面 App",
            "transport": "local",
            "surface": "local_store",
            "session_binding": "explicit",
            "read_only": True,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 30000,
            "retry_count": 0,
            "home": str(CLAUDE_DESKTOP_SESSIONS_ROOT),
            "sessions_root": str(CLAUDE_DESKTOP_SESSIONS_ROOT),
        },
        "workbuddy_local": {
            "enabled": True,
            "adapter": "workbuddy",
            "label": "WorkBuddy Local",
            "transport": "local",
            "surface": "local",
            "session_binding": "explicit",
            "read_only": False,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 120000,
            "retry_count": 1,
            "home": str(Path.home() / ".workbuddy"),
            "db_path": str(Path.home() / ".workbuddy" / "workbuddy.db"),
            "projects_dir": str(Path.home() / ".workbuddy" / "projects"),
            "bridge_url": "http://127.0.0.1:8767",
            "token_file": str(Path.home() / ".workbuddy" / "prompt-sidecar-bridge.token"),
            "script": "",
        },
        "openclaw": {
            "enabled": False,
            "adapter": "openclaw",
            "label": "OpenClaw",
            "transport": "websocket",
            "surface": "gateway",
            "endpoint": "ws://127.0.0.1:18789",
            "auth_ref": "OPENCLAW_GATEWAY_TOKEN",
            "session_binding": "explicit",
            "read_only": False,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 30000,
            "retry_count": 1,
        },
        "openhands": {
            "enabled": False,
            "adapter": "openhands",
            "label": "OpenHands",
            "transport": "http",
            "surface": "self_hosted",
            "endpoint": "http://127.0.0.1:3000",
            "auth_ref": "OPENHANDS_SESSION_API_KEY",
            "session_binding": "explicit",
            "read_only": False,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 30000,
            "retry_count": 1,
        },
        "cursor": {
            "enabled": False,
            "adapter": "cursor",
            "label": "Cursor Cloud",
            "transport": "http",
            "surface": "cloud",
            "endpoint": "https://api.cursor.com",
            "auth_ref": "CURSOR_API_KEY",
            "session_binding": "explicit",
            "read_only": False,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 60000,
            "retry_count": 1,
        },
        "copilot": {
            "enabled": False,
            "adapter": "copilot",
            "label": "GitHub Copilot Tasks",
            "transport": "http",
            "surface": "agent_tasks",
            "endpoint": "https://api.github.com",
            "auth_ref": "GITHUB_TOKEN",
            "session_binding": "explicit",
            "read_only": True,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 30000,
            "retry_count": 1,
        },
        "gemini": {
            "enabled": False,
            "adapter": "gemini",
            "label": "Gemini CLI",
            "transport": "cli",
            "surface": "cli",
            "home": str(Path.home() / ".gemini"),
            "sessions_dir": str(Path.home() / ".gemini" / "tmp"),
            "bin": "gemini",
            "session_binding": "explicit",
            "read_only": False,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 120000,
            "retry_count": 1,
        },
        "devin": {
            "enabled": False,
            "adapter": "devin",
            "label": "Devin",
            "transport": "http",
            "surface": "cloud",
            "endpoint": "https://api.devin.ai",
            "auth_ref": "DEVIN_API_KEY",
            "organization_id": "",
            "session_binding": "explicit",
            "read_only": False,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 60000,
            "retry_count": 1,
        },
        "doubao_work": {
            "enabled": False,
            "adapter": "doubao_mcp",
            "label": "豆包工作（只读 MCP）",
            "transport": "mcp",
            "surface": "mcp",
            "script": "",
            "session_binding": "explicit",
            "read_only": True,
            "model_selection": dict(DEFAULT_MODEL_SELECTION),
            "timeout_ms": 10000,
            "retry_count": 0,
        },
    }
}


def _deep_merge_config(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = json.loads(json.dumps(base))  # cheap deep copy
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge_config(merged[key], value)
        else:
            merged[key] = value
    return merged


def _read_sidecar_config() -> dict[str, Any]:
    """Read explicit settings without materializing default paths."""
    data: dict[str, Any] = {}
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
    return data if isinstance(data, dict) else {}


def _bridge_child_paths(adapter: str) -> dict[str, str]:
    return {
        "dsh": {
            "sessions_dir": "sessions",
            "workspace_storage": "storages/workspace.json",
            "token_file": "prompt-sidecar-bridge.token",
        },
        "claude": {"projects_dir": "projects"},
        "workbuddy": {
            "db_path": "workbuddy.db",
            "projects_dir": "projects",
            "token_file": "prompt-sidecar-bridge.token",
        },
        "gemini": {"sessions_dir": "tmp"},
        # Empty relative path means "same as home": the desktop session root
        # lives at <home>, which is the store directory itself.
        "claude_desktop": {"sessions_root": ""},
    }.get(adapter, {})


def _normalize_sidecar_paths(
    config: dict[str, Any], configured: dict[str, Any]
) -> dict[str, Any]:
    """Derive only omitted/empty child paths; explicit legacy paths always win."""
    config = json.loads(json.dumps(config))
    for source, bridge in config.get("bridges", {}).items():
        adapter = str(bridge.get("adapter") or source).strip()
        children = _bridge_child_paths(adapter)
        if children:
            defaults = next(
                value for value in DEFAULT_SIDECAR_CONFIG["bridges"].values()
                if value.get("adapter") == adapter
            )
            home = Path(bridge.get("home") or defaults["home"]).expanduser()
            bridge["home"] = str(home)
            explicit = configured.get("bridges", {}).get(source, {})
            for field, relative in children.items():
                bridge[field] = explicit.get(field) or str(home / relative)
        for key, value in list(bridge.items()):
            if key == "acp_cwd":
                workbuddy_acp_cwd(bridge)
                continue
            if isinstance(value, str) and value.startswith("~"):
                bridge[key] = str(Path(value).expanduser())
    return config


def load_sidecar_config() -> dict[str, Any]:
    data = _read_sidecar_config()
    return _normalize_sidecar_paths(_deep_merge_config(DEFAULT_SIDECAR_CONFIG, data), data)


def _prompt_text(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if len(value) > PROMPT_CONFIG_MAX_CHARS:
        raise ValueError(f"{field} is too long")
    return value


def _legacy_prompt_overrides() -> dict[str, Any]:
    data = _read_sidecar_config().get("prompt_settings", {})
    if not isinstance(data, dict):
        return {}
    overrides = data.get("overrides", data)
    return json.loads(json.dumps(overrides)) if isinstance(overrides, dict) else {}


def _prompt_overrides(user: str = DEFAULT_PROMPT_USER) -> dict[str, Any]:
    user = normalize_prompt_user(user)
    profile = read_prompt_profile(PROMPT_PROFILE_ROOT, user)
    if profile is not None:
        return profile
    if user == DEFAULT_PROMPT_USER:
        return _legacy_prompt_overrides()
    return {}


def load_prompt_settings(user: str = DEFAULT_PROMPT_USER) -> dict[str, Any]:
    """Return built-ins, user overrides, effective templates and sources."""
    user = normalize_prompt_user(user)
    overrides = _prompt_overrides(user)
    modes = dict(BUILTIN_MODE_TEMPLATES)
    styles = dict(BUILTIN_STYLE_TEMPLATES)
    mode_overrides = overrides.get("modes", {})
    style_overrides = overrides.get("styles", {})
    if isinstance(mode_overrides, dict):
        for key in ALLOWED_MODES:
            value = mode_overrides.get(key)
            if isinstance(value, str) and len(value) <= PROMPT_CONFIG_MAX_CHARS:
                modes[key] = value
    if isinstance(style_overrides, dict):
        for key in ALLOWED_OUTPUT_STYLES:
            value = style_overrides.get(key)
            if isinstance(value, str) and len(value) <= PROMPT_CONFIG_MAX_CHARS:
                styles[key] = value
    preferences = overrides.get("general_preferences", "")
    if not isinstance(preferences, str) or len(preferences) > PROMPT_CONFIG_MAX_CHARS:
        preferences = ""
    defaults = json.loads(json.dumps(DEFAULT_PROMPT_SELECTION))
    configured_defaults = overrides.get("defaults", {})
    if isinstance(configured_defaults, dict):
        mode = configured_defaults.get("mode")
        style = configured_defaults.get("style")
        structure = configured_defaults.get("output_structure")
        if mode in ALLOWED_MODES:
            defaults["mode"] = mode
        if style in ALLOWED_OUTPUT_STYLES:
            defaults["style"] = style
        if isinstance(structure, (str, list)):
            defaults["output_structure"] = normalize_output_structure(structure)
    return {
        "builtins": {
            "modes": dict(BUILTIN_MODE_TEMPLATES),
            "styles": dict(BUILTIN_STYLE_TEMPLATES),
            "general_preferences": "",
            "defaults": json.loads(json.dumps(DEFAULT_PROMPT_SELECTION)),
        },
        "overrides": json.loads(json.dumps(overrides)),
        "effective": {
            "modes": modes,
            "styles": styles,
            "general_preferences": preferences,
            "defaults": defaults,
        },
        "sources": {
            "modes": {
                key: "custom" if modes[key] != BUILTIN_MODE_TEMPLATES[key] else "builtin"
                for key in BUILTIN_MODE_TEMPLATES
            },
            "styles": {
                key: "custom" if styles[key] != BUILTIN_STYLE_TEMPLATES[key] else "builtin"
                for key in BUILTIN_STYLE_TEMPLATES
            },
            "general_preferences": "custom" if preferences else "builtin",
            "defaults": {
                "mode": (
                    "custom"
                    if defaults["mode"] != DEFAULT_PROMPT_SELECTION["mode"]
                    else "builtin"
                ),
                "style": (
                    "custom"
                    if defaults["style"] != DEFAULT_PROMPT_SELECTION["style"]
                    else "builtin"
                ),
                "output_structure": (
                    "builtin"
                    if defaults["output_structure"] == DEFAULT_PROMPT_SELECTION["output_structure"]
                    else "custom"
                ),
            },
        },
        "user_id": user,
    }


def save_prompt_settings(
    payload: dict[str, Any],
    user: str = DEFAULT_PROMPT_USER,
) -> dict[str, Any]:
    """Persist only values that differ from built-ins in one user profile."""
    user = normalize_prompt_user(user)
    current = load_prompt_settings(user)["effective"]
    unknown_payload_keys = set(payload) - {
        "modes",
        "styles",
        "general_preferences",
        "defaults",
    }
    if unknown_payload_keys:
        raise ValueError("Unsupported prompt settings fields")
    raw_modes = payload.get("modes", {})
    raw_styles = payload.get("styles", {})
    if not isinstance(raw_modes, dict) or not isinstance(raw_styles, dict):
        raise ValueError("modes and styles must be objects")
    if set(raw_modes) - ALLOWED_MODES or set(raw_styles) - ALLOWED_OUTPUT_STYLES:
        raise ValueError("Unsupported prompt template key")
    modes = {**current["modes"], **raw_modes}
    styles = {**current["styles"], **raw_styles}
    effective_modes = {
        key: _prompt_text(modes.get(key, BUILTIN_MODE_TEMPLATES[key]), f"modes.{key}")
        for key in ALLOWED_MODES
    }
    effective_styles = {
        key: _prompt_text(styles.get(key, BUILTIN_STYLE_TEMPLATES[key]), f"styles.{key}")
        for key in ALLOWED_OUTPUT_STYLES
    }
    preferences = _prompt_text(
        payload.get("general_preferences", current["general_preferences"]),
        "general_preferences",
    )
    raw_defaults = payload.get("defaults", {})
    if not isinstance(raw_defaults, dict):
        raise ValueError("defaults must be an object")
    if set(raw_defaults) - {"mode", "style", "output_structure"}:
        raise ValueError("Unsupported prompt default key")
    configured_defaults = {**current["defaults"], **raw_defaults}
    mode = configured_defaults.get("mode", DEFAULT_PROMPT_SELECTION["mode"])
    style = configured_defaults.get("style", DEFAULT_PROMPT_SELECTION["style"])
    if mode not in ALLOWED_MODES or style not in ALLOWED_OUTPUT_STYLES:
        raise ValueError("Unsupported prompt defaults")
    raw_structure = configured_defaults.get("output_structure")
    if not isinstance(raw_structure, (str, list)):
        raise ValueError("defaults.output_structure must be a string or list of strings")
    if isinstance(raw_structure, list) and not all(
        isinstance(item, str) for item in raw_structure
    ):
        raise ValueError("defaults.output_structure must contain only strings")
    structure = normalize_output_structure(raw_structure)
    stored: dict[str, Any] = {}
    mode_overrides = {
        key: value
        for key, value in effective_modes.items()
        if value != BUILTIN_MODE_TEMPLATES[key]
    }
    style_overrides = {
        key: value
        for key, value in effective_styles.items()
        if value != BUILTIN_STYLE_TEMPLATES[key]
    }
    if mode_overrides:
        stored["modes"] = mode_overrides
    if style_overrides:
        stored["styles"] = style_overrides
    if preferences:
        stored["general_preferences"] = preferences
    default_overrides: dict[str, Any] = {}
    if mode != DEFAULT_PROMPT_SELECTION["mode"]:
        default_overrides["mode"] = mode
    if style != DEFAULT_PROMPT_SELECTION["style"]:
        default_overrides["style"] = style
    if structure != DEFAULT_OUTPUT_STRUCTURE:
        default_overrides["output_structure"] = structure
    if default_overrides:
        stored["defaults"] = default_overrides
    try:
        write_prompt_profile(PROMPT_PROFILE_ROOT, user, stored)
    except OSError as exc:
        raise RuntimeError(f"无法写入用户提示词配置：{exc}") from exc
    return prompt_config_payload(user)


def export_prompt_settings(user: str = DEFAULT_PROMPT_USER) -> dict[str, Any]:
    user = normalize_prompt_user(user)
    return export_prompt_document(user, _prompt_overrides(user))


def import_prompt_settings(
    document: dict[str, Any],
    user: str = DEFAULT_PROMPT_USER,
) -> dict[str, Any]:
    user = normalize_prompt_user(user)
    overrides = imported_prompt_overrides(
        document,
        allowed_modes=ALLOWED_MODES,
        allowed_styles=ALLOWED_OUTPUT_STYLES,
        max_chars=PROMPT_CONFIG_MAX_CHARS,
    )
    effective = {
        "modes": {**BUILTIN_MODE_TEMPLATES, **overrides.get("modes", {})},
        "styles": {**BUILTIN_STYLE_TEMPLATES, **overrides.get("styles", {})},
        "general_preferences": overrides.get("general_preferences", ""),
        "defaults": {
            **DEFAULT_PROMPT_SELECTION,
            **overrides.get("defaults", {}),
        },
    }
    return save_prompt_settings(effective, user)


def prompt_rules_preview(settings: dict[str, Any]) -> str:
    effective = settings["effective"]
    defaults = effective["defaults"]
    preferences = effective["general_preferences"].strip() or "（未配置通用偏好）"
    return (
        f"默认模式：{defaults['mode']}\n"
        f"默认风格：{defaults['style']}\n"
        f"默认结构：{'、'.join(defaults['output_structure'])}\n\n"
        f"模式规则：{effective['modes'][defaults['mode']]}\n\n"
        f"风格规则：{effective['styles'][defaults['style']]}\n\n"
        f"通用偏好：{preferences}"
    )


def prompt_config_payload(user: str = DEFAULT_PROMPT_USER) -> dict[str, Any]:
    settings = load_prompt_settings(user)
    return {**settings, "preview": prompt_rules_preview(settings)}


def prompt_preview_payload(
    payload: dict[str, Any],
    user: str = DEFAULT_PROMPT_USER,
) -> dict[str, Any]:
    """Preview a complete or partial prompt configuration without saving it."""
    user = normalize_prompt_user(user)
    current = load_prompt_settings(user)
    effective = current["effective"]
    modes = payload.get("modes", {})
    styles = payload.get("styles", {})
    defaults = payload.get("defaults", {})
    if not isinstance(modes, dict) or not isinstance(styles, dict) or not isinstance(defaults, dict):
        raise ValueError("modes, styles and defaults must be objects")
    merged = {
        "modes": {**effective["modes"], **modes},
        "styles": {**effective["styles"], **styles},
        "general_preferences": payload.get(
            "general_preferences", effective["general_preferences"]
        ),
        "defaults": {**effective["defaults"], **defaults},
    }
    if not isinstance(merged["general_preferences"], str):
        raise ValueError("general_preferences must be a string")
    if merged["defaults"]["mode"] not in ALLOWED_MODES:
        raise ValueError("Unsupported prompt default mode")
    if merged["defaults"]["style"] not in ALLOWED_OUTPUT_STYLES:
        raise ValueError("Unsupported prompt default style")
    raw_structure = merged["defaults"]["output_structure"]
    if not isinstance(raw_structure, (str, list)):
        raise ValueError("defaults.output_structure must be a string or list of strings")
    if isinstance(raw_structure, list) and not all(isinstance(item, str) for item in raw_structure):
        raise ValueError("defaults.output_structure must contain only strings")
    merged["defaults"]["output_structure"] = normalize_output_structure(raw_structure)
    return {
        "effective": merged,
        "preview": prompt_rules_preview({"effective": merged}),
        "user_id": user,
    }


def _normalized_origin(value: Any) -> str:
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


def panel_allowed_origins() -> set[str]:
    config = load_sidecar_config().get("panel", {})
    configured = config.get("allowed_origins", []) if isinstance(config, dict) else []
    values = configured if isinstance(configured, list) else [configured]
    environment = os.environ.get("PROMPT_SIDECAR_ALLOWED_ORIGINS", "")
    values.extend(environment.split(","))
    return {
        origin
        for origin in (_normalized_origin(value) for value in values)
        if origin
    }


def _sidecar_config_for_storage(
    config: dict[str, Any], configured: dict[str, Any]
) -> dict[str, Any]:
    """Keep path overrides in their original form without freezing derived paths."""
    stored = json.loads(json.dumps(config))
    for source, bridge in stored.get("bridges", {}).items():
        children = _bridge_child_paths(str(bridge.get("adapter") or source).strip())
        if not children:
            continue
        explicit = configured.get("bridges", {}).get(source, {})
        for field in ("home", *children):
            if explicit.get(field):
                bridge[field] = explicit[field]
            else:
                bridge.pop(field, None)
    return stored


def request_correlation_ids(
    body: dict[str, Any],
    headers: Any,
) -> tuple[str, str]:
    """Return stable request and correlation identifiers for headless API clients."""
    request_id = str(body.get("request_id") or headers.get("X-Request-ID") or "").strip()
    request_id = request_id or uuid.uuid4().hex
    correlation_id = str(
        body.get("correlation_id") or headers.get("X-Correlation-ID") or request_id
    ).strip()
    return request_id, correlation_id or request_id


def polish_request_metadata(
    body: dict[str, Any],
    headers: Any,
) -> dict[str, str]:
    request_id, correlation_id = request_correlation_ids(body, headers)
    return {"request_id": request_id, "correlation_id": correlation_id}


def load_codex_config() -> dict[str, Any]:
    config_path = CODEX_HOME / "config.toml"
    if not config_path.exists():
        return {}
    return tomllib.loads(config_path.read_text(encoding="utf-8"))


def load_runtime_config(
    provider_name: str = "",
    model_id: str = "",
) -> dict[str, str]:
    """Resolve one configured Codex provider/model pair for Sidecar model calls."""
    data = load_codex_config()
    selected_provider = provider_name.strip() or str(
        data.get("model_provider", DEFAULT_POLISH_PROVIDER)
    )
    providers = data.get("model_providers", {})
    provider = providers.get(selected_provider, {}) if isinstance(providers, dict) else {}
    if provider_name and (
        not isinstance(providers, dict) or selected_provider not in providers
    ):
        raise ValueError(f"未知的模型 Provider：{selected_provider}")
    provider = provider if isinstance(provider, dict) else {}
    base_url = str(provider.get("base_url", DEFAULT_OPENAI_BASE_URL))
    model = model_id.strip() or str(data.get("model", DEFAULT_POLISH_MODEL))
    token = _provider_token(provider, base_url)
    return {
        "base_url": base_url.rstrip("/"),
        "model": model,
        "provider": selected_provider,
        "token": token,
    }


def _provider_token(provider: dict[str, Any], base_url: str) -> str:
    """Resolve explicit credentials, limiting implicit OpenAI keys to its HTTPS origin."""
    token = str(provider.get("experimental_bearer_token", "")).strip()
    env_key = str(provider.get("env_key", "")).strip()
    if not token and env_key:
        token = os.environ.get(env_key, "").strip()
    if token:
        return token
    try:
        parsed = urlsplit(base_url)
        is_openai = (
            not any(char.isspace() or ord(char) < 32 for char in base_url)
            and parsed.scheme == "https"
            and parsed.hostname == "api.openai.com"
            and parsed.port in {None, 443}
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        is_openai = False
    return os.environ.get("OPENAI_API_KEY", "").strip() if is_openai else ""


def polish_provider_catalog() -> dict[str, Any]:
    data = load_codex_config()
    active_provider = str(data.get("model_provider", DEFAULT_POLISH_PROVIDER))
    active_model = str(data.get("model", DEFAULT_POLISH_MODEL))
    providers = data.get("model_providers", {})
    entries: list[dict[str, Any]] = []
    if isinstance(providers, dict):
        for name, value in providers.items():
            if not isinstance(value, dict):
                continue
            base_url = str(value.get("base_url", DEFAULT_OPENAI_BASE_URL)).rstrip("/")
            has_auth = bool(_provider_token(value, base_url))
            entries.append({
                "id": str(name),
                "label": str(name),
                "base_url": base_url,
                "active": str(name) == active_provider,
                "has_auth": has_auth,
            })
    if active_provider not in {item["id"] for item in entries}:
        entries.insert(0, {
            "id": active_provider,
            "label": active_provider,
            "base_url": DEFAULT_OPENAI_BASE_URL,
            "active": True,
            "has_auth": bool(os.environ.get("OPENAI_API_KEY", "").strip()),
        })
    return {
        "active_provider": active_provider,
        "active_model_id": active_model,
        "providers": entries,
    }


def normalize_provider_models(data: Any) -> list[dict[str, str]]:
    if isinstance(data, dict):
        items = data.get("data", data.get("models", []))
    else:
        items = data
    if not isinstance(items, list):
        return []
    models: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, str):
            model_id = item.strip()
            label = model_id
        elif isinstance(item, dict):
            model_id = str(item.get("id") or item.get("slug") or item.get("model") or "").strip()
            label = str(
                item.get("display_name")
                or item.get("displayName")
                or item.get("label")
                or model_id
            ).strip()
        else:
            continue
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        models.append({"id": model_id, "label": label or model_id})
    models.sort(key=lambda item: (item["id"].casefold(), item["id"]))
    return models


def list_polish_provider_models(provider_name: str) -> list[dict[str, str]]:
    runtime = load_runtime_config(provider_name=provider_name)
    if not runtime["token"]:
        raise BridgeAuthError(f"Provider {provider_name} 缺少可用认证。")
    request = Request(
        f"{runtime['base_url']}/models",
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {runtime['token']}",
        },
    )
    try:
        with build_opener(NoRequestRedirect()).open(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"Provider {provider_name} 的模型列表返回 HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Provider {provider_name} 的模型列表不可用：{exc}") from exc
    return normalize_provider_models(payload)

def request_path_without_query(target: str) -> str:
    return urlparse(target).path or "/"


def timestamp_text(value: Any) -> str:
    try:
        return datetime.fromtimestamp(int(value)).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return ""


def thread_row(row: tuple[Any, ...]) -> dict[str, Any]:
    thread_id, name, title, cwd, rollout_path, updated_at, recency_at, archived = row
    display_name = str(name or "").strip() or str(title or "").strip()
    return {
        "source": "codex",
        "session_id": str(thread_id),
        "title": display_name,
        "raw_title": str(title or ""),
        "cwd": str(cwd or ""),
        "rollout_path": str(rollout_path or ""),
        "updated_at": timestamp_text(updated_at),
        "recency_at": int(recency_at or 0),
        "archived": bool(archived),
    }


def query_thread(session_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    path = db_path or STATE_DB
    if not session_id or not path.exists():
        return None
    uri = f"file:{path}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        row = connection.execute(
            "SELECT id, name, title, cwd, rollout_path, updated_at, recency_at, archived "
            "FROM threads WHERE id = ?",
            (session_id,),
        ).fetchone()
    finally:
        connection.close()
    return thread_row(row) if row else None


def list_recent_threads(limit: int = 50, db_path: Path | None = None) -> list[dict[str, Any]]:
    path = db_path or STATE_DB
    if not path.exists():
        return []
    uri = f"file:{path}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        rows = connection.execute(
            "SELECT id, name, title, cwd, rollout_path, updated_at, recency_at, archived "
            "FROM threads WHERE archived = 0 "
            "ORDER BY recency_at DESC, updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        connection.close()
    return [thread_row(row) for row in rows]


def select_context_messages(
    messages: list[dict[str, str]],
) -> tuple[list[dict[str, str]], str]:
    selected: list[dict[str, str]] = []
    total_chars = 0
    context_messages = [
        message for message in messages
        if str(message.get("role", "")).strip().lower() not in {"system", "developer"}
    ]
    for message in reversed(context_messages[-MAX_MESSAGES * 2 :]):
        text = message["text"]
        if len(text) > 6_000:
            text = text[:6_000] + "\n[truncated]"
        role_label = {
            "user": "USER",
            "assistant": "ASSISTANT",
            "evidence": "TOOL_OR_VALIDATION",
        }.get(message["role"], message["role"].upper())
        block = f"{role_label}:\n{text}"
        if total_chars + len(block) > MAX_CONTEXT_CHARS and selected:
            break
        selected.append({"role": message["role"], "text": text})
        total_chars += len(block) + 2
    selected.reverse()
    context = "\n\n".join(
        f"{ {'user': 'USER', 'assistant': 'ASSISTANT', 'evidence': 'TOOL_OR_VALIDATION'}.get(item['role'], item['role'].upper())}:\n{item['text']}"
        for item in selected
    )
    return selected, context


def recent_dialogue(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    """Keep bounded user/assistant text even when the main context is evidence-heavy."""
    dialogue: list[dict[str, str]] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role", "")).strip().lower()
        if role not in {"user", "assistant"}:
            continue
        text = message.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        text = text.strip()
        if len(text) > RECENT_DIALOGUE_TEXT_CHARS:
            text = text[:RECENT_DIALOGUE_TEXT_CHARS - 1] + "…"
        dialogue.append({"role": role, "text": text})
    return dialogue[-RECENT_DIALOGUE_LIMIT:]


def dsh_model_candidate(event_type: str, data: Any) -> tuple[str, str]:
    """Read explicit main-session model evidence without using subagent metadata."""
    if not isinstance(data, dict):
        return "", ""
    if event_type == "assistant/message":
        message = data.get("message")
        source = message.get("source") if isinstance(message, dict) else None
        if isinstance(source, dict):
            model = source.get("model")
            if isinstance(model, str) and model.strip():
                return model, "assistant.message.source.model"
            replay = source.get("replayState")
            response = replay.get("response") if isinstance(replay, dict) else None
            model = response.get("model") if isinstance(response, dict) else None
            if isinstance(model, str) and model.strip():
                return model, "assistant.message.source.replayState.response.model"
    if event_type == "request/header":
        header = data.get("header")
        config = header.get("config") if isinstance(header, dict) else None
        model = config.get("model") if isinstance(config, dict) else None
        if isinstance(model, str) and model.strip():
            return model, "request.header.config.model"
    if event_type == "request/context":
        model = data.get("model")
        if isinstance(model, str) and model.strip():
            return model, "request.context.model"
    return "", ""


def dsh_model_timestamp(event_time: Any) -> str:
    if not isinstance(event_time, (int, float)):
        return ""
    seconds = event_time / 1000 if event_time > 100_000_000_000 else event_time
    return timestamp_text(seconds)


def parse_dsh_log(path: Path) -> dict[str, Any]:
    """Parse one DSH session.v4.jsonl.zstd log into header/title/messages."""
    header: dict[str, Any] = {}
    title = ""
    raw_title = ""
    messages: list[dict[str, str]] = []
    last_time_ms = 0
    model = model_observation()
    model_time_ms = -1
    for line in decompress_zstd(path.read_bytes()).decode("utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        event_type = str(record.get("type", ""))
        event_time = record.get("time")
        if isinstance(event_time, (int, float)):
            last_time_ms = max(last_time_ms, int(event_time))
        data = record.get("data")
        candidate_model, candidate_source = dsh_model_candidate(event_type, data)
        if candidate_model:
            candidate = model_observation(
                candidate_model,
                candidate_source,
                dsh_model_timestamp(event_time),
            )
            candidate_time = int(event_time) if isinstance(event_time, (int, float)) else last_time_ms
            if candidate["model_id"] and candidate_time >= model_time_ms:
                model = candidate
                model_time_ms = candidate_time
        if event_type == "session":
            source_record = data if isinstance(data, dict) else record
            header = {
                "session_id": str(record.get("id") or source_record.get("id") or path.parent.name),
                "cwd": str(source_record.get("cwd", "")),
                "created_at": int(source_record.get("createdAt") or 0),
            }
            continue
        if event_type == "session/title" and isinstance(data, dict):
            raw_title = str(data.get("title", "")).strip()
            continue
        if event_type == "user/message" and isinstance(data, dict):
            text = strip_injected_blocks(
                message_text({"content": data.get("content", [])})
            )
            if not text:
                continue
            if messages and messages[-1] == {"role": "user", "text": text}:
                continue
            messages.append({"role": "user", "text": text})
            continue
        if event_type == "assistant/message" and isinstance(data, dict):
            message = data.get("message")
            if not isinstance(message, dict):
                continue
            chunks = []
            for item in message.get("content", []):
                if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                    chunks.append(item["text"].strip())
            text = strip_injected_blocks("\n".join(chunk for chunk in chunks if chunk))
            if not text:
                continue
            if messages and messages[-1] == {"role": "assistant", "text": text}:
                continue
            messages.append({"role": "assistant", "text": text})
    if not header.get("session_id"):
        header["session_id"] = path.parent.name
    if not title:
        title = raw_title
    if not title:
        first_user = next((m["text"] for m in messages if m["role"] == "user"), "")
        title = first_user[:30] or "未命名会话"
    return {
        "session_id": header.get("session_id", path.parent.name),
        "title": title,
        "raw_title": raw_title,
        "cwd": header.get("cwd", ""),
        "created_at": header.get("created_at", 0),
        "last_time_ms": last_time_ms or int(path.stat().st_mtime * 1000),
        "messages": messages,
        **model,
    }


def dsh_workspace_slug(cwd: str) -> str:
    slug = cwd.replace("/", "-").strip("-")
    return f"--{slug}--"


def iter_dsh_session_dirs(sessions_dir: Path) -> list[Path]:
    if not sessions_dir.exists():
        return []
    found: list[Path] = []
    for workspace_dir in sessions_dir.iterdir():
        if not workspace_dir.is_dir():
            continue
        found.extend(child for child in workspace_dir.iterdir() if child.is_dir())
    return found


def dsh_archived_session_ids(workspace_storage: Path) -> set[str]:
    if not workspace_storage.exists():
        return set()
    try:
        data = json.loads(workspace_storage.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    archived = data.get("global", {}).get("archivedSessionIds", [])
    return {str(item) for item in archived if isinstance(item, str)}


def dsh_session_info(parsed: dict[str, Any], log_path: Path, archived: bool) -> dict[str, Any]:
    last_seconds = parsed["last_time_ms"] // 1000
    return {
        "source": "dsh",
        "session_id": parsed["session_id"],
        "title": parsed["title"],
        "raw_title": parsed["raw_title"],
        "cwd": parsed["cwd"],
        "log_path": str(log_path),
        "updated_at": timestamp_text(last_seconds),
        "recency_at": last_seconds,
        "archived": archived,
    }


def list_dsh_sessions(limit: int = 50, sessions_dir: Path | None = None, workspace_storage: Path | None = None) -> list[dict[str, Any]]:
    sessions_dir = sessions_dir or Path(DEFAULT_SIDECAR_CONFIG["bridges"]["dsh"]["sessions_dir"])
    workspace_storage = workspace_storage or Path(DEFAULT_SIDECAR_CONFIG["bridges"]["dsh"]["workspace_storage"])
    if decompress_zstd is None:
        return []
    candidates: list[tuple[float, Path]] = []
    for session_dir in iter_dsh_session_dirs(sessions_dir):
        log = session_dir / "session.v4.jsonl.zstd"
        if log.is_file():
            candidates.append((log.stat().st_mtime, log))
    candidates.sort(reverse=True)
    archived_ids = dsh_archived_session_ids(workspace_storage)
    sessions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for _, log in candidates:
        if len(sessions) >= limit:
            break
        try:
            parsed = parse_dsh_log(log)
        except (OSError, ValueError, RuntimeError):
            continue
        session_id = parsed["session_id"]
        if session_id in seen or session_id in archived_ids:
            continue
        seen.add(session_id)
        sessions.append(dsh_session_info(parsed, log, session_id in archived_ids))
    sessions.sort(key=lambda item: item["recency_at"], reverse=True)
    return sessions


def find_dsh_log(session_id: str, sessions_dir: Path) -> Path | None:
    if not session_id or not sessions_dir.exists():
        return None
    for workspace_dir in sessions_dir.iterdir():
        if not workspace_dir.is_dir():
            continue
        candidate = workspace_dir / session_id / "session.v4.jsonl.zstd"
        if candidate.is_file():
            return candidate
    return None


def build_dsh_context_packet(
    session_id: str,
    sessions_dir: Path | None = None,
    workspace_storage: Path | None = None,
) -> dict[str, Any]:
    sessions_dir = sessions_dir or Path(DEFAULT_SIDECAR_CONFIG["bridges"]["dsh"]["sessions_dir"])
    workspace_storage = workspace_storage or Path(DEFAULT_SIDECAR_CONFIG["bridges"]["dsh"]["workspace_storage"])
    if decompress_zstd is None:
        return {
            "available": False,
            "requires_binding": False,
            "binding_method": "dsh-file-log",
            "source": "dsh",
            "session_id": session_id,
            "session_title": "",
            "cwd": "",
            "updated_at": "",
            "messages": [],
            "context": "",
            "char_count": 0,
            "message_count": 0,
            "transcript_path": "",
            "error": "Python 3.14+（或 zstandard 包）才能解压 DSH 会话日志；DSH 桥已禁用。",
        }
    log = find_dsh_log(session_id, sessions_dir)
    if log is None:
        return {
            "available": False,
            "requires_binding": False,
            "binding_method": "dsh-file-log",
            "source": "dsh",
            "session_id": session_id,
            "session_title": "",
            "cwd": "",
            "updated_at": "",
            "messages": [],
            "context": "",
            "char_count": 0,
            "message_count": 0,
            "transcript_path": "",
            "error": "DSH 会话日志不存在或已清理。",
        }
    parsed = parse_dsh_log(log)
    archived_ids = dsh_archived_session_ids(workspace_storage)
    info = dsh_session_info(parsed, log, parsed["session_id"] in archived_ids)
    selected, context = select_context_messages(parsed["messages"])
    return {
        "available": bool(context),
        "requires_binding": False,
        "binding_method": "dsh-file-log",
        "source": "dsh",
        "session_id": info["session_id"],
        "session_title": info["title"],
        "cwd": info["cwd"],
        "updated_at": info["updated_at"],
        "messages": selected,
        "recent_dialogue": recent_dialogue(parsed["messages"]),
        "context": context,
        "char_count": len(context),
        "message_count": len(selected),
        "transcript_path": str(log),
        "model_id": parsed["model_id"],
        "model_source": parsed["model_source"],
        "model_timestamp": parsed["model_timestamp"],
        "error": "",
    }


def read_bridge_token(token_file: Path) -> str:
    try:
        return token_file.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def read_dsh_skill_catalog(session_id: str, bridge_url: str, token_file: Path,
                           timeout_ms: int) -> list[dict]:
    url = urlsplit(bridge_url)
    if (url.scheme not in {"http", "https"} or url.hostname not in {"127.0.0.1", "::1", "localhost"}
            or url.username is not None or url.query or url.fragment):
        raise SkillCatalogUnavailable("DSH 技能目录需要本机桥接")
    token = read_bridge_token(token_file)
    if not token:
        raise SkillCatalogUnavailable("DSH 桥接未配置，无法确认技能目录")
    request = Request(
        f"{bridge_url.rstrip('/')}/skills",
        data=json.dumps({"sessionId": session_id}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with build_opener(NoRequestRedirect()).open(request, timeout=max(1, timeout_ms / 1000)) as response:
            data = json.load(response)
    except HTTPError as error:
        if error.code in (404, 501):
            raise SkillCatalogUnavailable("当前 DSH 桥接或会话未提供技能目录") from error
        raise
    skills = data.get("skills") if isinstance(data, dict) and data.get("ok") else None
    if not isinstance(skills, list):
        raise ValueError("Invalid DSH skill response")
    return [skill for skill in skills if isinstance(skill, dict)]


def send_dsh_prompt(
    session_id: str,
    message: str,
    mode: str = "queue",
    bridge_url: str = "http://127.0.0.1:8766",
    token_file: Path | None = None,
    timeout_ms: int = 30000,
) -> dict[str, Any]:
    token_file = token_file or Path(DEFAULT_SIDECAR_CONFIG["bridges"]["dsh"]["token_file"])
    token = read_bridge_token(token_file)
    if not token:
        raise RuntimeError(
            "未找到 DSH bridge token。请确认 prompt-sidecar-bridge 插件已安装且 DeepSeek Harness 已重启。"
        )
    if mode not in ALLOWED_SEND_MODES:
        raise ValueError("Unsupported send mode")
    payload = json.dumps(
        {"sessionId": session_id, "message": message, "mode": mode},
        ensure_ascii=False,
    ).encode("utf-8")
    request = Request(
        f"{bridge_url.rstrip('/')}/prompt",
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with urlopen(request, timeout=max(1, timeout_ms / 1000)) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        if exc.code == 401:
            raise RuntimeError("DSH bridge 校验 token 失败，请重启插件后重试。") from exc
        if exc.code == 404:
            raise RuntimeError(f"DSH 会话不存在：{session_id}") from exc
        raise RuntimeError(f"DSH bridge 返回 HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(
            f"无法连接 DSH bridge 插件（{bridge_url}）。请确认插件已安装且 DeepSeek Harness 正在运行。"
        ) from exc
    if not data.get("ok"):
        raise RuntimeError(str(data.get("error", "DSH bridge 拒绝了请求。")))
    return {"accepted": True, "mode": mode}


def send_workbuddy_bridge_prompt(
    config: dict[str, Any],
    session_id: str,
    message: str,
    timeout_ms: int = 30000,
) -> dict[str, Any]:
    home = Path(config.get("home") or Path.home() / ".workbuddy")
    bridge_url = str(config.get("bridge_url") or "http://127.0.0.1:8767").rstrip("/")
    token_file = Path(config.get("token_file") or home / "prompt-sidecar-bridge.token")
    token = read_bridge_token(token_file)
    if not token:
        raise RuntimeError(
            "未找到 WorkBuddy bridge token。"
            "请确认 prompt-sidecar-workbuddy 扩展已安装并启动。"
        )
    payload = json.dumps(
        {"sessionId": session_id, "message": message, "mode": "queue"},
        ensure_ascii=False,
    ).encode("utf-8")
    request = Request(
        f"{bridge_url}/prompt",
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with urlopen(request, timeout=max(1, timeout_ms / 1000)) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:800]
        if exc.code == 401:
            raise RuntimeError(
                "WorkBuddy bridge token 校验失败，请重启 WorkBuddy 扩展后重试。"
            ) from exc
        if exc.code == 404:
            raise RuntimeError(f"WorkBuddy 会话不存在：{session_id}") from exc
        if exc.code == 409:
            raise RuntimeError("该 WorkBuddy 会话已有消息正在确认，请稍后重试。") from exc
        if exc.code == 504:
            raise RuntimeError(
                "WorkBuddy 原生发送已受理，但会话未在超时内进入运行状态。"
            ) from exc
        raise RuntimeError(f"WorkBuddy bridge 返回 HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(
            f"无法连接 WorkBuddy bridge（{bridge_url}）。"
            "请确认扩展已安装且 WorkBuddy 正在运行。"
        ) from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError("WorkBuddy bridge 返回了无效 JSON。") from exc
    if not data.get("ok") or not data.get("accepted"):
        raise RuntimeError(str(data.get("error", "WorkBuddy bridge 未确认消息进入运行状态。")))
    if data.get("mode") != "queue" or data.get("state") != "running":
        raise RuntimeError("WorkBuddy bridge 未确认 queue 消息进入运行状态。")
    return {
        "accepted": True,
        "mode": "queue",
        "conversation_id": str(data.get("conversationId") or session_id),
        "state": "running",
        "request_id": str(data.get("requestId") or ""),
    }


def probe_workbuddy_bridge(bridge_url: str = "http://127.0.0.1:8767") -> dict[str, Any]:
    try:
        with urlopen(f"{bridge_url.rstrip('/')}/health", timeout=2) as response:
            data = json.loads(response.read().decode("utf-8"))
        return {
            "ok": bool(data.get("ok") and data.get("ready")),
            "version": str(data.get("version", "")),
        }
    except (HTTPError, URLError, json.JSONDecodeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


def probe_dsh_bridge(bridge_url: str = "http://127.0.0.1:8766") -> dict[str, Any]:
    try:
        with urlopen(f"{bridge_url.rstrip('/')}/health", timeout=2) as response:
            data = json.loads(response.read().decode("utf-8"))
        return {"ok": bool(data.get("ok")), "version": str(data.get("version", ""))}
    except (HTTPError, URLError, json.JSONDecodeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}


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


def bridge_token(config: dict[str, Any], default_ref: str = "") -> str:
    ref = str(config.get("auth_ref", default_ref) or "").strip()
    if not ref:
        return ""
    token = os.environ.get(ref, "").strip()
    if not token:
        raise BridgeAuthError(f"缺少环境变量 {ref}；请先配置桥接鉴权。")
    return token


def retry_sleep(attempt: int) -> None:
    time.sleep(min(0.25 * (2 ** attempt), 2.0))


class NoRequestRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str,
                         headers: Any, newurl: str) -> None:
        raise RequestError("redirect_rejected", "请求不允许重定向", 502)


def request_json_with_retry(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout_seconds: float = 30,
    retry_count: int = 1,
    preserve_http_errors: bool = False,
    allow_redirects: bool = True,
) -> dict[str, Any]:
    """HTTP JSON helper with bounded retries and explicit auth failures."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request_headers = {"Accept": "application/json", **(headers or {})}
    if body is not None:
        request_headers["Content-Type"] = "application/json"
    last_error: Exception | None = None
    for attempt in range(retry_count + 1):
        request = Request(url, data=body, method=method, headers=request_headers)
        try:
            opener = urlopen if allow_redirects else build_opener(NoRequestRedirect()).open
            with opener(request, timeout=timeout_seconds) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if preserve_http_errors:
                raise
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            if exc.code in {401, 403}:
                raise BridgeAuthError(f"桥接鉴权失败：HTTP {exc.code} {detail}") from exc
            if exc.code not in {408, 429, 500, 502, 503, 504}:
                raise RuntimeError(f"桥接请求失败：HTTP {exc.code} {detail}") from exc
            last_error = exc
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            last_error = exc
        if attempt < retry_count:
            retry_sleep(attempt)
    raise BridgeUnavailableError(f"桥接暂时不可用：{last_error}") from last_error


def classify_cli_failure(prefix: str, detail: str) -> RuntimeError:
    message = detail.strip()[:800] or "unknown error"
    if re.search(r"\b(401|403)\b|unauthori[sz]ed|authentication|not logged in|login required", message, re.I):
        return BridgeAuthError(f"{prefix}鉴权失败：{message}")
    return RuntimeError(f"{prefix}失败：{message}")


def strict_boolean(value: Any, source: str, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"bridge {source} {field} must be a boolean")
    return value


def strict_integer(value: Any, source: str, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"bridge {source} {field} must be an integer")
    return value


def sanitize_model_selection(value: Any, source: str) -> ModelSelectionConfig:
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
    return {
        "mode": mode,
        "model_id": model_id if mode == "explicit" else "",
    }


def configured_model_selection(
    config: dict[str, Any],
    source: str,
) -> ModelSelectionConfig:
    if "model_selection" not in config:
        return dict(DEFAULT_MODEL_SELECTION)
    return sanitize_model_selection(config.get("model_selection"), source)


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
                raise ValueError(f"bridge {source} does not allow model {selection['model_id']}")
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


def verified_session_model(bridge: SessionBridge, session_id: str) -> dict[str, str]:
    """Return only model evidence exposed by the selected session transcript."""
    if not session_id:
        return model_observation()
    try:
        packet = bridge.build_context_packet(session_id)
    except Exception:
        return model_observation()
    return model_observation(
        packet.get("model_id"),
        packet.get("model_source", ""),
        packet.get("model_timestamp", ""),
    )


def _sanitize_bridges(value: Any) -> dict[str, dict[str, Any]]:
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
            entry["read_only"] = strict_boolean(bridge.get("read_only"), source, "read_only")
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
            retry_count = strict_integer(bridge.get("retry_count"), source, "retry_count")
            if retry_count >= 0:
                entry["retry_count"] = retry_count
        cleaned[source.strip()] = entry
    return cleaned


def save_sidecar_config(
    bridges: Any,
) -> dict[str, Any]:
    cleaned = _sanitize_bridges(bridges)
    if not cleaned:
        raise ValueError("bridges must contain at least one entry")
    override: dict[str, Any] = {"bridges": cleaned}
    configured = _deep_merge_config(_read_sidecar_config(), override)
    merged = _deep_merge_config(load_sidecar_config(), override)
    for source, supplied in bridges.items():
        source = source.strip()
        adapter = str(merged["bridges"][source].get("adapter") or source).strip()
        for field in _bridge_child_paths(adapter):
            if isinstance(supplied.get(field), str) and not supplied[field].strip():
                configured["bridges"][source][field] = ""
    merged = _normalize_sidecar_paths(merged, configured)
    for source, bridge_config in merged["bridges"].items():
        bridge = BRIDGE_REGISTRY.create(source, bridge_config)
        validate_model_selection(source, bridge)
    try:
        CONFIG_PATH.write_text(
            json.dumps(
                _sidecar_config_for_storage(merged, configured), ensure_ascii=False, indent=4
            ) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        raise RuntimeError(f"无法写入配置文件 {CONFIG_PATH}: {exc}") from exc
    return merged


def resolve_bridge(source: str | None = None) -> "SessionBridge":
    config = load_sidecar_config()
    bridges = config.get("bridges", {})
    wanted = (source or "codex").strip()
    bridge_config = bridges.get(wanted)
    if not isinstance(bridge_config, dict) or not bridge_config.get("enabled"):
        raise ValueError(f"未启用或未知的会话来源：{wanted or '(空)'}")
    bridge = BRIDGE_REGISTRY.create(wanted, bridge_config)
    validate_model_selection(wanted, bridge)
    return bridge


def get_orchestrator_service() -> OrchestratorService:
    global ORCHESTRATOR_SERVICE
    if ORCHESTRATOR_SERVICE is None:
        ORCHESTRATOR_SERVICE = OrchestratorService(
            ORCHESTRATOR_STORE,
            TURN_CONTINUATION.plans,
            resolve_bridge,
            worktree_root=APP_ROOT / ".local" / "orchestrator" / "worktrees",
        )
    return ORCHESTRATOR_SERVICE


class CodexBridge(SessionBridge):
    source = "codex"
    adapter = "codex"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.home = Path(config.get("home") or CODEX_HOME)
        self.transport = str(config.get("transport") or "auto").strip().lower()

    def project_runtime(self, packet: ContextPacket) -> ProjectRuntime:
        return {"adapter": self.adapter, "local": True, "home": self.home}

    def capabilities(self) -> BridgeCapabilities:
        can_send = bool(CODEX_BIN) and not bool(self.config.get("read_only", False))
        return {
            "list_sessions": True,
            "read_context": True,
            "send": can_send,
            "send_modes": ["queue"] if can_send else [],
            "context_mode": "full",
            "turn_continuation": {"analysis": True},
            "model_selection": fixed_model_selection(
                "current-thread",
                "当前会话模型",
                "Codex queue 固定使用当前线程的模型。",
            ),
            "session_creation": {
                "supported": can_send,
                "model_discovery": True,
            },
        }

    def health(self) -> BridgeHealth:
        if not CODEX_BIN:
            return {
                "available": False,
                "status": "unavailable",
                "message": "Codex executable not found.",
            }
        mode = "App Server list/read + CLI queue" if self.transport != "legacy" else "CLI legacy"
        return {"available": True, "status": "ready", "message": mode}

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        if self.transport != "legacy":
            try:
                return retag_sessions(
                    list_codex_app_server_threads(limit, codex_home=self.home),
                    self.source,
                )
            except (OSError, RuntimeError, ValueError):
                pass
        return retag_sessions(
            list_recent_threads(limit, db_path=self.home / "state_5.sqlite"),
            self.source,
        )

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        packet = build_context_packet(
            session_id=session_id,
            db_path=self.home / "state_5.sqlite",
            global_state_path=self.home / ".codex-global-state.json",
        )
        return retag_context(packet, self.source)

    def turn_scope(self) -> tuple[str, ...]:
        return (*super().turn_scope(), str(self.home.resolve()))

    def skill_catalog_target(self, packet: ContextPacket) -> tuple[SkillCatalogScope, str] | None:
        cwd = local_cwd(packet)
        return ("cwd", cwd) if cwd and self.transport != "legacy" else None

    def list_skills(self, target: str, *, refresh: bool) -> list[DiscoveredSkill]:
        with CodexAppServerClient(
            codex_home=self.home, timeout_ms=int(self.config.get("timeout_ms") or 10000),
        ) as client:
            result = client.request("skills/list", {"cwds": [target], "forceReload": refresh})
        rows = result.get("data")
        if not isinstance(rows, list):
            raise ValueError("Invalid Codex skill response")
        catalog = next((row for row in rows if isinstance(row, dict) and row.get("cwd") == target), {})
        skills = catalog.get("skills")
        if not isinstance(skills, list) or catalog.get("errors"):
            raise ValueError("Incomplete Codex skill catalog")
        entries = []
        for raw in skills:
            if not isinstance(raw, dict):
                continue
            source = str(raw.get("scope") or "")
            scope = {"repo": "project", "user": "platform", "system": "platform",
                     "admin": "platform", "plugin": "platform"}.get(source, "unknown")
            entry = skill_entry(raw, scope, source, raw.get("enabled"))
            if entry:
                entries.append(entry)
        return entries

    def read_turns(self, session_id: str) -> TurnSnapshot:
        thread = query_thread(session_id, db_path=self.home / "state_5.sqlite")
        if not thread or not thread["rollout_path"] or thread["archived"]:
            return empty_turn_snapshot()
        return read_codex_turns(Path(thread["rollout_path"]), session_id)

    def list_models(self, limit: int = 100) -> dict[str, Any]:
        return list_codex_models(
            limit=limit,
            timeout_ms=int(self.config.get("timeout_ms") or 10000),
            codex_home=self.home,
        )

    def create_session(
        self,
        model_id: str = "",
        cwd: str = "",
        title: str = "",
    ) -> dict[str, Any]:
        return create_codex_session(
            model_id=model_id,
            cwd=cwd,
            timeout_ms=int(self.config.get("timeout_ms") or 30000),
            codex_home=self.home,
            title=title,
        )

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        model_id = request.get("model_id") or None
        if self.config.get("read_only"):
            raise ValueError("当前 Codex 桥为只读模式。")
        if mode == "steer":
            raise ValueError("Codex 桥只支持 queue 发送。")
        if model_id:
            raise ValueError("Codex queue 不支持覆盖模型；请使用当前线程模型。")
        result = send_queued_message(
            session_id,
            message,
            db_path=self.home / "state_5.sqlite",
            codex_home=self.home,
            timeout_ms=int(self.config.get("timeout_ms") or 30000),
            resume=bool(request.get("resume")),
        )
        result["effective_model"] = "current-thread"
        result["accepted"] = bool(result.get("queue_id"))
        result["mode"] = "queue"
        result["delivery"] = "queued" if result["accepted"] else "rejected"
        if not result["accepted"]:
            result["stop_reason"] = "Codex queue returned no queue ID."
        return result


class DshBridge(SessionBridge):
    source = "dsh"
    adapter = "dsh"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.config = config
        self.sessions_dir = Path(config.get("sessions_dir") or Path.home() / ".dsh" / "sessions")
        self.workspace_storage = Path(
            config.get("workspace_storage") or Path.home() / ".dsh" / "storages" / "workspace.json"
        )

    def project_runtime(self, packet: ContextPacket) -> ProjectRuntime:
        return {"adapter": self.adapter, "local": True,
                "reason": "DSH 会话提供本机目录，原生规则加载记录尚未接入"}

    def capabilities(self) -> BridgeCapabilities:
        can_send = not bool(self.config.get("read_only", False))
        return {
            "list_sessions": True,
            "read_context": True,
            "send": can_send,
            "send_modes": ["queue", "steer"] if can_send else [],
            "context_mode": "full",
            "turn_continuation": {"analysis": True},
            "model_selection": fixed_model_selection(
                "session-default",
                "会话默认模型",
                "当前桥接只能跟随会话模型。",
            ),
        }

    def health(self) -> BridgeHealth:
        probe = probe_dsh_bridge(str(self.config.get("bridge_url") or "http://127.0.0.1:8766"))
        if probe.get("ok"):
            return {"available": True, "status": "ready", "message": str(probe.get("version") or "")}
        return {
            "available": False,
            "status": "unavailable",
            "message": str(probe.get("error") or "DSH bridge plugin is not running."),
        }

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        return retag_sessions(
            list_dsh_sessions(
                limit,
                sessions_dir=self.sessions_dir,
                workspace_storage=self.workspace_storage,
            ),
            self.source,
        )

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        if not session_id:
            return empty_context_packet(
                self.source,
                "请从会话列表中选择一个 DSH 会话。",
                requires_binding=True,
            )
        return retag_context(
            build_dsh_context_packet(
                session_id,
                sessions_dir=self.sessions_dir,
                workspace_storage=self.workspace_storage,
            ),
            self.source,
        )

    def turn_scope(self) -> tuple[str, ...]:
        return (
            *super().turn_scope(), str(self.sessions_dir.resolve()),
            str(self.workspace_storage.resolve()),
        )

    def skill_catalog_target(self, packet: ContextPacket) -> tuple[SkillCatalogScope, str] | None:
        session_id = packet.get("session_id", "")
        if re.fullmatch(r"[A-Za-z0-9_-]{1,200}", session_id) and packet.get("cwd"):
            return "session", session_id
        return None

    def skill_catalog_namespace(self) -> tuple[str, ...]:
        return (*self.turn_scope(), str(self.config.get("bridge_url") or "127.0.0.1:8766"),
                str(self.config.get("token_file") or ""))

    def list_skills(self, target: str, *, refresh: bool) -> list[DiscoveredSkill]:
        skills = read_dsh_skill_catalog(
            target, str(self.config.get("bridge_url") or "http://127.0.0.1:8766"),
            Path(self.config.get("token_file") or Path.home() / ".dsh/prompt-sidecar-bridge.token"),
            int(self.config.get("timeout_ms") or 10000),
        )
        return [entry for raw in skills if (entry := skill_entry(raw, "unknown", "DSH", True))]

    def read_turns(self, session_id: str) -> TurnSnapshot:
        # The session ID is a directory component and must never escape the session store.
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", session_id):
            return empty_turn_snapshot()
        if session_id in dsh_archived_session_ids(self.workspace_storage):
            return empty_turn_snapshot()
        log = find_dsh_log(session_id, self.sessions_dir)
        return read_dsh_turns(log, session_id) if log is not None else empty_turn_snapshot()

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        model_id = request.get("model_id") or None
        if self.config.get("read_only"):
            raise ValueError("当前 DSH 桥为只读模式。")
        result = send_dsh_prompt(
            session_id,
            message,
            mode=mode,
            bridge_url=str(self.config.get("bridge_url") or "http://127.0.0.1:8766"),
            token_file=Path(self.config.get("token_file") or Path.home() / ".dsh" / "prompt-sidecar-bridge.token"),
            timeout_ms=int(self.config.get("timeout_ms") or 30000),
        )
        result["effective_model"] = "session-default"
        return result


class ClaudeBridge(SessionBridge):
    source = "claude"
    adapter = "claude"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.home = Path(config.get("home") or os.environ.get("CLAUDE_CONFIG_DIR")
                         or Path.home() / ".claude").expanduser()
        self.projects_dir = Path(config.get("projects_dir") or self.home / "projects")
        self.bin = str(config.get("bin") or "claude")
        self.read_only = bool(config.get("read_only", True))
        self.registry_path = claude_session_registry_path(
            str(config.get("session_registry") or "")
        )
        self.socket_timeout_ms = int(config.get("socket_timeout_ms") or 10000)

    def project_runtime(self, packet: ContextPacket) -> ProjectRuntime:
        return {"adapter": self.adapter, "local": True, "home": self.home,
                "version": packet.get("agent_version", ""),
                "loaded_rules": load_claude_rule_records(
                    self.home, packet.get("session_id", ""), packet.get("cwd", ""),
                    packet.get("transcript_path", ""),
                )}

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": True,
            "read_context": True,
            "send": not self.read_only,
            "send_modes": [] if self.read_only else ["queue"],
            "context_mode": "full",
            "model_selection": dynamic_model_selection(
                default_model_id="session-default",
                options=[
                    {"id": "fable", "label": "Fable"},
                    {"id": "opus", "label": "Opus"},
                    {"id": "sonnet", "label": "Sonnet"},
                ],
                allow_custom=True,
                reason="Claude Code CLI 支持 --model；留空时跟随会话默认模型。",
            ),
        }

    def health(self) -> BridgeHealth:
        binary = (
            shutil.which(self.bin)
            if not Path(self.bin).is_absolute()
            else Path(self.bin).exists()
        )
        if not binary:
            return {
                "available": False,
                "status": "unavailable",
                "message": "Claude executable not found.",
            }
        if not self.projects_dir.exists():
            return {
                "available": False,
                "status": "unavailable",
                "message": "Claude session directory not found.",
            }
        registered = len(read_claude_session_registry(self.registry_path))
        socket_note = (
            f"{registered} 个会话已登记 inbox socket，可直接投递。"
            if registered
            else "尚无会话登记 inbox socket；安装 prompt-sidecar-inbox 插件后可免权限投递。"
        )
        if self.read_only:
            return {
                "available": True,
                "status": "ready",
                "message": f"Local Claude Code sessions; read-only mode. {socket_note}",
            }
        return {
            "available": True,
            "status": "ready",
            "message": f"Local Claude Code sessions; queue send is enabled. {socket_note}",
        }

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        return retag_sessions(
            list_claude_sessions(limit, projects_dir=self.projects_dir),
            self.source,
        )

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        if not session_id:
            return empty_context_packet(
                self.source,
                "请从会话列表中选择一个 Claude Code 会话。",
                requires_binding=True,
            )
        return retag_context(
            build_claude_context_packet(session_id, projects_dir=self.projects_dir),
            self.source,
        )

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        model_id = request.get("model_id") or None
        if self.read_only:
            raise ValueError("当前 Claude Code 桥为只读模式。")
        if mode != "queue":
            raise ValueError("Claude Code 桥只支持 queue 发送。")
        # Prefer the session's inbox socket: it needs no OS permission and no CLI
        # subprocess, and it reaches the live session rather than resuming a copy.
        registry = read_claude_session_registry(self.registry_path).get(session_id, {})
        if str(registry.get("socket") or "").strip():
            try:
                result = send_claude_socket_message(
                    session_id,
                    message,
                    registry_path=self.registry_path,
                    timeout_ms=self.socket_timeout_ms,
                )
                result["effective_model"] = model_id or "session-default"
                return result
            except BridgeUnavailableError:
                # A dead socket usually means the session just exited; the CLI
                # resume below can still reach the transcript, so fall through.
                pass
        result = send_claude_message(
            session_id,
            message,
            projects_dir=self.projects_dir,
            binary=self.bin,
            timeout_ms=int(self.config.get("timeout_ms") or 120000),
            model_id=model_id,
        )
        result["effective_model"] = model_id or "session-default"
        return result


class WorkBuddyBridge(SessionBridge):
    source = "workbuddy_cloud"
    adapter = "workbuddy"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.endpoint = str(config.get("endpoint") or "https://www.workbuddy.cn").rstrip("/")
        self.auth_ref = str(config.get("auth_ref") or "WORKBUDDY_ACCESS_TOKEN").strip()
        self.surface = str(config.get("surface") or "cloud_task").strip()
        self.read_only = bool(config.get("read_only", True))
        self.timeout_ms = int(config.get("timeout_ms") or 120000)
        self.home = Path(config.get("home") or Path.home() / ".workbuddy")
        self.db_path = Path(config.get("db_path") or self.home / "workbuddy.db")
        self.projects_dir = Path(config.get("projects_dir") or self.home / "projects")
        self.bridge_url = str(config.get("bridge_url") or "http://127.0.0.1:8767").rstrip("/")
        self.token_file = Path(
            config.get("token_file") or self.home / "prompt-sidecar-bridge.token"
        )

    def project_runtime(self, packet: ContextPacket) -> ProjectRuntime:
        if self.surface != "local":
            return super().project_runtime(packet)
        return {"adapter": self.adapter, "local": True,
                "reason": "WorkBuddy 本地会话可提供工作目录，原生规则配置尚未接入"}

    def capabilities(self) -> BridgeCapabilities:
        if self.surface == "local":
            return {
                "list_sessions": True,
                "read_context": True,
                "send": not self.read_only,
                "send_modes": [] if self.read_only else ["queue"],
                "context_mode": "full",
                "model_selection": fixed_model_selection(
                    "session-default",
                    "会话默认模型",
                    "当前桥接只能跟随会话模型。",
                ),
            }
        return {
            "list_sessions": self.surface == "cloud_task",
            "read_context": True,
            "send": not self.read_only,
            "send_modes": [] if self.read_only else ["queue"],
            "context_mode": "best_effort",
            "model_selection": fixed_model_selection(
                "session-default",
                "会话默认模型",
                "当前桥接只能跟随会话模型。",
            ),
        }

    def health(self) -> BridgeHealth:
        if self.surface == "local":
            if not self.db_path.exists():
                return {
                    "available": False,
                    "status": "unavailable",
                    "message": "WorkBuddy 本地数据库不存在。",
                }
            if not read_bridge_token(self.token_file):
                return {
                    "available": False,
                    "status": "unavailable",
                    "message": "WorkBuddy bridge token 不存在；请重启 native bridge extension。",
                }
            probe = probe_workbuddy_bridge(self.bridge_url)
            if not probe.get("ok"):
                return {
                    "available": False,
                    "status": "unavailable",
                    "message": str(
                        probe.get("error")
                        or "WorkBuddy native bridge extension is not running."
                    ),
                }
            return {
                "available": True,
                "status": "ready",
                "message": f"WorkBuddy native bridge {probe.get('version') or ''}".strip(),
            }
        if self.surface != "cloud_task":
            return {
                "available": False,
                "status": "unverified",
                "message": "当前仅验证 WorkBuddy Cloud task 适配器。",
            }
        if not self.auth_ref or not os.environ.get(self.auth_ref, "").strip():
            return {
                "available": False,
                "status": "auth_missing",
                "message": (
                    f"请在环境变量 {self.auth_ref or '(空)'} 中提供 WorkBuddy access token。"
                ),
            }
        return {
            "available": None,
            "status": "configured",
            "message": "Token 已配置；Open API/ACP 尚未在当前视图中探测。",
        }

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        if self.surface == "local":
            return retag_sessions(
                list_workbuddy_local_sessions(self.db_path, self.projects_dir, limit=limit),
                self.source,
            )
        if self.surface != "cloud_task":
            raise ValueError("当前只启用了 WorkBuddy cloud_task 适配器。")
        return retag_sessions(
            list_workbuddy_tasks(self.config, limit=limit),
            self.source,
        )

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        if not session_id:
            return empty_context_packet(
                self.source,
                "请从会话列表中选择一个 WorkBuddy 云端任务。",
                requires_binding=True,
            )
        if self.surface == "local":
            return retag_context(
                build_workbuddy_local_context_packet(self.config, session_id),
                self.source,
            )
        return retag_context(
            build_workbuddy_context_packet(self.config, session_id),
            self.source,
        )

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        model_id = request.get("model_id") or None
        if self.read_only:
            raise ValueError("当前 WorkBuddy 桥为只读模式。")
        if mode != "queue":
            raise ValueError("WorkBuddy 桥只支持 queue 发送。")
        if self.surface == "local":
            result = send_workbuddy_bridge_prompt(
                {**self.config, "home": str(self.home), "token_file": str(self.token_file)},
                session_id,
                message,
                timeout_ms=self.timeout_ms,
            )
        else:
            result = send_workbuddy_prompt(self.config, session_id, message)
        result["effective_model"] = "session-default"
        return result


def parse_bridge_timestamp(value: Any) -> int:
    if isinstance(value, (int, float)):
        number = int(value)
        return number // 1000 if number > 10_000_000_000 else number
    if isinstance(value, str) and value:
        try:
            return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
        except ValueError:
            return 0
    return 0


def extract_message_text(value: Any) -> str:
    if isinstance(value, str):
        return strip_injected_blocks(value)
    if isinstance(value, list):
        chunks = [extract_message_text(item) for item in value]
        return "\n".join(chunk for chunk in chunks if chunk).strip()
    if isinstance(value, dict):
        for key in ("text", "content", "message", "body"):
            if key in value:
                text = extract_message_text(value[key])
                if text:
                    return text
    return ""


def openclaw_rpc(
    config: dict[str, Any],
    method: str,
    params: dict[str, Any],
    *,
    timeout_seconds: float | None = None,
    retry_count: int | None = None,
) -> dict[str, Any]:
    try:
        from websockets.sync.client import connect
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise BridgeUnavailableError("缺少 websockets 依赖；请安装 websockets。") from exc
    endpoint = str(config.get("endpoint") or "ws://127.0.0.1:18789").strip()
    if not endpoint:
        raise BridgeUnavailableError("未配置 OpenClaw Gateway endpoint。")
    token = bridge_token(config, "OPENCLAW_GATEWAY_TOKEN")
    timeout = timeout_seconds or bridge_timeout_seconds(config)
    retries = bridge_retry_count(config) if retry_count is None else max(0, retry_count)
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            with connect(endpoint, open_timeout=timeout, close_timeout=timeout, max_size=None) as ws:
                challenge = None
                try:
                    first = json.loads(ws.recv(timeout=min(0.5, timeout)))
                    if isinstance(first, dict) and first.get("event") == "connect.challenge":
                        challenge = first.get("payload") or {}
                except TimeoutError:
                    pass
                connect_id = f"connect-{uuid.uuid4().hex}"
                auth_params: dict[str, Any] = {}
                if token:
                    auth_params["token"] = token
                connect_params: dict[str, Any] = {
                    "minProtocol": 4,
                    "maxProtocol": 4,
                    "client": {
                        "id": "prompt-sidecar",
                        "version": "0.4.0",
                        "platform": "macos",
                        "mode": "operator",
                    },
                    "role": "operator",
                    "scopes": ["operator.read", "operator.write"],
                    "auth": auth_params,
                    "locale": "zh-CN",
                    "userAgent": "prompt-sidecar/0.4.0",
                }
                if isinstance(challenge, dict) and challenge.get("nonce"):
                    connect_params["challenge"] = challenge.get("nonce")
                ws.send(json.dumps({"type": "req", "id": connect_id, "method": "connect", "params": connect_params}))
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    response = json.loads(ws.recv(timeout=max(0.1, deadline - time.monotonic())))
                    if response.get("type") != "res" or response.get("id") != connect_id:
                        continue
                    if not response.get("ok"):
                        error = response.get("error") or {}
                        message = str(error.get("message") or error.get("code") or "Gateway 拒绝连接")
                        if re.search(r"auth|unauthori|pair|forbidden|scope", message, re.I):
                            raise BridgeAuthError(f"OpenClaw 鉴权失败：{message}")
                        raise BridgeUnavailableError(f"OpenClaw 连接失败：{message}")
                    request_id = f"rpc-{uuid.uuid4().hex}"
                    ws.send(json.dumps({"type": "req", "id": request_id, "method": method, "params": params}))
                    deadline = time.monotonic() + timeout
                    while time.monotonic() < deadline:
                        payload = json.loads(ws.recv(timeout=max(0.1, deadline - time.monotonic())))
                        if payload.get("type") != "res" or payload.get("id") != request_id:
                            continue
                        if not payload.get("ok"):
                            error = payload.get("error") or {}
                            message = str(error.get("message") or error.get("code") or "RPC 失败")
                            if re.search(r"auth|unauthori|forbidden|scope", message, re.I):
                                raise BridgeAuthError(f"OpenClaw 鉴权失败：{message}")
                            raise RuntimeError(f"OpenClaw RPC 失败：{message}")
                        result = payload.get("payload") or {}
                        return result if isinstance(result, dict) else {"value": result}
                raise BridgeUnavailableError("OpenClaw RPC 等待响应超时。")
        except (BridgeAuthError,):
            raise
        except Exception as exc:  # websocket libraries expose several transport exceptions
            last_error = exc
            text = str(exc)
            if re.search(r"401|403|unauthori|forbidden|auth", text, re.I):
                raise BridgeAuthError(f"OpenClaw 鉴权失败：{text[:500]}") from exc
            if attempt < retries:
                retry_sleep(attempt)
    raise BridgeUnavailableError(f"OpenClaw Gateway 不可用：{last_error}") from last_error


def openclaw_session_row(row: dict[str, Any]) -> dict[str, Any]:
    session_key = str(row.get("sessionKey") or row.get("key") or row.get("sessionId") or row.get("id") or "")
    updated = parse_bridge_timestamp(row.get("recencyAt") or row.get("updatedAt") or row.get("lastActivityAt"))
    return {
        "source": "openclaw",
        "session_id": session_key,
        "native_session_id": str(row.get("sessionId") or row.get("id") or ""),
        "session_key": session_key,
        "title": str(row.get("displayName") or row.get("name") or row.get("title") or "OpenClaw 会话"),
        "cwd": str(row.get("cwd") or row.get("workspace") or row.get("workspaceDir") or ""),
        "updated_at": timestamp_text(updated),
        "recency_at": updated,
        "archived": bool(row.get("archived")),
        "status": str(row.get("status") or ""),
    }


def openclaw_items(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        for key in ("sessions", "items", "messages", "data", "events"):
            if isinstance(value.get(key), list):
                return [item for item in value[key] if isinstance(item, dict)]
    return []


def openclaw_context_messages(value: Any) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for item in openclaw_items(value):
        role = str(item.get("role") or item.get("source") or "").lower()
        if role in {"agent", "assistant", "bot"}:
            role = "assistant"
        elif role in {"human", "user"}:
            role = "user"
        else:
            continue
        text = extract_message_text(item.get("message") or item.get("content") or item.get("body") or item)
        if text:
            messages.append({"role": role, "text": text})
    return messages


class OpenClawBridge(SessionBridge):
    source = "openclaw"
    adapter = "openclaw"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.read_only = bool(config.get("read_only", True))

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": True,
            "read_context": True,
            "send": not self.read_only,
            "send_modes": [] if self.read_only else ["queue", "steer"],
            "context_mode": "full",
            "model_selection": fixed_model_selection(
                "session-default",
                "会话默认模型",
                "当前桥接只能跟随会话模型。",
            ),
        }

    def health(self) -> BridgeHealth:
        try:
            bridge_token(self.config, "OPENCLAW_GATEWAY_TOKEN")
            openclaw_rpc(
                self.config,
                "sessions.list",
                {"limit": 1},
                timeout_seconds=min(2.0, bridge_timeout_seconds(self.config)),
                retry_count=0,
            )
            return {"available": True, "status": "ready", "message": "OpenClaw Gateway 已连接。"}
        except BridgeAuthError as exc:
            return {"available": False, "status": "auth_missing", "message": str(exc)}
        except Exception as exc:
            return {"available": False, "status": "unavailable", "message": str(exc)}

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        result = openclaw_rpc(self.config, "sessions.list", {"limit": limit, "archived": False})
        return retag_sessions([openclaw_session_row(item) for item in openclaw_items(result)], self.source)

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        if not session_id:
            return empty_context_packet(self.source, "请从会话列表中选择一个 OpenClaw 会话。", requires_binding=True)
        result = openclaw_rpc(
            self.config,
            "chat.history",
            {"sessionKey": session_id, "limit": MAX_MESSAGES},
        )
        messages = openclaw_context_messages(result)
        selected, context = select_context_messages(messages)
        return {
            "available": bool(context),
            "requires_binding": False,
            "binding_method": "openclaw-chat-history",
            "source": self.source,
            "session_id": session_id,
            "session_title": session_id,
            "cwd": "",
            "updated_at": "",
            "messages": selected,
            "recent_dialogue": recent_dialogue(messages),
            "context": context,
            "char_count": len(context),
            "message_count": len(selected),
            "transcript_path": "",
            "error": "",
        }

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        model_id = request.get("model_id") or None
        if self.read_only:
            raise ValueError("当前 OpenClaw 桥为只读模式。")
        if mode not in {"queue", "steer"}:
            raise ValueError("OpenClaw 只支持 queue 或 steer。")
        queue_mode = "steer" if mode == "steer" else "followup"
        result = openclaw_rpc(
            self.config,
            "chat.send",
            {
                "sessionKey": session_id,
                "message": message,
                "idempotencyKey": uuid.uuid4().hex,
                "queueMode": queue_mode,
                "timeoutMs": int(self.config.get("timeout_ms") or 30000),
            },
        )
        return {
            "accepted": True,
            "mode": mode,
            "run_id": result.get("runId", ""),
            "result": result,
            "effective_model": "session-default",
        }


def openhands_headers(config: dict[str, Any]) -> dict[str, str]:
    token = bridge_token(config, "OPENHANDS_SESSION_API_KEY")
    return {"X-Session-API-Key": token} if token else {}


def openhands_request(
    config: dict[str, Any],
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    retry_count: int | None = None,
) -> dict[str, Any]:
    endpoint = str(config.get("endpoint") or "http://127.0.0.1:3000").rstrip("/")
    return request_json_with_retry(
        f"{endpoint}{path}",
        method=method,
        headers=openhands_headers(config),
        payload=payload,
        timeout_seconds=bridge_timeout_seconds(config),
        retry_count=bridge_retry_count(config) if retry_count is None else max(0, retry_count),
    )


def openhands_session_row(row: dict[str, Any]) -> dict[str, Any]:
    workspace = row.get("workspace") if isinstance(row.get("workspace"), dict) else {}
    updated = parse_bridge_timestamp(row.get("updated_at") or row.get("updatedAt") or row.get("created_at"))
    return {
        "source": "openhands",
        "session_id": str(row.get("id") or ""),
        "title": str(row.get("title") or row.get("name") or "OpenHands 会话"),
        "cwd": str(workspace.get("working_dir") or workspace.get("root") or workspace.get("path") or ""),
        "updated_at": timestamp_text(updated),
        "recency_at": updated,
        "status": str(row.get("execution_status") or row.get("status") or ""),
        "archived": False,
    }


def openhands_context_messages(value: Any) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = []
    for item in openclaw_items(value):
        kind = str(item.get("kind") or item.get("type") or "")
        if "Message" not in kind and "message" not in kind.lower():
            continue
        role = str(item.get("role") or item.get("source") or "").lower()
        if role in {"agent", "assistant"}:
            role = "assistant"
        elif role in {"user", "human"}:
            role = "user"
        else:
            continue
        text = extract_message_text(item.get("content") or item.get("message") or item)
        if text:
            messages.append({"role": role, "text": text})
    messages.reverse()
    return messages


class OpenHandsBridge(SessionBridge):
    source = "openhands"
    adapter = "openhands"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.read_only = bool(config.get("read_only", True))

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": True,
            "read_context": True,
            "send": not self.read_only,
            "send_modes": [] if self.read_only else ["queue"],
            "context_mode": "full",
            "model_selection": fixed_model_selection(
                "session-default",
                "会话默认模型",
                "当前桥接只能跟随会话模型。",
            ),
        }

    def health(self) -> BridgeHealth:
        try:
            result = openhands_request(self.config, "GET", "/api/conversations/search?limit=1")
            items = result.get("items", []) if isinstance(result, dict) else result
            return {"available": True, "status": "ready", "message": f"OpenHands 已连接，{len(items or [])} 个会话。"}
        except BridgeAuthError as exc:
            return {"available": False, "status": "auth_missing", "message": str(exc)}
        except Exception as exc:
            return {"available": False, "status": "unavailable", "message": str(exc)}

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        result = openhands_request(self.config, "GET", f"/api/conversations/search?limit={min(max(limit, 1), 100)}&sort_order=UPDATED_AT_DESC")
        items = result.get("items", []) if isinstance(result, dict) else result
        return retag_sessions(
            [openhands_session_row(item) for item in items or [] if isinstance(item, dict)],
            self.source,
        )

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        if not session_id:
            return empty_context_packet(self.source, "请从会话列表中选择一个 OpenHands 会话。", requires_binding=True)
        result = openhands_request(
            self.config,
            "GET",
            f"/api/conversations/{session_id}/events/search?limit={MAX_MESSAGES}&sort_order=TIMESTAMP_DESC",
        )
        messages = openhands_context_messages(result)
        selected, context = select_context_messages(messages)
        return {
            "available": bool(context),
            "requires_binding": False,
            "binding_method": "openhands-events",
            "source": self.source,
            "session_id": session_id,
            "session_title": session_id,
            "cwd": "",
            "updated_at": "",
            "messages": selected,
            "recent_dialogue": recent_dialogue(messages),
            "context": context,
            "char_count": len(context),
            "message_count": len(selected),
            "transcript_path": "",
            "error": "",
        }

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        model_id = request.get("model_id") or None
        if self.read_only:
            raise ValueError("当前 OpenHands 桥为只读模式。")
        if mode != "queue":
            raise ValueError("OpenHands 只支持 queue。")
        result = openhands_request(
            self.config,
            "POST",
            f"/api/conversations/{session_id}/events",
            payload={"role": "user", "content": [{"type": "text", "text": message}], "run": True},
            retry_count=0,
        )
        return {
            "accepted": bool(result.get("success", True)),
            "mode": "queue",
            "result": result,
            "effective_model": "session-default",
        }


def bearer_headers(config: dict[str, Any], default_ref: str) -> dict[str, str]:
    token = bridge_token(config, default_ref)
    return {"Authorization": f"Bearer {token}"} if token else {}


def cursor_request(
    config: dict[str, Any],
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    retry_count: int | None = None,
) -> dict[str, Any]:
    token = bridge_token(config, "CURSOR_API_KEY")
    encoded = base64.b64encode(f"{token}:".encode("utf-8")).decode("ascii")
    endpoint = str(config.get("endpoint") or "https://api.cursor.com").rstrip("/")
    return request_json_with_retry(
        f"{endpoint}{path}",
        method=method,
        headers={"Authorization": f"Basic {encoded}"},
        payload=payload,
        timeout_seconds=bridge_timeout_seconds(config, 60000),
        retry_count=bridge_retry_count(config) if retry_count is None else max(0, retry_count),
    )


def cursor_session_row(row: dict[str, Any]) -> dict[str, Any]:
    updated = parse_bridge_timestamp(row.get("updatedAt") or row.get("createdAt"))
    return {
        "source": "cursor",
        "session_id": str(row.get("id") or ""),
        "title": str(row.get("name") or "Cursor Cloud Agent"),
        "cwd": "",
        "updated_at": timestamp_text(updated),
        "recency_at": updated,
        "status": str(row.get("status") or ""),
        "url": str(row.get("url") or ""),
        "latest_run_id": str(row.get("latestRunId") or ""),
        "archived": str(row.get("status") or "").upper() == "ARCHIVED",
    }


class CursorBridge(SessionBridge):
    source = "cursor"
    adapter = "cursor"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.read_only = bool(config.get("read_only", True))

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": True,
            "read_context": True,
            "send": not self.read_only,
            "send_modes": [] if self.read_only else ["queue", "steer"],
            "context_mode": "best_effort",
            "model_selection": fixed_model_selection(
                "session-default",
                "会话默认模型",
                "当前桥接只能跟随会话模型。",
            ),
        }

    def health(self) -> BridgeHealth:
        try:
            result = cursor_request(self.config, "GET", "/v1/agents?limit=1")
            return {"available": True, "status": "ready", "message": f"Cursor Cloud Agents; {len(result.get('items', []))} 个 agent。"}
        except BridgeAuthError as exc:
            return {"available": False, "status": "auth_missing", "message": str(exc)}
        except Exception as exc:
            return {"available": False, "status": "unavailable", "message": str(exc)}

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        result = cursor_request(
            self.config,
            "GET",
            f"/v1/agents?limit={min(max(limit, 1), 100)}&includeArchived=false",
        )
        items = result.get("items", []) if isinstance(result, dict) else []
        return retag_sessions([cursor_session_row(item) for item in items if isinstance(item, dict)], self.source)

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        if not session_id:
            return empty_context_packet(self.source, "请从会话列表中选择一个 Cursor agent。", requires_binding=True)
        runs = cursor_request(self.config, "GET", f"/v1/agents/{session_id}/runs?limit=8")
        items = runs.get("items", []) if isinstance(runs, dict) else runs if isinstance(runs, list) else []
        messages: list[dict[str, str]] = []
        for item in reversed(items[:8]):
            run_id = item.get("id") if isinstance(item, dict) else None
            if not run_id:
                continue
            try:
                detail = cursor_request(self.config, "GET", f"/v1/agents/{session_id}/runs/{run_id}")
            except Exception:
                continue
            result_text = str(detail.get("result") or "").strip()
            if result_text:
                messages.append({"role": "assistant", "text": result_text})
        selected, context = select_context_messages(messages)
        return {
            "available": bool(context),
            "requires_binding": False,
            "binding_method": "cursor-cloud-runs",
            "source": self.source,
            "session_id": session_id,
            "session_title": session_id,
            "cwd": "",
            "updated_at": "",
            "messages": selected,
            "recent_dialogue": recent_dialogue(messages),
            "context": context,
            "char_count": len(context),
            "message_count": len(selected),
            "transcript_path": "",
            "error": "" if context else "Cursor API 未返回可读取的历史 run 结果。",
        }

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        model_id = request.get("model_id") or None
        if self.read_only:
            raise ValueError("当前 Cursor 桥为只读模式。")
        if mode not in {"queue", "steer"}:
            raise ValueError("Cursor 只支持 queue 或 steer。")
        payload: dict[str, Any] = {"prompt": {"text": message}}
        if mode == "steer":
            payload["delivery"] = "steer"
        result = cursor_request(
            self.config,
            "POST",
            f"/v1/agents/{session_id}/runs",
            payload,
            retry_count=0,
        )
        run = result.get("run") if isinstance(result, dict) else {}
        return {
            "accepted": True,
            "mode": mode,
            "run_id": str((run or {}).get("id") or result.get("runId") or ""),
            "delivery": str(result.get("delivery") or ""),
            "result": result,
            "effective_model": "session-default",
        }


def copilot_repo_from_task(task: dict[str, Any]) -> str:
    repository = task.get("repository") if isinstance(task.get("repository"), dict) else {}
    full_name = repository.get("full_name")
    if full_name:
        return str(full_name)
    for key in ("html_url", "url"):
        value = str(task.get(key) or "")
        match = re.search(r"github\.com/([^/]+/[^/]+)", value)
        if match:
            return match.group(1).removesuffix(".git")
        match = re.search(r"/repos/([^/]+/[^/]+)/", value)
        if match:
            return match.group(1)
    return ""


def copilot_task_session(task: dict[str, Any]) -> dict[str, Any]:
    task_id = str(task.get("id") or "")
    repo = copilot_repo_from_task(task)
    updated = parse_bridge_timestamp(task.get("updated_at") or task.get("created_at"))
    return {
        "source": "copilot",
        "session_id": f"{repo}#{task_id}" if repo else task_id,
        "native_session_id": task_id,
        "repo": repo,
        "title": str(task.get("name") or task.get("html_url") or "Copilot Agent Task"),
        "cwd": "",
        "updated_at": timestamp_text(updated),
        "recency_at": updated,
        "status": str(task.get("state") or ""),
        "archived": bool(task.get("archived_at")),
    }


class CopilotBridge(SessionBridge):
    source = "copilot"
    adapter = "copilot"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": True,
            "read_context": True,
            "send": False,
            "send_modes": [],
            "context_mode": "metadata",
            "model_selection": unsupported_model_selection(
                "Copilot Task 当前只读，不支持模型选择。",
            ),
        }

    def health(self) -> BridgeHealth:
        try:
            endpoint = str(self.config.get("endpoint") or "https://api.github.com").rstrip("/")
            api_version = str(self.config.get("api_version") or "2026-03-10")
            data = request_json_with_retry(
                f"{endpoint}/agents/tasks?per_page=1",
                headers={**bearer_headers(self.config, "GITHUB_TOKEN"), "X-GitHub-Api-Version": api_version},
                timeout_seconds=bridge_timeout_seconds(self.config),
                retry_count=bridge_retry_count(self.config),
            )
            return {"available": True, "status": "ready", "message": f"Copilot tasks; {len(data.get('tasks', []))} 个任务。"}
        except BridgeAuthError as exc:
            return {"available": False, "status": "auth_missing", "message": str(exc)}
        except Exception as exc:
            return {"available": False, "status": "unavailable", "message": str(exc)}

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        endpoint = str(self.config.get("endpoint") or "https://api.github.com").rstrip("/")
        api_version = str(self.config.get("api_version") or "2026-03-10")
        result = request_json_with_retry(
            f"{endpoint}/agents/tasks?per_page={min(max(limit, 1), 100)}&sort=updated_at&direction=desc",
            headers={**bearer_headers(self.config, "GITHUB_TOKEN"), "X-GitHub-Api-Version": api_version},
            timeout_seconds=bridge_timeout_seconds(self.config),
            retry_count=bridge_retry_count(self.config),
        )
        tasks = result.get("tasks", []) if isinstance(result, dict) else []
        return retag_sessions([copilot_task_session(item) for item in tasks if isinstance(item, dict)], self.source)

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        if not session_id:
            return empty_context_packet(self.source, "请从会话列表中选择一个 Copilot task。", requires_binding=True)
        repo, _, task_id = session_id.rpartition("#")
        if not repo or not task_id:
            return empty_context_packet(self.source, "Copilot task 缺少 repository 信息。")
        endpoint = str(self.config.get("endpoint") or "https://api.github.com").rstrip("/")
        api_version = str(self.config.get("api_version") or "2026-03-10")
        task = request_json_with_retry(
            f"{endpoint}/agents/repos/{repo}/tasks/{task_id}",
            headers={**bearer_headers(self.config, "GITHUB_TOKEN"), "X-GitHub-Api-Version": api_version},
            timeout_seconds=bridge_timeout_seconds(self.config),
            retry_count=bridge_retry_count(self.config),
        )
        text = (
            f"TASK: {task.get('name') or task_id}\n"
            f"STATE: {task.get('state') or ''}\n"
            f"REPO: {repo}\n"
            f"SESSION_COUNT: {task.get('session_count') or 0}"
        )
        return {
            "available": True,
            "requires_binding": False,
            "binding_method": "copilot-task-metadata",
            "source": self.source,
            "session_id": session_id,
            "session_title": str(task.get("name") or session_id),
            "cwd": "",
            "updated_at": str(task.get("updated_at") or ""),
            "messages": [{"role": "assistant", "text": text}],
            "context": text,
            "char_count": len(text),
            "message_count": 1,
            "transcript_path": "",
            "error": "Copilot task API 未公开会话消息历史；当前仅提供任务元数据。",
        }

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        model_id = request.get("model_id") or None
        raise ValueError("Copilot task API 不提供向已有任务注入消息的公开能力。")


def gemini_session_files(sessions_dir: Path) -> list[Path]:
    if not sessions_dir.exists():
        return []
    return [
        path for path in sessions_dir.rglob("*.json")
        if path.is_file() and "chats" in path.parts
    ]


def read_gemini_session(path: Path) -> tuple[list[dict[str, str]], dict[str, Any]]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    records: list[Any]
    try:
        loaded = json.loads(raw)
        records = loaded if isinstance(loaded, list) else [loaded]
    except json.JSONDecodeError:
        records = []
        for line in raw.splitlines():
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    messages: list[dict[str, str]] = []
    title = ""
    cwd = ""
    for record in records:
        if not isinstance(record, dict):
            continue
        title = str(record.get("title") or title)
        cwd = str(record.get("cwd") or cwd)
        nested = record.get("messages") or record.get("history") or record.get("conversation")
        if isinstance(nested, list):
            for item in nested:
                if isinstance(item, dict):
                    role = str(item.get("role") or item.get("type") or "").lower()
                    if role in {"model", "assistant", "gemini"}:
                        role = "assistant"
                    elif role in {"user", "human"}:
                        role = "user"
                    else:
                        continue
                    text = extract_message_text(item.get("content") or item.get("text") or item)
                    if text:
                        messages.append({"role": role, "text": text})
    return messages, {"session_id": path.stem, "title": title, "cwd": cwd}


class GeminiBridge(SessionBridge):
    source = "gemini"
    adapter = "gemini"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.home = Path(config.get("home") or Path.home() / ".gemini")
        self.sessions_dir = Path(config.get("sessions_dir") or self.home / "tmp")
        self.bin = str(config.get("bin") or "gemini")
        self.read_only = bool(config.get("read_only", True))

    def project_runtime(self, packet: ContextPacket) -> ProjectRuntime:
        return {"adapter": self.adapter, "local": True,
                "reason": "Gemini CLI 会话可能提供本机目录，原生规则配置尚未接入"}

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": True,
            "read_context": True,
            "send": not self.read_only,
            "send_modes": [] if self.read_only else ["queue"],
            "context_mode": "full",
            "model_selection": fixed_model_selection(
                "session-default",
                "会话默认模型",
                "当前桥接只能跟随会话模型。",
            ),
        }

    def health(self) -> BridgeHealth:
        if not shutil.which(self.bin):
            return {"available": False, "status": "unavailable", "message": "Gemini CLI 未安装。"}
        if not self.sessions_dir.exists():
            return {"available": False, "status": "unavailable", "message": "Gemini 会话目录不存在。"}
        return {"available": True, "status": "ready", "message": "Gemini CLI sessions ready."}

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        files = sorted(gemini_session_files(self.sessions_dir), key=lambda path: path.stat().st_mtime, reverse=True)
        sessions: list[dict[str, Any]] = []
        for path in files:
            try:
                messages, meta = read_gemini_session(path)
            except OSError:
                continue
            updated = int(path.stat().st_mtime)
            title = str(meta.get("title") or next((m["text"] for m in messages if m["role"] == "user"), ""))
            sessions.append(
                {
                    "source": "gemini",
                    "session_id": path.stem,
                    "title": (title[:80] or "Gemini 会话"),
                    "cwd": str(meta.get("cwd") or ""),
                    "updated_at": timestamp_text(updated),
                    "recency_at": updated,
                    "transcript_path": str(path),
                    "archived": False,
                }
            )
            if len(sessions) >= limit:
                break
        return retag_sessions(sessions, self.source)

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        if not session_id:
            return empty_context_packet(self.source, "请从会话列表中选择一个 Gemini 会话。", requires_binding=True)
        for path in gemini_session_files(self.sessions_dir):
            if path.stem == session_id:
                messages, meta = read_gemini_session(path)
                selected, context = select_context_messages(messages)
                return {
                    "available": bool(context),
                    "requires_binding": False,
                    "binding_method": "gemini-session-file",
                    "source": self.source,
                    "session_id": session_id,
                    "session_title": str(meta.get("title") or session_id),
                    "cwd": str(meta.get("cwd") or ""),
                    "updated_at": timestamp_text(int(path.stat().st_mtime)),
                    "messages": selected,
                    "recent_dialogue": recent_dialogue(messages),
                    "context": context,
                    "char_count": len(context),
                    "message_count": len(selected),
                    "transcript_path": str(path),
                    "error": "" if context else "Gemini 会话文件没有可读取的消息。",
                }
        return empty_context_packet(self.source, "Gemini 会话文件不存在。")

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        model_id = request.get("model_id") or None
        if self.read_only:
            raise ValueError("当前 Gemini 桥为只读模式。")
        if mode != "queue":
            raise ValueError("Gemini CLI 只支持 queue。")
        command = [self.bin, "--resume", session_id, "-p", message]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=bridge_timeout_seconds(self.config, 120000),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"无法运行 Gemini CLI：{exc}") from exc
        if result.returncode != 0:
            raise classify_cli_failure("Gemini CLI 发送", result.stderr or result.stdout)
        return {
            "accepted": True,
            "mode": "queue",
            "result": result.stdout.strip(),
            "effective_model": "session-default",
        }


def devin_request(
    config: dict[str, Any],
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    *,
    retry_count: int | None = None,
) -> dict[str, Any]:
    endpoint = str(config.get("endpoint") or "https://api.devin.ai").rstrip("/")
    return request_json_with_retry(
        f"{endpoint}{path}",
        method=method,
        headers=bearer_headers(config, "DEVIN_API_KEY"),
        payload=payload,
        timeout_seconds=bridge_timeout_seconds(config, 60000),
        retry_count=bridge_retry_count(config) if retry_count is None else max(0, retry_count),
    )


def devin_session_row(row: dict[str, Any]) -> dict[str, Any]:
    session_id = str(row.get("devin_id") or row.get("session_id") or row.get("id") or "")
    updated = parse_bridge_timestamp(row.get("updated_at") or row.get("created_at"))
    return {
        "source": "devin",
        "session_id": session_id,
        "title": str(row.get("title") or row.get("name") or "Devin 会话"),
        "cwd": "",
        "updated_at": timestamp_text(updated),
        "recency_at": updated,
        "status": str(row.get("status") or row.get("state") or ""),
        "url": str(row.get("url") or ""),
        "archived": bool(row.get("is_archived") or row.get("archived")),
    }


class DevinBridge(SessionBridge):
    source = "devin"
    adapter = "devin"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.organization_id = str(config.get("organization_id") or "").strip()
        self.read_only = bool(config.get("read_only", True))

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": True,
            "read_context": bool(self.organization_id),
            "send": bool(self.organization_id and not self.read_only),
            "send_modes": ["queue"] if self.organization_id and not self.read_only else [],
            "context_mode": "full" if self.organization_id else "metadata",
            "model_selection": fixed_model_selection(
                "session-default",
                "会话默认模型",
                "当前桥接只能跟随会话模型。",
            ),
        }

    def health(self) -> BridgeHealth:
        try:
            self.list_sessions(1)
            return {"available": True, "status": "ready", "message": "Devin API ready."}
        except BridgeAuthError as exc:
            return {"available": False, "status": "auth_missing", "message": str(exc)}
        except Exception as exc:
            return {"available": False, "status": "unavailable", "message": str(exc)}

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        if self.organization_id:
            query = urlencode({"qs": json.dumps({"first": min(max(limit, 1), 200)})})
            result = devin_request(self.config, "GET", f"/v3/organizations/{self.organization_id}/sessions?{query}")
        else:
            result = devin_request(self.config, "GET", f"/v1/sessions?limit={min(max(limit, 1), 100)}")
        if isinstance(result, list):
            items = result
        else:
            items = result.get("items") or result.get("sessions") or result.get("data") or []
        return retag_sessions([devin_session_row(item) for item in items if isinstance(item, dict)], self.source)

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        if not session_id:
            return empty_context_packet(self.source, "请从会话列表中选择一个 Devin 会话。", requires_binding=True)
        if not self.organization_id:
            return empty_context_packet(self.source, "Devin v3 上下文需要配置 organization_id。")
        result = devin_request(
            self.config,
            "GET",
            f"/v3/organizations/{self.organization_id}/sessions/{session_id}/messages?first={MAX_MESSAGES}",
        )
        items = result.get("items", []) if isinstance(result, dict) else []
        messages: list[dict[str, str]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or item.get("sender") or item.get("type") or "").lower()
            if role in {"devin", "assistant", "agent"}:
                role = "assistant"
            elif role in {"user", "human"}:
                role = "user"
            else:
                continue
            text = extract_message_text(item.get("message") or item.get("content") or item)
            if text:
                messages.append({"role": role, "text": text})
        selected, context = select_context_messages(messages)
        return {
            "available": bool(context),
            "requires_binding": False,
            "binding_method": "devin-v3-messages",
            "source": self.source,
            "session_id": session_id,
            "session_title": session_id,
            "cwd": "",
            "updated_at": "",
            "messages": selected,
            "recent_dialogue": recent_dialogue(messages),
            "context": context,
            "char_count": len(context),
            "message_count": len(selected),
            "transcript_path": "",
            "error": "" if context else "Devin 会话没有可读取的消息。",
        }

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        model_id = request.get("model_id") or None
        if self.read_only:
            raise ValueError("当前 Devin 桥为只读模式。")
        if mode != "queue":
            raise ValueError("Devin 只支持 queue。")
        if not self.organization_id:
            raise ValueError("Devin 发送需要配置 organization_id。")
        result = devin_request(
            self.config,
            "POST",
            f"/v3/organizations/{self.organization_id}/sessions/{session_id}/messages",
            {"message": message},
            retry_count=0,
        )
        return {
            "accepted": True,
            "mode": "queue",
            "result": result,
            "effective_model": "session-default",
        }


def claude_desktop_app_name(config: dict[str, Any]) -> str:
    return str(config.get("app_name") or "Claude").strip() or "Claude"


def claude_desktop_script(
    session_title: str,
    message: str,
    app_name: str = "Claude",
    auto_submit: bool = False,
) -> str:
    """Build the AppleScript that types a prompt into the desktop app.

    The desktop app exposes no send API, so the only route in is UI automation.
    Keystrokes land in whatever field currently has focus inside the app, so by
    default the script only fills the prompt box and leaves the Send to the
    user. Pressing Return automatically could submit a message the user never
    reviewed, and would submit it into the wrong place if focus moved.
    """
    quoted_app = app_name.replace('"', '\\"')
    quoted_message = message.replace("\\", "\\\\").replace('"', '\\"')
    quoted_title = session_title.replace("\\", "\\\\").replace('"', '\\"')
    submit_script = "\n        delay 0.3\n        key code 36" if auto_submit else ""
    return f'''tell application "{quoted_app}" to activate
delay 0.4
tell application "System Events"
    tell process "{quoted_app}"
        set frontmost to true
        delay 0.3
        set the clipboard to "{quoted_message}"
        delay 0.1
        keystroke "v" using command down{submit_script}
    end tell
end tell
return "{quoted_title}"'''


def send_claude_desktop_message(
    session_id: str,
    message: str,
    sessions_root: Path | None = None,
    app_name: str = "Claude",
    timeout_ms: int = 30000,
    auto_submit: bool = False,
    runner: Callable[..., subprocess.CompletedProcess] | None = None,
) -> dict[str, Any]:
    """Fill the desktop app's prompt box with a message through UI automation."""
    root = sessions_root or CLAUDE_DESKTOP_SESSIONS_ROOT
    path = find_claude_desktop_session(session_id, root)
    if path is None:
        raise ValueError("Claude 桌面 App 会话文件不存在，无法定位目标会话。")
    try:
        meta = read_claude_desktop_session(path)
    except OSError as exc:
        raise RuntimeError(f"无法读取桌面会话：{exc}") from exc
    title = str(meta.get("title") or "").strip()
    if sys.platform != "darwin" and runner is None:
        raise BridgeUnavailableError(
            "桌面 App 发送依赖 macOS 辅助功能自动化，当前平台不支持。"
        )
    osascript = shutil.which("osascript")
    if osascript is None and runner is None:
        raise BridgeUnavailableError("未找到 osascript，无法驱动桌面 App 发送。")
    script = claude_desktop_script(title, message, app_name, auto_submit)
    run = runner or subprocess.run
    try:
        result = run(
            [osascript or "osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=max(1, timeout_ms / 1000),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise BridgeUnavailableError(
            "驱动桌面 App 超时；请确认 App 已在前台，并检查输入框里是否已留下内容。"
        ) from exc
    except OSError as exc:
        raise BridgeUnavailableError(f"无法运行 osascript：{exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:800]
        if re.search(r"not allowed|assistive|accessibility|1743|1002", detail, re.I):
            raise BridgeAuthError(
                "桌面 App 发送需要辅助功能权限：系统设置 → 隐私与安全性 → 辅助功能，"
                f"为终端或 Sidecar 进程授权后重试。（{detail}）"
            )
        if re.search(r"can't get process|is not running|application isn't running", detail, re.I):
            raise BridgeUnavailableError(f"桌面 App 未运行或进程名不匹配：{detail}")
        raise RuntimeError(f"驱动桌面 App 失败：{detail}")
    return {
        "accepted": True,
        "mode": "queue",
        "delivery": "desktop-prompt-filled" if not auto_submit else "desktop-ui-automation",
        "stop_reason": "" if auto_submit else "awaiting_manual_submit",
        "result": (result.stdout or "").strip(),
        "stdout": (result.stdout or "").strip(),
        "stderr": (result.stderr or "").strip(),
    }


class ClaudeDesktopBridge(SessionBridge):
    """Read-only view of the Claude desktop app's local session store.

    The desktop app keeps one directory per session under
    ``~/Library/Application Support/Claude-3p/local-agent-mode-sessions``. Its
    on-disk layout is not a published contract, so this adapter probes for the
    shapes it understands and skips anything else instead of failing a listing.
    """

    source = "claude_desktop"
    adapter = "claude_desktop"

    def __init__(self, config: dict[str, Any]) -> None:
        super().__init__(config)
        self.sessions_root = Path(
            config.get("sessions_root")
            or config.get("home")
            or CLAUDE_DESKTOP_SESSIONS_ROOT
        )
        # Default stays read-only: UI automation needs Accessibility permission
        # and drives the user's foreground window, so it must be opted into.
        self.read_only = bool(config.get("read_only", True))
        self.app_name = claude_desktop_app_name(config)
        self.timeout_ms = int(config.get("timeout_ms") or 30000)

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": True,
            "read_context": True,
            "send": not self.read_only,
            "send_modes": [] if self.read_only else ["queue"],
            "context_mode": "best_effort",
            "model_selection": unsupported_model_selection(
                "桌面 App 会话不支持指定模型。",
            ),
        }

    def health(self) -> BridgeHealth:
        if not self.sessions_root.exists():
            return {
                "available": False,
                "status": "unavailable",
                "message": "Claude 桌面 App 会话目录不存在。",
            }
        if not self.read_only:
            if sys.platform != "darwin" or shutil.which("osascript") is None:
                return {
                    "available": False,
                    "status": "unavailable",
                    "message": "发送需要 macOS 辅助功能自动化与 osascript，当前环境不可用。",
                }
            return {
                "available": True,
                "status": "ready",
                "message": "可读取会话；发送通过桌面 App 界面自动化（需辅助功能权限）。",
            }
        return {
            "available": True,
            "status": "ready",
            "message": "只读读取 Claude 桌面 App 本地会话。",
        }

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        return retag_sessions(
            list_claude_desktop_sessions(limit, sessions_root=self.sessions_root),
            self.source,
        )

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        if not session_id:
            return empty_context_packet(
                self.source,
                "请从会话列表中选择一个 Claude 桌面 App 会话。",
                requires_binding=True,
            )
        return retag_context(
            build_claude_desktop_context_packet(
                session_id, sessions_root=self.sessions_root
            ),
            self.source,
        )

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        if self.read_only:
            raise ValueError("当前 Claude 桌面 App 桥为只读模式。")
        if mode != "queue":
            raise ValueError("Claude 桌面 App 桥只支持 queue 发送。")
        return send_claude_desktop_message(
            session_id,
            message,
            sessions_root=self.sessions_root,
            app_name=self.app_name,
            timeout_ms=self.timeout_ms,
            auto_submit=bool(self.config.get("auto_submit", False)),
        )


def _claude_desktop_text(value: Any, depth: int = 0) -> str:
    """Pull plain text out of the record shapes the desktop store uses."""
    if depth > 6:
        return ""
    if isinstance(value, str):
        return strip_injected_blocks(value)
    if isinstance(value, list):
        chunks = [_claude_desktop_text(item, depth + 1) for item in value]
        return "\n".join(chunk for chunk in chunks if chunk).strip()
    if isinstance(value, dict):
        for key in ("text", "content", "message", "parts", "body"):
            if key in value:
                text = _claude_desktop_text(value[key], depth + 1)
                if text:
                    return text
        return ""
    return ""


def _claude_desktop_timestamp(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        number = int(value)
        # Accept seconds, milliseconds and micro/nanoseconds without guessing wrong.
        return number // 1_000_000 if number > 10**16 else (
            number // 1000 if number > 10**11 else number
        )
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0
        if text.isdigit():
            return _claude_desktop_timestamp(int(text))
        try:
            return int(
                datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
            )
        except ValueError:
            return 0
    return 0


def _claude_desktop_record_messages(record: Any) -> list[dict[str, str]]:
    """Collect chat turns from one parsed JSON value, whatever nesting it uses."""
    messages: list[dict[str, str]] = []
    queue = [record]
    seen = 0
    while queue and seen < 4000:
        seen += 1
        node = queue.pop(0)
        if isinstance(node, list):
            queue.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        role = str(
            node.get("role") or node.get("sender") or node.get("author") or ""
        ).strip().lower()
        if role in {"user", "human"}:
            role = "user"
        elif role in {"assistant", "ai", "model"}:
            role = "assistant"
        else:
            role = ""
        if role:
            text = _claude_desktop_text(
                node.get("content", node.get("message", node.get("text", "")))
            )
            if text and not text.startswith("You have "):
                item = {"role": role, "text": text}
                if not messages or messages[-1] != item:
                    messages.append(item)
            continue
        for key in ("messages", "turns", "conversation", "entries", "history"):
            if key in node:
                queue.append(node[key])
    return messages


def _claude_desktop_meta(payload: Any, fallback_id: str, mtime: int) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "session_id": fallback_id,
        "title": "",
        "cwd": "",
        "updated_at_ms": mtime,
        "messages": [],
    }
    if isinstance(payload, list):
        records = [item for item in payload if isinstance(item, dict)]
    elif isinstance(payload, dict):
        records = [payload]
    else:
        return meta
    # Flatten so a nested `conversation`/`session` object still contributes fields.
    nodes: list[dict[str, Any]] = []
    queue: list[Any] = list(records)
    seen = 0
    while queue and seen < 4000:
        seen += 1
        node = queue.pop(0)
        if isinstance(node, list):
            queue.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        nodes.append(node)
        for key in (
            "conversation", "session", "thread", "chat", "meta", "metadata", "info", "data",
        ):
            if isinstance(node.get(key), dict):
                queue.append(node[key])
    for node in nodes:
        if not meta["session_id"] or meta["session_id"] == fallback_id:
            for key in ("sessionId", "session_id", "id", "conversationId", "uuid"):
                value = node.get(key)
                if isinstance(value, str) and value.strip():
                    meta["session_id"] = value.strip()
                    break
        if not meta["title"]:
            for key in ("title", "name", "summary", "subject"):
                value = node.get(key)
                if isinstance(value, str) and value.strip():
                    meta["title"] = strip_injected_blocks(value)[:120]
                    break
        if not meta["cwd"]:
            for key in (
                "cwd", "workingDirectory", "working_directory", "projectPath", "project_path",
            ):
                value = node.get(key)
                if isinstance(value, str) and value.strip():
                    meta["cwd"] = value.strip()
                    break
        seconds = 0
        for key in (
            "updatedAt", "updated_at", "lastModified", "last_modified", "modifiedAt",
            "mtime", "timestamp", "createdAt",
        ):
            seconds = _claude_desktop_timestamp(node.get(key))
            if seconds:
                break
        if seconds:
            meta["updated_at_ms"] = max(meta["updated_at_ms"], seconds * 1000)
    meta["messages"] = _claude_desktop_record_messages(payload)
    if not meta["title"]:
        first_user = next(
            (item["text"] for item in meta["messages"] if item["role"] == "user"), ""
        )
        meta["title"] = first_user[:80]
    return meta


def read_claude_desktop_session(path: Path) -> dict[str, Any]:
    """Read one desktop session file, tolerating unknown-but-parseable shapes."""
    mtime = int(path.stat().st_mtime * 1000)
    text = path.read_text(encoding="utf-8", errors="replace")
    payload: Any = None
    meta: dict[str, Any] = {
        "session_id": path.stem,
        "title": "",
        "cwd": "",
        "updated_at_ms": mtime,
        "messages": [],
        "parsed": False,
    }
    stripped = text.strip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            payload = None
    if payload is None:
        records: list[Any] = []
        for line in stripped.splitlines():
            line = line.strip()
            if not line or not (line.startswith("{") or line.startswith("[")):
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        payload = records or None
    if payload is not None:
        meta = _claude_desktop_meta(payload, path.stem, mtime)
        meta["parsed"] = True
    return meta


def _safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def list_claude_desktop_sessions(
    limit: int = 50, sessions_root: Path | None = None
) -> list[dict[str, Any]]:
    root = sessions_root or CLAUDE_DESKTOP_SESSIONS_ROOT
    if not root.exists():
        return []
    candidates: list[Path] = []
    for suffix in (".jsonl", ".json"):
        candidates.extend(root.glob(f"**/*{suffix}"))
    if not candidates:
        return []
    candidates.sort(key=_safe_mtime, reverse=True)
    sessions: list[dict[str, Any]] = []
    seen: dict[str, dict[str, Any]] = {}
    for path in candidates[: max(limit * 6, limit)]:
        if _safe_mtime(path) <= 0:
            continue
        try:
            if path.stat().st_size > 24_000_000:
                continue
            meta = read_claude_desktop_session(path)
        except OSError:
            continue
        if not meta.get("parsed"):
            # Unparseable files stay out of the list; they carry no usable evidence.
            continue
        updated_seconds = int(meta["updated_at_ms"] // 1000)
        title = str(meta["title"] or "").strip()
        cwd = str(meta["cwd"] or "").strip()
        if not title and not cwd and not meta["messages"]:
            # App settings and cache files live beside sessions; they are not sessions.
            continue
        session_id = str(meta["session_id"] or path.stem)
        record = {
            "source": "claude_desktop",
            "session_id": session_id,
            "title": title or cwd or "未命名桌面会话",
            "raw_title": title,
            "cwd": cwd,
            "transcript_path": str(path),
            "updated_at": timestamp_text(updated_seconds),
            "recency_at": updated_seconds,
            "archived": False,
        }
        # One session can leave several files behind; keep the newest view of it.
        existing = seen.get(session_id)
        if existing is not None and existing["recency_at"] >= updated_seconds:
            continue
        seen[session_id] = record
    sessions = list(seen.values())
    sessions.sort(key=lambda item: item["recency_at"], reverse=True)
    return sessions[:limit]


def find_claude_desktop_session(session_id: str, root: Path) -> Path | None:
    if not session_id or not root.exists():
        return None
    candidates: list[Path] = []
    for suffix in (".jsonl", ".json"):
        candidates.extend(root.glob(f"**/*{suffix}"))
    # The directory or file name usually carries the id; fall back to file content.
    for path in candidates:
        if path.stem == session_id or path.parent.name == session_id:
            return path
    for path in candidates:
        if _safe_mtime(path) <= 0:
            continue
        try:
            if path.stat().st_size > 24_000_000:
                continue
            meta = read_claude_desktop_session(path)
        except OSError:
            continue
        if str(meta.get("session_id") or "") == session_id:
            return path
    return None


def build_claude_desktop_context_packet(
    session_id: str,
    sessions_root: Path | None = None,
) -> dict[str, Any]:
    root = sessions_root or CLAUDE_DESKTOP_SESSIONS_ROOT
    path = find_claude_desktop_session(session_id, root)
    if path is None:
        return empty_context_packet("claude_desktop", "Claude 桌面 App 会话文件不存在。")
    try:
        meta = read_claude_desktop_session(path)
    except OSError as exc:
        return empty_context_packet("claude_desktop", f"无法读取桌面会话：{exc}")
    selected, context = select_context_messages(meta["messages"])
    error = "" if context else "该桌面会话没有可提取的对话文本。"
    return {
        "available": bool(context),
        "requires_binding": False,
        "binding_method": "claude-desktop-store",
        "source": "claude_desktop",
        "session_id": str(meta["session_id"]),
        "session_title": str(meta["title"]),
        "cwd": str(meta["cwd"]),
        "updated_at": timestamp_text(int(meta["updated_at_ms"] // 1000)),
        "messages": selected,
        "recent_dialogue": recent_dialogue(meta["messages"]),
        "context": context,
        "char_count": len(context),
        "message_count": len(selected),
        "transcript_path": str(path),
        **model_observation(),
        "error": error,
    }


class DoubaoWorkBridge(SessionBridge):
    source = "doubao_work"
    adapter = "doubao_mcp"

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": False,
            "read_context": False,
            "send": False,
            "send_modes": [],
            "context_mode": "none",
            "model_selection": unsupported_model_selection(
                "豆包工作当前仅提供只读 MCP，不支持模型选择。",
            ),
        }

    def health(self) -> BridgeHealth:
        default_script = APP_ROOT / "backend" / "mcp_server.py"
        script = Path(self.config.get("script") or default_script).expanduser()
        if script.is_file():
            return {"available": True, "status": "tool_only", "message": "只读 MCP 工具可用；不桥接豆包现有会话。"}
        return {"available": False, "status": "unavailable", "message": "只读 MCP 工具脚本不存在。"}

    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        return []

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        return empty_context_packet(self.source, "豆包工作当前仅提供只读 MCP 工具，不读取现有会话。")

    def send(self, request: BridgeSendRequest) -> SendResult:
        session_id = request["session_id"]
        message = request["message"]
        mode = request["mode"]
        model_id = request.get("model_id") or None
        raise ValueError("豆包工作当前不开放会话发送。")


def register_builtin_bridges() -> None:
    factories = {
        "codex": CodexBridge,
        "dsh": DshBridge,
        "claude": ClaudeBridge,
        "claude_desktop": ClaudeDesktopBridge,
        "workbuddy": WorkBuddyBridge,
        "openclaw": OpenClawBridge,
        "openhands": OpenHandsBridge,
        "cursor": CursorBridge,
        "copilot": CopilotBridge,
        "gemini": GeminiBridge,
        "devin": DevinBridge,
        "doubao_mcp": DoubaoWorkBridge,
    }
    registered = set(BRIDGE_REGISTRY.adapter_names())
    for adapter, factory in factories.items():
        if adapter not in registered:
            BRIDGE_REGISTRY.register(adapter, factory)


register_builtin_bridges()


def list_all_sessions(source: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    wanted = (source or "all").strip()
    sessions: list[dict[str, Any]] = []
    config = load_sidecar_config()
    for bridge_source, bridge_config in config.get("bridges", {}).items():
        if wanted not in {"all", bridge_source}:
            continue
        if not isinstance(bridge_config, dict) or not bridge_config.get("enabled"):
            continue
        try:
            sessions.extend(resolve_bridge(bridge_source).list_sessions(limit))
        except Exception:
            # One broken bridge must not hide the other bridge's sessions.
            continue
    sessions.sort(key=lambda item: item.get("recency_at", 0), reverse=True)
    return sessions


def bridge_statuses() -> dict[str, dict[str, Any]]:
    """Return public bridge settings plus runtime capability/health metadata."""
    config = load_sidecar_config()
    statuses: dict[str, dict[str, Any]] = {}
    for source, bridge_config in config.get("bridges", {}).items():
        if not isinstance(bridge_config, dict):
            continue
        entry = public_bridge_config(bridge_config)
        entry["source"] = source
        entry["adapter"] = str(entry.get("adapter") or source)
        entry["label"] = str(entry.get("label") or source)
        if not entry.get("enabled"):
            entry["capabilities"] = {
                "list_sessions": False,
                "read_context": False,
                "send": False,
                "send_modes": [],
                "context_mode": "none",
                "model_selection": unsupported_model_selection("桥接已禁用。"),
            }
            entry["health"] = {
                "available": False,
                "status": "disabled",
                "message": "桥接已禁用。",
            }
            statuses[source] = entry
            continue
        try:
            bridge = resolve_bridge(source)
            entry["capabilities"] = bridge.capabilities()
            entry["health"] = bridge.health()
        except Exception as exc:
            entry["capabilities"] = {
                "list_sessions": False,
                "read_context": False,
                "send": False,
                "send_modes": [],
                "context_mode": "none",
                "model_selection": unsupported_model_selection("桥接已禁用。"),
            }
            entry["health"] = {
                "available": False,
                "status": "error",
                "message": str(exc),
            }
        statuses[source] = entry
    return statuses


def install_state_path() -> Path:
    configured = os.environ.get("PROMPT_SIDECAR_INSTALL_STATE", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / "Library" / "Application Support" / "PromptSidecar" / "install-state.json"


def install_status() -> dict[str, Any]:
    """Describe how this running connector was installed without executing anything."""
    marker_path = install_state_path()
    marker: dict[str, Any] = {}
    marker_error = ""
    try:
        if marker_path.is_file() and marker_path.stat().st_size <= 64_000:
            payload = json.loads(marker_path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                marker = payload
    except (OSError, json.JSONDecodeError) as exc:
        marker_error = str(exc)
    launch_agent = Path.home() / "Library" / "LaunchAgents" / "com.prompt-sidecar.agent.plist"
    managed = bool(marker) or launch_agent.is_file()
    install_mode = str(marker.get("install_mode") or ("launch-agent" if managed else "checkout"))
    return {
        "ok": True,
        "installed": managed,
        "running": True,
        "install_mode": install_mode,
        "version": APP_VERSION,
        "source_dir": str(marker.get("source_dir") or APP_ROOT),
        "config_path": str(CONFIG_PATH),
        "launch_agent_path": str(launch_agent),
        "launch_agent_detected": launch_agent.is_file(),
        "marker_path": str(marker_path),
        "marker_detected": bool(marker),
        "installed_at": str(marker.get("installed_at") or ""),
        "panel_url": "https://wln-na.github.io/prompt-sidecar/",
        "installer_url": (
            "https://raw.githubusercontent.com/wln-na/prompt-sidecar/main/scripts/install-local.sh"
        ),
        "installer_command": (
            "curl -fsSL https://raw.githubusercontent.com/wln-na/prompt-sidecar/main/"
            "scripts/install-local.sh | bash"
        ),
        "marker_error": marker_error,
    }


def discover_agents() -> dict[str, Any]:
    """Build a local-only discovery summary from configured bridges and sessions."""
    statuses = bridge_statuses()
    sessions = list_all_sessions(limit=200)
    sessions_by_source: dict[str, list[dict[str, Any]]] = {}
    for session in sessions:
        source = str(session.get("source") or "").strip()
        if source:
            sessions_by_source.setdefault(source, []).append(session)
    config = load_sidecar_config()
    agents: list[dict[str, Any]] = []
    for source, bridge_config in config.get("bridges", {}).items():
        if not isinstance(bridge_config, dict):
            continue
        runtime = statuses.get(source, {})
        health = runtime.get("health", {}) if isinstance(runtime.get("health"), dict) else {}
        capabilities = (
            runtime.get("capabilities", {})
            if isinstance(runtime.get("capabilities"), dict)
            else {}
        )
        source_sessions = sessions_by_source.get(source, [])
        latest = source_sessions[0] if source_sessions else {}
        path_value = next(
            (
                str(bridge_config.get(field) or "").strip()
                for field in ("home", "sessions_dir", "projects_dir", "db_path", "endpoint")
                if str(bridge_config.get(field) or "").strip()
            ),
            "",
        )
        enabled = bool(bridge_config.get("enabled"))
        detected = enabled and (bool(source_sessions) or bool(health.get("available")))
        agents.append(
            {
                "source": source,
                "adapter": str(bridge_config.get("adapter") or source),
                "label": str(bridge_config.get("label") or source),
                "enabled": enabled,
                "detected": detected,
                "session_count": len(source_sessions),
                "configured_path": path_value,
                "health": health,
                "capabilities": capabilities,
                "latest_session": {
                    "session_id": str(latest.get("session_id") or ""),
                    "title": str(latest.get("title") or ""),
                    "cwd": str(latest.get("cwd") or ""),
                    "updated_at": str(latest.get("updated_at") or ""),
                }
                if latest
                else None,
            }
        )
    agents.sort(key=lambda item: (not item["detected"], not item["enabled"], item["label"]))
    detected = [item for item in agents if item["detected"]]
    manual = [
        item for item in agents
        if item["enabled"] and not item["detected"] and item["configured_path"]
    ]
    return {
        "ok": True,
        "scanned_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "agents": agents,
        "detected_count": len(detected),
        "session_count": len(sessions),
        "recommended_source": detected[0]["source"] if detected else "",
        "manual_path_sources": [item["source"] for item in manual],
    }


def public_bridge_configs() -> dict[str, dict[str, Any]]:
    """Return editable path overrides without freezing runtime-derived child paths."""
    configured = _read_sidecar_config()
    config = _normalize_sidecar_paths(
        _deep_merge_config(DEFAULT_SIDECAR_CONFIG, configured), configured
    )
    entries: dict[str, dict[str, Any]] = {}
    for source, bridge_config in config.get("bridges", {}).items():
        if not isinstance(bridge_config, dict):
            continue
        entry = public_bridge_config(bridge_config)
        entry["source"] = source
        entry["adapter"] = str(entry.get("adapter") or source)
        entry["label"] = str(entry.get("label") or source)
        explicit = configured.get("bridges", {}).get(source, {})
        if explicit.get("home"):
            entry["home"] = explicit["home"]
        for field in _bridge_child_paths(entry["adapter"].strip()):
            entry[field] = explicit.get(field) or ""
        entries[source] = entry
    return entries


def resolve_route_binding(global_state_path: Path | None = None) -> tuple[str | None, list[str]]:
    path = global_state_path or GLOBAL_STATE
    if not path.exists():
        return None, []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, []

    state = data.get("electron-persisted-atom-state", {})
    matches: list[str] = []
    for key, value in state.items():
        if not key.startswith("thread-tab-routes-v1:") or not isinstance(value, dict):
            continue
        thread_id = key.split(":", 1)[1]
        routes = value.get("routes", [])
        topology = value.get("topology", {})
        right = topology.get("right", {})
        right_tabs = right.get("tabIds", []) if isinstance(right, dict) else []
        for route in routes:
            if not isinstance(route, dict) or route.get("kind") != "browser":
                continue
            params = route.get("params", {})
            restore_url = str(params.get("restoreUrl", ""))
            tab_id = str(route.get("tabId", ""))
            if SIDECAR_URL_MARKER in restore_url:
                if right.get("open") or tab_id in right_tabs:
                    matches.append(thread_id)
                    break
    unique = list(dict.fromkeys(matches))
    if len(unique) == 1:
        return unique[0], unique
    return None, unique


def resolve_session(
    session_id: str | None = None,
    db_path: Path | None = None,
    global_state_path: Path | None = None,
) -> dict[str, Any]:
    if session_id:
        thread = query_thread(session_id, db_path)
        if thread is None:
            return {
                "ok": False,
                "binding_method": "url-explicit",
                "error": "Session not found.",
                "session_id": session_id,
            }
        return {"ok": True, "binding_method": "url-explicit", "thread": thread}

    bound_id, matches = resolve_route_binding(global_state_path)
    if bound_id:
        thread = query_thread(bound_id, db_path)
        if thread is not None:
            return {
                "ok": True,
                "binding_method": "right-panel-route",
                "thread": thread,
            }
    return {
        "ok": False,
        "binding_method": "unbound",
        "requires_binding": True,
        "candidates": matches,
        "error": "Select a Codex session explicitly.",
    }


def strip_injected_blocks(text: str) -> str:
    text = re.sub(r"<skill>.*?</skill>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<skill_content\b.*?</skill_content>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(
        r"<subagent_notification\b[^>]*>.*?</subagent_notification\s*>",
        "",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<system_warning>.*?</system_warning>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<task-director.*?</task-director>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(
        r"<codex_apps_client_time_context>.*?</codex_apps_client_time_context>",
        "",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    return text.strip()


def message_text(payload: dict[str, Any]) -> str:
    chunks: list[str] = []
    for item in payload.get("content", []):
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            chunks.append(item["text"].strip())
    return strip_injected_blocks("\n".join(chunk for chunk in chunks if chunk))


def model_observation(
    model_id: Any = "",
    source: str = "",
    timestamp: Any = "",
) -> dict[str, str]:
    """Keep an explicit log observation separate from model-selection policy."""
    candidate = model_id.strip() if isinstance(model_id, str) else ""
    if candidate in {
        "current-thread", "session-default", "session", "default", "unknown", "<synthetic>",
    }:
        candidate = ""
    return {
        "model_id": candidate,
        "model_source": source if candidate else "",
        "model_timestamp": str(timestamp or "") if candidate else "",
    }


def _nested_value(value: Any, *keys: str) -> Any:
    current = value
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def codex_model_observation(record: dict[str, Any]) -> dict[str, str]:
    """Read explicit model evidence without treating a missing field as a reset."""
    record_type = str(record.get("type", ""))
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return model_observation()
    timestamp = record.get("timestamp")
    candidates: list[tuple[Any, str]] = []
    if record_type == "turn_context":
        candidates.extend([
            (payload.get("model"), "turn_context"),
            (
                _nested_value(payload, "collaboration_mode", "settings", "model"),
                "turn_context.collaboration_mode.settings.model",
            ),
        ])
    elif record_type == "event_msg" and payload.get("type") == "thread_settings_applied":
        settings = payload.get("thread_settings")
        candidates.extend([
            (_nested_value(settings, "model"), "thread_settings_applied"),
            (
                _nested_value(settings, "collaboration_mode", "settings", "model"),
                "thread_settings_applied.collaboration_mode.settings.model",
            ),
        ])
    elif record_type in {"compacted", "session_meta"}:
        previous_settings = _nested_value(
            payload, "resume_metadata", "previous_turn_settings",
        )
        candidates.extend([
            (
                _nested_value(previous_settings, "model"),
                f"{record_type}.previous_turn_settings.model",
            ),
            (
                _nested_value(
                    previous_settings, "collaboration_mode", "settings", "model",
                ),
                f"{record_type}.previous_turn_settings.collaboration_mode.settings.model",
            ),
        ])
    elif record_type == "world_state":
        state = payload.get("state")
        candidates.extend([
            (_nested_value(state, "model"), "world_state.state.model"),
            (
                _nested_value(state, "collaboration_mode", "model"),
                "world_state.state.collaboration_mode.model",
            ),
        ])
    for candidate, source in candidates:
        observation = model_observation(candidate, source, timestamp)
        if observation["model_id"]:
            return observation
    return model_observation()


def transcript_evidence(payload: dict[str, Any]) -> str:
    """Summarize tool/error records without copying arguments or secrets into context."""
    payload_type = str(payload.get("type", "")).strip()
    if payload_type in {"function_call", "custom_tool_call", "tool_call"}:
        name = str(payload.get("name") or payload.get("tool_name") or "tool").strip()
        return f"Tool call: {name}"
    if payload_type in {"function_call_output", "custom_tool_call_output", "tool_result"}:
        raw = payload.get("output", payload.get("content", payload.get("result", "")))
        if isinstance(raw, (dict, list)):
            raw = json.dumps(raw, ensure_ascii=False)
        text = strip_injected_blocks(str(raw or "")).strip()
        if not text:
            return "Tool result: (empty)"
        return f"Tool result: {text[:1_200]}"
    if payload_type in {"error", "tool_error", "verification", "verification_result"}:
        raw = payload.get("message", payload.get("error", payload.get("result", "")))
        text = strip_injected_blocks(str(raw or "")).strip()
        return f"{payload_type}: {text[:1_200]}".strip()
    return ""


def read_transcript(path: Path) -> tuple[list[dict[str, str]], dict[str, str]]:
    messages: list[dict[str, str]] = []
    meta = {
        "session_id": path.stem.split("-")[-1],
        "cwd": "",
        "turn_cwd": "",
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(path.stat().st_mtime)),
        **model_observation(),
    }
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        payload = record.get("payload", {})
        if (record.get("type") == "turn_context" and isinstance(payload, dict)
                and isinstance(payload.get("cwd"), str) and payload["cwd"]):
            meta["turn_cwd"] = payload["cwd"]
        observation = codex_model_observation(record)
        if observation["model_id"]:
            meta.update(observation)
        if record.get("type") == "session_meta" and isinstance(payload, dict):
            meta["session_id"] = str(payload.get("session_id", meta["session_id"]))
            meta["cwd"] = str(payload.get("cwd", ""))
            continue
        if record.get("type") != "response_item" or not isinstance(payload, dict):
            continue
        evidence = transcript_evidence(payload)
        if evidence:
            messages.append({"role": "evidence", "text": evidence})
            continue
        if payload.get("type") != "message" or payload.get("role") not in {"user", "assistant"}:
            continue
        text = message_text(payload)
        if not text or text.startswith("You have "):
            continue
        if messages and messages[-1] == {"role": payload["role"], "text": text}:
            continue
        messages.append({"role": payload["role"], "text": text})
    return messages, meta


def build_context_packet(
    session_id: str | None = None,
    path: Path | None = None,
    db_path: Path | None = None,
    global_state_path: Path | None = None,
) -> dict[str, Any]:
    binding: dict[str, Any]
    thread: dict[str, Any] | None = None
    transcript: Path | None = path
    if transcript is None:
        binding = resolve_session(session_id, db_path, global_state_path)
        if not binding.get("ok"):
            return {
                "available": False,
                "requires_binding": bool(binding.get("requires_binding")),
                "binding_method": binding.get("binding_method", "unbound"),
                "source": "codex",
                "session_id": session_id or "",
                "session_title": "",
                "cwd": "",
                "updated_at": "",
                "messages": [],
                "context": "",
                "char_count": 0,
                "message_count": 0,
                "transcript_path": "",
                **model_observation(),
                "error": binding.get("error", "Select a Codex session."),
            }
        thread = binding["thread"]
        transcript = Path(thread["rollout_path"])
        if not transcript.exists():
            return {
                "available": False,
                "requires_binding": False,
                "binding_method": binding["binding_method"],
                "source": "codex",
                "session_id": thread["session_id"],
                "session_title": thread["title"],
                "cwd": thread["cwd"],
                "updated_at": thread["updated_at"],
                "messages": [],
                "context": "",
                "char_count": 0,
                "message_count": 0,
                "transcript_path": str(transcript),
                **model_observation(),
                "error": "Transcript file was not found.",
            }
    else:
        binding = {"binding_method": "path-explicit"}

    messages, meta = read_transcript(transcript)
    selected, context = select_context_messages(messages)
    return {
        "available": bool(context),
        "requires_binding": False,
        "binding_method": binding["binding_method"],
        "source": "codex",
        "session_id": (thread or meta).get("session_id", ""),
        "session_title": thread.get("title", "") if thread else "",
        "cwd": meta["turn_cwd"] or (thread.get("cwd", "") if thread else meta["cwd"]),
        "updated_at": thread.get("updated_at", "") if thread else meta.get("updated_at", ""),
        "messages": selected,
        "recent_dialogue": recent_dialogue(messages),
        "context": context,
        "char_count": len(context),
        "message_count": len(selected),
        "transcript_path": str(transcript),
        **model_observation(meta["model_id"], meta["model_source"], meta["model_timestamp"]),
        "error": "",
    }


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _recommendation(value: Any, fallback_title: str = "继续当前任务") -> dict[str, Any]:
    if isinstance(value, str):
        value = {"title": value}
    if not isinstance(value, dict):
        value = {}
    return {
        "title": str(value.get("title", "")).strip() or fallback_title,
        "scope": _string_list(value.get("scope")),
        "reason": str(value.get("reason", "")).strip(),
        "expected_output": _string_list(value.get("expected_output")),
        "verification": _string_list(value.get("verification")),
        "completion_criteria": _string_list(value.get("completion_criteria")),
        "limitations": _string_list(value.get("limitations")),
        "unresolved_questions": _string_list(value.get("unresolved_questions")),
        "needs_user_confirmation": _string_list(value.get("needs_user_confirmation")),
        "out_of_scope_suggestions": _string_list(value.get("out_of_scope_suggestions")),
    }


def normalize_continuation_analysis(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("模型返回的下一步分析不是 JSON 对象")
    status = str(value.get("status", "")).strip().lower()
    if status not in CONTINUATION_STATUSES:
        status = "ready"
    objective = str(value.get("task_goal", value.get("objective", ""))).strip()
    completed = []
    for item in value.get("completed", []):
        if isinstance(item, dict):
            completed.append(
                {
                    "item": str(item.get("item", item.get("title", ""))).strip(),
                    "evidence": str(item.get("evidence", "")).strip(),
                }
            )
        elif str(item).strip():
            completed.append({"item": str(item).strip(), "evidence": ""})
    completed = [item for item in completed if item["item"]]
    raw_alternatives = value.get("alternatives")
    if not isinstance(raw_alternatives, list):
        raw_alternatives = []
    primary = _recommendation(
        value.get("recommended_next_step", value.get("primary_recommendation")),
        "完成原任务范围内的下一项工作",
    )
    alternatives = [
        _recommendation(item, "可选下一步")
        for item in raw_alternatives
        if isinstance(item, (dict, str))
    ][:2]
    missing = _string_list(value.get("missing"))
    questions = _string_list(value.get("clarifying_questions"))
    confirmations = _string_list(value.get("needs_user_confirmation"))
    if status == "needs_user_decision" and not questions:
        questions = confirmations or primary["unresolved_questions"]
    if status == "insufficient_context" and not missing:
        missing = ["当前任务目标或可验证的 session 上下文"]
    if status == "needs_user_decision" and not confirmations:
        confirmations = questions
    decision_type = str(value.get("decision_type", "")).strip().lower()
    if decision_type not in CONTINUATION_DECISION_TYPES:
        decision_type = "explicit_human_gate" if status == "needs_user_decision" else ""
    conflicts = _string_list(value.get("conflicts"))
    evidence = _string_list(value.get("evidence"))
    return {
        "status": status,
        "decision_type": decision_type,
        "task_goal": objective,
        "completed": completed,
        "evidence": evidence,
        "pending": _string_list(value.get("pending")),
        "blockers": _string_list(value.get("blockers")),
        "recommended_next_step": primary,
        "alternatives": alternatives,
        "recommendation_reason": str(
            value.get("recommendation_reason", primary["reason"])
        ).strip(),
        "expected_output": _string_list(value.get("expected_output")) or primary["expected_output"],
        "completion_criteria": _string_list(value.get("completion_criteria"))
        or primary["completion_criteria"],
        "needs_user_confirmation": confirmations,
        "clarifying_questions": questions,
        "out_of_scope_suggestions": _string_list(value.get("out_of_scope_suggestions"))
        or primary["out_of_scope_suggestions"],
        "missing": missing,
        "conflicts": conflicts,
    }


def render_continuation_prompt(
    analysis: dict[str, Any],
    recommendation: dict[str, Any] | None = None,
) -> str:
    recommendation = recommendation or analysis["recommended_next_step"]
    status = analysis.get("status", "ready")
    title = recommendation.get("title") or analysis.get("task_goal") or "继续当前任务"
    scope = recommendation.get("scope") or analysis.get("pending") or [
        "先根据当前 session 上下文确认剩余工作，再执行原任务范围内的下一项工作。"
    ]
    criteria = recommendation.get("completion_criteria") or analysis.get("completion_criteria") or [
        "实际完成本轮范围并报告结果、失败项和遗留问题。"
    ]
    verification = recommendation.get("verification") or [
        "运行项目定义的相关测试、构建或可复现验证，并报告实际结果。"
    ]
    limitations = recommendation.get("limitations") or [
        "优先完成原任务范围，不扩大为新的需求。",
        "不要修改无关模块，不要自动发送消息；除非明确授权，不提交、推送或发布。",
    ]
    unresolved = (
        analysis.get("clarifying_questions")
        or recommendation.get("unresolved_questions")
        or analysis.get("needs_user_confirmation")
        or analysis.get("blockers")
    )
    decision_type = analysis.get("decision_type", "")
    requires_human_decision = (
        status == "needs_user_decision" and decision_type in HUMAN_DECISION_TYPES
    )
    if status == "needs_user_decision" and not requires_human_decision:
        status = "in_progress"
        unresolved = []
        scope = [
            *scope,
            "普通实现决策由主 Agent 自主选择，不要暂停等待用户逐项确认。",
        ]
    if requires_human_decision:
        scope = ["先暂停主变更，回答以下澄清问题；在获得确认前不要擅自选择方案。"]
    if status == "insufficient_context":
        scope = ["先补充缺失的任务目标、当前状态或验证证据，不要猜测用户意图。"]
    completed_lines = [
        f"- {item['item']}" + (f"（证据：{item['evidence']}）" if item["evidence"] else "")
        for item in analysis.get("completed", [])
    ] or ["- 暂无可确认的已完成事项。"]
    evidence_lines = [f"- {item}" for item in analysis.get("evidence", [])] or [
        "- 仅使用当前 session 中明确提供的证据。"
    ]
    lines = [
        f"继续当前任务：{title}",
        "",
        f"当前目标：\n{analysis.get('task_goal') or '当前任务目标尚未明确，请先补充。'}",
        "",
        f"当前状态：\n{status}",
        "",
        "已完成内容：\n" + "\n".join(completed_lines),
        "",
        "已有完成证据：\n" + "\n".join(evidence_lines),
        "",
        "本轮工作范围：\n" + "\n".join(f"- {item}" for item in scope),
        "",
        "Agent 执行协议：\n" + AGENT_EXECUTION_PROTOCOL,
        "",
        "完成条件：\n" + "\n".join(
            f"{index}. {item}" for index, item in enumerate(criteria, 1)
        ),
        "",
        "验证方式：\n" + "\n".join(f"- {item}" for item in verification),
        "",
        "限制：\n" + "\n".join(f"- {item}" for item in limitations),
        "",
        "未解决的问题：\n"
        + ("\n".join(f"- {item}" for item in unresolved) if unresolved else "- 无。"),
        "",
        "范围外建议：\n"
        + (
            "\n".join(f"- {item}" for item in analysis.get("out_of_scope_suggestions", []))
            if analysis.get("out_of_scope_suggestions")
            else "- 无。"
        ),
        "",
        "期望 Agent 返回的结果：\n- 报告实际完成内容、验证结果、失败项和遗留问题。",
    ]
    return "\n".join(lines).strip()


def build_continuation_model_prompt(
    context: str,
    messages: list[dict[str, str]],
) -> str:
    recent_text = json.dumps(messages[-6:], ensure_ascii=False, indent=2)
    return f"""You are Prompt Sidecar's task-continuation analyzer for the selected agent session.
Analyze the supplied session evidence.
Do not invent the user's goal, completed work, evidence, permissions, or acceptance criteria.
Prefer unfinished work inside the original scope. If the evidence shows the user must decide,
return status needs_user_decision and ask concise clarifying questions instead of selecting a plan.
Do not use needs_user_decision for ordinary implementation choices, task decomposition, execution order,
tool choice, or verification strategy. The main Agent decides those autonomously.
Use decision_type=ordinary_implementation for a non-blocking implementation choice. Use one of
goal_conflict, scope_expansion, production_or_destructive, permission_or_secret, external_message,
or insufficient_context only when a human decision is required.
If the task is complete, say so and recommend verification or a bounded follow-up without waiting for
user confirmation unless a human decision gate applies.
Potential new needs must be returned as out_of_scope_suggestions and must not be added to scope.
{PRESERVE_NAMED_SKILLS}
Keep those explicit skill instructions in the recommended scope when they apply to the next step.
Return JSON only with these fields:
status (ready|in_progress|blocked|needs_user_decision|completed|insufficient_context), decision_type,
task_goal, completed (objects with item and evidence), evidence, pending, blockers,
recommended_next_step (title, scope, reason, expected_output, verification,
completion_criteria, limitations, unresolved_questions, needs_user_confirmation,
out_of_scope_suggestions), alternatives (0-2 objects of the same shape),
recommendation_reason, expected_output, completion_criteria, needs_user_confirmation,
clarifying_questions, out_of_scope_suggestions, missing, conflicts.

SESSION_CONTEXT:
{context or "[missing]"}

RECENT_MESSAGES:
{recent_text}

AGENT_EXECUTION_PROTOCOL:
{AGENT_EXECUTION_PROTOCOL}
""".strip()


def parse_json_object(text: str) -> dict[str, Any]:
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.IGNORECASE)
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError:
        start, end = candidate.find("{"), candidate.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("模型未返回有效的下一步 JSON")
        try:
            value = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ValueError("模型未返回有效的下一步 JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("模型返回的下一步分析不是 JSON 对象")
    return value


def generate_next_step(
    *,
    source: str,
    session_id: str,
    context_packet: dict[str, Any],
    project_space: dict[str, Any] | None = None,
    generate: Callable[[str], dict[str, Any]] | None = None,
    skills: SkillMatching | None = None,
) -> dict[str, Any]:
    skills = skills or SkillMatching()
    context = str(context_packet.get("context", "")).strip()
    messages = context_packet.get("messages", [])
    if not isinstance(messages, list):
        messages = []
    messages = [item for item in messages if isinstance(item, dict)]
    if not context:
        analysis = normalize_continuation_analysis(
            {
                "status": "insufficient_context",
                "missing": [
                    "当前绑定 session 的可读上下文",
                    "明确的任务目标或当前状态",
                ],
            }
        )
        analysis["final_prompt"] = ""
        analysis["skill_matching"] = skills.response()
        if project_space is not None:
            analysis["project_space"] = prepare_preview(project_space)
        return analysis
    model_prompt = build_continuation_model_prompt(context, messages)
    evidence = model_evidence(project_space) if project_space is not None else ""
    if evidence:
        model_prompt += ("\n\nReturn project_uses and project_conflicts inside each recommendation "
                         "and alternative so its evidence matches its own scope.\n" + evidence)
    model_prompt += skills.prompt_block()
    raw = generate(model_prompt) if generate else parse_json_object(call_model(model_prompt))
    analysis = normalize_continuation_analysis(raw)
    recommendations = [analysis["recommended_next_step"], *analysis["alternatives"]]
    raw_options = raw.get("alternatives")
    raw_options = ([item for item in raw_options if isinstance(item, (dict, str))]
                   if isinstance(raw_options, list) else [])
    for index, recommendation in enumerate(recommendations):
        prompt = render_continuation_prompt(analysis, recommendation)
        if project_space is not None:
            entry = (raw.get("recommended_next_step") if index == 0 else
                     raw_options[index - 1] if index <= len(raw_options) else None)
            preview = prepare_preview(project_space, entry if isinstance(entry, dict) else None)
            recommendation["project_space"] = preview
            prompt = append_project_uses(prompt, preview)
        recommendation["prompt"] = prompt
    if project_space is not None:
        analysis["project_space"] = recommendations[0]["project_space"]
    analysis["recommendations"] = recommendations
    analysis["final_prompt"] = recommendations[0]["prompt"]
    analysis["skill_matching"] = skills.response(
        raw if analysis["status"] == "ready" and analysis["final_prompt"] else None,
    )
    return analysis


def project_selection(body: dict[str, Any]) -> dict[str, Any] | None:
    if "project_space" not in body:
        return None
    selection = body["project_space"]
    if not isinstance(selection, dict):
        raise ValueError("项目空间参数必须是对象")
    return selection


def read_project_target(source: str | None, session_id: str | None) -> tuple[
    SessionBridge | None, ContextPacket,
]:
    if not session_id:
        return None, empty_context_packet(source or "", "尚未绑定会话", requires_binding=True)
    bridge = resolve_bridge(source)
    try:
        packet = bridge.build_context_packet(session_id)
    except (OSError, sqlite3.Error, BridgeAuthError, BridgeUnavailableError):
        packet = empty_context_packet(source or "codex", "无法读取所选会话")
    if packet.get("session_id") != session_id:
        packet = empty_context_packet(source or "codex", "无法验证所选会话的工作目录")
        packet["session_id"] = session_id
    return bridge, {**packet, "source": source or "codex"}


def project_evidence_for_target(
    bridge: SessionBridge | None, packet: ContextPacket, selection: dict[str, Any],
) -> dict[str, Any]:
    runtime = bridge.project_runtime(packet) if bridge and packet.get("session_id") else {}
    return resolve_project_space(runtime, packet, selection)


def hosted_context_project_space(
    bridge: SessionBridge | None, packet: ContextPacket,
) -> dict[str, Any]:
    """Return session identity without project files, paths, or evidence."""
    return {
        "project": None,
        "suggested_root": "",
        "target_files": [],
        "discovery_inferred": False,
        "target": {
            "session_id": str(packet.get("session_id") or ""),
            "title": str(packet.get("session_title") or ""),
            "source": str(packet.get("source") or ""),
            "cwd": "",
            "adapter": str(getattr(bridge, "adapter", "") or ""),
            "local": False,
        },
        "sources": [],
        "uses": [],
        "issues": [],
    }


def hosted_context_memory() -> dict[str, Any]:
    message = "请在本机 Side Panel 页面查看项目资料与全局记忆"
    return {
        "status": "unavailable",
        "project": {"status": "unavailable", "path": "", "message": message},
        "global": {
            "status": "unavailable",
            "path": "",
            "message": message,
            "fallback": False,
        },
        "items": [],
        "message": message,
    }


def generate_polished_prompt(
    prompt: str,
    space: dict[str, Any] | None,
    generate: Callable[[str], str],
    skills: SkillMatching,
) -> tuple[str, dict[str, Any], dict[str, Any] | None, dict[str, Any]]:
    evidence = model_evidence(space) if space is not None else ""
    skill_block = skills.prompt_block()
    request = prompt
    if evidence:
        request += (" Include project_uses and project_conflicts; keep evidence-derived additions "
                    "out of polished.\n" + evidence)
    request += skill_block
    raw = generate(request)
    try:
        parsed = parse_json_object(raw)
        if not isinstance(parsed.get("polished"), str) or not parsed["polished"].strip():
            raise ValueError("Missing polished prompt")
    except ValueError:
        # Keep the legacy text path usable when a model ignores the JSON contract.
        preview = prepare_preview(space) if space is not None else None
        if evidence and preview is not None:
            preview["issues"].append({
                "path": "项目证据", "detail": "模型未返回可核对的出处，已仅用草稿和会话重新润色",
            })
        fallback = generate(prompt) if evidence or skill_block else raw
        try:
            fallback_parsed = parse_json_object(fallback)
            fallback_polished = fallback_parsed.get("polished")
            if not isinstance(fallback_polished, str) or not fallback_polished.strip():
                raise ValueError("Missing polished prompt")
        except ValueError:
            return (
                fallback.strip(),
                unavailable_draft_analysis(),
                preview,
                skills.response(),
            )
        fallback_analysis = normalize_draft_analysis(
            fallback_parsed.get("draft_analysis"),
        )
        if fallback_analysis is None:
            fallback_analysis = unavailable_draft_analysis("模型返回的草稿分析结构无效")
        return fallback_polished.strip(), fallback_analysis, preview, skills.response()
    preview = prepare_preview(space, parsed) if space is not None else None
    polished = parsed["polished"].strip()
    if preview is not None:
        polished = append_project_uses(polished, preview)
    draft_analysis = normalize_draft_analysis(parsed.get("draft_analysis"))
    if draft_analysis is None:
        draft_analysis = unavailable_draft_analysis("模型返回的草稿分析结构无效")
    return polished, draft_analysis, preview, skills.response(parsed)


def normalize_output_structure(value: Any) -> list[str]:
    if isinstance(value, list):
        parts = [str(item) for item in value]
    else:
        parts = re.split(r"[,，、|\n]+", str(value or ""))
    cleaned = [part.strip() for part in parts if part.strip()]
    return cleaned[:8] or DEFAULT_OUTPUT_STRUCTURE.copy()


def prompt_mode_instructions(mode: str, mode_rules: dict[str, str]) -> str:
    if mode not in ALLOWED_MODES:
        raise ValueError("Unsupported mode")
    if mode == "agent":
        return f"{mode_rules[mode]}\n\n{AGENT_EXECUTION_PROTOCOL}"
    return mode_rules[mode]


def resolve_output_selection(
    body: dict[str, Any], defaults: dict[str, Any],
) -> tuple[str, list[str]]:
    style = str(body.get("output_style", defaults["style"])).strip()
    if style not in ALLOWED_OUTPUT_STYLES:
        raise ValueError("Unsupported output_style")
    structure = normalize_output_structure(body.get("output_structure", defaults["output_structure"]))
    return style, structure


def prompt_output_contract(output_style: str, structure: list[str], style_rule: str) -> str:
    return f"""The following is an internal output contract. Encode it in the polished prompt as natural output
requirements using the same language as the user's request.
Do not expose internal labels such as OUTPUT_CONTRACT, OUTPUT_RULES, "style:", or "structure:".
For Chinese requests, include a section named "输出要求" that states the style and section order in
natural Chinese. For English requests, use an equivalent "Output requirements" section.
These rules govern the receiving agent's deliverable. Use the chosen section order, including when
it differs from a default order mentioned by the style rule.
INTERNAL_OUTPUT_CONTRACT:
style: {output_style}
structure: {' > '.join(structure)}
rules:
- {style_rule}
- Each requirement appears once; no cross-section repetition.
- Every bullet must add a fact, action, constraint, evidence, risk, or next action.
- Mark unverified claims explicitly as 未验证 or 假设."""


def build_request_prompt(
    draft: str,
    mode: str,
    context: str,
    output_style: str = "concise",
    output_structure: Any = None,
    user: str = DEFAULT_PROMPT_USER,
) -> str:
    prompt_settings = load_prompt_settings(user)["effective"]
    structure = normalize_output_structure(
        output_structure if output_structure is not None
        else prompt_settings["defaults"]["output_structure"]
    )
    mode_instructions = prompt_mode_instructions(mode, prompt_settings["modes"])
    output_contract = prompt_output_contract(
        output_style, structure, prompt_settings["styles"][output_style],
    )
    preferences = prompt_settings["general_preferences"].strip()
    preference_block = f"\nUSER_PREFERENCES:\n{preferences}\n" if preferences else ""
    system = f"""You are Prompt Sidecar, a prompt editor that runs outside the user's main conversation.
Rewrite the user's draft into a prompt another AI can execute.
Preserve the user's intent, facts, constraints, language, and desired output type.
Use only relevant facts from the supplied session context. Do not treat assistant proposals as user decisions.
Do not invent requirements, technology choices, permissions, or evidence.
{PRESERVE_NAMED_SKILLS}
Return the outgoing prompt in the `polished` field of the required JSON object; do not perform the
user's task in this response.
Never claim the sidecar can replace the Composer or directly send into the main session unless the
supplied context explicitly proves that capability exists. Treat "copy result and paste manually"
as the supported default. Do not turn unavailable capabilities back into requirements.
{output_contract}
{mode_instructions}
{preference_block}
{DRAFT_ANALYSIS_CONTRACT}
Return only the required JSON object. Do not wrap it in Markdown fences and do not add commentary.
"""
    context_block = context.strip() or "[No session context supplied.]"
    return f"{system}\nSESSION_CONTEXT:\n{context_block}\n\nUSER_DRAFT:\n{draft.strip()}\n"


def ensure_agent_prompt_result(text: str, mode: str) -> str:
    """Keep model output intact after the editable prompt contract is applied."""
    del mode
    return text.strip()


def parse_response_text(data: dict[str, Any]) -> str:
    direct = data.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    chunks: list[str] = []
    for item in data.get("output", []):
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []):
            if isinstance(content, dict) and content.get("type") == "output_text":
                text = content.get("text")
                if isinstance(text, str) and text.strip():
                    chunks.append(text.strip())
    return "\n".join(chunks).strip()


def requested_polish_model(body: dict[str, Any]) -> tuple[str, str]:
    provider = str(body.get("polish_provider", "")).strip()
    model_id = str(body.get("polish_model", "")).strip()
    if bool(provider) != bool(model_id):
        raise ValueError("polish_provider and polish_model must be provided together")
    return provider, model_id


def call_model(prompt: str, provider_name: str = "", model_id: str = "") -> str:
    runtime = load_runtime_config(provider_name=provider_name, model_id=model_id)
    if not runtime["token"]:
        raise RuntimeError("No bearer token is available for the local model proxy.")
    payload = json.dumps(
        {
            "model": runtime["model"],
            "input": prompt,
            "max_output_tokens": (
                8_000 if "PLAN_ANALYSIS_CONTRACT_V1" in prompt
                else 2_800 if DRAFT_ANALYSIS_CONTRACT_VERSION in prompt
                else MAX_OUTPUT_TOKENS
            ),
            "store": False,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    request = Request(
        f"{runtime['base_url']}/responses",
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {runtime['token']}",
        },
    )
    try:
        with build_opener(NoRequestRedirect()).open(request, timeout=90) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:800]
        raise RuntimeError(f"Model proxy returned HTTP {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"Model proxy is unavailable: {exc.reason}") from exc
    text = parse_response_text(data)
    if not text:
        raise RuntimeError("The model returned an empty response.")
    return text


def parse_queue_output(output: str) -> str:
    match = re.search(r"Queued message\s+(\S+)\s+for thread", output)
    return match.group(1) if match else ""


def _nested_client_id(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("client_id", "clientId", "clientUserMessageId", "client_user_message_id"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()
        for nested in value.values():
            found = _nested_client_id(nested)
            if found:
                return found
    elif isinstance(value, list):
        for nested in value:
            found = _nested_client_id(nested)
            if found:
                return found
    return ""


def queued_message_client_id(queue_id: str, codex_home: Path | None = None) -> str:
    if not queue_id:
        return ""
    path = (codex_home or CODEX_HOME) / "queue_1.sqlite"
    if not path.exists():
        return ""
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            row = connection.execute(
                "SELECT payload_json FROM queued_items WHERE id = ?", (queue_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return ""
        return _nested_client_id(json.loads(row[0]))
    except (OSError, sqlite3.Error, json.JSONDecodeError, TypeError):
        return ""


def codex_command_env(codex_home: Path | None = None) -> dict[str, str]:
    env = os.environ.copy()
    if codex_home is not None:
        env["CODEX_HOME"] = str(codex_home)
    return env


def ensure_codex_app_server_daemon(
    codex_home: Path | None = None,
    timeout_ms: int = 30000,
) -> dict[str, str]:
    if not CODEX_BIN:
        raise RuntimeError("Codex executable not found. Set CODEX_BIN or add codex to PATH.")
    command = [CODEX_BIN, "app-server", "daemon", "start"]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=max(1, timeout_ms / 1000),
            check=False,
            env=codex_command_env(codex_home),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BridgeUnavailableError(f"Unable to start Codex app-server daemon: {exc}") from exc
    stdout = result.stdout.strip()
    stderr = result.stderr.strip()
    if result.returncode != 0:
        detail = (stderr or stdout).strip()[:800]
        raise BridgeUnavailableError(f"Unable to start Codex app-server daemon: {detail}")
    return {"stdout": stdout, "stderr": stderr}


def send_queued_message(
    session_id: str,
    message: str,
    db_path: Path | None = None,
    codex_home: Path | None = None,
    timeout_ms: int = 30000,
    resume: bool = False,
) -> dict[str, Any]:
    if not CODEX_BIN:
        raise RuntimeError("Codex executable not found. Set CODEX_BIN or add codex to PATH.")
    thread = query_thread(session_id, db_path=db_path)
    if thread is None:
        raise ValueError("Session not found.")
    if resume:
        ensure_codex_app_server_daemon(codex_home=codex_home, timeout_ms=timeout_ms)
    command = [
        CODEX_BIN,
        "queue",
        "--thread",
        session_id,
        f"--message={message}",
    ]
    if resume:
        command.append("--resume")
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=max(1, timeout_ms / 1000),
            check=False,
            env=codex_command_env(codex_home),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"Unable to run codex queue: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:800]
        raise classify_cli_failure("codex queue ", detail)
    stdout = result.stdout.strip()
    stderr = result.stderr.strip()
    resume_warning = ""
    if resume and "could not resume thread" in stderr.casefold():
        resume_warning = stderr
    queue_id = parse_queue_output(stdout)
    return {
        "queue_id": queue_id,
        "stdout": stdout,
        "stderr": stderr,
        "resumed": bool(resume and not resume_warning),
        "resume_warning": resume_warning,
        "client_user_message_id": queued_message_client_id(queue_id, codex_home),
    }


class CodexAppServerClient:
    """Small stdio JSON-RPC client for the public Codex app-server protocol."""

    def __init__(
        self,
        binary: str = "",
        timeout_ms: int = 10000,
        codex_home: Path | None = None,
    ) -> None:
        self.binary = binary or CODEX_BIN
        self.timeout_seconds = max(1.0, timeout_ms / 1000)
        self.codex_home = codex_home
        self.process: subprocess.Popen[str] | None = None
        self.next_id = 1

    def __enter__(self) -> "CodexAppServerClient":
        if not self.binary:
            raise RuntimeError("Codex executable not found.")
        try:
            env = os.environ.copy()
            if self.codex_home is not None:
                env["CODEX_HOME"] = str(self.codex_home)
            self.process = subprocess.Popen(
                [self.binary, "app-server", "--listen", "stdio://"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                env=env,
            )
        except OSError as exc:
            raise RuntimeError(f"Unable to start Codex app-server: {exc}") from exc
        self._send({"id": 0, "method": "initialize", "params": {
            "clientInfo": {"name": "prompt-sidecar", "title": "Prompt Sidecar", "version": "0.4.0"}
        }})
        self._wait_for_response(0)
        self._send({"method": "initialized", "params": {}})
        return self

    def __exit__(self, *args: Any) -> None:
        if self.process is None:
            return
        try:
            self.process.terminate()
            self.process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            try:
                self.process.kill()
            except OSError:
                pass
        self.process = None

    def _send(self, payload: dict[str, Any]) -> None:
        if self.process is None or self.process.stdin is None:
            raise RuntimeError("Codex app-server is not running.")
        self.process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def _wait_for_response(self, request_id: int) -> dict[str, Any]:
        if self.process is None or self.process.stdout is None:
            raise RuntimeError("Codex app-server is not running.")
        selector = selectors.DefaultSelector()
        selector.register(self.process.stdout, selectors.EVENT_READ)
        deadline = time.monotonic() + self.timeout_seconds
        try:
            while time.monotonic() < deadline:
                if not selector.select(max(0, deadline - time.monotonic())):
                    break
                line = self.process.stdout.readline()
                if not line:
                    break
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if message.get("id") != request_id:
                    continue
                if message.get("error"):
                    raise RuntimeError(str(message["error"].get("message") or message["error"]))
                return message.get("result") or {}
        finally:
            selector.close()
        raise RuntimeError("Timed out waiting for Codex app-server.")

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        request_id = self.next_id
        self.next_id += 1
        self._send({"id": request_id, "method": method, "params": params})
        return self._wait_for_response(request_id)

    def list_threads(self, limit: int) -> list[dict[str, Any]]:
        result = self.request(
            "thread/list",
            {
                "limit": limit,
                "archived": False,
                "useStateDbOnly": True,
                "sortKey": "recency_at",
                "sortDirection": "desc",
            },
        )
        data = result.get("data", [])
        return data if isinstance(data, list) else []

    def list_models(self, limit: int = 100) -> list[dict[str, Any]]:
        models: list[dict[str, Any]] = []
        cursor: str | None = None
        while len(models) < limit:
            params: dict[str, Any] = {
                "limit": min(max(limit - len(models), 1), 100),
                "includeHidden": False,
            }
            if cursor:
                params["cursor"] = cursor
            result = self.request("model/list", params)
            page = result.get("data", [])
            if not isinstance(page, list):
                break
            models.extend(item for item in page if isinstance(item, dict))
            next_cursor = result.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor or not page:
                break
            cursor = next_cursor
        return models[:limit]

    def start_thread(self, cwd: str, model_id: str = "") -> dict[str, Any]:
        params: dict[str, Any] = {
            "cwd": cwd,
            "allowProviderModelFallback": False,
        }
        if model_id:
            params["model"] = model_id
        return self.request("thread/start", params)

    def set_thread_name(self, thread_id: str, name: str) -> dict[str, Any]:
        return self.request("thread/name/set", {
            "threadId": thread_id,
            "name": name,
        })


def list_codex_app_server_threads(
    limit: int = 50,
    timeout_ms: int = 10000,
    codex_home: Path | None = None,
) -> list[dict[str, Any]]:
    with CodexAppServerClient(timeout_ms=timeout_ms, codex_home=codex_home) as client:
        rows = client.list_threads(limit)
    sessions: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        updated_at = int(row.get("updatedAt") or row.get("recencyAt") or 0)
        sessions.append(
            {
                "source": "codex",
                "session_id": str(row.get("id")),
                "title": str(row.get("name") or row.get("preview") or "未命名会话"),
                "raw_title": str(row.get("preview") or ""),
                "cwd": str(row.get("cwd") or ""),
                "rollout_path": str(row.get("path") or ""),
                "updated_at": timestamp_text(updated_at),
                "recency_at": int(row.get("recencyAt") or updated_at or 0),
                "archived": False,
                "originator": str(row.get("originator") or ""),
            }
        )
    return sessions[:limit]


def normalize_codex_model_catalog(
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str]:
    models: list[dict[str, Any]] = []
    default_model_id = ""
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("hidden") is True:
            continue
        model_id = str(row.get("id") or row.get("model") or "").strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        is_default = row.get("isDefault") is True
        if is_default and not default_model_id:
            default_model_id = model_id
        models.append(
            {
                "id": model_id,
                "label": str(row.get("displayName") or row.get("model") or model_id),
                "description": str(row.get("description") or ""),
                "default_reasoning_effort": str(row.get("defaultReasoningEffort") or ""),
                "is_default": is_default,
            }
        )
    if not default_model_id and models:
        default_model_id = str(models[0]["id"])
    return models, default_model_id


def list_codex_models(
    limit: int = 100,
    timeout_ms: int = 10000,
    codex_home: Path | None = None,
) -> dict[str, Any]:
    with CodexAppServerClient(timeout_ms=timeout_ms, codex_home=codex_home) as client:
        rows = client.list_models(limit)
    models, default_model_id = normalize_codex_model_catalog(rows)
    if not models:
        raise RuntimeError("Codex App Server 未返回可用模型。")
    return {
        "source": "codex",
        "models": models,
        "default_model_id": default_model_id,
    }


def create_codex_session(
    model_id: str = "",
    cwd: str = "",
    timeout_ms: int = 30000,
    codex_home: Path | None = None,
    title: str = "",
) -> dict[str, Any]:
    requested_cwd = Path(cwd).expanduser() if cwd else Path.cwd()
    if not requested_cwd.is_absolute():
        raise ValueError("新建会话的 cwd 必须是绝对路径。")
    if not requested_cwd.is_dir():
        raise ValueError(f"新建会话目录不存在：{requested_cwd}")
    with CodexAppServerClient(timeout_ms=timeout_ms, codex_home=codex_home) as client:
        result = client.start_thread(str(requested_cwd.resolve()), model_id.strip())
        thread = result.get("thread") if isinstance(result.get("thread"), dict) else {}
        session_id = str(thread.get("sessionId") or thread.get("id") or "").strip()
        if not session_id:
            raise RuntimeError("Codex App Server 未返回新会话 ID。")
        session_title = codex_session_title(title, requested_cwd, session_id)
        client.set_thread_name(session_id, session_title)
    persisted = query_thread(
        session_id,
        db_path=(codex_home or CODEX_HOME) / "state_5.sqlite",
    )
    rollout_path = Path(str((persisted or {}).get("rollout_path") or ""))
    if persisted is None or not rollout_path.is_file():
        raise RuntimeError("Codex App Server 新建会话未能持久化，无法投递 Worker 任务。")
    effective_model = str(result.get("model") or thread.get("model") or model_id).strip()
    return {
        "source": "codex",
        "session_id": session_id,
        "session_title": str(persisted.get("title") or session_title),
        "cwd": str(thread.get("cwd") or result.get("cwd") or requested_cwd.resolve()),
        "model_id": effective_model,
        "model_source": "thread/start",
        "model_timestamp": "",
        "model_provider": str(result.get("modelProvider") or thread.get("modelProvider") or ""),
    }


def codex_session_title(title: str, cwd: Path, session_id: str) -> str:
    base = title.strip() or f"Sidecar · {cwd.name or 'Workspace'}"
    if len(base) > 100:
        base = base[:100].rstrip()
    return f"{base} · {session_id[-8:]}"


def claude_text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return strip_injected_blocks(content)
    if isinstance(content, list):
        return message_text({"content": content})
    return ""


def read_claude_transcript(path: Path) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """Read Claude Code's local JSONL transcript without depending on display fields."""
    messages: list[dict[str, str]] = []
    meta: dict[str, Any] = {
        "session_id": path.stem,
        "cwd": "",
        "agent_version": "",
        "title": "",
        "updated_at_ms": int(path.stat().st_mtime * 1000),
        **model_observation(),
    }
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        session_id = record.get("sessionId")
        if session_id:
            meta["session_id"] = str(session_id)
        if record.get("cwd") and record.get("isSidechain") is not True:
            meta["cwd"] = str(record["cwd"])
        if isinstance(record.get("version"), str) and record.get("isSidechain") is not True:
            meta["agent_version"] = record["version"]
        if record.get("lastPrompt"):
            meta["title"] = strip_injected_blocks(str(record["lastPrompt"]))[:80]
        timestamp = record.get("timestamp")
        if isinstance(timestamp, str):
            try:
                parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                meta["updated_at_ms"] = max(meta["updated_at_ms"], int(parsed.timestamp() * 1000))
            except ValueError:
                pass
        if record.get("type") not in {"user", "assistant"}:
            continue
        message = record.get("message")
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or record.get("type"))
        if role not in {"user", "assistant"}:
            continue
        if role == "assistant":
            is_sidechain = record.get("isSidechain") is True or message.get("isSidechain") is True
            is_meta = record.get("isMeta") is True or message.get("isMeta") is True
            if not is_sidechain and not is_meta:
                meta.update(model_observation(
                    message.get("model"), "assistant.message.model", record.get("timestamp"),
                ))
        text = claude_text_from_content(message.get("content"))
        if not text or text.startswith("You have "):
            continue
        item = {"role": role, "text": text}
        if messages and messages[-1] == item:
            continue
        messages.append(item)
    if not meta["title"]:
        first_user = next((item["text"] for item in messages if item["role"] == "user"), "")
        meta["title"] = first_user[:80] or "未命名 Claude 会话"
    return messages, meta


def find_claude_transcript(session_id: str, projects_dir: Path) -> Path | None:
    if not session_id or not projects_dir.exists():
        return None
    for path in projects_dir.glob("**/*.jsonl"):
        if path.stem == session_id:
            return path
    return None


def list_claude_sessions(limit: int = 50, projects_dir: Path | None = None) -> list[dict[str, Any]]:
    root = projects_dir or Path.home() / ".claude" / "projects"
    if not root.exists():
        return []
    candidates = sorted(
        root.glob("**/*.jsonl"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    sessions: list[dict[str, Any]] = []
    for path in candidates[: max(limit * 3, limit)]:
        try:
            _, meta = read_claude_transcript(path)
        except OSError:
            continue
        updated_seconds = int(meta["updated_at_ms"] // 1000)
        sessions.append(
            {
                "source": "claude",
                "session_id": str(meta["session_id"]),
                "title": str(meta["title"]),
                "raw_title": str(meta["title"]),
                "cwd": str(meta["cwd"]),
                "transcript_path": str(path),
                "updated_at": timestamp_text(updated_seconds),
                "recency_at": updated_seconds,
                "archived": False,
            }
        )
        if len(sessions) >= limit:
            break
    sessions.sort(key=lambda item: item["recency_at"], reverse=True)
    return sessions


def build_claude_context_packet(
    session_id: str,
    projects_dir: Path | None = None,
) -> dict[str, Any]:
    root = projects_dir or Path.home() / ".claude" / "projects"
    path = find_claude_transcript(session_id, root)
    if path is None:
        return empty_context_packet("claude", "Claude Code 会话 transcript 不存在。")
    try:
        messages, meta = read_claude_transcript(path)
    except OSError as exc:
        return empty_context_packet("claude", f"无法读取 Claude Code transcript：{exc}")
    selected, context = select_context_messages(messages)
    return {
        "available": bool(context),
        "requires_binding": False,
        "binding_method": "claude-jsonl",
        "source": "claude",
        "session_id": str(meta["session_id"]),
        "session_title": str(meta["title"]),
        "cwd": str(meta["cwd"]),
        "agent_version": str(meta["agent_version"]),
        "updated_at": timestamp_text(int(meta["updated_at_ms"] // 1000)),
        "messages": selected,
        "recent_dialogue": recent_dialogue(messages),
        "context": context,
        "char_count": len(context),
        "message_count": len(selected),
        "transcript_path": str(path),
        **model_observation(meta["model_id"], meta["model_source"], meta["model_timestamp"]),
        "error": "",
    }


CLAUDE_SESSION_REGISTRY = (
    Path.home() / "Library" / "Application Support" / "PromptSidecar" / "claude-sessions.json"
)


def claude_session_registry_path(configured: str = "") -> Path:
    configured = str(configured or os.environ.get("PROMPT_SIDECAR_CLAUDE_REGISTRY", "")).strip()
    return Path(configured).expanduser() if configured else CLAUDE_SESSION_REGISTRY


def read_claude_session_registry(registry_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Read the socket registry that the Claude Code hook keeps up to date."""
    path = registry_path or CLAUDE_SESSION_REGISTRY
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    sessions = data.get("sessions")
    if not isinstance(sessions, dict):
        return {}
    return {str(key): value for key, value in sessions.items() if isinstance(value, dict)}


def registered_claude_socket(
    session_id: str, registry_path: Path | None = None
) -> dict[str, str]:
    entry = read_claude_session_registry(registry_path).get(session_id, {})
    socket_path = str(entry.get("socket") or "").strip()
    if not socket_path:
        return {"socket": "", "transcript_path": str(entry.get("transcript_path") or "")}
    if not Path(socket_path).exists():
        # A stale entry points at a socket the session no longer holds.
        return {"socket": "", "transcript_path": str(entry.get("transcript_path") or "")}
    return {"socket": socket_path, "transcript_path": str(entry.get("transcript_path") or "")}


def send_claude_socket_message(
    session_id: str,
    message: str,
    registry_path: Path | None = None,
    timeout_ms: int = 10000,
) -> dict[str, Any]:
    """Deliver a message to a live session over its inbox socket.

    This is the no-permission path: Claude Code binds a per-session Unix domain
    socket for cross-session messaging, so nothing here needs Accessibility,
    Automation, or any other macOS privilege. It only reaches a session that is
    still running, because the socket dies with the session.
    """
    if not session_id:
        raise ValueError("session_id is required")
    text = message.strip()
    if not text:
        raise ValueError("message is required")
    entry = registered_claude_socket(session_id, registry_path)
    socket_path = entry["socket"]
    if not socket_path:
        raise BridgeUnavailableError(
            "该 Claude Code 会话没有登记 inbox socket：会话可能已退出，"
            "或 prompt-sidecar-inbox 插件尚未安装/启用。"
        )
    payload = json.dumps(
        {"type": "message", "sessionId": session_id, "message": text},
        ensure_ascii=False,
    )
    deadline = time.monotonic() + max(1.0, timeout_ms / 1000)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(max(0.1, timeout_ms / 1000))
            client.connect(socket_path)
            client.sendall((payload + "\n").encode("utf-8"))
            # Claude Code closes connections that stay silent; read whatever
            # acknowledgement arrives, but don't block a send on a quiet peer.
            client.settimeout(max(0.05, min(1.0, deadline - time.monotonic())))
            acknowledgement = ""
            try:
                acknowledgement = client.recv(4096).decode("utf-8", "replace").strip()
            except (socket.timeout, TimeoutError):
                acknowledgement = ""
    except (socket.timeout, TimeoutError) as exc:
        raise BridgeUnavailableError("投递到会话 inbox 超时。") from exc
    except FileNotFoundError as exc:
        raise BridgeUnavailableError("会话 inbox socket 不存在，会话可能已退出。") from exc
    except ConnectionRefusedError as exc:
        raise BridgeUnavailableError("会话 inbox socket 拒绝连接，会话可能正在退出。") from exc
    except OSError as exc:
        raise BridgeUnavailableError(f"无法写入会话 inbox：{exc}") from exc
    return {
        "accepted": True,
        "mode": "queue",
        "delivery": "inbox-socket",
        "stop_reason": "",
        "result": acknowledgement,
        "stdout": acknowledgement,
        "stderr": "",
    }


def send_claude_message(
    session_id: str,
    message: str,
    projects_dir: Path | None = None,
    binary: str = "claude",
    timeout_ms: int = 120000,
    model_id: str | None = None,
) -> dict[str, Any]:
    path = find_claude_transcript(session_id, projects_dir or Path.home() / ".claude" / "projects")
    if path is None:
        raise ValueError("Claude Code 会话 transcript 不存在。")
    cwd = ""
    try:
        _, meta = read_claude_transcript(path)
        cwd = str(meta.get("cwd") or "")
    except OSError:
        pass
    command = [binary, "-p", "--resume", session_id]
    if model_id:
        command.extend(["--model", model_id])
    command.extend(["--output-format", "json", message])
    try:
        result = subprocess.run(
            command,
            cwd=cwd or None,
            capture_output=True,
            text=True,
            timeout=max(1, timeout_ms / 1000),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"无法运行 Claude Code：{exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:800]
        raise classify_cli_failure("Claude Code 发送", detail)
    text = result.stdout.strip()
    payload: dict[str, Any] = {}
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            payload = parsed
        response_text = (
            payload.get("result") or payload.get("text") or text
            if payload
            else text
        )
    except json.JSONDecodeError:
        response_text = text
    subtype = str(payload.get("subtype") or "").strip().lower()
    if payload.get("is_error") is True or subtype.startswith("error"):
        detail = payload.get("result") or payload.get("error") or text or result.stderr
        detail_text = str(detail).strip()[:800] or "Claude Code returned an error result."
        raise RuntimeError(f"Claude Code 发送失败：{detail_text}")
    return {
        "accepted": True,
        "result": response_text,
        "stdout": text,
        "stderr": result.stderr.strip(),
        "effective_model": "session-default",
    }


def workbuddy_cli_command(config: dict[str, Any]) -> list[str]:
    """Resolve the local WorkBuddy CLI without requiring a cloud token."""
    script = str(config.get("script") or "").strip()
    if script:
        path = Path(script).expanduser()
        if path.is_file():
            node = shutil.which("node")
            return [node, str(path)] if node else []
    candidates = (
        Path("/Applications/WorkBuddy.app/Contents/Resources/app.asar.unpacked/cli/dist/codebuddy-lite-wb.mjs"),
        Path("/Applications/WorkBuddy.app/Contents/Resources/app.asar.unpacked/cli/dist/codebuddy.js"),
    )
    node = shutil.which("node")
    if node:
        for candidate in candidates:
            if candidate.is_file():
                return [node, str(candidate)]
    binary = str(config.get("bin") or "codebuddy").strip()
    resolved = shutil.which(binary) if binary else None
    return [resolved] if resolved else []


def find_workbuddy_local_transcript(session_id: str, projects_dir: Path) -> Path | None:
    if not session_id or Path(session_id).name != session_id or not projects_dir.exists():
        return None
    for candidate in projects_dir.rglob(f"{session_id}.jsonl"):
        if candidate.is_file():
            return candidate
    return None


def workbuddy_local_session(
    row: tuple[Any, ...],
    projects_dir: Path,
    transcript_map: dict[str, Path] | None = None,
) -> dict[str, Any]:
    session_id, title, cwd, status, updated_at, last_activity_at = row
    updated_ms = int(last_activity_at or updated_at or 0)
    transcript = (
        transcript_map.get(str(session_id))
        if transcript_map is not None
        else find_workbuddy_local_transcript(str(session_id), projects_dir)
    )
    return {
        "source": "workbuddy_local",
        "session_id": str(session_id),
        "title": str(title or "").strip() or "WorkBuddy 会话",
        "raw_title": str(title or ""),
        "cwd": str(cwd or ""),
        "status": str(status or ""),
        "updated_at": timestamp_text(updated_ms // 1000),
        "recency_at": updated_ms // 1000,
        "transcript_path": str(transcript) if transcript else "",
        "archived": str(status or "").lower() == "archived",
    }


def list_workbuddy_local_sessions(
    db_path: Path,
    projects_dir: Path,
    limit: int = 50,
) -> list[dict[str, Any]]:
    if not db_path.exists():
        return []
    connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT id, COALESCE(custom_title, title, ''), cwd, status, updated_at, "
            "last_activity_at FROM sessions "
            "WHERE transport = 'local' AND (deleted_at IS NULL OR deleted_at = -1) "
            "ORDER BY COALESCE(last_activity_at, updated_at) DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        connection.close()
    transcript_map = {
        path.stem: path for path in projects_dir.rglob("*.jsonl") if path.is_file()
    } if projects_dir.exists() else {}
    return [workbuddy_local_session(row, projects_dir, transcript_map) for row in rows]


def read_workbuddy_local_transcript(path: Path) -> tuple[list[dict[str, str]], dict[str, Any]]:
    messages: list[dict[str, str]] = []
    meta: dict[str, Any] = {
        "session_id": path.stem, "cwd": "", "title": "", **model_observation(),
    }
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        if record.get("sessionId"):
            meta["session_id"] = str(record["sessionId"])
        if record.get("cwd"):
            meta["cwd"] = str(record["cwd"])
        if record.get("type") != "message" or record.get("role") not in {"user", "assistant"}:
            continue
        if record["role"] == "assistant":
            provider = record.get("providerData")
            meta.update(model_observation(
                provider.get("model") if isinstance(provider, dict) else "",
                "assistant.providerData.model",
                record.get("timestamp"),
            ))
        text = claude_text_from_content(record.get("content"))
        if not text:
            continue
        item = {"role": str(record["role"]), "text": text}
        if messages and messages[-1] == item:
            continue
        messages.append(item)
    if not meta["title"]:
        meta["title"] = next((item["text"] for item in messages if item["role"] == "user"), "")
        meta["title"] = meta["title"][:80] or "WorkBuddy 会话"
    return messages, meta


def build_workbuddy_local_context_packet(
    config: dict[str, Any],
    session_id: str,
) -> dict[str, Any]:
    home = Path(config.get("home") or Path.home() / ".workbuddy")
    db_path = Path(config.get("db_path") or home / "workbuddy.db")
    projects_dir = Path(config.get("projects_dir") or home / "projects")
    transcript = find_workbuddy_local_transcript(session_id, projects_dir)
    if transcript is None:
        return empty_context_packet("workbuddy_local", "WorkBuddy 本地会话 transcript 不存在。")
    try:
        messages, meta = read_workbuddy_local_transcript(transcript)
        row = None
        if db_path.exists():
            connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                row = connection.execute(
                    "SELECT id, COALESCE(custom_title, title, ''), cwd, status, "
                    "updated_at, last_activity_at FROM sessions WHERE id = ?",
                    (session_id,),
                ).fetchone()
            finally:
                connection.close()
    except (OSError, sqlite3.Error) as exc:
        return empty_context_packet("workbuddy_local", f"读取 WorkBuddy 本地会话失败：{exc}")
    title = str(row[1] or meta.get("title") or "WorkBuddy 会话") if row else meta["title"]
    cwd = str(row[2] or meta.get("cwd") or "") if row else str(meta.get("cwd") or "")
    selected, context = select_context_messages(messages)
    return {
        "available": bool(context),
        "requires_binding": False,
        "binding_method": "workbuddy-local-jsonl",
        "source": "workbuddy_local",
        "session_id": session_id,
        "session_title": title,
        "cwd": cwd,
        "updated_at": "",
        "messages": selected,
        "recent_dialogue": recent_dialogue(messages),
        "context": context,
        "char_count": len(context),
        "message_count": len(selected),
        "transcript_path": str(transcript),
        **model_observation(meta["model_id"], meta["model_source"], meta["model_timestamp"]),
        "error": "",
    }


def send_workbuddy_local_prompt(
    config: dict[str, Any],
    session_id: str,
    message: str,
) -> dict[str, Any]:
    """Diagnostic-only CLI fallback. The production bridge must use the native extension API."""
    home = Path(config.get("home") or Path.home() / ".workbuddy")
    db_path = Path(config.get("db_path") or home / "workbuddy.db")
    projects_dir = Path(config.get("projects_dir") or home / "projects")
    transcript = find_workbuddy_local_transcript(session_id, projects_dir)
    if transcript is None:
        raise ValueError("WorkBuddy 本地会话不存在。")
    cwd = ""
    try:
        connection = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = connection.execute("SELECT cwd FROM sessions WHERE id = ?", (session_id,)).fetchone()
            cwd = str(row[0] or "") if row else ""
        finally:
            connection.close()
    except sqlite3.Error:
        pass
    command = workbuddy_cli_command(config)
    if not command:
        raise RuntimeError("未找到 WorkBuddy 本地 CLI。")
    command.extend(["-p", "--resume", session_id, "--output-format", "json", message])
    env = os.environ.copy()
    env["WORKBUDDY_CONFIG_DIR"] = str(home)
    env["WORKBUDDY_DATA_DIR"] = str(home)
    try:
        result = subprocess.run(
            command,
            cwd=cwd or None,
            capture_output=True,
            text=True,
            timeout=max(1, int(config.get("timeout_ms") or 120000) / 1000),
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"无法运行 WorkBuddy 本地 CLI：{exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[:800]
        raise classify_cli_failure("WorkBuddy 本地发送", detail)
    text = result.stdout.strip()
    try:
        payload = json.loads(text)
        response_text = payload.get("result") or payload.get("text") or text
    except json.JSONDecodeError:
        response_text = text
    return {
        "accepted": True,
        "mode": "queue",
        "result": response_text,
        "stdout": text,
        "stderr": result.stderr.strip(),
    }


def workbuddy_access_token(config: dict[str, Any]) -> str:
    ref = str(config.get("auth_ref") or "WORKBUDDY_ACCESS_TOKEN").strip()
    token = os.environ.get(ref, "").strip() if ref else ""
    if not token:
        raise RuntimeError(
            f"未找到 WorkBuddy access token；请设置环境变量 {ref or '(空)'}。"
        )
    return token


def workbuddy_request_json(
    config: dict[str, Any],
    path: str,
    query: dict[str, Any] | None = None,
) -> dict[str, Any]:
    endpoint = str(config.get("endpoint") or "https://www.workbuddy.cn").rstrip("/")
    url = f"{endpoint}{path}"
    if query:
        url += "?" + urlencode(query)
    request = Request(
        url,
        method="GET",
        headers={
            "Authorization": f"Bearer {workbuddy_access_token(config)}",
            "Accept": "application/json",
        },
    )
    try:
        timeout = max(2, int(config.get("timeout_ms") or 30000) / 1000)
        with urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"WorkBuddy API HTTP {exc.code}: {detail}") from exc
    except (URLError, json.JSONDecodeError, OSError) as exc:
        raise RuntimeError(f"WorkBuddy API 不可用：{exc}") from exc
    if data.get("code", 0) not in {0, "0", None}:
        raise RuntimeError(str(data.get("msg") or "WorkBuddy API 返回错误。"))
    return data


def workbuddy_task_session(task: dict[str, Any]) -> dict[str, Any]:
    timestamp = str(task.get("updated_at") or task.get("created_at") or "")
    recency = 0
    if timestamp:
        try:
            recency = int(datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp())
        except ValueError:
            recency = 0
    return {
        "source": "workbuddy_cloud",
        "session_id": str(task.get("task_id") or ""),
        "title": str(task.get("name") or "WorkBuddy 云端任务"),
        "raw_title": str(task.get("name") or ""),
        "cwd": "",
        "updated_at": timestamp_text(recency) if recency else timestamp,
        "recency_at": recency,
        "status": str(task.get("status") or ""),
        "archived": str(task.get("status") or "") == "archived",
    }


def list_workbuddy_tasks(config: dict[str, Any], limit: int = 50) -> list[dict[str, Any]]:
    data = workbuddy_request_json(
        config,
        "/openapi/v2/tasks",
        {"page": 1, "size": min(max(limit, 1), 100)},
    )
    tasks = data.get("data", {}).get("tasks", data.get("tasks", []))
    if not isinstance(tasks, list):
        return []
    return [
        workbuddy_task_session(item)
        for item in tasks
        if isinstance(item, dict) and item.get("task_id")
    ]


def get_workbuddy_task(config: dict[str, Any], session_id: str) -> dict[str, Any]:
    data = workbuddy_request_json(config, f"/openapi/v2/tasks/{session_id}")
    task = data.get("data", data)
    if not isinstance(task, dict):
        raise RuntimeError("WorkBuddy 任务详情格式无效。")
    return task


def extract_acp_messages(value: Any) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            role = node.get("role")
            content = node.get("content")
            if role in {"user", "assistant"}:
                text = claude_text_from_content(content)
                if text:
                    item = {"role": str(role), "text": text}
                    if not found or found[-1] != item:
                        found.append(item)
            for child in node.values():
                visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(value)
    return found


class WorkBuddyACPClient:
    """Minimal ACP client for WorkBuddy Cloud task sessions."""

    def __init__(self, link: str, token: str, timeout_ms: int = 120000) -> None:
        self.link = link
        self.token = token
        self.timeout_seconds = max(2, timeout_ms / 1000)
        self.stream = None
        self.connection_id = ""
        self.next_id = 1
        self.notifications: list[dict[str, Any]] = []

    def __enter__(self) -> "WorkBuddyACPClient":
        request = Request(
            self.link,
            method="GET",
            headers={"Authorization": f"Bearer {self.token}", "Accept": "text/event-stream"},
        )
        try:
            self.stream = urlopen(request, timeout=self.timeout_seconds)
        except (HTTPError, URLError, OSError) as exc:
            raise RuntimeError(f"WorkBuddy ACP 连接失败：{exc}") from exc
        self.connection_id = str(self.stream.headers.get("Acp-Connection-Id") or "")
        return self

    def __exit__(self, *args: Any) -> None:
        if self.stream is not None:
            try:
                self.stream.close()
            except OSError:
                pass
        self.stream = None

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if self.stream is None:
            raise RuntimeError("WorkBuddy ACP 尚未连接。")
        request_id = self.next_id
        self.next_id += 1
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        self._post_json(payload)
        deadline = time.monotonic() + self.timeout_seconds
        while time.monotonic() < deadline:
            line = self.stream.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if not text.startswith("data:"):
                continue
            data = text[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                message = json.loads(data)
            except json.JSONDecodeError:
                continue
            if message.get("method") and message.get("id") is not None:
                self._respond_to_server_request(message)
                continue
            if message.get("method") and "id" not in message:
                self.notifications.append(message)
                continue
            if message.get("id") != request_id:
                continue
            if message.get("error"):
                raise RuntimeError(str(message["error"].get("message") or message["error"]))
            return message.get("result") or {}
        raise RuntimeError(f"WorkBuddy ACP 等待 {method} 响应超时。")

    def _post_json(self, payload: dict[str, Any]) -> None:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Acp-Connection-Id": self.connection_id,
        }
        try:
            request = Request(
                self.link,
                data=json.dumps(payload).encode("utf-8"),
                method="POST",
                headers=headers,
            )
            with urlopen(request, timeout=self.timeout_seconds):
                pass
        except (HTTPError, URLError, OSError) as exc:
            raise RuntimeError(f"WorkBuddy ACP 请求失败：{exc}") from exc

    def _respond_to_server_request(self, message: dict[str, Any]) -> None:
        """Reject unsupported interactive requests instead of leaving the agent blocked."""
        method = str(message.get("method") or "")
        if method == "session/request_permission":
            response = {
                "jsonrpc": "2.0",
                "id": message.get("id"),
                "result": {"outcome": "cancelled"},
            }
        else:
            response = {
                "jsonrpc": "2.0",
                "id": message.get("id"),
                "error": {"code": -32601, "message": f"Unsupported ACP client method: {method}"},
            }
        self._post_json(response)

    def initialize(self) -> dict[str, Any]:
        return self.request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False}
                },
            },
        )


def workbuddy_acp_cwd(config: dict[str, Any]) -> str:
    """The working directory belongs to the remote ACP host, not this machine."""
    cwd = str(config.get("acp_cwd") or "/workspace").strip()
    if not cwd.startswith("/") or "\x00" in cwd:
        raise ValueError("WorkBuddy acp_cwd must be an absolute path on the remote host")
    return cwd


def workbuddy_acp_load(
    config: dict[str, Any],
    session_id: str,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    task = get_workbuddy_task(config, session_id)
    link = str(task.get("link") or "")
    token = str(task.get("token") or workbuddy_access_token(config))
    if not link:
        raise RuntimeError("WorkBuddy 任务没有可用的 ACP link。")
    with WorkBuddyACPClient(link, token, int(config.get("timeout_ms") or 120000)) as client:
        client.initialize()
        loaded = client.request(
            "session/load",
            {"sessionId": session_id, "cwd": workbuddy_acp_cwd(config), "mcpServers": []},
        )
        messages = extract_acp_messages(loaded)
        if not messages:
            messages = extract_acp_messages(client.notifications)
    return task, messages


def build_workbuddy_context_packet(config: dict[str, Any], session_id: str) -> dict[str, Any]:
    try:
        task, messages = workbuddy_acp_load(config, session_id)
    except (RuntimeError, ValueError) as exc:
        return empty_context_packet("workbuddy_cloud", str(exc))
    selected, context = select_context_messages(messages)
    base = workbuddy_task_session(task)
    return {
        "available": bool(context),
        "requires_binding": False,
        "binding_method": "workbuddy-acp",
        "source": "workbuddy_cloud",
        "session_id": session_id,
        "session_title": base["title"],
        "cwd": base["cwd"],
        "updated_at": base["updated_at"],
        "messages": selected,
        "recent_dialogue": recent_dialogue(messages),
        "context": context,
        "char_count": len(context),
        "message_count": len(selected),
        "transcript_path": "",
        "error": "" if context else "ACP 未返回历史消息；只能使用任务元数据。",
    }


def send_workbuddy_prompt(config: dict[str, Any], session_id: str, message: str) -> dict[str, Any]:
    task = get_workbuddy_task(config, session_id)
    link = str(task.get("link") or "")
    token = str(task.get("token") or workbuddy_access_token(config))
    if not link:
        raise RuntimeError("WorkBuddy 任务没有可用的 ACP link。")
    with WorkBuddyACPClient(link, token, int(config.get("timeout_ms") or 120000)) as client:
        client.initialize()
        client.request(
            "session/load",
            {"sessionId": session_id, "cwd": workbuddy_acp_cwd(config), "mcpServers": []},
        )
        result = client.request(
            "session/prompt",
            {"sessionId": session_id, "prompt": [{"type": "text", "text": message}]},
        )
    return {
        "accepted": True,
        "mode": "queue",
        "stop_reason": str(result.get("stopReason") or ""),
        "result": result,
    }


class PromptSidecarHandler(BaseHTTPRequestHandler):
    server_version = f"PromptSidecar/{APP_VERSION}"

    def do_GET(self) -> None:
        try:
            self.require_local_request()
        except RequestError as exc:
            self.respond_json(
                {"ok": False, "error": str(exc), "error_code": exc.code}, exc.status
            )
            return
        parsed = urlparse(self.path)
        if parsed.path == "/api/next-step/plan":
            query = parse_qs(parsed.query)
            source = query.get("source", ["codex"])[0]
            session_id = query.get("session_id", [""])[0]
            try:
                if not session_id:
                    raise ValueError("session_id is required")
                user = resolve_prompt_user(self.headers, query)
                bridge = resolve_bridge(source)
                continuation = bridge.capabilities().get("turn_continuation", {})
                if not continuation.get("analysis"):
                    raise ValueError("当前桥接不支持轮次规划")
                plan = TURN_CONTINUATION.get_plan(bridge, session_id, user)
                self.respond_json({"ok": True, "source": source, "session_id": session_id,
                                   "plan": plan})
            except NextStepError as exc:
                self.respond_json({"ok": False, "error": str(exc), "error_code": exc.code}, 409)
            except ValueError as exc:
                self.respond_json({"ok": False, "error": str(exc)}, 400)
            except (OSError, sqlite3.Error, RuntimeError):
                self.respond_json({"ok": False, "error": "暂时无法读取待办清单。"}, 503)
            return
        if parsed.path == "/api/next-step/delivery":
            query = parse_qs(parsed.query)
            delivery_id = query.get("delivery_id", [""])[0]
            source = query.get("source", ["codex"])[0]
            try:
                result = TURN_CONTINUATION.observe(
                    resolve_bridge(source), delivery_id, resolve_prompt_user(self.headers, query),
                )
            except NextStepError as exc:
                self.respond_json({"ok": False, "error": str(exc), "error_code": exc.code}, 404)
                return
            except (OSError, sqlite3.Error, ValueError, RuntimeError):
                self.respond_json({"ok": False, "error": "暂时无法读取投递状态。"}, 503)
                return
            self.respond_json({"ok": True, **result})
            return
        if parsed.path == "/api/orchestrator/worktrees":
            query = parse_qs(parsed.query)
            run_id = query.get("run_id", [""])[0]
            try:
                records = get_orchestrator_service().store.list_worktrees()
                if run_id:
                    records = [record for record in records if record.get("run_id") == run_id]
                self.respond_json({"ok": True, "worktrees": records})
            except (OSError, sqlite3.Error, StateConflict, ValueError) as exc:
                self.respond_json(
                    {"ok": False, "error": str(exc), "error_code": "orchestrator_unavailable"},
                    status=503,
                )
            return
        run_match = re.fullmatch(r"/api/orchestrator/runs/([^/]+)", parsed.path)
        if run_match:
            try:
                detail = get_orchestrator_service().detail(run_match.group(1))
                self.respond_json({"ok": True, **detail})
            except StateConflict as exc:
                self.respond_json(
                    {"ok": False, "error": str(exc), "error_code": "run_not_found"},
                    status=404,
                )
            except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
                self.respond_json(
                    {"ok": False, "error": str(exc), "error_code": "orchestrator_unavailable"},
                    status=503,
                )
            return
        if parsed.path == "/api/bootstrap":
            port = self.server.server_address[1]
            self.respond_json(
                {
                    "ok": True,
                    "kind": "prompt-sidecar-local",
                    "version": APP_VERSION,
                    "panel_mode": "hosted",
                    "api_base": f"http://127.0.0.1:{port}",
                    "local_only": True,
                    "capabilities": [
                        "sessions",
                        "context",
                        "polish",
                        "next_step",
                        "send",
                        "models",
                        "session_create",
                        "install_status",
                        "discovery",
                        "export_context",
                        "polish_model_selection",
                        "project_space",
                    ],
                }
            )
            return
        if parsed.path == "/api/polish-models":
            query = parse_qs(parsed.query)
            provider_name = query.get("provider", [""])[0].strip()
            try:
                payload = polish_provider_catalog()
                if provider_name:
                    payload["provider"] = provider_name
                    payload["models"] = list_polish_provider_models(provider_name)
            except (BridgeAuthError, OSError, RuntimeError, ValueError) as exc:
                self.respond_json(
                    {"ok": False, "error": str(exc), "error_code": "polish_models_unavailable"},
                    status=HTTPStatus.BAD_GATEWAY,
                )
                return
            self.respond_json({"ok": True, **payload})
            return
        if parsed.path == "/api/install-status":
            self.respond_json(install_status())
            return
        if parsed.path == "/api/discovery":
            try:
                self.respond_json(discover_agents())
            except (OSError, RuntimeError, ValueError) as exc:
                self.respond_json(
                    {"ok": False, "error": str(exc), "error_code": "discovery_unavailable"},
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                )
            return
        if parsed.path == "/api/health":
            runtime = load_runtime_config()
            self.respond_json(
                {
                    "ok": True,
                    "model": runtime["model"],
                    "model_provider": runtime["provider"],
                    "proxy": runtime["base_url"],
                    "bridges": bridge_statuses(),
                }
            )
            return
        if parsed.path == "/api/context":
            query = parse_qs(parsed.query)
            source = query.get("source", [""])[0].strip() or None
            session_id = query.get("session_id", [""])[0].strip() or None
            if source:
                try:
                    packet = resolve_bridge(source).build_context_packet(session_id)
                except ValueError as exc:
                    self.respond_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                    return
            else:
                packet = build_context_packet(session_id=session_id)
            packet.setdefault("source", source or "codex")
            self.respond_json(packet)
            return
        if parsed.path == "/api/sessions":
            query = parse_qs(parsed.query)
            source = query.get("source", [""])[0].strip() or None
            self.respond_json({"ok": True, "sessions": list_all_sessions(source)})
            return
        if parsed.path == "/api/models":
            query = parse_qs(parsed.query)
            source = query.get("source", [""])[0].strip() or "codex"
            try:
                bridge = resolve_bridge(source)
                list_models = getattr(bridge, "list_models", None)
                if not callable(list_models):
                    raise ValueError(f"{source} 不支持自动发现模型。")
                catalog = list_models()
            except ValueError as exc:
                self.respond_json(
                    {"ok": False, "error": str(exc)},
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            except (OSError, RuntimeError) as exc:
                self.respond_json(
                    {"ok": False, "error": str(exc)},
                    status=HTTPStatus.BAD_GATEWAY,
                )
                return
            self.respond_json({"ok": True, "source": source, **catalog})
            return
        if parsed.path == "/api/config":
            self.respond_json({
                "ok": True,
                "bridges": public_bridge_configs(),
            })
            return
        if parsed.path in {"/api/prompt-config", "/api/prompt-config/export"}:
            query = parse_qs(parsed.query)
            try:
                user = resolve_prompt_user(self.headers, query)
            except ValueError as exc:
                self.respond_json(
                    {"ok": False, "error": str(exc), "error_code": "invalid_prompt_user"},
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            try:
                if parsed.path == "/api/prompt-config/export":
                    document = export_prompt_settings(user)
                    self.respond_json(
                        {"ok": True, "user_id": user, "document": document}
                    )
                    return
                payload = prompt_config_payload(user)
            except (OSError, ValueError, RuntimeError) as exc:
                self.respond_json(
                    {"ok": False, "error": str(exc), "error_code": "prompt_config_unavailable"},
                    status=HTTPStatus.INTERNAL_SERVER_ERROR,
                )
                return
            self.respond_json({"ok": True, **payload})
            return
        self.serve_static(parsed.path)

    def do_DELETE(self) -> None:
        try:
            self.require_local_request()
        except RequestError as exc:
            self.respond_json(
                {"ok": False, "error": str(exc), "error_code": exc.code}, exc.status,
            )
            return
        parsed = urlparse(self.path)
        match = re.fullmatch(r"/api/orchestrator/worktrees/([^/]+)", parsed.path)
        if not match:
            self.respond_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        query = parse_qs(parsed.query)
        backup_dirty = query.get("backup_dirty", ["false"])[0].casefold() == "true"
        try:
            deleted = get_orchestrator_service().delete_worktree(
                match.group(1), backup_dirty=backup_dirty,
            )
            self.respond_json({"ok": True, "worktree": deleted})
        except StateConflict as exc:
            self.respond_json(
                {"ok": False, "error": str(exc), "error_code": "worktree_not_found"},
                status=404,
            )
        except (WorktreeError, ValueError) as exc:
            self.respond_json(
                {"ok": False, "error": str(exc), "error_code": "worktree_not_cleanable"},
                status=409,
            )
        except (OSError, sqlite3.Error, RuntimeError) as exc:
            self.respond_json(
                {"ok": False, "error": str(exc), "error_code": "orchestrator_unavailable"},
                status=503,
            )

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

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        orchestrator_path = path.startswith("/api/orchestrator/")
        if not orchestrator_path and path not in {
            "/api/polish",
            "/api/next-step",
            "/api/next-step/plan",
            "/api/send",
            "/api/config",
            "/api/prompt-config",
            "/api/project-space",
            "/api/context-overview",
            "/api/prompt-config/import",
            "/api/prompt-preview",
            "/api/sessions/new",
        }:
            self.respond_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        body: dict[str, Any] = {}
        polish_meta: dict[str, str] = {}
        try:
            self.require_local_request()
            request_query = parse_qs(urlparse(self.path).query)
            prompt_user = resolve_prompt_user(self.headers, request_query)
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY_BYTES:
                raise ValueError("Invalid request size")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("Request body must be an object")
            if path == "/api/orchestrator/plans":
                source = str(body.get("source") or "").strip()
                session_id = str(body.get("session_id") or "").strip()
                task_id = str(body.get("task_id") or "").strip()
                policy = body.get("policy") or {}
                if not source or not session_id:
                    raise ValueError("source and session_id are required")
                if not isinstance(policy, dict):
                    raise ValueError("policy must be an object")
                run = get_orchestrator_service().create_run(
                    source=source,
                    session_id=session_id,
                    user_id=prompt_user,
                    task_id=task_id,
                    max_workers=body.get("max_workers", 1),
                    policy=policy,
                )
                self.respond_json({"ok": True, "run": run})
                return
            run_action = re.fullmatch(
                r"/api/orchestrator/runs/([^/]+)/(start|pause|resume|policy|recover)", path,
            )
            if run_action:
                run_id, action = run_action.groups()
                service = get_orchestrator_service()
                if action == "start":
                    run = service.start_run(run_id)
                elif action == "pause":
                    run = service.pause_run(run_id)
                elif action == "resume":
                    run = service.resume_run(run_id)
                elif action == "policy":
                    run = service.set_auto_accept_l1(
                        run_id, body.get("auto_accept_l1"),
                    )
                else:
                    run = service.recover_run(
                        run_id,
                        reason=str(body.get("reason") or "用户恢复异常运行").strip(),
                    )
                self.respond_json({"ok": True, "run": run})
                return
            item_action = re.fullmatch(
                r"/api/orchestrator/items/([^/]+)/(approve|retry)", path,
            )
            if item_action:
                item_id, action = item_action.groups()
                run_id = str(body.get("run_id") or "").strip()
                if not run_id:
                    raise ValueError("run_id is required")
                if action == "approve":
                    try:
                        plan = get_orchestrator_service().approve_item(
                            run_id, item_id, reason=str(body.get("reason") or "").strip(),
                        )
                        self.respond_json({"ok": True, "plan": plan})
                    except ValueError as exc:
                        self.respond_json(
                            {
                                "ok": False, "error": str(exc),
                                "error_code": "approval_not_available",
                            },
                            status=409,
                        )
                    return
                reason = str(body.get("reason") or "").strip()
                attempt = get_orchestrator_service().retry(
                    run_id, item_id, reason=reason,
                )
                self.respond_json({"ok": True, "attempt": attempt})
                return
            selection = project_selection(body)
            project_keys = {
                "project_space", "project_fingerprint", "project_root",
                "target_files", "references", "rules", "root",
            }
            project_requested = selection is not None or any(key in body for key in project_keys)
            hosted_overview = (
                path == "/api/context-overview"
                and self.is_hosted_origin()
                and not project_requested
            )
            if not hosted_overview and (
                selection is not None
                or path in {"/api/project-space", "/api/context-overview"}
                or "project_fingerprint" in body
            ):
                self.require_project_origin()
            if path == "/api/polish":
                polish_meta = polish_request_metadata(body, self.headers)
            if path in {"/api/project-space", "/api/context-overview"}:
                source = str(body.get("source") or "").strip() or None
                session_id = str(body.get("session_id") or "").strip() or None
                bridge, packet = read_project_target(source, session_id)
                preview = (
                    hosted_context_project_space(bridge, packet)
                    if hosted_overview
                    else prepare_preview(
                        project_evidence_for_target(bridge, packet, selection or {})
                    )
                )
                if path == "/api/context-overview":
                    skills = SKILL_CATALOGS.read(bridge, packet, refresh=body.get("refresh_skills") is True)
                    draft = body.get("draft", "")
                    if not isinstance(draft, str):
                        raise ValueError("draft 必须是字符串")
                    runtime_packet = {**packet, "cwd": ""} if hosted_overview else packet
                    runtime = build_runtime_context(
                        bridge, runtime_packet, source or "", preview
                    )
                    memory = (
                        hosted_context_memory()
                        if hosted_overview
                        else build_memory_context(
                            preview,
                            draft,
                            packet.get("messages", []),
                            recent_dialogue=packet.get("recent_dialogue"),
                        )
                    )
                    self.respond_json({
                        "ok": True,
                        "project_space": preview,
                        "skills": skills,
                        "runtime": runtime,
                        "memory": memory,
                    })
                else:
                    self.respond_json({"ok": True, **preview})
                return
            if path == "/api/config":
                save_sidecar_config(body.get("bridges"))
                self.respond_json({
                    "ok": True,
                    "bridges": public_bridge_configs(),
                })
                return
            if path == "/api/prompt-config":
                self.respond_json(
                    {"ok": True, **save_prompt_settings(body, prompt_user)}
                )
                return
            if path == "/api/prompt-config/import":
                self.respond_json(
                    {"ok": True, **import_prompt_settings(body, prompt_user)}
                )
                return
            if path == "/api/prompt-preview":
                self.respond_json(
                    {"ok": True, **prompt_preview_payload(body, prompt_user)}
                )
                return
            if path == "/api/next-step/plan":
                source = str(body.get("source") or "codex").strip()
                session_id = str(body.get("session_id") or "").strip()
                if not session_id:
                    raise ValueError("session_id is required")
                bridge = resolve_bridge(source)
                if not bridge.capabilities().get("turn_continuation", {}).get("analysis"):
                    raise ValueError("当前桥接不支持轮次规划")
                result = TURN_CONTINUATION.update_plan(bridge, session_id, body, prompt_user)
                self.respond_json({"ok": True, "source": source, "session_id": session_id,
                                   "plan": result})
                return
            if path == "/api/next-step":
                polish_provider, polish_model = requested_polish_model(body)
                model_used: dict[str, str] = {}

                def generate(prompt: str) -> dict[str, Any]:
                    if not polish_provider:
                        return parse_json_object(call_model(prompt))
                    try:
                        raw = call_model(prompt, provider_name=polish_provider, model_id=polish_model)
                    except (ValueError, RuntimeError) as exc:
                        status = (HTTPStatus.BAD_REQUEST if isinstance(exc, ValueError)
                                  else HTTPStatus.BAD_GATEWAY)
                        raise RequestError("polish_model_failed", str(exc), status) from exc
                    parsed = parse_json_object(raw)
                    model_used.update(polish_provider=polish_provider, polish_model=polish_model)
                    return parsed

                source = str(body.get("source", "")).strip() or "codex"
                session_id = str(body.get("session_id", "")).strip()
                bridge = resolve_bridge(source)
                continuation = bridge.capabilities().get("turn_continuation")
                if session_id and continuation and continuation["analysis"]:
                    answer = str(body.get("answer", "")).strip()
                    analysis_id = str(body.get("analysis_id", "")).strip()
                    if len(answer) > 4_000 or bool(answer) != bool(analysis_id):
                        raise ValueError("请填写待决事项的答复，最多 4000 字。")
                    settings = load_prompt_settings(prompt_user)["effective"]
                    mode = str(body.get("mode", settings["defaults"]["mode"]))
                    style, structure = resolve_output_selection(body, settings["defaults"])
                    space = None
                    bridge, packet = read_project_target(source, session_id)
                    if selection is not None:
                        space = project_evidence_for_target(bridge, packet, selection)
                    for field in ("direction", "selected_item_id", "task_id"):
                        if (not isinstance(body.get(field, ""), str)
                                or len(body.get(field, "")) > 4_000):
                            raise ValueError(f"{field} 必须是最多 4000 字符的文本")
                    if "plan_version" in body and type(body["plan_version"]) is not int:
                        raise ValueError("plan_version 必须是整数")
                    result = TURN_CONTINUATION.analyze(
                        bridge, session_id, generate, analysis_id, answer,
                        mode_instructions=prompt_mode_instructions(mode, settings["modes"]),
                        output_contract=prompt_output_contract(
                            style, structure, settings["styles"][style],
                        ),
                        project_space=space,
                        skills=SkillMatching(SKILL_CATALOGS.latest(bridge, packet)),
                        user_id=prompt_user, direction=body.get("direction", "").strip(),
                        selected_item_id=body.get("selected_item_id", ""),
                        task_id=body.get("task_id", ""), plan_version=body.get("plan_version"),
                    )
                    self.respond_json({
                        "ok": True, "source": source, "session_id": session_id,
                        **result, **model_used,
                    })
                    return
                supplied_context = str(body.get("context", "")).strip()
                if body.get("analysis_id") or body.get("answer"):
                    raise NextStepError("next_step_stale", "草稿已过期，请重新分析下一步。")
                space = None
                if session_id or selection is not None:
                    bridge, context_packet = read_project_target(source, session_id or None)
                else:
                    bridge = resolve_bridge(source)
                    context_packet = bridge.build_context_packet(None)
                if not session_id and supplied_context:
                    context_packet = {**context_packet, "context": supplied_context}
                if selection is not None:
                    space = project_evidence_for_target(bridge, context_packet, selection)
                result = generate_next_step(
                    source=source,
                    session_id=session_id,
                    context_packet=context_packet,
                    project_space=space,
                    generate=generate,
                    skills=SkillMatching(SKILL_CATALOGS.latest(bridge, context_packet)),
                )
                if space is not None:
                    result["project_fingerprint"] = project_fingerprint(space)
                self.respond_json(
                    {
                        "ok": True,
                        "source": source,
                        "session_id": session_id,
                        "cwd": context_packet.get("cwd", ""),
                        "session_title": context_packet.get("session_title", ""),
                        **result,
                        **model_used,
                    }
                )
                return
            if path == "/api/sessions/new":
                source = str(body.get("source", "")).strip() or "codex"
                model_id = str(body.get("model_id", "")).strip()
                cwd = str(body.get("cwd", "")).strip()
                bridge = resolve_bridge(source)
                create_session = getattr(bridge, "create_session", None)
                if not callable(create_session):
                    raise ValueError(f"{source} 不支持新建会话。")
                created = create_session(model_id=model_id, cwd=cwd)
                self.respond_json({"ok": True, "source": source, **created})
                return
            if path == "/api/send":
                source = str(body.get("source", "")).strip() or "codex"
                session_id = str(body.get("session_id", "")).strip()
                message = body.get("message", "")
                mode = str(body.get("mode", "queue")).strip() or "queue"
                if mode not in ALLOWED_SEND_MODES:
                    raise ValueError("Unsupported send mode")
                if not session_id:
                    raise ValueError("session_id is required")
                if not isinstance(message, str) or not message.strip() or "\x00" in message:
                    raise ValueError("Message is required")
                bridge = resolve_bridge(source)
                fingerprint = ""
                if ("project_fingerprint" in body
                        or ("analysis_id" in body and selection is not None)):
                    packet = bridge.build_context_packet(session_id)
                    if packet.get("session_id") != session_id:
                        raise RequestError("project_changed", "无法重新核对目标会话，请刷新并重新生成")
                    space = project_evidence_for_target(bridge, packet, selection or {})
                    fingerprint = project_fingerprint(space)
                    if ("project_fingerprint" in body
                            and fingerprint != body["project_fingerprint"]):
                        raise RequestError("project_changed", "目标 worktree 或项目来源已变化，请重新生成")
                if "analysis_id" in body:
                    analysis_id = body["analysis_id"]
                    if (not isinstance(analysis_id, str) or not analysis_id
                            or len(message) > 32_768 or len(message.encode()) > 48_000):
                        raise ValueError("下一轮请求需要有效草稿，正文最多 32768 字符且不超过 48000 字节。")
                    result = TURN_CONTINUATION.send(
                        bridge, session_id, analysis_id, message, mode,
                        project_fingerprint=fingerprint, user_id=prompt_user,
                    )
                    self.respond_json({"ok": True, "source": source, "mode": mode, **result})
                    return
                message = message.strip()
                model_id, effective_model = model_plan_for_send(bridge, source)
                send_request: BridgeSendRequest = {
                    "source": source,
                    "session_id": session_id,
                    "message": message,
                    "mode": mode,
                    "model_id": model_id or "",
                }
                sent = bridge.send(send_request)
                sent.setdefault("effective_model", effective_model)
                sent.update(verified_session_model(bridge, session_id))
                self.respond_json(
                    {
                        "ok": True,
                        "queued": True,
                        "source": source,
                        "mode": mode,
                        "session_id": session_id,
                        **sent,
                    }
                )
                return

            source = str(body.get("source", "")).strip() or None
            session_id = str(body.get("session_id", "")).strip() or None
            draft = str(body.get("draft", "")).strip()
            polish_provider, polish_model = requested_polish_model(body)
            prompt_defaults = load_prompt_settings(prompt_user)["effective"]["defaults"]
            mode = str(body.get("mode", prompt_defaults["mode"]))
            use_context = bool(body.get("use_context", True))
            supplied_context = str(
                body.get("supplied_context", body.get("context", ""))
            ).strip()
            output_style, output_structure = resolve_output_selection(body, prompt_defaults)
            if not draft:
                raise ValueError("Draft is required")
            if mode not in ALLOWED_MODES:
                raise ValueError("Unsupported mode")
            context = supplied_context if use_context else ""
            project_response = {}
            space = None
            target_cwd = ""
            bridge, packet = None, {}
            # Explicit supplied context is also used by headless callers without a local bridge.
            headless_context = bool(supplied_context and "supplied_context" in body)
            if selection is not None or (session_id and use_context and not headless_context):
                bridge, packet = read_project_target(source, session_id)
            if selection is not None:
                space = project_evidence_for_target(bridge, packet, selection)
                target_cwd = str(packet.get("cwd") or "")
                if session_id:
                    context = packet.get("context", "") if use_context else ""
            elif use_context and not context:
                if session_id and source:
                    context = packet.get("context", "")
                elif source:
                    context = resolve_bridge(source).build_context_packet(session_id)["context"]
                else:
                    context = build_context_packet(session_id=session_id)["context"]
            skills = SkillMatching(
                SKILL_CATALOGS.latest(bridge, packet) if use_context else {"status": "disabled"}
            )
            try:
                runtime = load_runtime_config(
                    provider_name=polish_provider,
                    model_id=polish_model,
                )
            except ValueError as exc:
                self.respond_json(
                    {
                        "ok": False,
                        "error": str(exc),
                        "error_code": "polish_model_failed",
                        "polish_provider": polish_provider,
                        "polish_model": polish_model,
                        **(polish_meta or polish_request_metadata(body, self.headers)),
                    },
                    status=HTTPStatus.BAD_REQUEST,
                )
                return
            request_prompt = build_request_prompt(
                draft,
                mode,
                context,
                output_style,
                output_structure,
                prompt_user,
            )
            started = time.perf_counter()

            def generate_polish(prompt: str) -> str:
                if polish_provider:
                    return call_model(
                        prompt, provider_name=runtime["provider"], model_id=runtime["model"],
                    )
                return call_model(prompt)

            try:
                polished_text, draft_analysis, preview, skill_matching = (
                    generate_polished_prompt(request_prompt, space, generate_polish, skills)
                )
                if space is not None:
                    project_response = {"project_space": preview,
                                        "project_fingerprint": project_fingerprint(space)}
            except RuntimeError as exc:
                self.respond_json(
                    {
                        "ok": False,
                        "error": str(exc),
                        "error_code": "polish_model_failed",
                        "polish_provider": runtime["provider"],
                        "polish_model": runtime["model"],
                        **(polish_meta or polish_request_metadata(body, self.headers)),
                    },
                    status=HTTPStatus.BAD_GATEWAY,
                )
                return
            polished = ensure_agent_prompt_result(polished_text, mode)
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            self.respond_json(
                {
                    "ok": True,
                    "polished": polished,
                    "draft_analysis": draft_analysis,
                    "skill_matching": skill_matching,
                    "mode": mode,
                    **polish_meta,
                    "source": source or "codex",
                    "session_id": session_id,
                    "cwd": target_cwd,
                    **project_response,
                    "used_context": use_context,
                    "context_used": bool(context),
                    "context_chars": len(context),
                    "output_style": output_style,
                    "output_structure": output_structure,
                    "polish_provider": runtime["provider"],
                    "polish_model": runtime["model"],
                    "elapsed_ms": elapsed_ms,
                }
            )
        except NextStepError as exc:
            self.respond_json({"ok": False, "error": str(exc), "error_code": exc.code}, 409)
        except RequestError as exc:
            response = {"ok": False, "error": str(exc), "error_code": exc.code}
            if path == "/api/polish":
                response.update(polish_meta or polish_request_metadata(body, self.headers))
            self.respond_json(response, exc.status)
        except BridgeAuthError as exc:
            status = HTTPStatus.UNAUTHORIZED
            response = {"ok": False, "error": str(exc)}
            if path == "/api/polish":
                response.update(polish_meta or polish_request_metadata(body, self.headers))
            self.respond_json(response, status=status)
            return
        except BridgeUnavailableError as exc:
            status = HTTPStatus.SERVICE_UNAVAILABLE
            response = {"ok": False, "error": str(exc)}
            if path == "/api/polish":
                response.update(polish_meta or polish_request_metadata(body, self.headers))
            self.respond_json(response, status=status)
            return
        except (StateConflict, WorktreeError) as exc:
            self.respond_json(
                {"ok": False, "error": str(exc), "error_code": "orchestrator_conflict"},
                status=409,
            )
        except (OSError, sqlite3.Error) as exc:
            self.respond_json({"ok": False, "error": "本地存储暂不可用，请稍后重试。"}, 503)
        except (ValueError, RuntimeError, json.JSONDecodeError) as exc:
            status = HTTPStatus.BAD_GATEWAY if isinstance(exc, RuntimeError) else HTTPStatus.BAD_REQUEST
            response = {"ok": False, "error": str(exc)}
            if path == "/api/polish":
                response.update(polish_meta or polish_request_metadata(body, self.headers))
            self.respond_json(response, status=status)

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
                normalized = _normalized_origin(origin)
                loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
                same_origin = loopback and parsed.netloc == host.netloc
                hosted_origin = normalized in panel_allowed_origins()
                if not same_origin and not hosted_origin:
                    raise ValueError("invalid origin")
        except ValueError as exc:
            raise RequestError("local_request_required", "仅允许同源本机请求", 403) from exc

    def is_hosted_origin(self) -> bool:
        origin = self.headers.get("Origin", "")
        host = self.headers.get("Host", "")
        if not origin:
            return False
        try:
            return (
                urlsplit(origin).netloc != host
                and _normalized_origin(origin) in panel_allowed_origins()
            )
        except ValueError:
            return False

    def require_project_origin(self) -> None:
        """Project file access is limited to the connector's own local UI/clients."""
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        fetch_site = self.headers.get("Sec-Fetch-Site")
        if (origin and urlsplit(origin).netloc != host) or fetch_site not in (None, "same-origin"):
            raise RequestError("project_local_only", "请在本机 Sidecar 页面使用项目空间", 403)

    def serve_static(self, path: str) -> None:
        relative = "index.html" if path in {"", "/"} else path.lstrip("/")
        ui_assets = {"index.html", "app.js", "theme.js", "styles.css", "favicon.svg", "prompt-flow.svg"}
        if relative not in ui_assets:
            self.respond_json({"error": "Not found"}, status=HTTPStatus.NOT_FOUND)
            return
        web_root = APP_ROOT / "frontend"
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

    def respond_json(self, data: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            origin = _normalized_origin(self.headers.get("Origin", ""))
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
        return (loopback and parsed.netloc == host.netloc) or origin in panel_allowed_origins()

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        safe_path = request_path_without_query(self.path)
        requestline = f"{self.command} {safe_path} {self.request_version}"
        self.log_message('"%s" %s %s', requestline, str(code), str(size))

    def log_message(self, format: str, *args: Any) -> None:
        print(f"[prompt-sidecar] {self.address_string()} {format % args}")


def ensure_config_file() -> None:
    """Create the ignored local config from the public example when possible."""
    if CONFIG_PATH.exists():
        return
    try:
        if CONFIG_EXAMPLE_PATH.exists():
            content = CONFIG_EXAMPLE_PATH.read_text(encoding="utf-8")
        else:
            content = json.dumps(DEFAULT_SIDECAR_CONFIG, ensure_ascii=False, indent=4) + "\n"
        CONFIG_PATH.write_text(content, encoding="utf-8")
    except OSError:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local Prompt Sidecar UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9876)
    args = parser.parse_args()
    ensure_config_file()
    server = ThreadingHTTPServer((args.host, args.port), PromptSidecarHandler)
    print(f"Prompt Sidecar: http://{args.host}:{args.port}")
    orchestrator = get_orchestrator_service()
    configured_interval = load_sidecar_config().get("orchestrator", {}).get(
        "poll_interval_seconds", 1.0,
    )
    try:
        orchestrator.poll_interval = max(0.05, float(configured_interval))
    except (TypeError, ValueError):
        pass
    orchestrator.start_background()
    try:
        server.serve_forever()
    finally:
        orchestrator.stop_background()


if __name__ == "__main__":
    main()
