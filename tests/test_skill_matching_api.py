"""Exercise native cache reuse and the two generation APIs without external providers."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

import test_standalone_api as standalone
from test_turn_continuation_api import ANCHOR, TEXT
import server


class SkillMatchingApiTests(unittest.TestCase):
    setUpClass = classmethod(standalone.StandaloneApiTests.setUpClass.__func__)
    tearDownClass = classmethod(standalone.StandaloneApiTests.tearDownClass.__func__)
    request = standalone.StandaloneApiTests.request

    def setUp(self) -> None:
        standalone.StandaloneApiTests.setUp(self)
        self.enterContext(patch.object(server, "SKILL_CATALOGS", server.SkillCatalogCache()))
        self.enterContext(patch.object(server, "TURN_CONTINUATION", server.TurnContinuation()))
        self.enterContext(patch.object(
            server, "load_runtime_config", return_value={"provider": "fixture", "model": "test"},
        ))
        self.model = self.enterContext(patch.object(server, "call_model"))
        self.bridge.source = "codex"
        self.bridge.adapter = "codex"
        self.bridge.project_runtime.return_value = {}
        self.bridge.turn_scope.return_value = ("codex", "fixture")
        self.bridge.skill_catalog_namespace.return_value = ("codex", "fixture")
        self.bridge.skill_catalog_target.side_effect = lambda packet: (
            ("cwd", packet["cwd"]) if packet.get("cwd") else None
        )
        self.bridge.capabilities.return_value["turn_continuation"] = {"analysis": True}
        self.bridge.build_context_packet.side_effect = lambda session_id: {
            **self.packet, "session_id": session_id, "cwd": f"/fixture/{session_id}",
        }
        self.bridge.read_turns.return_value = {
            "status": "ready", "revision": "rev-one", "anchor": ANCHOR,
            "history": [], "latest_turn_id": ANCHOR["turn_id"], "turns": [],
        }
        self.bridge.list_skills.side_effect = lambda path, **_: [
            {"name": "upgrade-check" if path.endswith("session-one") else "other-project",
             "scope": "project", "description": "Verify settings across an upgrade.",
             "source": "repo", "enabled": True},
            {"name": "disabled-skill", "scope": "platform", "description": "Unused.",
             "source": "user", "enabled": False},
            {"name": "好好说话", "scope": "platform", "description": "用易懂的中文写汇报。",
             "source": "plugin", "enabled": True},
        ]

    def post(self, path: str, session_id: str = "session-one", **extra) -> dict:
        status, result = self.request("POST", path, {
            "source": "codex", "session_id": session_id, **extra,
        })
        self.assertEqual(status, 200, result)
        return result

    def prime(self, session_id: str = "session-one", **extra) -> dict:
        return self.post("/api/context-overview", session_id, **extra)["skills"]

    def model_catalog(self) -> dict:
        return json.loads(self.model.call_args.args[0].rsplit("SKILL_CANDIDATES_JSON:\n", 1)[1])

    def test_polish_uses_cached_metadata_and_keeps_recommendations_out_of_the_draft(self):
        self.assertEqual(self.prime()["status"], "ready")
        self.model.return_value = json.dumps({
            "polished": "验证配置是否保留，并用易懂的中文报告结果。",
            "skill_recommendations": [
                {"id": "skill-1", "step": "验证升级前后的配置差异"},
                {"id": "skill-2", "step": "用易懂的中文汇报验证结果"},
                {"id": "invented", "step": "新增部署任务"},
                {"id": "skill-1", "step": "重复"},
            ],
        })
        result = self.post("/api/polish", draft="验证配置是否保留，用易懂的中文报告结果")
        self.bridge.list_skills.assert_called_once()
        self.assertEqual(self.model_catalog(), {"scope": "cwd", "status": "ready", "items": [
            {"id": "skill-1", "name": "upgrade-check", "scope": "project",
             "description": "Verify settings across an upgrade."},
            {"id": "skill-2", "name": "好好说话", "scope": "platform",
             "description": "用易懂的中文写汇报。"},
        ]})
        self.assertEqual(result["polished"], "验证配置是否保留，并用易懂的中文报告结果。")
        self.assertEqual(result["skill_matching"], {"status": "ready", "recommendations": [
            {"id": "skill-1", "name": "upgrade-check", "scope": "project",
             "step": "验证升级前后的配置差异"},
            {"id": "skill-2", "name": "好好说话", "scope": "platform",
             "step": "用易懂的中文汇报验证结果"},
        ]})

    def test_expressly_named_skill_is_kept_and_no_match_leaves_a_normal_prompt(self):
        self.prime()
        for draft, polished in [
            ("汇报时用「好好说话」", "提交结果，汇报时使用「好好说话」技能。"),
            ("打个招呼", "请用一句话打个招呼。"),
        ]:
            with self.subTest(draft=draft):
                self.model.return_value = json.dumps({
                    "polished": polished, "skill_recommendations": [],
                })
                result = self.post("/api/polish", draft=draft)
                prompt = self.model.call_args.args[0]
                self.assertIn(draft, prompt)
                self.assertIn("Preserve explicitly named skills and their intended use", prompt)
                self.assertIn("specific step already required", prompt)
                self.assertEqual(result["polished"], polished)
                self.assertEqual(result["skill_matching"]["recommendations"], [])

    def test_target_switch_and_failed_refresh_keep_catalogs_isolated(self):
        self.prime()
        self.model.return_value = "普通润色"
        uncached = self.post("/api/polish", "session-two", draft="准备发布说明")
        self.assertEqual(uncached["skill_matching"]["status"], "not_loaded")
        self.assertNotIn("upgrade-check", self.model.call_args.args[0])
        self.bridge.list_skills.assert_called_once()

        self.prime("session-two")
        self.model.return_value = json.dumps({"polished": "草稿", "skill_recommendations": []})
        self.post("/api/polish", "session-two", draft="准备发布说明")
        self.assertEqual(self.model_catalog()["items"][0]["name"], "other-project")

        self.bridge.list_skills.side_effect = RuntimeError("bridge down")
        self.assertEqual(self.prime("session-three")["status"], "error")
        self.model.return_value = "普通润色"
        failed = self.post("/api/polish", "session-three", draft="准备发布说明")
        self.assertEqual(failed["skill_matching"], {"status": "error", "recommendations": []})
        self.assertEqual(failed["polished"], "普通润色")

        self.assertEqual(self.prime(refresh_skills=True)["status"], "stale")
        self.model.return_value = json.dumps({
            "polished": "验证配置。", "skill_recommendations": [{"id": "skill-1", "step": "核对配置"}],
        })
        stale = self.post("/api/polish", draft="验证配置")
        self.assertEqual(stale["skill_matching"]["status"], "stale")
        self.assertEqual(stale["skill_matching"]["recommendations"][0]["name"], "upgrade-check")
        self.assertEqual(self.bridge.list_skills.call_count, 4)

    def test_next_step_uses_same_catalog_on_initial_and_clarified_generation(self):
        self.prime()
        self.model.return_value = json.dumps({
            "status": "needs_user_decision", "questions": ["请选择验证范围"],
            "skill_recommendations": [{"id": "skill-1", "step": "验证升级"}],
        })
        initial = self.post("/api/next-step")
        self.assertEqual(initial["skill_matching"]["recommendations"], [])
        self.assertEqual(self.model_catalog()["items"][0]["name"], "upgrade-check")
        self.model.return_value = json.dumps({
            "status": "ready", "request_text": TEXT,
            "skill_recommendations": [{"id": "skill-1", "step": "核对升级前后的配置差异"}],
        })
        revised = self.post(
            "/api/next-step", analysis_id=initial["analysis_id"], answer="只验证本机",
            polish_provider="custom", polish_model="fast",
        )
        self.assertIn("只验证本机", self.model.call_args.args[0])
        self.assertEqual(self.model.call_args.kwargs, {"provider_name": "custom", "model_id": "fast"})
        self.assertEqual(self.model_catalog()["items"][0]["name"], "upgrade-check")
        self.assertEqual(revised["request_text"], TEXT)
        self.assertEqual(revised["skill_matching"]["recommendations"][0]["name"], "upgrade-check")
        self.bridge.list_skills.assert_called_once()
        self.bridge.send.assert_not_called()

    def test_opt_out_keeps_named_skill_policy_but_omits_catalog(self):
        self.prime()
        self.model.return_value = "用「好好说话」写汇报。"
        result = self.post("/api/polish", draft="汇报时用「好好说话」", use_context=False)
        prompt = self.model.call_args.args[0]
        self.assertIn("Preserve explicitly named skills and their intended use", prompt)
        self.assertNotIn("SKILL_CANDIDATES_JSON", prompt)
        self.assertEqual(result["polished"], "用「好好说话」写汇报。")
        self.assertEqual(result["skill_matching"]["status"], "disabled")

    def test_plain_fallback_keeps_selected_model_and_drops_unparseable_recommendations(self):
        self.prime()
        self.model.side_effect = ["unstructured result", "验证升级配置。"]
        result = self.post("/api/polish", draft="验证升级配置",
                           polish_provider="custom", polish_model="fast")
        self.assertEqual(result["polished"], "验证升级配置。")
        self.assertEqual(result["skill_matching"]["recommendations"], [])
        first, second = self.model.call_args_list
        self.assertIn("SKILL_CANDIDATES_JSON", first.args[0])
        self.assertNotIn("SKILL_CANDIDATES_JSON", second.args[0])
        self.assertEqual(first.kwargs, second.kwargs)

    def test_legacy_next_step_can_recommend_but_never_for_a_completed_task(self):
        self.prime()
        self.bridge.capabilities.return_value.pop("turn_continuation")
        model_result = {
            "status": "ready",
            "recommended_next_step": {"scope": ["核对升级配置"]},
            "skill_recommendations": [{"id": "skill-1", "step": "核对升级配置"}],
        }
        self.model.return_value = json.dumps(model_result)
        result = self.post("/api/next-step")
        self.assertIn("核对升级配置", result["final_prompt"])
        self.assertNotIn("upgrade-check", result["final_prompt"])
        self.assertEqual(result["skill_matching"]["recommendations"][0]["name"], "upgrade-check")
        self.assertIn("Preserve explicitly named skills", self.model.call_args.args[0])
        self.model.return_value = json.dumps({**model_result, "status": "completed"})
        completed = self.post("/api/next-step")
        self.assertEqual(completed["skill_matching"]["recommendations"], [])

    def test_dsh_uses_its_session_catalog_even_with_a_shared_working_directory(self):
        dsh = server.DshBridge({})
        self.resolve.return_value = dsh
        self.enterContext(patch.object(dsh, "build_context_packet", side_effect=lambda sid: {
            **self.packet, "session_id": sid, "source": "dsh",
        }))
        self.enterContext(patch.object(dsh, "read_turns", return_value=self.bridge.read_turns.return_value))
        native = self.enterContext(patch.object(server, "read_dsh_skill_catalog", side_effect=lambda sid, *_: [
            {"name": f"{sid}-skill", "description": "核对配置"},
        ]))
        self.assertEqual(self.prime("session-one", source="dsh")["scope"], "session")
        self.assertEqual(self.prime("session-two", source="dsh")["scope"], "session")
        self.model.return_value = json.dumps({
            "status": "ready", "request_text": TEXT,
            "skill_recommendations": [{"id": "skill-1", "step": "核对配置"}],
        })
        result = self.post("/api/next-step", "session-two", source="dsh")
        catalog = self.model_catalog()
        self.assertEqual(catalog["scope"], "session")
        self.assertEqual([item["name"] for item in catalog["items"]], ["session-two-skill"])
        self.assertEqual(result["skill_matching"]["recommendations"][0]["name"], "session-two-skill")
        self.assertEqual(native.call_count, 2)
