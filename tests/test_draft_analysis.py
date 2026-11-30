from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from draft_analysis import (  # noqa: E402
    DRAFT_ANALYSIS_CONTRACT,
    DRAFT_ANALYSIS_FIELDS,
    normalize_draft_analysis,
    unavailable_draft_analysis,
)


class DraftAnalysisTests(unittest.TestCase):
    def test_normalizes_all_fields_and_computes_status(self) -> None:
        result = normalize_draft_analysis({
            "input_type": "bug_report",
            "task_goal": {
                "items": [{
                    "text": "修复登录接口返回 500",
                    "source": "draft",
                    "evidence": "登录一直报错",
                }],
                "status": "missing",
            },
            "context": {
                "items": [{"text": "沿用现有 auth 模块", "source": "context"}],
            },
            "constraints": {
                "items": [{"text": "先不要修改数据库", "source": "draft"}],
            },
            "expected_output": {
                "items": [{"text": "给出修改后的 diff", "source": "inferred"}],
            },
            "acceptance_criteria": {"items": []},
            "open_questions": ["是否需要支持旧版客户端？"],
            "assumptions": ["按现有接口返回格式修复"],
        })

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["input_type"], "bug_report")
        self.assertEqual(result["analysis_mode"], "structured_extraction")
        self.assertEqual(result["task_goal"]["status"], "explicit")
        self.assertEqual(result["context"]["status"], "explicit")
        self.assertEqual(result["constraints"]["status"], "explicit")
        self.assertEqual(result["expected_output"]["status"], "inferred")
        self.assertEqual(result["acceptance_criteria"]["status"], "missing")
        self.assertEqual(result["missing_fields"], ["acceptance_criteria"])
        self.assertEqual(
            result["open_questions"],
            ["是否需要支持旧版客户端？"],
        )

    def test_accepts_overlapping_fields_and_string_items(self) -> None:
        result = normalize_draft_analysis({
            "input_type": "unexpected_type",
            "context": {"items": ["沿用 auth 模块"]},
            "constraints": {"items": ["沿用 auth 模块", "保持现有 API 兼容"]},
        })

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["input_type"], "general")
        self.assertEqual(result["context"]["status"], "inferred")
        self.assertEqual(result["constraints"]["status"], "inferred")
        self.assertEqual(
            result["context"]["items"][0]["text"],
            "沿用 auth 模块",
        )
        self.assertEqual(
            result["constraints"]["items"][0]["text"],
            "沿用 auth 模块",
        )

    def test_unavailable_shape_keeps_all_fields(self) -> None:
        result = unavailable_draft_analysis("模型只返回了纯文本")

        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["input_type"], "unknown")
        self.assertEqual(result["analysis_mode"], "structured_extraction")
        self.assertEqual(result["missing_fields"], list(DRAFT_ANALYSIS_FIELDS))
        for field in DRAFT_ANALYSIS_FIELDS:
            self.assertEqual(result[field], {"items": [], "status": "missing"})
        self.assertEqual(result["reason"], "模型只返回了纯文本")

    def test_contract_names_all_fields_and_paraphrase_rules(self) -> None:
        for field in DRAFT_ANALYSIS_FIELDS:
            self.assertIn(field, DRAFT_ANALYSIS_CONTRACT)
        for phrase in (
            "先别动数据库",
            "沿用 auth 模块",
            "最后给出 diff",
            "测试跑通才算完成",
            "A statement may contribute to more than one field",
        ):
            self.assertIn(phrase, DRAFT_ANALYSIS_CONTRACT)


if __name__ == "__main__":
    unittest.main()
