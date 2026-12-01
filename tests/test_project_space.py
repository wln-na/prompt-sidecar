"""Project discovery and provenance with isolated project and Agent fixtures."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from project_space import model_evidence, resolve_project_space


class ProjectSpaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.root / "checkout"
        self.home = self.root / "agent-home"
        self.write(self.project / ".git", "gitdir: elsewhere")
        self.write(self.project / "AGENTS.md", "Run `pytest` after changes.")
        self.write(self.project / "CLAUDE.md", "Run `npm test` after changes.")

    def write(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def resolve(self, adapter: str, **options: object) -> dict:
        return resolve_project_space(
            {"adapter": adapter, "home": self.home, "local": True},
            {"cwd": str(self.project), "session_id": "session-one"},
            options,
        )

    def test_same_checkout_uses_each_targets_native_rules(self) -> None:
        for adapter, path in [("codex", "AGENTS.md"), ("claude", "CLAUDE.md")]:
            with self.subTest(adapter=adapter):
                result = self.resolve(adapter)
                self.assertEqual(result["project"]["root"], str(self.project))
                self.assertEqual([item["path"] for item in result["sources"]], [path])
                self.assertEqual(result["sources"][0]["status"], "discovered")

    def test_native_configuration_and_conditional_rules(self) -> None:
        self.write(self.home / "config.toml", 'project_doc_fallback_filenames = ["TEAM.md"]')
        self.write(self.project / "backend" / "TEAM.md", "Run backend checks.")
        self.project = self.project / "backend"
        self.assertEqual(
            [item["path"] for item in self.resolve("codex")["sources"]],
            ["AGENTS.md", "backend/TEAM.md"],
        )
        self.project = self.project.parent
        self.write(self.project / ".claude/rules/api.md", '---\npaths:\n  - "src/**/*.py"\n---\nRun `pytest src`.')
        self.write(self.project / ".claude/rules/skip.md", "This rule is excluded.")
        self.write(self.project / ".claude/settings.local.json", json.dumps({
            "claudeMdExcludes": ["**/skip.md"],
        }))
        for files, status in [([], "pending"), (["src/main.py"], "discovered"),
                              (["src/main.js"], "unmatched")]:
            result = self.resolve("claude", target_files=files)
            actual = {item["path"]: item["status"] for item in result["sources"]}
            self.assertEqual(actual, {"CLAUDE.md": "discovered", ".claude/rules/api.md": status})

    def test_manual_project_does_not_replace_target_worktree(self) -> None:
        first = self.project
        self.project = self.root / "other-worktree"
        self.write(self.project / ".git", "gitdir: elsewhere")
        self.write(self.project / "AGENTS.md", "Run other-worktree tests.")
        self.write(first / "docs/spec.md", "Reviewed acceptance criteria.")
        result = self.resolve("codex", root=str(first), references=["docs/spec.md"])
        self.assertEqual(result["project"]["root"], str(first))
        self.assertEqual(result["sources"][0]["origin"], str(self.project / "AGENTS.md"))
        self.assertEqual(result["sources"][1]["kind"], "reference")
        self.assertNotIn("pytest", str(result["sources"]))

    def test_remote_and_unbound_targets_use_only_explicit_sources(self) -> None:
        for runtime in [{"adapter": "cursor", "local": False}, {}]:
            result = resolve_project_space(
                runtime, {"cwd": str(self.project)},
                {"root": str(self.project), "references": ["CLAUDE.md"]},
            )
            self.assertEqual([item["kind"] for item in result["sources"]], ["reference"])
            self.assertTrue(result["issues"])

    def test_missing_and_outside_sources_are_reported_without_reading(self) -> None:
        self.write(self.root / "outside.md", "outside fixture")
        (self.project / "linked.md").symlink_to(self.root / "outside.md")
        result = self.resolve("codex", references=["missing.md", "linked.md", "../outside.md"])
        self.assertEqual(len(result["issues"]), 3)
        self.assertEqual([item["path"] for item in result["sources"]], ["AGENTS.md"])

    def test_loaded_evidence_needs_matching_revision_and_task_scope(self) -> None:
        nested = self.project / "src" / "CLAUDE.md"
        scoped = self.project / ".claude/rules/api.md"
        self.write(nested, "Validate the API schema.")
        self.write(scoped, '---\npaths: ["src/**/*.py"]\n---\nRun API checks.')
        loaded = {str(path): hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in (nested, scoped, self.project / "CLAUDE.md")}
        runtime = {"adapter": "claude", "local": True, "loaded_rules": loaded}
        packet = {"cwd": str(self.project), "session_id": "session-one"}
        for files, expected in [([], "pending"), (["src/main.js"], "unmatched"),
                                (["src/main.py"], "loaded")]:
            result = resolve_project_space(runtime, packet, {"target_files": files})
            statuses = {item["path"]: item["status"] for item in result["sources"]}
            self.assertEqual(statuses["CLAUDE.md"], "loaded")
            self.assertEqual(statuses[".claude/rules/api.md"], expected)
            self.assertEqual("Run API checks." in model_evidence(result), expected == "loaded")
            if files:
                self.assertEqual(statuses["src/CLAUDE.md"], "loaded")
        self.write(nested, "New schema instructions.")
        result = resolve_project_space(runtime, packet, {"target_files": ["src/main.py"]})
        self.assertEqual(result["sources"][-1]["status"], "pending")
        self.assertNotIn("New schema instructions.", model_evidence(result))

    def test_claude_reads_plugin_setting_only_for_supported_session_version(self) -> None:
        config = {"pluginConfigs": {"cc-plugin-agents-md@builtin": {
            "options": {"instructionFiles": "claude-md-and-agents-md"},
        }}}
        self.write(self.project / ".claude/settings.local.json", json.dumps(config))
        packet = {"cwd": str(self.project), "session_id": "session-one"}
        runtime = {"adapter": "claude", "local": True, "home": self.home, "version": "2.1.285"}
        paths = lambda result: [item["path"] for item in result["sources"]]
        self.assertEqual(paths(resolve_project_space(runtime, packet, {})), ["CLAUDE.md"])
        self.write(self.home / "settings.json", json.dumps(config))
        self.assertEqual(paths(resolve_project_space(runtime, packet, {})), ["CLAUDE.md", "AGENTS.md"])
        runtime["version"] = "2.1.83"
        self.assertEqual(paths(resolve_project_space(runtime, packet, {})), ["CLAUDE.md"])
        runtime["version"] = ""
        result = resolve_project_space(runtime, packet, {})
        self.assertEqual(result["sources"][-1]["status"], "pending")

    def test_codex_config_trust_and_override_order(self) -> None:
        self.write(self.project / "AGENTS.override.md", "Root override.")
        self.write(self.project / ".codex/config.toml", 'project_doc_fallback_filenames = ["TEAM.md"]')
        self.write(self.project / "src/TEAM.md", "Local fallback.")
        root = self.project
        self.project = root / "src"
        paths = lambda result: [item["path"] for item in result["sources"]]
        self.assertEqual(paths(self.resolve("codex")), ["AGENTS.override.md"])
        self.write(self.home / "config.toml", f'[projects."{root}"]\ntrust_level = "trusted"')
        self.assertEqual(paths(self.resolve("codex")), ["AGENTS.override.md", "src/TEAM.md"])

    def test_claude_settings_follow_session_cwd_and_linked_checkout(self) -> None:
        cwd = self.project / "src"
        main = self.root / "main-checkout"
        admin = main / ".git/worktrees/checkout"
        self.write(self.project / ".git", f"gitdir: {admin}\n")
        self.write(admin / "gitdir", f"{self.project / '.git'}\n")
        self.write(admin / "commondir", "../..\n")
        rules = self.project / ".claude/rules"
        for name in ("shared", "current", "root-only", "base"):
            self.write(rules / f"{name}.md", f"{name} rules.")
        self.write(main / ".claude/settings.local.json", '{"claudeMdExcludes":["**/shared.md"]}')
        self.write(main / "CLAUDE.md", "Inapplicable instructions from the main checkout.")
        self.write(cwd / ".claude/settings.json", '{"claudeMdExcludes":["**/current.md"]}')
        self.write(self.project / ".claude/settings.json", '{"claudeMdExcludes":["**/root-only.md"]}')
        runtime = {"adapter": "claude", "local": True, "home": self.home, "version": "2.1.285"}
        packet = {"cwd": str(cwd), "session_id": "session-one"}
        recent = resolve_project_space(runtime, packet, {})
        self.assertEqual([item["path"] for item in recent["sources"]],
                         ["CLAUDE.md", ".claude/rules/base.md", ".claude/rules/root-only.md"])
        self.assertNotIn("Inapplicable instructions", model_evidence(recent))
        older = resolve_project_space({**runtime, "version": "2.1.83"}, packet, {})
        self.assertIn(".claude/rules/shared.md", [item["path"] for item in older["sources"]])

    def test_claude_matches_basename_and_anchored_paths_and_reads_inline_imports(self) -> None:
        self.write(self.project / "CLAUDE.md", "Follow @docs/Team\\ Guide.md\n"
                   "Skip `@docs/skip.md`.\n```md\n@docs/skip.md\n```\n")
        self.write(self.project / "docs/Team Guide.md", "Use the smoke test.")
        self.write(self.project / "docs/skip.md", "Inapplicable example.")
        self.write(self.project / ".claude/rules/nested.md", '---\npaths: ["*.py"]\n---\nNested.')
        self.write(self.project / ".claude/rules/root.md", '---\npaths: ["/*.py"]\n---\nRoot.')
        result = self.resolve("claude", target_files=["src/main.py"])
        statuses = {item["path"]: item["status"] for item in result["sources"]}
        self.assertEqual(statuses, {"CLAUDE.md": "discovered", "docs/Team Guide.md": "discovered",
                                    ".claude/rules/nested.md": "discovered",
                                    ".claude/rules/root.md": "unmatched"})
