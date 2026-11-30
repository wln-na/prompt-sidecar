"""Exercise the public check entry without recursively running the entire suite."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class CheckWorkspaceTests(unittest.TestCase):
    def run_check(self, exit_code: int, python_bin: str = sys.executable) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory).resolve()
            checkout = fixture / "checkout with spaces"
            for name in ("check.sh", "with-temp.mjs", "lib/temp-workspace.mjs"):
                destination = checkout / "scripts" / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / "scripts" / name, destination)
            suite = checkout / "scripts/lib/check-suite.sh"
            suite.write_text(
                '''#!/usr/bin/env bash
set -euo pipefail
[ -x "$PYTHON_BIN" ]
"$PYTHON_BIN" - <<'PYTHON'
import json, os, pathlib, sys, tempfile
path = pathlib.Path(tempfile.mkdtemp())
(path / "python-fixture").write_text("test")
pathlib.Path(os.environ["CHECK_RECORD"]).write_text(json.dumps({
    "cwd": os.getcwd(), "python": sys.executable, "temp": str(path),
    "python_env": os.environ["PYTHON_BIN"],
    "root": os.environ["PROMPT_SIDECAR_TMP_DIR"],
    "tmpdir": os.environ["TMPDIR"], "tmp": os.environ["TMP"],
    "temp_env": os.environ["TEMP"],
    "bytecode": os.environ["PYTHONDONTWRITEBYTECODE"],
}))
PYTHON
node -e 'const fs = require("node:fs"), path = require("node:path");
    fs.writeFileSync(path.join(require("node:os").tmpdir(), "node-fixture"), "test");'
exit "$CHECK_EXIT"
''', encoding="utf-8",
            )
            bin_dir = fixture / "bin"
            bin_dir.mkdir()
            scanner = bin_dir / "gitleaks"
            scanner.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            scanner.chmod(0o700)
            temp_root = fixture / "temporary files"
            temp_root.mkdir(mode=0o700)
            sentinel = temp_root / "keep.txt"
            sentinel.write_text("existing file", encoding="utf-8")
            record = fixture / "record.json"
            result = subprocess.run(
                ["bash", str(checkout / "scripts/check.sh")],
                cwd=fixture,
                env={
                    **os.environ,
                    "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
                    "PYTHON_BIN": python_bin,
                    "PROMPT_SIDECAR_TMP_DIR": str(temp_root),
                    "CHECK_RECORD": str(record),
                    "CHECK_EXIT": str(exit_code),
                },
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, exit_code, result.stderr)
            observed = json.loads(record.read_text(encoding="utf-8"))
            self.assertEqual(observed["cwd"], str(checkout))
            expected_python = subprocess.check_output(
                [python_bin, "-c", "import sys; print(sys.executable)"], text=True,
            ).strip()
            self.assertEqual(Path(observed["python"]).resolve(), Path(expected_python).resolve())
            self.assertTrue(Path(observed["python_env"]).is_absolute())
            self.assertEqual(
                Path(observed["python_env"]).resolve(), Path(expected_python).resolve(),
            )
            workspace = Path(observed["root"])
            self.assertEqual(workspace.parent, temp_root)
            self.assertEqual(Path(observed["temp"]).parent, workspace)
            for name in ("tmpdir", "tmp", "temp_env"):
                self.assertEqual(observed[name], str(workspace))
            self.assertEqual(observed["bytecode"], "1")
            self.assertFalse(workspace.exists())
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "existing file")
            self.assertEqual(list(temp_root.iterdir()), [sentinel])

    def test_check_entry_preserves_cwd_python_and_cleans_success(self) -> None:
        self.run_check(0)

    def test_check_entry_preserves_failure_and_only_cleans_its_workspace(self) -> None:
        self.run_check(23)

    def test_check_entry_resolves_python_command_for_child_scripts(self) -> None:
        self.run_check(0, "python3")


if __name__ == "__main__":
    unittest.main()
