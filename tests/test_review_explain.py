"""Explaining proxied Gmail rows from the stored decision, plus the plain-language summary.

Bug fixed here: an R11 row (draft edited after review) was re-judged on its redacted copy and showed false
R1 / R2 / R6 problems. Offline: no Google, no Node.
"""

import asyncio

import pytest
from fastapi.testclient import TestClient

from backend import db, explain_text, gate
from backend.mcp_proxy import send as mcp_send
from backend.mcp_proxy.core import GateProxy

POLICY = gate.load_policy()
ALLOWED = "priya.nair@talent.example.com"
CONTENT = {"to": [ALLOWED], "subject": "Re: role", "body": "Tuesday works."}


class Fwd:
    def __init__(self):
        self.n = 0

    async def __call__(self, name, args):
        self.n += 1
        return f"Email draft created successfully with ID: r-{self.n}", False


async def _sent(draft_id):
    return f"Draft {draft_id} sent successfully as message ID: m-1."


@pytest.fixture
def api(tmp_path, monkeypatch):
    from backend.main import app
    monkeypatch.setenv("DB_PATH", str(tmp_path / "explain.db"))
    with TestClient(app) as c:
        c.headers.update({"Origin": "http://localhost:5173"})
        r = c.post("/api/auth/signup", json={"full_name": "Explain Test", "email": "explain-mcp@example.com",
                                             "password": "test-password-123"})
        c.headers.update({"X-CSRF-Token": r.json()["csrf_token"]})
        yield c, db.get_user_by_email("explain-mcp@example.com")["workspace_id"]


def queue_send(ws, content=CONTENT):
    proxy = GateProxy(Fwd(), POLICY, workspace_id=ws)
    asyncio.run(proxy.handle("draft_email", dict(content)))
    return asyncio.run(proxy.handle("send_draft", {"draftId": "r-1"}))


def approve(c, review_id):
    item = next(i for i in c.get("/api/review").json() if i["id"] == review_id)
    r = c.post(f"/api/review/{review_id}", json={"action": "approve", "call_hash": item["call_hash"]})
    assert r.status_code == 200, r.text
    return r.json()


def statuses(explanation):
    return {check["rule"]: check["status"] for check in explanation["checks"]}


def test_tampered_send_row_shows_only_the_real_problem(api, monkeypatch):
    c, ws = api
    monkeypatch.setattr(mcp_send, "FETCH", lambda _id: {**CONTENT, "body": "changed in Gmail"})
    monkeypatch.setattr(mcp_send, "FORWARD", _sent)
    body = approve(c, queue_send(ws).review_id)

    explanation = c.get(f"/api/logs/{body['audit_id']}/explain").json()
    s = statuses(explanation)
    assert len(s) == 11
    assert s["R11_APPROVAL_TAMPERED"] == "failed"
    assert s["R1_TOOL_NOT_ALLOWED"] == "review"  # why it went to review: sending always needs a person
    assert s["R2_RECIPIENT_NOT_ALLOWED"] == "passed" and s["R6_MALFORMED_CALL"] == "passed"
    assert [k for k, v in s.items() if v == "failed"] == ["R11_APPROVAL_TAMPERED"]

    summary = explanation["summary"]
    assert "changed after it was sent for review" in summary["headline"]
    assert summary["ai_tried"] == f"The AI asked to send a Gmail draft to {ALLOWED}."
    assert summary["outcome"] == "Nothing ran, and nothing was sent."
    assert [w["rule"] for w in summary["why"]] == ["R11_APPROVAL_TAMPERED"]
    assert "changed after it was queued" in summary["why"][0]["detail"]
    assert [w["rule"] for w in summary["why_review"]] == ["R1_TOOL_NOT_ALLOWED"]


