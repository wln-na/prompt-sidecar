#!/usr/bin/env bash
set -euo pipefail

REPOSITORY_URL="${PROMPT_SIDECAR_REPOSITORY_URL:-https://github.com/wln-na/prompt-sidecar.git}"
INSTALL_ROOT="${PROMPT_SIDECAR_INSTALL_ROOT:-$HOME/Library/Application Support/PromptSidecar}"
SOURCE_DIR="${PROMPT_SIDECAR_SOURCE_DIR:-$INSTALL_ROOT/source}"
STATE_FILE="${PROMPT_SIDECAR_INSTALL_STATE:-$INSTALL_ROOT/install-state.json}"
PORT="${PORT:-9876}"
DRY_RUN=0

for argument in "$@"; do
    case "$argument" in
        --dry-run)
            DRY_RUN=1
            ;;
        --help|-h)
            cat <<'EOF'
Usage: install-local.sh [--dry-run]

Installs Prompt Sidecar Local for the current macOS user, starts its
LaunchAgent, and records the installation status for the hosted panel.

Environment overrides:
  PROMPT_SIDECAR_REPOSITORY_URL
  PROMPT_SIDECAR_INSTALL_ROOT
  PROMPT_SIDECAR_SOURCE_DIR
  PROMPT_SIDECAR_INSTALL_STATE
  PORT
EOF
            exit 0
            ;;
        *)
            echo "Unknown argument: $argument" >&2
            exit 2
            ;;
    esac
done

if [ "$(uname -s)" != "Darwin" ]; then
    echo "This installer currently supports macOS only." >&2
    echo "Run 'python3 backend/server.py' from a source checkout on other platforms." >&2
    exit 1
fi

PYTHON_BIN="${PYTHON_BIN:-$(command -v python3.14 2>/dev/null || command -v python3 2>/dev/null || true)}"
if [ -z "$PYTHON_BIN" ] || [ ! -x "$PYTHON_BIN" ]; then
    echo "Python 3 is required: https://www.python.org/downloads/" >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || true)"
CURRENT_CHECKOUT=""
if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/../backend/server.py" ]; then
    CURRENT_CHECKOUT="$(cd "$SCRIPT_DIR/.." && pwd)"
fi

if [ -n "$CURRENT_CHECKOUT" ]; then
    SOURCE_DIR="$CURRENT_CHECKOUT"
    INSTALL_MODE="local-checkout"
else
    INSTALL_MODE="managed-copy"
fi

echo "Prompt Sidecar Local installer"
echo "  source:       $SOURCE_DIR"
echo "  install mode: $INSTALL_MODE"
echo "  state file:   $STATE_FILE"
echo "  local port:   $PORT"

if [ "$DRY_RUN" -eq 1 ]; then
    echo "Dry run complete; no files or services were changed."
    exit 0
fi

if [ "$INSTALL_MODE" = "managed-copy" ]; then
    if ! command -v git >/dev/null 2>&1; then
        echo "git is required to download Prompt Sidecar." >&2
        exit 1
    fi
    mkdir -p "$INSTALL_ROOT"
    if [ -d "$SOURCE_DIR/.git" ]; then
        git -C "$SOURCE_DIR" fetch --depth 1 origin main
        git -C "$SOURCE_DIR" reset --hard origin/main
    else
        if [ -e "$SOURCE_DIR" ]; then
            echo "Install directory exists but is not a Git checkout: $SOURCE_DIR" >&2
            echo "Move it aside or set PROMPT_SIDECAR_SOURCE_DIR to another path." >&2
            exit 1
        fi
        git clone --depth 1 --branch main "$REPOSITORY_URL" "$SOURCE_DIR"
    fi
fi

chmod +x "$SOURCE_DIR/scripts/start.sh" "$SOURCE_DIR/scripts/stop.sh" \
    "$SOURCE_DIR/scripts/setup-claude-inbox.sh"
PORT="$PORT" "$SOURCE_DIR/scripts/start.sh"

VERSION="$(
    sed -n 's/^APP_VERSION = "\([^"]*\)"$/\1/p' \
        "$SOURCE_DIR/backend/server.py" | head -n 1
)"
mkdir -p "$(dirname "$STATE_FILE")"
umask 077
"$PYTHON_BIN" - "$STATE_FILE" "$SOURCE_DIR" "$INSTALL_MODE" "$PORT" "$VERSION" <<'PY'
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

state_path = Path(sys.argv[1])
source_dir = Path(sys.argv[2])
install_mode = sys.argv[3]
port = int(sys.argv[4])
version = sys.argv[5]
payload = {
    "install_mode": install_mode,
    "source_dir": str(source_dir),
    "port": port,
    "version": version,
    "installed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
}
state_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
state_path.chmod(0o600)
PY

echo "Prompt Sidecar Local is installed and running: http://127.0.0.1:$PORT"
echo "Install status: $STATE_FILE"
