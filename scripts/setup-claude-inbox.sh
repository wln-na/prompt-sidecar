#!/usr/bin/env bash
# Wire Claude Code up so Prompt Sidecar can deliver prompts over a session's
# inbox socket instead of driving the GUI with Accessibility permissions.
#
# Everything here goes into the user's ~/.claude/settings.json:
#   1. SessionStart/Stop/SessionEnd hooks that record each session's inbox
#      socket path (the one piece Claude Code doesn't expose any other way)
#   2. crossSessionInbound: "accept", because Sidecar sends as a peer session
#      and the default can hold or drop it
#
# Hooks are written to settings.json rather than shipped as a plugin hook:
# plugin-provided hooks did not fire in practice, while settings.json hooks do.
#
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CLAUDE_SETTINGS="${PROMPT_SIDECAR_CLAUDE_SETTINGS:-$HOME/.claude/settings.json}"
SETUP_STATE="${PROMPT_SIDECAR_CLAUDE_SETUP_STATE:-$HOME/Library/Application Support/PromptSidecar/claude-inbox-setup.json}"
HOOK_MARKER="prompt-sidecar-inbox"
DRY_RUN=0

if [ "${PROMPT_SIDECAR_SKIP_CLAUDE_SETUP:-0}" = "1" ]; then
    echo "Skipping Claude Code inbox setup (PROMPT_SIDECAR_SKIP_CLAUDE_SETUP=1)."
    exit 0
fi

for argument in "$@"; do
    case "$argument" in
        --dry-run) DRY_RUN=1 ;;
        --help|-h)
            cat <<'EOF'
Usage: setup-claude-inbox.sh [--dry-run]

Writes Prompt Sidecar's inbox-socket hooks and crossSessionInbound into
~/.claude/settings.json, so Prompt Sidecar can deliver prompts to a running
Claude Code session with no macOS permission grant and without switching the
user's focus to an app window.

Environment overrides:
  PROMPT_SIDECAR_SKIP_CLAUDE_SETUP=1   skip this script entirely
  PROMPT_SIDECAR_CLAUDE_SETTINGS       override ~/.claude/settings.json
  PROMPT_SIDECAR_CLAUDE_SETUP_STATE    where to record what was applied
EOF
            exit 0
            ;;
        *)
            echo "Unknown argument: $argument" >&2
            exit 2
            ;;
    esac
done

HOOK_SCRIPT="$ROOT_DIR/claude-plugin/prompt-sidecar-inbox/scripts/register_session.py"
PYTHON_BIN_RESOLVED="${PYTHON_BIN:-$(command -v python3 2>/dev/null || true)}"
if [ -z "$PYTHON_BIN_RESOLVED" ]; then
    echo "Python 3 is required to register Claude Code sessions." >&2
    exit 1
fi
if [ ! -f "$HOOK_SCRIPT" ]; then
    echo "Hook script missing: $HOOK_SCRIPT" >&2
    exit 1
fi

echo "Claude Code inbox setup"
echo "  settings:    $CLAUDE_SETTINGS"
echo "  hook script: $HOOK_SCRIPT"

if [ "$DRY_RUN" -eq 1 ]; then
    echo "Dry run complete; no files were changed."
    exit 0
fi

"$PYTHON_BIN_RESOLVED" - "$CLAUDE_SETTINGS" "$SETUP_STATE" "$HOOK_SCRIPT" \
    "$PYTHON_BIN_RESOLVED" "$HOOK_MARKER" <<'PY'
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

settings_path = Path(sys.argv[1]).expanduser()
state_path = Path(sys.argv[2]).expanduser()
hook_script = Path(sys.argv[3]).resolve()
python_bin = sys.argv[4]
marker = sys.argv[5]

EXIT_SAFE = "|| true"


def hook_entry(event: str) -> dict:
    # The trailing `|| true` keeps a registry failure from ever blocking the
    # user's session; the hook's own exit code never matters to Claude Code.
    command = (
        f'"{python_bin}" "{hook_script}" --event {event} '
        f'2>/dev/null {EXIT_SAFE}'
    )
    return {"hooks": [{"type": "command", "command": command}]}


def is_ours(entry: object) -> bool:
    """Match our hooks even when an older run recorded a different path."""
    if not isinstance(entry, dict):
        return False
    for hook in entry.get("hooks") or []:
        command = str((hook or {}).get("command") or "")
        if marker in command or str(hook_script) in command:
            return True
        # A stale entry from an earlier checkout still names this script.
        if "register_session.py" in command:
            return True
    return False


def merge_hooks(existing: object) -> tuple[dict, int]:
    """Add or refresh our three hooks without disturbing anyone else's."""
    current = existing if isinstance(existing, dict) else {}
    kept: dict[str, list] = {}
    for event, entries in current.items():
        if not isinstance(entries, list):
            kept[event] = entries
            continue
        survivors = [entry for entry in entries if not is_ours(entry)]
        if survivors:
            kept[event] = survivors
        elif entries:
            # Drop the key entirely when only our stale hook was there.
            continue
    added = 0
    for event in ("SessionStart", "Stop", "SessionEnd"):
        kept.setdefault(event, []).append(hook_entry(event))
        added += 1
    return kept, added


def load() -> dict:
    if not settings_path.exists():
        return {}
    try:
        payload = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Cannot read {settings_path}: {exc}")
    if not isinstance(payload, dict):
        raise SystemExit(f"{settings_path} does not contain a JSON object")
    return payload


def save(payload: dict) -> None:
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    if settings_path.exists():
        backup = settings_path.with_suffix(settings_path.suffix + ".bak")
        backup.write_text(settings_path.read_text(encoding="utf-8"), encoding="utf-8")
    fd, temp = tempfile.mkstemp(dir=str(settings_path.parent), prefix=".settings-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp, settings_path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


payload = load()
changed = False

prior_hooks = payload.get("hooks")
merged, added = merge_hooks(prior_hooks)
if merged != prior_hooks:
    payload["hooks"] = merged
    changed = True
    print(f"  hooks: registered {added} (SessionStart, Stop, SessionEnd)")
else:
    print("  hooks: already registered")

previous_inbound = payload.get("crossSessionInbound")
if previous_inbound != "accept":
    payload["crossSessionInbound"] = "accept"
    changed = True
    print(f"  crossSessionInbound: {previous_inbound!r} -> 'accept'")
else:
    print("  crossSessionInbound: already accept")

if changed:
    save(payload)

state_path.parent.mkdir(parents=True, exist_ok=True)
state = {
    "settings_path": str(settings_path),
    "hook_script": str(hook_script),
    "python_bin": python_bin,
    "hooks_registered": added,
    "cross_session_inbound": "accept",
    "previous_cross_session_inbound": previous_inbound,
    "settings_changed": changed,
    "applied_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
}
state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
state_path.chmod(0o600)
PY

echo "Claude Code inbox setup done. Restart any open Claude Code session so the"
echo "SessionStart hook registers its socket."
