"""Opt-in command hook and reader for Claude Code InstructionsLoaded evidence."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from itertools import islice
from pathlib import Path

from project_space import MAX_FILE_BYTES, _read, _root

RECORD_DIR = "prompt-sidecar/claude-rule-loads"
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def load_records(home: Path, session_id: str, cwd: str, transcript: str) -> dict[str, str]:
    if not SESSION_ID.fullmatch(session_id) or not cwd or not transcript:
        return {}
    directory = home / RECORD_DIR / session_id
    try:
        boundary = directory.resolve(strict=True)
        if boundary != home.resolve() / RECORD_DIR / session_id:
            return {}
        bound_cwd = str(Path(cwd).resolve())
        bound_transcript = str(Path(transcript).resolve())
        records = sorted(islice(boundary.glob("*.json"), 128))
    except (OSError, ValueError, RuntimeError):
        return {}
    found = {}
    for path in records:
        try:
            row = json.loads(_read(path, boundary, 8192))
            if (not isinstance(row, dict) or row.get("session_id") != session_id
                    or row.get("cwd") != bound_cwd
                    or row.get("transcript_path") != bound_transcript):
                continue
            origin, digest = row.get("file_path"), row.get("sha256")
            if (isinstance(origin, str) and isinstance(digest, str)
                    and re.fullmatch(r"[a-f0-9]{64}", digest)):
                found[origin] = digest
        except (OSError, ValueError, RuntimeError):
            continue
    return found


def record_event(home: Path, event: dict) -> None:
    if (event.get("hook_event_name") != "InstructionsLoaded"
            or event.get("memory_type") not in ("Project", "Local") or event.get("agent_id")):
        return
    session_id = event.get("session_id")
    if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
        return
    paths = [Path(event.get(field, "")) for field in ("cwd", "file_path", "transcript_path")]
    if any(not path.is_absolute() for path in paths):
        return
    cwd, origin, transcript = (path.resolve() for path in paths)
    root = _root(cwd, [".git"])
    if not origin.is_relative_to(root):
        return
    text = _read(origin, root, MAX_FILE_BYTES)
    row = {"session_id": session_id, "cwd": str(cwd), "file_path": str(origin),
           "transcript_path": str(transcript), "sha256": hashlib.sha256(text.encode()).hexdigest()}
    folder = home / RECORD_DIR / session_id
    if folder.resolve() != home.resolve() / RECORD_DIR / session_id:
        return
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = hashlib.sha256(f"{cwd}\0{transcript}\0{origin}".encode()).hexdigest()
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as temp:
        try:
            json.dump(row, temp)
            temp.close()
            Path(temp.name).replace(folder / f"{name}.json")
        finally:
            Path(temp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        payload = json.loads(sys.stdin.read(16_384))
        if isinstance(payload, dict):
            record_event(Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"), payload)
    except (OSError, ValueError, TypeError, RuntimeError):
        pass  # Audit hooks must not interrupt the Agent when evidence is unavailable.
