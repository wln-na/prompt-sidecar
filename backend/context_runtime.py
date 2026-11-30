"""Describe target runtime capabilities without inventing unavailable details."""

from __future__ import annotations

from typing import Any

from bridges.contracts import ContextPacket, SessionBridge


POLICY_NOTE = "read_only 仅表示 Sidecar 发送策略，不代表目标 Agent 权限"


def build_runtime_context(
    bridge: SessionBridge | None,
    packet: ContextPacket,
    source: str,
    project_space: dict[str, Any],
) -> dict[str, Any]:
    """Build a runtime summary from the bridge contract and context packet only."""
    bound = bool(
        bridge
        and packet.get("session_id")
        and packet.get("available") is not False
    )
    capabilities: dict[str, Any] = {}
    capabilities_read = False
    partial_reason = ""
    if bound and bridge is not None:
        try:
            raw_capabilities = bridge.capabilities()
            if isinstance(raw_capabilities, dict):
                capabilities = raw_capabilities
                capabilities_read = True
            else:
                partial_reason = "桥接未返回可验证的运行能力"
        except (OSError, RuntimeError, ValueError) as error:
            partial_reason = _bounded(str(error), 160) or "无法读取桥接能力"

    runtime_source = str(packet.get("source") or source or "")
    target = project_space.get("target")
    target = target if isinstance(target, dict) else {}
    adapter = str(target.get("adapter") or getattr(bridge, "adapter", "") or "")
    capability_modes = capabilities.get("send_modes", [])
    send_modes = [mode for mode in capability_modes if isinstance(mode, str)] if isinstance(
        capability_modes, list
    ) else []
    raw_send = capabilities.get("send")
    send = raw_send if isinstance(raw_send, bool) else None
    raw_context_mode = capabilities.get("context_mode")
    context_mode = raw_context_mode if isinstance(raw_context_mode, str) else ""
    tools_status = "unknown" if bound else "unavailable"
    permissions_status = "unknown" if bound else "unavailable"
    mcp_status = "unknown" if bound else "unavailable"
    if not bound:
        status = "unavailable"
        message = (
            str(packet.get("error") or "未绑定目标会话，无法读取运行能力")
            + "；" + POLICY_NOTE
        )
    elif not capabilities_read:
        status = "partial"
        reason = partial_reason or "无法读取桥接能力"
        message = f"桥接能力读取失败：{reason}；{POLICY_NOTE}"
    elif send is True and send_modes:
        status = "ready"
        message = (
            "已读取会话能力；工具、MCP 和权限状态未由桥接提供；"
            + POLICY_NOTE
        )
    else:
        status = "partial"
        message = (
            "会话可读取，但 Sidecar 当前不可发送；"
            "工具、MCP 和权限状态未由桥接提供；" + POLICY_NOTE
        )
    if bound and capabilities_read:
        tools_message = "桥接未提供工具清单"
        permissions_message = "桥接未提供权限信息"
        mcp_message = "桥接未提供 MCP 清单"
    elif bound:
        tools_message = "桥接能力读取失败，无法确认工具清单"
        permissions_message = "桥接能力读取失败，无法确认权限"
        mcp_message = "桥接能力读取失败，无法确认 MCP 清单"
    else:
        tools_message = "未连接目标会话，无法读取工具清单"
        permissions_message = "未连接目标会话，无法读取权限"
        mcp_message = "未连接目标会话，无法读取 MCP 清单"
    return {
        "status": status,
        "source": runtime_source,
        "adapter": adapter,
        "cwd": str(packet.get("cwd") or ""),
        "model_id": str(packet.get("model_id") or ""),
        "model_source": str(packet.get("model_source") or ""),
        "read_only": _read_only(bridge),
        "send": send,
        "context_mode": context_mode,
        "send_modes": send_modes,
        "target_system_prompt": {
            "status": "unknown",
            "message": "会话上下文未提供目标 Agent 的系统指令",
        },
        "tools": {
            "status": tools_status,
            "count": None,
            "message": tools_message,
        },
        "permissions": {
            "status": permissions_status,
            "message": permissions_message,
        },
        "mcp": {
            "status": mcp_status,
            "count": None,
            "message": mcp_message,
        },
        "message": message,
    }


def _read_only(bridge: SessionBridge | None) -> bool | None:
    if bridge is None:
        return None
    config = getattr(bridge, "config", None)
    configured = config.get("read_only") if isinstance(config, dict) else None
    if isinstance(configured, bool):
        return configured
    attribute = getattr(bridge, "read_only", None)
    return attribute if isinstance(attribute, bool) else None


def _bounded(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[:limit - 1] + "…"
