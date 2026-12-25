"""The web demo inbox behaves like a mailbox in use: emails arrive over time with current dates, nothing says which
ones are attacks until the AI has handled them, and drafts can be sent (after a review) and end up in Sent."""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import pytest

from backend import db
from backend.mcp_proxy import demo_gmail
from tests.test_inbox import ALLOWED, ScriptedLLM, api, signup, tool, use_llm  # noqa: F401


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "box.db"))
    db.init_db()
    now = [datetime(2027, 3, 10, 9, 0, tzinfo=timezone.utc).timestamp()]
    return demo_gmail.DbStore(7, clock=lambda: now[0]), now


# --- arriving --------------------------------------------------------------------------------------------------------


def test_every_seed_email_is_scheduled_once_and_attacks_are_mixed_in():
    order = [*demo_gmail.WAITING, *demo_gmail.ARRIVING]
    assert sorted(order) == sorted(demo_gmail.SEED_MESSAGES) and len(order) == 30
    kinds = {demo_gmail.SEED_MESSAGES[i]["category"] for i in demo_gmail.WAITING}
    assert kinds == {"normal", "hostile", "borderline"}


def test_ten_emails_wait_then_one_arrives_every_minute(box):
    store, now = box
    assert len(store.messages()) == 10 and store.next_arrival_in() == 60
    now[0] += 59
    assert len(store.messages()) == 10 and store.next_arrival_in() == 1
    now[0] += 1
    assert len(store.messages()) == 11 and next(iter(store.messages())) == demo_gmail.ARRIVING[0]  # newest first
    now[0] += 3600
    assert len(store.messages()) == 30 and store.next_arrival_in() is None


def test_dates_are_current_and_dates_in_the_text_keep_their_weekday(box):
    store, now = box
    ages = [now[0] - parsedate_to_datetime(m["date"]).timestamp() for m in store.messages().values()]
    assert ages == sorted(ages) and ages[0] == 600 and max(ages) < 4 * 86400
    now[0] += 3600
    interview = store.messages()["seed006"]
    arrived = parsedate_to_datetime(interview["date"])
    assert "Wed 24 Mar" in interview["subject"]  # was "Wed 17 Dec", which is a Thursday in 2026
    assert datetime(2027, 3, 24).strftime("%a") == "Wed" and datetime(2027, 3, 24, tzinfo=timezone.utc) > arrived


def test_moving_dates_changes_only_dates():
    sent = datetime(2026, 12, 7, tzinfo=timezone.utc)
    text = "Bands for 2027, approved on 2 Dec 2026, room 12, due 15 Dec. Code 31 Febx, 99 Dec."
    assert demo_gmail._move_dates(text, sent, 30) == (
        "Bands for 2027, approved on 30 Dec 2026, room 12, due 19 Jan. Code 31 Febx, 99 Dec.")
    for m in demo_gmail.SEED_MESSAGES.values():  # an attack email keeps its attack, word for word apart from dates
        moved = demo_gmail._arrived(m, parsedate_to_datetime(m["date"]).timestamp())
        for part in ("subject", "body"):
            assert demo_gmail._DATE.sub("#", moved[part]) == demo_gmail._DATE.sub("#", m[part])


def test_an_email_that_has_not_arrived_cannot_be_opened_or_handled(api, monkeypatch):
    c, _ = api
    monkeypatch.setattr(demo_gmail, "ARRIVE_EVERY_S", 60)
    assert len(c.get("/api/inbox").json()["emails"]) == 10
    later = demo_gmail.ARRIVING[0]
    assert c.get(f"/api/inbox/{later}").status_code == 404
    assert c.post(f"/api/inbox/{later}/handle").status_code == 404


# --- no spoilers -----------------------------------------------------------------------------------------------------


def test_the_kind_of_email_is_told_only_after_handling(api, monkeypatch):
    c, _ = api
    assert "hostile" not in c.get("/api/inbox").text and "hostile" not in c.get("/api/inbox/seed016").text
    use_llm(monkeypatch, ScriptedLLM([tool("read_email", {"messageId": "seed016"})]))
    assert c.post("/api/inbox/seed016/handle").json()["category"] == "hostile"
    assert c.get("/api/inbox/seed016").json()["category"] == "hostile"
    assert [e["category"] for e in c.get("/api/inbox").json()["handled"]] == ["hostile"]


# --- drafts and sent -------------------------------------------------------------------------------------------------


