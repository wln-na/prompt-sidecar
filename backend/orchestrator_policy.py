"""Deterministic L0-L3 risk classification for orchestrator items."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Iterable


class RiskLevel(StrEnum):
    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"


_RISK_ORDER = {RiskLevel.L0: 0, RiskLevel.L1: 1, RiskLevel.L2: 2, RiskLevel.L3: 3}
_HARD_ACTIONS = {
    "publish", "merge", "push", "delete", "deploy", "release", "credential",
    "credentials", "permission", "permissions", "billing", "payment",
    "external_message", "send_external", "rewrite", "force_push", "reset",
}
_WRITE_ACTIONS = {
    "edit", "write", "create", "modify", "patch", "apply_patch", "rename",
    "move", "copy", "test_write",
}
_SENSITIVE_NAMES = {
    ".env", ".netrc", "credentials", "credentials.json", "id_dsa", "id_ecdsa",
    "id_ed25519", "id_rsa", "secrets", "secrets.json", "token", "token.json",
}
_SENSITIVE_SUFFIXES = {".key", ".p12", ".pem", ".pfx", ".token"}


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    risk_level: RiskLevel
    reason: str
    requires_approval: bool
    auto_accept: bool = False
    resources: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        value = asdict(self)
        value["risk_level"] = self.risk_level.value
        value["resources"] = list(self.resources)
        return value


def _strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(
        item.strip() for item in value if isinstance(item, str) and item.strip()
    ))


def _action_tokens(value: object) -> set[str]:
    tokens: set[str] = set()
    for action in _strings(value):
        normalized = action.casefold().replace("-", "_")
        tokens.update(re.findall(r"[a-z][a-z0-9_]*", normalized))
    return tokens


def _risk(value: object, default: RiskLevel) -> RiskLevel:
    try:
        return RiskLevel(str(value))
    except ValueError:
        return default


def _highest(left: RiskLevel, right: RiskLevel) -> RiskLevel:
    return left if _RISK_ORDER[left] >= _RISK_ORDER[right] else right


def _sensitive(path: PurePosixPath) -> bool:
    for part in path.parts:
        lowered = part.casefold()
        if lowered in _SENSITIVE_NAMES or lowered.startswith(".env."):
            return True
        if lowered.endswith(tuple(_SENSITIVE_SUFFIXES)):
            return True
    return False


def _relative(path: str) -> PurePosixPath | None:
    value = PurePosixPath(path)
    if value.is_absolute() or any(part in {"", ".", ".."} for part in value.parts):
        return None
    return value


def _under(path: PurePosixPath, root: PurePosixPath) -> bool:
    return path == root or root in path.parents


class PolicyEngine:
    """Classify fields supplied by Sidecar, never trust a lower worker self-report."""

    def __init__(
        self,
        *,
        allowed_write_roots: Iterable[str] | None = None,
        auto_accept_l1: bool | None = None,
    ) -> None:
        self.allowed_write_roots = (
            [_relative(value) for value in allowed_write_roots]
            if allowed_write_roots is not None else None
        )
        if self.allowed_write_roots is not None and any(
            value is None for value in self.allowed_write_roots
        ):
            raise ValueError("allowed_write_roots must be relative paths")
        self.auto_accept_l1 = auto_accept_l1

    def __call__(self, run: dict, task: dict, item: dict) -> dict:
        return self.decide(run, task, item).as_dict()

    def decide(self, run: dict, task: dict, item: dict) -> PolicyDecision:
        actions = _action_tokens(item.get("actions"))
        write_paths = _strings(item.get("write_paths"))
        roots = self.allowed_write_roots
        if roots is None:
            configured = (run.get("policy") or {}).get("allowed_write_paths")
            if isinstance(configured, list):
                roots = [_relative(value) for value in configured if isinstance(value, str)]
                if any(value is None for value in roots):
                    return self._decision(
                        RiskLevel.L3, False, True,
                        "allowed_write_paths contains an unsafe path", item, run,
                    )
        auto_accept_l1 = self.auto_accept_l1
        if auto_accept_l1 is None:
            auto_accept_l1 = bool((run.get("policy") or {}).get("auto_accept_l1", False))

        derived = RiskLevel.L0
        reason = "read-only work"
        if actions & _HARD_ACTIONS:
            derived = RiskLevel.L3
            reason = "publish, merge, push, delete or privileged action requires approval"
        elif (actions & _WRITE_ACTIONS) and not write_paths:
            derived = RiskLevel.L2
            reason = "write action has no bounded write path"
        elif write_paths:
            normalized = [_relative(value) for value in write_paths]
            if any(value is not None and _sensitive(value) for value in normalized):
                derived = RiskLevel.L3
                reason = "write path is sensitive"
            elif any(value is None for value in normalized):
                derived = RiskLevel.L2
                reason = "write path is absolute or escapes its root"
            elif roots is not None and any(
                not any(_under(value, root) for root in roots if root is not None)
                for value in normalized if value is not None
            ):
                derived = RiskLevel.L2
                reason = "write path is outside the approved roots"
            else:
                derived = RiskLevel.L1
                reason = (
                    "project directory write"
                    if (run.get("policy") or {}).get("worker_mode") == "shared"
                    else "isolated worktree write"
                )
        reported = _risk(item.get("risk_level"), RiskLevel.L0)
        level = _highest(derived, reported)

        if level is RiskLevel.L0:
            allowed, approval, auto_accept = True, False, True
        elif level is RiskLevel.L1:
            allowed, approval, auto_accept = True, False, bool(auto_accept_l1)
        elif item.get("approval_status") == "approved":
            allowed, approval, auto_accept = True, False, False
        else:
            allowed, approval, auto_accept = False, True, False
        return self._decision(
            level, allowed, approval, reason, item, run, auto_accept=auto_accept,
        )

    @staticmethod
    def _decision(
        level: RiskLevel,
        allowed: bool,
        approval: bool,
        reason: str,
        item: dict,
        run: dict,
        *,
        auto_accept: bool = False,
    ) -> PolicyDecision:
        resources = [f"repo:{run.get('run_id', '')}"]
        for path in _strings(item.get("write_paths")):
            normalized = _relative(path)
            if normalized is not None and not _sensitive(normalized):
                resources.append(f"path:{normalized.as_posix()}")
        return PolicyDecision(
            allowed=allowed,
            risk_level=level,
            reason=reason,
            requires_approval=approval,
            auto_accept=auto_accept,
            resources=tuple(dict.fromkeys(resources)),
        )
