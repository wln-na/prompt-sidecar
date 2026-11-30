"""Parse and validate structured Worker completion reports."""

from __future__ import annotations

import json
import re
from typing import Any


_FENCED_JSON = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.IGNORECASE | re.DOTALL)


def completion_criteria_contract(criteria: list[str]) -> list[dict[str, str]]:
    return [
        {"criterion_id": f"C{index}", "criterion": criterion}
        for index, criterion in enumerate(criteria, start=1)
    ]


def parse_worker_result(text: str) -> dict[str, Any] | None:
    value = str(text or "").strip()
    if not value:
        return None
    fenced = [match.group(1) for match in _FENCED_JSON.finditer(value)]
    candidates = [value, *fenced]
    candidates.extend(value[index:] for index, char in enumerate(value) if char == "{")
    decoder = json.JSONDecoder()
    for candidate in candidates:
        candidate = candidate.strip()
        if not candidate.startswith("{"):
            continue
        try:
            parsed, _end = decoder.raw_decode(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and (
            "completion_criteria" in parsed or "item_id" in parsed or "run_id" in parsed
        ):
            return parsed
    return None


def evaluate_worker_result(
    text: str,
    *,
    run_id: str,
    item_id: str,
    completion_criteria: list[str],
) -> dict[str, Any]:
    contract = completion_criteria_contract(completion_criteria)
    parsed = parse_worker_result(text)
    if parsed is None:
        return {
            "structured": False, "valid": False, "conclusion": "incomplete",
            "reason": "Structured Worker result required; prose cannot prove completion",
            "result": None,
        }

    if str(parsed.get("run_id") or "") != run_id or str(parsed.get("item_id") or "") != item_id:
        return {
            "structured": True,
            "valid": False,
            "conclusion": "incomplete",
            "reason": "Structured Worker result does not identify the dispatched item or run",
            "result": parsed,
        }
    status = str(parsed.get("status") or "").strip().casefold()
    if status != "completed":
        return {
            "structured": True,
            "valid": False,
            "conclusion": "failed" if status in {"failed", "blocked"} else "incomplete",
            "reason": f"Worker reported status: {status or 'unknown'}",
            "result": parsed,
        }
    rows = parsed.get("completion_criteria")
    if contract and not isinstance(rows, list):
        return {
            "structured": True,
            "valid": False,
            "conclusion": "incomplete",
            "reason": "Structured Worker result has no completion_criteria list",
            "result": parsed,
        }
    by_id: dict[str, dict[str, Any]] = {}
    by_text: dict[str, dict[str, Any]] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        criterion_id = str(row.get("criterion_id") or "").strip()
        criterion_text = str(row.get("criterion") or "").strip().casefold()
        if ((criterion_id and criterion_id in by_id)
                or (criterion_text and criterion_text in by_text)):
            return {
                "structured": True, "valid": False, "conclusion": "incomplete",
                "reason": "Duplicate completion criterion: " + (criterion_id or criterion_text),
                "result": parsed,
            }
        if criterion_id:
            by_id[criterion_id] = row
        if criterion_text:
            by_text[criterion_text] = row

    missing: list[str] = []
    failed: list[str] = []
    missing_evidence: list[str] = []
    for item in contract:
        criterion_id = item["criterion_id"]
        row = by_id.get(criterion_id) or by_text.get(item["criterion"].casefold())
        if row is None:
            missing.append(criterion_id)
            continue
        if row.get("passed") is not True:
            failed.append(criterion_id)
        if not str(row.get("evidence") or "").strip():
            missing_evidence.append(criterion_id)
    if missing:
        return {
            "structured": True,
            "valid": False,
            "conclusion": "incomplete",
            "reason": "Completion criteria are missing: " + ", ".join(missing),
            "result": parsed,
        }
    if failed:
        return {
            "structured": True,
            "valid": False,
            "conclusion": "failed",
            "reason": "Completion criteria failed: " + ", ".join(failed),
            "result": parsed,
        }
    if missing_evidence:
        return {
            "structured": True,
            "valid": False,
            "conclusion": "incomplete",
            "reason": "Completion criteria lack evidence: " + ", ".join(missing_evidence),
            "result": parsed,
        }
    return {
        "structured": True, "valid": True, "conclusion": "passed",
        "reason": "", "result": parsed,
    }
