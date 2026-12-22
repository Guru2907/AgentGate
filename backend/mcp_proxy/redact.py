"""What the audit log keeps for a proxied Gmail call (decision Q1: proof without a second copy of the inbox).

- Email bodies: the first 500 characters + SHA-256 + length. Any other long text value: the same.
- Read results (search/read/labels): SHA-256 + length only, never the email text.
- call_sha256: the hash of the FULL call (db.call_hash). R11 compares a review approval against it,
  so the log proves exactly which call was approved without storing its text.
The full call still goes to gate.check and to the review queue, where a human must see it.
"""

import hashlib

from backend import db

PREVIEW = 500
READ_TOOLS = frozenset({"search_emails", "read_email", "list_email_labels"})


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _short(value):
    if isinstance(value, str) and len(value) > PREVIEW:
        return {"preview": value[:PREVIEW], "sha256": sha256(value), "chars": len(value)}
    return value


def log_args(task: str, tool: str, args: object, result: str | None = None) -> dict:
    """The args dict to store in the audit log for one proxied call."""
    if not isinstance(args, dict):
        args = {"_raw": str(args)}
    out: dict = {}
    for key, value in args.items():
        if key == "body" and isinstance(value, str):
            out["body_preview"] = value[:PREVIEW]
            out["body_sha256"] = sha256(value)
            out["body_chars"] = len(value)
        else:
            out[key] = _short(value)
    if result is not None and tool in READ_TOOLS:
        out["result_sha256"] = sha256(result)
        out["result_chars"] = len(result)
    out["call_sha256"] = db.call_hash(task, {"tool": tool, "args": args})
    return out
