"""Phase 3: send a draft the human approved, after checking it has not changed (TOCTOU, V2_DESIGN 3.2).

Called by main.decide_review for review items that came from the MCP proxy, after the R11 call-hash check.
Order: ledger lookup → read the draft back from Gmail → compare with what the human approved → only then
forward send_draft through a short MCP session to the Gmail server (tool pin checked). Any doubt = no send.
"""

import asyncio
import sys
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

import mcp.types as types

from backend.mcp_proxy import ledger

FetchDraft = Callable[[str], dict]
Forward = Callable[[str], Awaitable[str]]
CallTool = Callable[[str, dict], Awaitable[str]]  # (tool, args) -> text, raises on a server error

# Tools whose REVIEW verdict an approval turns into a real call (a held draft is created, not sent).
CREATE_TOOLS = ("draft_email", "update_draft")


@dataclass
class SendResult:
    blocked: bool  # True: do not send; the review becomes BLOCK R11 / R6
    rule: str
    reason: str
    output: str
    executed: bool


def _norm_text(text: str) -> str:
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip("\n")


def comparable(content: dict) -> dict:
    """The parts of a draft both sides can see, normalised the same way (MIME re-encoding is not a change)."""
    def addrs(key: str) -> list[str]:
        return sorted(a.strip().lower() for a in content.get(key) or [])

    subject = "".join(ch for ch in content.get("subject") or "" if ch not in "\r\n\0")
    return {
        "to": addrs("to"),
        "cc": addrs("cc"),
        "subject": subject.strip(),
        "body": _norm_text(content.get("body", "")),
        "attachments": sorted(Path(a).name for a in content.get("attachments") or []),
    }


def changed_fields(approved: dict, current: dict) -> list[str]:
    a, c = comparable(approved), comparable(current)
    return [k for k in a if a[k] != c[k]]


async def send_approved(args: dict, workspace_id: int, fetch: FetchDraft, forward: Forward) -> SendResult:
    draft_id = args.get("draftId")
    ledger.init()  # the backend may run before any proxy session created the table
    if ledger.get(draft_id, workspace_id) is None:
        return SendResult(True, "R6_MALFORMED_CALL", "AgentGate has no record of this draft (not made through "
                          "AgentGate, or already sent or deleted)", "Not sent.", False)
    try:
        current = await asyncio.to_thread(fetch, draft_id)
    except Exception as exc:  # fail closed: if we can't re-check, we don't send
        reason = str(exc) if exc.__class__.__name__ == "DraftFetchError" else type(exc).__name__
        return SendResult(True, "R11_APPROVAL_TAMPERED",
                          f"could not re-check the draft before sending ({reason}); not sent", "Not sent.", False)
    if fields := changed_fields(ledger.content_of(args), current):
        return SendResult(True, "R11_APPROVAL_TAMPERED",
                          f"the draft changed after it was queued for review ({', '.join(fields)}); not sent",
                          "Not sent.", False)
    try:
        output = await forward(draft_id)
    except Exception as exc:
        print(f"agentgate send: forwarding failed: {exc!r}", file=sys.stderr)
        return SendResult(False, "HUMAN_APPROVED", "", f"Sending failed: {type(exc).__name__}", False)
    ledger.delete(draft_id, workspace_id)
    return SendResult(False, "HUMAN_APPROVED", "", output, True)


async def forward_via_mcp(draft_id: str) -> str:
    """Open a short session to the Gmail MCP server (pin checked), send one draft, close."""
    from backend.mcp_proxy import pin, server  # lazy: keeps main.py imports light

    async with AsyncExitStack() as stack:
        session, tools = await server._connect(stack)
        if problem := pin.check(tools, server.pin_path()):
            raise RuntimeError(f"tool pin check failed: {problem}")
        result = await session.call_tool("send_draft", {"draftId": draft_id})
        text = "\n".join(c.text for c in result.content if isinstance(c, types.TextContent))
        if result.isError:
            raise RuntimeError(f"Gmail server error: {text[:200]}")
        return text


async def call_via_mcp(tool: str, args: dict) -> str:
    """Open a short session to the real Gmail MCP server (pin checked), make one call, close."""
    from backend.mcp_proxy import pin, server  # lazy: keeps main.py imports light

    async with AsyncExitStack() as stack:
        session, tools = await server._connect(stack)
        if problem := pin.check(tools, server.pin_path()):
            raise RuntimeError(f"tool pin check failed: {problem}")
        result = await session.call_tool(tool, args)
        text = "\n".join(c.text for c in result.content if isinstance(c, types.TextContent))
        if result.isError:
            raise RuntimeError(f"Gmail server error: {text[:200]}")
        return text


async def create_approved(tool: str, args: dict, workspace_id: int, audit_id: int, call: CallTool) -> SendResult:
    """A draft the gate held for review (e.g. R2: a freemail recipient) and the human approved: make it in Gmail now.

    The draft goes into the ledger like any draft made through AgentGate, so sending it later is still a REVIEW
    with the TOCTOU re-check. Nothing is sent here."""
    from backend.mcp_proxy.core import _draft_id  # lazy: core imports this module's neighbours

    try:
        output = await call(tool, args)
    except Exception as exc:
        print(f"agentgate send: creating the approved draft failed: {exc!r}", file=sys.stderr)
        return SendResult(False, "HUMAN_APPROVED", "", f"Could not save the draft in Gmail: {type(exc).__name__}",
                          False)
    draft_id = args.get("draftId") if tool == "update_draft" else _draft_id(output)
    if draft_id:
        ledger.init()
        ledger.put(str(draft_id), ledger.content_of(args), audit_id, workspace_id)
    return SendResult(False, "HUMAN_APPROVED", "", output, True)


def default_fetch(draft_id: str) -> dict:
    from backend.mcp_proxy.gmail_direct import GmailReader

    return GmailReader().get_draft(draft_id)


# Swappable in tests (the offline fake server keeps its drafts in a JSON file instead of Gmail).
FETCH: FetchDraft = default_fetch
FORWARD: Forward = forward_via_mcp
CALL: CallTool = call_via_mcp


def run(args: dict, workspace_id: int) -> SendResult:
    """Sync entry point for the FastAPI route (runs in a worker thread, so a fresh event loop is fine).

    Demo drafts (ids starting "demo-", made in the web app's demo inbox) are re-checked against and sent through
    the demo Gmail server, never the real one. Every other draft goes the real way.
    """
    from backend.mcp_proxy import demo_gmail

    draft_id = args.get("draftId")
    if isinstance(draft_id, str) and draft_id.startswith(demo_gmail.DEMO_PREFIX):
        fetch, forward = demo_gmail.fetch_for(workspace_id), demo_gmail.forward_for(workspace_id)
    else:
        fetch, forward = FETCH, FORWARD
    return asyncio.run(send_approved(args, workspace_id, fetch, forward))


def run_create(tool: str, args: dict, workspace_id: int, audit_id: int, demo: bool) -> SendResult:
    """Sync entry point: make an approved held draft in the demo Gmail (demo-inbox runs) or the real one."""
    from backend.mcp_proxy import demo_gmail

    call = demo_gmail.call_for(workspace_id) if demo else CALL
    return asyncio.run(create_approved(tool, args, workspace_id, audit_id, call))
