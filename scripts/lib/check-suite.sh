#!/usr/bin/env bash
# Internal check commands. Use scripts/check.sh for an isolated temporary workspace.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT_DIR"
PYTHON_BIN="${PYTHON_BIN:-python3}"

PYTHONDONTWRITEBYTECODE=1 "$PYTHON_BIN" -m unittest discover -s tests -v
for test_file in tests/test_*.js; do
    node "$test_file"
done
node --test workbuddy-extension/prompt-sidecar-workbuddy/test/*.test.cjs
for source_file in frontend/app.js frontend/theme.js frontend/modules/*.js \
    dsh-plugin/prompt-sidecar-bridge/index.js extension/background.js extension/sidepanel.js \
    workbuddy-extension/prompt-sidecar-workbuddy/server/index.cjs \
    scripts/package_workbuddy_extension.mjs scripts/with-temp.mjs \
    scripts/lib/temp-workspace.mjs; do
    node --check "$source_file"
done
for source_file in scripts/start.sh scripts/stop.sh scripts/check.sh scripts/secret-scan.sh \
    scripts/install-local.sh scripts/package_extension.sh scripts/setup-claude-inbox.sh \
    scripts/lib/check-suite.sh .githooks/pre-push; do
    bash -n "$source_file"
done
git diff --check
bash scripts/secret-scan.sh
