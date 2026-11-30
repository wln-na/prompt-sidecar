"""Worker queue-to-turn correlation tests."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from orchestrator_turns import resolve_worker_turn


class WorkerTurnCorrelationTests(unittest.TestCase):
    def attempt(self, *, turn_id: str = "", sent: str = "queue-one") -> dict:
        return {
            "turn_id": turn_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "result": {"sent_turn_id": sent},
        }

    def snapshot(self, turns: list[dict]) -> dict:
        return {
            "status": "in_progress",
            "latest_turn_id": turns[-1]["turn_id"] if turns else None,
            "anchor": None,
            "history": [],
            "turns": turns,
        }

    def test_queue_id_selects_its_own_turn_instead_of_latest(self) -> None:
        snapshot = self.snapshot([
            {
                "turn_id": "turn-one", "user_requests": ["expected envelope"],
                "client_ids": ["queue-one"], "status": "ready", "final_result": "result-one",
            },
            {
                "turn_id": "turn-two", "user_requests": ["another task"],
                "client_ids": ["queue-two"], "status": "in_progress", "final_result": "",
            },
        ])
        result = resolve_worker_turn(snapshot, self.attempt(), "expected envelope")
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["turn_id"], "turn-one")
        self.assertEqual(result["final_result"], "result-one")
        self.assertEqual(result["matched_by"], "client_id")

    def test_unseen_queue_id_waits_without_binding_latest_in_progress_turn(self) -> None:
        snapshot = self.snapshot([{
            "turn_id": "unrelated", "user_requests": ["another task"],
            "client_ids": ["queue-other"], "status": "in_progress", "final_result": "",
        }])
        result = resolve_worker_turn(
            snapshot, self.attempt(sent="queue-missing"), "expected envelope",
        )
        self.assertEqual(result["status"], "waiting")
        self.assertEqual(result["turn_id"], "")

    def test_native_turn_id_precedes_queue_and_request_matching(self) -> None:
        snapshot = self.snapshot([{
            "turn_id": "native-one", "user_requests": ["expected envelope"],
            "client_ids": ["queue-wrong"], "status": "ready", "final_result": "result-one",
        }])
        result = resolve_worker_turn(
            snapshot, self.attempt(turn_id="native-one", sent="queue-wrong"),
            "expected envelope",
        )
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["matched_by"], "turn_id")

    def test_recorded_turn_with_wrong_request_is_not_trusted(self) -> None:
        snapshot = self.snapshot([{
            "turn_id": "native-one", "user_requests": ["different task"],
            "client_ids": [], "status": "ready", "final_result": "wrong result",
        }])
        result = resolve_worker_turn(
            snapshot, self.attempt(turn_id="native-one", sent="queue-one"),
            "expected envelope",
        )
        self.assertEqual(result["status"], "waiting")

    def test_exact_envelope_fallback_handles_queue_client_id_mismatch(self) -> None:
        snapshot = self.snapshot([{
            "turn_id": "turn-one", "user_requests": ["expected envelope"],
            "client_ids": ["different-client-id"], "status": "ready",
            "final_result": "result-one",
        }])
        result = resolve_worker_turn(
            snapshot, self.attempt(sent="queue-submission-id"), "expected envelope",
        )
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["matched_by"], "request_envelope")
        self.assertEqual(result["turn_id"], "turn-one")

    def test_legacy_request_match_remains_available_without_queue_id(self) -> None:
        snapshot = self.snapshot([{
            "turn_id": "legacy-one", "user_requests": ["expected envelope"],
        }])
        result = resolve_worker_turn(snapshot, self.attempt(sent=""), "expected envelope")
        self.assertEqual(result["status"], "in_progress")
        self.assertEqual(result["matched_by"], "request_envelope")


if __name__ == "__main__":
    unittest.main()
