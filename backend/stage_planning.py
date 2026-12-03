"""Pure stage planning helpers for bounded, evidence-aware draft generation."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import PurePosixPath



STAGES = (
    "analysis", "design", "pre_implementation_verification",
    "implementation", "verification",
)
STAGE_ORDER = {stage: index for index, stage in enumerate(STAGES)}

MAX_ITEMS = 12
MAX_TITLE_CHARS = 240
MAX_REASON_CHARS = 2_000
MAX_TEXT_CHARS = 1_000
MAX_SOURCE_QUOTE_CHARS = 1_000
MAX_ID_CHARS = 160
MAX_SHORT_TEXT_CHARS = 120
MAX_LIST_ITEMS = 20
MAX_PATH_ITEMS = 20
MAX_PATH_CHARS = 240
MAX_COMMANDS = 12
MAX_COMMAND_ARGS = 32
MAX_COMMAND_ARG_CHARS = 500
MAX_COMMAND_CHARS = 2_000
MAX_EVIDENCE_REFS = 40
MAX_EVIDENCE_QUOTES = 20
MAX_PROMPT_CHARS = 24_000

SCOPES = {"in_scope", "suggested"}
KINDS = {"work", "verification", "proposal"}
ACTIVATION_CONDITIONS = {"always", "on_dependency_failure", "manual"}
_FORBIDDEN_STATUS_FIELDS = {
    "status",
    "stage_status",
    "approval_status",
    "approved",
    "approved_by",
    "approved_at",
    "completed",
    "completed_at",
    "completed_by",
    "completion_evidence",
    "evidence",
    "in_progress",
    "item_status",
    "resolved_status",
    "run_status",
    "task_status",
    "authorized_by",
}
_SENSITIVE_NAMES = {
    ".aws",
    ".env",
    ".git",
    ".gnupg",
    ".ssh",
    "credentials",
    "credentials.json",
    "id_ed25519",
    "id_rsa",
    "secrets",
    "secrets.json",
}
_SENSITIVE_SUFFIXES = {".key", ".p12", ".pem", ".pfx"}


def next_stage(stage: str) -> str | None:
    """Return the adjacent next stage, or ``None`` after verification."""
    if stage not in STAGE_ORDER:
        raise ValueError(f"Unknown stage: {stage!r}")
    index = STAGE_ORDER[stage] + 1
    return STAGES[index] if index < len(STAGES) else None


def _text(value: object, limit: int = MAX_TEXT_CHARS) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()[:limit]


def _unbounded_text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _deduplicated_strings(
    value: object,
    *,
    limit: int = MAX_TEXT_CHARS,
    max_items: int = MAX_LIST_ITEMS,
) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for entry in value[:max_items]:
        text = _text(entry, limit)
        if text and text not in seen:
            result.append(text)
            seen.add(text)
    return result


def _canonical_strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(text for entry in value
                              if (text := _unbounded_text(entry))))


def _canonical_commands(value: object) -> list[list[str]]:
    if not isinstance(value, list):
        return []
    result: list[list[str]] = []
    for command in value:
        if not isinstance(command, list):
            continue
        normalized = [_unbounded_text(part) for part in command]
        if normalized and all(normalized):
            result.append(normalized)
    return result


def _canonical_item(item: dict) -> dict:
    fields = (
        "id",
        "key",
        "title",
        "kind",
        "stage",
        "scope",
        "status",
        "priority",
        "order",
        "reason",
        "risk_level",
        "source_turn_id",
        "source_quote",
        "source_basis",
        "activation_condition",
        "activation_item_id",
        "requires_approval",
        "approval_status",
        "blocker",
        "blocker_kind",
        "blocker_basis",
    )
    projected = {field: item.get(field, "") for field in fields}
    projected.update({
        "depends_on": _canonical_strings(item.get("depends_on")),
        "completion_criteria": _canonical_strings(item.get("completion_criteria")),
        "actions": _canonical_strings(item.get("actions")),
        "write_paths": _canonical_strings(item.get("write_paths")),
        "verification_commands": _canonical_commands(
            item.get("verification_commands"),
        ),
        "evidence": _canonical_strings(item.get("evidence")),
        "completion_evidence": _canonical_strings(item.get("completion_evidence")),
    })
    return projected


def canonical_context(task: dict) -> dict:
    """Return the stable task projection used for digest and planner context."""
    if not isinstance(task, dict):
        raise TypeError("task must be a mapping")
    stage = _unbounded_text(task.get("stage"))
    raw_items = task.get("items", [])
    if not isinstance(raw_items, list):
        raw_items = []
    items = [
        _canonical_item(item)
        for item in raw_items
        if isinstance(item, dict) and _unbounded_text(item.get("stage")) == stage
    ]
    items.sort(key=lambda item: (
        str(item.get("id", "")),
        str(item.get("key", "")),
        str(item.get("title", "")),
    ))
    return {
        "id": _unbounded_text(task.get("id")),
        "goal": _unbounded_text(task.get("goal")),
        "stage": stage,
        "stage_status": _unbounded_text(task.get("stage_status")),
        "constraints": _canonical_strings(task.get("constraints")),
        "persistent_constraints": _canonical_strings(
            task.get("persistent_constraints"),
        ),
        "user_order": _canonical_strings(task.get("user_order")),
        "items": items,
    }


def canonical_context_digest(task: dict) -> str:
    """Hash the stable task context with canonical JSON encoding."""
    encoded = json.dumps(
        canonical_context(task),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _issue(
    code: str,
    message: str,
    *,
    item_index: int | None = None,
    field: str = "",
) -> dict:
    return {
        "code": code,
        "message": message,
        "item_index": item_index,
        "field": field,
    }


def _forbidden_status_field(field: object) -> bool:
    if not isinstance(field, str):
        return False
    normalized = field.casefold()
    return (
        normalized in _FORBIDDEN_STATUS_FIELDS
        or normalized.endswith("_status")
        or normalized.endswith("_state")
        or normalized in {"state", "finished"}
    )


def _result(
    *,
    plan: dict | None,
    errors: list[dict],
    warnings: list[dict],
    context_digest: str,
) -> dict:
    return {
        "ok": plan is not None and not errors,
        "plan": plan,
        "errors": errors,
        "warnings": warnings,
        "context_digest": context_digest,
    }


def _task_items(task: dict) -> dict[str, dict]:
    result: dict[str, dict] = {}
    items = task.get("items", [])
    if not isinstance(items, list):
        items = []
    for item in items:
        if not isinstance(item, dict):
            continue
        for value in (item.get("id"), item.get("key")):
            text = _unbounded_text(value)
            if text:
                result[text] = item
    return result


def _append_quotes(target: list[str], value: object) -> None:
    values = value if isinstance(value, list) else [value]
    for entry in values:
        text = _unbounded_text(entry)
        if text and text not in target:
            target.append(text)


def _nested_id(value: object, key: str) -> str:
    if not isinstance(value, dict):
        return ""
    return _unbounded_text(value.get(key) or value.get("id"))


def _evidence_index(task: dict, gate: dict) -> list[dict]:
    task_items = _task_items(task)
    refs_value = gate.get("evidence_refs", [])
    refs = refs_value if isinstance(refs_value, list) else [refs_value]
    result: list[dict] = []
    for ref in refs[:MAX_EVIDENCE_REFS]:
        item_ref = turn_ref = ""
        quotes: list[str] = []
        if isinstance(ref, str):
            turn_ref = _unbounded_text(ref)
        elif isinstance(ref, dict):
            item_ref = _unbounded_text(
                ref.get("item_id")
                or ref.get("source_item_id")
                or _nested_id(ref.get("item"), "id"),
            )
            turn_ref = _unbounded_text(
                ref.get("turn_id")
                or ref.get("source_turn_id")
                or _nested_id(ref.get("turn"), "id"),
            )
            for key in ("quote", "source_quote", "text", "quotes", "evidence"):
                _append_quotes(quotes, ref.get(key))
        else:
            continue

        item = task_items.get(item_ref, {})
        canonical_item_id = _unbounded_text(item.get("id")) or item_ref
        if (item and item_ref and turn_ref
                and turn_ref == _unbounded_text(item.get("source_turn_id"))):
            _append_quotes(quotes, item.get("source_quote"))
            _append_quotes(quotes, item.get("evidence"))
        if canonical_item_id and turn_ref:
            result.append({
                "item_id": canonical_item_id,
                "turn_id": turn_ref,
                "quotes": quotes[:MAX_EVIDENCE_QUOTES],
            })
    return result


def _valid_transition(task: dict, gate: dict) -> tuple[str, str] | None:
    task_stage = _unbounded_text(task.get("stage"))
    from_stage = _unbounded_text(gate.get("from_stage"))
    to_stage = _unbounded_text(gate.get("to_stage"))
    if (task_stage not in STAGE_ORDER or from_stage != task_stage
            or to_stage not in STAGE_ORDER):
        return None
    if next_stage(from_stage) != to_stage:
        return None
    return from_stage, to_stage


def _bounded_prompt_refs(refs: list[dict]) -> list[dict]:
    result: list[dict] = []
    for ref in refs[:20]:
        quotes = [
            _text(quote, 120)
            for quote in ref["quotes"][:2]
        ]
        result.append({
            "item_id": _text(ref["item_id"], MAX_ID_CHARS),
            "turn_id": _text(ref["turn_id"], MAX_ID_CHARS),
            "quotes": [quote for quote in quotes if quote],
        })
    return result


def _compact_prompt_context(context: dict, item_limit: int) -> dict:
    """Keep IDs and evidence while bounding verbose free text for the planner prompt."""
    compact = {
        key: context.get(key, "")
        for key in (
            "id", "goal", "stage", "stage_status",
        )
    }
    for field in ("constraints", "persistent_constraints", "user_order"):
        values = context.get(field, [])
        compact[field] = [
            _text(value, 240) for value in values[:4]
        ] if isinstance(values, list) else []
    items: list[dict] = []
    for item in context.get("items", [])[:item_limit]:
        projected = dict(item)
        for field in (
            "title", "reason", "blocker", "source_quote", "kind", "scope",
            "status", "risk_level", "activation_condition", "activation_item_id",
        ):
            projected[field] = _text(projected.get(field), 240)
        for field in (
            "completion_criteria", "actions", "write_paths", "evidence",
            "completion_evidence", "depends_on",
        ):
            values = projected.get(field)
            projected[field] = [
                _text(value, 240) for value in values[:4]
            ] if isinstance(values, list) else []
        items.append(projected)
    compact["items"] = items
    return compact


def build_stage_plan_prompt(task: dict, gate: dict) -> str:
    """Build a deterministic prompt for one adjacent-stage planning request."""
    if not isinstance(task, dict):
        raise TypeError("task must be a mapping")
    if not isinstance(gate, dict):
        raise TypeError("gate must be a mapping")
    transition = _valid_transition(task, gate)
    if transition is None:
        raise ValueError("gate must describe the adjacent next stage")
    from_stage, to_stage = transition
    digest = canonical_context_digest(task)
    evidence_refs = _bounded_prompt_refs(_evidence_index(task, gate))
    snapshot = {
        "context_digest": digest,
        "gate": {
            "from_stage": from_stage,
            "to_stage": to_stage,
            "evidence_refs": evidence_refs,
        },
        "context": canonical_context(task),
    }
    snapshot_json = json.dumps(
        snapshot,
        ensure_ascii=False,
        indent=2,
        sort_keys=False,
        allow_nan=False,
    )
    template = f"""You are planning exactly one adjacent stage for an existing task.

