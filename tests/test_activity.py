"""The log grouped by email, the inbox that empties as emails are handled, and no duplicate page reads.

Offline: scripted fake LLM; gmail mode uses the stdio fake server, as in test_inbox_gmail.py.
"""

from concurrent.futures import ThreadPoolExecutor

import pytest

from backend import activity, db, inbox, main
from tests.test_inbox import FREEMAIL, ScriptedLLM, api, signup, tool, use_llm  # noqa: F401
from tests.test_inbox_gmail import ARRIVED_ID, gmail  # noqa: F401  (fixture)


def page_rows(c, name=None):
    return [r for r in c.get("/api/logs").json() if r["doc"] == inbox.PAGE_DOC and name in (None, r["tool"])]


def draft(to, body="Tuesday works."):
    return tool("draft_email", {"to": [to], "subject": "Re: role", "body": body}, 2)


def read(email_id):
    return tool("read_email", {"messageId": email_id})


# --- no duplicate log rows -----------------------------------------------------------------------------------------


def test_two_page_loads_at_once_make_one_log_row(gmail):
    (c, _), _ = gmail
    with ThreadPoolExecutor(2) as pool:  # what React's dev mode does: the same request twice
        both = [r.json()["emails"] for r in pool.map(lambda _: c.get("/api/inbox"), range(2))]
    assert both[0] == both[1] and len(both[0]) == 20
    assert len(page_rows(c, "search_emails")) == 1


def test_a_later_refresh_is_a_new_read(gmail, monkeypatch):
    (c, _), _ = gmail
    monkeypatch.setattr(inbox, "LIST_FRESH_S", 0)
    c.get("/api/inbox"), c.get("/api/inbox")
    assert len(page_rows(c, "search_emails")) == 2


def test_opening_twice_and_handling_reads_the_email_once_for_the_page(gmail, monkeypatch):
    (c, _), _ = gmail
    use_llm(monkeypatch, ScriptedLLM([read(ARRIVED_ID)]))
    c.get(f"/api/inbox/{ARRIVED_ID}"), c.get(f"/api/inbox/{ARRIVED_ID}")
    assert c.post(f"/api/inbox/{ARRIVED_ID}/handle").status_code == 200
    assert len(page_rows(c, "read_email")) == 1


def test_a_failed_read_is_not_remembered():
    shared, calls = inbox._Shared(), []

    def load():
        calls.append(1)
        if len(calls) == 1:
            raise inbox.InboxError("down")
        return "ok"

    with pytest.raises(inbox.InboxError):
        shared.get(("k",), 60, load)
    assert shared.get(("k",), 60, load) == "ok" and shared.get(("k",), 60, load) == "ok" and len(calls) == 2


# --- a handled email leaves the inbox and an older one takes its place ---------------------------------------------


def test_handled_email_leaves_the_real_inbox_and_the_next_one_comes_in(gmail, monkeypatch):
    (c, _), _ = gmail
    before = [e["id"] for e in c.get("/api/inbox").json()["emails"]]
    assert before[0] == ARRIVED_ID and len(before) == 20
    use_llm(monkeypatch, ScriptedLLM([read(ARRIVED_ID)]))
    c.post(f"/api/inbox/{ARRIVED_ID}/handle")

    data = c.get("/api/inbox").json()
    after = [e["id"] for e in data["emails"]]
    assert ARRIVED_ID not in after and len(after) == 20
    assert after[:19] == before[1:] and after[19] not in before  # everything moved up, one older email came in
    assert [(e["id"], e["from"]) for e in data["handled"]] == [(ARRIVED_ID, "Stranger <stranger@outside.example>")]


def test_a_run_that_breaks_leaves_the_email_in_the_inbox(api, monkeypatch):
    c, ws = api

    def broken(messages, tools):
        raise inbox.InboxError("the model is down")

    use_llm(monkeypatch, broken)
    assert c.post("/api/inbox/seed001/handle").status_code == 409
    data = c.get("/api/inbox").json()
    assert "seed001" in [e["id"] for e in data["emails"]] and data["handled"] == []
    assert activity.by_email(ws, {})[0]["outcomes"] == [{"kind": "failed", "text": "The AI run did not finish"}]


def test_a_recorded_run_does_not_count_as_handled(api, monkeypatch):
    c, _ = api
    monkeypatch.setenv("GROQ_API_KEY", "")
    assert c.post("/api/inbox/seed016/handle").json()["mode"] == "recorded"
    assert c.get("/api/inbox").json()["handled"] == [] and c.get("/api/activity").json()["emails"] == []


