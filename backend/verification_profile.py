"""Select verification commands that match the files an item may change."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import PurePosixPath
from typing import Iterable

DOCS_ONLY = "docs_only"
REPOSITORY_GOVERNANCE = "repository_governance"
RELEASE = "release"
CODE = "code"
READ_ONLY = "read_only"

DOCUMENT_SUFFIXES = {".md", ".mdx", ".markdown", ".rst", ".adoc"}
AUTO_AUTHORIZATION_POLICY_VERSION = 1
_SAFE_GIT_OPTIONS = {
    "status": {
        "--short", "-s", "--porcelain", "--branch", "-b", "--show-stash",
        "--untracked-files=no", "--untracked-files=normal", "--untracked-files=all",
        "--ignored=no", "--ignored=traditional", "--ignored=matching",
        "--column", "--no-column", "--ahead-behind", "--no-ahead-behind",
        "--renames", "--no-renames", "-z", "--no-optional-locks",
    },
    "diff": {
        "--stat", "--shortstat", "--numstat", "--name-only", "--name-status",
        "--cached", "--staged", "--check", "--quiet", "--exit-code",
        "--no-ext-diff", "--no-textconv", "--no-color", "--color=never",
        "--word-diff", "--ignore-space-at-eol", "--ignore-all-space",
        "--ignore-blank-lines", "--diff-filter=A", "--diff-filter=M",
        "--diff-filter=D", "--find-renames", "-M", "-z", "--", "-U0",
    },
    "log": {
        "--oneline", "--decorate", "--no-decorate", "--stat", "--shortstat",
        "--numstat", "--name-only", "--name-status", "--no-color",
        "--color=never", "--all", "--graph", "--reverse", "--no-merges",
        "--first-parent", "--pretty=oneline", "--", "-z",
    },
    "rev-list": {
        "--count", "--all", "--first-parent", "--no-merges", "--reverse",
        "--topo-order", "--date-order",
    },
    "rev-parse": {
        "--verify", "--quiet", "--short", "--abbrev-ref", "--show-toplevel",
        "--show-prefix", "--show-cdup", "--git-dir", "--is-inside-work-tree",
        "--is-bare-repository", "--is-shallow-repository",
        "--show-superproject-working-tree", "--",
    },
}
_SAFE_GIT_OPTION_PREFIXES = {
    "status": ("--porcelain=", "--untracked-files=", "--ignored="),
    "diff": (
        "--diff-filter=", "--word-diff=", "--max-count=", "--unified=",
        "--find-renames=",
    ),
    "log": ("--max-count=", "--since=", "--until=", "--author=", "--grep="),
    "rev-list": ("--max-count=", "--since=", "--until="),
    "rev-parse": ("--short=", "--abbrev-ref="),
}


def _path(value: object) -> str:
    if not isinstance(value, str):
        return ""
    path = value.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def is_documentation_path(value: object) -> bool:
    path = _path(value)
    if not path:
        return False
    return PurePosixPath(path).suffix.lower() in DOCUMENT_SUFFIXES


def is_repository_governance_path(value: object) -> bool:
    path = _path(value).lower()
    return bool(
        path in {"manifest.yaml", "manifest.yml"}
        or path.startswith("projects/")
    )


def is_release_path(value: object) -> bool:
    path = _path(value).lower()
    return "/deploy/releases/" in f"/{path}" or path.endswith((".zip", ".tar", ".tgz"))


def derive_verification_profile(write_paths: Iterable[object]) -> str:
    paths = [path for path in (_path(value) for value in write_paths) if path]
    if not paths:
        return READ_ONLY
    if any(is_release_path(path) for path in paths):
        return RELEASE
    if any(is_repository_governance_path(path) for path in paths):
        return REPOSITORY_GOVERNANCE
    if all(is_documentation_path(path) for path in paths):
        return DOCS_ONLY
    return CODE


def default_verification_commands(write_paths: Iterable[object]) -> list[list[str]]:
    paths = {path.rstrip("/") for value in write_paths if (path := _path(value))}
    if not paths:
        return []
    if paths == {".git"}:
        return [["git", "status", "--short"], ["git", "log", "-n1", "--oneline"]]
    return [
        ["git", "diff", "--no-ext-diff", "--no-textconv", "--check"],
        ["git", "diff", "--cached", "--no-ext-diff", "--no-textconv", "--check"],
    ]


def is_repository_governance_command(command: object) -> bool:
    if not isinstance(command, list):
        return False
    return any(
        isinstance(part, str)
        and (
            part.replace("\\", "/").lower().endswith("check_repo_policy.py")
            or "repo_policy" in part.lower()
        )
        for part in command
    )


def is_auto_authorized_verification_command(command: object) -> bool:
    """Return whether an argv can run without a separate command approval."""
    if (
        not isinstance(command, list)
        or len(command) < 2
        or not all(isinstance(part, str) and part for part in command)
        or any("\x00" in part or "\n" in part or "\r" in part for part in command)
        or command[0] != "git"
    ):
        return False
    subcommand = command[1]
    allowed = _SAFE_GIT_OPTIONS.get(subcommand)
    prefixes = _SAFE_GIT_OPTION_PREFIXES.get(subcommand, ())
    if allowed is None:
        return False
    for part in command[2:]:
        if part in allowed or part in {"--"}:
            continue
        if part.startswith("-"):
            if any(part.startswith(prefix) for prefix in prefixes) and not re.search(
                r"[\s;&|`$<>]", part,
            ):
                continue
            if subcommand == "log" and re.fullmatch(r"-n\d+", part):
                continue
            if subcommand == "diff" and re.fullmatch(r"-U\d+", part):
                continue
            return False
        if re.search(r"[\x00-\x1f]", part):
            return False
    return True


def verification_command_digest(commands: object) -> str:
    encoded = json.dumps(
        commands, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_verification_authorization(commands: object) -> dict:
    return {
        "mode": "auto_read_only",
        "source": "user_setting",
        "policy_version": AUTO_AUTHORIZATION_POLICY_VERSION,
        "command_digest": verification_command_digest(commands),
        "command_count": len(commands) if isinstance(commands, list) else 0,
    }


def validate_verification_authorization(policy: dict) -> tuple[bool, str]:
    commands = policy.get("verification_allowlist", [])
    if not policy.get("auto_authorize_read_only"):
        return True, ""
    if not isinstance(commands, list) or not commands:
        return False, "Auto authorization requires verification commands"
    if not all(is_auto_authorized_verification_command(command) for command in commands):
        return False, "Only strict read-only git commands can be auto-authorized"
    authorization = policy.get("verification_authorization")
    if not isinstance(authorization, dict):
        return False, "Verification authorization metadata is missing"
    if authorization.get("mode") != "auto_read_only":
        return False, "Verification authorization mode is invalid"
    if authorization.get("policy_version") != AUTO_AUTHORIZATION_POLICY_VERSION:
        return False, "Verification authorization policy is stale"
    if authorization.get("command_digest") != verification_command_digest(commands):
        return False, "Verification authorization digest does not match commands"
    return True, ""


def filter_verification_commands(
    commands: Iterable[list[str]], profile: str,
) -> tuple[list[list[str]], list[dict]]:
    """Return commands to execute and auditable commands skipped as irrelevant."""
    selected: list[list[str]] = []
    skipped: list[dict] = []
    for command in commands:
        if profile == DOCS_ONLY and is_repository_governance_command(command):
            skipped.append({
                "argv": list(command),
                "reason": "not_applicable",
                "profile": profile,
            })
            continue
        selected.append(command)
    return selected, skipped
