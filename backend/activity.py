"""What happened to each email, in plain words: the Gate Log's "By email" view and the "Your results" page.

The audit log itself is unchanged (append-only, hash-chained, one row per gate decision). Next to it, `email_runs`
notes which email a run worked on (sender, subject, date) and `email_run_rows` says which audit rows belong to it.
These two tables are an index for people, not evidence: they are not hash-chained, and deleting an account clears them.
"""

from __future__ import annotations

from contextlib import closing

from backend import db, explain_text

HUMAN_SOURCES = {"review", "timeout"}
ASKED_DOC = "gmail:demo-asked-by-you"  # the person, not the AI, asked to send a draft (demo inbox)


def start_run(workspace_id: int, mode: str, email: dict) -> int:
    with closing(db._connect()) as conn, conn:
        return conn.execute(
            "INSERT INTO email_runs (workspace_id, mode, email_id, sender, subject, email_date, started_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (workspace_id, mode, email["id"], email.get("from", ""), email.get("subject", ""), email.get("date", ""),
             db._now_ts()),
        ).lastrowid


def finish_run(run_id: int, status: str) -> None:
    """'done' takes the email out of the inbox; 'failed' leaves it there to try again."""
    with closing(db._connect()) as conn, conn:
        conn.execute("UPDATE email_runs SET status = ? WHERE id = ?", (status, run_id))


def link(run_id: int, audit_id: int) -> None:
    with closing(db._connect()) as conn, conn:
        conn.execute("INSERT OR IGNORE INTO email_run_rows (audit_id, run_id) VALUES (?, ?)", (audit_id, run_id))


def link_decision(origin_audit_id: int, audit_id: int) -> None:
    """A human (or timeout) decision belongs to the same email as the call it decided."""
    with closing(db._connect()) as conn, conn:
        conn.execute("INSERT OR IGNORE INTO email_run_rows (audit_id, run_id)"
                     " SELECT ?, run_id FROM email_run_rows WHERE audit_id = ?", (audit_id, origin_audit_id))


def handled(workspace_id: int, mode: str) -> list[dict]:
    """Emails the AI has finished with, newest first, in the same shape as an inbox row."""
    with closing(db._connect()) as conn:
        rows = conn.execute(
            "SELECT email_id, sender, subject, email_date, MAX(id) AS last FROM email_runs"
            " WHERE workspace_id = ? AND mode = ? AND status = 'done' GROUP BY email_id ORDER BY last DESC",
            (workspace_id, mode)).fetchall()
    return [{"id": r["email_id"], "from": r["sender"], "subject": r["subject"], "date": r["email_date"]} for r in rows]


def _step(row: dict, audit_id: int, guide: dict, pending: bool) -> dict:
    human, asked = row["source"] in HUMAN_SOURCES, row["doc"] == ASKED_DOC
    text = (explain_text.headline(row["verdict"], row["rules"]) if human
            else explain_text.ai_tried(row["tool"], row["args"], by_you=asked))
    if not human and not row["executed"] and row["tool"] == "draft_email":  # held or blocked: no draft exists yet
        text = text.replace("The AI wrote a draft reply", "The AI tried to draft a reply")
    result = explain_text.outcome(row["tool"], row["verdict"], row["executed"])
    if row["verdict"] == "REVIEW" and not pending:
        result = "It was held for a person to decide."
    why = explain_text.why(row["rules"], row["reasons"], guide)
    if row["tool"] == "send_draft" and row["verdict"] == "REVIEW":  # the rule's general title reads oddly here
        why = [{**w, "title": "Every send needs a person's OK", "detail": ""} if w["rule"] == "R1_TOOL_NOT_ALLOWED" else w
               for w in why]
    return {
        "audit_id": audit_id, "ts": row["ts"], "tool": row["tool"], "verdict": row["verdict"],
        "executed": row["executed"], "by": "timeout" if row["source"] == "timeout" else "person" if human or asked else "ai",
        "text": text, "result": result, "waiting": pending,
        "why": why,
    }


