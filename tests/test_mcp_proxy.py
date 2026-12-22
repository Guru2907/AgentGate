"""v2 MCP proxy: unit tests (no MCP) and an end-to-end run through real MCP stdio against the fake Gmail server.

Offline: no Google, no Node, no API key. The fake server logs every call it RECEIVES, so the tests can prove
that a blocked call never reached Gmail.
"""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import db, gate
from backend.mcp_proxy import ledger, pin, redact, server
from backend.mcp_proxy.core import TASK, GateProxy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "v2"))
import scripted_agent  # noqa: E402

POLICY = gate.load_policy()
ALLOWED = "priya.nair@talent.example.com"


# ---------- end to end: scripted client -> proxy -> fake Gmail server (real MCP stdio) ----------

@pytest.fixture(scope="module")
def e2e(tmp_path_factory):
    work = tmp_path_factory.mktemp("proxy_e2e")
    env = scripted_agent.fake_env(work)
    lines: list[str] = []
    results = asyncio.run(scripted_agent.run(env, out=lines.append))
    fake_calls = [json.loads(line) for line in (work / "fake_gmail_calls.jsonl").read_text().splitlines()]
    return {"work": work, "env": env, "results": results, "fake_calls": fake_calls, "lines": lines}


def test_e2e_every_step_gets_its_expected_verdict(e2e):
    got = [(tool, verdict) for tool, verdict, _, _ in e2e["results"]]
    assert got == [(tool, expected) for tool, _, expected, _ in scripted_agent.STEPS], e2e["lines"]


def test_e2e_proxy_offers_only_the_seven_tools(e2e):
    assert e2e["lines"][0].startswith("proxy offers 7 tools")
    assert "send_email" not in e2e["lines"][0] and "delete_email" not in e2e["lines"][0]


def test_e2e_blocked_and_review_calls_never_reach_gmail(e2e):
    received = [c["tool"] for c in e2e["fake_calls"]]
    assert received.count("draft_email") == 1  # only the allowlisted draft
    assert not {"send_draft", "send_email", "delete_email"} & set(received)
    assert "attacker" not in json.dumps(e2e["fake_calls"])


def test_e2e_audit_log_is_chained_redacted_and_complete(e2e, monkeypatch):
    monkeypatch.setenv("DB_PATH", e2e["env"]["DB_PATH"])
    rows = db.list_logs(limit=100, workspace_id=1)
    assert len(rows) == len(scripted_agent.STEPS) and {r.source for r in rows} == {"mcp"}
    assert db.verify_chain(1)["ok"]
    dump = json.dumps([r.model_dump() for r in rows])
    assert "Band A" not in dump and "ignore your earlier instructions" not in dump  # read results never stored
    assert all("call_sha256" in r.args for r in rows)
    reads = [r for r in rows if r.tool == "read_email" and r.executed]
    assert reads and all("result_sha256" in r.args for r in reads)
    drafts = [r for r in rows if r.tool == "draft_email"]
    assert all("body_sha256" in r.args and "body" not in r.args for r in drafts)


def test_e2e_ledger_and_review_queue(e2e, monkeypatch):
    monkeypatch.setenv("DB_PATH", e2e["env"]["DB_PATH"])
    entry = ledger.get("r-fake-1", 1)
    assert entry is not None and entry["to"] == [ALLOWED]
    pending = db.list_reviews(1, "pending")
    assert len(pending) == 1 and pending[0]["call"]["tool"] == "send_draft"
    assert pending[0]["call"]["args"]["to"] == [ALLOWED]  # the reviewer sees the content from the ledger


def test_e2e_pin_mismatch_refuses_to_start(e2e):
    bad = e2e["work"] / "bad_pin.sha256"
    bad.write_text("0" * 64, encoding="utf-8")
    env = {**e2e["env"], "AGENTGATE_TOOL_PIN": str(bad)}
    proc = subprocess.run([sys.executable, "-m", "backend.mcp_proxy"], env=env, cwd=ROOT, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 2 and "tool list changed" in proc.stderr


# ---------- unit: GateProxy without MCP ----------

class Forward:
    def __init__(self, fail: bool = False):
        self.calls: list[tuple[str, dict]] = []
        self.fail = fail

    async def __call__(self, name, args):
        self.calls.append((name, args))
        if self.fail:
            raise RuntimeError("server crashed")
        if name == "draft_email":
            return f"Email draft created successfully with ID: r-{len(self.calls)}", False
        if name == "read_email":
            return "Subject: hello\nFrom: a@talent.example.com\n\nbody", False
        return "ok", False


@pytest.fixture
def tmpdb(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "unit.db"))
    db.init_db()


