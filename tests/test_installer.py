"""Installer behavior and packaging inputs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class LocalInstallerTests(unittest.TestCase):
    def test_dry_run_reports_install_plan_without_starting(self) -> None:
        result = subprocess.run(
            [str(ROOT / "scripts" / "install-local.sh"), "--dry-run"],
            capture_output=True,
            text=True,
            timeout=5,
            env={**os.environ, "PORT": "9876"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("local-checkout", result.stdout)
        self.assertIn("Dry run complete", result.stdout)
        self.assertNotIn("LaunchAgent", result.stderr)

    def test_installer_uses_safe_managed_checkout_updates(self) -> None:
        script = (ROOT / "scripts" / "install-local.sh").read_text(encoding="utf-8")
        self.assertIn("prompt_sidecar_update_managed_checkout", script)
        self.assertNotIn("reset --hard", script)

    def test_extension_manifest_is_valid_json(self) -> None:
        manifest = json.loads(
            (ROOT / "extension" / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(manifest["side_panel"]["default_path"], "sidepanel.html")

    def test_extension_zip_has_load_unpacked_root_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [str(ROOT / "scripts" / "package_extension.sh")],
                capture_output=True,
                text=True,
                timeout=10,
                env={**os.environ, "PROMPT_SIDECAR_DIST_DIR": directory},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            archive_path = Path(directory) / "prompt-sidecar-side-panel.zip"
            with zipfile.ZipFile(archive_path) as archive:
                names = set(archive.namelist())
        self.assertIn("manifest.json", names)
        self.assertIn("sidepanel.html", names)
        self.assertNotIn("extension/manifest.json", names)

    def test_extension_package_excludes_unlisted_private_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)
            (checkout / "scripts").mkdir()
            script = checkout / "scripts" / "package_extension.sh"
            shutil.copy2(ROOT / "scripts" / "package_extension.sh", script)
            shutil.copytree(ROOT / "extension", checkout / "extension")
            for name in (".env", "session.jsonl", "debug.log", "private.key"):
                (checkout / "extension" / name).write_text("private fixture", encoding="utf-8")
            result = subprocess.run(
                ["bash", str(script)], capture_output=True, text=True, timeout=10,
                env={**os.environ, "PROMPT_SIDECAR_DIST_DIR": str(checkout / "dist")},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with zipfile.ZipFile(checkout / "dist" / "prompt-sidecar-side-panel.zip") as archive:
                self.assertEqual(set(archive.namelist()), {
                    "manifest.json", "background.js", "sidepanel.html",
                    "sidepanel.js", "sidepanel.css",
                })

    def test_extension_package_rejects_symlinked_assets(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory)
            (checkout / "scripts").mkdir()
            script = checkout / "scripts" / "package_extension.sh"
            shutil.copy2(ROOT / "scripts" / "package_extension.sh", script)
            shutil.copytree(ROOT / "extension", checkout / "extension")
            private_file = checkout / "private.txt"
            private_file.write_text("private fixture", encoding="utf-8")
            asset = checkout / "extension" / "sidepanel.js"
            asset.unlink()
            asset.symlink_to(private_file)
            result = subprocess.run(
                ["bash", str(script)], capture_output=True, text=True, timeout=10,
                env={**os.environ, "PROMPT_SIDECAR_DIST_DIR": str(checkout / "dist")},
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("regular file", result.stderr)
            self.assertFalse((checkout / "dist").exists())


class ManagedCheckoutUpdateTests(unittest.TestCase):
    def _git(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        command = ["git", *args]
        if cwd is not None:
            command[1:1] = ["-C", str(cwd)]
        return subprocess.run(command, capture_output=True, text=True, check=True)

    def _fixture(self, root: Path) -> tuple[Path, Path, Path]:
        source = root / "source"
        remote = root / "origin.git"
        target = root / "target"
        (source / "backend").mkdir(parents=True)
        (source / "scripts").mkdir(parents=True)
        self._git("init", "-q", "-b", "main", cwd=source)
        self._git("config", "user.email", "tests@example.invalid", cwd=source)
        self._git("config", "user.name", "Tests", cwd=source)
        (source / "tracked.txt").write_text("version-one\n", encoding="utf-8")
        (source / "backend" / "server.py").write_text(
            'APP_VERSION = "0.4.0"\n', encoding="utf-8"
        )
        for name, body in {
            "start.sh": "#!/bin/sh\necho start-stub\n",
            "stop.sh": "#!/bin/sh\nexit 0\n",
            "setup-claude-inbox.sh": "#!/bin/sh\nexit 0\n",
        }.items():
            path = source / "scripts" / name
            path.write_text(body, encoding="utf-8")
            path.chmod(0o755)
        self._git("add", ".", cwd=source)
        self._git("commit", "-qm", "initial", cwd=source)
        self._git("clone", "-q", "--bare", str(source), str(remote))
        self._git("clone", "-q", str(remote), str(target))
        self._git("config", "user.email", "tests@example.invalid", cwd=target)
        self._git("config", "user.name", "Tests", cwd=target)
        return source, remote, target

    def _run_installer(self, root: Path, source: Path) -> subprocess.CompletedProcess[str]:
        installer = root / "installer" / "scripts" / "install-local.sh"
        installer.parent.mkdir(parents=True)
        shutil.copy2(ROOT / "scripts" / "install-local.sh", installer)
        return subprocess.run(
            ["bash", str(installer)],
            capture_output=True,
            text=True,
            timeout=30,
            env={
                **os.environ,
                "PROMPT_SIDECAR_SOURCE_DIR": str(source),
                "PROMPT_SIDECAR_INSTALL_STATE": str(root / "state.json"),
                "PROMPT_SIDECAR_INSTALL_ROOT": str(root / "install-root"),
            },
        )

    def test_refuses_dirty_tracked_files_without_overwriting_them(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, _, target = self._fixture(root)
            tracked = target / "tracked.txt"
            tracked.write_text("local change\n", encoding="utf-8")
            result = self._run_installer(root, target)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("local changes", result.stderr)
            self.assertEqual(tracked.read_text(encoding="utf-8"), "local change\n")

    def test_clean_checkout_only_fast_forwards_to_origin_main(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, remote, target = self._fixture(root)
            (source / "tracked.txt").write_text("version-two\n", encoding="utf-8")
            self._git("add", "tracked.txt", cwd=source)
            self._git("commit", "-qm", "update", cwd=source)
            self._git("push", str(remote), "main", cwd=source)
            result = self._run_installer(root, target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((target / "tracked.txt").read_text(encoding="utf-8"), "version-two\n")

class ClaudeInboxSetupTests(unittest.TestCase):
    """The start-script step that removes the Accessibility requirement."""

    def _run_setup(self, settings: Path, state: Path, **env: str):
        return subprocess.run(
            [str(ROOT / "scripts" / "setup-claude-inbox.sh")],
            capture_output=True,
            text=True,
            timeout=90,
            env={
                **os.environ,
                "PROMPT_SIDECAR_CLAUDE_SETTINGS": str(settings),
                "PROMPT_SIDECAR_CLAUDE_SETUP_STATE": str(state),
                **env,
            },
        )

    def test_sets_cross_session_inbound_and_preserves_other_settings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            settings = work / "settings.json"
            settings.write_text(
                json.dumps({"crossSessionInbound": "hold", "theme": "dark"}, indent=2),
                encoding="utf-8",
            )
            state = work / "state.json"
            result = self._run_setup(settings, state)
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(payload["crossSessionInbound"], "accept")
            self.assertEqual(payload["theme"], "dark")
            self.assertTrue((work / "settings.json.bak").exists())
            recorded = json.loads(state.read_text(encoding="utf-8"))
            self.assertEqual(recorded["previous_cross_session_inbound"], "hold")
            self.assertTrue(recorded["settings_changed"])

    def test_registers_three_hooks_pointing_at_the_hook_script(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            settings = work / "settings.json"
            result = self._run_setup(settings, work / "state.json")
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(settings.read_text(encoding="utf-8"))
            hooks = payload["hooks"]
            self.assertEqual(set(hooks), {"SessionStart", "Stop", "SessionEnd"})
            for event, entries in hooks.items():
                self.assertEqual(len(entries), 1)
                command = entries[0]["hooks"][0]["command"]
                self.assertIn("register_session.py", command)
                self.assertIn(f"--event {event}", command)
                # A hook failure must never block the user's session.
                self.assertIn("|| true", command)

    def test_existing_foreign_hooks_are_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            settings = work / "settings.json"
            settings.write_text(
                json.dumps({
                    "hooks": {
                        "SessionStart": [
                            {"hooks": [{"type": "command", "command": "/usr/local/bin/theirs.sh"}]}
                        ],
                        "PreToolUse": [
                            {"matcher": "Bash", "hooks": [{"type": "command", "command": "audit.sh"}]}
                        ],
                    }
                }, indent=2),
                encoding="utf-8",
            )
            result = self._run_setup(settings, work / "state.json")
            self.assertEqual(result.returncode, 0, result.stderr)
            hooks = json.loads(settings.read_text(encoding="utf-8"))["hooks"]
            commands = [
                hook["command"]
                for entry in hooks["SessionStart"]
                for hook in entry["hooks"]
            ]
            self.assertIn("/usr/local/bin/theirs.sh", commands)
            self.assertTrue(any("register_session.py" in c for c in commands))
            self.assertIn("PreToolUse", hooks)

    def test_second_run_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            settings = work / "settings.json"
            state = work / "state.json"
            for _ in range(2):
                result = self._run_setup(settings, state)
                self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("already accept", result.stdout)
            self.assertIn("already registered", result.stdout)
            payload = json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(payload["crossSessionInbound"], "accept")
            # Re-running must not append duplicate hook entries.
            for entries in payload["hooks"].values():
                self.assertEqual(len(entries), 1)
            recorded = json.loads(state.read_text(encoding="utf-8"))
            self.assertFalse(recorded["settings_changed"])

    def test_stale_hook_entry_is_replaced_not_duplicated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            settings = work / "settings.json"
            settings.write_text(
                json.dumps({"hooks": {"SessionStart": [
                    {"hooks": [{"type": "command", "command": "python3 /old/path/register_session.py"}]}
                ]}}),
                encoding="utf-8",
            )
            result = self._run_setup(settings, work / "state.json")
            self.assertEqual(result.returncode, 0, result.stderr)
            entries = json.loads(settings.read_text(encoding="utf-8"))["hooks"]["SessionStart"]
            self.assertEqual(len(entries), 1)
            self.assertNotIn("/old/path", entries[0]["hooks"][0]["command"])

    def test_dry_run_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            settings = work / "settings.json"
            result = subprocess.run(
                [str(ROOT / "scripts" / "setup-claude-inbox.sh"), "--dry-run"],
                capture_output=True,
                text=True,
                timeout=30,
                env={
                    **os.environ,
                    "PROMPT_SIDECAR_CLAUDE_SETTINGS": str(settings),
                    "PROMPT_SIDECAR_CLAUDE_SETUP_STATE": str(work / "state.json"),
                },
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Dry run complete", result.stdout)
            self.assertFalse(settings.exists())

    def test_skip_flag_bypasses_setup(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [str(ROOT / "scripts" / "setup-claude-inbox.sh")],
                capture_output=True,
                text=True,
                timeout=30,
                env={
                    **os.environ,
                    "PROMPT_SIDECAR_SKIP_CLAUDE_SETUP": "1",
                    "PROMPT_SIDECAR_CLAUDE_SETTINGS": str(Path(directory) / "s.json"),
                },
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Skipping", result.stdout)

    def test_hook_script_exists_and_is_importable(self) -> None:
        hook = (
            ROOT / "claude-plugin" / "prompt-sidecar-inbox" / "scripts" / "register_session.py"
        )
        self.assertTrue(hook.is_file())
        completed = subprocess.run(
            [sys.executable, "-c", f"import ast,pathlib;ast.parse(pathlib.Path({str(hook)!r}).read_text())"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()
