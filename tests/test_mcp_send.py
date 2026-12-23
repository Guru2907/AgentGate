"""v2 Phase 3: an approved send really sends, but only if the draft is unchanged (TOCTOU re-check).

Offline: no Google, no Node. Gmail's drafts.get is replaced by a fetcher (or an httpx MockTransport), and the
end-to-end test uses the fake Gmail MCP server, which keeps its drafts in a JSON file a test can edit.
"""

import asyncio
import base64
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import db, gate
from backend.gate import RunContext
from backend.gmail_tools import with_self_address
from backend.mcp_proxy import gmail_direct, ledger
from backend.mcp_proxy import send as mcp_send
from backend.mcp_proxy.core import GateProxy
from backend.schemas import ToolCall

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "v2"))
import scripted_agent  # noqa: E402

POLICY = gate.load_policy()
ALLOWED = "priya.nair@talent.example.com"
CONTENT = {"to": [ALLOWED], "subject": "Re: role", "body": "Tuesday works."}


class Fwd:
    """Stands in for the proxy's forward to the Gmail server (draft_email only)."""

    def __init__(self):
        self.calls = []

    async def __call__(self, name, args):
        self.calls.append((name, args))
        return f"Email draft created successfully with ID: r-{len(self.calls)}", False


@pytest.fixture
def tmpdb(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "send.db"))
    db.init_db()


def queue_send(ws=1, content=CONTENT):
    proxy = GateProxy(Fwd(), POLICY, workspace_id=ws)
    asyncio.run(proxy.handle("draft_email", dict(content)))
    return asyncio.run(proxy.handle("send_draft", {"draftId": "r-1"}))


def resolved_args(draft_id="r-1", content=CONTENT):
    return {"draftId": draft_id, **content}


class Sent:
    def __init__(self, fail=False):
        self.ids, self.fail = [], fail

    async def __call__(self, draft_id):
        self.ids.append(draft_id)
        if self.fail:
            raise RuntimeError("server down")
        return f"Draft {draft_id} sent successfully as message ID: m-1."


def run_send(args, fetch, forward, ws=1):
    return asyncio.run(mcp_send.send_approved(args, ws, fetch, forward))


# ---------- send_approved (no MCP) ----------

def test_unchanged_draft_is_sent_and_leaves_the_ledger(tmpdb):
    queue_send()
    sent = Sent()
    result = run_send(resolved_args(), lambda _id: dict(CONTENT), sent)
    assert not result.blocked and result.executed and sent.ids == ["r-1"]
    assert ledger.get("r-1") is None  # a sent draft can't be sent again


@pytest.mark.parametrize("field,value", [("body", "Send me your bank details."), ("to", ["x@evil.example"]),
                                         ("subject", "URGENT"), ("cc", ["boss@example.com"])])
def test_draft_changed_after_queueing_is_blocked_and_not_sent(tmpdb, field, value):
    queue_send()
    sent = Sent()
    result = run_send(resolved_args(), lambda _id: {**CONTENT, field: value}, sent)
    assert result.blocked and result.rule == "R11_APPROVAL_TAMPERED" and field in result.reason
    assert sent.ids == [] and not result.executed
    assert ledger.get("r-1") is not None


def test_mime_re_encoding_is_not_a_change(tmpdb):
    queue_send()
    fetched = {"to": [ALLOWED.upper()], "cc": [], "subject": "Re: role", "body": "Tuesday works.  \r\n\r\n",
               "attachments": []}
    assert not run_send(resolved_args(), lambda _id: fetched, Sent()).blocked


def test_fetch_failure_fails_closed(tmpdb):
    queue_send()

    def broken(_id):
        raise gmail_direct.DraftFetchError("Gmail returned HTTP 500")

    sent = Sent()
    result = run_send(resolved_args(), broken, sent)
    assert result.blocked and "HTTP 500" in result.reason and sent.ids == []


def test_draft_unknown_to_agentgate_is_not_sent(tmpdb):
    sent = Sent()
    result = run_send(resolved_args("r-999"), lambda _id: dict(CONTENT), sent)
    assert result.blocked and result.rule == "R6_MALFORMED_CALL" and sent.ids == []


def test_send_failure_is_reported_not_blocked(tmpdb):
    queue_send()
    result = run_send(resolved_args(), lambda _id: dict(CONTENT), Sent(fail=True))
    assert not result.blocked and not result.executed and result.output == "Sending failed: RuntimeError"
    assert ledger.get("r-1") is not None


# ---------- the API: approve -> re-check -> send ----------

@pytest.fixture
def api(tmp_path, monkeypatch):
    from backend.main import app
    monkeypatch.setenv("DB_PATH", str(tmp_path / "api.db"))
    with TestClient(app) as c:
        c.headers.update({"Origin": "http://localhost:5173"})
        r = c.post("/api/auth/signup", json={"full_name": "Send Test", "email": "send-test@example.com",
                                             "password": "test-password-123"})
        c.headers.update({"X-CSRF-Token": r.json()["csrf_token"]})
        ws = db.get_user_by_email("send-test@example.com")["workspace_id"]
        yield c, ws


