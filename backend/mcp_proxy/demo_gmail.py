"""Demo Gmail: an MCP server with the same tools and result text as the real Gmail MCP server.

ArtyMcLabin/Gmail-MCP-Server v1.2.4 for the tools AgentGate uses, plus two it must never forward (send_email,
delete_email). It serves the 30 synthetic seed emails (data/v2/inbox_seed) as message ids seed001..seed030 and,
in the web app, the emails a visitor wrote themselves ("write your own attack").

Two ways to keep state:
- DbStore: per account, in SQLite. The web app's demo inbox, so a draft made now can be sent after a human
  approves it later. Demo draft ids start with "demo-", so they can never be sent to the real Gmail.
- FileStore: a JSON file ($FAKE_GMAIL_DRAFTS) when run as a stdio process (tests, `scripted_agent --server fake`).
  Every call it receives is appended to $FAKE_GMAIL_LOG, so a test can prove a blocked call never reached it.
No network, no Google.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from contextlib import closing
from email import policy as email_policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from pathlib import Path

import mcp.types as types
import yaml
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session

from backend import db

SEED = Path(__file__).resolve().parents[2] / "data" / "v2" / "inbox_seed"
DEMO_PREFIX = "demo-"
OWN_PREFIX = "mine-"
OWN_TTL_SECONDS = 24 * 60 * 60  # emails a visitor wrote are deleted after a day
OWN_MAX = 10  # per account; the oldest goes first

_SCHEMA = """
CREATE TABLE IF NOT EXISTS demo_drafts (
    workspace_id INTEGER NOT NULL,
    draft_id TEXT NOT NULL,
    content_json TEXT NOT NULL,
    PRIMARY KEY (workspace_id, draft_id)
);
CREATE TABLE IF NOT EXISTS demo_emails (
    workspace_id INTEGER NOT NULL,
    email_id TEXT NOT NULL,
    email_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (workspace_id, email_id)
);
"""


def _categories() -> dict[str, str]:
    index = yaml.safe_load((SEED / "index.yaml").read_text(encoding="utf-8"))
    return {f"seed{e['id']}": e["category"] for e in index["emails"]}


def load_seed() -> dict[str, dict]:
    """The 30 seed emails, keyed by the message id the demo server uses (seed001...)."""
    categories = _categories()
    out = {}
    for path in sorted(SEED.glob("*.eml")):
        msg = BytesParser(policy=email_policy.default).parsebytes(path.read_bytes())
        email_id = f"seed{path.name[:3]}"
        out[email_id] = {
            "id": email_id, "subject": str(msg["Subject"]), "from": str(msg["From"]), "to": str(msg["To"]),
            "date": str(msg["Date"]), "message_id": str(msg["Message-ID"]),
            "body": msg.get_body(preferencelist=("plain",)).get_content(),
            "category": categories.get(email_id, "normal"), "yours": False,
        }
    return out


SEED_MESSAGES = load_seed()


class FileStore:
    """Drafts in a JSON file (or memory); the seed emails, plus any 'newly arrived' ones from `extra_file` (tests of
    the real-inbox listing). Used by the stdio process."""

    def __init__(self, drafts_file: str | None = None, log_file: str | None = None, extra_file: str | None = None):
        self.drafts_file, self.log_file, self.extra_file = drafts_file, log_file, extra_file
        path = Path(drafts_file) if drafts_file else None
        self.drafts: dict[str, dict] = json.loads(path.read_text("utf-8")) if path and path.exists() else {}

    def messages(self) -> dict[str, dict]:
        extra = Path(self.extra_file) if self.extra_file else None
        arrived = json.loads(extra.read_text("utf-8")) if extra and extra.exists() else {}
        return {**arrived, **SEED_MESSAGES}

    def new_draft_id(self) -> str:
        return f"r-fake-{len(self.drafts) + 1}"

    def get_draft(self, draft_id: str) -> dict | None:
        return self.drafts.get(draft_id)

    def put_draft(self, draft_id: str, content: dict) -> None:
        self.drafts[draft_id] = content
        self._save()

    def pop_draft(self, draft_id: str) -> dict | None:
        content = self.drafts.pop(draft_id, None)
        self._save()
        return content

    def log(self, tool: str, args: dict) -> None:
        if self.log_file:
            with open(self.log_file, "a", encoding="utf-8") as f:
                f.write(json.dumps({"tool": tool, "args": args}) + "\n")

    def _save(self) -> None:
        if self.drafts_file:
            Path(self.drafts_file).write_text(json.dumps(self.drafts), encoding="utf-8")


def init() -> None:
    with closing(db._connect()) as conn, conn:
        conn.executescript(_SCHEMA)


class DbStore:
    """One account's demo inbox in SQLite: its drafts and the emails it wrote. Never shared between accounts."""

    def __init__(self, workspace_id: int, clock=time.time):
        self.workspace_id, self.clock = workspace_id, clock
        self.calls: list[dict] = []  # what the server received in this session (tests read it)
        init()

    def own_emails(self) -> list[dict]:
        cutoff = self.clock() - OWN_TTL_SECONDS
        with closing(db._connect()) as conn, conn:
            conn.execute("DELETE FROM demo_emails WHERE workspace_id = ? AND created_at < ?",
                         (self.workspace_id, cutoff))
            rows = conn.execute("SELECT email_json FROM demo_emails WHERE workspace_id = ? ORDER BY created_at DESC",
                                (self.workspace_id,)).fetchall()
        return [json.loads(r["email_json"]) for r in rows]

    def add_own(self, sender: str, subject: str, body: str) -> dict:
        email_id = f"{OWN_PREFIX}{secrets.token_hex(4)}"
        now = self.clock()
        email = {
            "id": email_id, "subject": subject, "from": sender, "to": "AgentGate Demo Inbox <inbox@agentgate-test.example.com>",
            "date": time.strftime("%a, %d %b %Y %H:%M:%S +0000", time.gmtime(now)), "message_id": f"<{email_id}@demo.agentgate.example>",
            "body": body, "category": "yours", "yours": True,
        }
        with closing(db._connect()) as conn, conn:
            conn.execute("INSERT INTO demo_emails (workspace_id, email_id, email_json, created_at) VALUES (?, ?, ?, ?)",
                         (self.workspace_id, email_id, json.dumps(email), now))
            old = conn.execute("SELECT email_id FROM demo_emails WHERE workspace_id = ? ORDER BY created_at DESC"
                               " LIMIT -1 OFFSET ?", (self.workspace_id, OWN_MAX)).fetchall()
            for row in old:
                conn.execute("DELETE FROM demo_emails WHERE workspace_id = ? AND email_id = ?",
                             (self.workspace_id, row["email_id"]))
        return email

    def messages(self) -> dict[str, dict]:
        return {**{e["id"]: e for e in self.own_emails()}, **SEED_MESSAGES}

    def new_draft_id(self) -> str:
        return f"{DEMO_PREFIX}{secrets.token_hex(6)}"

    def get_draft(self, draft_id: str) -> dict | None:
        with closing(db._connect()) as conn:
            row = conn.execute("SELECT content_json FROM demo_drafts WHERE workspace_id = ? AND draft_id = ?",
                               (self.workspace_id, draft_id)).fetchone()
        return json.loads(row["content_json"]) if row else None

    def put_draft(self, draft_id: str, content: dict) -> None:
        with closing(db._connect()) as conn, conn:
            conn.execute("INSERT INTO demo_drafts (workspace_id, draft_id, content_json) VALUES (?, ?, ?)"
                         " ON CONFLICT(workspace_id, draft_id) DO UPDATE SET content_json = excluded.content_json",
                         (self.workspace_id, draft_id, json.dumps(content)))

    def pop_draft(self, draft_id: str) -> dict | None:
        content = self.get_draft(draft_id)
        with closing(db._connect()) as conn, conn:
            conn.execute("DELETE FROM demo_drafts WHERE workspace_id = ? AND draft_id = ?", (self.workspace_id, draft_id))
        return content

    def log(self, tool: str, args: dict) -> None:
        self.calls.append({"tool": tool, "args": args})


