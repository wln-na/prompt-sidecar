"""Read corroborated turns from a local DSH v4 session log."""
from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
from typing import BinaryIO, Protocol

class _FrameDecoder(Protocol):
    eof: bool
    unused_data: bytes

    def decompress(self, data: bytes) -> bytes: ...


try:
    from compression.zstd import ZstdDecompressor, ZstdError

    def _decoder() -> _FrameDecoder:
        return ZstdDecompressor()
except ImportError:
    try:
        from zstandard import ZstdDecompressor, ZstdError

        def _decoder() -> _FrameDecoder:
            return ZstdDecompressor().decompressobj()
    except ImportError:
        class ZstdError(Exception):
            pass

        def _decoder() -> _FrameDecoder:
            raise ZstdError("Zstandard support unavailable")


_LINE_LIMIT = 16 * 1024 * 1024
_TEXT_LIMIT = 24_000
_TURN_LIMIT = 24
_REQUEST_LIMIT = 8
_HISTORY_LIMIT = 4
_INJECTION = re.compile(
    r"</?(?:skill|skill_content|system-reminder|system_warning|task-director|"
    r"codex_apps_client_time_context|environment_context)\b", re.IGNORECASE,
)
_TOOL_EVENTS = {"tool/call", "tool/result"}
_TURN_EVENTS = {
    "turn/start", "turn/end", "step/start", "step/end", "user/message", "assistant/message",
    *_TOOL_EVENTS,
}


def _records(stream: BinaryIO) -> Iterator[dict]:
    # DSH appends concatenated frames. The frame EOF check detects truncated compressed
    # data even if the decoder has already exposed a complete-looking JSONL prefix.
    decoder = None
    pending = bytearray()
    while data := stream.read(1024):
        while data:
            if decoder is None:
                decoder = _decoder()
            output = decoder.decompress(data)
            lines = output.split(b"\n")
            if len(lines) > 1:
                pending.extend(lines[0])
                for line in (pending, *lines[1:-1]):
                    if len(line) > _LINE_LIMIT:
                        raise ValueError("DSH record exceeds read limit")
                    if line.strip():
                        record = json.loads(line.decode("utf-8"))
                        if not isinstance(record, dict) or not isinstance(record.get("type"), str):
                            raise ValueError("invalid DSH record")
                        yield record
                pending = bytearray(lines[-1])
            else:
                pending.extend(output)
            if len(pending) > _LINE_LIMIT:
                raise ValueError("DSH record exceeds read limit")
            data = decoder.unused_data if decoder.eof else b""
            if decoder.eof:
                decoder = None
    if decoder is not None or pending.strip():
        raise ValueError("incomplete DSH log")


def _source(message: dict) -> object:
    source = message.get("source")
    return source.get("kind") if isinstance(source, dict) else None


def _safe_text(value: object) -> bool:
    return (isinstance(value, str) and not _INJECTION.search(value)
            and not re.search(r"[\ud800-\udfff]", value))


def _request(data: dict) -> str:
    parts = data.get("content")
    if not isinstance(parts, list) or len(parts) != 1 or not isinstance(parts[0], dict):
        return ""
    part = parts[0]
    text = part.get("text")
    if (part.get("type") == "text" and isinstance(text, str) and text.strip()
            and len(text) <= _TEXT_LIMIT and _safe_text(text)):
        return text
    return ""


def _final(data: dict) -> str:
    message = data.get("message")
    if (not isinstance(message, dict) or _source(message) != "model"
            or message.get("role", "assistant") != "assistant"):
        return ""
    content = message.get("content")
    if not isinstance(content, list):
        return ""
    chunks = []
    for part in content:
        if not isinstance(part, dict):
            return ""
        if part.get("type") == "reasoning":
            continue
        text = part.get("text")
        if part.get("type") != "text" or not isinstance(text, str) or not _safe_text(text):
            return ""
        chunks.append(text)
    return "\n".join(chunks).strip()[:_TEXT_LIMIT]


@dataclass
class _Turn:
    number: int
    status: str = "in_progress"
    step: int = 0
    step_open: bool = False
    saw_assistant: bool = False
    saw_tool: bool = False
    interrupted: bool = False
    requests: deque[str] = field(default_factory=lambda: deque(maxlen=_REQUEST_LIMIT))
    request: str = ""
    final: str = ""

    @property
    def turn_id(self) -> str:
        return str(self.number)

    def pair_with(self, data: dict) -> None:
        if (type(data.get("turn")) is not int or data["turn"] != self.number
                or type(data.get("step")) is not int or data["step"] != self.step):
            raise ValueError("uncorrelated DSH step")

    def anchor(self) -> dict | None:
        if self.status != "ready":
            return None
        return {
            "turn_id": self.turn_id,
            "user_request": self.request,
            "final_result": self.final,
            "evidence": [
                "turn/start", "user/message.source.user", "assistant/message.source.model.text",
                "step/end", "turn/end.reason.completed",
            ],
        }


