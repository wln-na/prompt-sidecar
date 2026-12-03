from __future__ import annotations

import json
import io
import os
import secrets
import sqlite3
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
import server
from prompt_profiles import prompt_profile_path
from bridges import BridgeSendRequest


def bridge_request(
    source: str,
    session_id: str,
    message: str,
    mode: str = "queue",
    model_id: str = "",
    resume: bool = False,
) -> BridgeSendRequest:
    return {
        "source": source,
        "session_id": session_id,
        "message": message,
        "mode": mode,
        "model_id": model_id,
        "resume": resume,
    }


class PromptSidecarTests(unittest.TestCase):
    def test_transcript_extraction_skips_injected_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rollout-test.jsonl"
            records = [
                {
                    "type": "session_meta",
                    "payload": {"session_id": "test-session", "cwd": "/tmp/project"},
                },
                {
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": "<skill>internal</skill>\n请润色这句话"}],
                    },
                },
                {
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "可以，先说明目标。"}],
                    },
                },
            ]
            path.write_text(
                "\n".join(json.dumps(record, ensure_ascii=False) for record in records),
                encoding="utf-8",
            )
            messages, meta = server.read_transcript(path)
            self.assertEqual(meta["session_id"], "test-session")
            self.assertEqual(messages[0]["text"], "请润色这句话")
            self.assertEqual(messages[1]["role"], "assistant")

    def test_transcript_extraction_strips_subagent_notifications(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rollout-notification.jsonl"
            records = [
                {
                    "type": "session_meta",
                    "payload": {"session_id": "notification-session", "cwd": "/tmp/project"},
                },
                {
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": (
                            "<subagent_notification>\n"
                            "数据库索引与代码检索\n"
                            "</subagent_notification>\n"
                            "请润色这句话"
                        )}],
                    },
                },
            ]
            path.write_text(
                "\n".join(json.dumps(record, ensure_ascii=False) for record in records),
                encoding="utf-8",
            )
            messages, _ = server.read_transcript(path)
        self.assertEqual(messages, [{"role": "user", "text": "请润色这句话"}])

    def test_context_packet_keeps_recent_dialogue_when_selection_is_evidence_only(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rollout-dialogue.jsonl"
            records = [
                {
                    "type": "session_meta",
                    "payload": {"session_id": "dialogue-session", "cwd": "/tmp/project"},
                },
            ]
            for index in range(8):
                role = "user" if index % 2 == 0 else "assistant"
                text = f"dialogue-{index}"
                if index == 2:
                    text += "x" * 700
                records.append({
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": role,
                        "content": [{
                            "type": "input_text" if role == "user" else "output_text",
                            "text": text,
                        }],
                    },
                })
            records.extend({
                "type": "response_item",
                "payload": {"type": "function_call", "name": f"tool-{index}"},
            } for index in range(40))
            path.write_text(
                "\n".join(json.dumps(record, ensure_ascii=False) for record in records),
                encoding="utf-8",
            )
            packet = server.build_context_packet(path=path)
        self.assertTrue(packet["messages"])
        self.assertTrue(all(item["role"] == "evidence" for item in packet["messages"]))
        self.assertNotIn("dialogue-2", packet["context"])
        dialogue = packet["recent_dialogue"]
        self.assertEqual(len(dialogue), 6)
        self.assertEqual([item["role"] for item in dialogue],
                         ["user", "assistant", "user", "assistant", "user", "assistant"])
        self.assertTrue(all(item["role"] in {"user", "assistant"} for item in dialogue))
        self.assertTrue(all(len(item["text"]) <= 600 for item in dialogue))
        self.assertTrue(any(item["text"].endswith("…") for item in dialogue))

    def test_transcript_extraction_keeps_tool_and_validation_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rollout-evidence.jsonl"
            records = [
                {
                    "type": "response_item",
                    "payload": {"type": "function_call", "name": "pytest"},
                },
                {
                    "type": "response_item",
                    "payload": {
                        "type": "function_call_output",
                        "output": "3 passed, 1 failed",
                    },
                },
            ]
            path.write_text(
                "\n".join(json.dumps(record) for record in records),
                encoding="utf-8",
            )
            messages, _ = server.read_transcript(path)
        self.assertEqual(messages[0]["role"], "evidence")
        self.assertIn("Tool call: pytest", messages[0]["text"])
        self.assertIn("3 passed, 1 failed", messages[1]["text"])

    def test_build_request_prompt_contains_mode_and_context(self) -> None:
        prompt = server.build_request_prompt("original draft", "agent", "USER: context")
        self.assertIn("original draft", prompt)
        self.assertIn("USER: context", prompt)
        self.assertIn("coding-agent task", prompt)
        self.assertIn("Never claim the sidecar can replace the Composer", prompt)
        self.assertIn("INTERNAL_OUTPUT_CONTRACT", prompt)
        self.assertIn("style: concise", prompt)
        self.assertIn("structure: 结论 > 变更 > 验证 > 限制 > 下一步", prompt)
        self.assertIn("Do not expose internal labels", prompt)

    def test_prompt_settings_store_only_overrides_and_change_prompt_composition(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            config_path.write_text(json.dumps({"bridges": {"fixture": {"adapter": "codex"}}}), encoding="utf-8")
            profile_root = Path(temp_dir) / "profiles"
            with patch.object(server, "CONFIG_PATH", config_path), \
                    patch.object(server, "PROMPT_PROFILE_ROOT", profile_root):
                payload = server.save_prompt_settings({
                    "modes": {**server.BUILTIN_MODE_TEMPLATES, "quick": "用户模式规则"},
                    "styles": server.BUILTIN_STYLE_TEMPLATES,
                    "general_preferences": "使用中文并保留专业术语",
                    "defaults": {
                        "mode": "agent",
                        "style": "detailed",
                        "output_structure": ["结论", "证据"],
                    },
                })
                stored = json.loads(config_path.read_text(encoding="utf-8"))
                profile_path = prompt_profile_path(
                    profile_root, server.DEFAULT_PROMPT_USER
                )
                self.assertEqual(profile_path.stat().st_mode & 0o777, 0o600)
                profile = json.loads(profile_path.read_text(encoding="utf-8"))
                overrides = profile["overrides"]
                self.assertEqual(stored["bridges"]["fixture"], {"adapter": "codex"})
                self.assertNotIn("prompt_settings", stored)
                self.assertEqual(overrides["modes"], {"quick": "用户模式规则"})
                self.assertNotIn("styles", overrides)
                self.assertEqual(payload["effective"]["modes"]["quick"], "用户模式规则")
                prompt = server.build_request_prompt("草稿", "quick", "上下文")
                self.assertIn("用户模式规则", prompt)
                self.assertIn("使用中文并保留专业术语", prompt)
                self.assertIn("style: concise", prompt)

    def test_prompt_settings_reset_removes_local_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            config_path.write_text("{}", encoding="utf-8")
            profile_root = Path(temp_dir) / "profiles"
            with patch.object(server, "CONFIG_PATH", config_path), \
                    patch.object(server, "PROMPT_PROFILE_ROOT", profile_root):
                server.save_prompt_settings({
                    "modes": {**server.BUILTIN_MODE_TEMPLATES, "quick": "自定义"},
                    "styles": server.BUILTIN_STYLE_TEMPLATES,
                    "general_preferences": "",
                    "defaults": server.DEFAULT_PROMPT_SELECTION,
                })
                server.save_prompt_settings({
                    "modes": server.BUILTIN_MODE_TEMPLATES,
                    "styles": server.BUILTIN_STYLE_TEMPLATES,
                    "general_preferences": "",
                    "defaults": server.DEFAULT_PROMPT_SELECTION,
                })
                stored = json.loads(config_path.read_text(encoding="utf-8"))
                self.assertNotIn("prompt_settings", stored)
                profile_path = prompt_profile_path(
                    profile_root, server.DEFAULT_PROMPT_USER
                )
                profile = json.loads(profile_path.read_text(encoding="utf-8"))
                self.assertEqual(profile["overrides"], {})

    def test_prompt_settings_partial_save_preserves_existing_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            config_path.write_text("{}", encoding="utf-8")
            profile_root = Path(temp_dir) / "profiles"
            with patch.object(server, "CONFIG_PATH", config_path), \
                    patch.object(server, "PROMPT_PROFILE_ROOT", profile_root):
                server.save_prompt_settings({
                    "modes": {**server.BUILTIN_MODE_TEMPLATES, "agent": "已有 Agent 覆盖"},
                    "styles": {**server.BUILTIN_STYLE_TEMPLATES, "detailed": "已有详细覆盖"},
                    "general_preferences": "已有偏好",
                    "defaults": {
                        "mode": "agent",
                        "style": "detailed",
                        "output_structure": ["结论", "证据"],
                    },
                })
                payload = server.save_prompt_settings({"modes": {"quick": "新的快速覆盖"}})

            self.assertEqual(payload["effective"]["modes"]["agent"], "已有 Agent 覆盖")
            self.assertEqual(payload["effective"]["styles"]["detailed"], "已有详细覆盖")
            self.assertEqual(payload["effective"]["general_preferences"], "已有偏好")
            self.assertEqual(payload["effective"]["defaults"]["mode"], "agent")
            self.assertEqual(payload["sources"]["modes"]["agent"], "custom")
            self.assertEqual(payload["sources"]["modes"]["structured"], "builtin")

    def test_prompt_settings_reject_invalid_structure_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            original = json.dumps({"bridges": {"fixture": {"adapter": "codex"}}})
            config_path.write_text(original, encoding="utf-8")
            with patch.object(server, "CONFIG_PATH", config_path):
                with self.assertRaisesRegex(ValueError, "output_structure"):
                    server.save_prompt_settings({
                        "defaults": {"output_structure": {"bad": "shape"}},
                    })
            self.assertEqual(config_path.read_text(encoding="utf-8"), original)

    def test_prompt_settings_atomic_write_failure_keeps_existing_config(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            original = json.dumps({"bridges": {"fixture": {"adapter": "codex"}}})
            config_path.write_text(original, encoding="utf-8")
            profile_root = Path(temp_dir) / "profiles"
            with patch.object(server, "CONFIG_PATH", config_path), \
                    patch.object(server, "PROMPT_PROFILE_ROOT", profile_root), \
                    patch.object(server.os, "replace", side_effect=OSError("disk full")):
                with self.assertRaisesRegex(RuntimeError, "无法写入用户提示词配置"):
                    server.save_prompt_settings({
                        "modes": {"quick": "不会写入"},
                    })
            self.assertEqual(config_path.read_text(encoding="utf-8"), original)
            self.assertFalse(
                prompt_profile_path(profile_root, server.DEFAULT_PROMPT_USER).exists()
            )

    def test_review_mode_is_builtin_allowed_and_composed(self) -> None:
        self.assertIn("review", server.BUILTIN_MODE_TEMPLATES)
        self.assertIn("review", server.ALLOWED_MODES)
        prompt = server.build_request_prompt(
            "审查这次改动", "review", "diff: fixture"
        )
        self.assertIn("code-review request", prompt)
        self.assertIn("missing tests", prompt)

    def test_prompt_user_profiles_are_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            config_path.write_text("{}", encoding="utf-8")
            profile_root = Path(temp_dir) / "profiles"
            with (
                patch.object(server, "CONFIG_PATH", config_path),
                patch.object(server, "PROMPT_PROFILE_ROOT", profile_root),
            ):
                alice = server.save_prompt_settings(
                    {"modes": {"quick": "Alice 模式"}}, "alice@example.com"
                )
                bob = server.save_prompt_settings(
                    {"modes": {"quick": "Bob 模式"}}, "bob"
                )
                alice_reloaded = server.load_prompt_settings("alice@example.com")
                bob_reloaded = server.load_prompt_settings("bob")
            self.assertEqual(alice["effective"]["modes"]["quick"], "Alice 模式")
            self.assertEqual(bob["effective"]["modes"]["quick"], "Bob 模式")
            self.assertEqual(
                alice_reloaded["effective"]["modes"]["quick"], "Alice 模式"
            )
            self.assertEqual(bob_reloaded["effective"]["modes"]["quick"], "Bob 模式")

    def test_prompt_user_identity_precedence_and_validation(self) -> None:
        self.assertEqual(
            server.resolve_prompt_user(
                {"X-Prompt-Sidecar-User": "header-user"},
                {"user": ["query-user"]},
            ),
            "header-user",
        )
        self.assertEqual(server.resolve_prompt_user({}, {"user": ["query-user"]}), "query-user")
        self.assertEqual(server.resolve_prompt_user({}, {}), "local")
        with self.assertRaisesRegex(ValueError, "user must be"):
            server.resolve_prompt_user({}, {"user": ["../private"]})

    def test_prompt_export_import_round_trip_uses_versioned_schema(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            config_path.write_text("{}", encoding="utf-8")
            profile_root = Path(temp_dir) / "profiles"
            with (
                patch.object(server, "CONFIG_PATH", config_path),
                patch.object(server, "PROMPT_PROFILE_ROOT", profile_root),
            ):
                server.save_prompt_settings(
                    {
                        "modes": {"review": "Alice 审查模式"},
                        "general_preferences": "保留审查证据",
                    },
                    "alice",
                )
                document = server.export_prompt_settings("alice")
                imported = server.import_prompt_settings(document, "bob")
            self.assertEqual(document["schema"], "prompt-sidecar.prompt-settings")
            self.assertEqual(document["schema_version"], 1)
            self.assertEqual(imported["effective"]["modes"]["review"], "Alice 审查模式")
            self.assertEqual(imported["user_id"], "bob")
            self.assertNotIn("exported_at", imported)

    def test_prompt_import_rejects_unsupported_schema_and_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            profile_root = Path(temp_dir) / "profiles"
            with patch.object(server, "PROMPT_PROFILE_ROOT", profile_root):
                with self.assertRaisesRegex(ValueError, "schema_version"):
                    server.import_prompt_settings(
                        {
                            "schema": "prompt-sidecar.prompt-settings",
                            "schema_version": 99,
                            "overrides": {},
                        },
                        "alice",
                    )
                with self.assertRaisesRegex(ValueError, "不支持的配置项"):
                    server.import_prompt_settings(
                        {
                            "schema": "prompt-sidecar.prompt-settings",
                            "schema_version": 1,
                            "overrides": {"unexpected": True},
                        },
                        "alice",
                    )

    def test_local_legacy_prompt_settings_are_read_until_profile_is_saved(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            config_path.write_text(
                json.dumps({"prompt_settings": {"overrides": {"modes": {"quick": "旧配置"}}}}),
                encoding="utf-8",
            )
            profile_root = Path(temp_dir) / "profiles"
            with (
                patch.object(server, "CONFIG_PATH", config_path),
                patch.object(server, "PROMPT_PROFILE_ROOT", profile_root),
            ):
                loaded = server.load_prompt_settings()
                written = server.save_prompt_settings(
                    {"modes": {"quick": "新配置"}}
                )
            self.assertEqual(loaded["effective"]["modes"]["quick"], "旧配置")
            self.assertEqual(written["effective"]["modes"]["quick"], "新配置")

    def test_agent_prompt_uses_generic_agent_execution_contract(self) -> None:
        prompt = server.build_request_prompt("完成这个事项", "agent", "USER: context")

        for phrase in (
            "Agent 执行协议",
            "当前执行 Agent 是任务总指挥",
            "当前运行时实际提供的规划、任务拆分、委派、子 Agent 和独立会话能力",
            "可并行的子任务",
            "统一决策、合并结果",
            "持续执行，直到完成条件满足",
            "验证失败时",
            "只有以下情况才请求人类决策",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, prompt)

        self.assertNotIn("Codex", prompt)
        self.assertNotIn("Planner", prompt)
        self.assertNotIn("Agent Team", prompt)
        self.assertNotIn("Subagent", prompt)

    def test_agent_practices_are_visible_in_defaults_and_only_sent_in_agent_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with (
                patch.object(server, "CONFIG_PATH", root / "config.json"),
                patch.object(server, "PROMPT_PROFILE_ROOT", root / "profiles"),
            ):
                settings = server.prompt_config_payload()
                template = settings["effective"]["modes"]["agent"]
                prompt = server.build_request_prompt("完成当前功能", "agent", "项目上下文")
                for phrase in (
                    "先审后开工",
                    "不继承主 Agent 的历史对话",
                    "对抗性多维度评审",
                    "无法进行独立评审",
                    "非卡点自动推进",
                    "同一阻塞最多进行 5 次有效自主尝试",
                    "不必试满 5 次",
                    "核心功能 100% 达成",
                    "无明显卡顿",
                    "可直接交付测试",
                    "不得虚构性能指标或验证结果",
                ):
                    with self.subTest(phrase=phrase):
                        self.assertIn(phrase, template)
                        self.assertIn(phrase, prompt)
                self.assertEqual(settings["sources"]["modes"]["agent"], "builtin")
                for mode in ("quick", "structured", "system", "review"):
                    with self.subTest(mode=mode):
                        other = server.build_request_prompt("完成当前功能", mode, "项目上下文")
                        self.assertNotIn("同一阻塞最多进行 5 次有效自主尝试", other)
                        self.assertNotIn("先审后开工", other)

    def test_agent_practices_remain_editable_without_overwriting_user_rules(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with (
                patch.object(server, "CONFIG_PATH", root / "config.json"),
                patch.object(server, "PROMPT_PROFILE_ROOT", root / "profiles"),
            ):
                server.save_prompt_settings({"modes": {"agent": "用户自定义 Agent 规则"}})
                prompt = server.build_request_prompt("完成当前功能", "agent", "项目上下文")
                self.assertIn("用户自定义 Agent 规则", prompt)
                self.assertIn("Agent 执行协议", prompt)
                self.assertNotIn("同一阻塞最多进行 5 次有效自主尝试", prompt)
                self.assertNotIn("先审后开工", prompt)

    def test_agent_prompt_stays_generic_with_saved_profile_and_legacy_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config_path = root / "sidecar.config.json"
            profile_root = root / "profiles"
            config_path.write_text(
                json.dumps({
                    "prompt_settings": {
                        "overrides": {"modes": {"agent": "旧配置 Agent 规则"}},
                    },
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            with (
                patch.object(server, "CONFIG_PATH", config_path),
                patch.object(server, "PROMPT_PROFILE_ROOT", profile_root),
            ):
                legacy_prompt = server.build_request_prompt("任务", "agent", "上下文")
                server.save_prompt_settings({"modes": {"agent": "用户 Agent 规则"}})
                profile_prompt = server.build_request_prompt("任务", "agent", "上下文")
                payload = server.prompt_config_payload()

        self.assertIn("旧配置 Agent 规则", legacy_prompt)
        self.assertIn("用户 Agent 规则", profile_prompt)
        self.assertIn("Agent 执行协议", profile_prompt)
        self.assertNotIn("Codex", legacy_prompt)
        self.assertNotIn("Codex", profile_prompt)
        self.assertNotIn("Codex", payload["effective"]["modes"]["agent"])

    def test_continuation_prompt_does_not_block_ordinary_decisions(self) -> None:
        prompt = server.render_continuation_prompt(
            {
                "status": "needs_user_decision",
                "decision_type": "ordinary_implementation",
                "task_goal": "完成当前功能",
                "completed": [],
                "evidence": [],
                "pending": ["选择实现方式"],
                "blockers": [],
                "completion_criteria": ["功能通过验证"],
                "needs_user_confirmation": ["选择实现方式"],
                "clarifying_questions": ["选择实现方式"],
                "out_of_scope_suggestions": [],
            },
            {"title": "继续实现", "scope": ["完成剩余代码"]},
        )

        self.assertIn("当前状态：\nin_progress", prompt)
        self.assertNotIn("先暂停主变更", prompt)
        self.assertIn("普通实现决策由主 Agent 自主选择", prompt)
        self.assertIn("Agent 执行协议", prompt)
        self.assertNotIn("Codex", prompt)

    def test_agent_result_is_not_modified_after_model_response(self) -> None:
        result = server.ensure_agent_prompt_result("任务提示", "agent")

        self.assertEqual(result, "任务提示")
        self.assertEqual(server.ensure_agent_prompt_result("任务提示", "quick"), "任务提示")

    def test_request_path_without_query(self) -> None:
        self.assertEqual(
            server.request_path_without_query("/api/context?session_id=secret"),
            "/api/context",
        )
        self.assertEqual(server.request_path_without_query("?session_id=secret"), "/")

    def test_parse_response_text(self) -> None:
        data = {
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "polished prompt"}],
                }
            ]
        }
        self.assertEqual(server.parse_response_text(data), "polished prompt")

    def test_context_packet_with_temp_transcript(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "rollout-test.jsonl"
            record = {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "remember this"}],
                },
            }
            path.write_text(json.dumps(record), encoding="utf-8")
            packet = server.build_context_packet(path=path)
            self.assertTrue(packet["available"])
            self.assertIn("remember this", packet["context"])

    def _make_thread_db(self, root: Path, session_id: str, rollout_path: Path) -> Path:
        import sqlite3

        db_path = root / "state_5.sqlite"
        connection = sqlite3.connect(db_path)
        connection.execute(
            "CREATE TABLE threads ("
            "id TEXT PRIMARY KEY, name TEXT, title TEXT, cwd TEXT, rollout_path TEXT, "
            "updated_at INTEGER, recency_at INTEGER, archived INTEGER)"
        )
        connection.execute(
            "INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, "Displayed thread", "First user message", "/tmp/project", str(rollout_path), 100, 100, 0),
        )
        connection.commit()
        connection.close()
        return db_path

    def test_explicit_session_binding_uses_thread_id(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            transcript = root / "rollout-test.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": "session-bound context"}],
                        },
                    }
                ),
                encoding="utf-8",
            )
            db_path = self._make_thread_db(root, "session-a", transcript)
            packet = server.build_context_packet(
                session_id="session-a",
                db_path=db_path,
                global_state_path=root / "missing-global-state.json",
            )
            self.assertTrue(packet["available"])
            self.assertEqual(packet["session_id"], "session-a")
            self.assertEqual(packet["binding_method"], "url-explicit")
            self.assertIn("session-bound context", packet["context"])

    def test_right_panel_route_binding(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            transcript = root / "rollout-test.jsonl"
            transcript.write_text(
                json.dumps(
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": "route-bound context"}],
                        },
                    }
                ),
                encoding="utf-8",
            )
            db_path = self._make_thread_db(root, "session-route", transcript)
            global_state = root / "global-state.json"
            global_state.write_text(
                json.dumps(
                    {
                        "electron-persisted-atom-state": {
                            "thread-tab-routes-v1:session-route": {
                                "routes": [
                                    {
                                        "kind": "browser",
                                        "tabId": "browser-use:test",
                                        "params": {"restoreUrl": "http://127.0.0.1:9876/"},
                                    }
                                ],
                                "topology": {
                                    "right": {
                                        "open": True,
                                        "tabIds": ["browser-use:test"],
                                    }
                                },
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            bound_id, matches = server.resolve_route_binding(global_state)
            self.assertEqual(bound_id, "session-route")
            self.assertEqual(matches, ["session-route"])
            packet = server.build_context_packet(
                db_path=db_path,
                global_state_path=global_state,
            )
            self.assertEqual(packet["binding_method"], "right-panel-route")
            self.assertEqual(packet["session_id"], "session-route")
            self.assertIn("route-bound context", packet["context"])

    def test_ambiguous_route_binding_requires_selection(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            global_state = root / "global-state.json"
            global_state.write_text(
                json.dumps(
                    {
                        "electron-persisted-atom-state": {
                            "thread-tab-routes-v1:a": {
                                "routes": [
                                    {
                                        "kind": "browser",
                                        "tabId": "tab-a",
                                        "params": {"restoreUrl": "http://127.0.0.1:9876/"},
                                    }
                                ],
                                "topology": {"right": {"open": True, "tabIds": ["tab-a"]}},
                            },
                            "thread-tab-routes-v1:b": {
                                "routes": [
                                    {
                                        "kind": "browser",
                                        "tabId": "tab-b",
                                        "params": {"restoreUrl": "http://127.0.0.1:9876/"},
                                    }
                                ],
                                "topology": {"right": {"open": True, "tabIds": ["tab-b"]}},
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )
            bound_id, matches = server.resolve_route_binding(global_state)
            self.assertIsNone(bound_id)
            self.assertEqual(matches, ["a", "b"])


    def test_frontend_auto_copy_is_opt_in(self) -> None:
        app_js = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
        index_html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
        auto_copy_input = '<input id="auto-copy" type="checkbox">'
        self.assertIn(auto_copy_input, index_html)
        self.assertNotIn('<input id="auto-copy" type="checkbox" checked>', index_html)
        self.assertIn('const autoCopy = $("#auto-copy").checked;', app_js)
        self.assertIn('const copied = autoCopy ? await copyResult({ silent: true }) : false;', app_js)
        self.assertIn("navigator.clipboard.writeText", app_js)
        self.assertIn('copyButton.addEventListener("click"', app_js)



    def test_parse_queue_output(self) -> None:
        output = "Queued message queue-test-id for thread test."
        self.assertEqual(server.parse_queue_output(output), "queue-test-id")

    def test_send_queued_message_uses_explicit_session(self) -> None:
        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="Queued message queue-1 for thread session-a.\n",
            stderr="",
        )
        with patch("server.CODEX_BIN", "codex-test"):
            with patch("server.query_thread", return_value={"session_id": "session-a"}):
                with patch("server.subprocess.run", return_value=completed) as run:
                    result = server.send_queued_message("session-a", "polished result")
        command = run.call_args.args[0]
        self.assertEqual(command[:4], ["codex-test", "queue", "--thread", "session-a"])
        self.assertEqual(command[4], "--message=polished result")
        self.assertEqual(result["queue_id"], "queue-1")

    def test_send_queued_message_resumes_persistent_worker_session(self) -> None:
        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout="Queued message queue-worker for thread worker-a.\n",
            stderr="",
        )
        with patch("server.CODEX_BIN", "codex-test"):
            with patch("server.query_thread", return_value={"session_id": "worker-a"}):
                with patch("server.ensure_codex_app_server_daemon") as daemon:
                    with patch("server.subprocess.run", return_value=completed) as run:
                        result = server.send_queued_message(
                            "worker-a", "worker task", resume=True,
                        )
        daemon.assert_called_once()
        command = run.call_args.args[0]
        self.assertEqual(command[:4], ["codex-test", "queue", "--thread", "worker-a"])
        self.assertEqual(command[-1], "--resume")
        self.assertTrue(result["resumed"])

    def test_send_queued_message_reads_client_id_before_queue_is_consumed(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            home = Path(temp_dir)
            queue_db = home / "queue_1.sqlite"
            connection = sqlite3.connect(queue_db)
            connection.execute("CREATE TABLE queued_items (id TEXT PRIMARY KEY, payload_json TEXT)")
            connection.execute(
                "INSERT INTO queued_items VALUES (?, ?)",
                ("queue-one", json.dumps({"UserInput": {"client_id": "client-one"}})),
            )
            connection.commit()
            connection.close()
            completed = subprocess.CompletedProcess(
                args=[], returncode=0,
                stdout="Queued message queue-one for thread session-a.\n", stderr="",
            )
            with patch("server.CODEX_BIN", "codex-test"):
                with patch("server.query_thread", return_value={"session_id": "session-a"}):
                    with patch("server.subprocess.run", return_value=completed):
                        result = server.send_queued_message(
                            "session-a", "task", codex_home=home,
                        )
        self.assertEqual(result["queue_id"], "queue-one")
        self.assertEqual(result["client_user_message_id"], "client-one")

    def test_frontend_send_contract(self) -> None:
        app_js = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
        self.assertIn('fetchJson(promptApiUrl("/api/send")', app_js)
        self.assertIn('sendButton.addEventListener("click", sendToCurrentSession)', app_js)
        self.assertIn('copyButton.addEventListener("click"', app_js)

    def test_frontend_turn_continuation_contract(self) -> None:
        app_js = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
        index_html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('id="continue-button"', index_html)
        self.assertIn('id="next-step-analyze"', index_html)
        self.assertIn('id="next-step-panel"', index_html)
        self.assertIn('id="send-button"', index_html)
        self.assertNotIn('id="next-step-send"', index_html)
        self.assertIn('sendButton.addEventListener("click", sendToCurrentSession)', app_js)

    def test_frontend_empty_state_explains_prompt_flow(self) -> None:
        index_html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
        project_root = Path(__file__).resolve().parents[1]
        self.assertIn('class="prompt-flow-illustration"', index_html)
        self.assertIn('src="./prompt-flow.svg"', index_html)
        styles_css = (project_root / "frontend" / "styles.css").read_text(encoding="utf-8")
        self.assertIn(".prompt-flow-illustration img", styles_css)
        self.assertIn("max-width:100%", styles_css)
        self.assertIn("把草稿变成可发送的提示词", index_html)
        self.assertIn("输入左侧草稿，Sidecar 会结合当前会话上下文进行理解和润色。", index_html)
        self.assertTrue((project_root / "frontend" / "prompt-flow.svg").is_file())

    def test_frontend_next_step_shares_the_output_editor(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        index_html = (project_root / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="analysis-panel"', index_html)
        self.assertIn('id="result"', index_html)
        self.assertNotIn('id="next-step-text"', index_html)
        self.assertLess(index_html.index('>OUTPUT<'), index_html.index('id="next-step-panel"'))
        self.assertIn("Enter 换行 · ⌘ / Ctrl + Enter 润色", index_html)

    def test_frontend_plan_graph_asset_is_served(self) -> None:
        root = Path(__file__).resolve().parents[1]
        asset = root / "frontend" / "modules" / "plan_graph.js"
        source = (root / "backend" / "http_transport.py").read_text(encoding="utf-8")
        self.assertTrue(asset.is_file())
        self.assertIn('"modules/plan_graph.js"', source)

    def test_frontend_declares_brand_favicon(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        index_html = (project_root / "frontend" / "index.html").read_text(encoding="utf-8")
        favicon = project_root / "frontend" / "favicon.svg"
        self.assertIn('<link rel="icon" href="./favicon.svg" type="image/svg+xml">', index_html)
        self.assertTrue(favicon.is_file())
        self.assertIn("Prompt Sidecar", favicon.read_text(encoding="utf-8"))


    def test_output_contract_normalization(self) -> None:
        self.assertEqual(
            server.normalize_output_structure("结论，变更, 验证"),
            ["结论", "变更", "验证"],
        )
        self.assertEqual(
            server.normalize_output_structure([]),
            ["结论", "变更", "验证", "限制", "下一步"],
        )

    def test_next_step_reports_insufficient_context_without_guessing(self) -> None:
        result = server.generate_next_step(
            source="codex",
            session_id="session-1",
            context_packet={"context": "", "messages": []},
        )
        self.assertEqual(result["status"], "insufficient_context")
        self.assertTrue(result["missing"])
        self.assertEqual(result["final_prompt"], "")

    def test_next_step_normalizes_recommendation_and_renders_prompt(self) -> None:
        model_result = {
            "status": "in_progress",
            "task_goal": "让用户按项目和状态筛选 session",
            "completed": [{"item": "筛选逻辑已实现", "evidence": "相关单测通过"}],
            "evidence": ["前端筛选交互已接入"],
            "pending": ["验证空结果和刷新后的状态保持"],
            "blockers": [],
            "recommended_next_step": {
                "title": "完成会话筛选验证",
                "scope": ["项目筛选", "状态筛选", "空结果", "刷新后的状态保持"],
                "reason": "原任务还有明确的验证事项",
                "expected_output": ["验证报告"],
                "verification": ["运行相关测试", "手动操作四个场景"],
                "completion_criteria": ["四个场景均可操作", "测试通过"],
                "limitations": ["不要扩大功能范围"],
            },
            "alternatives": [
                {"title": "先补充筛选测试", "scope": ["补充缺失测试"]},
                {"title": "检查刷新状态实现", "scope": ["检查状态保持"]},
                {"title": "范围外建议不应出现为第三项", "scope": ["忽略"]},
            ],
            "out_of_scope_suggestions": ["考虑跨 session 任务看板"],
        }
        with patch(
            "server.call_model",
            return_value=json.dumps(model_result, ensure_ascii=False),
        ) as call_model:
            result = server.generate_next_step(
                source="codex",
                session_id="session-1",
                context_packet={
                    "context": "USER: 让用户按项目和状态筛选 session\nASSISTANT: 逻辑已实现",
                    "messages": [
                        {"role": "user", "text": "让用户按项目和状态筛选 session"},
                        {"role": "assistant", "text": "逻辑已实现"},
                    ],
                },
            )
        self.assertEqual(result["status"], "in_progress")
        self.assertEqual(len(result["alternatives"]), 2)
        self.assertIn("当前目标", result["final_prompt"])
        self.assertIn("本轮工作范围", result["final_prompt"])
        self.assertIn("完成条件", result["final_prompt"])
        self.assertIn("不要扩大功能范围", result["final_prompt"])
        self.assertIn("运行相关测试", result["final_prompt"])
        self.assertEqual(len(result["recommendations"]), 3)
        analyzer_prompt = call_model.call_args.args[0]
        self.assertIn("AGENT_EXECUTION_PROTOCOL", analyzer_prompt)
        self.assertNotIn("Codex", analyzer_prompt)
        self.assertNotIn("Codex", result["final_prompt"])

    def test_next_step_waits_for_user_decision_and_preserves_out_of_scope(self) -> None:
        model_result = {
            "status": "needs_user_decision",
            "task_goal": "确定迁移方案",
            "completed": [],
            "pending": ["选择迁移策略"],
            "blockers": ["两种策略的风险不同"],
            "clarifying_questions": ["请选择保守迁移还是快速迁移。"],
            "recommended_next_step": {
                "title": "先确认迁移策略",
                "scope": ["回答迁移策略问题"],
                "completion_criteria": ["用户确认策略"],
            },
            "out_of_scope_suggestions": ["建立长期任务看板"],
        }
        with patch("server.call_model", return_value=json.dumps(model_result)):
            result = server.generate_next_step(
                source="codex",
                session_id="session-1",
                context_packet={"context": "USER: 迁移数据\nASSISTANT: 需要选择方案", "messages": []},
            )
        self.assertEqual(result["status"], "needs_user_decision")
        self.assertIn("先暂停主变更", result["final_prompt"])
        self.assertIn("请选择保守迁移还是快速迁移。", result["final_prompt"])
        self.assertIn("建立长期任务看板", result["final_prompt"])

    def test_next_step_completed_task_recommends_verification(self) -> None:
        model_result = {
            "status": "completed",
            "task_goal": "完成日志表格改造",
            "completed": [{"item": "表格改造完成", "evidence": "构建通过"}],
            "evidence": ["构建通过"],
            "pending": [],
            "recommended_next_step": {
                "title": "确认交付结果",
                "scope": ["复核最终页面"],
                "verification": ["运行最终构建"],
                "completion_criteria": ["确认页面符合原需求"],
            },
        }
        with patch("server.call_model", return_value=json.dumps(model_result)):
            result = server.generate_next_step(
                source="codex",
                session_id="session-1",
                context_packet={"context": "USER: 改造日志\nASSISTANT: 已完成", "messages": []},
            )
        self.assertEqual(result["status"], "completed")
        self.assertIn("构建通过", result["final_prompt"])
        self.assertIn("运行最终构建", result["final_prompt"])

    def test_frontend_output_rule_fields(self) -> None:
        root = Path(__file__).resolve().parents[1]
        app_js = (root / "frontend" / "app.js").read_text(encoding="utf-8")
        index_html = (root / "frontend" / "index.html").read_text(encoding="utf-8")
        styles_css = (root / "frontend" / "styles.css").read_text(encoding="utf-8")
        self.assertIn("output_style: state.outputStyle", app_js)
        self.assertIn("output_structure: state.outputStructure", app_js)
        self.assertIn('id="output-style"', index_html)
        self.assertIn('id="output-structure"', index_html)
        self.assertIn("#prompt-config-status { color:var(--muted);", styles_css)
        self.assertNotIn("新增自定义覆盖", index_html)
        self.assertIn('data-mode="review"', index_html)
        self.assertIn('id="prompt-config-user"', index_html)
        self.assertIn('id="prompt-config-export"', index_html)
        self.assertIn('id="prompt-config-import"', index_html)



class ClaudeDesktopBridgeTests(unittest.TestCase):
    def _write_session(self, root: Path, name: str, payload) -> Path:
        folder = root / name
        folder.mkdir(parents=True)
        path = folder / f"{name}.json"
        path.write_text(
            payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        return path

    def test_lists_flat_and_nested_session_shapes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_session(
                root,
                "flat",
                {
                    "id": "flat-id",
                    "title": "扁平会话",
                    "workingDirectory": "/tmp/flat-proj",
                    "updatedAt": "2026-11-20T10:00:00.000Z",
                    "messages": [
                        {"role": "user", "content": "改一下侧边面板"},
                        {"role": "assistant", "content": [{"type": "text", "text": "好的"}]},
                    ],
                },
            )
            self._write_session(
                root,
                "nested",
                {
                    "conversation": {
                        "title": "嵌套会话",
                        "cwd": "/tmp/nested-proj",
                        "messages": [
                            {"sender": "human", "message": "继续实现"},
                            {"sender": "ai", "message": "已实现"},
                        ],
                    },
                    "lastModified": 1763700000000,
                },
            )
            self._write_session(root, "broken", "not json at all")
            sessions = server.list_claude_desktop_sessions(10, sessions_root=root)
        ids = {session["session_id"] for session in sessions}
        self.assertEqual(ids, {"flat-id", "nested"})
        flat = next(session for session in sessions if session["session_id"] == "flat-id")
        self.assertEqual(flat["source"], "claude_desktop")
        self.assertEqual(flat["title"], "扁平会话")
        self.assertEqual(flat["cwd"], "/tmp/flat-proj")
        # Recency takes the newer of the file mtime and the record timestamp.
        self.assertGreaterEqual(flat["recency_at"], 1763632800)

    def test_jsonl_records_without_headings_still_list_and_read_context(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            folder = root / "jsonl"
            folder.mkdir(parents=True)
            session_id = "jsonl-session"
            (folder / f"{session_id}.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps({"type": "meta", "sessionId": session_id, "cwd": "/tmp/jsonl-proj"}),
                        json.dumps({"role": "user", "content": "请润色这句话"}, ensure_ascii=False),
                        json.dumps({"role": "assistant", "content": "已润色"}, ensure_ascii=False),
                    ]
                ),
                encoding="utf-8",
            )
            sessions = server.list_claude_desktop_sessions(10, sessions_root=root)
            packet = server.build_claude_desktop_context_packet(session_id, sessions_root=root)
        self.assertEqual([session["session_id"] for session in sessions], [session_id])
        self.assertEqual(packet["source"], "claude_desktop")
        self.assertTrue(packet["available"])
        self.assertIn("请润色这句话", packet["context"])
        self.assertEqual(packet["message_count"], 2)

    def test_bridge_is_read_only_and_reports_health_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_session(root, "one", {"id": "one-id", "title": "会话一"})
            bridge = server.ClaudeDesktopBridge({"sessions_root": str(root)})
            self.assertEqual(bridge.source, "claude_desktop")
            self.assertTrue(bridge.health()["available"])
            capabilities = bridge.capabilities()
            self.assertTrue(capabilities["list_sessions"])
            self.assertFalse(capabilities["send"])
            self.assertEqual(capabilities["send_modes"], [])
            sessions = bridge.list_sessions(5)
            self.assertEqual(sessions[0]["source"], "claude_desktop")
            packet = bridge.build_context_packet(None)
            self.assertTrue(packet["requires_binding"])
            with self.assertRaisesRegex(ValueError, "只读"):
                bridge.send(bridge_request("claude_desktop", "one-id", "hi"))
        missing = server.ClaudeDesktopBridge({"sessions_root": "/nonexistent-claude-desktop"})
        self.assertFalse(missing.health()["available"])
        self.assertEqual(missing.list_sessions(5), [])

    def test_writable_bridge_declares_queue_send(self) -> None:
        bridge = server.ClaudeDesktopBridge({"read_only": False})
        capabilities = bridge.capabilities()
        self.assertTrue(capabilities["send"])
        self.assertEqual(capabilities["send_modes"], ["queue"])

    def test_desktop_send_types_the_prompt_and_returns_delivery_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_session(root, "one", {"id": "one-id", "title": "会话一"})
            calls = []

            def fake_run(command, **kwargs):
                calls.append((command, kwargs))
                return subprocess.CompletedProcess(
                    args=command, returncode=0, stdout="会话一", stderr=""
                )

            with patch("server.shutil.which", return_value="/usr/bin/osascript"):
                result = server.send_claude_desktop_message(
                    "one-id",
                    '带"引号"的消息',
                    sessions_root=root,
                    app_name="Claude",
                    runner=fake_run,
                )
            command, kwargs = calls[0]
            self.assertEqual(command[0], "/usr/bin/osascript")
            script = command[2]
            self.assertIn('tell application "Claude" to activate', script)
            self.assertIn('keystroke "v" using command down', script)
            # Quotes in the prompt must be escaped, not break the script literal.
            self.assertIn('带\\"引号\\"的消息', script)
            # Default is fill-only: no Return, so nothing is submitted unreviewed.
            self.assertNotIn("key code 36", script)
            self.assertNotIn('keystroke "a"', script)
            self.assertEqual(kwargs["timeout"], 30.0)
            self.assertEqual(kwargs["check"], False)
            self.assertTrue(result["accepted"])
            self.assertEqual(result["mode"], "queue")
            self.assertEqual(result["delivery"], "desktop-prompt-filled")
            self.assertEqual(result["stop_reason"], "awaiting_manual_submit")

    def test_desktop_send_can_submit_when_explicitly_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_session(root, "one", {"id": "one-id", "title": "会话一"})
            captured = {}

            def fake_run(command, **kwargs):
                captured["script"] = command[2]
                return subprocess.CompletedProcess(
                    args=command, returncode=0, stdout="会话一", stderr=""
                )

            with patch("server.shutil.which", return_value="/usr/bin/osascript"):
                result = server.send_claude_desktop_message(
                    "one-id", "hi", sessions_root=root, auto_submit=True,
                    runner=fake_run,
                )
            self.assertIn("key code 36", captured["script"])
            self.assertEqual(result["delivery"], "desktop-ui-automation")
            self.assertEqual(result["stop_reason"], "")

    def test_desktop_send_reports_accessibility_permission_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_session(root, "one", {"id": "one-id", "title": "会话一"})

            def fake_run(command, **kwargs):
                return subprocess.CompletedProcess(
                    args=command, returncode=1, stdout="",
                    stderr="osascript is not allowed assistive access. (1743)",
                )

            with patch("server.shutil.which", return_value="/usr/bin/osascript"):
                with self.assertRaisesRegex(server.BridgeAuthError, "辅助功能权限"):
                    server.send_claude_desktop_message(
                        "one-id", "hi", sessions_root=root, runner=fake_run,
                    )

    def test_desktop_send_rejects_unknown_session_without_touching_the_app(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            called = []
            with patch("server.shutil.which", return_value="/usr/bin/osascript"):
                with self.assertRaisesRegex(ValueError, "会话文件不存在"):
                    server.send_claude_desktop_message(
                        "missing-id", "hi", sessions_root=root,
                        runner=lambda *a, **k: called.append(a),
                    )
            self.assertEqual(called, [])

    def test_desktop_send_refuses_without_osascript(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_session(root, "one", {"id": "one-id", "title": "会话一"})
            with patch("server.shutil.which", return_value=None):
                with patch.object(server.sys, "platform", "linux"):
                    with self.assertRaises(server.BridgeUnavailableError):
                        server.send_claude_desktop_message(
                            "one-id", "hi", sessions_root=root,
                        )

    def test_bridge_send_rejects_steer_and_forwards_queue(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_session(root, "one", {"id": "one-id", "title": "会话一"})
            bridge = server.ClaudeDesktopBridge(
                {"read_only": False, "sessions_root": str(root)},
            )
            with patch(
                "server.send_claude_desktop_message",
                return_value={"accepted": True, "mode": "queue"},
            ) as mocked:
                bridge.send(bridge_request("claude_desktop", "one-id", "继续"))
            mocked.assert_called_once()
            self.assertEqual(mocked.call_args.kwargs["sessions_root"], root)
            with self.assertRaisesRegex(ValueError, "queue"):
                bridge.send(
                    bridge_request("claude_desktop", "one-id", "继续", mode="steer")
                )


class ClaudeInboxSocketTests(unittest.TestCase):
    """The no-permission delivery path: hook registry + Unix domain socket."""

    def _short_socket_path(self) -> Path:
        # AF_UNIX paths are limited on macOS; only the socket bypasses the test TMPDIR.
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix="ps-sock-", dir="/tmp"))
        return Path(folder) / "inbox.sock"

    def _serve_once(self, socket_path: Path, replies: bytes = b'{"ok":true}\n'):
        import socket as socket_module
        import threading

        received: list[str] = []
        ready = threading.Event()

        def serve():
            server_socket = socket_module.socket(socket_module.AF_UNIX, socket_module.SOCK_STREAM)
            server_socket.bind(str(socket_path))
            server_socket.listen(1)
            ready.set()
            conn, _ = server_socket.accept()
            buffer = b""
            with conn:
                while b"\n" not in buffer:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buffer += chunk
                received.append(buffer.decode())
                if replies:
                    conn.sendall(replies)
            server_socket.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        ready.wait(5)
        return received, thread

    def test_hook_registers_socket_and_never_persists_the_token(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            work = Path(temp_dir)
            registry = work / "claude-sessions.json"
            socket_path = work / "inbox.sock"
            env = {
                **os.environ,
                "CLAUDE_CODE_MESSAGING_SOCKET": str(socket_path),
                "CLAUDE_CODE_MESSAGING_TOKEN": "secret-token-value",
                "PROMPT_SIDECAR_CLAUDE_REGISTRY": str(registry),
            }
            hook = (
                Path(__file__).resolve().parents[1]
                / "claude-plugin" / "prompt-sidecar-inbox" / "scripts" / "register_session.py"
            )
            completed = subprocess.run(
                [sys.executable, str(hook), "--event", "SessionStart"],
                input=json.dumps({
                    "session_id": "sess-1",
                    "cwd": "/tmp/project",
                    "transcript_path": "/tmp/t.jsonl",
                }),
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            payload = json.loads(registry.read_text(encoding="utf-8"))
            entry = payload["sessions"]["sess-1"]
            self.assertEqual(entry["socket"], str(socket_path))
            self.assertEqual(entry["cwd"], "/tmp/project")
            self.assertTrue(entry["has_token"])
            # Message-sending authority must not land in a readable file.
            self.assertNotIn("secret-token-value", registry.read_text(encoding="utf-8"))

            subprocess.run(
                [sys.executable, str(hook), "--event", "SessionEnd"],
                input=json.dumps({"session_id": "sess-1"}),
                text=True,
                capture_output=True,
                env=env,
                check=False,
            )
            after = json.loads(registry.read_text(encoding="utf-8"))
            self.assertEqual(after["sessions"], {})

    def test_socket_delivery_sends_one_json_line_and_reads_ack(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            work = Path(temp_dir)
            socket_path = self._short_socket_path()
            registry = work / "claude-sessions.json"
            registry.write_text(
                json.dumps({"version": 1, "sessions": {"sess-1": {"socket": str(socket_path)}}}),
                encoding="utf-8",
            )
            received, thread = self._serve_once(socket_path)
            result = server.send_claude_socket_message(
                "sess-1", "继续实现这个功能", registry_path=registry,
            )
            thread.join(timeout=5)
            self.assertEqual(result["delivery"], "inbox-socket")
            self.assertTrue(result["accepted"])
            self.assertEqual(result["result"], '{"ok":true}')
            payload = json.loads(received[0].strip())
            self.assertEqual(payload["type"], "message")
            self.assertEqual(payload["sessionId"], "sess-1")
            self.assertEqual(payload["message"], "继续实现这个功能")

    def test_unregistered_or_stale_sessions_report_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            work = Path(temp_dir)
            registry = work / "claude-sessions.json"
            registry.write_text(
                json.dumps({
                    "version": 1,
                    "sessions": {"gone": {"socket": str(work / "missing.sock")}},
                }),
                encoding="utf-8",
            )
            with self.assertRaises(server.BridgeUnavailableError):
                server.send_claude_socket_message("gone", "hi", registry_path=registry)
            with self.assertRaises(server.BridgeUnavailableError):
                server.send_claude_socket_message("never-registered", "hi", registry_path=registry)
            empty = server.read_claude_session_registry(work / "absent.json")
            self.assertEqual(empty, {})

    def test_missing_registry_file_is_treated_as_empty(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            registry = Path(temp_dir) / "nope.json"
            self.assertEqual(server.read_claude_session_registry(registry), {})

    def test_bridge_prefers_socket_then_falls_back_to_cli_resume(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            work = Path(temp_dir)
            projects = work / "projects"
            projects.mkdir()
            registry = work / "claude-sessions.json"
            socket_path = self._short_socket_path()
            registry.write_text(
                json.dumps({"version": 1, "sessions": {"sess-1": {"socket": str(socket_path)}}}),
                encoding="utf-8",
            )
            bridge = server.ClaudeBridge({
                "read_only": False,
                "projects_dir": str(projects),
                "session_registry": str(registry),
            })
            received, thread = self._serve_once(socket_path)
            with patch("server.send_claude_message", side_effect=AssertionError("CLI must not run")):
                result = bridge.send(bridge_request("claude", "sess-1", "继续"))
            thread.join(timeout=5)
            self.assertEqual(result["delivery"], "inbox-socket")
            self.assertEqual(len(received), 1)

            # With no registered socket, the CLI resume path takes over.
            registry.write_text(json.dumps({"version": 1, "sessions": {}}), encoding="utf-8")
            with patch(
                "server.send_claude_message",
                return_value={"accepted": True, "result": "ok"},
            ) as cli:
                result = bridge.send(bridge_request("claude", "sess-1", "继续"))
            cli.assert_called_once()
            self.assertTrue(result["accepted"])


class DshBridgeTests(unittest.TestCase):
    def _write_dsh_fixture(
        self,
        root: Path,
        session_id: str,
        extra_events: list[dict] | None = None,
        model_name: str = "",
    ) -> Path:
        try:
            from compression import zstd

            compress = zstd.compress
        except ModuleNotFoundError:
            import zstandard

            compress = zstandard.ZstdCompressor().compress

        assistant_message = {
            "role": "assistant",
            "content": [
                {"type": "reasoning", "text": "internal reasoning must not leak"},
                {"type": "text", "text": "好的，先确认日志来源。"},
            ],
        }
        if model_name:
            assistant_message["source"] = {
                "provider": "gamerouter-codingplan",
                "model": model_name,
            }
        events = [
            {
                "type": "session",
                "version": 4,
                "id": session_id,
                "createdAt": 1_794_816_437_296,
                "cwd": "/tmp/project",
                "isSeeded": False,
                "delegationDepth": 0,
                "agentPreset": "standard",
            },
            {
                "type": "permission/preset",
                "seq": 0,
                "time": 1_794_816_437_311,
                "data": {"preset": "workspace-write"},
            },
            {
                "type": "user/message",
                "seq": 8,
                "time": 1_794_816_527_651,
                "data": {
                    "content": [{"type": "text", "text": "<system-reminder>injected</system-reminder>帮我把日志改成表格"}],
                    "role": "user",
                    "id": "msg-user",
                },
            },
            {
                "type": "session/title",
                "seq": 15,
                "time": 1_794_816_527_656,
                "data": {"title": "日志改成表格展示", "source": {"kind": "fallback"}},
            },
            {
                "type": "assistant/message",
                "seq": 17,
                "time": 1_794_816_554_380,
                "data": {
                    "turn": 1,
                    "step": 1,
                    "message": assistant_message,
                },
            },
        ]
        for event in extra_events or []:
            events.append(event)
        lines = "\n".join(json.dumps(event, ensure_ascii=False) for event in events)
        log_dir = root / "--tmp-project--" / session_id
        log_dir.mkdir(parents=True)
        log_path = log_dir / "session.v4.jsonl.zstd"
        log_path.write_bytes(compress(lines.encode("utf-8")))
        return log_path

    def test_dsh_log_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_dsh_fixture(root, "session-abc")
            parsed = server.parse_dsh_log(root / "--tmp-project--" / "session-abc" / "session.v4.jsonl.zstd")
            self.assertEqual(parsed["session_id"], "session-abc")
            self.assertEqual(parsed["cwd"], "/tmp/project")
            self.assertEqual(parsed["title"], "日志改成表格展示")
            self.assertEqual(len(parsed["messages"]), 2)
            self.assertEqual(parsed["messages"][0]["role"], "user")
            self.assertEqual(parsed["messages"][0]["text"], "帮我把日志改成表格")
            self.assertEqual(parsed["messages"][1]["role"], "assistant")
            self.assertNotIn("reasoning", parsed["messages"][1]["text"])

    def test_dsh_context_packet_and_list(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_dsh_fixture(root, "session-abc")
            packet = server.build_dsh_context_packet(
                "session-abc",
                sessions_dir=root,
                workspace_storage=root / "workspace.json",
            )
            self.assertTrue(packet["available"])
            self.assertEqual(packet["source"], "dsh")
            self.assertEqual(packet["binding_method"], "dsh-file-log")
            self.assertIn("帮我把日志改成表格", packet["context"])
            self.assertIn("好的，先确认日志来源。", packet["context"])
            sessions = server.list_dsh_sessions(10, sessions_dir=root, workspace_storage=root / "workspace.json")
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]["source"], "dsh")
            self.assertFalse(sessions[0]["archived"])

    def test_dsh_context_packet_reads_observed_model(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_dsh_fixture(root, "session-model", model_name="deepseek-v4.1-flash")
            packet = server.build_dsh_context_packet(
                "session-model",
                sessions_dir=root,
                workspace_storage=root / "workspace.json",
            )
            self.assertEqual(packet["model_id"], "deepseek-v4.1-flash")
            self.assertEqual(packet["model_source"], "assistant.message.source.model")
            self.assertTrue(packet["model_timestamp"])

    def test_dsh_context_packet_keeps_model_unknown_without_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_dsh_fixture(root, "session-no-model")
            packet = server.build_dsh_context_packet(
                "session-no-model",
                sessions_dir=root,
                workspace_storage=root / "workspace.json",
            )
            self.assertEqual(packet["model_id"], "")
            self.assertEqual(packet["model_source"], "")
            self.assertEqual(packet["model_timestamp"], "")

    def test_dsh_archived_sessions_are_hidden_from_list(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_dsh_fixture(root, "session-abc")
            storage = root / "workspace.json"
            storage.write_text(
                json.dumps({"global": {"archivedSessionIds": ["session-abc"]}}),
                encoding="utf-8",
            )
            sessions = server.list_dsh_sessions(10, sessions_dir=root, workspace_storage=storage)
            self.assertEqual(sessions, [])
            packet = server.build_dsh_context_packet(
                "session-abc",
                sessions_dir=root,
                workspace_storage=storage,
            )
            self.assertTrue(packet["available"])

    def test_dsh_title_falls_back_to_first_user_message(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_dsh_fixture(
                root,
                "session-notitle",
                extra_events=[
                    {
                        "type": "session/title",
                        "seq": 20,
                        "time": 1_794_816_530_000,
                        "data": {"title": "", "source": {"kind": "fallback"}},
                    }
                ],
            )
            parsed = server.parse_dsh_log(root / "--tmp-project--" / "session-notitle" / "session.v4.jsonl.zstd")
            self.assertEqual(parsed["title"], "帮我把日志改成表格")

    def test_dsh_send_posts_to_bridge_with_token(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            token_file = Path(temp_dir) / "bridge.token"
            runtime_token = secrets.token_hex(16)
            token_file.write_text(f"{runtime_token}\n", encoding="utf-8")
            captured: dict = {}

            def fake_urlopen(request, timeout=None):
                captured["url"] = request.full_url
                captured["headers"] = dict(request.header_items())
                captured["body"] = json.loads(request.data.decode("utf-8"))
                return _FakeResponse({"ok": True, "accepted": True, "requestId": "r1"})

            with patch("server.urlopen", side_effect=fake_urlopen):
                result = server.send_dsh_prompt(
                    "session-abc",
                    "润色结果",
                    mode="queue",
                    bridge_url="http://127.0.0.1:8766",
                    token_file=token_file,
                )
            self.assertEqual(captured["url"], "http://127.0.0.1:8766/prompt")
            self.assertEqual(captured["headers"].get("Authorization"), f"Bearer {runtime_token}")
            self.assertEqual(captured["body"]["sessionId"], "session-abc")
            self.assertEqual(captured["body"]["mode"], "queue")
            self.assertEqual(captured["body"]["message"], "润色结果")
            self.assertTrue(result["accepted"])

    def test_dsh_send_uses_configured_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            token_file = Path(temp_dir) / "bridge.token"
            token_file.write_text(secrets.token_hex(16), encoding="utf-8")
            captured: dict = {}

            def fake_urlopen(request, timeout=None):
                captured["timeout"] = timeout
                return _FakeResponse({"ok": True})

            with patch("server.urlopen", side_effect=fake_urlopen):
                server.send_dsh_prompt(
                    "session-abc",
                    "message",
                    token_file=token_file,
                    timeout_ms=4321,
                )
        self.assertEqual(captured["timeout"], 4.321)

    def test_dsh_bridge_passes_configured_timeout_to_send(self) -> None:
        bridge = server.DshBridge(
            {
                "read_only": False,
                "timeout_ms": 4321,
                "bridge_url": "http://127.0.0.1:8766",
            }
        )
        with patch.object(server, "send_dsh_prompt", return_value={"accepted": True}) as send:
            result = bridge.send(bridge_request("dsh", "session-abc", "message"))
        self.assertTrue(result["accepted"])
        self.assertEqual(result["effective_model"], "session-default")
        self.assertEqual(send.call_args.kwargs["timeout_ms"], 4321)

    def test_dsh_send_requires_token_and_valid_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            missing = Path(temp_dir) / "missing.token"
            with self.assertRaisesRegex(RuntimeError, "token"):
                server.send_dsh_prompt("session-abc", "msg", token_file=missing)
            token_file = Path(temp_dir) / "bridge.token"
            token_file.write_text(secrets.token_hex(16), encoding="utf-8")
            with self.assertRaises(ValueError):
                server.send_dsh_prompt("session-abc", "msg", mode="interrupt", token_file=token_file)

    def test_bridge_resolution_uses_configured_bridges(self) -> None:
        config = {
            "bridges": {
                "codex": {"enabled": True, "home": "/tmp/test-codex"},
                "dsh": {
                    "enabled": True,
                    "sessions_dir": "/tmp/test-dsh-sessions",
                    "workspace_storage": "/tmp/test-workspace.json",
                },
            }
        }
        with patch("server.load_sidecar_config", return_value=config):
            codex = server.resolve_bridge("codex")
            dsh = server.resolve_bridge("dsh")
            self.assertIsInstance(codex, server.CodexBridge)
            self.assertIsInstance(dsh, server.DshBridge)
            with self.assertRaises(ValueError):
                server.resolve_bridge("unknown-source")
        with self.assertRaisesRegex(ValueError, "queue"):
            codex.send(bridge_request("codex", "thread-1", "msg", mode="steer"))

    def test_list_all_sessions_uses_fake_bridges_and_tolerates_failure(self) -> None:
        class FakeBridge:
            def __init__(self, sessions: list[dict]) -> None:
                self.sessions = sessions

            def list_sessions(self, limit: int) -> list[dict]:
                return self.sessions[:limit]

        def fake_resolve(source: str) -> FakeBridge:
            if source == "codex":
                return FakeBridge([{"source": "codex", "session_id": "codex-test", "recency_at": 2}])
            if source == "dsh":
                raise RuntimeError("simulated unavailable bridge")
            raise AssertionError(f"unexpected source: {source}")

        with patch("server.resolve_bridge", side_effect=fake_resolve):
            sessions = server.list_all_sessions()
        self.assertEqual(
            sessions,
            [{"source": "codex", "session_id": "codex-test", "recency_at": 2}],
        )


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None


class SidecarConfigTests(unittest.TestCase):
    def test_default_config_is_used_when_file_missing(self) -> None:
        missing = Path("/nonexistent/sidecar.config.json")
        with patch("server.CONFIG_PATH", missing):
            config = server.load_sidecar_config()
        self.assertTrue(config["bridges"]["codex"]["enabled"])
        self.assertEqual(config["bridges"]["dsh"]["bridge_url"], "http://127.0.0.1:8766")

    def test_config_file_overrides_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "bridges": {
                            "dsh": {
                                "sessions_dir": "/tmp/my-dsh-sessions",
                                "bridge_url": "http://127.0.0.1:9999",
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            with patch("server.CONFIG_PATH", config_path):
                config = server.load_sidecar_config()
        self.assertEqual(config["bridges"]["dsh"]["sessions_dir"], "/tmp/my-dsh-sessions")
        self.assertEqual(config["bridges"]["dsh"]["bridge_url"], "http://127.0.0.1:9999")
        self.assertTrue(config["bridges"]["codex"]["enabled"])

    def test_ensure_config_file_copies_public_example(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            local = root / "sidecar.config.json"
            example = root / "sidecar.config.example.json"
            example.write_text('{"bridges": {"codex": {"home": "~/.codex"}}}\n', encoding="utf-8")
            with patch("server.CONFIG_PATH", local), patch("server.CONFIG_EXAMPLE_PATH", example):
                server.ensure_config_file()
            self.assertEqual(local.read_text(encoding="utf-8"), example.read_text(encoding="utf-8"))

    def test_select_context_messages_respects_char_budget(self) -> None:
        big = "x" * 6_000
        messages = [
            {"role": "user", "text": big},
            {"role": "assistant", "text": big},
            {"role": "user", "text": big},
            {"role": "user", "text": "latest draft"},
        ]
        selected, context = server.select_context_messages(messages)
        self.assertEqual(len(selected), 3)
        self.assertEqual(selected[-1]["text"], "latest draft")
        self.assertEqual(selected[0]["role"], "assistant")
        truncated = "y" * 20_000
        selected, _ = server.select_context_messages([{"role": "user", "text": truncated}])
        self.assertEqual(selected[0]["text"].endswith("[truncated]"), True)

    def test_select_context_messages_skips_system_and_developer_roles(self) -> None:
        selected, context = server.select_context_messages([
            {"role": "system", "text": "system prompt must not leak"},
            {"role": "developer", "text": "developer instructions must not leak"},
            {"role": "user", "text": "real user message"},
            {"role": "assistant", "text": "real answer"},
        ])
        self.assertEqual([item["role"] for item in selected], ["user", "assistant"])
        self.assertNotIn("system prompt must not leak", context)
        self.assertNotIn("developer instructions must not leak", context)


class FrontendBridgeContractTests(unittest.TestCase):
    def test_frontend_persists_and_displays_effective_send_model(self) -> None:
        app_js = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
        index_html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="send-effective-model"', index_html)
        self.assertIn("effectiveModel", app_js)
        self.assertIn("data.effective_model", app_js)
        self.assertIn("renderEffectiveModel", app_js)
        self.assertIn("实际使用模型", app_js)
        self.assertIn("effectiveModelLabel", app_js)

    def test_frontend_session_modal_and_source_aware_send(self) -> None:
        app_js = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
        index_html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="open-session-modal"', index_html)
        self.assertIn('id="session-modal"', index_html)
        self.assertIn('id="session-filter"', index_html)
        self.assertIn('id="send-mode-group"', index_html)
        self.assertIn('source: state.source', app_js)
        self.assertIn('mode: requestMode', app_js)
        self.assertIn('fetchJson("/api/sessions")', app_js)
        self.assertIn('function renderSendModes()', app_js)

    def test_frontend_session_refresh_is_in_modal_header(self) -> None:
        index_html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
        modal_start = index_html.index('<div id="session-modal"')
        modal_html = index_html[modal_start:]
        header_start = modal_html.index('<div class="modal-head">')
        header_end = modal_html.index('</div>\n            <input id="session-filter"', header_start)
        modal_header = modal_html[header_start:header_end]
        context_start = index_html.index('<div class="context-head session-context-status">')
        context_end = index_html.index('id="next-step-analyze"', context_start)
        context_html = index_html[context_start:context_end]

        self.assertIn('id="refresh-sessions"', modal_header)
        self.assertIn('id="close-session-modal"', modal_header)
        self.assertNotIn('id="refresh-sessions"', context_html)
        self.assertNotIn('id="modal-refresh"', index_html)

    def test_frontend_loads_sessions_incrementally_with_canonical_state(self) -> None:
        app_js = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn('state.session_id', app_js)
        self.assertIn("contextLoadGeneration", app_js)
        self.assertIn('url.searchParams.set("session_id", state.sessionId)', app_js)
        self.assertIn('async function refreshSessions()', app_js)
        self.assertIn('state.sessions = sessions.sort(', app_js)
        self.assertIn('"正在加载会话..."', app_js)
        self.assertIn('["", "undefined", "null"].includes(normalized)', app_js)

    def test_frontend_no_dsh_bridge_label(self) -> None:
        index_html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
        app_js = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("dsh-bridge-label", index_html)
        self.assertNotIn("dsh-bridge-label", app_js)
        self.assertNotIn("DSH 桥已连接", index_html)
        self.assertNotIn("DSH 桥已连接", app_js)

    def test_frontend_separate_settings_and_grouped_sessions(self) -> None:
        app_js = (Path(__file__).resolve().parents[1] / "frontend" / "app.js").read_text(encoding="utf-8")
        index_html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="open-settings-modal"', index_html)
        self.assertIn('id="settings-modal"', index_html)
        self.assertIn('id="settings-save"', index_html)
        self.assertIn(">选择会话</button>", index_html)
        self.assertIn('fetchJson("/api/config"', app_js)
        self.assertIn("session-group-head", app_js)
        self.assertIn("BRIDGE_FIELDS", app_js)
        self.assertIn("capabilitiesFor", app_js)
        self.assertIn('id="bridge-selector"', app_js)
        self.assertIn("function renderBridgeDetail(source)", app_js)
        self.assertIn("function captureBridgeForm()", app_js)
        self.assertIn("modelSelectionHtml", app_js)
        self.assertIn("data-model-mode", app_js)
        self.assertIn("data-model-id", app_js)
        self.assertIn("model_selection", app_js)


class SidecarConfigEndpointTests(unittest.TestCase):
    def test_sanitize_bridges_drops_empty_and_enforces_strict_types(self) -> None:
        cleaned = server._sanitize_bridges(
            {
                "codex": {"enabled": True, "home": ""},
                "dsh": {"enabled": False, "bridge_url": "http://127.0.0.1:9999"},
                "openclaw": {"enabled": True, "auth_ref": ""},
            }
        )
        self.assertEqual(cleaned["codex"], {"enabled": True})
        self.assertEqual(cleaned["dsh"]["enabled"], False)
        self.assertEqual(cleaned["dsh"]["bridge_url"], "http://127.0.0.1:9999")
        self.assertEqual(cleaned["openclaw"]["auth_ref"], "")
        with self.assertRaises(ValueError):
            server._sanitize_bridges({"": {"enabled": True}})
        with self.assertRaises(ValueError):
            server._sanitize_bridges("not-a-dict")
        with self.assertRaisesRegex(ValueError, "boolean"):
            server._sanitize_bridges({"dsh": {"enabled": "false"}})
        with self.assertRaisesRegex(ValueError, "boolean"):
            server._sanitize_bridges({"dsh": {"enabled": True, "read_only": "false"}})
        with self.assertRaisesRegex(ValueError, "boolean"):
            server._sanitize_bridges({"dsh": {"enabled": 1}})
        with self.assertRaisesRegex(ValueError, "integer"):
            server._sanitize_bridges({"dsh": {"enabled": True, "timeout_ms": False}})
        with self.assertRaisesRegex(ValueError, "integer"):
            server._sanitize_bridges({"dsh": {"enabled": True, "retry_count": False}})

    def test_model_selection_validation_and_capabilities(self) -> None:
        cleaned = server._sanitize_bridges(
            {
                "claude": {
                    "model_selection": {
                        "mode": "explicit",
                        "model_id": "sonnet",
                    }
                },
                "codex": {
                    "model_selection": {
                        "mode": "bridge_default",
                        "model_id": "ignored",
                    }
                },
            }
        )
        self.assertEqual(
            cleaned["claude"]["model_selection"],
            {"mode": "explicit", "model_id": "sonnet"},
        )
        self.assertEqual(
            cleaned["codex"]["model_selection"],
            {"mode": "bridge_default", "model_id": ""},
        )
        with self.assertRaisesRegex(ValueError, "object"):
            server._sanitize_bridges({"claude": {"model_selection": "sonnet"}})
        with self.assertRaisesRegex(ValueError, "mode"):
            server._sanitize_bridges(
                {"claude": {"model_selection": {"mode": "automatic", "model_id": ""}}}
            )
        with self.assertRaisesRegex(ValueError, "required"):
            server._sanitize_bridges(
                {"claude": {"model_selection": {"mode": "explicit", "model_id": " "}}}
            )

        self.enterContext(patch.object(server, "CODEX_BIN", "/usr/bin/true"))
        codex = server.CodexBridge({"read_only": False})
        claude = server.ClaudeBridge(
            {
                "read_only": False,
                "model_selection": {"mode": "explicit", "model_id": "sonnet"},
            }
        )
        dsh = server.DshBridge(
            {
                "read_only": False,
                "model_selection": {"mode": "explicit", "model_id": "dsh-model"},
            }
        )
        self.assertEqual(codex.capabilities()["model_selection"]["mode"], "fixed")
        self.assertEqual(codex.capabilities()["session_creation"], {
            "supported": True,
            "model_discovery": True,
        })
        self.assertEqual(claude.capabilities()["model_selection"]["mode"], "dynamic")
        self.assertEqual(dsh.capabilities()["model_selection"]["mode"], "fixed")
        self.assertEqual(server.model_plan_for_send(codex, "codex"), (None, "current-thread"))
        self.assertEqual(
            server.model_plan_for_send(claude, "claude"),
            ("sonnet", "sonnet"),
        )
        with self.assertRaisesRegex(ValueError, "does not support"):
            server.model_plan_for_send(dsh, "dsh")

    def test_save_sidecar_config_enforces_model_capability(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            with patch("server.CONFIG_PATH", config_path):
                with self.assertRaisesRegex(ValueError, "does not support"):
                    server.save_sidecar_config(
                        {
                            "codex": {
                                "enabled": True,
                                "model_selection": {
                                    "mode": "explicit",
                                    "model_id": "unsupported-model",
                                },
                            }
                        }
                    )
                saved = server.save_sidecar_config(
                    {
                        "claude": {
                            "enabled": True,
                            "model_selection": {
                                "mode": "explicit",
                                "model_id": "sonnet",
                            },
                        }
                    }
                )
        self.assertEqual(
            saved["bridges"]["claude"]["model_selection"]["model_id"],
            "sonnet",
        )

    def test_save_sidecar_config_merges_with_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "sidecar.config.json"
            with patch("server.CONFIG_PATH", config_path):
                saved = server.save_sidecar_config(
                    {"dsh": {"enabled": False, "sessions_dir": ""}}
                )
            self.assertFalse(saved["bridges"]["dsh"]["enabled"])
            self.assertEqual(
                saved["bridges"]["dsh"]["sessions_dir"],
                str(Path.home() / ".dsh" / "sessions"),
            )
            self.assertTrue(saved["bridges"]["codex"]["enabled"])
            self.assertTrue(config_path.exists())

    def test_public_bridge_configs_do_not_run_health_probes(self) -> None:
        config = {"bridges": {"codex": {"enabled": True, "adapter": "codex", "home": "/tmp/codex"}}}
        with patch("server._read_sidecar_config", return_value=config):
            with patch("server.bridge_statuses", side_effect=AssertionError("health probe called")):
                entries = server.public_bridge_configs()
        self.assertEqual(entries["codex"]["adapter"], "codex")
        self.assertEqual(entries["codex"]["home"], "/tmp/codex")
        self.assertNotIn("health", entries["codex"])
        self.assertNotIn("capabilities", entries["codex"])

    def test_bridge_registry_contains_all_builtin_adapters(self) -> None:
        names = set(server.BRIDGE_REGISTRY.adapter_names())
        self.assertTrue({
            "codex", "dsh", "claude", "workbuddy", "openclaw", "openhands",
            "cursor", "copilot", "gemini", "devin", "doubao_mcp",
        }.issubset(names))

    def test_bridge_statuses_expose_capabilities_and_health(self) -> None:
        config = {
            "bridges": {
                "codex": {"enabled": False, "adapter": "codex", "label": "Codex"},
                "claude": {
                    "enabled": True,
                    "adapter": "claude",
                    "label": "Claude Code",
                    "read_only": True,
                    "projects_dir": "/tmp/claude-projects",
                },
            }
        }
        with patch("server.load_sidecar_config", return_value=config):
            statuses = server.bridge_statuses()
        self.assertEqual(statuses["codex"]["health"]["status"], "disabled")
        self.assertFalse(statuses["codex"]["capabilities"]["list_sessions"])
        self.assertEqual(statuses["claude"]["adapter"], "claude")
        self.assertIn("send", statuses["claude"]["capabilities"])

    def test_public_bridge_config_strips_secrets_and_url_credentials(self) -> None:
        public = server.public_bridge_config(
            {
                "enabled": True,
                "adapter": "workbuddy",
                "endpoint": "https://user:pass@example.test/path?token=secret",
                "auth_ref": "WORKBUDDY_ACCESS_TOKEN",
                "token": "secret-token",
                "headers": {"Authorization": "Bearer secret"},
            }
        )
        self.assertNotIn("token", public)
        self.assertNotIn("headers", public)
        self.assertEqual(public["endpoint"], "https://example.test/path")
        self.assertEqual(public["auth_ref"], "WORKBUDDY_ACCESS_TOKEN")

    def test_read_only_capabilities_disable_send(self) -> None:
        codex = server.CodexBridge({"read_only": True})
        dsh = server.DshBridge({"read_only": True})
        self.assertFalse(codex.capabilities()["send"])
        self.assertEqual(codex.capabilities()["send_modes"], [])
        self.assertFalse(dsh.capabilities()["send"])
        self.assertEqual(dsh.capabilities()["send_modes"], [])

    def test_resolve_bridge_uses_adapter_name(self) -> None:
        config = {
            "bridges": {
                "my-claude": {
                    "enabled": True,
                    "adapter": "claude",
                    "home": "/tmp/claude-home",
                    "projects_dir": "/tmp/claude-projects",
                    "read_only": True,
                },
                "my-workbuddy": {
                    "enabled": True,
                    "adapter": "workbuddy",
                    "surface": "cloud_task",
                    "read_only": True,
                    "auth_ref": "TEST_WORKBUDDY_TOKEN",
                },
            }
        }
        with patch("server.load_sidecar_config", return_value=config):
            claude = server.resolve_bridge("my-claude")
            workbuddy = server.resolve_bridge("my-workbuddy")
        self.assertIsInstance(claude, server.ClaudeBridge)
        self.assertIsInstance(workbuddy, server.WorkBuddyBridge)
        self.assertEqual(claude.source, "my-claude")
        self.assertEqual(workbuddy.source, "my-workbuddy")

    def test_custom_source_is_retagged_in_sessions_and_context(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session_id = "550e8400-e29b-41d4-a716-446655440002"
            transcript = root / "project" / f"{session_id}.jsonl"
            transcript.parent.mkdir(parents=True)
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": session_id,
                        "cwd": str(root),
                        "message": {"role": "user", "content": "alias source"},
                    }
                ),
                encoding="utf-8",
            )
            bridge = server.ClaudeBridge(
                {"home": str(root), "projects_dir": str(root), "read_only": True}
            )
            bridge.source = "my-claude"
            sessions = bridge.list_sessions(1)
            packet = bridge.build_context_packet(session_id)
        self.assertEqual(sessions[0]["source"], "my-claude")
        self.assertEqual(packet["source"], "my-claude")

    def test_claude_transcript_parser_and_context(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session_id = "550e8400-e29b-41d4-a716-446655440000"
            transcript = root / "project" / f"{session_id}.jsonl"
            transcript.parent.mkdir(parents=True)
            transcript.write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "type": "user",
                                "sessionId": session_id,
                                "cwd": "/tmp/project",
                                "timestamp": "2026-11-17T10:00:00.000Z",
                                "message": {"role": "user", "content": "请润色这句话"},
                            },
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            {
                                "type": "assistant",
                                "sessionId": session_id,
                                "cwd": "/tmp/project",
                                "timestamp": "2026-11-17T10:00:01.000Z",
                                "message": {"role": "assistant", "content": [{"type": "text", "text": "已润色"}]},
                            },
                            ensure_ascii=False,
                        ),
                    ]
                ),
                encoding="utf-8",
            )
            messages, meta = server.read_claude_transcript(transcript)
            packet = server.build_claude_context_packet(session_id, projects_dir=root)
        self.assertEqual(meta["session_id"], session_id)
        self.assertEqual([item["role"] for item in messages], ["user", "assistant"])
        self.assertTrue(packet["available"])
        self.assertIn("请润色这句话", packet["context"])

    def test_claude_send_builds_resume_command(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session_id = "550e8400-e29b-41d4-a716-446655440001"
            transcript = root / "project" / f"{session_id}.jsonl"
            transcript.parent.mkdir(parents=True)
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": session_id,
                        "cwd": str(root),
                        "message": {"role": "user", "content": "hi"},
                    }
                ),
                encoding="utf-8",
            )
            completed = subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout='{"result":"ok"}\n',
                stderr="",
            )
            with patch("server.subprocess.run", return_value=completed) as run:
                result = server.send_claude_message(
                    session_id,
                    "请继续",
                    projects_dir=root,
                    binary="claude-test",
                )
        command = run.call_args.args[0]
        self.assertEqual(command[:6], ["claude-test", "-p", "--resume", session_id, "--output-format", "json"])
        self.assertEqual(command[6], "请继续")
        self.assertEqual(run.call_args.kwargs["cwd"], str(root))
        self.assertTrue(result["accepted"])

    def test_claude_send_includes_selected_model(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session_id = "550e8400-e29b-41d4-a716-446655440011"
            transcript = root / "project" / f"{session_id}.jsonl"
            transcript.parent.mkdir(parents=True)
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": session_id,
                        "cwd": str(root),
                        "message": {"role": "user", "content": "hi"},
                    }
                ),
                encoding="utf-8",
            )
            completed = subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout='{"result":"ok"}\n',
                stderr="",
            )
            with patch("server.subprocess.run", return_value=completed) as run:
                result = server.send_claude_message(
                    session_id,
                    "请继续",
                    projects_dir=root,
                    binary="claude-test",
                    model_id="sonnet",
                )
        command = run.call_args.args[0]
        self.assertEqual(
            command[:8],
            [
                "claude-test",
                "-p",
                "--resume",
                session_id,
                "--model",
                "sonnet",
                "--output-format",
                "json",
            ],
        )
        self.assertEqual(command[8], "请继续")
        self.assertTrue(result["accepted"])

    def test_claude_send_rejects_error_payload_with_zero_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            session_id = "550e8400-e29b-41d4-a716-446655440012"
            transcript = root / "project" / f"{session_id}.jsonl"
            transcript.parent.mkdir(parents=True)
            transcript.write_text(
                json.dumps(
                    {
                        "type": "user",
                        "sessionId": session_id,
                        "cwd": str(root),
                        "message": {"role": "user", "content": "hi"},
                    }
                ),
                encoding="utf-8",
            )
            completed = subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=json.dumps(
                    {
                        "type": "result",
                        "subtype": "error_during_execution",
                        "is_error": True,
                        "result": "Claude client rejected the message",
                    }
                ),
                stderr="",
            )
            with patch("server.subprocess.run", return_value=completed):
                with self.assertRaisesRegex(RuntimeError, "Claude client rejected"):
                    server.send_claude_message(
                        session_id,
                        "请继续",
                        projects_dir=root,
                        binary="claude-test",
                    )

    def test_codex_queue_rejects_direct_model_override(self) -> None:
        bridge = server.CodexBridge({"read_only": False})
        with patch("server.send_queued_message") as send:
            with self.assertRaisesRegex(ValueError, "不支持覆盖模型"):
                bridge.send(
                    bridge_request("codex", "thread-1", "继续", model_id="gpt-5.2")
                )
        send.assert_not_called()

    def test_codex_bridge_returns_fixed_effective_model(self) -> None:
        bridge = server.CodexBridge({"read_only": False})
        with patch(
            "server.send_queued_message",
            return_value={
                "accepted": True,
                "queue_id": "queue-1",
                "resumed": True,
            },
        ) as send:
            result = bridge.send(
                bridge_request("codex", "thread-1", "继续", resume=True)
            )
        self.assertEqual(result["effective_model"], "current-thread")
        self.assertTrue(result["accepted"])
        self.assertTrue(send.call_args.kwargs["resume"])

    def test_codex_bridge_accepts_queued_worker_message_when_resume_warns(self) -> None:
        bridge = server.CodexBridge({"read_only": False})
        with patch("server.send_queued_message", return_value={
            "queue_id": "queue-1",
            "resumed": False,
            "resume_warning": "Warning: message was queued, but could not resume thread",
        }):
            result = bridge.send(
                bridge_request("codex", "thread-1", "继续", resume=True)
            )
        self.assertTrue(result["accepted"])
        self.assertEqual(result["delivery"], "queued")
        self.assertIn("could not resume", result["resume_warning"])

    @patch("server.CODEX_BIN", "codex-test")
    @patch("server.codex_native_read_only_available", Mock(return_value=True))
    def test_codex_bridge_advertises_and_uses_native_read_only_turns(self) -> None:
        bridge = server.CodexBridge({"read_only": False, "transport": "auto"})
        self.assertTrue(bridge.capabilities()["read_only_execution"])
        with patch("server.send_codex_read_only_message", return_value={
            "accepted": True,
            "turn_id": "native-turn-1",
            "delivery": "app-server",
        }) as native_send, patch("server.send_queued_message") as queue_send:
            result = bridge.send_read_only(
                bridge_request(
                    "codex", "thread-1", "只读任务", model_id="model-one",
                )
            )
        self.assertTrue(result["accepted"])
        self.assertEqual(result["turn_id"], "native-turn-1")
        self.assertEqual(result["mode"], "app-server")
        native_send.assert_called_once()
        self.assertEqual(native_send.call_args.kwargs["model_id"], "model-one")
        queue_send.assert_not_called()

    def test_codex_legacy_transport_cannot_advertise_read_only_execution(self) -> None:
        bridge = server.CodexBridge({"read_only": False, "transport": "legacy"})
        self.assertFalse(bridge.capabilities()["read_only_execution"])
        self.assertFalse(bridge.capabilities()["worker_execution"])
        with self.assertRaisesRegex(server.BridgeUnavailableError, "legacy"):
            bridge.send_read_only(bridge_request("codex", "thread-1", "只读任务"))
        with self.assertRaisesRegex(server.BridgeUnavailableError, "native Worker"):
            bridge.send_worker(bridge_request("codex", "thread-1", "Worker 任务"))

    @patch("server.CODEX_BIN", "codex-test")
    def test_codex_native_read_only_capability_requires_websocket_transport(self) -> None:
        bridge = server.CodexBridge({"read_only": False, "transport": "auto"})
        with patch("server.codex_native_read_only_available", return_value=False):
            self.assertFalse(bridge.capabilities()["read_only_execution"])

    @patch("server.CODEX_BIN", "codex-test")
    def test_codex_read_only_sender_uses_native_turn_start(self) -> None:
        class FakeClient:
            instance = None

            def __init__(self, *args, **kwargs):
                self.init_kwargs = kwargs
                FakeClient.instance = self

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def start_turn(
                self,
                thread_id,
                message,
                *,
                model_id,
                read_only,
                worker_approval,
                client_user_message_id,
                turn_trigger,
            ):
                self.turn = {
                    "thread_id": thread_id,
                    "message": message,
                    "model_id": model_id,
                    "read_only": read_only,
                    "worker_approval": worker_approval,
                    "client_user_message_id": client_user_message_id,
                    "turn_trigger": turn_trigger,
                }
                return {
                    "turn": {
                        "id": "native-turn-one",
                        "items": [{"type": "userMessage", "clientId": None}],
                    }
                }

        with tempfile.TemporaryDirectory() as temp_dir:
            home = Path(temp_dir) / ".codex"
            with patch("server.query_thread", return_value={"session_id": "thread-1"}), patch(
                "server.ensure_codex_app_server_daemon",
            ) as ensure, patch("server.CodexAppServerClient", FakeClient):
                result = server.send_codex_read_only_message(
                    "thread-1",
                    "只读任务",
                    model_id="model-one",
                    db_path=home / "state_5.sqlite",
                    codex_home=home,
                )
        ensure.assert_called_once()
        client = FakeClient.instance
        self.assertEqual(client.turn, {
            "thread_id": "thread-1",
            "message": "只读任务",
            "model_id": "model-one",
            "read_only": True,
            "worker_approval": False,
            "client_user_message_id": client.turn["client_user_message_id"],
            "turn_trigger": "queue",
        })
        self.assertTrue(client.turn["client_user_message_id"].startswith("prompt-sidecar-"))
        self.assertEqual(client.init_kwargs["daemon_socket"], server.codex_app_server_socket(home))
        self.assertEqual(result["turn_id"], "native-turn-one")
        self.assertEqual(
            result["client_user_message_id"], client.turn["client_user_message_id"],
        )

    @patch("server.CODEX_BIN", "codex-test")
    def test_codex_worker_bridge_resumes_and_starts_auto_review_turn(self) -> None:
        bridge = server.CodexBridge({"read_only": False, "transport": "auto"})
        with patch("server.codex_native_read_only_available", return_value=True), patch(
            "server.query_thread", return_value={"session_id": "worker-one"},
        ), patch("server.ensure_codex_app_server_daemon"), patch.object(
            server.CodexAppServerClient, "__enter__", autospec=True,
            side_effect=lambda client: client,
        ), patch.object(
            server.CodexAppServerClient, "__exit__", return_value=False,
        ), patch.object(server.CodexAppServerClient, "request", side_effect=[
            {"thread": {"id": "worker-one"}}, {"turn": {"id": "native-turn"}},
        ]) as request, patch("server.send_queued_message") as normal_send:
            result = bridge.send_worker(bridge_request("codex", "worker-one", "刷新远端引用"))

        self.assertEqual(result["turn_id"], "native-turn")
        resume, start = request.call_args_list
        self.assertEqual(resume, call("thread/resume", {
            "threadId": "worker-one", "excludeTurns": True,
            "approvalPolicy": "on-request", "approvalsReviewer": "auto_review",
        }))
        self.assertEqual(start.args[0], "turn/start")
        self.assertEqual(start.args[1]["sandboxPolicy"], {
            "type": "workspaceWrite", "networkAccess": True,
        })
        self.assertEqual(start.args[1]["approvalPolicy"], "on-request")
        self.assertEqual(start.args[1]["approvalsReviewer"], "auto_review")
        self.assertEqual(start.args[1]["threadId"], "worker-one")
        normal_send.assert_not_called()

    def test_claude_bridge_returns_dynamic_effective_model(self) -> None:
        bridge = server.ClaudeBridge({"read_only": False})
        with patch(
            "server.send_claude_message",
            return_value={"accepted": True, "queue_id": "run-1"},
        ) as send:
            result = bridge.send(
                bridge_request("claude", "session-1", "继续", model_id="sonnet")
            )
        self.assertEqual(result["effective_model"], "sonnet")
        self.assertEqual(send.call_args.kwargs["model_id"], "sonnet")

    def test_claude_send_rejects_missing_transcript(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch("server.subprocess.run") as run:
                with self.assertRaisesRegex(ValueError, "不存在"):
                    server.send_claude_message("missing-session", "继续", projects_dir=Path(temp_dir))
        run.assert_not_called()

    def test_workbuddy_task_list_uses_bearer_token(self) -> None:
        captured: dict = {}

        def fake_urlopen(request, timeout=None):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            return _FakeResponse(
                {
                    "tasks": [
                        {
                            "task_id": "task-1",
                            "name": "测试任务",
                            "status": "working",
                            "updated_at": "2026-11-17T10:00:00Z",
                        }
                    ]
                }
            )

        with patch.dict("os.environ", {"TEST_WORKBUDDY_TOKEN": "dummy-token"}, clear=False):
            with patch("server.urlopen", side_effect=fake_urlopen):
                tasks = server.list_workbuddy_tasks(
                    {"endpoint": "https://example.test", "auth_ref": "TEST_WORKBUDDY_TOKEN"},
                    limit=5,
                )
        self.assertEqual(tasks[0]["session_id"], "task-1")
        self.assertIn("/openapi/v2/tasks?", captured["url"])
        self.assertEqual(captured["headers"].get("Authorization"), "Bearer dummy-token")

    def test_workbuddy_acp_client_correlates_sse_response(self) -> None:
        class FakeStream:
            headers = {"Acp-Connection-Id": "connection-1"}

            def __init__(self):
                self.lines = [
                    b'data: {"jsonrpc":"2.0","method":"session/update","params":{"x":1}}\n',
                    b'data: {"jsonrpc":"2.0","id":99,"method":"session/request_permission","params":{}}\n',
                    b'data: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n',
                ]

            def readline(self):
                return self.lines.pop(0) if self.lines else b""

            def close(self):
                return None

        class FakePostResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

        requests = []
        stream = FakeStream()

        def fake_urlopen(request, timeout=None):
            requests.append(request)
            return stream if request.get_method() == "GET" else FakePostResponse()

        with patch("server.urlopen", side_effect=fake_urlopen):
            with server.WorkBuddyACPClient("https://example.test/acp", "dummy-token") as client:
                result = client.request("initialize", {"protocolVersion": 1})
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(requests), 3)
        self.assertEqual(requests[1].headers.get("Acp-connection-id"), "connection-1")
        permission_response = json.loads(requests[2].data.decode("utf-8"))
        self.assertEqual(permission_response["id"], 99)
        self.assertEqual(permission_response["result"], {"outcome": "cancelled"})

    def test_workbuddy_task_and_acp_message_mapping(self) -> None:
        session = server.workbuddy_task_session(
            {
                "task_id": "task-1",
                "name": "测试任务",
                "status": "working",
                "updated_at": "2026-11-17T10:00:00Z",
            }
        )
        messages = server.extract_acp_messages(
            {"result": {"messages": [{"role": "user", "content": [{"type": "text", "text": "你好"}]}]}}
        )
        self.assertEqual(session["session_id"], "task-1")
        self.assertEqual(session["source"], "workbuddy_cloud")
        self.assertEqual(messages, [{"role": "user", "text": "你好"}])

    def test_workbuddy_local_sessions_and_context(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            home = Path(temp_dir)
            db_path = home / "workbuddy.db"
            projects_dir = home / "projects" / "project"
            projects_dir.mkdir(parents=True)
            session_id = "local-session-1"
            transcript = projects_dir / f"{session_id}.jsonl"
            transcript.write_text(
                "\n".join(
                    [
                        json.dumps(
                            {
                                "type": "message",
                                "role": "user",
                                "sessionId": session_id,
                                "cwd": "/tmp/workbuddy-project",
                                "content": [{"type": "input_text", "text": "本地会话"}],
                            },
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            {
                                "type": "message",
                                "role": "assistant",
                                "sessionId": session_id,
                                "cwd": "/tmp/workbuddy-project",
                                "content": [{"type": "output_text", "text": "本地回复"}],
                            },
                            ensure_ascii=False,
                        ),
                    ]
                ),
                encoding="utf-8",
            )
            connection = sqlite3.connect(db_path)
            connection.execute(
                "CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, custom_title TEXT, "
                "cwd TEXT, status TEXT, updated_at INTEGER, last_activity_at INTEGER, "
                "deleted_at INTEGER, transport TEXT)"
            )
            connection.execute(
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (session_id, "本地标题", None, "/tmp/workbuddy-project", "completed", 1000, 2000, None, "local"),
            )
            connection.commit()
            connection.close()
            sessions = server.list_workbuddy_local_sessions(db_path, home / "projects", limit=5)
            packet = server.build_workbuddy_local_context_packet(
                {"home": str(home), "db_path": str(db_path), "projects_dir": str(home / "projects")},
                session_id,
            )
        self.assertEqual(sessions[0]["source"], "workbuddy_local")
        self.assertEqual(sessions[0]["title"], "本地标题")
        self.assertTrue(packet["available"])
        self.assertIn("本地会话", packet["context"])


    def test_workbuddy_bridge_sends_via_native_http_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            token_file = Path(temp_dir) / "bridge.token"
            token_file.write_text("workbuddy-token\n", encoding="utf-8")
            captured: dict = {}

            def fake_urlopen(request, timeout=None):
                captured["url"] = request.full_url
                captured["headers"] = dict(request.header_items())
                captured["body"] = json.loads(request.data.decode("utf-8"))
                return _FakeResponse(
                    {
                        "ok": True,
                        "accepted": True,
                        "conversationId": "session-1",
                        "mode": "queue",
                        "state": "running",
                    }
                )

            with patch("server.urlopen", side_effect=fake_urlopen):
                result = server.send_workbuddy_bridge_prompt(
                    {
                        "bridge_url": "http://127.0.0.1:8767",
                        "token_file": str(token_file),
                        "timeout_ms": 30000,
                    },
                    "session-1",
                    "继续",
                )

        self.assertEqual(captured["url"], "http://127.0.0.1:8767/prompt")
        self.assertEqual(captured["headers"].get("Authorization"), "Bearer workbuddy-token")
        self.assertEqual(captured["body"], {
            "sessionId": "session-1",
            "message": "继续",
            "mode": "queue",
        })
        self.assertTrue(result["accepted"])
        self.assertEqual(result["state"], "running")

    def test_workbuddy_bridge_rejects_unconfirmed_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            token_file = Path(temp_dir) / "bridge.token"
            token_file.write_text("workbuddy-token\n", encoding="utf-8")
            with patch(
                "server.urlopen",
                return_value=_FakeResponse(
                    {"ok": True, "accepted": True, "mode": "queue", "state": "accepted"}
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "未确认"):
                    server.send_workbuddy_bridge_prompt(
                        {
                            "bridge_url": "http://127.0.0.1:8767",
                            "token_file": str(token_file),
                        },
                        "session-1",
                        "继续",
                    )

    def test_workbuddy_bridge_health_uses_native_probe(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "workbuddy.db"
            db_path.touch()
            token_file = Path(temp_dir) / "bridge.token"
            token_file.write_text("workbuddy-token\n", encoding="utf-8")
            bridge = server.WorkBuddyBridge({
                "surface": "local",
                "db_path": str(db_path),
                "bridge_url": "http://127.0.0.1:8767",
                "token_file": str(token_file),
            })
            with patch(
                "server.probe_workbuddy_bridge",
                return_value={"ok": True, "version": "1.0.0"},
            ) as probe:
                health = bridge.health()
        probe.assert_called_once_with("http://127.0.0.1:8767")
        self.assertTrue(health["available"])
        self.assertIn("1.0.0", health["message"])

    def test_workbuddy_bridge_uses_native_http_instead_of_cli(self) -> None:
        bridge = server.WorkBuddyBridge({
            "surface": "local",
            "read_only": False,
            "bridge_url": "http://127.0.0.1:8767",
            "token_file": "/tmp/workbuddy.token",
        })
        with patch(
            "server.send_workbuddy_bridge_prompt",
            return_value={"accepted": True, "mode": "queue", "state": "running"},
        ) as send:
            with patch("server.subprocess.run") as run:
                result = bridge.send(bridge_request("workbuddy_local", "session-1", "继续"))
        send.assert_called_once()
        run.assert_not_called()
        self.assertTrue(result["accepted"])
        self.assertEqual(result["effective_model"], "session-default")

    def test_workbuddy_local_send_uses_resume_without_token(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            home = Path(temp_dir)
            projects_dir = home / "projects" / "project"
            projects_dir.mkdir(parents=True)
            session_id = "local-session-2"
            (projects_dir / f"{session_id}.jsonl").write_text("", encoding="utf-8")
            db_path = home / "workbuddy.db"
            connection = sqlite3.connect(db_path)
            connection.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, cwd TEXT)")
            connection.execute("INSERT INTO sessions VALUES (?, ?)", (session_id, str(home)))
            connection.commit()
            connection.close()
            completed = subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout='{"result":"ok"}\n',
                stderr="",
            )
            config = {
                "home": str(home),
                "db_path": str(db_path),
                "projects_dir": str(home / "projects"),
                "timeout_ms": 30000,
            }
            with patch("server.workbuddy_cli_command", return_value=["node", "cli.mjs"]):
                with patch("server.subprocess.run", return_value=completed) as run:
                    result = server.send_workbuddy_local_prompt(config, session_id, "继续")
        command = run.call_args.args[0]
        self.assertEqual(command[:7], ["node", "cli.mjs", "-p", "--resume", session_id, "--output-format", "json"])
        self.assertEqual(command[7], "继续")
        self.assertEqual(run.call_args.kwargs["env"]["WORKBUDDY_CONFIG_DIR"], str(home))
        self.assertTrue(result["accepted"])

    def test_workbuddy_bridge_returns_fixed_effective_model(self) -> None:
        bridge = server.WorkBuddyBridge({"surface": "local", "read_only": False})
        with patch(
            "server.send_workbuddy_bridge_prompt",
            return_value={"accepted": True, "mode": "queue", "state": "running"},
        ):
            result = bridge.send(bridge_request("workbuddy_local", "session-1", "继续"))
        self.assertEqual(result["effective_model"], "session-default")

    def test_retry_helper_retries_transport_error(self) -> None:
        responses = [server.URLError("temporary"), _FakeResponse({"ok": True})]
        with patch("server.urlopen", side_effect=responses) as mocked:
            result = server.request_json_with_retry(
                "https://example.test/api",
                timeout_seconds=1,
                retry_count=1,
            )
        self.assertEqual(result, {"ok": True})
        self.assertEqual(mocked.call_count, 2)

    def test_retry_helper_surfaces_auth_error_without_retry(self) -> None:
        error = server.HTTPError(
            "https://example.test/api",
            401,
            "Unauthorized",
            {},
            io.BytesIO(b'{"error":"bad token"}'),
        )
        self.addCleanup(error.close)
        with patch("server.urlopen", side_effect=error) as mocked:
            with self.assertRaises(server.BridgeAuthError):
                server.request_json_with_retry("https://example.test/api", retry_count=2)
        self.assertEqual(mocked.call_count, 1)

    def test_openclaw_mapping_and_send_modes(self) -> None:
        row = server.openclaw_session_row(
            {
                "sessionKey": "agent:main:test",
                "sessionId": "native-1",
                "displayName": "OpenClaw 测试",
                "cwd": "/tmp/openclaw",
                "updatedAt": "2026-11-17T10:00:00Z",
            }
        )
        messages = server.openclaw_context_messages(
            {"messages": [{"role": "user", "content": [{"type": "text", "text": "你好"}]}]}
        )
        bridge = server.OpenClawBridge(
            {"endpoint": "ws://127.0.0.1:18789", "read_only": False}
        )
        with patch("server.openclaw_rpc", return_value={"runId": "run-1"}) as rpc:
            result = bridge.send(
                bridge_request("openclaw", "agent:main:test", "继续", mode="steer")
            )
        params = rpc.call_args.args[2]
        self.assertEqual(row["session_id"], "agent:main:test")
        self.assertEqual(messages, [{"role": "user", "text": "你好"}])
        self.assertEqual(params["queueMode"], "steer")
        self.assertTrue(params["idempotencyKey"])
        self.assertEqual(result["mode"], "steer")
        self.assertEqual(result["effective_model"], "session-default")

    def test_openhands_mapping_and_send(self) -> None:
        row = server.openhands_session_row(
            {
                "id": "conversation-1",
                "title": "OpenHands 测试",
                "execution_status": "idle",
                "workspace": {"working_dir": "/tmp/openhands"},
                "updated_at": "2026-11-17T10:00:00Z",
            }
        )
        messages = server.openhands_context_messages(
            {
                "items": [
                    {"kind": "MessageEvent", "source": "agent", "content": "新回复"},
                    {"kind": "MessageEvent", "source": "user", "content": [{"type": "text", "text": "旧消息"}]},
                ]
            }
        )
        bridge = server.OpenHandsBridge({"endpoint": "http://127.0.0.1:3000", "read_only": False})
        with patch("server.openhands_request", return_value={"success": True}) as request:
            result = bridge.send(bridge_request("openhands", "conversation-1", "继续"))
        self.assertEqual(row["session_id"], "conversation-1")
        self.assertEqual([item["role"] for item in messages], ["user", "assistant"])
        self.assertEqual(request.call_args.kwargs["payload"]["role"], "user")
        self.assertEqual(request.call_args.kwargs["retry_count"], 0)
        self.assertEqual(result["mode"], "queue")
        self.assertEqual(result["effective_model"], "session-default")

    def test_cursor_mapping_and_send_modes(self) -> None:
        row = server.cursor_session_row(
            {
                "id": "bc-1",
                "name": "Cursor 测试",
                "status": "ACTIVE",
                "updatedAt": "2026-11-17T10:00:00Z",
            }
        )
        bridge = server.CursorBridge({"endpoint": "https://api.cursor.com", "read_only": False})
        with patch("server.cursor_request", return_value={"run": {"id": "run-1"}}) as request:
            result = bridge.send(bridge_request("cursor", "bc-1", "继续", mode="steer"))
        self.assertEqual(row["session_id"], "bc-1")
        self.assertEqual(request.call_args.args[1:3], ("POST", "/v1/agents/bc-1/runs"))
        self.assertEqual(request.call_args.args[3]["delivery"], "steer")
        self.assertEqual(result["mode"], "steer")
        self.assertEqual(result["effective_model"], "session-default")

    def test_copilot_task_is_metadata_only(self) -> None:
        task = server.copilot_task_session(
            {
                "id": "task-1",
                "name": "Copilot 测试",
                "state": "in_progress",
                "html_url": "https://github.com/example/repo/agents/task-1",
                "updated_at": "2026-11-17T10:00:00Z",
            }
        )
        bridge = server.CopilotBridge({"auth_ref": "GITHUB_TOKEN"})
        self.assertEqual(task["repo"], "example/repo")
        self.assertEqual(task["session_id"], "example/repo#task-1")
        self.assertFalse(bridge.capabilities()["send"])
        self.assertEqual(bridge.capabilities()["context_mode"], "metadata")

    def test_gemini_session_parser_and_send(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            chats = root / "project-hash" / "chats"
            chats.mkdir(parents=True)
            session_id = "gemini-session-1"
            (chats / f"{session_id}.json").write_text(
                json.dumps(
                    {
                        "title": "Gemini 测试",
                        "cwd": "/tmp/gemini",
                        "history": [
                            {"role": "user", "content": "你好"},
                            {"role": "model", "content": "你好，我在。"},
                        ],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            bridge = server.GeminiBridge(
                {
                    "bin": "gemini-test",
                    "sessions_dir": str(root),
                    "read_only": False,
                }
            )
            with patch("server.shutil.which", return_value="/usr/local/bin/gemini-test"):
                sessions = bridge.list_sessions(5)
                packet = bridge.build_context_packet(session_id)
            completed = subprocess.CompletedProcess(args=[], returncode=0, stdout="ok\n", stderr="")
            with patch("server.subprocess.run", return_value=completed) as run:
                result = bridge.send(bridge_request("gemini", session_id, "继续"))
        self.assertEqual(sessions[0]["source"], "gemini")
        self.assertTrue(packet["available"])
        command = run.call_args.args[0]
        self.assertEqual(command[:3], ["gemini-test", "--resume", session_id])
        self.assertEqual(command[3:], ["-p", "继续"])
        self.assertTrue(result["accepted"])
        self.assertEqual(result["effective_model"], "session-default")

    def test_devin_mapping_and_send(self) -> None:
        row = server.devin_session_row(
            {
                "devin_id": "devin-1",
                "title": "Devin 测试",
                "status": "running",
                "updated_at": "2026-11-17T10:00:00Z",
            }
        )
        bridge = server.DevinBridge(
            {"organization_id": "org-1", "read_only": False, "auth_ref": "DEVIN_API_KEY"}
        )
        with patch("server.devin_request", return_value={"ok": True}) as request:
            result = bridge.send(bridge_request("devin", "devin-1", "继续"))
        self.assertEqual(row["session_id"], "devin-1")
        self.assertIn("/v3/organizations/org-1/sessions/devin-1/messages", request.call_args.args[2])
        self.assertEqual(result["mode"], "queue")
        self.assertEqual(result["effective_model"], "session-default")

    def test_doubao_work_is_read_only(self) -> None:
        bridge = server.DoubaoWorkBridge({"script": ""})
        self.assertFalse(bridge.capabilities()["list_sessions"])
        self.assertFalse(bridge.capabilities()["send"])
        self.assertTrue(bridge.health()["available"])
        with self.assertRaises(ValueError):
            bridge.send(bridge_request("doubao_work", "session-1", "不要发送"))

    def test_prompt_sidecar_mcp_exposes_only_read_tools(self) -> None:
        root = Path(__file__).resolve().parents[1]
        scripts = (root / "backend" / "mcp_server.py", root / "scripts" / "prompt_sidecar_mcp.py")
        messages = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}),
            ]
        ) + "\n"
        for script in scripts:
            with self.subTest(script=script):
                completed = subprocess.run(
                    [sys.executable, str(script)],
                    input=messages,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)
                responses = [json.loads(line) for line in completed.stdout.splitlines()]
                tools = responses[1]["result"]["tools"]
                self.assertEqual({tool["name"] for tool in tools}, {
                    "prompt_sidecar_health",
                    "prompt_sidecar_sessions",
                    "prompt_sidecar_context",
                })

    def test_codex_app_server_thread_mapping(self) -> None:
        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def list_threads(self, limit):
                return [
                    {
                        "id": "thread-1",
                        "name": "会话一",
                        "preview": "preview",
                        "cwd": "/tmp/project",
                        "path": "/tmp/rollout.jsonl",
                        "updatedAt": 1_700_000_000,
                        "recencyAt": 1_700_000_100,
                    }
                ]

        with patch("server.CodexAppServerClient", FakeClient):
            sessions = server.list_codex_app_server_threads(1)
        self.assertEqual(sessions[0]["session_id"], "thread-1")
        self.assertEqual(sessions[0]["source"], "codex")
        self.assertEqual(sessions[0]["cwd"], "/tmp/project")

    def test_codex_model_catalog_uses_app_server_defaults_and_hides_hidden_models(self) -> None:
        models, default_model_id = server.normalize_codex_model_catalog([
            {
                "id": "model-default",
                "model": "model-default",
                "displayName": "Default",
                "description": "Default model",
                "isDefault": True,
                "hidden": False,
            },
            {
                "id": "model-hidden",
                "model": "model-hidden",
                "displayName": "Hidden",
                "description": "",
                "isDefault": False,
                "hidden": True,
            },
        ])
        self.assertEqual(default_model_id, "model-default")
        self.assertEqual([item["id"] for item in models], ["model-default"])
        self.assertEqual(models[0]["label"], "Default")

    def test_create_codex_session_returns_thread_and_effective_model(self) -> None:
        class FakeClient:
            instance = None

            def __init__(self, *args, **kwargs):
                FakeClient.instance = self

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def start_thread(self, cwd, model_id):
                self.params = {"cwd": cwd, "model": model_id}
                return {
                    "thread": {
                        "id": "thread-new",
                        "sessionId": "thread-new",
                        "cwd": cwd,
                        "model": model_id,
                        "preview": "",
                    },
                    "model": model_id,
                    "modelProvider": "custom",
                }

            def set_thread_name(self, thread_id, name):
                self.name_params = {"thread_id": thread_id, "name": name}

        with tempfile.TemporaryDirectory() as project_dir:
            rollout = Path(project_dir) / "rollout-thread-new.jsonl"
            rollout.write_text("{}\n", encoding="utf-8")
            with patch("server.CodexAppServerClient", FakeClient):
                with patch("server.query_thread", return_value={
                    "session_id": "thread-new",
                    "title": "Sidecar Worker · worker test · hread-new",
                    "rollout_path": str(rollout),
                }):
                    result = server.create_codex_session(
                        model_id="model-default",
                        cwd=project_dir,
                        title="Sidecar Worker · worker test",
                    )
        self.assertEqual(result["session_id"], "thread-new")
        self.assertEqual(result["model_id"], "model-default")
        self.assertEqual(result["cwd"], str(Path(project_dir).resolve()))
        client = FakeClient.instance
        self.assertEqual(client.name_params["thread_id"], "thread-new")
        self.assertIn("Sidecar Worker · worker test", client.name_params["name"])

    def test_create_codex_session_rejects_unpersisted_thread(self) -> None:
        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def start_thread(self, cwd, model_id):
                return {"thread": {"id": "thread-new", "cwd": cwd}, "model": model_id}

            def set_thread_name(self, thread_id, name):
                return None

        with tempfile.TemporaryDirectory() as project_dir:
            with patch("server.CodexAppServerClient", FakeClient):
                with patch("server.query_thread", return_value=None):
                    with self.assertRaisesRegex(RuntimeError, "未能持久化"):
                        server.create_codex_session(cwd=project_dir)

    def test_create_codex_session_uses_daemon_and_read_only_thread(self) -> None:
        class FakeClient:
            instance = None

            def __init__(self, *args, **kwargs):
                self.init_kwargs = kwargs
                FakeClient.instance = self

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def start_thread(self, cwd, model_id, **kwargs):
                self.start_kwargs = kwargs
                return {
                    "thread": {"id": "thread-ro", "sessionId": "thread-ro", "cwd": cwd},
                    "model": model_id or "default-model",
                }

            def set_thread_name(self, thread_id, name):
                return None

        with tempfile.TemporaryDirectory() as project_dir:
            rollout = Path(project_dir) / "rollout-thread-ro.jsonl"
            rollout.write_text("{}\n", encoding="utf-8")
            with patch("server.ensure_codex_app_server_daemon") as ensure, patch(
                "server.CodexAppServerClient", FakeClient,
            ), patch("server.query_thread", return_value={
                "session_id": "thread-ro",
                "title": "read-only worker",
                "rollout_path": str(rollout),
            }):
                result = server.create_codex_session(
                    cwd=project_dir,
                    codex_home=Path(project_dir) / ".codex",
                    read_only=True,
                )

        ensure.assert_called_once()
        client = FakeClient.instance
        self.assertEqual(client.start_kwargs, {"read_only": True})
        self.assertEqual(
            client.init_kwargs["daemon_socket"],
            Path(project_dir) / ".codex" / "app-server-control" / "app-server-control.sock",
        )
        self.assertEqual(result["session_id"], "thread-ro")

    def test_codex_app_server_model_list_paginates_and_thread_start_is_explicit(self) -> None:
        client = server.CodexAppServerClient(binary="codex-test")
        responses = [
            {"data": [{"id": "one"}], "nextCursor": "next-page"},
            {"data": [{"id": "two"}], "nextCursor": None},
            {},
        ]
        with patch.object(client, "request", side_effect=responses) as request:
            models = client.list_models(2)
            client.start_thread("/tmp/project", "model-default")
        self.assertEqual([model["id"] for model in models], ["one", "two"])
        self.assertEqual(request.call_args_list[1].args[1]["cursor"], "next-page")
        self.assertEqual(request.call_args_list[2].args, (
            "thread/start",
            {
                "cwd": "/tmp/project",
                "allowProviderModelFallback": False,
                "model": "model-default",
            },
        ))

    def test_codex_app_server_sets_thread_name(self) -> None:
        client = server.CodexAppServerClient(binary="codex-test")
        with patch.object(client, "request", return_value={}) as request:
            client.set_thread_name("thread-one", "Sidecar Worker")
        request.assert_called_once_with("thread/name/set", {
            "threadId": "thread-one",
            "name": "Sidecar Worker",
        })

    def test_codex_app_server_uses_daemon_websocket_without_stdout_process(self) -> None:
        class FakeWebSocket:
            def __init__(self):
                self.sent = []
                self.messages = [
                    json.dumps({"id": 0, "result": {"userAgent": "codex-test"}}),
                    json.dumps({"method": "configWarning", "params": {}}),
                    json.dumps({"id": 1, "result": {"ok": True}}),
                ]

            def send(self, payload):
                self.sent.append(json.loads(payload))

            def recv(self, timeout=None):
                return self.messages.pop(0)

            def close(self):
                return None

        websocket = FakeWebSocket()
        client = server.CodexAppServerClient(
            binary="codex-test",
            daemon_socket=Path("/tmp/codex-control.sock"),
        )
        connect = Mock(return_value=websocket)
        with patch.dict(sys.modules, {
            "websockets.sync.client": SimpleNamespace(unix_connect=connect),
        }):
            with client:
                result = client.request("thread/list", {"limit": 1})

        self.assertEqual(result, {"ok": True})
        self.assertIsNone(client.process)
        self.assertEqual(connect.call_args.args[0], "/tmp/codex-control.sock")
        self.assertEqual([message["method"] for message in websocket.sent], [
            "initialize", "initialized", "thread/list",
        ])

    def test_codex_app_server_read_only_thread_and_turn_params(self) -> None:
        client = server.CodexAppServerClient(binary="codex-test")
        with patch.object(client, "request", side_effect=[{}, {}]) as request:
            client.start_thread("/tmp/project", "model-default", read_only=True)
            client.start_turn(
                "thread-one",
                "只读分析",
                model_id="model-default",
                read_only=True,
                client_user_message_id="client-one",
                turn_trigger="queue",
            )
        self.assertEqual(request.call_args_list, [
            call("thread/start", {
                "cwd": "/tmp/project",
                "allowProviderModelFallback": False,
                "model": "model-default",
                "sandbox": "read-only",
                "approvalPolicy": "never",
            }),
            call("turn/start", {
                "threadId": "thread-one",
                "input": [{"type": "text", "text": "只读分析"}],
                "model": "model-default",
                "clientUserMessageId": "client-one",
                "turnTrigger": "queue",
                "sandboxPolicy": {"type": "readOnly", "networkAccess": False},
                "approvalPolicy": "never",
            }),
        ])


if __name__ == "__main__":
    unittest.main()