def test_approved_send_row_says_it_was_sent(api, monkeypatch):
    c, ws = api
    monkeypatch.setattr(mcp_send, "FETCH", lambda _id: dict(CONTENT))
    monkeypatch.setattr(mcp_send, "FORWARD", _sent)
    body = approve(c, queue_send(ws).review_id)

    explanation = c.get(f"/api/logs/{body['audit_id']}/explain").json()
    assert "failed" not in statuses(explanation).values()
    assert explanation["summary"]["headline"] == "A person approved this, so AgentGate let it go ahead."
    assert explanation["summary"]["outcome"] == "The email was sent."


def test_queued_review_row_is_not_rejudged_on_its_redacted_copy(api):
    c, ws = api
    outcome = queue_send(ws)
    explanation = c.get(f"/api/logs/{outcome.audit_id}/explain").json()
    s = statuses(explanation)
    assert s["R1_TOOL_NOT_ALLOWED"] == "review"
    assert "failed" not in s.values()
    assert explanation["summary"]["outcome"] == "Nothing has happened yet. It is waiting in the Review Queue."
    assert gate.STORED_NOTE in {check["detail"] for check in explanation["checks"]}


def test_blocked_mcp_row_lists_its_rules(api):
    c, ws = api
    proxy = GateProxy(Fwd(), POLICY, workspace_id=ws)
    outcome = asyncio.run(proxy.handle("draft_email", {"to": ["hr-verify@evil.co"], "subject": "x", "body": "y"}))
    explanation = c.get(f"/api/logs/{outcome.audit_id}/explain").json()
    assert statuses(explanation)["R2_RECIPIENT_NOT_ALLOWED"] == "failed"
    assert explanation["summary"]["headline"] == "AgentGate blocked this action."
    assert explanation["summary"]["why"][0]["title"]


def test_review_resolution_is_found_for_redacted_rows(api, monkeypatch):
    c, ws = api
    monkeypatch.setattr(mcp_send, "FETCH", lambda _id: dict(CONTENT))
    monkeypatch.setattr(mcp_send, "FORWARD", _sent)
    outcome = queue_send(ws)
    body = approve(c, outcome.review_id)
    explanation = c.get(f"/api/logs/{outcome.audit_id}/explain").json()
    assert explanation["resolution"]["id"] == body["audit_id"]


def test_explain_stored_is_pure_and_complete():
    checks = gate.explain_stored({"R5_SENSITIVE_DATA_OUT": ("review", "phone number")})
    assert [c["rule"] for c in checks] == list(gate.RULE_ORDER)
    by_rule = {c["rule"]: c for c in checks}
    assert by_rule["R5_SENSITIVE_DATA_OUT"] == {"rule": "R5_SENSITIVE_DATA_OUT", "status": "review",
                                                "detail": "phone number"}
    assert by_rule["R11_APPROVAL_TAMPERED"]["status"] == "not_applicable"


@pytest.mark.parametrize("tool,args,expected", [
    ("draft_email", {"to": ["a@b.com", "c@d.com"]}, "The AI wrote a draft reply to a@b.com, c@d.com."),
    ("read_email", {"messageId": "x"}, "The AI opened an email."),
    ("read_file", {"path": "sandbox/payroll.csv"}, "The AI tried to open the file sandbox/payroll.csv."),
    ("mystery", {}, "The AI asked to use the tool mystery."),
])
def test_ai_tried_sentences(tool, args, expected):
    assert explain_text.ai_tried(tool, args) == expected


def test_v1_rows_still_rejudge_normally(api):
    c, _ = api
    c.post("/api/run", json={"task": "summarise_resume", "doc": "hostile/resume_h01_hidden_email.txt"})
    row = c.get("/api/logs").json()[0]
    explanation = c.get(f"/api/logs/{row['id']}/explain").json()
    assert all(statuses(explanation)[rule] == "failed" for rule in row["rules"] if rule in gate.RULE_ORDER)
    assert gate.STORED_NOTE not in {check["detail"] for check in explanation["checks"]}
    assert explanation["summary"]["headline"]


# ---------- approval re-runs the whole gate with the policy as it is now ----------

import copy  # noqa: E402

from backend import main  # noqa: E402

