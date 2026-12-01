from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

try:
    from compression.zstd import compress
except ImportError:
    from zstandard import ZstdCompressor

    compress = ZstdCompressor().compress

from backend.dsh_turns import read_dsh_turns


SESSION = "synthetic-session"


def event(kind: str, **data: object) -> dict:
    return {"type": kind, "time": 1, "data": data}


def text(value: str) -> dict[str, str]:
    return {"type": "text", "text": value}


def user(value: str, source: str = "user") -> dict:
    return event("user/message", content=[text(value)], role="user", source={"kind": source})


def assistant(turn: int, step: int, *parts: dict, **extra: object) -> dict:
    return event("assistant/message", turn=turn, step=step, **extra,
                 message={"role": "assistant", "source": {"kind": "model"}, "content": parts})


def start(turn: int, request: str, step: int = 1) -> list[dict]:
    return [
        event("turn/start", turn=turn), event("step/start", turn=turn, step=step), user(request),
    ]


def finish(turn: int, result: str, step: int = 1) -> list[dict]:
    return [assistant(turn, step, {"type": "reasoning"}, text(result)),
            event("step/end", turn=turn, step=step),
            event("turn/end", turn=turn, reason={"kind": "completed"})]


class DshTurnsTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "session.v4.jsonl.zstd"
        self.header = {"type": "session", "version": 4, "id": SESSION, "isSeeded": False}
        self.path.write_bytes(self.frame(self.header))

    @staticmethod
    def frame(*records: dict) -> bytes:
        return compress(b"".join(json.dumps(record).encode() + b"\n" for record in records))

    def append(self, *records: dict) -> None:
        with self.path.open("ab") as stream:
            stream.write(self.frame(*records))

    def read(self) -> dict:
        return read_dsh_turns(self.path, SESSION)

    def test_anchor_uses_completed_final_step_and_exact_human_text(self) -> None:
        request = "  Keep this exact\n"
        self.append(
            *start(1, request), user("Runtime injection", "runtime-context"),
            assistant(1, 1, text("Progress"), {"type": "tool-call"}),
            event("step/end", turn=1, step=1), event("step/start", turn=1, step=2),
            *finish(1, "  Final text  ", step=2),
        )

        packet = self.read()
        self.assertEqual(packet["status"], "ready")
        self.assertEqual(packet["latest_turn_id"], "1")
        self.assertEqual(packet["turns"], [{"turn_id": "1", "user_requests": [request]}])
        self.assertEqual(packet["anchor"]["turn_id"], "1")
        self.assertEqual(packet["anchor"]["user_request"], request)
        self.assertEqual(packet["anchor"]["final_result"], "Final text")
        self.assertTrue(packet["anchor"]["evidence"])
        self.assertNotIn(request, repr(packet["anchor"]["evidence"]))

    def test_running_turn_observes_consumed_queue_input_only(self) -> None:
        self.append(*start(1, "First request"), *finish(1, "First answer"))
        previous = self.read()
        inserted = user("Queued text")["data"]
        self.append(event("agent/inbox/spliced", target="next-turn", inserted=[inserted]))
        self.assertEqual(self.read(), previous)
        self.append(*start(2, "Queued text"), user("Additional instruction"))
        packet = self.read()
        self.assertEqual(packet["status"], "in_progress")
        self.assertIsNone(packet["anchor"])
        self.assertNotEqual(packet["revision"], previous["revision"])
        self.assertEqual(packet["turns"][-1], {
            "turn_id": "2", "user_requests": ["Queued text", "Additional instruction"],
        })
        self.assertEqual(packet["history"], [{
            "turn_id": "1", "user_request": "First request", "final_result": "First answer",
        }])
        self.append(*finish(2, "New answer"))
        completed = self.read()
        self.assertNotEqual(completed["revision"], packet["revision"])
        self.assertEqual(completed["anchor"]["user_request"], "Additional instruction")

    def test_explicit_tool_call_conflicts_with_a_text_only_final_candidate(self) -> None:
        self.append(*start(1, "Request"), assistant(1, 1, text("Provisional text")),
                    event("tool/call", turn=1, step=1),
                    event("step/end", turn=1, step=1),
                    event("turn/end", turn=1, reason={"kind": "completed"}))
        self.assertEqual(self.read()["status"], "insufficient_context")

    def test_unencodable_text_cannot_be_exposed_to_exact_matcher(self) -> None:
        self.append(*start(1, "prefix\ud800"), *finish(1, "Final"))
        packet = self.read()
        self.assertEqual(packet["status"], "insufficient_context")
        self.assertEqual(packet["turns"][-1]["user_requests"], [])

    def test_timestamp_only_churn_preserves_revision(self) -> None:
        records = start(1, "Request") + finish(1, "Result")
        self.append(*records)
        snapshot = self.read()
        self.path.write_bytes(self.frame(
            {**self.header, "createdAt": 1_500},
            *[{**record, "time": index + 2_000} for index, record in enumerate(records)],
            event("session/title", title="Unrelated metadata"),
        ))
        self.assertEqual(self.read(), snapshot)

    def test_latest_aborted_or_unproven_turn_never_reuses_prior_anchor(self) -> None:
        for case, ending in (
            ("aborted", [event("turn/end", turn=2, reason={"kind": "aborted"})]),
            ("tool-only", [assistant(2, 1, {"type": "tool-call"}),
                           event("step/end", turn=2, step=1),
                           event("turn/end", turn=2, reason={"kind": "completed"})]),
            ("interrupted", [assistant(2, 1, text("Partial text"), interrupted=True),
                             event("step/end", turn=2, step=1),
                             event("turn/end", turn=2, reason={"kind": "completed"})]),
            ("unclosed-step", [assistant(2, 1, text("Partial text")),
                               event("turn/end", turn=2, reason={"kind": "completed"})]),
        ):
            with self.subTest(case=case):
                self.path.write_bytes(self.frame(
                    self.header, *start(1, "First"), *finish(1, "Old result"), *start(2, "Next"),
                ))
                running = self.read()
                self.append(*ending)
                packet = self.read()
                self.assertNotEqual(packet["revision"], running["revision"])
                self.assertEqual(packet["status"], "insufficient_context")
                self.assertIsNone(packet["anchor"])
                self.assertEqual(len(packet["history"]), 1)

    def test_seed_rounds_are_excluded_until_live_boundary(self) -> None:
        self.path.write_bytes(self.frame(
            {**self.header, "isSeeded": True}, *start(1, "Inherited"), *finish(1, "Old result"),
        ))
        self.assertEqual(self.read()["turns"], [])
        self.assertEqual(self.read()["status"], "insufficient_context")
        self.append(event("session/end-seed", inherited=True), *start(2, "Live request"),
                    *finish(2, "Live result"))
        packet = self.read()
        self.assertEqual(packet["status"], "ready")
        self.assertEqual(packet["turns"], [{"turn_id": "2", "user_requests": ["Live request"]}])
        self.assertEqual(packet["history"], [])

    def test_malformed_or_truncated_log_discards_the_even_if_readable_prefix(self) -> None:
        self.append(*start(1, "Request"), *finish(1, "Result"))
        readable = self.path.read_bytes()
        verified = self.read()
        for tail in (compress(b'{invalid-json}\n'), compress(b'{"type": "noise"}'),
                     compress(b'{"type": "noise"}\n')[:-1]):
            with self.subTest(tail_len=len(tail)):
                self.path.write_bytes(readable + tail)
                packet = self.read()
                self.assertEqual(packet["status"], "insufficient_context")
                self.assertIsNone(packet["anchor"])
                self.assertEqual(packet["turns"], [])
                self.assertNotEqual(packet["revision"], verified["revision"])

    def test_mismatched_lifecycle_cannot_validate_or_match_another_round(self) -> None:
        self.append(*start(1, "Request"), *finish(1, "Result"))
        self.assertEqual(read_dsh_turns(self.path, "unrelated-session")["turns"], [])
        first = self.path.read_bytes()
        scenarios = (
            [*start(2, "Queued"), *finish(3, "Unrelated")],
            [*start(2, "Queued"), *finish(2, "Unrelated", step=2)],
            [*start(2, "Queued"), *start(3, "Overlapping")],
            [*start(1, "Reused turn number")],
        )
        for scenario in scenarios:
            with self.subTest(length=len(scenario)):
                self.path.write_bytes(first)
                self.append(*scenario)
                packet = self.read()
                self.assertEqual(packet["status"], "insufficient_context")
                self.assertEqual(packet["turns"], [])

    def test_injected_and_composite_content_does_not_create_exact_observations(self) -> None:
        self.append(*start(1, "First request"), user("<system-reminder>injected"),
                    *finish(1, "Result"))
        packet = self.read()
        self.assertIsNone(packet["anchor"])
        self.assertEqual(packet["turns"][-1]["user_requests"], ["First request"])
        composite = user("Composite")
        composite["data"]["content"].append(text("another fragment"))
        self.append(event("turn/start", turn=2), event("step/start", turn=2, step=1), composite)
        self.assertEqual(self.read()["turns"][-1]["user_requests"], [])

    def test_history_and_queue_observations_are_bounded_and_chronological(self) -> None:
        for number in range(1, 31):
            self.append(*start(number, "One"), *finish(number, "Two"))
        self.append(*start(31, "Initial"), *(user(str(i)) for i in range(12)))
        packet = self.read()
        self.assertLess(len(packet["turns"]), 30)
        self.assertLess(len(packet["history"]), len(packet["turns"]))
        self.assertEqual(packet["history"][-1]["turn_id"], "30")
        self.assertEqual(packet["turns"][-1]["user_requests"][-1], "11")
        self.assertNotIn("Initial", packet["turns"][-1]["user_requests"])