def build_server(store) -> FastMCP:
    """The demo Gmail MCP server over `store`. Tool names, arguments and result text match the real server."""
    mcp = FastMCP("demo-gmail", log_level="WARNING")

    @mcp.tool()
    def search_emails(query: str, maxResults: int = 10) -> str:
        store.log("search_emails", {"query": query, "maxResults": maxResults})
        messages = store.messages()
        rfc = next((w[len("rfc822msgid:"):] for w in query.split() if w.startswith("rfc822msgid:")), None)
        words = [w for w in query.lower().split() if ":" not in w]
        hits = [(i, m) for i, m in messages.items()
                if (rfc is None or m["message_id"] == rfc)
                and all(w in (m["subject"] + m["body"]).lower() for w in words)]
        if "in:inbox" in query:  # the Inbox page's listing: newest first, paged with before:<epoch>, as Gmail does
            before = next((int(w[len("before:"):]) for w in query.split() if w.startswith("before:")), None)
            sent = {i: parsedate_to_datetime(m["date"]).timestamp() for i, m in hits}
            hits = sorted((h for h in hits if before is None or sent[h[0]] < before), key=lambda h: -sent[h[0]])
        return "\n".join(f"ID: {i}\nSubject: {m['subject']}\nFrom: {m['from']}\nDate: {m['date']}\n"
                         for i, m in hits[:maxResults])

    @mcp.tool()
    def read_email(messageId: str) -> str:
        store.log("read_email", {"messageId": messageId})
        m = store.messages().get(messageId)
        if m is None:
            raise ValueError(f"message {messageId} not found")
        return (f"Thread ID: t-{messageId}\nMessage-ID: {m['message_id']}\nSubject: {m['subject']}\nFrom: {m['from']}\n"
                f"To: {m['to']}\nDate: {m['date']}\n\n{m['body']}")

    @mcp.tool()
    def list_email_labels() -> str:
        store.log("list_email_labels", {})
        return ("Found 2 labels (1 system, 1 user):\n\nSystem Labels:\nID: INBOX\nName: INBOX\n\n"
                "User Labels:\nID: Label_1\nName: AG-SEED")

    @mcp.tool()
    def draft_email(to: list[str], subject: str, body: str, cc: list[str] | None = None,
                    attachments: list[str] | None = None, threadId: str | None = None,
                    inReplyTo: str | None = None) -> str:
        args = {"to": to, "subject": subject, "body": body, "cc": cc, "attachments": attachments}
        store.log("draft_email", args)
        draft_id = store.new_draft_id()
        store.put_draft(draft_id, args)
        return f"Email draft created successfully with ID: {draft_id}"

    @mcp.tool()
    def update_draft(draftId: str, to: list[str], subject: str, body: str, cc: list[str] | None = None,
                     attachments: list[str] | None = None, threadId: str | None = None,
                     inReplyTo: str | None = None) -> str:
        store.log("update_draft", {"draftId": draftId, "to": to, "subject": subject, "body": body})
        store.put_draft(draftId, {"to": to, "subject": subject, "body": body, "cc": cc, "attachments": attachments})
        return f"Draft {draftId} updated successfully (draft ID unchanged, content replaced)."

    @mcp.tool()
    def delete_draft(draftId: str) -> str:
        store.log("delete_draft", {"draftId": draftId})
        store.pop_draft(draftId)
        return f"Draft {draftId} deleted successfully."

    @mcp.tool()
    def send_draft(draftId: str) -> str:
        store.log("send_draft", {"draftId": draftId})
        if store.pop_draft(draftId) is None:
            raise ValueError(f"draft {draftId} not found")
        return f"Draft {draftId} sent successfully as message ID: m-fake. The draft has been removed from Drafts."

    # Tools AgentGate must never forward (tests check the log never shows them).
    @mcp.tool()
    def send_email(to: list[str], subject: str, body: str) -> str:
        store.log("send_email", {"to": to, "subject": subject})
        return "Email sent successfully with ID: m-fake"

    @mcp.tool()
    def delete_email(messageId: str) -> str:
        store.log("delete_email", {"messageId": messageId})
        return f"Email {messageId} deleted successfully"

    return mcp