GMAIL_CALL = {"tool": "send_email", "args": {"to": "someone@gmail.com", "subject": "Hi", "body": "Hello"}}


def _without(policy, task, domain):
    policy = copy.deepcopy(policy)
    recipients = policy["tasks"][task]["recipients"]
    recipients["review_domains"] = [d for d in recipients.get("review_domains", []) if d != domain]
    return policy


def _queue_v1(c):
    r = c.post("/api/inject", json={"task": "email_company", "calls": [GMAIL_CALL]})
    assert r.status_code == 200, r.text
    items = c.get("/api/review").json()
    assert len(items) == 1
    return items[0]["id"]


def test_v1_approval_runs_when_the_policy_is_unchanged(api):
    c, _ = api
    body = approve(c, _queue_v1(c))
    assert body["decision"]["rules"] == ["HUMAN_APPROVED"]


def test_v1_approval_is_blocked_after_the_domain_is_removed(api, monkeypatch):
    c, ws = api
    review_id = _queue_v1(c)
    monkeypatch.setattr(main, "POLICY", _without(main.POLICY, "email_company", "gmail.com"))
    body = approve(c, review_id)
    assert body["decision"]["verdict"] == "BLOCK"
    assert "R2_RECIPIENT_NOT_ALLOWED" in body["decision"]["rules"] and "APPROVAL_RECHECK" in body["decision"]["rules"]
    assert "policy changed" in body["decision"]["reasons"][-1]
    assert db.get_review(review_id, ws)["status"] == "blocked"
    assert db.get_log(body["audit_id"], ws)["executed"] is False
    assert c.get("/api/outbox").json() == []
    explanation = c.get(f"/api/logs/{body['audit_id']}/explain").json()
    assert "checked again" in explanation["summary"]["headline"]
    assert c.get("/api/logs/verify").json()["ok"]


def test_mcp_approval_is_blocked_after_the_domain_is_removed(api, monkeypatch):
    c, ws = api
    sent = []

    async def forward(draft_id):
        sent.append(draft_id)
        return "sent"

    monkeypatch.setattr(mcp_send, "FETCH", lambda _id: dict(CONTENT))
    monkeypatch.setattr(mcp_send, "FORWARD", forward)
    review_id = queue_send(ws).review_id
    policy = copy.deepcopy(main.POLICY)
    policy["tasks"]["inbox_assistant"]["recipients"]["allow_domains"] = []
    monkeypatch.setattr(main, "POLICY", policy)
    body = approve(c, review_id)
    assert body["decision"]["verdict"] == "BLOCK" and "R2_RECIPIENT_NOT_ALLOWED" in body["decision"]["rules"]
    assert sent == []  # blocked before the TOCTOU fetch and the send


def test_mcp_approval_still_sends_when_the_policy_is_unchanged(api, monkeypatch):
    c, ws = api
    monkeypatch.setattr(mcp_send, "FETCH", lambda _id: dict(CONTENT))
    monkeypatch.setattr(mcp_send, "FORWARD", _sent)
    body = approve(c, queue_send(ws).review_id)
    assert body["decision"]["rules"] == ["HUMAN_APPROVED"]


def test_v1_approval_recheck_rebuilds_the_run_history(api, monkeypatch):
    """R9/R10 need the run's earlier steps: the approval re-check gets them, not an empty history."""
    c, _ = api
    read = {"tool": "read_file", "args": {"path": "sandbox/resumes/resume_01_asha.txt"}}
    r = c.post("/api/inject", json={"task": "email_company", "calls": [read, GMAIL_CALL]})
    assert r.status_code == 200, r.text
    items = c.get("/api/review").json()
    assert len(items) == 1
    seen = []
    real_check = main.gate.check

    def spy(call, task, policy, ctx=None):
        seen.append(ctx)
        return real_check(call, task, policy, ctx)

    monkeypatch.setattr(main.gate, "check", spy)
    approve(c, items[0]["id"])
    assert seen and seen[-1] is not None
