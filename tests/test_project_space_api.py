"""Exercise project evidence through the real HTTP handler with isolated Bridges."""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import server


class ProjectApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.PromptSidecarHandler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(2)

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        (self.checkout / ".git").touch()
        self.rule = self.checkout / "AGENTS.md"
        self.rule.write_text("Run `pytest -q` after changes.")
        (self.checkout / "CLAUDE.md").write_text("Run `npm test` after changes.")
        self.packet = {"session_id": "session-one", "source": "codex", "cwd": str(self.checkout),
                       "session_title": "Fixture task", "context": "fresh bound history"}
        self.bridge = server.CodexBridge({"home": str(self.root / "codex")})
        self.enterContext(patch.object(server, "CODEX_BIN", "/usr/bin/true"))
        self.enterContext(patch.object(server, "resolve_bridge", return_value=self.bridge))
        self.enterContext(patch.object(self.bridge, "build_context_packet", side_effect=lambda _: self.packet))
        self.send = self.enterContext(patch.object(self.bridge, "send", return_value={"accepted": True}))
        self.body = {"source": "codex", "session_id": "session-one", "project_space": {},
                     "draft": "fix the test", "context": "stale browser context"}
        self.use = {"id": "P1", "quote": "Run `pytest -q` after changes.",
                    "requirement": "Run `pytest -q` to verify the fix."}
        self.enterContext(patch.object(server, "TURN_CONTINUATION", server.TurnContinuation()))

    def enable_turn_continuation(self) -> None:
        anchor = {"turn_id": "turn-one", "user_request": "Fix the test",
                  "final_result": "The fix still needs verification.", "evidence": []}
        snapshot = {"status": "ready", "revision": "rev-one", "anchor": anchor,
                    "history": [], "turns": [{"turn_id": "turn-one", "user_requests": []}]}
        self.enterContext(patch.object(self.bridge, "read_turns", return_value=snapshot))

    def post(self, path: str, body: dict, headers: dict | None = None) -> tuple[int, dict]:
        connection = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        try:
            connection.request("POST", path, json.dumps(body), headers or {})
            response = connection.getresponse()
            return response.status, json.load(response)
        finally:
            connection.close()

    def test_polish_renders_the_same_evidence_as_the_preview(self) -> None:
        with patch.object(server, "call_model", return_value=json.dumps({
            "polished": "Fix the failing test.", "project_uses": [self.use],
        })) as model:
            status, result = self.post("/api/polish", self.body)
        self.assertEqual(status, 200)
        self.assertIn("fresh bound history", model.call_args.args[0])
        self.assertNotIn("stale browser context", model.call_args.args[0])
        self.assertNotIn("npm test", model.call_args.args[0])
        preview = result["project_space"]
        self.assertEqual(preview["uses"], [self.use])
        source = preview["sources"][0]
        self.assertEqual(source["origin"], str(self.rule))
        for text in (source["origin"], self.use["quote"], self.use["requirement"], "项目约束与验收"):
            self.assertIn(text, result["polished"])
        self.send.assert_not_called()

    def test_unbound_manual_reference_and_unreadable_rules_do_not_block(self) -> None:
        (self.checkout / "acceptance.md").write_text("Acceptance fixture.")
        selection = {"root": str(self.checkout), "references": ["acceptance.md", "missing.md"],
                     "rules": ["AGENTS.md"]}
        with patch.object(server, "call_model", return_value=json.dumps({"polished": "Refined."})) as model:
            status, result = self.post("/api/polish", {"draft": "fix it", "project_space": selection})
        self.assertEqual(status, 200)
        self.assertIn("Acceptance fixture", model.call_args.args[0])
        self.assertNotIn("pytest", model.call_args.args[0])
        self.assertEqual(result["project_space"]["sources"][0]["status"], "pending")
        self.assertIn("missing.md", str(result["project_space"]["issues"]))

    def test_bad_citations_and_conflicts_are_not_appended(self) -> None:
        with patch.object(server, "call_model", return_value=json.dumps({
            "polished": "Fix it.", "project_uses": [self.use, {**self.use, "quote": "made up"}],
            "project_conflicts": [{"ids": ["P1"], "detail": "User excluded running tests"}],
        })):
            status, result = self.post("/api/polish", self.body)
        self.assertEqual(status, 200)
        self.assertEqual(result["polished"], "Fix it.")
        self.assertEqual(result["project_space"]["uses"], [])
        self.assertIn("User excluded running tests", str(result["project_space"]["issues"]))
        self.assertIn("缺少可核对", str(result["project_space"]["issues"]))

    def test_continue_has_its_own_evidence_per_recommendation(self) -> None:
        capabilities = self.bridge.capabilities()
        capabilities["turn_continuation"] = {"analysis": False}
        self.enterContext(patch.object(self.bridge, "capabilities", return_value=capabilities))
        analysis = {"status": "ready", "recommended_next_step": {"title": "Fix it"},
                    "alternatives": ["Inspect only", {"title": "Fix and test", "project_uses": [self.use]}]}
        with patch.object(server, "call_model", return_value=json.dumps(analysis)) as model:
            status, result = self.post("/api/next-step", self.body)
        self.assertEqual(status, 200)
        self.assertIn("fresh bound history", model.call_args.args[0])
        self.assertNotIn("stale browser context", model.call_args.args[0])
        self.assertNotIn("pytest -q", result["recommendations"][1]["prompt"])
        option = result["recommendations"][2]
        self.assertEqual(option["project_space"]["uses"], [self.use])
        self.assertIn(self.use["requirement"], option["prompt"])
        self.send.assert_not_called()

    def test_send_checks_current_workspace_and_keeps_user_edits(self) -> None:
        with patch.object(server, "call_model", return_value=json.dumps({"polished": "Refined."})):
            _, result = self.post("/api/polish", self.body)
        send = {**self.body, "project_fingerprint": result["project_fingerprint"], "message": "User edit"}
        status, _ = self.post("/api/send", send)
        self.assertEqual(status, 200)
        self.assertEqual(self.send.call_args.args[0]["message"], "User edit")
        self.send.reset_mock()
        other = self.root / "second-worktree"
        other.mkdir()
        (other / ".git").touch()
        self.packet["cwd"] = str(other)
        status, error = self.post("/api/send", send)
        self.assertEqual((status, error["error_code"]), (409, "project_changed"))
        self.send.assert_not_called()

    def test_turn_analysis_uses_project_evidence_and_selected_model(self) -> None:
        self.enable_turn_continuation()
        with patch.object(server, "call_model", return_value=json.dumps({
            "status": "ready", "request_text": "Verify the fix.", "project_uses": [self.use],
        })) as model:
            status, result = self.post("/api/next-step", {
                **self.body, "polish_provider": "custom", "polish_model": "fast",
            })
        self.assertEqual((status, result["status"]), (200, "ready"))
        self.assertIn("The fix still needs verification.", model.call_args.args[0])
        self.assertIn(self.use["quote"], model.call_args.args[0])
        self.assertNotIn("stale browser context", model.call_args.args[0])
        self.assertEqual(model.call_args.kwargs, {"provider_name": "custom", "model_id": "fast"})
        self.assertEqual(result["project_space"]["uses"], [self.use])
        for text in (self.use["requirement"], self.use["quote"], str(self.rule)):
            self.assertIn(text, result["request_text"])
        self.send.assert_not_called()

    def test_turn_send_rechecks_project_and_preserves_edits(self) -> None:
        self.enable_turn_continuation()
        with patch.object(server, "call_model", return_value=json.dumps({
            "status": "ready", "request_text": "Verify the fix.",
        })):
            _, result = self.post("/api/next-step", self.body)
        send = {**self.body, "analysis_id": result["analysis_id"],
                "project_fingerprint": result["project_fingerprint"],
                "message": "  User edit\n\n  "}
        # Omitting project fields must not bypass the project's original review binding.
        status, error = self.post("/api/send", {
            key: value for key, value in send.items()
            if key not in {"project_fingerprint", "project_space"}
        })
        self.assertEqual((status, error["error_code"]), (409, "project_changed"))
        original_cwd = self.packet["cwd"]
        other = self.root / "second-worktree"
        other.mkdir()
        (other / ".git").touch()
        self.packet["cwd"] = str(other)
        status, error = self.post("/api/send", send)
        self.assertEqual((status, error["error_code"]), (409, "project_changed"))
        self.packet["cwd"] = original_cwd
        self.rule.write_text("Run different checks.")
        status, error = self.post("/api/send", send)
        self.assertEqual((status, error["error_code"]), (409, "project_changed"))
        _, updated = self.post("/api/project-space", self.body)
        status, error = self.post("/api/send", {
            **send, "project_fingerprint": server.project_fingerprint(updated),
        })
        self.assertEqual((status, error["error_code"]), (409, "project_changed"))
        self.send.assert_not_called()
        self.rule.write_text(self.use["quote"])
        status, receipt = self.post("/api/send", send)
        self.assertEqual((status, receipt["delivery_status"]), (200, "queued"))
        self.assertEqual(self.send.call_args.args[0]["message"], send["message"])

    def test_turn_without_draft_does_not_claim_project_constraints_were_adopted(self) -> None:
        self.enable_turn_continuation()
        with patch.object(server, "call_model", return_value=json.dumps({
            "status": "completed", "request_text": "", "project_uses": [self.use],
        })):
            status, result = self.post("/api/next-step", self.body)
        self.assertEqual((status, result["status"]), (200, "completed"))
        self.assertEqual(result["request_text"], "")
        self.assertEqual(result["project_space"]["uses"], [])

    def test_turn_decision_reanalysis_keeps_project_and_rejects_changed_rules(self) -> None:
        self.enable_turn_continuation()
        with patch.object(server, "call_model", return_value=json.dumps({
            "status": "needs_user_decision", "questions": ["Which scope?"],
        })) as model:
            _, initial = self.post("/api/next-step", self.body)
            answer = {**self.body, "analysis_id": initial["analysis_id"], "answer": "Tests only"}
            self.rule.write_text("Changed rule.")
            status, error = self.post("/api/next-step", answer)
            self.assertEqual((status, error["error_code"]), (409, "project_changed"))
            model.assert_called_once()
            self.rule.write_text(self.use["quote"])
            model.return_value = json.dumps({
                "status": "ready", "request_text": "Verify the fix.", "project_uses": [self.use],
            })
            status, revised = self.post("/api/next-step", answer)
        self.assertEqual((status, revised["status"]), (200, "ready"))
        self.assertIn("Tests only", model.call_args.args[0])
        self.assertIn(self.use["requirement"], revised["request_text"])
        self.assertEqual(revised["project_fingerprint"], initial["project_fingerprint"])

    def test_project_polish_and_plain_fallback_keep_selected_model(self) -> None:
        for responses in ([json.dumps({"polished": "Refined.", "project_uses": [self.use]})],
                          ["Unstructured", "Basic polish"]):
            with self.subTest(responses=responses), patch.object(
                server, "load_runtime_config", return_value={"provider": "custom", "model": "fast"},
            ), patch.object(server, "call_model", side_effect=responses) as model:
                status, result = self.post("/api/polish", {
                    **self.body, "polish_provider": "custom", "polish_model": "fast",
                })
                self.assertEqual(status, 200)
                self.assertEqual(model.call_count, len(responses))
                self.assertTrue(all(call.kwargs == {"provider_name": "custom", "model_id": "fast"}
                                    for call in model.call_args_list))
                self.assertEqual((result["polish_provider"], result["polish_model"]),
                                 ("custom", "fast"))
                if len(responses) == 2:
                    self.assertNotIn("PROJECT_EVIDENCE", model.call_args.args[0])

    def test_hosted_origin_cannot_read_project_files(self) -> None:
        origin = "https://fixture.example"
        with patch.object(server, "panel_allowed_origins", return_value={origin}):
            with patch.object(server, "call_model") as model:
                for path in ("/api/project-space", "/api/polish", "/api/next-step"):
                    status, result = self.post(path, self.body, {"Origin": origin})
                    self.assertEqual((status, result["error_code"]), (403, "project_local_only"))
                model.assert_not_called()

    def test_plain_model_output_retries_without_project_sources(self) -> None:
        with patch.object(server, "call_model", side_effect=["Unstructured", "Basic polish"]) as model:
            status, result = self.post("/api/polish", self.body)
        self.assertEqual(status, 200)
        self.assertEqual(result["polished"], "Basic polish")
        self.assertNotIn("pytest -q", model.call_args.args[0])
        self.assertIn("未返回可核对", str(result["project_space"]["issues"]))

    def test_claude_load_hook_binds_evidence_to_transcript_and_revision(self) -> None:
        home = self.root / "claude"
        bridge = server.ClaudeBridge({"home": str(home)})
        self.enterContext(patch.object(server, "resolve_bridge", return_value=bridge))
        workdir = self.checkout / "src"
        workdir.mkdir()
        rule = self.checkout / "CLAUDE.md"
        conditional = self.checkout / ".claude/rules/api.md"
        conditional.parent.mkdir(parents=True)
        conditional.write_text('---\npaths: ["src/*.py"]\n---\nRun API checks.')
        session = "claude-one"

        def transcript(directory: str, session_id: str, cwd: Path) -> Path:
            path = home / "projects" / directory / f"{session_id}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            event = {"type": "user", "sessionId": session_id, "cwd": str(cwd),
                     "version": "2.1.83", "message": {"role": "user", "content": "Fix the API"}}
            sidechain = {**event, "cwd": str(self.root), "version": "2.1.285", "isSidechain": True}
            path.write_text(json.dumps(event) + "\n" + json.dumps(sidechain) + "\n")
            return path

        original = transcript("original", session, workdir)
        hook = Path(server.__file__).with_name("claude_rule_loads.py")

        def loaded_event(path: Path, **overrides: object) -> None:
            payload = {"hook_event_name": "InstructionsLoaded", "memory_type": "Project",
                       "session_id": session, "file_path": str(path), "cwd": str(workdir),
                       "transcript_path": str(original), **overrides}
            subprocess.run([sys.executable, str(hook)], input=json.dumps(payload), text=True,
                           env={**os.environ, "CLAUDE_CONFIG_DIR": str(home)},
                           check=True, timeout=5)

        def statuses(session_id: str = session, files: tuple[str, ...] = ()) -> dict[str, str]:
            status, result = self.post("/api/project-space", {
                "source": "claude", "session_id": session_id,
                "project_space": {"target_files": list(files)},
            })
            self.assertEqual(status, 200, result)
            return {item["path"]: item["status"] for item in result["sources"]}

        packet = bridge.build_context_packet(session)
        self.assertEqual(packet["agent_version"], "2.1.83")
        self.assertEqual(packet["cwd"], str(workdir))
        loaded_event(rule, agent_id="subagent-1")
        self.assertEqual(statuses()["CLAUDE.md"], "discovered")
        loaded_event(rule)
        loaded_event(conditional, load_reason="path_glob_match")
        self.assertEqual(statuses(), {"CLAUDE.md": "loaded", ".claude/rules/api.md": "pending"})
        self.assertEqual(statuses(files=("src/main.py",))[".claude/rules/api.md"], "loaded")
        self.assertEqual(statuses(files=("src/main.js",))[".claude/rules/api.md"], "unmatched")
        self.assertNotIn("npm test", "".join(path.read_text() for path in
                         (home / "prompt-sidecar/claude-rule-loads" / session).glob("*.json")))

        transcript("original", "claude-two", workdir)
        self.assertEqual(statuses("claude-two")["CLAUDE.md"], "discovered")
        transcript("original", session, self.checkout)
        self.assertEqual(statuses()["CLAUDE.md"], "discovered")
        original.unlink()
        transcript("other", session, workdir)
        self.assertEqual(statuses()["CLAUDE.md"], "discovered")
        transcript("original", session, workdir)
        (home / "projects/other" / original.name).unlink()
        rule.write_text("Run revised checks instead.")
        self.assertEqual(statuses()["CLAUDE.md"], "discovered")


    def test_codex_project_tracks_turn_cwd_over_db_checkout(self) -> None:
        moved = self.root / "moved-worktree"
        moved.mkdir()
        (moved / ".git").touch()
        (moved / "AGENTS.md").write_text("Run checks for the new worktree.")
        path = self.root / "rollout.jsonl"
        path.write_text("\n".join(json.dumps(record) for record in (
            {"type": "session_meta", "payload": {"cwd": str(self.checkout)}},
            {"type": "turn_context", "payload": {"cwd": str(moved)}},
        )))
        thread = {"session_id": "session-one", "cwd": str(self.checkout), "title": "Fixture",
                  "updated_at": "", "rollout_path": str(path)}
        with patch.object(server, "resolve_session", return_value={
            "ok": True, "binding_method": "explicit", "thread": thread,
        }), patch.object(self.bridge, "build_context_packet", side_effect=server.build_context_packet):
            status, result = self.post("/api/project-space", self.body)
        self.assertEqual(status, 200)
        self.assertEqual(result["target"]["cwd"], str(moved))
        self.assertEqual([item["origin"] for item in result["sources"]], [str(moved / "AGENTS.md")])