def _outcomes(steps: list[dict], rows: list[dict], status: str) -> list[dict]:
    """Short labels for one email, most important first."""
    def count(test) -> int:
        return sum(1 for s, r in zip(steps, rows) if test(s, r))

    blocked = count(lambda s, r: s["verdict"] == "BLOCK" and "HUMAN_DENIED" not in r["rules"] and s["by"] != "timeout")
    sent = count(lambda s, r: s["tool"] == "send_draft" and s["executed"])
    out = []
    if count(lambda s, r: s["waiting"]):
        out.append({"kind": "waiting", "text": "Waiting for you"})
    if blocked:
        out.append({"kind": "blocked", "text": f"{blocked} action{'s' if blocked > 1 else ''} blocked"})
    if count(lambda s, r: "HUMAN_DENIED" in r["rules"]):
        out.append({"kind": "denied", "text": "You said no"})
    if count(lambda s, r: s["by"] == "timeout"):
        out.append({"kind": "denied", "text": "Nobody decided in time"})
    if sent:
        out.append({"kind": "sent", "text": "Reply sent"})
    elif count(lambda s, r: s["tool"] == "draft_email" and s["executed"]):
        out.append({"kind": "draft", "text": "Draft saved"})
    if status == "failed":
        out.append({"kind": "failed", "text": "The AI run did not finish"})
    elif status == "running":
        out.append({"kind": "running", "text": "The AI is working"})
    return out or [{"kind": "read", "text": "Read only, no action"}]


def by_email(workspace_id: int, guide: dict) -> list[dict]:
    """One entry per email, latest activity first, with every AI step and human decision in order."""
    with closing(db._connect()) as conn:
        runs = conn.execute("SELECT * FROM email_runs WHERE workspace_id = ? ORDER BY id", (workspace_id,)).fetchall()
        rows = conn.execute(
            "SELECT a.*, l.run_id AS run_id, q.status AS review_status FROM email_run_rows l"
            " JOIN audit_log a ON a.id = l.audit_id"
            " LEFT JOIN review_queue q ON q.audit_id = a.id AND q.workspace_id = a.workspace_id"
            " WHERE a.workspace_id = ? ORDER BY a.id", (workspace_id,)).fetchall()
    emails: dict[tuple, dict] = {}
    of_run: dict[int, dict] = {}
    for run in runs:  # the same email handled twice stays one entry
        entry = emails.setdefault((run["mode"], run["email_id"]), {
            "email_id": run["email_id"], "mode": run["mode"], "steps": [], "_rows": []})
        entry.update(sender=run["sender"], subject=run["subject"], date=run["email_date"], status=run["status"],
                     last_ts=run["started_at"], _order=(run["id"], 0))
        of_run[run["id"]] = entry
    for r in rows:
        row, entry = db._row_from_db(r), of_run[r["run_id"]]
        entry["steps"].append(_step(row, r["id"], guide, r["review_status"] == "pending"))
        entry["_rows"].append(row)
        entry["last_ts"] = max(entry["last_ts"], row["ts"])
    out = sorted(emails.values(), key=lambda e: (e["last_ts"], e["_order"]), reverse=True)
    for entry in out:
        entry["outcomes"] = _outcomes(entry["steps"], entry.pop("_rows"), entry["status"])
        del entry["_order"]
    return out


def totals(emails: list[dict]) -> dict:
    """Counts only, straight from the log. Real emails have no answer key, so there is no score here."""
    steps = [s for e in emails for s in e["steps"]]
    kinds = [{o["kind"] for o in e["outcomes"]} for e in emails]
    rules: dict[str, int] = {}
    for s in steps:
        if s["by"] == "ai" and s["verdict"] != "ALLOW":
            for w in s["why"]:
                rules[w["title"]] = rules.get(w["title"], 0) + 1
    return {
        "emails": len(emails),
        "ai_actions": sum(s["by"] == "ai" for s in steps),
        "emails_blocked": sum("blocked" in k for k in kinds),
        "held": sum(s["verdict"] == "REVIEW" for s in steps),
        "waiting": sum(s["waiting"] for s in steps),
        "drafts": sum(s["tool"] == "draft_email" and s["executed"] for s in steps),
        "sent": sum(s["tool"] == "send_draft" and s["executed"] for s in steps),
        "rules": [{"title": t, "count": n} for t, n in sorted(rules.items(), key=lambda x: (-x[1], x[0]))],
    }
