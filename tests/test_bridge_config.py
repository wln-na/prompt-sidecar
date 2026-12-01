"""Direct contracts for bridge configuration and transport boundaries."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from bridge_config import (
    bridge_retry_count,
    bridge_timeout_seconds,
    bridge_token,
    model_plan_for_send,
    public_bridge_config,
    sanitize_bridges,
    validate_model_selection,
)
from bridge_transport import request_json_with_retry
from bridges import (
    BridgeCapabilities,
    BridgeHealth,
    BridgeUnavailableError,
    ContextPacket,
    SendResult,
    SessionBridge,
    dynamic_model_selection,
    fixed_model_selection,
)


class FakeBridge(SessionBridge):
    source = "fixture"
    adapter = "fixture"

    def capabilities(self) -> BridgeCapabilities:
        return {
            "list_sessions": True,
            "read_context": True,
            "send": True,
            "send_modes": ["queue"],
            "context_mode": "full",
            "model_selection": dynamic_model_selection(
                options=[{"id": "fast", "label": "Fast"}],
                allow_custom=False,
            ),
        }

    def health(self) -> BridgeHealth:
        return {"available": True}

    def list_sessions(self, limit: int = 50) -> list[Any]:
        del limit
        return []

    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        del session_id
        return {}

    def send(self, request: Any) -> SendResult:
        raise NotImplementedError


class FixedBridge(FakeBridge):
    def capabilities(self) -> BridgeCapabilities:
        result = super().capabilities()
        result["model_selection"] = fixed_model_selection("current", "Current")
        return result


class BridgeConfigTests(unittest.TestCase):
    def test_public_projection_strips_credentials_and_unknown_fields(self) -> None:
        result = public_bridge_config({
            "endpoint": "https://user:pass@example.test:8443/api?token=secret",
            "auth_ref": "FIXTURE_TOKEN",
            "label": "Fixture",
            "unknown": "discard",
        })
        self.assertEqual(result, {
            "endpoint": "https://example.test:8443/api",
            "auth_ref": "FIXTURE_TOKEN",
            "label": "Fixture",
        })

    def test_sanitize_bridges_enforces_types_and_child_paths(self) -> None:
        result = sanitize_bridges({
            " fixture ": {
                "enabled": False,
                "read_only": True,
                "adapter": "dsh",
                "timeout_ms": 1234,
                "retry_count": 0,
                "model_selection": {"mode": "explicit", "model_id": "fast"},
            }
        })
        self.assertEqual(result, {
            "fixture": {
                "enabled": False,
                "read_only": True,
                "adapter": "dsh",
                "timeout_ms": 1234,
                "retry_count": 0,
                "model_selection": {"mode": "explicit", "model_id": "fast"},
            }
        })
        with self.assertRaisesRegex(ValueError, "must be a boolean"):
            sanitize_bridges({"fixture": {"enabled": 1}})
        with self.assertRaisesRegex(ValueError, "must be an integer"):
            sanitize_bridges({"fixture": {"enabled": True, "timeout_ms": True}})

    def test_model_selection_and_plan_boundaries(self) -> None:
        dynamic = FakeBridge({"model_selection": {"mode": "explicit", "model_id": "fast"}})
        self.assertEqual(validate_model_selection("fixture", dynamic)["model_id"], "fast")
        self.assertEqual(model_plan_for_send(dynamic, "fixture"), ("fast", "fast"))
        with self.assertRaisesRegex(ValueError, "does not allow model"):
            bad = FakeBridge({
                "model_selection": {"mode": "explicit", "model_id": "other"},
            })
            validate_model_selection("fixture", bad)
        with self.assertRaisesRegex(ValueError, "does not support model override"):
            fixed = FixedBridge({
                "model_selection": {"mode": "explicit", "model_id": "fast"},
            })
            validate_model_selection("fixture", fixed)

    def test_scalar_helpers_use_explicit_environment_and_bounds(self) -> None:
        self.assertEqual(bridge_timeout_seconds({"timeout_ms": 12345}), 12.345)
        self.assertEqual(bridge_timeout_seconds({"timeout_ms": "bad"}, 5000), 5.0)
        self.assertEqual(bridge_retry_count({"retry_count": 99}), 5)
        self.assertEqual(bridge_retry_count({"retry_count": -1}), 0)
        self.assertEqual(
            bridge_token({"auth_ref": "TOKEN"}, environ={"TOKEN": "fixture"}),
            "fixture",
        )
        with self.assertRaisesRegex(RuntimeError, "TOKEN"):
            bridge_token({"auth_ref": "TOKEN"}, environ={})

    def test_request_helper_uses_bounded_retries_and_terminal_error(self) -> None:
        calls: list[str] = []

        def unavailable(*args: Any, **kwargs: Any) -> Any:
            del args, kwargs
            calls.append("attempt")
            raise BridgeUnavailableError("fixture")

        with patch("bridge_transport.urlopen", side_effect=OSError("offline")), \
                patch("bridge_transport.retry_sleep", side_effect=unavailable):
            with self.assertRaises(BridgeUnavailableError):
                request_json_with_retry("https://example.test", retry_count=2)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
