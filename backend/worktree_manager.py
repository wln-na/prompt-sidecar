"""Safe creation, leasing and cleanup of Sidecar-owned Git worktrees."""

from __future__ import annotations

import copy
import os
import re
import shutil
import subprocess
import tarfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Callable, Protocol


class WorktreeError(RuntimeError):
    """A worktree could not be created, leased or safely removed."""


class WorktreeRegistry(Protocol):
    def save(self, record: dict) -> dict: ...

    def get(self, worktree_id: str) -> dict | None: ...

    def lease(self, worktree_id: str, item_id: str, mode: str) -> dict: ...

    def release(self, worktree_id: str, item_id: str) -> dict: ...


class WorktreeEventSink(Protocol):
    def record(self, event: dict) -> None: ...


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _token(value: object, *, field: str, limit: int = 80) -> str:
    text = str(value or "").strip()
    if not text or len(text) > limit or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", text):
        raise WorktreeError(f"{field} must be a safe ASCII token")
    return text


def _truncate(value: str, limit: int = 4096) -> str:
    return value[-limit:] if len(value) > limit else value


class InMemoryWorktreeEventSink:
    """Collect audit events for tests and early local integration."""

    def __init__(self) -> None:
        self._events: list[dict] = []
        self._lock = RLock()

    def record(self, event: dict) -> None:
        with self._lock:
            self._events.append(copy.deepcopy(event))

    def list(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._events)


class InMemoryWorktreeRegistry:
    """Small registry used by unit tests and early integration harnesses."""

    def __init__(self) -> None:
        self._records: dict[str, dict] = {}
        self._lock = RLock()

    def save(self, record: dict) -> dict:
        worktree_id = str(record.get("id") or "")
        if not worktree_id:
            raise WorktreeError("worktree id is required")
        with self._lock:
            saved = copy.deepcopy(record)
            saved["lease_count"] = len(saved.get("leases", []))
            saved["updated_at"] = _now()
            self._records[worktree_id] = saved
            return copy.deepcopy(saved)

    def get(self, worktree_id: str) -> dict | None:
        with self._lock:
            record = self._records.get(worktree_id)
            return copy.deepcopy(record) if record is not None else None

    def lease(self, worktree_id: str, item_id: str, mode: str) -> dict:
        if mode not in {"read", "write"}:
            raise WorktreeError("lease mode must be read or write")
        with self._lock:
            record = self._records.get(worktree_id)
            if record is None:
                raise WorktreeError("worktree is not registered")
            if record.get("state") in {"deleted", "cleanup_pending", "failed"}:
                raise WorktreeError("worktree is not available for leasing")
            leases = list(record.get("leases", []))
            existing = next((lease for lease in leases if lease.get("item_id") == item_id), None)
            if existing:
                if existing.get("mode") != mode:
                    raise WorktreeError("item already has a different lease mode")
                return copy.deepcopy(record)
            if mode == "write" and leases:
                raise WorktreeError("worktree already has an active lease")
            if mode == "read" and any(lease.get("mode") == "write" for lease in leases):
                raise WorktreeError("worktree is write-leased")
            leases.append({"item_id": item_id, "mode": mode, "leased_at": _now()})
            record["leases"] = leases
            record["lease_count"] = len(leases)
            record["state"] = "leased"
            return self.save(record)

    def release(self, worktree_id: str, item_id: str) -> dict:
        with self._lock:
            record = self._records.get(worktree_id)
            if record is None:
                raise WorktreeError("worktree is not registered")
            leases = list(record.get("leases", []))
            remaining = [lease for lease in leases if lease.get("item_id") != item_id]
            if len(remaining) == len(leases):
                raise WorktreeError("lease does not exist")
            record["leases"] = remaining
            record["lease_count"] = len(remaining)
            if not remaining and record.get("state") in {"leased", "in_use"}:
                record["state"] = "ready"
            return self.save(record)


