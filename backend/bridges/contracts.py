"""Typed contracts shared by Prompt Sidecar bridge adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict


BridgeConfig = dict[str, Any]
ContextMode = Literal["full", "best_effort", "metadata", "none"]
SendMode = Literal["queue", "steer"]
ModelConfigMode = Literal["bridge_default", "explicit"]
ModelSelectionMode = Literal["dynamic", "fixed", "unsupported"]


class SessionRecord(TypedDict, total=False):
    source: str
    session_id: str
    native_session_id: str
    title: str
    raw_title: str
    cwd: str
    updated_at: str
    recency_at: int
    archived: bool
    status: str


class ModelOption(TypedDict):
    id: str
    label: str


class ModelSelectionConfig(TypedDict):
    mode: ModelConfigMode
    model_id: str


class BridgeSendRequest(TypedDict):
    source: str
    session_id: str
    message: str
    mode: SendMode
    model_id: str
    resume: NotRequired[bool]


class ModelSelectionCapability(TypedDict):
    mode: ModelSelectionMode
    default_model_id: str
    fixed_model_id: str
    fixed_model_label: str
    options: list[ModelOption]
    allow_custom: bool
    reason: str


class SessionCreationCapability(TypedDict):
    supported: bool
    model_discovery: bool


class TurnContinuationCapability(TypedDict):
    analysis: bool


SkillCatalogScope = Literal["cwd", "session"]


class DiscoveredSkill(TypedDict):
    name: str
    description: str
    scope: Literal["project", "platform", "unknown"]
    source: str
    enabled: bool | None


class TurnAnchor(TypedDict):
    turn_id: str
    user_request: str
    final_result: str
    evidence: list[str]


class TurnHistory(TypedDict):
    turn_id: str
    user_request: str
    final_result: str


class TurnObservation(TypedDict):
    turn_id: str
    user_requests: list[str]
    client_ids: NotRequired[list[str]]
    status: NotRequired[Literal["ready", "in_progress", "insufficient_context"]]
    final_result: NotRequired[str]


class TurnSnapshot(TypedDict):
    status: Literal["ready", "in_progress", "insufficient_context"]
    revision: str
    anchor: TurnAnchor | None
    history: list[TurnHistory]
    turns: list[TurnObservation]
    latest_turn_id: NotRequired[str | None]


def empty_turn_snapshot() -> TurnSnapshot:
    return {
        "status": "insufficient_context", "revision": "", "anchor": None,
        "history": [], "turns": [],
    }


class BridgeCapabilities(TypedDict):
    list_sessions: bool
    read_context: bool
    send: bool
    send_modes: list[str]
    context_mode: ContextMode
    model_selection: ModelSelectionCapability
    session_creation: NotRequired[SessionCreationCapability]
    turn_continuation: NotRequired[TurnContinuationCapability]
    read_only_execution: NotRequired[bool]
    worker_execution: NotRequired[bool]


class BridgeHealth(TypedDict, total=False):
    available: bool | None
    status: str
    message: str


class ProjectRuntime(TypedDict, total=False):
    adapter: str
    local: bool
    home: Path
    reason: str
    version: str
    # Optional adapter evidence scoped to the current session: canonical path -> SHA-256.
    loaded_rules: dict[str, str]


class ContextPacket(TypedDict, total=False):
    available: bool
    requires_binding: bool
    binding_method: str
    source: str
    session_id: str
    session_title: str
    cwd: str
    updated_at: str
    messages: list[dict[str, str]]
    recent_dialogue: list[dict[str, str]]
    context: str
    char_count: int
    message_count: int
    transcript_path: str
    error: str
    model_id: str
    model_source: str
    model_timestamp: str
    metadata_only: NotRequired[bool]
    agent_version: str


class SendResult(TypedDict, total=False):
    accepted: bool
    mode: str
    queue_id: str
    turn_id: str
    run_id: str
    resumed: bool
    resume_warning: str
    client_user_message_id: str
    delivery: str
    stop_reason: str
    effective_model: str
    result: Any
    stdout: str
    stderr: str


class BridgeAuthError(RuntimeError):
    """Authentication or authorization failed for a bridge."""


class BridgeUnavailableError(RuntimeError):
    """The bridge transport or runtime is temporarily unavailable."""


class SessionBridge(ABC):
    source = ""
    adapter = ""

    def __init__(self, config: BridgeConfig | None = None) -> None:
        self.config = config or {}

    def project_runtime(self, packet: ContextPacket) -> ProjectRuntime:
        return {"adapter": self.adapter, "local": False,
                "reason": "当前桥接没有可验证的本机项目路径，可手动关联并指定来源"}

    @abstractmethod
    def capabilities(self) -> BridgeCapabilities:
        raise NotImplementedError

    @abstractmethod
    def health(self) -> BridgeHealth:
        raise NotImplementedError

    @abstractmethod
    def list_sessions(self, limit: int = 50) -> list[SessionRecord]:
        raise NotImplementedError

    @abstractmethod
    def build_context_packet(self, session_id: str | None = None) -> ContextPacket:
        raise NotImplementedError

    def turn_scope(self) -> tuple[str, ...]:
        """Identify the store and transport that own a turn snapshot."""
        return (self.source, self.adapter)

    def read_turns(self, session_id: str) -> TurnSnapshot:
        return empty_turn_snapshot()

    def create_session(
        self,
        model_id: str = "",
        cwd: str = "",
        title: str = "",
    ) -> dict[str, Any]:
        """Create a native worker session when the adapter declares support."""
        raise NotImplementedError

    def create_read_only_session(
        self,
        model_id: str = "",
        cwd: str = "",
        title: str = "",
    ) -> dict[str, Any]:
        """Create a worker session reserved for enforced read-only turns.

        Bridges may override this when their runtime supports a session-level
        sandbox. The turn-level `send_read_only` contract remains mandatory.
        """
        return self.create_session(model_id=model_id, cwd=cwd, title=title)

    def skill_catalog_target(self, packet: ContextPacket) -> tuple[SkillCatalogScope, str] | None:
        return None

    def skill_catalog_namespace(self) -> tuple[str, ...]:
        return self.turn_scope()

    def list_skills(self, target: str, *, refresh: bool) -> list[DiscoveredSkill]:
        raise NotImplementedError

    @abstractmethod
    def send(self, request: BridgeSendRequest) -> SendResult:
        raise NotImplementedError

    def send_read_only(self, request: BridgeSendRequest) -> SendResult:
        """Enforce read-only execution for the entire turn, including resumed sessions.

        Adapters may advertise read_only_execution only after implementing native
        enforcement here. A prompt instruction or ordinary send is not enforcement.
        """
        raise BridgeUnavailableError("Bridge cannot enforce read-only Worker execution")

    def send_worker(self, request: BridgeSendRequest) -> SendResult:
        """Send to a dedicated Worker with shell, file and network capabilities."""
        raise BridgeUnavailableError("Bridge cannot provide native Worker execution")


def empty_context_packet(
    source: str,
    error: str,
    requires_binding: bool = False,
) -> ContextPacket:
    return {
        "available": False,
        "requires_binding": requires_binding,
        "binding_method": "unbound" if requires_binding else "explicit-session-id",
        "source": source,
        "session_id": "",
        "session_title": "",
        "cwd": "",
        "updated_at": "",
        "messages": [],
        "context": "",
        "char_count": 0,
        "message_count": 0,
        "transcript_path": "",
        "model_id": "",
        "model_source": "",
        "model_timestamp": "",
        "error": error,
    }


def retag_sessions(sessions: list[SessionRecord], source: str) -> list[SessionRecord]:
    return [{**session, "source": source} for session in sessions]


def retag_context(packet: ContextPacket, source: str) -> ContextPacket:
    packet["source"] = source
    return packet


def dynamic_model_selection(
    *,
    default_model_id: str = "session-default",
    options: list[ModelOption] | None = None,
    allow_custom: bool = True,
    reason: str = "",
) -> ModelSelectionCapability:
    return {
        "mode": "dynamic",
        "default_model_id": default_model_id,
        "fixed_model_id": "",
        "fixed_model_label": "",
        "options": options or [],
        "allow_custom": allow_custom,
        "reason": reason,
    }


def fixed_model_selection(
    fixed_model_id: str,
    fixed_model_label: str,
    reason: str = "",
) -> ModelSelectionCapability:
    return {
        "mode": "fixed",
        "default_model_id": "",
        "fixed_model_id": fixed_model_id,
        "fixed_model_label": fixed_model_label,
        "options": [],
        "allow_custom": False,
        "reason": reason,
    }


def unsupported_model_selection(reason: str) -> ModelSelectionCapability:
    return {
        "mode": "unsupported",
        "default_model_id": "",
        "fixed_model_id": "",
        "fixed_model_label": "",
        "options": [],
        "allow_custom": False,
        "reason": reason,
    }
