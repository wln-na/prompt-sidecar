"""User-scoped persistence and JSON interchange for prompt settings."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROMPT_SETTINGS_SCHEMA = "prompt-sidecar.prompt-settings"
PROMPT_SETTINGS_SCHEMA_VERSION = 1
DEFAULT_PROMPT_USER = "local"
PROMPT_USER_HEADER = "X-Prompt-Sidecar-User"
_PROMPT_USER_PATTERN = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
_OVERRIDE_KEYS = {"modes", "styles", "general_preferences", "defaults"}
_DOCUMENT_KEYS = {
    "schema",
    "schema_version",
    "user_id",
    "exported_at",
    "overrides",
}


def normalize_prompt_user(value: Any) -> str:
    user = str(value or "").strip()
    if not _PROMPT_USER_PATTERN.fullmatch(user):
        raise ValueError(
            "user must be 1-64 characters using letters, digits, dot, underscore, @ or hyphen"
        )
    return user


def resolve_prompt_user(
    headers: Mapping[str, str],
    query: Mapping[str, list[str]] | None = None,
) -> str:
    header_user = headers.get(PROMPT_USER_HEADER, "") if headers else ""
    query_values = (query or {}).get("user", [])
    query_user = query_values[0] if query_values else ""
    return normalize_prompt_user(header_user or query_user or DEFAULT_PROMPT_USER)


def prompt_profile_path(root: Path, user: str) -> Path:
    safe_user = normalize_prompt_user(user)
    digest = hashlib.sha256(safe_user.encode("utf-8")).hexdigest()[:32]
    return root / f"{digest}.json"


def read_prompt_profile(root: Path, user: str) -> dict[str, Any] | None:
    path = prompt_profile_path(root, user)
    if not path.exists():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"用户提示词配置无法读取：{exc}") from exc
    if not isinstance(document, dict):
        raise ValueError("用户提示词配置必须是 JSON 对象")
    if document.get("schema") != PROMPT_SETTINGS_SCHEMA:
        raise ValueError("用户提示词配置 schema 不受支持")
    if document.get("schema_version") != PROMPT_SETTINGS_SCHEMA_VERSION:
        raise ValueError("用户提示词配置 schema_version 不受支持")
    if document.get("user_id") != user:
        raise ValueError("用户提示词配置身份不匹配")
    overrides = document.get("overrides")
    if not isinstance(overrides, dict):
        raise ValueError("用户提示词配置 overrides 必须是对象")
    return overrides


def write_prompt_profile(root: Path, user: str, overrides: dict[str, Any]) -> None:
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    document = {
        "schema": PROMPT_SETTINGS_SCHEMA,
        "schema_version": PROMPT_SETTINGS_SCHEMA_VERSION,
        "user_id": normalize_prompt_user(user),
        "overrides": overrides,
    }
    path = prompt_profile_path(root, user)
    temporary_path = ""
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=root,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = temporary.name
            temporary.write(json.dumps(document, ensure_ascii=False, indent=4) + "\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, path)
    except OSError:
        if temporary_path:
            try:
                os.unlink(temporary_path)
            except OSError:
                pass
        raise


def export_prompt_document(user: str, overrides: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema": PROMPT_SETTINGS_SCHEMA,
        "schema_version": PROMPT_SETTINGS_SCHEMA_VERSION,
        "user_id": normalize_prompt_user(user),
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "overrides": json.loads(json.dumps(overrides)),
    }


def imported_prompt_overrides(
    document: Any,
    *,
    allowed_modes: set[str],
    allowed_styles: set[str],
    max_chars: int,
) -> dict[str, Any]:
    if not isinstance(document, dict):
        raise ValueError("导入文件必须是 JSON 对象")
    unknown_document_keys = set(document) - _DOCUMENT_KEYS
    if unknown_document_keys:
        raise ValueError("导入文件包含不支持的顶层字段")
    if document.get("schema") != PROMPT_SETTINGS_SCHEMA:
        raise ValueError("导入文件 schema 不受支持")
    if document.get("schema_version") != PROMPT_SETTINGS_SCHEMA_VERSION:
        raise ValueError("导入文件 schema_version 不受支持")
    overrides = document.get("overrides")
    if not isinstance(overrides, dict):
        raise ValueError("导入文件 overrides 必须是对象")
    unknown_override_keys = set(overrides) - _OVERRIDE_KEYS
    if unknown_override_keys:
        raise ValueError("导入文件包含不支持的配置项")

    modes = overrides.get("modes", {})
    styles = overrides.get("styles", {})
    defaults = overrides.get("defaults", {})
    preferences = overrides.get("general_preferences", "")
    if not isinstance(modes, dict) or set(modes) - allowed_modes:
        raise ValueError("导入文件包含不支持的模式")
    if not isinstance(styles, dict) or set(styles) - allowed_styles:
        raise ValueError("导入文件包含不支持的风格")
    if not isinstance(defaults, dict) or set(defaults) - {
        "mode",
        "style",
        "output_structure",
    }:
        raise ValueError("导入文件包含不支持的默认选项")
    if not isinstance(preferences, str) or len(preferences) > max_chars:
        raise ValueError("导入文件通用偏好无效或过长")
    for name, values in (("mode", modes), ("style", styles)):
        for key, value in values.items():
            if not isinstance(value, str):
                raise ValueError(f"导入文件的 {name}.{key} 必须是字符串")
            if len(value) > max_chars:
                raise ValueError(f"导入文件的 {name}.{key} 过长")
    if "mode" in defaults and defaults["mode"] not in allowed_modes:
        raise ValueError("导入文件默认模式不受支持")
    if "style" in defaults and defaults["style"] not in allowed_styles:
        raise ValueError("导入文件默认风格不受支持")
    structure = defaults.get("output_structure")
    if structure is not None:
        if not isinstance(structure, (str, list)):
            raise ValueError("导入文件 output_structure 类型无效")
        if isinstance(structure, list) and not all(
            isinstance(item, str) for item in structure
        ):
            raise ValueError("导入文件 output_structure 必须只包含字符串")
    return json.loads(json.dumps(overrides))
