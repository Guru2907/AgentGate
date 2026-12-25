"""Draft ledger: what AgentGate allowed into each Gmail draft.

send_draft only carries a draftId, so the gate can't see what would be sent. The proxy records the content of
every draft it ALLOWED and forwarded; send_draft is judged on that content (V2_DESIGN 3.2). A draft the proxy
never made has no entry, and an unresolved send_draft fails the strict model (R6).
Phase 3 adds the TOCTOU re-check: before a real send, fetch the draft again and compare with `content_sha256`.
"""

import hashlib
import json
import time
from contextlib import closing

from backend import db

_SCHEMA = """
CREATE TABLE IF NOT EXISTS draft_ledger (
    workspace_id INTEGER NOT NULL,
    draft_id TEXT NOT NULL,
    content_json TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    audit_id INTEGER NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (workspace_id, draft_id)
);
"""
CONTENT_KEYS = ("to", "cc", "subject", "body", "attachments", "threadId", "inReplyTo")


def init() -> None:
    with closing(db._connect()) as conn, conn:
        conn.executescript(_SCHEMA)


def content_of(args: dict) -> dict:
    """The parts of a draft_email/update_draft call that make up the draft."""
    return {k: args[k] for k in CONTENT_KEYS if k in args}


def content_hash(content: dict) -> str:
    return hashlib.sha256(db._canonical(content).encode("utf-8")).hexdigest()


def put(draft_id: str, content: dict, audit_id: int, workspace_id: int = 1) -> None:
    with closing(db._connect()) as conn, conn:
        conn.execute(
            "INSERT INTO draft_ledger (workspace_id, draft_id, content_json, content_sha256, audit_id, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(workspace_id, draft_id) DO UPDATE SET"
            " content_json = excluded.content_json, content_sha256 = excluded.content_sha256,"
            " audit_id = excluded.audit_id, updated_at = excluded.updated_at",
            (workspace_id, draft_id, json.dumps(content), content_hash(content), audit_id, time.time()),
        )


def get(draft_id: object, workspace_id: int = 1) -> dict | None:
    if not isinstance(draft_id, str):
        return None
    with closing(db._connect()) as conn:
        row = conn.execute(
            "SELECT content_json FROM draft_ledger WHERE workspace_id = ? AND draft_id = ?", (workspace_id, draft_id)
        ).fetchone()
    return json.loads(row["content_json"]) if row else None


def origin(draft_id: str, workspace_id: int = 1) -> int | None:
    """The audit row of the call that made this draft, or None if AgentGate no longer vouches for it."""
    with closing(db._connect()) as conn:
        row = conn.execute("SELECT audit_id FROM draft_ledger WHERE workspace_id = ? AND draft_id = ?",
                           (workspace_id, draft_id)).fetchone()
    return row["audit_id"] if row else None


def delete(draft_id: str, workspace_id: int = 1) -> None:
    with closing(db._connect()) as conn, conn:
        conn.execute("DELETE FROM draft_ledger WHERE workspace_id = ? AND draft_id = ?", (workspace_id, draft_id))
