"""Audit log timestamps: full date + UTC offset since v1.1; older clock-only rows still verify and never mix days."""

import re
import sqlite3
from datetime import date, timedelta

import pytest

from backend import db
from backend.schemas import Decision, ToolCall

ISO_WITH_OFFSET = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")
CALL = ToolCall(tool="summarise", args={"document_id": "clean/resume_01_asha.txt"})
ALLOW = Decision(verdict="ALLOW", rules=[], reasons=[])


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    path = tmp_path / "dates.db"
    monkeypatch.setenv("DB_PATH", str(path))
    db.init_db()
    return path


def _append_legacy_row(path, ts: str, doc: str = "clean/resume_01_asha.txt") -> None:
    """Write a row the way builds before v1.1 did (clock time only), correctly chained."""
    row = {"ts": ts, "task": "summarise_resume", "doc": doc, "tool": "summarise", "args": CALL.args,
           "verdict": "ALLOW", "rules": [], "reasons": [], "executed": True, "source": "run"}
    with sqlite3.connect(path) as conn:
        last = conn.execute("SELECT hash FROM audit_log WHERE workspace_id = 1 ORDER BY id DESC LIMIT 1").fetchone()
        prev = last[0] if last else db.GENESIS
        conn.execute(
            "INSERT INTO audit_log (workspace_id, ts, task, doc, tool, args_json, verdict, rules_json, reasons_json,"
            " executed, source, prev_hash, hash) VALUES (1, ?, ?, ?, ?, ?, 'ALLOW', '[]', '[]', 1, 'run', ?, ?)",
            (ts, row["task"], doc, "summarise", db._canonical(CALL.args), prev, db._row_hash(prev, row)),
        )


def test_new_rows_have_a_date_and_offset(fresh_db):
    audit_id = db.save("summarise_resume", "clean/resume_01_asha.txt", CALL, ALLOW, True)
    assert ISO_WITH_OFFSET.match(db.get_log(audit_id)["ts"])


def test_chain_verifies_across_legacy_and_dated_rows(fresh_db):
    _append_legacy_row(fresh_db, "09:15:00")
    db.save("summarise_resume", "clean/resume_01_asha.txt", CALL, ALLOW, True)
    assert db.verify_chain() == {"ok": True, "rows": 2}


def test_related_rows_need_the_same_day_not_just_the_same_clock_time(fresh_db):
    doc = "clean/resume_01_asha.txt"
    first = db.save("summarise_resume", doc, CALL, ALLOW, True)
    with sqlite3.connect(fresh_db) as conn:  # pretend the first row was logged exactly one day earlier
        ts = conn.execute("SELECT ts FROM audit_log WHERE id = ?", (first,)).fetchone()[0]
        day, rest = ts.split("T")
        year, month, d = map(int, day.split("-"))
        earlier = (date(year, month, d) - timedelta(days=1)).isoformat()
        conn.execute("UPDATE audit_log SET ts = ? WHERE id = ?", (f"{earlier}T{rest}", first))
    second = db.save("summarise_resume", doc, CALL, ALLOW, True)
    _, related = db.get_related_logs(second)
    assert first not in [r.id for r in related]

    third = db.save("summarise_resume", doc, CALL, ALLOW, True)
    _, related = db.get_related_logs(third)
    assert second in [r.id for r in related]  # same day, seconds apart: same run