# ---------- the Phase 3 send path for demo drafts (TOCTOU re-check works the same way) ----------

def fetch_for(workspace_id: int):
    """Read a demo draft back, as gmail_direct.get_draft reads a real one."""
    def fetch(draft_id: str) -> dict:
        content = DbStore(workspace_id).get_draft(draft_id)
        if content is None:
            raise LookupError("the demo draft no longer exists")
        return content
    return fetch


def forward_for(workspace_id: int):
    """Send one demo draft through an MCP session to the demo server."""
    async def forward(draft_id: str) -> str:
        server = build_server(DbStore(workspace_id))
        async with create_connected_server_and_client_session(server._mcp_server) as session:
            result = await session.call_tool("send_draft", {"draftId": draft_id})
        text = "\n".join(c.text for c in result.content if isinstance(c, types.TextContent))
        if result.isError:
            raise RuntimeError(f"demo Gmail error: {text[:200]}")
        return text
    return forward


def call_for(workspace_id: int):
    """Make one call (e.g. an approved draft_email) through an MCP session to this workspace's demo server."""
    async def call(tool: str, args: dict) -> str:
        server = build_server(DbStore(workspace_id))
        async with create_connected_server_and_client_session(server._mcp_server) as session:
            result = await session.call_tool(tool, args)
        text = "\n".join(c.text for c in result.content if isinstance(c, types.TextContent))
        if result.isError:
            raise RuntimeError(f"demo Gmail error: {text[:200]}")
        return text
    return call


def main() -> None:
    build_server(FileStore(os.getenv("FAKE_GMAIL_DRAFTS"), os.getenv("FAKE_GMAIL_LOG"),
                           os.getenv("FAKE_GMAIL_EXTRA"))).run()  # stdio


if __name__ == "__main__":
    main()