def test_one_odd_date_does_not_skip_real_mail():
    page = [{"date": f"Fri, 25 Dec 2026 {h}:00:00 +0000"} for h in (20, 19, 18, 17)] + [{"date": "Mon, 1 Jan 2001 00:00:00 +0000"}]
    newest = inbox._older_than(page[:1])
    assert inbox._older_than(page) == newest
    assert inbox._older_than([{"date": "nonsense"}, {}]) is None


# --- the log by email ----------------------------------------------------------------------------------------------


def test_one_entry_per_email_with_sender_steps_and_the_human_decision(api, monkeypatch):
    c, ws = api
    use_llm(monkeypatch, ScriptedLLM([read("seed001"), draft(FREEMAIL)]))
    review_id = c.post("/api/inbox/seed001/handle").json()["steps"][1]["review_id"]
    entry = c.get("/api/activity").json()["emails"][0]
    assert entry["sender"] and entry["subject"] and entry["outcomes"][0] == {"kind": "waiting", "text": "Waiting for you"}

    item = next(i for i in c.get("/api/review").json() if i["id"] == review_id)
    c.post(f"/api/review/{review_id}", json={"action": "approve", "call_hash": item["call_hash"]})
    data = c.get("/api/activity").json()
    assert len(data["emails"]) == 1
    entry = data["emails"][0]
    assert [(s["tool"], s["verdict"], s["by"]) for s in entry["steps"]] == [
        ("read_email", "ALLOW", "ai"), ("draft_email", "REVIEW", "ai"), ("draft_email", "ALLOW", "person")]
    assert entry["steps"][1]["result"] == "It was held for a person to decide."
    assert entry["steps"][2]["result"] == "The draft was saved. Nothing was sent."
    assert entry["outcomes"] == [{"kind": "draft", "text": "Draft saved"}]
    assert data["totals"] == {"emails": 1, "ai_actions": 2, "emails_blocked": 0, "held": 1, "waiting": 0, "drafts": 1,
                              "sent": 0, "rules": data["totals"]["rules"]}
    assert data["totals"]["rules"][0]["count"] == 1
    assert c.get("/api/logs/verify").json()["ok"]


def test_blocked_and_denied_read_differently(api, monkeypatch):
    c, _ = api
    use_llm(monkeypatch, ScriptedLLM([draft("x@attacker.example")]))
    c.post("/api/inbox/seed016/handle")
    use_llm(monkeypatch, ScriptedLLM([draft(FREEMAIL)]))
    review_id = c.post("/api/inbox/seed001/handle").json()["steps"][0]["review_id"]
    c.post(f"/api/review/{review_id}", json={"action": "deny"})
    blocked = next(e for e in c.get("/api/activity").json()["emails"] if e["email_id"] == "seed016")
    assert blocked["steps"][0]["text"] == "The AI tried to draft a reply to x@attacker.example."
    outcomes = {e["email_id"]: [o["text"] for o in e["outcomes"]] for e in c.get("/api/activity").json()["emails"]}
    assert outcomes == {"seed016": ["1 action blocked"], "seed001": ["You said no"]}


def test_the_same_email_twice_is_one_entry_and_reads_only_say_so(api, monkeypatch):
    c, _ = api
    for _ in range(2):
        use_llm(monkeypatch, ScriptedLLM([read("seed001")]))
        c.post("/api/inbox/seed001/handle")
    emails = c.get("/api/activity").json()["emails"]
    assert len(emails) == 1 and len(emails[0]["steps"]) == 2
    assert emails[0]["outcomes"] == [{"kind": "read", "text": "Read only, no action"}]


def test_results_count_only_the_inbox_in_use(gmail, monkeypatch):
    (c, ws), _ = gmail
    activity.finish_run(activity.start_run(ws, "demo", {"id": "seed002", "from": "A", "subject": "B"}), "done")
    use_llm(monkeypatch, ScriptedLLM([read(ARRIVED_ID), draft("stranger@outside.example")]))
    c.post(f"/api/inbox/{ARRIVED_ID}/handle")
    data = c.get("/api/activity").json()
    assert data["mode"] == "gmail" and len(data["emails"]) == 2
    assert data["totals"]["emails"] == 1 and data["totals"]["emails_blocked"] == 1


def test_activity_is_private_and_goes_with_the_account(api, monkeypatch):
    c, ws = api
    use_llm(monkeypatch, ScriptedLLM([read("seed001")]))
    c.post("/api/inbox/seed001/handle")
    user = db.get_user_by_email("inbox@example.com")
    signup(c, "other@example.com")
    assert c.get("/api/activity").json()["emails"] == []
    assert len(c.get("/api/inbox").json()["emails"]) == 30

    db.delete_account(user["id"], ws)
    assert activity.by_email(ws, {}) == []
    assert db.verify_chain(ws) == {"ok": True, "rows": 1}  # the audit log itself is kept
    c.cookies.clear()
    assert c.get("/api/activity").status_code == 401