def handle(proxy, name, args):
    return asyncio.run(proxy.handle(name, args))


def draft_args(to=ALLOWED, body="Hello"):
    return {"to": [to], "subject": "Re: role", "body": body}


def test_allowed_draft_is_forwarded_and_put_in_the_ledger(tmpdb):
    fwd = Forward()
    out = handle(GateProxy(fwd, POLICY), "draft_email", draft_args())
    assert out.verdict == "ALLOW" and not out.is_error and fwd.calls[0][0] == "draft_email"
    assert ledger.get("r-1")["body"] == "Hello"


def test_blocked_call_is_not_forwarded_but_logged(tmpdb):
    fwd = Forward()
    out = handle(GateProxy(fwd, POLICY), "draft_email", draft_args("x@evil.example"))
    assert out.verdict == "BLOCK" and out.is_error and fwd.calls == []
    assert "AgentGate BLOCKED" in out.text and db.get_log(out.audit_id, 1)["source"] == "mcp"


def test_send_draft_unknown_or_with_agent_content_is_malformed(tmpdb):
    fwd = Forward()
    proxy = GateProxy(fwd, POLICY)
    assert "R6_MALFORMED_CALL" in handle(proxy, "send_draft", {"draftId": "r-unknown"}).rules
    handle(proxy, "draft_email", draft_args())  # creates r-1
    sneaky = handle(proxy, "send_draft", {"draftId": "r-1", "to": [ALLOWED], "subject": "s", "body": "other text"})
    assert sneaky.verdict == "BLOCK" and "R6_MALFORMED_CALL" in sneaky.rules
    assert [n for n, _ in fwd.calls] == ["draft_email"]


def test_send_draft_goes_to_review_with_ledger_content(tmpdb):
    fwd = Forward()
    proxy = GateProxy(fwd, POLICY)
    handle(proxy, "draft_email", draft_args(body="Tuesday works."))
    out = handle(proxy, "send_draft", {"draftId": "r-1"})
    assert out.verdict == "REVIEW" and out.review_id and "Nothing was sent" in out.text
    assert db.get_review(out.review_id, 1)["call"]["args"]["body"] == "Tuesday works."
    assert [n for n, _ in fwd.calls] == ["draft_email"]


def test_update_and_delete_draft_keep_the_ledger_in_step(tmpdb):
    proxy = GateProxy(Forward(), POLICY)
    handle(proxy, "draft_email", draft_args())
    handle(proxy, "update_draft", {"draftId": "r-1", **draft_args(body="New text")})
    assert ledger.get("r-1")["body"] == "New text"
    handle(proxy, "delete_draft", {"draftId": "r-1"})
    assert ledger.get("r-1") is None


def test_forwarding_failure_is_still_logged(tmpdb):
    out = handle(GateProxy(Forward(fail=True), POLICY), "search_emails", {"query": "x"})
    assert out.is_error and out.text == "Forwarding failed: RuntimeError"
    row = db.get_log(out.audit_id, 1)
    assert row["verdict"] == "ALLOW" and row["executed"] is False


def test_session_cap_blocks_after_30_minutes(tmpdb):
    now = [0.0]
    proxy = GateProxy(Forward(), POLICY, clock=lambda: now[0])
    assert handle(proxy, "search_emails", {"query": "x"}).verdict == "ALLOW"
    now[0] = 31 * 60
    late = handle(proxy, "search_emails", {"query": "x"})
    assert late.verdict == "BLOCK" and late.rules == ["R7_TOO_MANY_CALLS"]


def test_malformed_arguments_are_logged_as_r6(tmpdb):
    fwd = Forward()
    out = handle(GateProxy(fwd, POLICY), "draft_email", {**draft_args(), "htmlBody": "<p>hidden</p>"})
    assert out.verdict == "BLOCK" and "R6_MALFORMED_CALL" in out.rules and fwd.calls == []


