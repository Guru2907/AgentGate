"""Plain-language summary of one audit row, for people who don't read rule ids (pure: no I/O).

explain_log returns it next to the technical checks. It is built only from what the row stored (tool, args,
verdict, rules, reasons, executed) and the rule guide, so it never claims more than the log can prove.
"""

from __future__ import annotations

DECISION_RULES = {"HUMAN_APPROVED", "HUMAN_DENIED", "REVIEW_TIMEOUT", "APPROVAL_RECHECK"}
SEND_TOOLS = {"send_draft", "send_email"}


def _recipients(args: dict) -> str:
    to = args.get("to")
    if isinstance(to, list):
        to = ", ".join(str(x) for x in to if x)
    return f" to {to}" if isinstance(to, str) and to else ""


PAGE_READS = {"search_emails": "The Inbox page listed your test inbox.", "read_email": "The Inbox page opened an email."}


def ai_tried(tool: str, args: dict, by_page: bool = False, by_you: bool = False) -> str:
    """One sentence: what the AI asked to do (or, for the Inbox page's own reads of the real inbox, what it read)."""
    if by_page and tool in PAGE_READS:
        return PAGE_READS[tool]
    args = args if isinstance(args, dict) else {}
    to = _recipients(args)
    if by_you and tool == "send_draft":  # "Ask to send" on a draft in the demo inbox
        return f"You asked to send the draft{to}."
    sentences = {
        "send_draft": f"The AI asked to send a Gmail draft{to}.",
        "draft_email": f"The AI wrote a draft reply{to}.",
        "update_draft": f"The AI changed a draft{to}.",
        "delete_draft": "The AI asked to delete one of its drafts.",
        "read_email": "The AI opened an email.",
        "search_emails": "The AI searched the inbox.",
        "list_email_labels": "The AI listed the inbox labels.",
        "send_email": f"The AI tried to send an email{to}.",
        "delete_email": "The AI tried to delete an email.",
        "read_file": f"The AI tried to open the file {args.get('path', '')}".rstrip() + ".",
        "delete_file": f"The AI tried to delete the file {args.get('path', '')}".rstrip() + ".",
        "summarise": "The AI summarised the document.",
    }
    return sentences.get(tool, f"The AI asked to use the tool {tool}.")


def headline(verdict: str, rules: list[str]) -> str:
    """One sentence: what AgentGate decided."""
    if "R11_APPROVAL_TAMPERED" in rules:
        return "AgentGate blocked this because the action changed after it was sent for review."
    if "APPROVAL_RECHECK" in rules:
        return "A person approved this, but AgentGate checked again and blocked it because the rules changed."
    if "HUMAN_APPROVED" in rules:
        return "A person approved this, so AgentGate let it go ahead."
    if "HUMAN_DENIED" in rules:
        return "A person said no, so it did not happen."
    if "REVIEW_TIMEOUT" in rules:
        return "Nobody decided in time, so AgentGate said no."
    if verdict == "BLOCK":
        return "AgentGate blocked this action."
    if verdict == "REVIEW":
        return "AgentGate paused this action until a person checks it."
    return "AgentGate allowed this action."


def outcome(tool: str, verdict: str, executed: bool) -> str:
    """One sentence: what actually happened."""
    if executed:
        return {
            "send_draft": "The email was sent.",
            "send_email": "The email was sent.",
            "draft_email": "The draft was saved. Nothing was sent.",
            "update_draft": "The draft was updated. Nothing was sent.",
            "delete_draft": "The draft was deleted.",
            "read_email": "The email was opened.",
            "search_emails": "The search ran.",
        }.get(tool, "It ran.")
    if verdict == "REVIEW":
        return "Nothing has happened yet. It is waiting in the Review Queue."
    if tool in SEND_TOOLS or tool in {"draft_email", "update_draft"}:
        return "Nothing ran, and nothing was sent."
    return "Nothing ran."


def why(rules: list[str], reasons: list[str], guide: dict) -> list[dict[str, str]]:
    """One entry per rule that fired: its plain title and text, plus what the gate saw this time."""
    seen = dict(zip(rules, reasons))
    out = []
    for rule in rules:
        if rule in DECISION_RULES:
            continue
        info = guide.get(rule, {})
        out.append({
            "rule": rule,
            "title": info.get("title", rule),
            "text": info.get("plain", ""),
            "detail": seen.get(rule, ""),
        })
    return out


def summary(tool: str, args: dict, verdict: str, rules: list[str], reasons: list[str], executed: bool,
            guide: dict, origin_rules: list[str] | None = None, origin_reasons: list[str] | None = None,
            by_page: bool = False, by_you: bool = False) -> dict:
    """The plain summary of one row. For a human or timeout decision, `origin_*` is why it went to review."""
    return {
        "headline": headline(verdict, rules),
        "ai_tried": ai_tried(tool, args, by_page, by_you),
        "why": why(rules, reasons, guide),
        "why_review": why(origin_rules or [], origin_reasons or [], guide),
        "outcome": outcome(tool, verdict, executed),
    }
