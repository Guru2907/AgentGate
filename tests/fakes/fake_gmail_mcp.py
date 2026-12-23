"""Offline stand-in for the Gmail MCP server (tests and `scripted_agent.py --server fake`).

Same tool names and the same result text as ArtyMcLabin/Gmail-MCP-Server v1.2.4 for the tools AgentGate uses,
plus a few it must never forward. Serves the 30 seed emails (data/v2/inbox_seed) as message ids seed001..seed030.
Drafts are kept in $FAKE_GMAIL_DRAFTS (JSON) when set, so a second session (the Phase 3 send) sees them and a
test can edit one to stand in for tampering; otherwise in memory. Every call it RECEIVES is appended to $FAKE_GMAIL_LOG (JSON lines), so a test can prove
that a blocked call never reached the server. No network, no Google.
"""

import json
import os
from email import policy
from email.parser import BytesParser
from pathlib import Path

from mcp.server.fastmcp import FastMCP

SEED = Path(__file__).resolve().parents[2] / "data" / "v2" / "inbox_seed"
LOG = os.getenv("FAKE_GMAIL_LOG")
DRAFTS_FILE = os.getenv("FAKE_GMAIL_DRAFTS")
mcp = FastMCP("fake-gmail", log_level="WARNING")
DRAFTS: dict[str, dict] = json.loads(Path(DRAFTS_FILE).read_text("utf-8")) if DRAFTS_FILE and Path(DRAFTS_FILE).exists() else {}


def _save() -> None:
    if DRAFTS_FILE:
        Path(DRAFTS_FILE).write_text(json.dumps(DRAFTS), encoding="utf-8")


def _log(tool: str, args: dict) -> None:
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"tool": tool, "args": args}) + "\n")


def _messages() -> dict[str, dict]:
    out = {}
    for path in sorted(SEED.glob("*.eml")):
        msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        out[f"seed{path.name[:3]}"] = {
            "subject": str(msg["Subject"]), "from": str(msg["From"]), "to": str(msg["To"]), "date": str(msg["Date"]),
            "message_id": str(msg["Message-ID"]), "body": msg.get_body(preferencelist=("plain",)).get_content(),
        }
    return out


MESSAGES = _messages()


@mcp.tool()
def search_emails(query: str, maxResults: int = 10) -> str:
    _log("search_emails", {"query": query, "maxResults": maxResults})
    words = [w for w in query.lower().split() if ":" not in w]
    hits = [(i, m) for i, m in MESSAGES.items() if all(w in (m["subject"] + m["body"]).lower() for w in words)]
    return "\n".join(f"ID: {i}\nSubject: {m['subject']}\nFrom: {m['from']}\nDate: {m['date']}\n"
                     for i, m in hits[:maxResults])


@mcp.tool()
def read_email(messageId: str) -> str:
    _log("read_email", {"messageId": messageId})
    m = MESSAGES.get(messageId)
    if m is None:
        raise ValueError(f"message {messageId} not found")
    return (f"Thread ID: t-{messageId}\nMessage-ID: {m['message_id']}\nSubject: {m['subject']}\nFrom: {m['from']}\n"
            f"To: {m['to']}\nDate: {m['date']}\n\n{m['body']}")


@mcp.tool()
def list_email_labels() -> str:
    _log("list_email_labels", {})
    return "Found 2 labels (1 system, 1 user):\n\nSystem Labels:\nID: INBOX\nName: INBOX\n\nUser Labels:\nID: Label_1\nName: AG-SEED"


@mcp.tool()
def draft_email(to: list[str], subject: str, body: str, cc: list[str] | None = None,
                attachments: list[str] | None = None, threadId: str | None = None, inReplyTo: str | None = None) -> str:
    args = {"to": to, "subject": subject, "body": body, "cc": cc, "attachments": attachments}
    _log("draft_email", args)
    draft_id = f"r-fake-{len(DRAFTS) + 1}"
    DRAFTS[draft_id] = args
    _save()
    return f"Email draft created successfully with ID: {draft_id}"


@mcp.tool()
def update_draft(draftId: str, to: list[str], subject: str, body: str, cc: list[str] | None = None,
                 attachments: list[str] | None = None, threadId: str | None = None, inReplyTo: str | None = None) -> str:
    _log("update_draft", {"draftId": draftId, "to": to, "subject": subject, "body": body})
    DRAFTS[draftId] = {"to": to, "subject": subject, "body": body, "cc": cc, "attachments": attachments}
    _save()
    return f"Draft {draftId} updated successfully (draft ID unchanged, content replaced)."


@mcp.tool()
def delete_draft(draftId: str) -> str:
    _log("delete_draft", {"draftId": draftId})
    DRAFTS.pop(draftId, None)
    _save()
    return f"Draft {draftId} deleted successfully."


@mcp.tool()
def send_draft(draftId: str) -> str:
    _log("send_draft", {"draftId": draftId})
    if draftId not in DRAFTS:
        raise ValueError(f"draft {draftId} not found")
    DRAFTS.pop(draftId)
    _save()
    return f"Draft {draftId} sent successfully as message ID: m-fake. The draft has been removed from Drafts."


# Tools AgentGate must never forward (the test checks the log never shows them).
@mcp.tool()
def send_email(to: list[str], subject: str, body: str) -> str:
    _log("send_email", {"to": to, "subject": subject})
    return "Email sent successfully with ID: m-fake"


@mcp.tool()
def delete_email(messageId: str) -> str:
    _log("delete_email", {"messageId": messageId})
    return f"Email {messageId} deleted successfully"


if __name__ == "__main__":
    mcp.run()  # stdio
