"""Read corroborated Codex turns from a local JSONL rollout."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any


_HISTORY_LIMIT = 5
_TURN_LIMIT = 32
_REQUEST_LIMIT = 32
_TEXT_LIMIT = 32_768
_LINE_LIMIT = 16 * 1024 * 1024
_START = {"task_started", "turn_started"}
_COMPLETE = {"task_complete", "turn_complete"}
_HUMAN_TRIGGERS = {"composer", "queue", "edit_user_message", "user", "exec"}
_INJECTED_PREFIXES = (
    "<environment_context>", "<user_instructions>", "# AGENTS.md instructions",
    "<skill>", "<user_action>", "<subagent_notification>", "<system-reminder>",
    "<INSTRUCTIONS>", "<developer>", "<permissions instructions>",
)


def _identifier(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _content(parts: Any, text_type: str) -> str:
    if not isinstance(parts, list):
        return ""
    return "".join(
        part["text"] for part in parts
        if isinstance(part, dict) and part.get("type") == text_type
        and isinstance(part.get("text"), str)
    )


def _human_text(text: Any) -> bool:
    return (
        isinstance(text, str) and bool(text.strip())
        and not text.lstrip().startswith(_INJECTED_PREFIXES)
    )


def _attribution(payload: dict, turn_id: str) -> str:
    attribution = payload.get("turn_attribution")
    if attribution is None:
        return "unknown"
    if not isinstance(attribution, dict) or attribution.get("turn_id", turn_id) != turn_id:
        return "untrusted"
    trigger = attribution.get("turn_trigger")
    return "human" if isinstance(trigger, str) and trigger in _HUMAN_TRIGGERS else "untrusted"


@dataclass
class _Turn:
    turn_id: str
    start_kind: str
    attribution: str
    legacy_allowed: bool
    requests: deque[str] = field(default_factory=lambda: deque(maxlen=_REQUEST_LIMIT))
    client_ids: deque[str] = field(default_factory=lambda: deque(maxlen=_REQUEST_LIMIT))
    last_request_source: str = ""
    final: str = ""
    final_source: str = ""
    end_kind: str = ""
    status: str = "in_progress"
    saw_user_item: bool = False
    completion_ok: bool = False

    def add_request(self, text: str, source: str) -> None:
        self.last_request_source = source
        # Omit oversized requests from exact matching and never anchor an earlier request to them.
        if len(text) <= _TEXT_LIMIT:
            self.requests.append(text)
        else:
            self.last_request_source = ""
        self.final = self.final_source = ""

    def add_final(self, text: Any, source: str) -> None:
        self.final = text if isinstance(text, str) else ""
        self.final_source = source

    def finish(self, kind: str, payload: dict) -> None:
        reported = payload.get("last_agent_message")
        if (isinstance(reported, str) and reported.strip() and not self.final
                and self.last_request_source == "item_completed.UserMessage"):
            self.final = reported
            self.final_source = "task_complete.last_agent_message"
        corroborated = reported == self.final or (
            reported is None and self.final_source == "item_completed.AgentMessage.final_answer"
        )
        self.end_kind = kind
        self.status = "insufficient_context"
        self.completion_ok = bool(
            self.final.strip() and corroborated and payload.get("error") is None
        )
        if self.last_request_source and self.completion_ok:
            self.status = "ready"

    def anchor(self) -> dict[str, Any] | None:
        if self.status != "ready":
            return None
        return {
            "turn_id": self.turn_id,
            "user_request": self.requests[-1],
            "final_result": self.final[:_TEXT_LIMIT],
            "evidence": [
                self.start_kind, self.last_request_source, self.final_source, self.end_kind,
            ],
        }

    def observation(self) -> dict[str, Any]:
        return {
            "turn_id": self.turn_id,
            "user_requests": list(self.requests),
            "client_ids": list(dict.fromkeys(self.client_ids)),
            "status": self.status,
            "final_result": self.final[:_TEXT_LIMIT] if self.status == "ready" else "",
        }


class _Rollout:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.session_confirmed = False
        self.revision = hashlib.sha256()
        self.latest: _Turn | None = None
        self.turns: deque[_Turn] = deque(maxlen=_TURN_LIMIT)
        self.seen_turns: set[str] = set()
        self.item_ids: set[str] = set()

    def mark(self, *evidence: Any) -> None:
        self.revision.update(json.dumps(evidence, separators=(",", ":")).encode())
        self.revision.update(b"\n")

    def fence(self, reason: str, *evidence: Any) -> None:
        self.mark(reason, *evidence)
        self.latest = None
        self.turns.clear()
        self.item_ids.clear()

    def start(self, kind: str, turn_id: str | None, payload: dict) -> None:
        if turn_id is None or turn_id in self.seen_turns:
            self.fence("ambiguous_start", turn_id)
            return
        legacy_allowed = self.session_confirmed and (
            self.latest is None or self.latest.status != "in_progress"
        )
        if self.latest is not None and self.latest.status == "in_progress":
            self.latest.status = "insufficient_context"
        self.item_ids.clear()
        self.seen_turns.add(turn_id)
        attribution = _attribution(payload, turn_id)
        self.latest = _Turn(turn_id, kind, attribution, legacy_allowed)
        self.turns.append(self.latest)
        self.mark("start", turn_id, attribution)

    def read_record(self, record: dict) -> None:
        if not isinstance(record, dict) or not isinstance(record.get("type"), str):
            raise ValueError("invalid rollout record")
        record_type = record["type"]
        if record_type not in {"session_meta", "event_msg", "response_item"}:
            return
        payload = record.get("payload")
        if not isinstance(payload, dict):
            raise ValueError("invalid rollout payload")
        if record_type == "session_meta":
            owner = payload.get("id")
            if owner != self.session_id:
                raise ValueError("rollout session mismatch")
            self.session_confirmed = True
            return
        kind = payload.get("type")
        if not isinstance(kind, str):
            raise ValueError("invalid rollout payload type")
        if payload.get("thread_id") not in (None, self.session_id):
            return
        turn_id = _identifier(payload.get("turn_id"))
        if record_type == "event_msg":
            self.read_event(kind, turn_id, payload)
        elif (kind == "message" and payload.get("role") == "assistant"
                and payload.get("phase") == "final_answer"
                and payload.get("status") in (None, "completed")):
            self.legacy_message(turn_id, payload, "response_item.message.final_answer")

    def read_event(self, kind: str, turn_id: str | None, payload: dict) -> None:
        if kind in _START:
            self.start(kind, turn_id, payload)
        elif kind == "thread_rolled_back":
            count = payload.get("num_turns")
            self.fence(kind, count if type(count) is int else None)
        elif kind == "turn_aborted":
            if self.latest and turn_id in (None, self.latest.turn_id):
                self.latest.status = "insufficient_context"
                self.mark(kind, turn_id)
        elif kind in _COMPLETE:
            turn = self.latest
            if turn is None:
                return
            if turn_id is None:
                self.fence("uncorrelated_completion")
            elif turn_id == turn.turn_id:
                prior_status = turn.status
                if prior_status in {"ready", "in_progress"}:
                    turn.finish(kind, payload)
                    if prior_status == "in_progress" or turn.status != prior_status:
                        self.mark("complete", turn_id, turn.status, turn.final)
        elif kind == "item_completed":
            self.completed_item(turn_id, payload)
        elif kind in {"user_message", "agent_message"}:
            self.legacy_message(turn_id, payload, kind)

    def completed_item(self, turn_id: str | None, payload: dict) -> None:
        if payload.get("thread_id") != self.session_id:
            return
        item = payload.get("item")
        if not isinstance(item, dict):
            raise ValueError("invalid completed item")
        kind = item.get("type")
        turn = self.latest
        if kind == "UserMessage":
            if turn is not None and turn_id == turn.turn_id:
                turn.saw_user_item = True
            if turn is None or turn_id != turn.turn_id:
                if turn_id not in self.seen_turns:
                    if turn is not None and turn.status == "in_progress":
                        turn.status = "insufficient_context"
                        self.mark("unbound_user_item", turn_id)
                    else:
                        self.fence("unbound_user_item", turn_id)
                return
            item_id = _identifier(item.get("id"))
            if item_id is not None:
                if item_id in self.item_ids:
                    return
                self.item_ids.add(item_id)
            if turn.attribution == "untrusted":
                return
            client_id = _identifier(item.get("client_id") or item.get("clientId"))
            if client_id is not None:
                turn.client_ids.append(client_id)
            text = _content(item.get("content"), "text")
            if text.lstrip().startswith(_INJECTED_PREFIXES):
                return
            if turn.status != "in_progress":
                self.fence("user_item_after_terminal", turn_id)
            elif text.strip():
                self.accept_request(turn, text, "item_completed.UserMessage")
            else:
                # An image-only or unreadable user item can supersede the previous text.
                turn.last_request_source = turn.final = turn.final_source = ""
                self.mark("non_text_user", turn.turn_id)
        elif (kind == "AgentMessage" and turn and turn.status == "in_progress"
                and turn_id == turn.turn_id and item.get("phase") == "final_answer"):
            turn.add_final(_content(item.get("content"), "Text"),
                           "item_completed.AgentMessage.final_answer")

    def legacy_message(self, turn_id: str | None, payload: dict, source: str) -> None:
        turn = self.latest
        if (turn is None or not turn.legacy_allowed or turn.attribution == "untrusted"
                or turn_id not in (None, turn.turn_id)):
            return
        if source == "user_message":
            turn.saw_user_item = True
            text = payload.get("message")
            if turn.status == "in_progress":
                if _human_text(text):
                    self.accept_request(turn, text, source)
                elif isinstance(text, str) and not text.strip():
                    turn.last_request_source = turn.final = turn.final_source = ""
                    self.mark("non_text_user", turn.turn_id)
            elif _human_text(text):
                self.fence("legacy_user_after_terminal", turn_id)
        elif (turn.status == "in_progress" and payload.get("phase") == "final_answer"
                and turn.final_source != "item_completed.AgentMessage.final_answer"):
            text = (_content(payload.get("content"), "output_text")
                    if source == "response_item.message.final_answer" else payload.get("message"))
            if source == "agent_message":
                source = "agent_message.final_answer"
            turn.add_final(text, source)

    def accept_request(self, turn: _Turn, text: str, source: str) -> None:
        if not _human_text(text):
            return
        # Transitional rollouts can persist the legacy and scoped forms of one input.
        modern_source = "item_completed.UserMessage"
        if (turn.requests and turn.requests[-1] == text and not turn.final_source
                and {turn.last_request_source, source} == {modern_source, "user_message"}):
            turn.last_request_source = modern_source
            return
        turn.add_request(text, source)
        self.mark("user", turn.turn_id, text)

    def _auto_continuation_anchor(self, latest: _Turn) -> tuple[dict, _Turn] | None:
        if (latest.status != "insufficient_context" or latest.saw_user_item
                or not latest.completion_ok):
            return None
        previous = next((
            turn for turn in reversed(tuple(self.turns)[:-1])
            if turn.status == "ready" and turn.requests
        ), None)
        if previous is None:
            return None
        anchor = previous.anchor()
        anchor.update(
            turn_id=latest.turn_id,
            final_result=latest.final[:_TEXT_LIMIT],
            evidence=[*anchor["evidence"], "automatic_continuation"],
        )
        return anchor, previous

    def packet(self) -> dict:
        latest = self.latest
        fallback = self._auto_continuation_anchor(latest) if latest else None
        anchor = fallback[0] if fallback else (latest.anchor() if latest else None)
        status = "ready" if fallback else (latest.status if latest else "insufficient_context")
        excluded_turn_ids = {latest.turn_id} if latest else set()
        if fallback:
            excluded_turn_ids.add(fallback[1].turn_id)
        history = deque(maxlen=_HISTORY_LIMIT)
        for turn in self.turns:
            if turn.turn_id not in excluded_turn_ids and (item := turn.anchor()) is not None:
                history.append({
                    key: item[key] for key in ("turn_id", "user_request", "final_result")
                })
        return {
            "status": status,
            "revision": self.revision.hexdigest(),
            "anchor": anchor,
            "history": list(history),
            "turns": [turn.observation() for turn in self.turns],
            "latest_turn_id": latest.turn_id if latest else None,
        }


def read_codex_turns(path: Path, session_id: str) -> dict:
    """Return bounded chronological observations and an anchor for a proven latest turn.

    Legacy unscoped message events require matching session metadata and an unambiguous
    lifecycle window. A rollback or unreadable record invalidates observations before it.
    """
    rollout = _Rollout(session_id)
    try:
        with path.open("rb") as stream:
            while line := stream.readline(_LINE_LIMIT + 1):
                if len(line) > _LINE_LIMIT:
                    raise ValueError("rollout record exceeds read limit")
                if line.strip():
                    rollout.read_record(json.loads(line))
    except (OSError, ValueError, RecursionError):
        rollout.fence("unreadable")
    return rollout.packet()
