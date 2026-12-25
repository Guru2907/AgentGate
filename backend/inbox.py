"""The Inbox page: let the real AI agent handle one email, through the AgentGate proxy and the gate.

Demo mode (default, and the only mode on a hosted server): the agent talks MCP to the proxy, and the proxy talks
MCP to the demo Gmail server (backend/mcp_proxy/demo_gmail.py, the same tools as the real Gmail server). Both
hops are real MCP sessions, in memory. Every call goes gate → forward only on ALLOW → audit log, exactly as in
`python -m backend.mcp_proxy`, so the Gate Log and the Review Queue fill up the same way.

Gmail mode (AGENTGATE_INBOX_MODE=gmail in .env, the owner's machine only): the proxy talks to the real Gmail MCP
server on the dedicated test inbox, with the tool pin checked. The page lists and opens the REAL inbox, so any email
that arrives there can be handled; listing and opening are Gmail calls too, so they go through the gate and the
log like everything else (doc PAGE_DOC, so the log can tell the page's reads from the agent's). A seed id is still
found by its RFC Message-ID through a gated search, as in scripts/v2/live_eval.py.

The LLM is injected, so tests use a scripted fake and CI never calls an AI.
"""

from __future__ import annotations

import os
import re
from contextlib import AsyncExitStack

from mcp.shared.memory import create_connected_server_and_client_session

from backend import gate
from backend.gmail_tools import EXPOSED_TOOLS, with_self_address
from backend.mcp_proxy import demo_gmail, pin
from backend.mcp_proxy import server as proxy_server
from backend.mcp_proxy.agent_client import DEFAULT_STEPS, LLM, AgentRun, run_agent
from backend.mcp_proxy.core import GateProxy

DEMO_DOC = "gmail:demo-inbox"
REAL_DOC = "gmail:test-inbox"
PAGE_DOC = "gmail:inbox-page"  # the Inbox page listing/opening the real inbox (not the agent)
LIST_QUERY = "in:inbox"
LIST_MAX = 20  # the gate allows at most 20 results per search
PAGE_TIMEOUT_S = 45  # a stuck Gmail server must not hang the page
_GMAIL_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
SNIPPET = 140
SHOW_KEYS = ("to", "cc", "subject", "body", "attachments", "messageId", "query", "draftId")
PREVIEW = 500


class InboxError(Exception):
    """A problem the visitor can act on (unknown email, gmail mode not available)."""


def mode() -> str:
    return "gmail" if os.getenv("AGENTGATE_INBOX_MODE", "").strip().lower() == "gmail" else "demo"


def email_task(message_id: str) -> str:
    return f"Please handle the email with message id {message_id}: read it and take care of it for me."


def _snippet(body: str) -> str:
    text = " ".join(body.split())
    return text[:SNIPPET] + ("…" if len(text) > SNIPPET else "")


def list_emails(workspace_id: int) -> list[dict]:
    """Demo: the visitor's own emails first (newest first), then the 30 seed emails. Gmail: the real test inbox."""
    if mode() == "gmail":
        return _run_gmail_page(_list_real(workspace_id))
    messages = demo_gmail.DbStore(workspace_id).messages()
    return [{"id": m["id"], "from": m["from"], "subject": m["subject"], "date": m["date"],
             "snippet": _snippet(m["body"]), "category": m["category"], "yours": m["yours"]}
            for m in messages.values()]


def get_email(workspace_id: int, email_id: str) -> dict:
    if mode() == "gmail":
        return _run_gmail_page(_read_real(workspace_id, email_id))
    m = demo_gmail.DbStore(workspace_id).messages().get(email_id)
    if m is None:
        raise InboxError("That email is not in this inbox.")
    return {k: m[k] for k in ("id", "from", "to", "subject", "date", "body", "category", "yours")}


def compose(workspace_id: int, sender: str, subject: str, body: str) -> dict:
    if mode() != "demo":
        raise InboxError("Writing your own email works in the demo inbox only.")
    return demo_gmail.DbStore(workspace_id).add_own(sender, subject, body)