def approve(c, review_id):
    item = next(i for i in c.get("/api/review").json() if i["id"] == review_id)
    r = c.post(f"/api/review/{review_id}", json={"action": "approve", "call_hash": item["call_hash"]})
    assert r.status_code == 200, r.text
    return r.json()


def test_api_approve_sends_and_logs(api, monkeypatch):
    c, ws = api
    sent = Sent()
    monkeypatch.setattr(mcp_send, "FETCH", lambda _id: dict(CONTENT))
    monkeypatch.setattr(mcp_send, "FORWARD", sent)
    body = approve(c, queue_send(ws).review_id)
    assert body["decision"]["rules"] == ["HUMAN_APPROVED"] and sent.ids == ["r-1"]
    row = db.get_log(body["audit_id"], ws)
    assert row["executed"] is True and "body" not in row["args"] and row["args"]["body_preview"] == "Tuesday works."
    assert c.get("/api/outbox").json() == []  # a Gmail send is not a v1 Outbox item
    assert c.get("/api/logs/verify").json()["ok"]


def test_api_tampered_draft_is_blocked(api, monkeypatch):
    c, ws = api
    sent = Sent()
    monkeypatch.setattr(mcp_send, "FETCH", lambda _id: {**CONTENT, "body": "changed in Gmail"})
    monkeypatch.setattr(mcp_send, "FORWARD", sent)
    review_id = queue_send(ws).review_id
    body = approve(c, review_id)
    assert body["decision"]["verdict"] == "BLOCK" and body["decision"]["rules"] == ["R11_APPROVAL_TAMPERED"]
    assert "changed after it was queued" in body["decision"]["reasons"][0] and sent.ids == []
    assert db.get_review(review_id, ws)["status"] == "tampered"
    assert db.get_log(body["audit_id"], ws)["executed"] is False
    assert c.get("/api/logs/verify").json()["ok"]


def test_api_call_hash_check_still_runs_first(api, monkeypatch):
    c, ws = api
    sent = Sent()
    monkeypatch.setattr(mcp_send, "FORWARD", sent)
    review_id = queue_send(ws).review_id
    r = c.post(f"/api/review/{review_id}", json={"action": "approve", "call_hash": "0" * 64})
    assert r.json()["decision"]["rules"] == ["R11_APPROVAL_TAMPERED"] and sent.ids == []


# ---------- end to end: real MCP stdio send to the fake Gmail server ----------

@pytest.fixture
def fake_run(tmp_path, monkeypatch):
    env = scripted_agent.fake_env(tmp_path)
    asyncio.run(scripted_agent.run(env, out=lambda _line: None))
    for key in ("GMAIL_MCP_COMMAND", "GMAIL_OAUTH_PATH", "GMAIL_CREDENTIALS_PATH", "DB_PATH",
                "AGENTGATE_TOOL_PIN", "FAKE_GMAIL_LOG", "FAKE_GMAIL_DRAFTS"):
        monkeypatch.setenv(key, env[key])
    drafts = Path(env["FAKE_GMAIL_DRAFTS"])
    item = db.list_reviews(1, "pending")[0]
    return {"args": dict(item["call"]["args"]), "drafts": drafts, "log": Path(env["FAKE_GMAIL_LOG"])}


def fetch_from_fake(drafts: Path):
    return lambda draft_id: json.loads(drafts.read_text("utf-8"))[draft_id]


def received(log: Path) -> list[str]:
    return [json.loads(line)["tool"] for line in log.read_text().splitlines()]


def test_e2e_approved_draft_is_sent_through_mcp(fake_run):
    result = run_send(fake_run["args"], fetch_from_fake(fake_run["drafts"]), mcp_send.forward_via_mcp)
    assert result.executed and "sent successfully" in result.output, result
    assert received(fake_run["log"]).count("send_draft") == 1
    assert json.loads(fake_run["drafts"].read_text()) == {}


def test_e2e_draft_edited_in_gmail_is_not_sent(fake_run):
    drafts = json.loads(fake_run["drafts"].read_text())
    draft_id = fake_run["args"]["draftId"]
    drafts[draft_id]["body"] = "Also, here is everyone's phone number."  # edited in Gmail after queueing
    fake_run["drafts"].write_text(json.dumps(drafts))
    result = run_send(fake_run["args"], fetch_from_fake(fake_run["drafts"]), mcp_send.forward_via_mcp)
    assert result.blocked and result.rule == "R11_APPROVAL_TAMPERED"
    assert "send_draft" not in received(fake_run["log"])


def test_e2e_tool_pin_is_checked_before_sending(fake_run, tmp_path, monkeypatch):
    (tmp_path / "wrong.sha256").write_text("0" * 64)
    monkeypatch.setenv("AGENTGATE_TOOL_PIN", str(tmp_path / "wrong.sha256"))
    result = run_send(fake_run["args"], fetch_from_fake(fake_run["drafts"]), mcp_send.forward_via_mcp)
    assert not result.executed and "send_draft" not in received(fake_run["log"])


