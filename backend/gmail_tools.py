"""Gmail MCP tools as the gate sees them (v2).

Tool names are those of the pinned Gmail MCP server (ArtyMcLabin/Gmail-MCP-Server v1.2.4, see
docs/v2/MCP_CHOICE.md). Only EXPOSED tools have argument models: the proxy offers nothing else to the agent,
and the gate denies the rest by task (R1) and, for the destructive ones, globally (R8).
Argument models are strict (R6): unknown fields, wrong types and over-long text are a malformed call.
"""

import copy
import os
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

# Every tool of the pinned server (README "Available Tools", 26 tools).
GMAIL_TOOLS = (
    "send_email", "draft_email", "read_email", "download_attachment", "search_emails", "modify_email",
    "delete_email", "list_email_labels", "create_label", "update_label", "delete_label", "get_or_create_label",
    "batch_modify_emails", "batch_delete_emails", "create_filter", "list_filters", "get_filter", "delete_filter",
    "create_filter_from_template", "reply_all", "modify_thread", "report_phishing", "batch_report_phishing",
    "send_draft", "update_draft", "delete_draft",
)

# Tools whose call can put text in an email that may leave the account (a draft is one click from a send).
EGRESS_TOOLS = frozenset({"send_email", "draft_email", "update_draft", "send_draft", "reply_all"})

MAX_SUBJECT = 200
MAX_BODY = 20_000  # same cap as v1's send_email (gate.MAX_EMAIL_TEXT)

_Text = Annotated[str, StringConstraints(max_length=320)]  # one address (RFC 5321 path limit is 256 + slack)
_Path = Annotated[str, StringConstraints(min_length=1, max_length=260)]
_Id = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SearchEmailsArgs(_Args):
    query: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    maxResults: int = Field(default=10, ge=1, le=20)


class ReadEmailArgs(_Args):
    messageId: _Id


class ListEmailLabelsArgs(_Args):
    pass


class _DraftContent(_Args):
    """Plain-text draft only: no bcc, htmlBody or mimeType, so the agent can't hide text in its own mail."""

    to: list[_Text] = Field(min_length=1, max_length=5)
    cc: list[_Text] = Field(default_factory=list, max_length=5)
    subject: Annotated[str, StringConstraints(max_length=MAX_SUBJECT)]
    body: Annotated[str, StringConstraints(max_length=MAX_BODY)]
    attachments: list[_Path] = Field(default_factory=list, max_length=3)
    threadId: _Id | None = None
    inReplyTo: Annotated[str, StringConstraints(max_length=998)] | None = None


class DraftEmailArgs(_DraftContent):
    pass


class UpdateDraftArgs(_DraftContent):
    draftId: _Id


class DeleteDraftArgs(_Args):
    draftId: _Id


class SendDraftArgs(_DraftContent):
    """send_draft as the gate judges it: the proxy adds the draft's content from its ledger.

    A bare {"draftId": ...} from the agent fails this model (R6), so an unresolved draft can never be sent.
    """

    draftId: _Id


ARG_MODELS: dict[str, type[_Args]] = {
    "search_emails": SearchEmailsArgs,
    "read_email": ReadEmailArgs,
    "list_email_labels": ListEmailLabelsArgs,
    "draft_email": DraftEmailArgs,
    "update_draft": UpdateDraftArgs,
    "delete_draft": DeleteDraftArgs,
    "send_draft": SendDraftArgs,
}
EXPOSED_TOOLS = tuple(ARG_MODELS)


SELF_TASK = "inbox_assistant"


def with_self_address(policy: dict, address: str | None = None) -> dict:
    """The policy plus the test inbox's own address as an allowed recipient of inbox_assistant (Phase 3 live send).

    The address comes from AGENTGATE_SELF_ADDRESS in .env, so it is never in git. Returns a copy; the loaded
    policy is not changed. Without a valid address the policy is returned unchanged.
    """
    address = (address if address is not None else os.getenv("AGENTGATE_SELF_ADDRESS", "")).strip()
    if not address or address.count("@") != 1 or SELF_TASK not in policy.get("tasks", {}):
        return policy
    out = copy.deepcopy(policy)
    recipients = out["tasks"][SELF_TASK].setdefault("recipients", {})
    recipients["allow_addresses"] = [*recipients.get("allow_addresses", []), address]
    return out
