#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
OUTPUT_DIR="${PROMPT_SIDECAR_DIST_DIR:-$ROOT_DIR/dist}"
OUTPUT_FILE="$OUTPUT_DIR/prompt-sidecar-side-panel.zip"
RELEASE_FILES=(manifest.json background.js sidepanel.html sidepanel.js sidepanel.css)

"${PYTHON_BIN:-python3}" - "$ROOT_DIR/extension" "${RELEASE_FILES[@]}" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
if root.is_symlink():
    raise SystemExit("extension source must not be a symlink")
for name in sys.argv[2:]:
    path = root / name
    if path.is_symlink() or not path.is_file():
        raise SystemExit(f"release file must be a regular file: {name}")
data = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
if data.get("manifest_version") != 3:
    raise SystemExit("extension manifest must use Manifest V3")
if data.get("side_panel", {}).get("default_path") != "sidepanel.html":
    raise SystemExit("side panel entry is missing")
if "sidePanel" not in data.get("permissions", []):
    raise SystemExit("sidePanel permission is missing")
PY

mkdir -p "$OUTPUT_DIR"
rm -f "$OUTPUT_FILE"
(cd "$ROOT_DIR/extension" && zip -q "$OUTPUT_FILE" "${RELEASE_FILES[@]}")
echo "$OUTPUT_FILE"
