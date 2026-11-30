#!/usr/bin/env python3
"""Compatibility launcher for the read-only MCP service in backend/."""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> None:
    backend_dir = Path(__file__).resolve().parents[1] / "backend"
    sys.path.insert(0, str(backend_dir))
    from mcp_server import main as run_mcp_server

    run_mcp_server()


if __name__ == "__main__":
    main()