Fixed stage graph: analysis -> design -> pre_implementation_verification
-> implementation -> verification
Current stage: {from_stage}
Target stage: {to_stage}

Return one JSON object only. Do not use Markdown fences or prose outside JSON.
The object must have this shape:
{{
  "task_relation": "same",
  "stage": "{to_stage}",
  "reason": "why this adjacent stage is ready to start",
  "items": [
    {{
      "key": "stable-short-key",
      "title": "bounded concrete outcome",
      "stage": "{to_stage}",
      "scope": "in_scope|suggested",
      "priority": 1,
      "depends_on": [],
      "completion_criteria": ["observable criterion"],
      "actions": ["design|implement|verify|read|write|test"],
      "write_paths": ["relative/path"],
      "source_item_id": "existing task item id",
      "source_turn_id": "turn id from gate evidence_refs",
      "source_quote": "exact substring from that item/turn evidence"
    }}
  ]
}}

Rules:
- task_relation must be "same"; stage and every item.stage must be "{to_stage}".
- Produce 1 to {MAX_ITEMS} items. Do not invent stages, statuses, approvals, or results.
- Combine steps in the same stage when they use the same inputs, need the same
  authorization and produce one deliverable. Put the checks in its completion criteria.
- Plan the fewest items needed to meet the target stage outcome. Default to zero suggested
  items. Only propose a distinct, evidence-backed follow-up that materially advances the
  current goal, or a separate conditional option explicitly requested by the user.
  Omit speculative steps and duplicates of existing items.
