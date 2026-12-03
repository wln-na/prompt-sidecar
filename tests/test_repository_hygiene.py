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
            "dist/package.zip",
            "workbuddy-extension/prompt-sidecar-workbuddy/release/notes.json",
            "private.key",
        ]
        public = [
            "AGENTS.md", "README.md", "backend/orchestrator_l0.py",
            "config/sidecar.config.example.json", "frontend/index.html",
            ".github/workflows/check.yml", "tests/test_repository_hygiene.py",
            "dsh-plugin/prompt-sidecar-bridge/docs/DETAIL.md",
        ]
        result = subprocess.run(
            ["git", "check-ignore", "--no-index", "--stdin"],
            cwd=ROOT, input="\n".join(private + public) + "\n",
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(result.stdout.splitlines()), set(private))

    def test_public_panel_and_sidepanel_artifacts_are_absent(self) -> None:
        removed = [
            ".github/workflows/deploy-pages.yml",
            ".github/workflows/package-extension.yml",
            "extension",
            "scripts/package_extension.sh",
            "tests/test_side_panel_extension.js",
        ]
        for name in removed:
            with self.subTest(name=name):
                self.assertFalse((ROOT / name).exists(), name)
        combined = "\n".join([
            (ROOT / "README.md").read_text(encoding="utf-8"),
            (ROOT / "AGENTS.md").read_text(encoding="utf-8"),
        ])
        self.assertNotIn("https://app.promptsidecar.com", combined)
        self.assertNotIn("https://wln-na.github.io/prompt-sidecar/", combined)

    def test_ci_runs_the_full_repository_check(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "check.yml").read_text(encoding="utf-8")
        self.assertIn("pull_request:", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("fetch-depth: 0", workflow)
        self.assertIn("requirements/test.txt", workflow)
        self.assertIn("github.com/zricethezav/gitleaks/v8@v8.30.1", workflow)
        self.assertIn("bash scripts/check.sh", workflow)
        self.assertIn("PYTHON_BIN: python", workflow)

    def test_public_candidates_do_not_expose_the_local_username_path(self) -> None:
        home_path = "/Users/" + "linda"
        windows_path = "C:/Users/" + "linda"
        result = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT,
            capture_output=True,
            check=True,
        )
        tracked = ROOT / "tests" / "test_repository_hygiene.py"
        self.assertTrue(tracked.is_file())
        for name in result.stdout.decode("utf-8").split("\0"):
            if not name:
                continue
            path = ROOT / name
            if not path.is_file():
                continue
            data = path.read_bytes()
            if b"\0" in data:
                continue
            text = data.decode("utf-8", errors="replace")
            self.assertNotIn(home_path, text, name)
            self.assertNotIn(windows_path, text, name)

    def test_no_ignored_files_are_already_tracked(self) -> None:
        result = subprocess.run(
            ["git", "ls-files", "--cached", "--ignored", "--exclude-standard"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        )
        self.assertEqual(result.stdout, "", "Private or generated files remain tracked")


if __name__ == "__main__":
    unittest.main()
