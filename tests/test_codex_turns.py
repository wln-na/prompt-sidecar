from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from backend.codex_turns import read_codex_turns


SESSION = "synthetic-session"
FIRST = "synthetic-first-turn"
SECOND = "synthetic-second-turn"


def event(kind: str, turn: str | None = None, **payload: object) -> dict:
    if turn is not None:
        payload["turn_id"] = turn
    return {"type": "event_msg", "payload": {"type": kind, **payload}}


def user(turn: str, text: str, **extra: object) -> dict:
    return event(
        "item_completed", turn, thread_id=SESSION,
        item={"type": "UserMessage", "content": [{"type": "text", "text": text}]},
        **extra,
    )


def agent(turn: str, text: str, phase: str = "final_answer") -> dict:
    return event(
        "item_completed", turn, thread_id=SESSION,
        item={"type": "AgentMessage", "phase": phase,
              "content": [{"type": "Text", "text": text}]},
    )


def completed(turn: str, request: str = "Request", result: str = "Result") -> list[dict]:
    return [
        event("task_started", turn), user(turn, request), agent(turn, result),
        event("task_complete", turn, last_agent_message=result),
    ]


class CodexTurnsTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "rollout.jsonl"
        self.write({"type": "session_meta", "payload": {"id": SESSION}})

    def write(self, *records: dict) -> None:
        with self.path.open("a", encoding="utf-8") as stream:
            for record in records:
                stream.write(json.dumps(record) + "\n")

    def read(self) -> dict:
        return read_codex_turns(self.path, SESSION)

    def test_matches_explicit_items_and_uses_last_human_request(self) -> None:
        self.write(
            event("task_started", FIRST),
            user(FIRST, "Original request"),
            agent(FIRST, "Still working", "commentary"),
            event("item_completed", FIRST, item={"type": "Reasoning", "raw_content": "private"}),
            user(FIRST, "  Keep this exact\n"),
            agent(FIRST, "Final result"),
            event("task_complete", FIRST, last_agent_message="Final result"),
        )

        result = self.read()
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["latest_turn_id"], FIRST)
        self.assertEqual(result["anchor"]["turn_id"], FIRST)
        self.assertEqual(result["anchor"]["user_request"], "  Keep this exact\n")
        self.assertEqual(result["anchor"]["final_result"], "Final result")
        self.assertEqual(result["anchor"]["evidence"], [
            "task_started", "item_completed.UserMessage",
            "item_completed.AgentMessage.final_answer", "task_complete",
        ])
        self.assertEqual(result["turns"], [{
            "turn_id": FIRST,
            "user_requests": ["Original request", "  Keep this exact\n"],
            "client_ids": [],
            "status": "ready",
            "final_result": "Final result",
        }])
        self.assertEqual(result["history"], [])

    def test_user_message_client_id_is_exposed_for_queue_correlation(self) -> None:
        self.write(
            event("task_started", FIRST),
            event(
                "item_completed", FIRST, thread_id=SESSION,
                item={
                    "type": "UserMessage", "id": "message-one",
                    "client_id": "queue-one",
                    "content": [{"type": "text", "text": "Request"}],
                },
            ),
            agent(FIRST, "Result"),
            event("task_complete", FIRST, last_agent_message="Result"),
        )
        observation = self.read()["turns"][0]
        self.assertEqual(observation["client_ids"], ["queue-one"])
        self.assertEqual(observation["status"], "ready")
        self.assertEqual(observation["final_result"], "Result")

    def test_completed_automatic_continuation_uses_previous_human_request(self) -> None:
        self.write(
            *completed(FIRST, request="Implement the remaining task", result="First result"),
            event("task_started", SECOND),
            agent(SECOND, "Automatic continuation result"),
            event(
                "task_complete", SECOND,
                last_agent_message="Automatic continuation result",
            ),
        )

        result = self.read()

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["anchor"]["turn_id"], SECOND)
        self.assertEqual(result["anchor"]["user_request"], "Implement the remaining task")
        self.assertEqual(result["anchor"]["final_result"], "Automatic continuation result")
        self.assertIn("automatic_continuation", result["anchor"]["evidence"])

    def test_running_and_aborted_turn_never_fall_back_to_previous_answer(self) -> None:
        self.write(*completed(FIRST), event("task_started", SECOND), user(SECOND, "Queued"))
        running = self.read()
        self.assertEqual(running["status"], "in_progress")
        self.assertIsNone(running["anchor"])
        self.assertEqual(running["latest_turn_id"], SECOND)
        self.assertEqual(running["turns"][-1]["user_requests"], ["Queued"])
        self.assertEqual(running["history"][0]["user_request"], "Request")

        self.write(agent(SECOND, "Do not anchor"), event("turn_aborted", SECOND))
        aborted = self.read()
        self.assertEqual(aborted["status"], "insufficient_context")
        self.assertIsNone(aborted["anchor"])
        self.assertNotEqual(aborted["revision"], running["revision"])

    def test_revision_tracks_new_user_input_and_completion_but_not_telemetry(self) -> None:
        self.write(*completed(FIRST))
        original = self.read()["revision"]
        self.write(event("token_count", FIRST, timestamp="changed"))
        self.write(agent(FIRST, "Unrelated commentary", "commentary"))
        self.assertEqual(self.read()["revision"], original)

        self.write(event("task_started", SECOND, started_at=23))
        started = self.read()["revision"]
        self.write(user(SECOND, "Queued"))
        requested = self.read()["revision"]
        self.assertNotEqual(started, original)
        self.assertNotEqual(requested, started)
        self.write(agent(SECOND, "Answer"), event("task_complete", SECOND))
        self.assertNotEqual(self.read()["revision"], requested)

    def test_rollback_fences_old_anchors_and_queue_observations(self) -> None:
        self.write(*completed(FIRST), *completed(SECOND))
        original = self.read()["revision"]
        self.write(event("thread_rolled_back", num_turns=1))
        rolled_back = self.read()
        self.assertEqual(rolled_back["status"], "insufficient_context")
        self.assertIsNone(rolled_back["anchor"])
        self.assertEqual(rolled_back["turns"], [])
        self.assertNotEqual(rolled_back["revision"], original)
        self.write(agent(SECOND, "Delayed"), event("task_complete", SECOND))
        self.assertEqual(self.read()["status"], "insufficient_context")
        self.write(*completed("synthetic-fresh-turn"))
        self.assertEqual(self.read()["status"], "ready")

    def test_completion_error_and_final_before_last_user_are_independently_rejected(self) -> None:
        for middle, finish in [
            ([user(FIRST, "Second request")], event("task_complete", FIRST)),
            ([], event("task_complete", FIRST, error={"message": "Synthetic error"})),
            ([], event("task_complete", FIRST, last_agent_message="Conflicting result")),
        ]:
            with self.subTest(finish=finish):
                self.path.write_text("", encoding="utf-8")
                self.write(event("task_started", FIRST), user(FIRST, "Request"),
                           agent(FIRST, "Early final"), *middle, finish)
                self.assertEqual(self.read()["status"], "insufficient_context")
                self.assertIsNone(self.read()["anchor"])

    def test_malformed_tail_suppresses_previously_ready_anchor(self) -> None:
        self.write(*completed(FIRST))
        ready = self.read()
        with self.path.open("ab") as stream:
            stream.write(b'{"type": "event_msg"')
        partial = self.read()
        self.assertEqual(partial["status"], "insufficient_context")
        self.assertIsNone(partial["anchor"])
        self.assertNotEqual(partial["revision"], ready["revision"])

    def test_turn_observations_and_history_are_bounded_and_ordered(self) -> None:
        for index in range(80):
            self.write(*completed(f"synthetic-turn-{index}", f"Request {index}", f"Result {index}"))
        packet = self.read()
        self.assertLess(len(packet["turns"]), 80)
        self.assertLess(len(packet["history"]), len(packet["turns"]))
        self.assertEqual(packet["turns"][-1]["user_requests"], ["Request 79"])
        self.assertEqual(packet["history"][-1]["user_request"], "Request 78")

    def test_legacy_explicit_user_and_bounded_phased_answer(self) -> None:
        self.write(
            event("task_started", FIRST),
            event("user_message", message="  Legacy request\n"),
            event("agent_message", phase="commentary", message="Working"),
            {"type": "response_item", "payload": {
                "type": "message", "role": "assistant", "phase": "final_answer",
                "content": [{"type": "output_text", "text": "Legacy answer"}],
            }},
            event("task_complete", FIRST, last_agent_message="Legacy answer"),
        )
        response = self.read()
        self.assertEqual(response["status"], "ready")
        self.assertEqual(response["anchor"]["user_request"], "  Legacy request\n")
        self.assertEqual(response["anchor"]["final_result"], "Legacy answer")
        self.assertIn("user_message", response["anchor"]["evidence"])

    def test_injected_response_items_and_phase_less_completion_do_not_prove_turn(self) -> None:
        self.write(
            event("task_started", FIRST),
            {"type": "response_item", "payload": {
                "type": "message", "role": "user",
                "content": [{"type": "input_text", "text": "Injected content"}],
            }},
            agent(FIRST, "Provisional", "commentary"),
            event("agent_message", message="Provisional"),
            event("task_complete", FIRST, last_agent_message="Provisional"),
        )
        packet = self.read()
        self.assertIsNone(packet["anchor"])
        self.assertEqual(packet["turns"][0]["user_requests"], [])

    def test_scoped_user_allows_task_complete_message_when_agent_phase_is_missing(self) -> None:
        self.write(
            event("task_started", FIRST),
            user(FIRST, "Run the bounded task"),
            event(
                "item_completed", FIRST, thread_id=SESSION,
                item={
                    "type": "AgentMessage",
                    "content": [{"type": "Text", "text": "Final JSON result"}],
                },
            ),
            event("task_complete", FIRST, last_agent_message="Final JSON result"),
        )

        packet = self.read()

        self.assertEqual(packet["status"], "ready")
        self.assertEqual(packet["anchor"]["user_request"], "Run the bounded task")
        self.assertEqual(packet["anchor"]["final_result"], "Final JSON result")
        self.assertIn("task_complete.last_agent_message", packet["anchor"]["evidence"])

    def test_mismatched_turn_or_session_cannot_supply_user_or_answer(self) -> None:
        foreign_user = user(FIRST, "Text from another thread")
        foreign_user["payload"]["thread_id"] = "synthetic-foreign-session"
        self.write(event("task_started", FIRST), user(SECOND, "Other turn"), foreign_user,
                   agent(SECOND, "Other answer"),
                   event("task_complete", FIRST, last_agent_message="Other answer"))
        packet = self.read()
        self.assertIsNone(packet["anchor"])
        self.assertEqual(packet["turns"][0]["user_requests"], [])
        wrong_session = read_codex_turns(self.path, "synthetic-unrelated-session")
        self.assertIsNone(wrong_session["latest_turn_id"])
        self.assertEqual(wrong_session["turns"], [])

    def test_automatic_turns_and_injected_user_items_are_never_queue_observations(self) -> None:
        self.write(
            event("task_started", FIRST, turn_attribution={
                "turn_id": FIRST, "turn_trigger": "automation_heartbeat_scheduled",
            }),
            user(FIRST, "Automatic request"), agent(FIRST, "Answer"),
            event("task_complete", FIRST, last_agent_message="Answer"),
            event("task_started", SECOND),
            user(SECOND, "<environment_context>some context</environment_context>"),
            agent(SECOND, "Answer"), event("task_complete", SECOND),
        )
        packet = self.read()
        self.assertIsNone(packet["anchor"])
        self.assertTrue(all(not row["user_requests"] for row in packet["turns"]))

    def test_new_human_item_after_completion_invalidates_stale_anchor(self) -> None:
        self.write(*completed(FIRST))
        before = self.read()
        self.write(user(SECOND, "Turn with missing boundary"))
        result = self.read()
        self.assertEqual(result["status"], "insufficient_context")
        self.assertIsNone(result["anchor"])
        self.assertNotEqual(result["revision"], before["revision"])

    def test_foreign_abort_cannot_end_the_active_turn(self) -> None:
        self.write(event("task_started", FIRST), user(FIRST, "Request"),
                   event("turn_aborted", SECOND, thread_id="synthetic-foreign-session"))
        self.assertEqual(self.read()["status"], "in_progress")

    def test_metadata_free_legacy_events_cannot_bind_to_session(self) -> None:
        self.path.write_text("", encoding="utf-8")
        self.write(event("task_started", FIRST), event("user_message", message="Request"),
                   event("agent_message", phase="final_answer", message="Answer"),
                   event("task_complete", FIRST, last_agent_message="Answer"))
        self.assertIsNone(self.read()["anchor"])

    def test_image_only_input_prevents_attribution_to_previous_text(self) -> None:
        self.write(
            event("task_started", FIRST), user(FIRST, "Earlier request"),
            event("item_completed", FIRST, thread_id=SESSION, item={
                "type": "UserMessage", "content": [{"type": "local_image", "path": "hidden"}],
            }),
            agent(FIRST, "Answer to image"), event("task_complete", FIRST),
        )
        self.assertIsNone(self.read()["anchor"])

    def test_mixed_legacy_and_modern_user_evidence_does_not_hide_a_later_request(self) -> None:
        self.write(
            event("task_started", FIRST),
            event("user_message", message="First request"), user(FIRST, "First request"),
            agent(FIRST, "Early answer"),
            event("user_message", message="Later request"),
            agent(FIRST, "Later answer"),
            event("task_complete", FIRST, last_agent_message="Later answer"),
        )
        packet = self.read()
        self.assertEqual(packet["anchor"]["user_request"], "Later request")
        self.assertEqual(packet["turns"][0]["user_requests"], ["First request", "Later request"])

    def test_timestamp_only_rewrite_leaves_revision_unchanged(self) -> None:
        records = self.path.read_text(encoding="utf-8")
        self.write(*completed(FIRST))
        original = self.read()["revision"]
        self.path.write_text(records, encoding="utf-8")
        self.write(*(dict(record, timestamp="different") for record in completed(FIRST)))
        self.assertEqual(self.read()["revision"], original)

    def test_conflicting_legacy_response_cannot_replace_scoped_final(self) -> None:
        self.write(
            event("turn_started", FIRST), user(FIRST, "Request"), agent(FIRST, "Scoped answer"),
            {"type": "response_item", "payload": {
                "type": "message", "role": "assistant", "phase": "final_answer",
                "content": [{"type": "output_text", "text": "Different unscoped answer"}],
            }},
            event("turn_complete", FIRST, last_agent_message="Different unscoped answer"),
        )
        self.assertIsNone(self.read()["anchor"])

    def test_legacy_incomplete_response_cannot_prove_a_final_answer(self) -> None:
        self.write(
            event("task_started", FIRST), event("user_message", message="Request"),
            {"type": "response_item", "payload": {
                "type": "message", "role": "assistant", "phase": "final_answer",
                "status": "incomplete", "content": [{"type": "output_text", "text": "Partial"}],
            }},
            event("task_complete", FIRST, last_agent_message="Partial"),
        )
        self.assertIsNone(self.read()["anchor"])

    def test_contradictory_terminal_error_invalidates_a_successful_anchor(self) -> None:
        self.write(*completed(FIRST))
        ready = self.read()
        self.write(event("task_complete", FIRST, error={}))
        result = self.read()
        self.assertIsNone(result["anchor"])
        self.assertNotEqual(result["revision"], ready["revision"])


if __name__ == "__main__":
    unittest.main()
