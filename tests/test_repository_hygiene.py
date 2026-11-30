"""Private runtime files stay outside Git while public source remains eligible."""

from __future__ import annotations

import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class RepositoryHygieneTests(unittest.TestCase):
    def test_private_runtime_paths_are_ignored_but_source_is_not(self) -> None:
        private = [
            ".local/recovery/queue.json",
            ".local/orchestrator/worktrees/run/_dirty/backup.patch",
            ".local/orchestrator/worktrees/run/_dirty/untracked.tar.gz",
            ".local/tmp/check/output.json",
            ".debug/reference/host/source.js",
            "docs/plans/local.md",
            "memory/notes/local.md",
            "config/continuation.sqlite3-wal",
            "config/sidecar.config.json",
            "dist/extension.zip",
            "workbuddy-extension/prompt-sidecar-workbuddy/release/notes.json",
            "private.key",
        ]
        public = [
            "AGENTS.md", "README.md", "backend/orchestrator_l0.py",
            "config/sidecar.config.example.json", "extension/manifest.json",
            "scripts/package_extension.sh", "tests/test_repository_hygiene.py",
            "dsh-plugin/prompt-sidecar-bridge/docs/DETAIL.md",
        ]
        result = subprocess.run(
            ["git", "check-ignore", "--no-index", "--stdin"],
            cwd=ROOT, input="\n".join(private + public) + "\n",
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(result.stdout.splitlines()), set(private))

    def test_no_ignored_files_are_already_tracked(self) -> None:
        result = subprocess.run(
            ["git", "ls-files", "--cached", "--ignored", "--exclude-standard"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stdout, "", "Private or generated files remain tracked")


if __name__ == "__main__":
    unittest.main()
