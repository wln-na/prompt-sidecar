#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"
PYTHON_BIN="${PYTHON_BIN:-python3}"

for tool in "$PYTHON_BIN" node gitleaks; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Required validation tool not found: $tool" >&2
        exit 2
    fi
done

# Child scripts also use PYTHON_BIN as an executable path, not only a PATH lookup.
PYTHON_BIN="$("$PYTHON_BIN" -c 'import sys; print(sys.executable)')"

"$PYTHON_BIN" -c '
try:
    from compression import zstd
except ImportError:
    try:
        import zstandard
    except ImportError:
        raise SystemExit("DSH tests require zstandard: install requirements/test.txt")
'

export PYTHON_BIN
exec node "$ROOT_DIR/scripts/with-temp.mjs" -- bash "$ROOT_DIR/scripts/lib/check-suite.sh"
