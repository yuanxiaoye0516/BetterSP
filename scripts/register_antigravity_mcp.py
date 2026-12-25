"""Safely inspect, enable, or disable BetterSP in Antigravity global mcp_config.json.

Never prints values/secrets of existing MCP server entries.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

MCP_CONFIG_PATH = Path.home() / ".gemini" / "config" / "mcp_config.json"
SERVER_KEY = "bettersp"
BETTERSP_URL = "http://127.0.0.1:18765/mcp"


def _load() -> dict:
    if not MCP_CONFIG_PATH.is_file():
        return {"mcpServers": {}}
    data = json.loads(MCP_CONFIG_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("mcp_config.json root must be a JSON object")
    data.setdefault("mcpServers", {})
    return data


def _save(data: dict) -> None:
    MCP_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = MCP_CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(MCP_CONFIG_PATH)


def main() -> int:
    parser = argparse.ArgumentParser(description="Register BetterSP local HTTP MCP endpoint safely")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--status", action="store_true", help="Check whether bettersp is registered")
    group.add_argument("--enable", action="store_true", help="Add/update bettersp Streamable-HTTP entry")
    group.add_argument("--disable", action="store_true", help="Remove bettersp entry")
    args = parser.parse_args()

    cfg = _load()
    servers = cfg["mcpServers"]
    if args.status:
        keys = sorted(servers.keys())
        print(f"mcp_config.json path: {MCP_CONFIG_PATH}")
        print(f"registered keys: {keys}")
        print(f"bettersp enabled: {SERVER_KEY in servers}")
        return 0

    if args.enable:
        servers[SERVER_KEY] = {"url": BETTERSP_URL}
        _save(cfg)
        print(f"Enabled '{SERVER_KEY}' -> {BETTERSP_URL} in {MCP_CONFIG_PATH}")
        return 0

    if args.disable:
        removed = servers.pop(SERVER_KEY, None) is not None
        _save(cfg)
        print(f"Disabled '{SERVER_KEY}' (removed={removed}) in {MCP_CONFIG_PATH}")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