- Never emit status, approval_status, approved, completed, in_progress, completion_evidence,
  evidence, run_status, or task_status fields.
- An in_scope item needs source_item_id, source_turn_id, and an exact source_quote from the
  evidence attached to that item and turn. Omit an ungrounded item.
- write_paths must be relative, stay inside the workspace, avoid "..", VCS/credential
  directories, and secret/key files.
- Strings are bounded. Describe relevant checks as observable completion criteria.

Canonical context and allowed evidence refs:
__PLANNER_SNAPSHOT__
"""
    instructions = template.replace("__PLANNER_SNAPSHOT__", snapshot_json)
    if len(instructions) <= MAX_PROMPT_CHARS:
        return instructions
    for item_limit in (MAX_ITEMS, 8, 4, 2, 0):
        compact_snapshot = {
            **snapshot,
            "context": _compact_prompt_context(snapshot["context"], item_limit),
        }
        compact_json = json.dumps(
            compact_snapshot,
            ensure_ascii=False,
            indent=2,
            sort_keys=False,
            allow_nan=False,
        )
        compact = template.replace("__PLANNER_SNAPSHOT__", compact_json)
        if len(compact) <= MAX_PROMPT_CHARS:
            return compact
    marker = "\n\n[optional task detail omitted; evidence refs retained]\n"
    return compact[:MAX_PROMPT_CHARS - len(marker)] + marker


def _path_error(value: str) -> str:
    path = value.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    if not path:
        return "path is empty"
    if len(path) > MAX_PATH_CHARS:
        return "path is too long"
    if any(char in path for char in ("\0", "\n", "\r")) or "://" in path:
        return "path contains an invalid character"
    if path.startswith(("/", "~")) or re.match(r"^[A-Za-z]:/", path):
        return "path must be relative"
    parts = PurePosixPath(path).parts
    if not parts or ".." in parts:
        return "path cannot escape the workspace"
    lowered = [part.casefold() for part in parts]
    if any(part in _SENSITIVE_NAMES for part in lowered):
        return "path points at a sensitive file or directory"
    if any(part.startswith(".env.") for part in lowered):
        return "path points at a sensitive environment file"
    if PurePosixPath(path).suffix.casefold() in _SENSITIVE_SUFFIXES:
        return "path points at a sensitive key or certificate"
    return ""


def _normalize_paths(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_PATH_ITEMS:
        raise ValueError("invalid write_paths collection")
    result: list[str] = []
    seen: set[str] = set()
    for entry in value:
        if not isinstance(entry, str):
            raise ValueError("write_paths entries must be strings")
        path = entry.strip().replace("\\", "/")
        while path.startswith("./"):
            path = path[2:]
        error = _path_error(path)
        if error:
            raise ValueError(error)
        if path not in seen:
            result.append(path)
            seen.add(path)
    return result


def _normalize_commands(value: object) -> list[list[str]]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_COMMANDS:
        raise ValueError("invalid verification_commands collection")
    result: list[list[str]] = []
    seen: set[tuple[str, ...]] = set()
    for command in value:
        if not isinstance(command, list) or not command or len(command) > MAX_COMMAND_ARGS:
            raise ValueError("verification commands must be bounded argv arrays")
        normalized: list[str] = []
        for part in command:
            if not isinstance(part, str):
                raise ValueError("command arguments must be strings")
            text = part.strip()
            if (not text or len(text) > MAX_COMMAND_ARG_CHARS
                    or any(char in text for char in ("\0", "\n", "\r"))):
                raise ValueError("command argument is invalid")
            normalized.append(text)
        identity = tuple(normalized)
        if len(" ".join(normalized)) > MAX_COMMAND_CHARS:
            raise ValueError("command is too long")
        if identity not in seen:
            result.append(normalized)
            seen.add(identity)
    return result


def _source_verified(
    raw: dict,
    task: dict,
    refs: list[dict],
) -> tuple[bool, str, str, str]:
    item_ref = _text(raw.get("source_item_id"), MAX_ID_CHARS)
    turn_ref = _text(raw.get("source_turn_id"), MAX_ID_CHARS)
    quote = _text(raw.get("source_quote"), MAX_SOURCE_QUOTE_CHARS)
    task_items = _task_items(task)
    item = task_items.get(item_ref)
    if item is None or not turn_ref or not quote:
        return False, item_ref, turn_ref, quote
    item_id = _text(item.get("id"), MAX_ID_CHARS) or item_ref
    for ref in refs:
        if ref["item_id"] != item_id or ref["turn_id"] != turn_ref:
            continue
        if any(quote in evidence for evidence in ref["quotes"]):
            return True, item_id, turn_ref, quote
    return False, item_id, turn_ref, quote


def stage_source_verified(raw: dict, task: dict, gate: dict) -> bool:
    """Revalidate a stored item's source against the planner's evidence index."""
    verified, _, _, _ = _source_verified(raw, task, _evidence_index(task, gate))
    return verified


def _normalize_item(
    raw: object,
    index: int,
    task: dict,
    target_stage: str,
    refs: list[dict],
    warnings: list[dict],
) -> dict | None:
    if not isinstance(raw, dict):
        warnings.append(_issue(
            "invalid_item",
            "item must be an object",
            item_index=index,
        ))
        return None
    forbidden = sorted(
        field for field in raw
        if _forbidden_status_field(field)
    )
    if forbidden:
        warnings.append(_issue(
            "forbidden_status_field",
            f"item contains forbidden status fields: {', '.join(forbidden)}",
            item_index=index,
            field=forbidden[0],
        ))
        return None
    stage = _text(raw.get("stage"), MAX_SHORT_TEXT_CHARS)
    if stage != target_stage:
        warnings.append(_issue(
            "item_stage_mismatch",
            f"item stage must equal {target_stage!r}",
            item_index=index,
            field="stage",
        ))
        return None
    title = _text(raw.get("title"), MAX_TITLE_CHARS)
    if not title:
        warnings.append(_issue(
            "missing_title",
            "item title is required",
            item_index=index,
            field="title",
        ))
        return None
    try:
        write_paths = _normalize_paths(raw.get("write_paths"))
    except ValueError as exc:
        warnings.append(_issue(
            "invalid_path",
            str(exc),
            item_index=index,
            field="write_paths",
        ))
        return None
    try:
        commands = _normalize_commands(raw.get("verification_commands"))
    except ValueError as exc:
        warnings.append(_issue(
            "invalid_command",
            str(exc),
            item_index=index,
            field="verification_commands",
        ))
        return None

    requested_scope = _text(raw.get("scope"), MAX_SHORT_TEXT_CHARS)
    if requested_scope not in SCOPES:
        requested_scope = "suggested"
        warnings.append(_issue(
            "scope_normalized",
            "unknown scope was changed to suggested",
            item_index=index,
            field="scope",
        ))
    verified, source_item_id, source_turn_id, source_quote = _source_verified(
        raw,
        task,
        refs,
    )
    if requested_scope == "in_scope" and not verified:
        requested_scope = "suggested"
        warnings.append(_issue(
            "source_unverified",
            "in_scope source is not verifiable; item was downgraded to suggested",
            item_index=index,
            field="source_item_id",
        ))
    priority = raw.get("priority", 2)
    if type(priority) is not int or priority not in (1, 2, 3):
        priority = 2
    kind = _text(raw.get("kind"), MAX_SHORT_TEXT_CHARS)
    if kind not in KINDS:
        kind = "work"
    condition = _text(raw.get("activation_condition"), MAX_SHORT_TEXT_CHARS)
    if condition not in ACTIVATION_CONDITIONS:
        condition = "always"
    requires_approval = bool(
        raw.get("requires_approval") is True
        or condition in {"on_dependency_failure", "manual"}
    )
    return {
        "key": _text(raw.get("key"), MAX_SHORT_TEXT_CHARS),
        "title": title,
        "kind": kind,
        "stage": target_stage,
        "scope": requested_scope,
        "priority": priority,
        "depends_on": _deduplicated_strings(
            raw.get("depends_on"),
            limit=MAX_ID_CHARS,
        ),
        "completion_criteria": _deduplicated_strings(
            raw.get("completion_criteria"),
        ),
        "actions": _deduplicated_strings(
            raw.get("actions"),
            limit=MAX_SHORT_TEXT_CHARS,
        ),
        "write_paths": write_paths,
        "verification_commands": commands,
        "reason": _text(raw.get("reason"), MAX_TEXT_CHARS),
        "risk_level": _text(raw.get("risk_level"), MAX_SHORT_TEXT_CHARS),
        "activation_condition": condition,
        "activation_item_id": _text(raw.get("activation_item_id"), MAX_ID_CHARS),
        "requires_approval": requires_approval,
        "source_item_id": source_item_id,
        "source_turn_id": source_turn_id,
        "source_quote": source_quote,
        "source_basis": (
            "explicit" if requested_scope == "in_scope" and verified else "inferred"
        ),
        "source_verified": verified,
    }


def normalize_stage_plan(raw: object, task: dict, gate: dict) -> dict:
    """Validate a model proposal and return a stable result object."""
    errors: list[dict] = []
    warnings: list[dict] = []
    if not isinstance(task, dict):
        return _result(
            plan=None,
            errors=[_issue("invalid_task", "task must be an object")],
            warnings=[],
            context_digest="",
        )
    digest = canonical_context_digest(task)
    if not isinstance(gate, dict):
        return _result(
            plan=None,
            errors=[_issue("invalid_gate", "gate must be an object")],
            warnings=[],
            context_digest=digest,
        )
    if not isinstance(raw, dict):
        return _result(
            plan=None,
            errors=[_issue("invalid_plan", "stage plan must be an object")],
            warnings=[],
            context_digest=digest,
        )

    raw_relation = _text(raw.get("task_relation"), MAX_SHORT_TEXT_CHARS)
    if raw_relation != "same":
        errors.append(_issue(
            "task_relation_mismatch",
            "task_relation must be same",
            field="task_relation",
        ))
    transition = _valid_transition(task, gate)
    if transition is None:
        errors.append(_issue(
            "invalid_stage_transition",
            "gate must advance exactly one stage in the fixed graph",
            field="to_stage",
        ))
        target_stage = _text(gate.get("to_stage"), MAX_SHORT_TEXT_CHARS)
    else:
        target_stage = transition[1]
    raw_stage = _text(raw.get("stage"), MAX_SHORT_TEXT_CHARS)
    if raw_stage != target_stage:
        errors.append(_issue(
            "stage_mismatch",
            f"stage must equal gate.to_stage {target_stage!r}",
            field="stage",
        ))

    for field in sorted(
        field for field in raw
        if _forbidden_status_field(field) and field != "stage_status"
    ):
        warnings.append(_issue(
            "forbidden_status_field",
            f"top-level field {field!r} was ignored",
            field=field,
        ))
    if "stage_status" in raw:
        warnings.append(_issue(
            "ignored_stage_status",
            "stage_status is generated by the normalizer",
            field="stage_status",
        ))

    raw_items = raw.get("items")
    item_structure_valid = isinstance(raw_items, list)
    if not isinstance(raw_items, list):
        errors.append(_issue("invalid_items", "items must be a list", field="items"))
        raw_items = []
    elif len(raw_items) > MAX_ITEMS:
        errors.append(_issue(
            "too_many_items",
            f"at most {MAX_ITEMS} items are allowed",
            field="items",
        ))
        raw_items = []

    refs = _evidence_index(task, gate)
    items = [
        item for index, value in enumerate(raw_items[:MAX_ITEMS])
        if (item := _normalize_item(
            value,
            index,
            task,
            target_stage,
            refs,
            warnings,
        )) is not None
    ]
    if item_structure_valid and len(raw_items) <= MAX_ITEMS and not items:
        errors.append(_issue(
            "no_items",
            "stage plan must contain at least one valid item",
            field="items",
        ))
    if errors:
        return _result(
            plan=None,
            errors=errors,
            warnings=warnings,
            context_digest=digest,
        )
    plan = {
        "task_relation": "same",
        "stage": target_stage,
        "stage_status": "in_progress",
        "reason": _text(raw.get("reason"), MAX_REASON_CHARS),
        "snapshot_revision": digest,
        "items": items,
    }
    return _result(
        plan=plan,
        errors=[],
        warnings=warnings,
        context_digest=digest,
    )
