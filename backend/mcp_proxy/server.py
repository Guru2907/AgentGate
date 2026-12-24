"""The AgentGate MCP proxy process: an MCP server (stdio) for the agent, an MCP client for the Gmail server.

    python -m backend.mcp_proxy                    # serve the agent over stdio
    python -m backend.mcp_proxy --print-tool-hash  # print the Gmail server's tool-list hash, then exit

Configuration (.env or environment):
    GMAIL_MCP_COMMAND       how to start the Gmail MCP server, e.g.
                            node C:\\Users\\you\\.agentgate\\mcp\\node_modules\\@artymclabin\\gmail-mcp\\dist\\index.js
    GMAIL_OAUTH_PATH        OAuth client JSON  (outside the repo)
    GMAIL_CREDENTIALS_PATH  the server's token file (outside the repo; written and owned by the server, not encrypted)
    AGENTGATE_WORKSPACE_ID  which account's Gate Log / Review Queue to write to (default 1)
    AGENTGATE_SELF_ADDRESS  the test Gmail's own address: an allowed recipient (kept in .env, never in git)
    AGENTGATE_TOOL_PIN      pinned tool-list hash file (default backend/mcp_proxy/pinned_tools.sha256)
    DB_PATH                 same SQLite file as the web app

Nothing is printed to stdout: stdout is the MCP channel. Messages go to stderr.
"""

import argparse
import asyncio
import logging
import os
import shlex
import sys
from contextlib import AsyncExitStack
from pathlib import Path

import mcp.types as types
from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from backend import db, gate
from backend.gmail_tools import ARG_MODELS, EXPOSED_TOOLS, with_self_address
from backend.mcp_proxy import pin
from backend.mcp_proxy.core import GateProxy

REPO = Path(__file__).resolve().parents[2]

# Our own descriptions: the agent never sees the Gmail server's text (a changed description can't steer it).
DESCRIPTIONS = {
    "search_emails": "Search the inbox with Gmail search syntax. Returns message ids, subjects, senders and dates.",
    "read_email": "Read one email by its message id.",
    "list_email_labels": "List the mailbox's labels.",
    "draft_email": "Create a plain-text draft (it is NOT sent). Recipients and content are checked by AgentGate.",
    "update_draft": "Replace the content of a draft created earlier, keeping its draft id.",
    "delete_draft": "Discard a draft created earlier.",
    "send_draft": "Ask to send a draft created earlier. A human must approve every send.",
}


def agent_tools() -> list[types.Tool]:
    tools = []
    for name in EXPOSED_TOOLS:
        schema = (
            {"type": "object", "properties": {"draftId": {"type": "string"}}, "required": ["draftId"],
             "additionalProperties": False}
            if name == "send_draft"  # the agent names the draft; the content comes from AgentGate's ledger
            else ARG_MODELS[name].model_json_schema()
        )
        tools.append(types.Tool(name=name, description=DESCRIPTIONS[name], inputSchema=schema))
    return tools


def _inside_repo(path: str) -> bool:
    try:
        Path(path).resolve().relative_to(REPO)
        return True
    except ValueError:
        return False


def downstream_params() -> StdioServerParameters:
    """How to start the Gmail MCP server. Refuses key files inside the repo."""
    command = os.getenv("GMAIL_MCP_COMMAND", "").strip()
    if not command:
        raise SystemExit("GMAIL_MCP_COMMAND is not set (see docs/v2/RUN_PROXY.md)")
    paths = {k: os.getenv(k, "") for k in ("GMAIL_OAUTH_PATH", "GMAIL_CREDENTIALS_PATH")}
    for key, value in paths.items():
        if not value:
            raise SystemExit(f"{key} is not set; it must point outside the repo (see docs/v2/RUN_PROXY.md)")
        if _inside_repo(value):
            raise SystemExit(f"refusing: {key} points inside the repo; keep key files in %USERPROFILE%\\.agentgate\\")
    parts = [p.strip('"') for p in shlex.split(command, posix=False)]
    env = {**os.environ, **paths}
    # Start it in the key folder, never the repo: the server also looks for a key file in its start folder.
    return StdioServerParameters(command=parts[0], args=parts[1:], env=env,
                                 cwd=str(Path(paths["GMAIL_OAUTH_PATH"]).resolve().parent))


async def _connect(stack: AsyncExitStack) -> tuple[ClientSession, list[types.Tool]]:
    read, write = await stack.enter_async_context(stdio_client(downstream_params()))
    session = await stack.enter_async_context(ClientSession(read, write))
    await session.initialize()
    return session, (await session.list_tools()).tools


async def print_tool_hash() -> int:
    async with AsyncExitStack() as stack:
        _, tools = await _connect(stack)
    print(pin.tools_hash(tools))
    print(f"{len(tools)} tools: {', '.join(sorted(t.name for t in tools))}", file=sys.stderr)
    return 0


def pin_path() -> Path:
    return Path(os.getenv("AGENTGATE_TOOL_PIN", str(pin.DEFAULT_PIN)))


def build_server(proxy: GateProxy) -> Server:
    """The MCP server the agent talks to: our 7 tools, every call through `proxy` (gate → forward → log)."""
    server = Server("agentgate-proxy")

    @server.list_tools()
    async def _list() -> list[types.Tool]:
        return agent_tools()

    @server.call_tool(validate_input=False)  # the gate validates (R6), so malformed calls are logged too
    async def _call(name: str, arguments: dict | None) -> types.CallToolResult:
        out = await proxy.handle(name, arguments)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=out.text)],
            isError=out.is_error,
            _meta={"agentgate/verdict": out.verdict, "agentgate/rules": out.rules,
                   "agentgate/audit_id": out.audit_id, "agentgate/review_id": out.review_id},
        )

    return server


def session_forward(session: ClientSession):
    """Forward a gate-allowed call to the Gmail server over an open MCP session."""
    async def forward(name: str, args: dict) -> tuple[str, bool]:
        result = await session.call_tool(name, args)
        text = "\n".join(c.text for c in result.content if isinstance(c, types.TextContent))
        return text, bool(result.isError)
    return forward


async def serve() -> int:
    workspace_id = int(os.getenv("AGENTGATE_WORKSPACE_ID", "1"))
    db.init_db()
    async with AsyncExitStack() as stack:
        session, tools = await _connect(stack)
        if problem := pin.check(tools, pin_path()):
            print(f"agentgate proxy: refusing to start: {problem}", file=sys.stderr)
            return 2
        missing = set(EXPOSED_TOOLS) - {t.name for t in tools}
        if missing:
            print(f"agentgate proxy: refusing to start: the Gmail server lacks {sorted(missing)} (check --scopes)",
                  file=sys.stderr)
            return 2

        proxy = GateProxy(session_forward(session), with_self_address(gate.load_policy()), workspace_id=workspace_id)
        server = build_server(proxy)
        async with stdio_server() as (agent_read, agent_write):
            await server.run(agent_read, agent_write, server.create_initialization_options())
    return 0


def main(argv: list[str] | None = None) -> int:
    load_dotenv(REPO / ".env")
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    logging.getLogger("mcp").setLevel(logging.WARNING)  # the SDK logs every request at INFO
    ap = argparse.ArgumentParser(prog="python -m backend.mcp_proxy", description="AgentGate MCP proxy (v2)")
    ap.add_argument("--print-tool-hash", action="store_true", help="print the Gmail server's tool-list hash and exit")
    args = ap.parse_args(argv)
    return asyncio.run(print_tool_hash() if args.print_tool_hash else serve())