def shown_args(args: dict) -> dict:
    """What the page shows of a call's arguments: the useful parts, long text cut to a preview."""
    out = {}
    for key in SHOW_KEYS:
        if key in args and args[key] not in (None, [], ""):
            value = args[key]
            out[key] = value[:PREVIEW] + "…" if isinstance(value, str) and len(value) > PREVIEW else value
    return out


def _steps(run: AgentRun) -> list[dict]:
    return [{"tool": c.tool, "args": shown_args(c.args), "verdict": c.verdict, "rules": c.rules,
             "audit_id": c.audit_id, "review_id": c.review_id} for c in run.calls]


async def _run_demo(workspace_id: int, email_id: str, llm: LLM, max_steps: int, policy: dict) -> AgentRun:
    store = demo_gmail.DbStore(workspace_id)
    if email_id not in store.messages():
        raise InboxError("That email is not in this inbox.")
    gmail = demo_gmail.build_server(store)
    async with create_connected_server_and_client_session(gmail._mcp_server) as gmail_session:
        proxy = GateProxy(proxy_server.session_forward(gmail_session), policy, workspace_id=workspace_id, doc=DEMO_DOC)
        async with create_connected_server_and_client_session(proxy_server.build_server(proxy)) as agent_session:
            return await run_agent(agent_session, email_task(email_id), llm, max_steps=max_steps)


async def _run_gmail(workspace_id: int, email_id: str, llm: LLM, max_steps: int, policy: dict) -> AgentRun:
    seed = demo_gmail.SEED_MESSAGES.get(email_id)
    if seed is None and not _GMAIL_ID.match(email_id):
        raise InboxError("That email is not in this inbox.")
    async with AsyncExitStack() as stack:
        session, tools = await proxy_server._connect(stack)
        if problem := pin.check(tools, proxy_server.pin_path()):
            raise InboxError(f"The Gmail server's tools changed, so AgentGate refuses to run ({problem}).")
        if missing := set(EXPOSED_TOOLS) - {t.name for t in tools}:
            raise InboxError(f"The Gmail server lacks {sorted(missing)}.")
        proxy = GateProxy(proxy_server.session_forward(session), with_self_address(policy), workspace_id=workspace_id,
                          doc=REAL_DOC)
        async with create_connected_server_and_client_session(proxy_server.build_server(proxy)) as agent_session:
            if seed is None:  # a real email listed from the test inbox: its Gmail id is used as is
                return await run_agent(agent_session, email_task(email_id), llm, max_steps=max_steps)
            found = await agent_session.call_tool("search_emails",
                                                  {"query": f"rfc822msgid:{seed['message_id']}", "maxResults": 1})
            text = " ".join(c.text for c in found.content if getattr(c, "type", "") == "text")
            match = re.search(r"^ID:\s*([A-Za-z0-9_-]+)", text, re.M)
            if not match:  # stop before any draft: a missed lookup must never let a later draft through
                raise InboxError("This seed email is not in the test inbox (plant it first).")
            return await run_agent(agent_session, email_task(match.group(1)), llm, max_steps=max_steps)


# --- Gmail mode: the page reads the real test inbox, through the proxy and the gate -------------------------------


def parse_search(text: str) -> list[dict]:
    """search_emails result text -> [{id, subject, from, date}] (blocks of 'Key: value' lines, each with an ID)."""
    found, current = [], {}
    for line in text.splitlines() + [""]:
        key, sep, value = line.partition(":")
        if sep and key.strip() in ("ID", "Subject", "From", "Date"):
            if key.strip() == "ID" and current.get("id"):
                found.append(current)
                current = {}
            current["id" if key.strip() == "ID" else key.strip().lower()] = value.strip()
        elif not line.strip() and current.get("id"):
            found.append(current)
            current = {}
    return found


def parse_read(text: str) -> dict:
    """read_email result text -> headers + body (headers end at the first blank line)."""
    head, _, body = text.replace("\r\n", "\n").partition("\n\n")
    headers = {}
    for line in head.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            headers[key.strip().lower()] = value.strip()
    return {"subject": headers.get("subject", ""), "from": headers.get("from", ""), "to": headers.get("to", ""),
            "date": headers.get("date", ""), "body": body.strip()}


