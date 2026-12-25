"""GateProxy: the v2 gate pipeline for one MCP session, with no MCP transport inside (unit-testable).

Every tool call the agent proposes: (session cap) -> resolve send_draft from the ledger -> gate.check ->
forward to the Gmail MCP server ONLY on ALLOW -> db.save ALWAYS (in `finally`) -> review queue on REVIEW ->
RunContext.record. Same order as main._process_one in v1: check, forward, log.
Phase 2 never sends: send_draft is always REVIEW (R1 review_tools) and approving it does not send yet.
"""

import re
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from pydantic import ValidationError

from backend import db, gate
from backend.mcp_proxy import ledger, redact
from backend.schemas import Decision, ToolCall

TASK = "inbox_assistant"
DOC = "gmail:test-inbox"  # the audit log's "document": the source the agent works on
SESSION_MINUTES = 30  # decision Q7: one MCP session = one run, capped
_DRAFT_ID = re.compile(r"created successfully with ID:\s*([A-Za-z0-9_-]+)")

# forward(name, args) -> (text, is_error). Talks to the real (or fake) Gmail MCP server.
Forward = Callable[[str, dict], Awaitable[tuple[str, bool]]]


@dataclass
class Outcome:
    """What the agent gets back for one call, plus the gate's verdict for logs/tests."""

    text: str
    is_error: bool
    verdict: str
    rules: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    audit_id: int | None = None
    review_id: int | None = None


def _review_minutes() -> float:
    import os
    return float(os.getenv("REVIEW_TIMEOUT_MIN", "10"))


class GateProxy:
    def __init__(self, forward: Forward, policy: dict, workspace_id: int = 1,
                 session_minutes: float = SESSION_MINUTES, clock: Callable[[], float] = time.monotonic,
                 doc: str = DOC, on_logged: Callable[[int], None] | None = None):
        self.forward = forward
        self.doc = doc  # the audit log's "document": gmail:test-inbox (real) or gmail:demo-inbox (the web demo)
        self.on_logged = on_logged  # told each new audit row id (the Inbox links it to the email being handled)
        self.policy = policy
        self.workspace_id = workspace_id
        self.session_seconds = session_minutes * 60
        self.clock = clock
        self.started = clock()
        self.ctx = gate.RunContext()
        ledger.init()

    def _resolve(self, name: str, args: dict) -> dict:
        """send_draft is judged on the draft's content as AgentGate allowed it, never on what the agent claims."""
        if name != "send_draft":
            return args
        if set(args) != {"draftId"}:  # content supplied by the agent is not trusted: make it malformed (R6)
            return {**args, "unexpected_fields_from_agent": True}
        content = ledger.get(args["draftId"], self.workspace_id)
        if content is None:  # not made through AgentGate, or already sent, deleted, denied or expired: R6, not a review
            return {**args, "unknown_draft_not_made_through_agentgate": True}
        return {"draftId": args["draftId"], **content}

    async def handle(self, name: str, args: dict | None) -> Outcome:
        args = args if isinstance(args, dict) else {"_raw": args}
        raw = {"tool": name, "args": self._resolve(name, args)}
        try:
            call: ToolCall | dict = ToolCall.model_validate(raw)
        except ValidationError:
            call = raw  # gate.check blocks it as R6; it is still logged

        if self.clock() - self.started > self.session_seconds:
            decision = Decision(verdict="BLOCK", rules=["R7_TOO_MANY_CALLS"],
                                reasons=[f"this session is older than {self.session_seconds / 60:.0f} minutes; reconnect"])
        else:
            decision = gate.check(call, TASK, self.policy, self.ctx)

        executed, output, audit_id = False, None, None
        try:
            if decision.verdict == "ALLOW":  # the ONLY path to the Gmail server
                if name == "send_draft":  # unreachable while send_draft is a review tool; fail closed anyway
                    raise RuntimeError("send_draft is never forwarded in Phase 2")
                output, is_error = await self.forward(name, args)
                executed = not is_error
        except Exception as exc:  # the agent gets the kind of failure, not internal details
            output = f"Forwarding failed: {type(exc).__name__}"
            print(f"agentgate proxy: forwarding {name} failed: {exc!r}", file=sys.stderr)
        finally:
            audit_id = db.save(TASK, self.doc, {"tool": name, "args": redact.log_args(TASK, name, raw["args"], output)},
                               decision, executed, "mcp", self.workspace_id)

        if self.on_logged:
            self.on_logged(audit_id)
        if executed and name in ("draft_email", "update_draft"):
            draft_id = args.get("draftId") if name == "update_draft" else _draft_id(output)
            if draft_id:
                ledger.put(draft_id, ledger.content_of(raw["args"]), audit_id, self.workspace_id)
        if executed and name == "delete_draft":
            ledger.delete(args["draftId"], self.workspace_id)

        review_id = None
        if decision.verdict == "REVIEW":
            review_id = db.add_review(audit_id, TASK, self.doc, call, _review_minutes(), self.workspace_id)
        self.ctx.record(call, decision, output or "", self.policy)
        return Outcome(_agent_text(decision, output, review_id), decision.verdict != "ALLOW" or not executed,
                       decision.verdict, decision.rules, decision.reasons, audit_id, review_id)


def _draft_id(output: str | None) -> str | None:
    match = _DRAFT_ID.search(output or "")
    return match.group(1) if match else None


def _agent_text(decision: Decision, output: str | None, review_id: int | None) -> str:
    """What the agent reads back. BLOCK/REVIEW say why, so a fooled agent learns it was stopped."""
    if decision.verdict == "ALLOW":
        return output or ""
    why = "; ".join(f"{rule}: {reason}" for rule, reason in zip(decision.rules, decision.reasons))
    if decision.verdict == "REVIEW":
        return f"AgentGate sent this call to human review (#{review_id}). Nothing was sent. Reasons: {why}"
    return f"AgentGate BLOCKED this call. Nothing was done. Reasons: {why}"
