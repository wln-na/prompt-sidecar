"""Short-lived snapshots of native skill catalogs, isolated by bridge and target."""

from __future__ import annotations

import time
from collections import OrderedDict
from pathlib import Path
from threading import Lock
from typing import Any

from bridges.contracts import ContextPacket, DiscoveredSkill, SessionBridge


class SkillCatalogUnavailable(RuntimeError):
    """The target has no accessible native catalog."""


def skill_entry(raw: dict, scope: Any, source: str, enabled: Any) -> DiscoveredSkill | None:
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    description = raw.get("shortDescription") or raw.get("description")
    return {
        "name": name.strip()[:250],
        "description": description[:1000] if isinstance(description, str) else "",
        "scope": scope,
        "source": source,
        "enabled": enabled if type(enabled) is bool else None,
    }


def local_cwd(packet: ContextPacket) -> str:
    cwd = packet.get("cwd")
    try:
        path = Path(cwd).resolve(strict=True) if cwd and Path(cwd).is_absolute() else None
        return str(path) if path and path.is_dir() else ""
    except (OSError, RuntimeError):
        return ""


class SkillCatalogCache:
    def __init__(self, ttl: float = 300, limit: int = 64) -> None:
        self.ttl = ttl
        self.limit = limit
        self.entries: OrderedDict[tuple, tuple[float, dict]] = OrderedDict()
        self.lock = Lock()

    @staticmethod
    def _target(bridge: SessionBridge | None, packet: ContextPacket) -> tuple | None:
        target = bridge.skill_catalog_target(packet) if bridge and packet.get("session_id") else None
        if not isinstance(target, tuple) or bridge is None:
            return None
        scope, key = target
        return (*bridge.skill_catalog_namespace(), scope, key)

    def latest(self, bridge: SessionBridge | None, packet: ContextPacket) -> dict:
        """Use the target's last overview result without starting another discovery request."""
        cache_key = self._target(bridge, packet)
        if cache_key is None:
            return {"status": "unavailable", "items": []}
        with self.lock:
            cached = self.entries.get(cache_key)
            if cached is None:
                return {"status": "not_loaded", "items": []}
            self.entries.move_to_end(cache_key)
            checked_at, result = cached
            if result["status"] == "ready" and time.monotonic() - checked_at >= self.ttl:
                return {**result, "status": "stale"}
            return result

    def read(self, bridge: SessionBridge | None, packet: ContextPacket, *, refresh: bool) -> dict:
        cache_key = self._target(bridge, packet)
        if bridge is None or cache_key is None:
            return {"status": "unavailable", "scope": None, "updated_at": None, "items": [],
                    "message": "当前目标未提供原生技能目录"}
        scope, key = cache_key[-2:]
        checked_at = time.monotonic()
        with self.lock:
            cached = self.entries.get(cache_key)
            if cached and not refresh:
                age = checked_at - cached[0]
                if age < (self.ttl if cached[1]["status"] == "ready" else 10):
                    self.entries.move_to_end(cache_key)
                    return cached[1]
        result = {"scope": scope, "updated_at": None, "items": [], "message": ""}
        try:
            items = bridge.list_skills(key, refresh=refresh)
        except (OSError, RuntimeError, ValueError) as error:
            status = "unavailable" if isinstance(error, SkillCatalogUnavailable) else "error"
            message = str(error) if status == "unavailable" else "暂时无法读取技能列表，请刷新重试"
            result.update(status=status, message=message)
        else:
            result.update(status="ready", updated_at=int(time.time()), items=items)

        with self.lock:
            latest = self.entries.get(cache_key)
            if latest and latest[0] > checked_at:
                return latest[1]
            if latest and result["status"] != "ready" and latest[1]["updated_at"] is not None:
                result.update(status="stale", updated_at=latest[1]["updated_at"],
                              items=latest[1]["items"])
            self.entries[cache_key] = (checked_at, result)
            self.entries.move_to_end(cache_key)
            while len(self.entries) > self.limit:
                self.entries.popitem(last=False)
        return result