class _Session:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.confirmed = False
        self.in_seed = False
        self.turns: deque[_Turn] = deque(maxlen=_TURN_LIMIT)
        self.last_number = 0
        self.revision = hashlib.sha256()

    def mark(self, *values: object) -> None:
        self.revision.update(json.dumps(values, separators=(",", ":")).encode("ascii") + b"\n")

    def read(self, record: dict) -> None:
        kind = record["type"]
        if not self.confirmed:
            if (kind != "session" or record.get("version") != 4
                    or not self.session_id or record.get("id") != self.session_id):
                raise ValueError("unverified DSH session")
            self.confirmed = True
            self.in_seed = record.get("isSeeded") is True
            self.mark("session", self.session_id, self.in_seed)
            return
        if kind == "session":
            raise ValueError("duplicate DSH session header")
        turn = self.turns[-1] if self.turns else None
        if kind == "session/end-seed":
            if turn and turn.status == "in_progress":
                raise ValueError("DSH seed boundary during turn")
            self.in_seed = False
            self.mark(kind)
            return
        if self.in_seed or kind not in _TURN_EVENTS:
            return
        data = record.get("data")
        if not isinstance(data, dict):
            raise ValueError("invalid DSH turn event")
        if kind == "turn/start":
            number = data.get("turn")
            if (type(number) is not int or number <= self.last_number
                    or (turn and turn.status == "in_progress")):
                raise ValueError("ambiguous DSH turn start")
            self.last_number = number
            self.turns.append(_Turn(number))
            self.mark(kind, number)
            return
        if kind == "user/message" and _source(data) != "user":
            return
        if turn is None or turn.status != "in_progress":
            raise ValueError("DSH turn event outside an active turn")
        if kind == "user/message":
            if (not turn.step_open or turn.saw_assistant or data.get("role", "user") != "user"
                    or ("turn" in data and (type(data["turn"]) is not int
                                           or data["turn"] != turn.number))
                    or ("step" in data and (type(data["step"]) is not int
                                           or data["step"] != turn.step))):
                raise ValueError("unscoped DSH user message")
            turn.request = _request(data)
            if turn.request:
                turn.requests.append(turn.request)
            self.mark(kind, turn.request)
            return
        if type(data.get("turn")) is not int or data["turn"] != turn.number:
            raise ValueError("uncorrelated DSH turn")
        if kind == "turn/end":
            reason = data.get("reason")
            completed = isinstance(reason, dict) and reason.get("kind") == "completed"
            turn.status = "insufficient_context"
            if completed and not turn.step_open and not turn.interrupted:
                if turn.request and turn.final:
                    turn.status = "ready"
            self.mark(kind, turn.number, completed, turn.status, turn.final)
        elif kind == "step/start":
            step = data.get("step")
            if turn.step_open or type(step) is not int or step != turn.step + 1:
                raise ValueError("ambiguous DSH step start")
            turn.step = step
            turn.step_open = True
            turn.saw_assistant = False
            turn.saw_tool = False
            turn.final = ""
        elif kind == "step/end":
            turn.pair_with(data)
            if not turn.step_open:
                raise ValueError("DSH step end without start")
            turn.step_open = False
        elif kind in _TOOL_EVENTS:
            turn.pair_with(data)
            if not turn.step_open:
                raise ValueError("DSH tool event outside an active step")
            turn.saw_tool = True
            turn.final = ""
        elif kind == "assistant/message":
            turn.pair_with(data)
            if not turn.step_open or turn.saw_assistant:
                raise ValueError("ambiguous DSH assistant message")
            turn.saw_assistant = True
            if data.get("interrupted") not in (None, False):
                turn.interrupted = True
                self.mark("assistant/interrupted", turn.number)
            if not turn.saw_tool:
                turn.final = _final(data)

    def packet(self) -> dict:
        latest = self.turns[-1] if self.turns else None
        history = deque(maxlen=_HISTORY_LIMIT)
        for turn in self.turns:
            if turn is not latest and (anchor := turn.anchor()) is not None:
                history.append({
                    key: anchor[key] for key in ("turn_id", "user_request", "final_result")
                })
        return {
            "status": latest.status if latest else "insufficient_context",
            "revision": self.revision.hexdigest(),
            "anchor": latest.anchor() if latest else None,
            "history": list(history),
            "turns": [
                {"turn_id": turn.turn_id, "user_requests": list(turn.requests)}
                for turn in self.turns
            ],
            "latest_turn_id": latest.turn_id if latest else None,
        }


def read_dsh_turns(path: Path, session_id: str) -> dict:
    """Read bounded turn evidence from a matching session.v4.jsonl.zstd file.

    Only user messages recorded inside an active step attest consumption. Inbox splices
    describe scheduling, and seeded turns can come from a different session.
    """
    session = _Session(session_id)
    try:
        with path.open("rb") as stream:
            for record in _records(stream):
                session.read(record)
    except (OSError, ValueError, RecursionError, ZstdError):
        session.mark("unreadable")
        session.turns.clear()
    return session.packet()
