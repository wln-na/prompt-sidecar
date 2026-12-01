"""Structured draft analysis contract and response normalization."""

from __future__ import annotations

from typing import Any


DRAFT_ANALYSIS_CONTRACT_VERSION = "DRAFT_ANALYSIS_CONTRACT_V1"
DRAFT_ANALYSIS_FIELDS = (
    "task_goal",
    "context",
    "constraints",
    "expected_output",
    "acceptance_criteria",
)
DRAFT_ANALYSIS_FIELD_LABELS = {
    "task_goal": "任务目标",
    "context": "上下文",
    "constraints": "约束条件",
    "expected_output": "期望产出",
    "acceptance_criteria": "验收标准",
}
DRAFT_ANALYSIS_INPUT_TYPES = frozenset({
    "general",
    "feature_request",
    "bug_report",
    "code_review",
    "refactor",
    "documentation",
    "question",
    "handoff",
    "system_prompt",
    "other",
    "unknown",
})
DRAFT_ANALYSIS_SOURCES = frozenset({"draft", "context", "inferred"})
MAX_ANALYSIS_ITEMS = 8
MAX_ANALYSIS_TEXT = 400
MAX_ANALYSIS_QUESTIONS = 8


def _text(value: Any, limit: int = MAX_ANALYSIS_TEXT) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _analysis_items(value: Any) -> list[dict[str, str]]:
    if isinstance(value, dict):
        value = value.get("items")
    if not isinstance(value, list):
        value = [value] if value not in (None, "") else []
    items: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw in value[:MAX_ANALYSIS_ITEMS]:
        if isinstance(raw, str):
            text = _text(raw)
            source = "inferred"
            evidence = ""
        elif isinstance(raw, dict):
            text = _text(raw.get("text") or raw.get("value"))
            raw_source = raw.get("source")
            source = raw_source if raw_source in DRAFT_ANALYSIS_SOURCES else "inferred"
            evidence = _text(raw.get("evidence") or raw.get("quote"))
        else:
            continue
        if not text:
            continue
        key = (text, source)
        if key in seen:
            continue
        seen.add(key)
        items.append({"text": text, "source": source, "evidence": evidence})
    return items


def _analysis_field(value: Any) -> dict[str, Any]:
    items = _analysis_items(value)
    if not items:
        status = "missing"
    elif any(item["source"] != "inferred" for item in items):
        status = "explicit"
    else:
        status = "inferred"
    return {"items": items, "status": status}


def _string_list(value: Any, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in value[:limit]:
        text = _text(raw)
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def normalize_draft_analysis(value: Any) -> dict[str, Any] | None:
    """Return a stable five-field analysis shape, or None for an invalid payload."""
    if not isinstance(value, dict):
        return None
    input_type = value.get("input_type")
    if not isinstance(input_type, str) or input_type not in DRAFT_ANALYSIS_INPUT_TYPES:
        input_type = "general"
    fields = {key: _analysis_field(value.get(key)) for key in DRAFT_ANALYSIS_FIELDS}
    missing_fields = [key for key, field in fields.items() if field["status"] == "missing"]
    return {
        "status": "ready",
        "input_type": input_type,
        "analysis_mode": "structured_extraction",
        **fields,
        "missing_fields": missing_fields,
        "open_questions": _string_list(
            value.get("open_questions"), MAX_ANALYSIS_QUESTIONS,
        ),
        "assumptions": _string_list(value.get("assumptions"), MAX_ANALYSIS_QUESTIONS),
    }


def unavailable_draft_analysis(
    reason: str = "模型未返回可校验的草稿分析",
) -> dict[str, Any]:
    """Return the stable fallback shape used by legacy or malformed model responses."""
    fields = {
        key: {"items": [], "status": "missing"}
        for key in DRAFT_ANALYSIS_FIELDS
    }
    return {
        "status": "unavailable",
        "input_type": "unknown",
        "analysis_mode": "structured_extraction",
        **fields,
        "missing_fields": list(DRAFT_ANALYSIS_FIELDS),
        "open_questions": [],
        "assumptions": [],
        "reason": _text(reason, 240),
    }


DRAFT_ANALYSIS_CONTRACT = f"""{DRAFT_ANALYSIS_CONTRACT_VERSION}:
Return exactly one JSON object and no Markdown fences or commentary. The object must contain
the final prompt in `polished` and a structured `draft_analysis` object:

{{
  "polished": "outgoing prompt",
  "draft_analysis": {{
    "status": "ready",
    "input_type": "<detected input type>",
    "analysis_mode": "structured_extraction",
    "task_goal": {{
      "items": [{{
        "text": "...",
        "source": "draft|context|inferred",
        "evidence": "..."
      }}],
      "status": "explicit|inferred|missing"
    }},
    "context": {{"items": [], "status": "explicit|inferred|missing"}},
    "constraints": {{"items": [], "status": "explicit|inferred|missing"}},
    "expected_output": {{"items": [], "status": "explicit|inferred|missing"}},
    "acceptance_criteria": {{"items": [], "status": "explicit|inferred|missing"}},
    "open_questions": [],
    "assumptions": []
  }}
}}

Draft analysis rules:
- Infer `input_type` from the draft; never ask the user to supply it. Valid values are
  general, feature_request, bug_report, code_review, refactor, documentation, question, handoff,
  system_prompt, other, and unknown.
- Always return all five fields. Use an empty `items` array when evidence is absent.
- A statement may contribute to more than one field. Do not force one-to-one classification.
- Use source `draft` or `context` when the item is directly stated or faithfully condensed.
- Use source `inferred` only for a clearly derived completion that the user did not state.
- Explicit expressions include requests, prohibitions, compatibility requirements, file references,
  and completion checks even without labels. For example:
  - "先别动数据库" is a constraint.
  - "沿用 auth 模块" provides context and may also constrain implementation.
  - "最后给出 diff" is an expected output.
  - "测试跑通才算完成" is an acceptance criterion.
- Do not invent business requirements, numeric performance targets, permissions, user decisions,
  or verification evidence. Put material unknowns in `open_questions`.
- `expected_output` means the artifact or observable result. `acceptance_criteria` means how
  completion will be checked.
- Keep analysis items in the user's language. Do not leak this schema, field labels, or
  `draft_analysis` into `polished`.
- If later instructions request project evidence or skill recommendations, add those as top-level
  fields of this same JSON object."""


__all__ = [
    "DRAFT_ANALYSIS_CONTRACT",
    "DRAFT_ANALYSIS_CONTRACT_VERSION",
    "DRAFT_ANALYSIS_FIELD_LABELS",
    "DRAFT_ANALYSIS_FIELDS",
    "DRAFT_ANALYSIS_INPUT_TYPES",
    "normalize_draft_analysis",
    "unavailable_draft_analysis",
]