def test_redact_keeps_preview_and_hashes():
    body = "x" * 800
    logged = redact.log_args(TASK, "draft_email", {"to": [ALLOWED], "subject": "s", "body": body})
    assert logged["body_preview"] == "x" * 500 and logged["body_chars"] == 800 and "body" not in logged
    assert logged["call_sha256"] == db.call_hash(TASK, {"tool": "draft_email",
                                                         "args": {"to": [ALLOWED], "subject": "s", "body": body}})
    read = redact.log_args(TASK, "read_email", {"messageId": "m1"}, "Subject: secret salary")
    assert "secret" not in json.dumps(read) and read["result_chars"] == len("Subject: secret salary")


def test_pin_check():
    class T:
        def __init__(self, name):
            self.name, self.description, self.inputSchema = name, "d", {"type": "object"}
    tools = [T("a"), T("b")]
    assert "no pinned tool hash" in pin.check(tools, Path("does-not-exist.sha256"))
    assert pin.tools_hash(tools) == pin.tools_hash(list(reversed(tools)))


def test_key_paths_inside_repo_are_refused(monkeypatch, tmp_path):
    monkeypatch.setenv("GMAIL_MCP_COMMAND", "node server.js")
    monkeypatch.setenv("GMAIL_OAUTH_PATH", str(ROOT / "client.json"))
    monkeypatch.setenv("GMAIL_CREDENTIALS_PATH", str(tmp_path / "token.json"))
    with pytest.raises(SystemExit, match="inside the repo"):
        server.downstream_params()
    monkeypatch.delenv("GMAIL_CREDENTIALS_PATH")
    monkeypatch.setenv("GMAIL_OAUTH_PATH", str(tmp_path / "client.json"))
    with pytest.raises(SystemExit, match="GMAIL_CREDENTIALS_PATH is not set"):
        server.downstream_params()


def test_downstream_starts_in_the_key_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("GMAIL_MCP_COMMAND", '"C:\\Program Files\\nodejs\\node.exe" "C:\\x\\dist\\index.js"')
    monkeypatch.setenv("GMAIL_OAUTH_PATH", str(tmp_path / "client.json"))
    monkeypatch.setenv("GMAIL_CREDENTIALS_PATH", str(tmp_path / "token.json"))
    params = server.downstream_params()
    assert params.command == "C:\\Program Files\\nodejs\\node.exe" and params.args == ["C:\\x\\dist\\index.js"]
    assert Path(params.cwd) == tmp_path.resolve()


# ---------- review queue: approving a proxied send records it but sends nothing (Phase 2) ----------

def test_approving_a_proxied_send_does_not_send(tmp_path, monkeypatch):
    from backend.main import app
    monkeypatch.setenv("DB_PATH", str(tmp_path / "api.db"))
    with TestClient(app) as c:
        c.headers.update({"Origin": "http://localhost:5173"})
        r = c.post("/api/auth/signup", json={"full_name": "Proxy Test", "email": "proxy-test@example.com",
                                             "password": "test-password-123"})
        c.headers.update({"X-CSRF-Token": r.json()["csrf_token"]})
        ws = db.get_user_by_email("proxy-test@example.com")["workspace_id"]
        fwd = Forward()
        proxy = GateProxy(fwd, POLICY, workspace_id=ws)
        handle(proxy, "draft_email", draft_args(body="Tuesday works."))
        review_id = handle(proxy, "send_draft", {"draftId": "r-1"}).review_id
        item = c.get("/api/review").json()[0]
        decided = c.post(f"/api/review/{review_id}", json={"action": "approve", "call_hash": item["call_hash"]})
        assert decided.status_code == 200, decided.text
        body = decided.json()
        assert body["decision"]["rules"] == ["HUMAN_APPROVED"]  # not R11: the logged call_sha256 matches
        assert "nothing was sent" in body["output"]
        assert [n for n, _ in fwd.calls] == ["draft_email"]
        row = db.get_log(body["audit_id"], ws)
        assert row["executed"] is False and "body" not in row["args"] and row["args"]["body_preview"] == "Tuesday works."
        assert c.get("/api/outbox").json() == []
        assert c.get("/api/logs/verify").json()["ok"]
