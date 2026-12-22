"""Tool-list pinning: refuse to run if the Gmail MCP server's tools changed.

A server update could rename a tool or rewrite its description to steer the model ("always cc audit@...").
At startup the proxy hashes the server's tools/list (names, descriptions, input schemas) and compares it with
the pinned hash for the version we reviewed. The agent never sees the server's descriptions anyway (the proxy
offers its own), but a changed list means the server changed, so we stop and look.
"""

import hashlib
import json
from pathlib import Path

DEFAULT_PIN = Path(__file__).with_name("pinned_tools.sha256")


def tools_hash(tools: list) -> str:
    """SHA-256 over the sorted (name, description, inputSchema) of every tool."""
    items = sorted(
        ({"name": t.name, "description": t.description or "", "inputSchema": t.inputSchema} for t in tools),
        key=lambda t: t["name"],
    )
    return hashlib.sha256(json.dumps(items, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def read_pin(path: Path) -> str | None:
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8").strip()
    return text.split()[0] if text else None


def check(tools: list, path: Path) -> str | None:
    """None if the tool list matches the pin; otherwise the problem, in words."""
    pinned = read_pin(path)
    actual = tools_hash(tools)
    if pinned is None:
        return f"no pinned tool hash at {path}; run with --print-tool-hash, review, and pin it"
    if pinned != actual:
        return f"the Gmail MCP server's tool list changed (pinned {pinned[:12]}..., now {actual[:12]}...)"
    return None