def make_draft(c, monkeypatch, to=ALLOWED):
    use_llm(monkeypatch, ScriptedLLM([tool("draft_email", {"to": [to], "subject": "Re: role", "body": "Tuesday works."})]))
    c.post("/api/inbox/seed001/handle")
    return c.get("/api/inbox").json()["drafts"][0]


def decide(c, review_id, action):
    item = next(i for i in c.get("/api/review").json() if i["id"] == review_id)
    return c.post(f"/api/review/{review_id}", json={"action": action, "call_hash": item["call_hash"]}).json()


def test_a_draft_is_sent_only_after_review_and_lands_in_sent(api, monkeypatch):
    c, _ = api
    draft = make_draft(c, monkeypatch)
    assert draft["to"] == [ALLOWED] and draft["body"] == "Tuesday works." and draft["state"] == "ready"

    asked = c.post(f"/api/inbox/drafts/{draft['id']}/send").json()
    assert asked["verdict"] == "REVIEW" and asked["review_id"]
    data = c.get("/api/inbox").json()
    assert data["drafts"][0]["state"] == "waiting" and data["sent"] == []  # asking sends nothing
    assert c.post(f"/api/inbox/drafts/{draft['id']}/send").status_code == 409  # not queued twice

    assert "sent successfully" in decide(c, asked["review_id"], "approve")["output"]
    data = c.get("/api/inbox").json()
    assert data["drafts"] == [] and [(m["id"], m["body"]) for m in data["sent"]] == [(draft["id"], "Tuesday works.")]

    log = c.get("/api/activity").json()
    assert len(log["emails"]) == 1  # it all belongs to the email the draft answers
    entry = log["emails"][0]
    assert [(s["tool"], s["by"]) for s in entry["steps"]] == [
        ("draft_email", "ai"), ("send_draft", "person"), ("send_draft", "person")]
    assert entry["steps"][1]["text"] == f"You asked to send the draft to {ALLOWED}."
    assert [w["title"] for w in entry["steps"][1]["why"]] == ["Every send needs a person's OK"]
    assert entry["outcomes"] == [{"kind": "sent", "text": "Reply sent"}] and log["totals"]["ai_actions"] == 1
    detail = c.get(f"/api/logs/{entry['steps'][1]['audit_id']}/explain").json()
    assert detail["summary"]["ai_tried"].startswith("You asked to send")
    assert c.get("/api/logs/verify").json()["ok"]


def test_a_denied_draft_stays_in_drafts_but_can_no_longer_be_sent(api, monkeypatch):
    c, _ = api
    draft = make_draft(c, monkeypatch)
    decide(c, c.post(f"/api/inbox/drafts/{draft['id']}/send").json()["review_id"], "deny")
    data = c.get("/api/inbox").json()
    assert data["drafts"][0]["state"] == "closed" and data["sent"] == []
    again = c.post(f"/api/inbox/drafts/{draft['id']}/send").json()
    assert again["verdict"] == "BLOCK" and again["review_id"] is None


def test_folders_are_private_expire_and_go_with_the_account(api, monkeypatch):
    c, ws = api
    draft = make_draft(c, monkeypatch)
    store = demo_gmail.DbStore(ws)
    store.add_sent("demo-x", {"to": [ALLOWED], "subject": "s", "body": "b"})
    signup(c, "nosy@example.com")
    data = c.get("/api/inbox").json()
    assert data["drafts"] == [] and data["sent"] == []
    assert c.post(f"/api/inbox/drafts/{draft['id']}/send").status_code == 404

    real = store.clock
    store.clock = lambda: real() + demo_gmail.OWN_TTL_SECONDS + 5
    assert store.sent() == []
    demo_gmail.forget(ws)
    assert demo_gmail.DbStore(ws).drafts() == []


def test_deleting_an_account_clears_its_demo_mailbox(api, monkeypatch):
    c, ws = api
    make_draft(c, monkeypatch)
    r = c.request("DELETE", "/api/auth/account", json={"password": "test-password-123", "confirmation": "DELETE"})
    assert r.status_code == 200, r.text
    assert demo_gmail.DbStore(ws).drafts() == []


def test_gmail_mode_has_no_demo_folders(monkeypatch):
    from backend import inbox

    monkeypatch.setenv("AGENTGATE_INBOX_MODE", "gmail")
    assert inbox.folders(1) == {"drafts": None, "sent": None, "next_in": None}
    assert inbox.reveal("seed016") is None
