"""Correlate an accepted Worker submission with a concrete session turn."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


DEFAULT_CORRELATION_TIMEOUT_SECONDS = 600


def _attempt_age_seconds(attempt: dict) -> float:
    try:
        created = datetime.fromisoformat(str(attempt.get("created_at") or ""))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return max(0.0, (datetime.now(timezone.utc) - created).total_seconds())
    except (TypeError, ValueError):
        return 0.0


def _request_matches(turn: dict, request_text: str) -> bool:
    if not request_text:
        return True
    values = list(turn.get("user_requests", []))
    if isinstance(turn.get("user_request"), str):
        values.append(turn["user_request"])
    return any(
        value == request_text or request_text in value
        for value in values if isinstance(value, str)
    )


def _turn_status(turn: dict, snapshot: dict) -> str:
    status = str(turn.get("status") or "")
    if status:
        return status
    anchor = snapshot.get("anchor") or {}
    if anchor.get("turn_id") == turn.get("turn_id"):
        return "ready"
    if snapshot.get("latest_turn_id") == turn.get("turn_id"):
        return str(snapshot.get("status") or "in_progress")
    return "in_progress"


def _turn_result(turn: dict, snapshot: dict) -> str:
    value = str(turn.get("final_result") or "")
    if value:
        return value
    anchor = snapshot.get("anchor") or {}
    return str(anchor.get("final_result") or "") if anchor.get("turn_id") == turn.get("turn_id") else ""


def resolve_worker_turn(
    snapshot: dict,
    attempt: dict,
    request_text: str,
    *,
    timeout_seconds: int = DEFAULT_CORRELATION_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    turns = [turn for turn in snapshot.get("turns", []) if isinstance(turn, dict)]
    native_turn_id = str(attempt.get("turn_id") or "").strip()
    sent_turn_id = str((attempt.get("result") or {}).get("sent_turn_id") or "").strip()
    explicit_client_id = str(
        (attempt.get("result") or {}).get("client_user_message_id") or ""
    ).strip()

    matched = None
    matched_by = ""
    if native_turn_id:
        matched = next((turn for turn in reversed(turns) if turn.get("turn_id") == native_turn_id), None)
        matched_by = "turn_id"
        if matched is not None and not _request_matches(matched, request_text):
            matched = None
    client_candidates = [value for value in (explicit_client_id, sent_turn_id) if value]
    if matched is None and client_candidates:
        matched = next((
            turn for turn in reversed(turns)
            if any(
                client_id in [str(value) for value in turn.get("client_ids", [])]
                for client_id in client_candidates
            )
        ), None)
        matched_by = "client_id"
        if matched is not None and not _request_matches(matched, request_text):
            matched = None
    if matched is None and request_text:
        # The task envelope contains a unique run/item pair and is safe to use when
        # Codex queue IDs and rollout client IDs differ or the queue row was consumed.
        matched = next((
            turn for turn in reversed(turns) if _request_matches(turn, request_text)
        ), None)
        matched_by = "request_envelope"
    if matched is None and not native_turn_id and not sent_turn_id:
        matched = next((
            turn for turn in reversed(turns) if _request_matches(turn, request_text)
        ), None)
        matched_by = "request"

    if matched is None:
        if native_turn_id or sent_turn_id:
            if _attempt_age_seconds(attempt) < timeout_seconds:
                return {
                    "status": "waiting",
                    "turn_id": "",
                    "reason": "Waiting for the dispatched Worker turn to appear",
                }
            return {
                "status": "mismatch",
                "turn_id": "",
                "reason": "Timed out waiting for the dispatched Worker turn",
            }
        anchor = snapshot.get("anchor") or {}
        if anchor and _request_matches(anchor, request_text):
            matched = anchor
            matched_by = "latest_anchor"
        elif snapshot.get("status") == "in_progress":
            if _attempt_age_seconds(attempt) < timeout_seconds:
                return {
                    "status": "waiting",
                    "turn_id": "",
                    "reason": "Waiting for a matching Worker turn",
                }
            return {
                "status": "mismatch",
                "turn_id": "",
                "reason": "Timed out waiting for a matching Worker turn",
            }
        else:
            return {
                "status": "mismatch",
                "turn_id": "",
                "reason": "No Worker turn matches the dispatched envelope",
            }

    status = _turn_status(matched, snapshot)
    turn_id = str(matched.get("turn_id") or "")
    if status == "in_progress":
        return {
            "status": "in_progress", "turn_id": turn_id, "matched_by": matched_by, "reason": "",
        }
    if status != "ready":
        return {
            "status": "mismatch", "turn_id": turn_id,
            "reason": "Matched Worker turn has insufficient completion evidence",
        }
    final_result = _turn_result(matched, snapshot)
    if not final_result:
        return {
            "status": "mismatch", "turn_id": turn_id,
            "reason": "Matched Worker turn has no final result",
        }
    return {
        "status": "ready", "turn_id": turn_id, "final_result": final_result,
        "matched_by": matched_by, "reason": "",
    }
