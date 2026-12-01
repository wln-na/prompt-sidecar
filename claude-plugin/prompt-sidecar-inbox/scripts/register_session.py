#!/usr/bin/env python3
"""Record a Claude Code session's inbox socket so Prompt Sidecar can reach it.

Claude Code binds a per-session Unix domain socket for cross-session messaging
and exports ``CLAUDE_CODE_MESSAGING_SOCKET`` (plus ``CLAUDE_CODE_MESSAGING_TOKEN``)
to hook processes. The mapping from session id to socket path isn't published,
so this hook captures it from the environment and writes a registry entry that
the Sidecar connector reads instead of guessing.

Registered from these hook events, each of which fires while the session exists:

    SessionStart  -> session appears in the registry
    Stop          -> refreshed, so a relocated socket is re-learned
    SessionEnd    -> entry removed

The registry is a single JSON file shared by all sessions. Writes merge under a
file lock and are replaced atomically so a concurrent hook can't truncate a
partially written file.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_REGISTRY = (
    Path.home() / "Library" / "Application Support" / "PromptSidecar" / "claude-sessions.json"
)
MAX_ENTRIES = 200


def registry_path() -> Path:
    configured = os.environ.get("PROMPT_SIDECAR_CLAUDE_REGISTRY", "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_REGISTRY


def read_payload() -> dict:
    """Hook input arrives as JSON on stdin."""
    try:
        raw = sys.stdin.read()
    except (OSError, ValueError):
        return {}
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def session_identity(payload: dict) -> tuple[str, str]:
    session_id = str(payload.get("session_id") or "").strip()
    transcript = str(payload.get("transcript_path") or "").strip()
    return session_id, transcript


def load_registry(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "sessions": {}}
    if not isinstance(data, dict):
        return {"version": 1, "sessions": {}}
    sessions = data.get("sessions")
    if not isinstance(sessions, dict):
        data["sessions"] = {}
    data.setdefault("version", 1)
    return data


def write_registry(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(dir=str(path.parent), prefix=".claude-sessions-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def prune(sessions: dict, keep: int = MAX_ENTRIES) -> dict:
    if len(sessions) <= keep:
        return sessions
    ordered = sorted(
        sessions.items(),
        key=lambda item: str(item[1].get("updated_at") or ""),
        reverse=True,
    )
    return dict(ordered[:keep])


def main() -> int:
    parser = argparse.ArgumentParser(description="Registry a Claude Code session inbox socket")
    parser.add_argument("--event", default=os.environ.get("PROMPT_SIDECAR_HOOK_EVENT", "SessionStart"))
    args = parser.parse_args()

    payload = read_payload()
    session_id, transcript = session_identity(payload)
    if not session_id:
        # Nothing to key the entry on; never fail the hook and stall the session.
        return 0

    path = registry_path()
    lock_path = path.with_suffix(path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        with open(lock_path, "w", encoding="utf-8") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            data = load_registry(path)
            sessions = data["sessions"]
            event = str(args.event or "").strip().lower()

            if event == "sessionend":
                sessions.pop(session_id, None)
            else:
                socket_path = os.environ.get("CLAUDE_CODE_MESSAGING_SOCKET", "").strip()
                token = os.environ.get("CLAUDE_CODE_MESSAGING_TOKEN", "").strip()
                existing = sessions.get(session_id) if isinstance(sessions.get(session_id), dict) else {}
                if socket_path:
                    # The token is deliberately NOT persisted: macOS and Linux accept
                    # socket connections without it, and writing it to a world-readable
                    # file would hand message-injection authority to anything on the box.
                    sessions[session_id] = {
                        "session_id": session_id,
                        "socket": socket_path,
                        "has_token": bool(token),
                        "transcript_path": transcript or str(existing.get("transcript_path") or ""),
                        "cwd": str(payload.get("cwd") or existing.get("cwd") or ""),
                        "event": args.event,
                        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    }
                elif existing:
                    # Keep the last known socket rather than dropping a usable entry.
                    existing["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                    sessions[session_id] = existing

            data["sessions"] = prune(sessions)
            data["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            write_registry(path, data)
    except OSError:
        # A registry failure must not break the user's session.
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
