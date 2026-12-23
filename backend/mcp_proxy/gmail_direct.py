"""The proxy's one direct Gmail call: read a draft back before it is sent (the TOCTOU re-check, V2_DESIGN 3.2).

The Gmail MCP server can create, update, send and delete drafts, but it has no tool to read one. So, right
before an approved send, AgentGate fetches the draft itself (`drafts.get`, read-only) and compares it with
what the human approved.

Token handling (accepted risk, V2_DESIGN 5): the token file is written and owned by the Gmail MCP server and is
not encrypted. This module only READS it. An expired access token is refreshed in memory with the OAuth client
JSON; nothing is written back, printed or logged, and errors never include a token or a response body.
"""

import base64
import json
import os
import re
import time
from email import policy as email_policy
from email.parser import BytesParser
from email.utils import getaddresses
from pathlib import Path

import httpx

API = "https://gmail.googleapis.com/gmail/v1/users/me/drafts/{id}"
TOKEN_URI = "https://oauth2.googleapis.com/token"
_DRAFT_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class DraftFetchError(Exception):
    """The draft could not be read back. The caller must fail closed (no send)."""


def parse_raw(raw: bytes) -> dict:
    """A draft's MIME message → the content shape of ledger.content_of (what the TOCTOU check compares)."""
    msg = BytesParser(policy=email_policy.default).parsebytes(raw)

    def addresses(header: str) -> list[str]:
        return [addr for _, addr in getaddresses([str(v) for v in msg.get_all(header, [])]) if addr]

    body_part = msg.get_body(preferencelist=("plain",))
    attachments = [part.get_filename() for part in msg.iter_attachments() if part.get_filename()]
    content = {
        "to": addresses("To"),
        "cc": addresses("Cc"),
        "subject": str(msg.get("Subject", "")),
        "body": body_part.get_content() if body_part is not None else "",
        "attachments": attachments,
    }
    return content


class GmailReader:
    """Reads drafts with the Gmail MCP server's own token, read-only, in memory."""

    def __init__(self, oauth_path: str | None = None, token_path: str | None = None,
                 transport: httpx.BaseTransport | None = None, clock=time.time):
        self.oauth_path = Path(oauth_path or os.getenv("GMAIL_OAUTH_PATH", ""))
        self.token_path = Path(token_path or os.getenv("GMAIL_CREDENTIALS_PATH", ""))
        self.transport = transport
        self.clock = clock
        self._cached: tuple[str, float] | None = None  # (access token, expiry in seconds); memory only

    def _client(self) -> httpx.Client:
        return httpx.Client(transport=self.transport, timeout=20.0)

    def _access_token(self) -> str:
        now = self.clock()
        if self._cached and self._cached[1] - 60 > now:
            return self._cached[0]
        try:
            # Re-read each time: the Gmail server may have refreshed the file since.
            tokens = json.loads(self.token_path.read_text(encoding="utf-8")).get("tokens", {})
        except (OSError, ValueError) as exc:
            raise DraftFetchError(f"cannot read the Gmail token file ({type(exc).__name__})") from None
        expiry = float(tokens.get("expiry_date") or 0) / 1000.0
        if tokens.get("access_token") and expiry - 60 > now:
            self._cached = (tokens["access_token"], expiry)
            return tokens["access_token"]
        if not tokens.get("refresh_token"):
            raise DraftFetchError("the Gmail token has expired and has no refresh token; run the auth again")
        try:
            client_cfg = json.loads(self.oauth_path.read_text(encoding="utf-8"))
            client_cfg = client_cfg.get("installed") or client_cfg.get("web") or {}
        except (OSError, ValueError) as exc:
            raise DraftFetchError(f"cannot read the OAuth client file ({type(exc).__name__})") from None
        with self._client() as client:
            resp = client.post(client_cfg.get("token_uri", TOKEN_URI), data={
                "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                "client_id": client_cfg.get("client_id", ""), "client_secret": client_cfg.get("client_secret", ""),
            })
        if resp.status_code != 200:
            raise DraftFetchError(f"token refresh failed (HTTP {resp.status_code}); the login may have expired")
        data = resp.json()
        self._cached = (data["access_token"], now + float(data.get("expires_in", 0)))
        return data["access_token"]

    def get_draft(self, draft_id: str) -> dict:
        if not isinstance(draft_id, str) or not _DRAFT_ID.match(draft_id):
            raise DraftFetchError("invalid draft id")
        token = self._access_token()
        try:
            with self._client() as client:
                resp = client.get(API.format(id=draft_id), params={"format": "raw"},
                                  headers={"Authorization": f"Bearer {token}"})
        except httpx.HTTPError as exc:
            raise DraftFetchError(f"Gmail could not be reached ({type(exc).__name__})") from None
        if resp.status_code == 404:
            raise DraftFetchError("the draft no longer exists in Gmail")
        if resp.status_code != 200:
            raise DraftFetchError(f"Gmail returned HTTP {resp.status_code}")
        raw = resp.json().get("message", {}).get("raw", "")
        return parse_raw(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