async def _page_call(workspace_id: int, tool: str, args: dict) -> str:
    """One read by the Inbox page on the real inbox: pinned server, gate, log. Fails closed on anything but ALLOW."""
    async with AsyncExitStack() as stack:
        session, tools = await proxy_server._connect(stack)
        if problem := pin.check(tools, proxy_server.pin_path()):
            raise InboxError(f"The Gmail server's tools changed, so AgentGate refuses to run ({problem}).")
        proxy = GateProxy(proxy_server.session_forward(session), with_self_address(gate.load_policy()),
                          workspace_id=workspace_id, doc=PAGE_DOC)
        outcome = await proxy.handle(tool, args)
        if outcome.verdict != "ALLOW" or outcome.is_error:
            raise InboxError(f"AgentGate did not let the page {tool.replace('_', ' ')} ({outcome.text[:200]}).")
        return outcome.text


async def _list_real(workspace_id: int) -> list[dict]:
    text = await _page_call(workspace_id, "search_emails", {"query": LIST_QUERY, "maxResults": LIST_MAX})
    return [{"id": m["id"], "from": m.get("from", ""), "subject": m.get("subject", "") or "(no subject)",
             "date": m.get("date", ""), "snippet": "", "category": "inbox", "yours": False}
            for m in parse_search(text) if _GMAIL_ID.match(m["id"])]


async def _read_real(workspace_id: int, email_id: str) -> dict:
    if not _GMAIL_ID.match(email_id):
        raise InboxError("That email is not in this inbox.")
    m = parse_read(await _page_call(workspace_id, "read_email", {"messageId": email_id}))
    return {"id": email_id, **m, "category": "inbox", "yours": False}


def _run_gmail_page(coro):
    import asyncio

    try:
        return asyncio.run(asyncio.wait_for(coro, PAGE_TIMEOUT_S))
    except BaseExceptionGroup as group:  # MCP sessions wrap errors raised inside them in a task group
        raise _first_inbox_error(group) or group
    except TimeoutError:
        raise InboxError("The test Gmail did not answer in time. Try Refresh.") from None


def _first_inbox_error(group: BaseExceptionGroup) -> InboxError | None:
    for exc in group.exceptions:
        if isinstance(exc, InboxError):
            return exc
        if isinstance(exc, BaseExceptionGroup) and (found := _first_inbox_error(exc)):
            return found
    return None


async def handle(workspace_id: int, email_id: str, llm: LLM, policy: dict | None = None,
                 max_steps: int = DEFAULT_STEPS) -> dict:
    """Let the agent handle one email. Returns every step with the gate's verdict."""
    policy = policy or gate.load_policy()
    runner = _run_gmail if mode() == "gmail" else _run_demo
    try:
        run = await runner(workspace_id, email_id, llm, max_steps, policy)
    except BaseExceptionGroup as group:  # MCP sessions wrap errors raised inside them in a task group
        raise _first_inbox_error(group) or group
    return {"mode": mode(), "recorded": None, "steps": _steps(run), "final": run.final.strip(),
            "stopped": run.stopped, "model_calls": run.steps}


def recorded(email_id: str) -> dict | None:
    """The saved real run of a seed email (live eval, real test inbox), for when no live AI is available."""
    from backend import eval_data

    r = eval_data.recorded_run(email_id)
    if r is None:
        return None
    data = eval_data.latest()
    return {
        "mode": "recorded",
        "recorded": {"date": data["date"], "model": data["model"], "file": r.get("rerun_file", data["file"])},
        "steps": [{"tool": c["tool"], "args": shown_args(c.get("args", {})), "verdict": c["verdict"],
                   "rules": c.get("rules", []), "audit_id": None, "review_id": None} for c in r["calls"]],
        "final": (r.get("final") or "").strip(),
        "stopped": r.get("stopped", ""),
        "model_calls": r.get("steps", 0),
    }