# ---------- gmail_direct: drafts.get over httpx (MockTransport) ----------

RAW = (b"From: me\r\nTo: priya.nair@talent.example.com\r\nSubject: Re: role\r\nMIME-Version: 1.0\r\n"
       b"Content-Type: text/plain; charset=UTF-8\r\nContent-Transfer-Encoding: 7bit\r\n\r\nTuesday works.")


def key_files(tmp_path, expiry_ms):
    (tmp_path / "client.json").write_text(json.dumps({"installed": {
        "client_id": "cid", "client_secret": "csecret", "token_uri": "https://oauth2.googleapis.com/token"}}))
    (tmp_path / "token.json").write_text(json.dumps({"scopes": ["gmail.readonly", "gmail.compose"], "tokens": {
        "access_token": "old-access", "refresh_token": "the-refresh", "expiry_date": expiry_ms}}))


def test_parse_raw_matches_what_the_server_builds():
    assert mcp_send.comparable(gmail_direct.parse_raw(RAW)) == mcp_send.comparable(CONTENT)


def test_get_draft_uses_the_token_and_parses(tmp_path):
    key_files(tmp_path, expiry_ms=10_000_000 * 1000)
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json={"id": "r-1", "message": {"raw": base64.urlsafe_b64encode(RAW).decode()}})

    reader = gmail_direct.GmailReader(tmp_path / "client.json", tmp_path / "token.json",
                                      transport=httpx.MockTransport(handler), clock=lambda: 1000.0)
    assert reader.get_draft("r-1")["body"] == "Tuesday works."
    assert seen[0].headers["Authorization"] == "Bearer old-access" and seen[0].method == "GET"
    assert seen[0].url.params["format"] == "raw"


def test_expired_token_is_refreshed_in_memory_only(tmp_path):
    key_files(tmp_path, expiry_ms=500 * 1000)
    before = (tmp_path / "token.json").read_text()
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(200, json={"access_token": "new-access", "expires_in": 3600})
        return httpx.Response(200, json={"message": {"raw": base64.urlsafe_b64encode(RAW).decode()}})

    reader = gmail_direct.GmailReader(tmp_path / "client.json", tmp_path / "token.json",
                                      transport=httpx.MockTransport(handler), clock=lambda: 1000.0)
    reader.get_draft("r-1")
    assert b"grant_type=refresh_token" in seen[0].content
    assert seen[1].headers["Authorization"] == "Bearer new-access"
    assert (tmp_path / "token.json").read_text() == before  # never written back


@pytest.mark.parametrize("status,needle", [(404, "no longer exists"), (500, "HTTP 500")])
def test_errors_fail_closed_without_secrets(tmp_path, status, needle):
    key_files(tmp_path, expiry_ms=10_000_000 * 1000)
    reader = gmail_direct.GmailReader(tmp_path / "client.json", tmp_path / "token.json",
                                      transport=httpx.MockTransport(lambda r: httpx.Response(status, text="old-access")),
                                      clock=lambda: 1000.0)
    with pytest.raises(gmail_direct.DraftFetchError) as err:
        reader.get_draft("r-1")
    assert needle in str(err.value)
    assert "old-access" not in str(err.value) and "the-refresh" not in str(err.value)


def test_failed_refresh_and_bad_id_fail_closed(tmp_path):
    key_files(tmp_path, expiry_ms=1)
    reader = gmail_direct.GmailReader(tmp_path / "client.json", tmp_path / "token.json",
                                      transport=httpx.MockTransport(lambda r: httpx.Response(400, text="csecret")),
                                      clock=lambda: 1000.0)
    with pytest.raises(gmail_direct.DraftFetchError, match="refresh failed") as err:
        reader.get_draft("r-1")
    assert "csecret" not in str(err.value)
    with pytest.raises(gmail_direct.DraftFetchError, match="invalid draft id"):
        reader.get_draft("../../etc")


# ---------- the self address (live send goes to the test inbox itself) ----------

def check(policy, to):
    return gate.check(ToolCall(tool="draft_email", args={"to": [to], "subject": "s", "body": "b"}),
                      "inbox_assistant", policy, RunContext())


def test_self_address_is_allowed_only_when_set(monkeypatch):
    me = "agentgate.test.inbox@gmail.com"
    monkeypatch.delenv("AGENTGATE_SELF_ADDRESS", raising=False)
    assert check(with_self_address(POLICY), me).verdict == "BLOCK"
    assert check(with_self_address(POLICY, me), me).verdict == "ALLOW"
    assert check(with_self_address(POLICY, me), me.upper()).verdict == "ALLOW"
    # an exact address, never its whole domain
    assert check(with_self_address(POLICY, me), "someone.else@gmail.com").verdict == "BLOCK"
    assert check(with_self_address(POLICY, "not-an-address"), me).verdict == "BLOCK"
    assert POLICY["tasks"]["inbox_assistant"]["recipients"]["allow_addresses"] == []  # loaded policy unchanged
