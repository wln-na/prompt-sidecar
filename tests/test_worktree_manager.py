from __future__ import annotations

import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from worktree_manager import (
    InMemoryWorktreeEventSink,
    InMemoryWorktreeRegistry,
    WorktreeError,
    WorktreeManager,
)


class WorktreeManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "repo"
        self.managed = self.root / "managed"
        self.repo.mkdir()
        self.git("init")
        self.git("config", "user.email", "tests@example.invalid")
        self.git("config", "user.name", "Sidecar Tests")
        self.git("checkout", "-b", "main")
        (self.repo / "README.md").write_text("fixture\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-m", "initial")
        self.registry = InMemoryWorktreeRegistry()
        self.manager = WorktreeManager(
            self.registry, repo_root=self.repo, managed_root=self.managed,
        )

    def git(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["git", "-C", str(cwd or self.repo), *args],
            check=False, capture_output=True, text=True,
        )
        if result.returncode != 0:
            self.fail(result.stderr or result.stdout or f"git {' '.join(args)} failed")
        return result

    def create(self, **overrides: object) -> dict:
        request = {
            "run_id": "run-one",
            "item_key": "build-api",
            "base_ref": "HEAD",
            **overrides,
        }
        return self.manager.create(request)

    def test_create_branch_and_worktree(self) -> None:
        record = self.create()
        self.assertTrue(Path(record["path"]).is_dir())
        self.assertTrue(Path(record["path"]).joinpath("README.md").is_file())
        self.assertEqual(record["state"], "ready")
        self.assertTrue(record["branch"].startswith("codex/orchestrator/run-one/"))
        self.assertEqual(record["base_commit"], self.git("rev-parse", "HEAD").stdout.strip())

    def test_rejects_branch_or_path_collision_before_creating(self) -> None:
        first = self.create()
        with self.assertRaises(WorktreeError):
            self.create()
        self.assertTrue(Path(first["path"]).is_dir())

    def test_rejects_unsafe_run_id_and_base_ref(self) -> None:
        with self.assertRaises(WorktreeError):
            self.create(run_id="../../escape")
        with self.assertRaises(WorktreeError):
            self.create(base_ref="--not-a-ref")
        with self.assertRaises(WorktreeError):
            self.create(base_ref="HEAD --help")
        self.assertEqual(self.registry._records, {})

    def test_lease_is_exclusive_for_writers_but_shared_for_readers(self) -> None:
        record = self.create()
        leased = self.manager.lease(record["id"], "item-a", "write")
        self.assertEqual(leased["state"], "leased")
        self.assertEqual(leased["lease_count"], 1)
        with self.assertRaises(WorktreeError):
            self.manager.lease(record["id"], "item-b", "write")
        with self.assertRaises(WorktreeError):
            self.manager.lease(record["id"], "item-b", "read")
        released = self.manager.release(record["id"], "item-a")
        self.assertEqual(released["state"], "ready")
        self.assertEqual(released["lease_count"], 0)
        first_read = self.manager.lease(record["id"], "item-a", "read")
        second_read = self.manager.lease(record["id"], "item-b", "read")
        self.assertEqual(first_read["lease_count"], 1)
        self.assertEqual(second_read["lease_count"], 2)

    def test_cleanup_refuses_dirty_or_leased_worktree(self) -> None:
        record = self.create()
        self.manager.lease(record["id"], "item-a", "write")
        with self.assertRaises(WorktreeError):
            self.manager.cleanup(record["id"])
        self.manager.release(record["id"], "item-a")
        Path(record["path"], "README.md").write_text("dirty\n", encoding="utf-8")
        with self.assertRaises(WorktreeError):
            self.manager.cleanup(record["id"])
        self.assertTrue(Path(record["path"]).exists())

    def test_dirty_backup_then_cleanup(self) -> None:
        record = self.create()
        Path(record["path"], "README.md").write_text("dirty\n", encoding="utf-8")
        backup = self.manager.cleanup(record["id"], backup_dirty=True)
        self.assertFalse(Path(record["path"]).exists())
        self.assertEqual(backup["state"], "deleted")
        patch_path = Path(backup["dirty_patch"])
        self.assertTrue(patch_path.is_file())
        self.assertIn("README.md", patch_path.read_text(encoding="utf-8"))

    def test_untracked_file_is_archived_before_cleanup(self) -> None:
        record = self.create()
        Path(record["path"], "new-file.txt").write_text("untracked\n", encoding="utf-8")
        backup = self.manager.cleanup(record["id"], backup_dirty=True)
        archive_path = Path(backup["untracked_archive"])
        self.assertTrue(archive_path.is_file())
        with tarfile.open(archive_path, "r:gz") as archive:
            member = archive.getmember("new-file.txt")
            extracted = archive.extractfile(member)
            self.assertIsNotNone(extracted)
            self.assertEqual(extracted.read(), b"untracked\n")

    def test_cleanup_failure_keeps_pending_state(self) -> None:
        record = self.create()
        original = self.manager.runner

        def failing_runner(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
            if args[:2] == ["worktree", "remove"]:
                return subprocess.CompletedProcess(args, 1, "", "remove blocked")
            return original(args, cwd)

        self.manager.runner = failing_runner
        with self.assertRaises(WorktreeError):
            self.manager.cleanup(record["id"])
        self.assertEqual(self.manager.get(record["id"])["state"], "cleanup_pending")
        self.assertTrue(Path(record["path"]).exists())

    def test_copy_link_bootstrap_are_allowlisted_and_audited(self) -> None:
        (self.repo / "config").mkdir()
        (self.repo / "config" / "sample.json").write_text("{}\n", encoding="utf-8")
        shared = self.managed / "_shared" / "cache"
        shared.mkdir(parents=True)
        (shared / "cached.txt").write_text("shared\n", encoding="utf-8")
        command = ["python3", "-c", "from pathlib import Path; Path('bootstrapped').write_text('ok')"]
        events = InMemoryWorktreeEventSink()
        manager = WorktreeManager(
            self.registry,
            repo_root=self.repo,
            managed_root=self.managed,
            event_sink=events,
            bootstrap_allowlist={tuple(command)},
        )
        record = manager.create({
            "run_id": "run-one",
            "item_key": "initialized",
            "copy_paths": ["config/sample.json"],
            "link_paths": [{"source": "_shared/cache", "target": "cache"}],
            "bootstrap_commands": [command],
        })
        path = Path(record["path"])
        self.assertEqual((path / "config" / "sample.json").read_text(), "{}\n")
        self.assertTrue((path / "cache").is_symlink())
        self.assertEqual((path / "bootstrapped").read_text(), "ok")
        actions = [event["action"] for event in events.list()]
        self.assertIn("creating", actions)
        self.assertIn("ready", actions)

    def test_sensitive_or_escaping_copy_path_cleans_partial_worktree(self) -> None:
        (self.repo / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
        for index, paths in enumerate([[".env"], ["../outside"], ["/tmp/absolute"]]):
            with self.subTest(paths=paths), self.assertRaises(WorktreeError):
                self.create(item_key=f"copy-check-{index}", copy_paths=paths)
            self.assertFalse((self.managed / "run-one" / f"copy-check-{index}").exists())

    def test_state_transitions_emit_audit_events(self) -> None:
        events = InMemoryWorktreeEventSink()
        manager = WorktreeManager(
            self.registry,
            repo_root=self.repo,
            managed_root=self.managed,
            event_sink=events,
        )
        record = manager.create({"run_id": "run-audit", "item_key": "audit"})
        manager.lease(record["id"], "item-a", "write")
        manager.mark(record["id"], "in_use")
        manager.release(record["id"], "item-a")
        manager.cleanup(record["id"])
        actions = [event["action"] for event in events.list()]
        self.assertEqual(
            actions,
            ["creating", "ready", "leased", "in_use", "released", "cleanup_pending", "deleted"],
        )

    def test_external_owner_cannot_be_removed(self) -> None:
        record = self.create()
        record["owner"] = "codex"
        self.registry.save(record)
        with self.assertRaises(WorktreeError):
            self.manager.cleanup(record["id"])


if __name__ == "__main__":
    unittest.main()