_SENSITIVE_NAMES = {
    ".env",
    ".netrc",
    "credentials",
    "credentials.json",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    "id_rsa",
    "secrets",
    "secrets.json",
    "token",
    "token.json",
}
_SENSITIVE_DIRS = {
    ".aws",
    ".cache",
    ".gnupg",
    ".ssh",
    ".venv",
    "__pycache__",
    "node_modules",
    "venv",
}
_SENSITIVE_SUFFIXES = {".key", ".p12", ".pem", ".pfx", ".token"}


def _relative_path(value: object, *, field: str) -> Path:
    text = str(value or "").strip()
    path = Path(text)
    if (not text or "\\" in text or path.is_absolute()
            or any(part in {"", ".", ".."} for part in path.parts)):
        raise WorktreeError(f"{field} must be a relative path without '..'")
    return path


def _is_sensitive(path: Path) -> bool:
    for part in path.parts:
        lowered = part.casefold()
        if lowered in _SENSITIVE_DIRS or lowered in _SENSITIVE_NAMES:
            return True
        if lowered.startswith(".env.") or lowered.endswith(tuple(_SENSITIVE_SUFFIXES)):
            return True
    return False


def _inside(root: Path, candidate: Path) -> bool:
    return candidate == root or root in candidate.parents


def _default_runner(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _default_bootstrap_runner(
    args: list[str], cwd: Path,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
        shell=False,
    )


class WorktreeManager:
    """Own and safely clean worktrees created by this Sidecar instance.

    External Codex-created worktrees are deliberately outside this manager. Only
    records whose owner is ``sidecar`` may be removed through ``cleanup``.
    """

    _ALLOWED_TRANSITIONS = {
        "creating": {"ready", "failed", "cleanup_pending"},
        "ready": {"leased", "cleanup_pending", "failed"},
        "leased": {"in_use", "ready", "dirty", "merge_pending", "cleanup_pending", "failed"},
        "in_use": {"ready", "dirty", "merge_pending", "cleanup_pending", "failed"},
        "dirty": {"merge_pending", "cleanup_pending", "ready"},
        "merge_pending": {"merged", "cleanup_pending"},
        "merged": {"cleanup_pending"},
        "failed": {"cleanup_pending"},
        "cleanup_pending": {"deleted"},
        "deleted": set(),
    }

    def __init__(
        self,
        registry: WorktreeRegistry,
        *,
        repo_root: str | Path,
        managed_root: str | Path,
        runner: Callable[[list[str], Path], subprocess.CompletedProcess[str]] | None = None,
        bootstrap_runner: (
            Callable[[list[str], Path], subprocess.CompletedProcess[str]] | None
        ) = None,
        bootstrap_allowlist: set[tuple[str, ...]] | None = None,
        event_sink: WorktreeEventSink | None = None,
    ) -> None:
        self.registry = registry
        self.repo_root = Path(repo_root).resolve(strict=True)
        managed_path = Path(managed_root)
        if not managed_path.is_absolute():
            raise WorktreeError("managed_root must be absolute")
        if managed_path.exists() and managed_path.is_symlink():
            raise WorktreeError("managed_root must not be a symlink")
        managed_path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.managed_root = managed_path.resolve(strict=True)
        if not self.managed_root.is_dir():
            raise WorktreeError("managed_root must be a real directory")
        self.runner = runner or _default_runner
        self.bootstrap_runner = bootstrap_runner or _default_bootstrap_runner
        self.bootstrap_allowlist = set(bootstrap_allowlist or set())
        self.event_sink = event_sink

    def _emit(self, action: str, *, worktree_id: str = "", **payload: object) -> None:
        if self.event_sink is None:
            return
        self.event_sink.record({
            "action": action,
            "worktree_id": worktree_id,
            "at": _now(),
            **payload,
        })

    def _git(self, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
        result = self.runner(list(args), cwd)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            raise WorktreeError(detail or f"git {' '.join(args)} failed")
        return result

    def _safe_worktree_path(self, path: Path) -> Path:
        resolved = path.resolve(strict=False)
        if resolved == self.managed_root or self.managed_root not in resolved.parents:
            raise WorktreeError("worktree path escapes managed_root")
        return resolved

    def _safe_repo_source(self, relative: Path) -> Path:
        source = (self.repo_root / relative).resolve(strict=True)
        if not _inside(self.repo_root, source) or source == self.repo_root:
            raise WorktreeError("copy source escapes repo_root")
        current = self.repo_root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise WorktreeError("copy source must not contain symlinks")
        if source.is_dir():
            for directory, dirnames, filenames in os.walk(source, followlinks=False):
                base = Path(directory)
                for name in [*dirnames, *filenames]:
                    if (base / name).is_symlink():
                        raise WorktreeError("copy source must not contain symlinks")
        return source

    def _copy_paths(self, worktree: Path, values: object) -> None:
        if values is None:
            return
        if not isinstance(values, list):
            raise WorktreeError("copy_paths must be a list")
        for raw in values:
            relative = _relative_path(raw, field="copy_paths")
            if _is_sensitive(relative):
                raise WorktreeError("copy_paths contains a sensitive path")
            source = self._safe_repo_source(relative)
            target = worktree / relative
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                raise WorktreeError("copy target already exists")
            if source.is_dir():
                shutil.copytree(source, target, symlinks=False)
            else:
                shutil.copy2(source, target)

    def _link_paths(self, worktree: Path, values: object) -> None:
        if values is None:
            return
        if not isinstance(values, list):
            raise WorktreeError("link_paths must be a list")
        for raw in values:
            if not isinstance(raw, dict):
                raise WorktreeError("link_paths entries must be objects")
            source_relative = _relative_path(raw.get("source"), field="link source")
            target_relative = _relative_path(raw.get("target"), field="link target")
            if _is_sensitive(Path("_shared") / source_relative) or _is_sensitive(target_relative):
                raise WorktreeError("link_paths contains a sensitive path")
            source = (self.managed_root / source_relative).resolve(strict=True)
            if not _inside(self.managed_root, source) or source == self.managed_root:
                raise WorktreeError("link source escapes managed_root")
            target = worktree / target_relative
            if target.exists() or target.is_symlink():
                raise WorktreeError("link target already exists")
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            target.symlink_to(source, target_is_directory=source.is_dir())

    def _bootstrap(self, worktree: Path, values: object) -> list[dict]:
        if values is None:
            return []
        if not isinstance(values, list):
            raise WorktreeError("bootstrap_commands must be a list")
        results: list[dict] = []
        for raw in values:
            if not isinstance(raw, list) or not raw or any(
                not isinstance(item, str) or not item or "\x00" in item for item in raw
            ):
                raise WorktreeError("bootstrap command must be an argv list")
            command = tuple(raw)
            if command not in self.bootstrap_allowlist:
                raise WorktreeError("bootstrap command is not allowlisted")
            result = self.bootstrap_runner(list(command), worktree)
            results.append({
                "argv": list(command),
                "returncode": result.returncode,
                "stdout": _truncate(result.stdout or ""),
                "stderr": _truncate(result.stderr or ""),
            })
            if result.returncode != 0:
                raise WorktreeError("bootstrap command failed")
        return results

    def get(self, worktree_id: str) -> dict:
        record = self.registry.get(worktree_id)
        if record is None:
            raise WorktreeError("worktree is not registered")
        return record

    def create(self, request: dict) -> dict:
        run_id = _token(request.get("run_id"), field="run_id")
        item_key = _token(request.get("item_key"), field="item_key")
        branch = str(request.get("branch") or f"codex/orchestrator/{run_id}/{item_key}")
        if branch.startswith("-"):
            raise WorktreeError("branch must not start with '-'")
        self._git(self.repo_root, "check-ref-format", "--branch", branch)

        base_ref = str(request.get("base_ref") or "HEAD").strip()
        if (not base_ref or base_ref.startswith("-") or re.search(r"[\s:\\]", base_ref)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/@{}~^/-]*", base_ref)):
            raise WorktreeError("base_ref is invalid")
        base_commit = self._git(
            self.repo_root,
            "rev-parse",
            "--verify",
            "--end-of-options",
            f"{base_ref}^{{commit}}",
        ).stdout.strip()

        branch_ref = f"refs/heads/{branch}"
        existing_branch = self.runner(
            ["show-ref", "--verify", "--quiet", branch_ref], self.repo_root,
        )
        if existing_branch.returncode == 0:
            raise WorktreeError("branch already exists")
        if existing_branch.returncode != 1:
            raise WorktreeError("could not inspect branch ref")
        worktree_path = self._safe_worktree_path(self.managed_root / run_id / item_key)
        if worktree_path.exists() or worktree_path.is_symlink():
            raise WorktreeError("worktree path already exists")

        copy_paths = request.get("copy_paths") or []
        link_paths = request.get("link_paths") or []
        bootstrap_commands = request.get("bootstrap_commands") or []
        # Validate all user-provided paths and commands before creating a branch or directory.
        for raw in copy_paths if isinstance(copy_paths, list) else []:
            relative = _relative_path(raw, field="copy_paths")
            if _is_sensitive(relative):
                raise WorktreeError("copy_paths contains a sensitive path")
            self._safe_repo_source(relative)
        if not isinstance(copy_paths, list):
            raise WorktreeError("copy_paths must be a list")
        if not isinstance(link_paths, list):
            raise WorktreeError("link_paths must be a list")
        for raw in link_paths:
            if not isinstance(raw, dict):
                raise WorktreeError("link_paths entries must be objects")
            _relative_path(raw.get("source"), field="link source")
            _relative_path(raw.get("target"), field="link target")
        if not isinstance(bootstrap_commands, list):
            raise WorktreeError("bootstrap_commands must be a list")
        for raw in bootstrap_commands:
            if not isinstance(raw, list) or not raw or tuple(raw) not in self.bootstrap_allowlist:
                raise WorktreeError("bootstrap command is not allowlisted")

        worktree_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        record = {
            "id": "wt-" + uuid.uuid4().hex,
            "run_id": run_id,
            "item_id": str(request.get("item_id") or ""),
            "item_key": item_key,
            "repo_root": str(self.repo_root),
            "managed_root": str(self.managed_root),
            "path": str(worktree_path),
            "branch": branch,
            "base_ref": base_ref,
            "base_commit": base_commit,
            "state": "creating",
            "owner": "sidecar",
            "leases": [],
            "lease_count": 0,
            "copy_paths": copy_paths,
            "link_paths": link_paths,
            "bootstrap_results": [],
            "created_at": _now(),
            "updated_at": _now(),
        }
        record = self.registry.save(record)
        self._emit("creating", worktree_id=record["id"], state="creating")

        try:
            self._git(
                self.repo_root, "worktree", "add", "-b", branch,
                str(worktree_path), base_commit,
            )
            self._copy_paths(worktree_path, copy_paths)
            self._link_paths(worktree_path, link_paths)
            record["bootstrap_results"] = self._bootstrap(worktree_path, bootstrap_commands)
            return self.mark(record["id"], "ready", lease_count=0, leases=[])
        except Exception as exc:
            try:
                failed = self.mark(
                    record["id"], "failed", last_error=_truncate(str(exc)),
                    bootstrap_results=record.get("bootstrap_results", []),
                )
                self._emit("failed", worktree_id=record["id"], state=failed["state"],
                           reason=str(exc))
                if worktree_path.exists():
                    self.cleanup(record["id"], backup_dirty=True)
            except Exception:
                # Preserve the original creation error; the failed/pending record is recoverable.
                pass
            raise

    def lease(self, worktree_id: str, item_id: str, mode: str) -> dict:
        item = _token(item_id, field="item_id")
        record = self.registry.lease(worktree_id, item, mode)
        self._emit("leased", worktree_id=worktree_id, state=record.get("state", ""),
                   item_id=item, mode=mode)
        return record

    def release(self, worktree_id: str, item_id: str) -> dict:
        item = _token(item_id, field="item_id")
        record = self.registry.release(worktree_id, item)
        self._emit("released", worktree_id=worktree_id, state=record.get("state", ""),
                   item_id=item)
        return record

    def mark(self, worktree_id: str, state: str, **fields: object) -> dict:
        record = self.get(worktree_id)
        previous = str(record.get("state") or "")
        if state not in self._ALLOWED_TRANSITIONS.get(previous, set()):
            raise WorktreeError(f"invalid worktree transition: {previous} -> {state}")
        record.update(fields)
        record["state"] = state
        saved = self.registry.save(record)
        self._emit(state, worktree_id=worktree_id, previous=previous, state=state)
        return saved

    def _backup_dirty(self, worktree_id: str, path: Path) -> tuple[str, str]:
        backup_dir = self.managed_root / "_dirty"
        backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        patch = self.runner(["diff", "--binary", "--no-ext-diff", "HEAD"], path)
        if patch.returncode != 0:
            raise WorktreeError("could not create dirty worktree patch")
        patch_path = backup_dir / f"{worktree_id}.patch"
        patch_path.write_text(patch.stdout, encoding="utf-8")
        patch_path.chmod(0o600)

        untracked = self.runner(["ls-files", "--others", "--exclude-standard", "-z"], path)
        if untracked.returncode != 0:
            raise WorktreeError("could not list untracked worktree files")
        names = [name for name in untracked.stdout.split("\0") if name]
        archive_path = backup_dir / f"{worktree_id}-untracked.tar.gz"
        if names:
            with tarfile.open(archive_path, "w:gz") as archive:
                for name in names:
                    source = path / name
                    archive.add(source, arcname=name, recursive=True)
            archive_path.chmod(0o600)
        return str(patch_path), str(archive_path) if names else ""

    def cleanup(self, worktree_id: str, *, backup_dirty: bool = False) -> dict:
        record = self.get(worktree_id)
        if record.get("owner") != "sidecar":
            raise WorktreeError("only Sidecar-owned worktrees can be cleaned")
        if record.get("leases") or int(record.get("lease_count") or 0):
            raise WorktreeError("worktree still has active leases")
        if record.get("state") == "in_use":
            raise WorktreeError("worktree is still in use")
        if record.get("state") != "cleanup_pending":
            record = self.mark(worktree_id, "cleanup_pending")
        path = self._safe_worktree_path(Path(record["path"]))
        dirty_patch = str(record.get("dirty_patch") or "")
        untracked_archive = str(record.get("untracked_archive") or "")
        if path.exists():
            status = self.runner(["status", "--porcelain"], path)
            if status.returncode != 0:
                raise WorktreeError("could not inspect worktree status")
            dirty = bool(status.stdout.strip())
            if dirty and not backup_dirty:
                raise WorktreeError("worktree has uncommitted changes")
            if dirty:
                dirty_patch, untracked_archive = self._backup_dirty(worktree_id, path)
                record["dirty_patch"] = dirty_patch
                record["untracked_archive"] = untracked_archive
                record = self.registry.save(record)
                self._emit(
                    "dirty_backed_up",
                    worktree_id=worktree_id,
                    dirty_patch=dirty_patch,
                    untracked_archive=untracked_archive,
                )
                self._git(self.repo_root, "worktree", "remove", "--force", str(path))
            else:
                self._git(self.repo_root, "worktree", "remove", str(path))
        self._git(self.repo_root, "worktree", "prune")
        record["state"] = "deleted"
        record["branch_retained"] = True
        record["dirty_patch"] = dirty_patch
        record["untracked_archive"] = untracked_archive
        record["deleted_at"] = _now()
        deleted = self.registry.save(record)
        self._emit("deleted", worktree_id=worktree_id, state="deleted")
        return deleted
