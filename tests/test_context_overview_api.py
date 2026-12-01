"""Verify the persistent context endpoint without a model or a send operation."""
from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import server


class ContextOverviewTests(unittest.TestCase):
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
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = root
        self.checkout = root / "checkout"
        self.checkout.mkdir()
        (self.checkout / ".git").touch()
        (self.checkout / "AGENTS.md").write_text("Check existing config on upgrade.")
        (self.checkout / "acceptance.md").write_text("Expected result.")
        self.bridge = server.CodexBridge({"home": str(root / "codex")})
        self.packet = {"session_id": "bound", "cwd": str(self.checkout), "source": "codex"}
        self.enterContext(patch.object(server, "resolve_bridge", return_value=self.bridge))
        self.enterContext(
            patch.object(self.bridge, "build_context_packet", return_value=self.packet)
        )
        client = self.enterContext(patch.object(server, "CodexAppServerClient"))
        self.native = client.return_value.__enter__.return_value.request
        self.native.side_effect = lambda _, args: {"data": [{
            "cwd": args["cwds"][0],
            "skills": [
                {
                    "name": "upgrade-check",
                    "description": "Check upgrade",
                    "scope": "repo",
                    "enabled": True,
                },
                {"name": "report", "scope": "user", "enabled": False},
            ],
        }]}
        self.body = {"source": "codex", "session_id": "bound", "project_space": {
            "references": ["acceptance.md"], "target_files": ["src/settings.py"],
        }}

    def post(self, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
        connection = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        try:
            connection.request(
                "POST",
                "/api/context-overview",
                json.dumps(body or self.body),
                headers or {},
            )
            response = connection.getresponse()
            return response.status, json.load(response)
        finally:
            connection.close()

    def test_native_catalog_and_project_preview_are_available_without_generation(self) -> None:
        with patch.object(server, "call_model") as model:
            status, result = self.post()
        self.assertEqual(status, 200)
        self.assertEqual([x["path"] for x in result["project_space"]["sources"]],
                         ["AGENTS.md", "acceptance.md"])
        self.assertEqual(result["project_space"]["target_files"], ["src/settings.py"])
        self.assertEqual(result["skills"]["scope"], "cwd")
        self.assertEqual([(x["name"], x["scope"], x["enabled"]) for x in result["skills"]["items"]],
                         [("upgrade-check", "project", True), ("report", "platform", False)])
        self.native.assert_called_once_with(
            "skills/list",
            {"cwds": [str(self.checkout)], "forceReload": False},
        )
        model.assert_not_called()

    def test_reuses_snapshot_and_preserves_it_if_explicit_refresh_fails(self) -> None:
        _, first = self.post()
        _, cached = self.post()
        self.assertEqual(cached["skills"], first["skills"])
        self.native.assert_called_once()
        self.native.side_effect = RuntimeError("RPC failed")
        _, failed = self.post({**self.body, "refresh_skills": True})
        self.assertEqual(failed["skills"]["status"], "stale")
        self.assertEqual(failed["skills"]["items"], first["skills"]["items"])
        self.assertEqual(failed["skills"]["updated_at"], first["skills"]["updated_at"])
        self.assertTrue(self.native.call_args.args[1]["forceReload"])

    def test_switching_cwd_never_reuses_another_catalog(self) -> None:
        self.post()
        other = self.checkout.parent / "other"
        other.mkdir()
        self.packet["cwd"] = str(other)
        self.native.side_effect = RuntimeError("RPC failed")
        _, result = self.post()
        self.assertEqual(result["skills"]["status"], "error")
        self.assertEqual(result["skills"]["items"], [])
        self.assertEqual(self.native.call_args.args[1]["cwds"], [str(other)])

    def test_no_binding_and_cross_origin_never_query_the_platform(self) -> None:
        _, result = self.post({"project_space": {}})
        self.assertEqual(result["skills"]["status"], "unavailable")
        status, error = self.post(headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual((status, error["error_code"]), (403, "project_local_only"))
        self.native.assert_not_called()

    def test_hosted_overview_without_project_selection_returns_safe_summary(self) -> None:
        origin = "https://fixture.example"
        body = {"source": "codex", "session_id": "bound", "draft": "数据库索引"}
        with patch.object(server, "panel_allowed_origins", return_value={origin}), \
                patch.object(server, "project_evidence_for_target",
                             side_effect=AssertionError("project files must not be read")), \
                patch.object(server, "build_memory_context",
                             side_effect=AssertionError("memory must not be read")):
            status, result = self.post(
                body,
                {"Origin": origin, "Sec-Fetch-Site": "cross-site"},
            )
        self.assertEqual(status, 200)
        space = result["project_space"]
        self.assertIsNone(space["project"])
        self.assertEqual(space["sources"], [])
        self.assertEqual(space["target_files"], [])
        self.assertEqual(space["uses"], [])
        self.assertEqual(space["issues"], [])
        self.assertEqual(space["target"]["cwd"], "")
        self.assertEqual(result["runtime"]["cwd"], "")
        self.assertEqual(result["memory"]["status"], "unavailable")
        self.assertEqual(
            result["memory"]["message"],
            "请在本机 Side Panel 页面查看项目资料与全局记忆",
        )
        self.assertEqual(result["skills"]["status"], "ready")
        self.assertIn("runtime", result)
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn(str(self.checkout), serialized)
        self.assertNotIn("Check existing config on upgrade.", serialized)

    def test_hosted_overview_with_project_selection_is_rejected(self) -> None:
        origin = "https://fixture.example"
        with patch.object(server, "panel_allowed_origins", return_value={origin}):
            status, result = self.post(self.body, {"Origin": origin})
        self.assertEqual((status, result["error_code"]), (403, "project_local_only"))

    def test_same_origin_overview_keeps_project_and_memory(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [数据库](notes/database.md) — 索引记录。\n",
            {"notes/database.md": "# 数据库索引\n\n查询优化记录。\n"},
        )
        origin = f"http://127.0.0.1:{self.httpd.server_port}"
        status, result = self.post(
            {**self.body, "draft": "数据库索引"},
            {"Origin": origin},
        )
        self.assertEqual(status, 200)
        self.assertTrue(result["project_space"]["sources"])
        self.assertEqual(result["project_space"]["project"]["root"], str(self.checkout))
        self.assertEqual(result["memory"]["status"], "ready")
        self.assertEqual(
            [item["source"] for item in result["memory"]["items"]],
            ["notes/database.md"],
        )

    def test_runtime_reports_only_session_backed_capabilities(self) -> None:
        self.packet.update(model_id="gpt-5", model_source="session")
        self.bridge.config["read_only"] = False
        with patch.object(server, "CODEX_BIN", "/usr/bin/true"):
            status, result = self.post()
        self.assertEqual(status, 200)
        self.assertEqual(result["runtime"], {
            "status": "ready",
            "source": "codex",
            "adapter": "codex",
            "cwd": str(self.checkout),
            "model_id": "gpt-5",
            "model_source": "session",
            "read_only": False,
            "send": True,
            "context_mode": "full",
            "send_modes": ["queue"],
            "target_system_prompt": {
                "status": "unknown",
                "message": "会话上下文未提供目标 Agent 的系统指令",
            },
            "tools": {
                "status": "unknown",
                "count": None,
                "message": "桥接未提供工具清单",
            },
            "permissions": {
                "status": "unknown",
                "message": "桥接未提供权限信息",
            },
            "mcp": {
                "status": "unknown",
                "count": None,
                "message": "桥接未提供 MCP 清单",
            },
            "message": (
                "已读取会话能力；工具、MCP 和权限状态未由桥接提供；"
                "read_only 仅表示 Sidecar 发送策略，不代表目标 Agent 权限"
            ),
        })

    def test_runtime_is_unavailable_without_a_bound_session(self) -> None:
        _, result = self.post({"project_space": {}})
        self.assertEqual(result["runtime"]["status"], "unavailable")
        self.assertEqual(result["runtime"]["source"], "")
        self.assertIsNone(result["runtime"]["read_only"])
        self.assertIsNone(result["runtime"]["send"])
        self.assertEqual(result["runtime"]["context_mode"], "")
        self.assertEqual(result["runtime"]["send_modes"], [])
        self.assertEqual(result["runtime"]["tools"]["status"], "unavailable")
        self.assertEqual(result["runtime"]["permissions"]["status"], "unavailable")
        self.assertEqual(result["runtime"]["mcp"]["status"], "unavailable")

    def test_runtime_is_partial_when_capabilities_cannot_be_read(self) -> None:
        self.enterContext(patch.object(
            self.bridge, "capabilities", side_effect=RuntimeError("capability read failed")
        ))
        _, result = self.post()
        self.assertEqual(result["runtime"]["status"], "partial")
        self.assertIn("capability read failed", result["runtime"]["message"])
        self.assertIn("不代表目标 Agent 权限", result["runtime"]["message"])
        self.assertIsNone(result["runtime"]["send"])
        self.assertEqual(result["runtime"]["context_mode"], "")
        self.assertEqual(result["runtime"]["tools"]["status"], "unknown")
        self.assertEqual(result["runtime"]["permissions"]["status"], "unknown")
        self.assertEqual(result["runtime"]["mcp"]["status"], "unknown")

    def test_runtime_is_partial_when_codex_binary_is_missing(self) -> None:
        self.bridge.config["read_only"] = False
        with patch.object(server, "CODEX_BIN", ""):
            _, result = self.post()
        self.assertEqual(result["runtime"]["status"], "partial")
        self.assertIs(result["runtime"]["send"], False)
        self.assertEqual(result["runtime"]["send_modes"], [])
        self.assertIn("Sidecar 当前不可发送", result["runtime"]["message"])

    def test_runtime_is_partial_when_capabilities_disable_send(self) -> None:
        base = {
            "list_sessions": True,
            "read_context": True,
            "context_mode": "full",
        }
        cases = [
            ({**base, "send": False, "send_modes": ["queue"]}, False, ["queue"]),
            ({**base, "send": True, "send_modes": []}, True, []),
        ]
        for capabilities, expected_send, expected_modes in cases:
            with self.subTest(capabilities=capabilities):
                self.enterContext(patch.object(
                    self.bridge, "capabilities", return_value=capabilities
                ))
                _, result = self.post()
                self.assertEqual(result["runtime"]["status"], "partial")
                self.assertIs(result["runtime"]["send"], expected_send)
                self.assertEqual(result["runtime"]["send_modes"], expected_modes)

    def test_memory_prefers_project_matches_and_never_returns_whole_files(self) -> None:
        project_memory = self.checkout / "memory"
        self.write_memory(
            project_memory,
            "# Memory\n\n"
            "- [汇报表达](notes/report.md#reporting) — 汇报时使用好好说话。\n",
            {"notes/report.md": (
                "# 汇报表达\n\n## reporting\n\n"
                "汇报时先给结论，再给必要信息；中文产出要像人说话。\n\n"
                "- **last_verified**: 2026-11-20\n"
            )},
        )
        global_memory = self.root / "global-memory"
        self.write_memory(
            global_memory,
            "# Memory\n\n"
            "- [通用汇报](notes/global-report.md) — 汇报时使用好好说话。\n",
            {
                "notes/global-report.md": (
                    "# 通用汇报\n\n这是全局记忆，不应覆盖项目命中。\n"
                )
            },
        )
        self.enterContext(patch.dict(
            os.environ, {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(global_memory)}
        ))
        _, result = self.post({**self.body, "draft": "帮我润色汇报，记得好好说话"})
        self.assertEqual(result["memory"]["status"], "ready")
        self.assertEqual(result["memory"]["project"]["status"], "ready")
        self.assertFalse(result["memory"]["global"]["fallback"])
        self.assertEqual(len(result["memory"]["items"]), 1)
        item = result["memory"]["items"][0]
        self.assertEqual(item["scope"], "project")
        self.assertEqual(item["status"], "verified")
        self.assertEqual(item["last_verified"], "2026-11-20")
        self.assertLessEqual(len(item["summary"]), 500)
        self.assertIn("说话", item["reason"])
        self.assertNotIn("这是全局记忆", json.dumps(result, ensure_ascii=False))
        self.assertNotIn(
            "汇报时先给结论，再给必要信息；"
            "中文产出要像人说话。\n\n- **last_verified**",
            item["summary"],
        )

    def test_memory_falls_back_to_global_when_project_index_is_missing(self) -> None:
        global_memory = self.root / "global-memory"
        self.write_memory(
            global_memory,
            "# Memory\n\n- [汇报表达](notes/report.md) — 汇报时使用好好说话。\n",
            {
                "notes/report.md": (
                    "# 汇报表达\n\n中文汇报先给结论，再补必要信息。\n"
                )
            },
        )
        self.enterContext(patch.dict(
            os.environ, {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(global_memory)}
        ))
        _, result = self.post({**self.body, "draft": "请改写这段汇报，好好说话"})
        self.assertEqual(result["memory"]["status"], "ready")
        self.assertEqual(result["memory"]["project"]["status"], "not_found")
        self.assertTrue(result["memory"]["global"]["fallback"])
        self.assertEqual([item["scope"] for item in result["memory"]["items"]], ["global"])

    def test_memory_falls_back_when_project_index_has_no_relevant_hit(self) -> None:
        self.write_memory(
            self.checkout / "memory",
            "# Memory\n\n- [部署](notes/deploy.md) — 部署前检查发布窗口。\n",
            {"notes/deploy.md": "# 部署\n\n部署前检查发布窗口。\n"},
        )
        global_memory = self.root / "global-memory"
        self.write_memory(
            global_memory,
            "# Memory\n\n- [汇报表达](notes/report.md) — 汇报时使用好好说话。\n",
            {"notes/report.md": "# 汇报表达\n\n中文汇报先给结论。\n"},
        )
        self.enterContext(patch.dict(
            os.environ, {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(global_memory)}
        ))
        _, result = self.post({**self.body, "draft": "请改写这段汇报，好好说话"})
        self.assertEqual([item["scope"] for item in result["memory"]["items"]], ["global"])
        self.assertTrue(result["memory"]["global"]["fallback"])

    def test_memory_no_match_and_empty_draft_only_report_availability(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [部署](notes/deploy.md) — 部署前检查发布窗口。\n",
            {"notes/deploy.md": "# 部署\n\n部署前检查发布窗口。\n"},
        )
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, no_match = self.post({**self.body, "draft": "解释数据库索引"})
        self.assertEqual(no_match["memory"]["status"], "not_found")
        self.assertEqual(no_match["memory"]["items"], [])
        _, empty = self.post({**self.body, "draft": ""})
        self.assertEqual(empty["memory"]["status"], "ready")
        self.assertEqual(empty["memory"]["items"], [])
        self.assertEqual(empty["memory"]["project"]["status"], "ready")
        self.assertEqual(empty["memory"]["message"], "草稿为空，仅返回记忆可用性")

    def test_memory_rejects_symlinked_files_outside_the_memory_root(self) -> None:
        outside = self.root / "outside.md"
        outside.write_text(
            "# Leak\n\n汇报时使用好好说话，这段不应被读取。\n",
            encoding="utf-8",
        )
        memory = self.checkout / "memory"
        notes = memory / "notes"
        notes.mkdir(parents=True)
        (notes / "escape.md").symlink_to(outside)
        (memory / "MEMORY.md").write_text(
            "# Memory\n\n- [越界](notes/escape.md) — 汇报时使用好好说话。\n",
            encoding="utf-8",
        )
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "汇报时用好好说话"})
        self.assertEqual(result["memory"]["items"], [])
        self.assertNotIn("这段不应被读取", json.dumps(result, ensure_ascii=False))

    def test_memory_ignores_refs_and_unindexed_markdown(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [证据](refs/evidence.md) — 汇报时使用好好说话。\n",
            {
                "refs/evidence.md": (
                    "# 证据\n\n汇报时使用好好说话，但 refs 不应进入上下文。\n"
                ),
                "notes/unindexed.md": "# 未索引\n\n汇报时使用好好说话。\n",
            },
        )
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "汇报时用好好说话"})
        self.assertEqual(result["memory"]["items"], [])
        self.assertNotIn("refs 不应进入上下文", json.dumps(result, ensure_ascii=False))
        self.assertNotIn("未索引", json.dumps(result, ensure_ascii=False))

    def test_memory_uses_recent_user_messages_and_marks_inferred_entries(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [记录](notes/report.md) — 索引记录。\n",
            {"notes/report.md": (
                "# 记录\n\n[inferred] 润色时先给结论；汇报要像人说话。\n\n"
                "- **last_verified**: 2026-11-21\n"
            )},
        )
        self.packet["messages"] = [{"role": "user", "text": "汇报时用好好说话"}]
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "继续润色"})
        self.assertEqual(len(result["memory"]["items"]), 1)
        self.assertEqual(result["memory"]["items"][0]["status"], "inferred")

    def test_memory_rejects_single_generic_match(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [记录](notes/weak.md) — 索引记录。\n",
            {"notes/weak.md": (
                "# 2026-11-12 会话蒸馏 · 第4队\n\n"
                "这里只提到一次说话，时用好好。\n"
            )},
        )
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "汇报时用好好说话"})
        self.assertEqual(result["memory"]["status"], "not_found")
        self.assertEqual(result["memory"]["items"], [])

    def test_memory_rejects_recent_message_terms_without_a_draft_match(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [记录](notes/database.md) — 索引记录。\n",
            {"notes/database.md": "# 记录\n\n数据库索引与代码检索。\n"},
        )
        self.packet["messages"] = [{"role": "user", "text": "数据库索引"}]
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "继续润色"})
        self.assertEqual(result["memory"]["items"], [])

    def test_memory_uses_recent_messages_when_draft_is_empty(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [记录](notes/database.md) — 索引记录。\n",
            {"notes/database.md": "# 数据库索引\n\n查询优化记录。\n"},
        )
        self.packet["messages"] = [{"role": "user", "text": "数据库索引"}]
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": ""})
        self.assertEqual(result["memory"]["status"], "ready")
        self.assertEqual(len(result["memory"]["items"]), 1)
        self.assertEqual(result["memory"]["items"][0]["source"], "notes/database.md")

    def test_memory_uses_recent_dialogue_user_message(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n"
            "- [数据库](notes/database.md) — 索引记录。\n"
            "- [部署](notes/deploy.md) — 索引记录。\n",
            {
                "notes/database.md": "# 数据库索引\n\n查询优化记录。\n",
                "notes/deploy.md": "# 部署发布\n\n发布窗口检查。\n",
            },
        )
        self.packet["messages"] = [{"role": "user", "text": "部署发布窗口"}]
        self.packet["recent_dialogue"] = [
            {"role": "assistant", "text": "部署发布窗口"},
            {"role": "user", "text": "数据库索引查询"},
        ]
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": ""})
        self.assertEqual(
            [item["source"] for item in result["memory"]["items"]],
            ["notes/database.md"],
        )

    def test_memory_ignores_assistant_only_recent_dialogue(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [数据库](notes/database.md) — 索引记录。\n",
            {"notes/database.md": "# 数据库索引\n\n查询优化记录。\n"},
        )
        self.packet["messages"] = [
            {"role": "evidence", "text": "数据库索引查询"},
        ]
        self.packet["recent_dialogue"] = [
            {"role": "assistant", "text": "数据库索引查询"},
        ]
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": ""})
        self.assertEqual(result["memory"]["items"], [])

    def test_memory_falls_back_to_messages_user_without_dialogue_user(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [数据库](notes/database.md) — 索引记录。\n",
            {"notes/database.md": "# 数据库索引\n\n查询优化记录。\n"},
        )
        self.packet["messages"] = [{"role": "user", "text": "数据库索引查询"}]
        self.packet["recent_dialogue"] = [
            {"role": "assistant", "text": "部署发布窗口"},
        ]
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": ""})
        self.assertEqual(
            [item["source"] for item in result["memory"]["items"]],
            ["notes/database.md"],
        )

    def test_memory_keeps_recent_message_query_after_oversized_draft(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [记录](notes/database.md) — 索引记录。\n",
            {"notes/database.md": (
                "# 记录\n\n汇报时需要查询数据库索引并核对结果。\n"
            )},
        )
        self.packet["messages"] = [{"role": "user", "text": "数据库索引"}]
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "汇报" * 7_000})
        self.assertEqual(len(result["memory"]["items"]), 1)
        self.assertIn("近期对话", result["memory"]["items"][0]["reason"])

    def test_memory_accepts_two_effective_body_matches(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [记录](notes/report.md) — 索引记录。\n",
            {"notes/report.md": (
                "# 记录\n\n汇报时先给结论，措辞要像人在说话。\n"
            )},
        )
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "汇报时用好好说话"})
        self.assertEqual(len(result["memory"]["items"]), 1)
        self.assertEqual(result["memory"]["items"][0]["scope"], "project")

    def test_memory_rejects_single_double_char_title_or_index_match(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n"
            "- [记录](notes/title.md) — 索引记录。\n"
            "- [另一条记录](notes/index.md) — 汇报检查清单。\n",
            {
                "notes/title.md": "# 汇报表达\n\n只记录通用流程。\n",
                "notes/index.md": "# 记录\n\n只记录通用流程。\n",
            },
        )
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "汇报时用好好说话"})
        self.assertEqual(result["memory"]["status"], "not_found")
        self.assertEqual(result["memory"]["items"], [])

    def test_memory_accepts_three_char_phrase_as_single_match_signal(self) -> None:
        memory = self.checkout / "memory"
        self.write_memory(
            memory,
            "# Memory\n\n- [记录](notes/phrase.md) — 索引记录。\n",
            {"notes/phrase.md": "# 记录\n\n中间只包含好好说。\n"},
        )
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "好好说"})
        self.assertEqual(len(result["memory"]["items"]), 1)
        self.assertIn("短语", result["memory"]["items"][0]["reason"])

    def test_memory_falls_back_when_project_match_is_below_threshold(self) -> None:
        self.write_memory(
            self.checkout / "memory",
            "# Memory\n\n- [记录](notes/weak.md) — 汇报检查清单。\n",
            {"notes/weak.md": "# 汇报表达\n\n只记录通用流程。\n"},
        )
        global_memory = self.root / "global-memory"
        self.write_memory(
            global_memory,
            "# Memory\n\n- [记录](notes/report.md) — 索引记录。\n",
            {
                "notes/report.md": (
                    "# 汇报表达\n\n汇报时先给结论，措辞像人在说话。\n"
                )
            },
        )
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(global_memory)},
        ))
        _, result = self.post({**self.body, "draft": "汇报时用好好说话"})
        self.assertEqual(len(result["memory"]["items"]), 1)
        self.assertEqual(result["memory"]["items"][0]["scope"], "global")
        self.assertTrue(result["memory"]["global"]["fallback"])

    def test_memory_bounds_items_and_summary_length(self) -> None:
        memory = self.checkout / "memory"
        long_body = "汇报时" + "有效内容" * 300
        self.write_memory(
            memory,
            "# Memory\n\n"
            "- [一](notes/one.md) — 索引记录。\n"
            "- [二](notes/two.md) — 索引记录。\n"
            "- [三](notes/three.md) — 索引记录。\n"
            "- [四](notes/four.md) — 索引记录。\n",
            {
                "notes/one.md": f"# 记录\n\n{long_body}\n",
                "notes/two.md": "# 记录\n\n汇报时先给结论。\n",
                "notes/three.md": "# 记录\n\n汇报时补充必要信息。\n",
                "notes/four.md": "# 记录\n\n汇报时保持简洁。\n",
            },
        )
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "汇报时用好好说话"})
        self.assertEqual(len(result["memory"]["items"]), 3)
        for item in result["memory"]["items"]:
            self.assertLessEqual(len(item["summary"]), 500)

    def test_memory_index_link_scan_is_bounded(self) -> None:
        memory = self.checkout / "memory"
        links = "\n".join(
            f"- [记录 {index}](notes/missing-{index}.md) — 索引记录。"
            for index in range(130)
        )
        self.write_memory(memory, f"# Memory\n\n{links}\n", {})
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "数据库索引"})
        self.assertEqual(result["memory"]["items"], [])
        self.assertIn("截断", result["memory"]["project"]["message"])

    def test_memory_total_read_budget_is_bounded(self) -> None:
        memory = self.checkout / "memory"
        files = {
            f"notes/big-{index}.md": (
                "# 记录\n\n" + "x" * 500_000
                + ("数据库索引" if index == 4 else "")
            )
            for index in range(5)
        }
        links = "\n".join(
            f"- [记录 {index}](notes/big-{index}.md) — 索引记录。"
            for index in range(5)
        )
        self.write_memory(memory, f"# Memory\n\n{links}\n", files)
        self.enterContext(patch.dict(
            os.environ,
            {"PROMPT_SIDECAR_GLOBAL_MEMORY": str(self.root / "missing-global")},
        ))
        _, result = self.post({**self.body, "draft": "数据库索引"})
        self.assertEqual(result["memory"]["items"], [])
        self.assertIn("记忆扫描达到上限", result["memory"]["project"]["message"])

    @staticmethod
    def write_memory(root: Path, index: str, files: dict[str, str]) -> None:
        root.mkdir(parents=True, exist_ok=True)
        (root / "MEMORY.md").write_text(index, encoding="utf-8")
        for relative, content in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
