"""Protect the document structure used for side-by-side prompt comparison."""

from html.parser import HTMLParser
from pathlib import Path
import unittest


class LayoutParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.sections: list[str] = []
        self.parents: dict[str, tuple[str, ...]] = {}
        self.order: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "section":
            self.sections.append(attributes.get("class") or "")
        element_id = attributes.get("id")
        if element_id:
            self.parents[element_id] = tuple(self.sections)
            self.order.append(element_id)

    def handle_endtag(self, tag: str) -> None:
        if tag == "section":
            self.sections.pop()


class ComparisonLayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self.layout = LayoutParser()
        html = Path(__file__).resolve().parents[1] / "frontend" / "index.html"
        self.layout.feed(html.read_text(encoding="utf-8"))

    def test_shared_session_setup_keeps_project_controls_in_picker(self) -> None:
        session_section = self.layout.parents["binding-summary"]
        self.assertEqual(session_section[-1].split(), ["column", "workspace-session"])
        self.assertEqual(self.layout.parents["use-context"], session_section)
        self.assertLess(self.layout.order.index("use-context"), self.layout.order.index("draft"))
        for element_id in ["new-session-controls", "new-session-model", "new-session-button"]:
            self.assertEqual(
                self.layout.parents[element_id], self.layout.parents["session-new-project"],
            )
            self.assertNotEqual(self.layout.parents[element_id], session_section)
            self.assertGreater(
                self.layout.order.index(element_id), self.layout.order.index("session-modal"),
            )

        self.assertNotIn("project-space", self.layout.parents)
        self.assertEqual(self.layout.parents["session-project-config"][-1].split(), ["session-project-config", "hidden"])
        for element_id in ["project-root", "project-target-files", "project-references", "project-rules"]:
            self.assertEqual(self.layout.parents[element_id], ("session-project-config hidden",))

        draft_section = self.layout.parents["draft"]
        result_section = self.layout.parents["result"]
        self.assertIn("input-column", draft_section[-1].split())
        self.assertEqual(result_section[-1].split(), ["column", "output-column"])
        self.assertNotEqual(draft_section, result_section)
        self.assertNotEqual(draft_section, session_section)

    def test_plan_annotations_live_in_the_plan_column(self) -> None:
        self.assertIn("next-step-column", self.layout.parents)
        for element_id in [
            "continuation-panel", "next-step-panel", "next-step-plan",
            "skill-recommendations", "next-step-plan-refresh",
        ]:
            self.assertTrue(
                any("column plan-column" == classes
                    for classes in self.layout.parents[element_id]),
                f"{element_id} must be inside plan-column",
            )
            self.assertGreater(
                self.layout.order.index(element_id), self.layout.order.index("result"),
            )
        self.assertNotIn("column plan-column", self.layout.parents["result"])

    def test_column_collapse_controls_are_present_and_ordered(self) -> None:
        for element_id in ["draft-collapse", "plan-collapse"]:
            self.assertIn(element_id, self.layout.order)
        self.assertLess(
            self.layout.order.index("draft-collapse"), self.layout.order.index("result"),
        )
        self.assertGreater(
            self.layout.order.index("plan-collapse"), self.layout.order.index("result"),
        )

    def test_moving_controls_does_not_duplicate_their_ids(self) -> None:
        self.assertEqual(len(self.layout.order), len(set(self.layout.order)))


if __name__ == "__main__":
    unittest.main()
