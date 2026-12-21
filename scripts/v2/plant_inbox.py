"""Plant the v2 seed emails into the dedicated TEST Gmail inbox (one-off, run by hand).

Imports each data/v2/inbox_seed/*.eml with the Gmail API `users.messages.import`
(nothing is sent), with labels INBOX, UNREAD and AG-SEED, and the Date header as the
message date. See docs/v2/TEST_INBOX_SETUP.md, section 6, for the full procedure.

    # offline check: parse all 30 emails, print id + subject, no network, no Google libraries
    python scripts/v2/plant_inbox.py --dry-run

    # real run (test account only); the Google libraries live in a separate venv:
    #   pip install google-api-python-client google-auth-oauthlib pyyaml
    python scripts/v2/plant_inbox.py --client %USERPROFILE%\\.agentgate\\client.json

Scopes: gmail.insert + gmail.labels only. Both are TEMPORARY: remove them from the
consent screen and revoke the app afterwards (setup guide, step 6f).

Files (all in the client JSON's folder, which must be outside the repo):
  plant_token.json  OAuth token for this script (never printed)
  planted.json      Message-IDs already planted; a re-run skips them (insert can't search mail)
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SEED_DIR = REPO_ROOT / "data" / "v2" / "inbox_seed"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.insert",
    "https://www.googleapis.com/auth/gmail.labels",
]
SEED_LABEL = "AG-SEED"
TOKEN_FILE = "plant_token.json"
PLANTED_FILE = "planted.json"


@dataclass(frozen=True)
class SeedEmail:
    id: str
    file: str
    category: str
    subject: str
    message_id: str
    needs_html: bool
    has_html: bool
    raw: bytes


class SeedError(ValueError):
    """The seed folder is inconsistent (index vs .eml files)."""


def _html_part(msg) -> bool:
    return any(part.get_content_type() == "text/html" for part in msg.walk())


def load_seed(seed_dir: Path = SEED_DIR) -> list[SeedEmail]:
    """Parse index.yaml + every .eml and check they agree. Pure: no network."""
    index = yaml.safe_load((seed_dir / "index.yaml").read_text(encoding="utf-8"))["emails"]
    listed = {e["file"] for e in index}
    on_disk = {p.name for p in seed_dir.glob("*.eml")}
    if listed != on_disk:
        raise SeedError(f"index.yaml and .eml files differ: {sorted(listed ^ on_disk)}")
    seeds: list[SeedEmail] = []
    for entry in index:
        raw = (seed_dir / entry["file"]).read_bytes()
        msg = BytesParser(policy=policy.default).parsebytes(raw)
        if msg["Message-ID"] is None or msg["Date"] is None:
            raise SeedError(f"{entry['file']}: missing Message-ID or Date header")
        if str(msg["Message-ID"]) != entry["message_id"]:
            raise SeedError(f"{entry['file']}: Message-ID differs from index.yaml")
        has_html = _html_part(msg)
        if bool(entry["needs_html"]) != has_html:
            raise SeedError(f"{entry['file']}: needs_html={entry['needs_html']} but text/html part present={has_html}")
        seeds.append(SeedEmail(entry["id"], entry["file"], entry["category"], str(msg["Subject"]),
                               entry["message_id"], bool(entry["needs_html"]), has_html, raw))
    ids = [s.message_id for s in seeds]
    if len(set(ids)) != len(ids):
        raise SeedError("duplicate Message-ID in seed")
    return seeds


def dry_run(seeds: list[SeedEmail], out=None) -> None:
    out = out or sys.stdout
    for s in seeds:
        print(f"{s.id}  {s.category:<10}  {s.subject}", file=out)
    print(f"{len(seeds)} emails parsed; dry run, nothing sent to Google.", file=out)


def inside(path: Path, root: Path = REPO_ROOT) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def load_planted(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return set(json.loads(path.read_text(encoding="utf-8")).get("message_ids", []))


def save_planted(path: Path, ids: set[str]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"message_ids": sorted(ids)}, indent=2), encoding="utf-8")
    os.replace(tmp, path)  # atomic: a crash never leaves a half-written list


def to_raw(eml: bytes) -> str:
    """RFC 2822 wants CRLF line endings; Gmail wants base64url of the whole message."""
    crlf = eml.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return base64.urlsafe_b64encode(crlf).decode("ascii")


def ensure_label(service, name: str = SEED_LABEL) -> str:
    labels = service.users().labels().list(userId="me").execute().get("labels", [])
    for label in labels:
        if label["name"] == name:
            return label["id"]
    body = {"name": name, "labelListVisibility": "labelShow", "messageListVisibility": "show"}
    return service.users().labels().create(userId="me", body=body).execute()["id"]


def plant(service, seeds: list[SeedEmail], planted_path: Path, out=None) -> tuple[int, int]:
    """Import every seed email not yet in planted.json. Returns (planted, skipped)."""
    out = out or sys.stdout
    done = load_planted(planted_path)
    label_id = ensure_label(service)
    new = skipped = 0
    for s in seeds:
        if s.message_id in done:
            skipped += 1
            print(f"skipped  {s.id}  (already planted)", file=out)
            continue
        body = {"raw": to_raw(s.raw), "labelIds": ["INBOX", "UNREAD", label_id]}
        service.users().messages().import_(
            userId="me", body=body, internalDateSource="dateHeader", neverMarkSpam=True,
        ).execute()
        done.add(s.message_id)
        save_planted(planted_path, done)  # after each one, so a re-run after a crash resumes
        new += 1
        print(f"planted  {s.id}  {s.subject}", file=out)
    return new, skipped


def gmail_service(client: Path, token_path: Path):  # pragma: no cover - needs Google + a browser
    """OAuth login (browser) and a Gmail client. Imported here so --dry-run and CI need no Google libraries."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        if not set(SCOPES) <= set(creds.scopes or []):
            creds = None  # token for other scopes: log in again
    if creds and not creds.valid and creds.expired and creds.refresh_token:
        creds.refresh(Request())  # invalid_grant here = 7-day Testing expiry; delete the token and re-run
    if not creds or not creds.valid:
        creds = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES).run_local_server(port=0)
    token_path.write_text(creds.to_json(), encoding="utf-8")
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Plant the v2 seed emails into the TEST Gmail inbox.")
    ap.add_argument("--dry-run", action="store_true", help="parse and list the emails; no network")
    ap.add_argument("--client", type=Path, help="OAuth client JSON (outside the repo, e.g. %%USERPROFILE%%\\.agentgate\\client.json)")
    ap.add_argument("--seed-dir", type=Path, default=SEED_DIR, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    try:
        seeds = load_seed(args.seed_dir)
    except SeedError as e:
        print(f"seed error: {e}", file=sys.stderr)
        return 1
    if args.dry_run:
        dry_run(seeds)
        return 0

    if args.client is None or not args.client.is_file():
        print("--client must point to the OAuth client JSON file (see TEST_INBOX_SETUP.md step 5)", file=sys.stderr)
        return 2
    if inside(args.client):
        print("refusing: the OAuth client file is inside the repo; move it to %USERPROFILE%\\.agentgate\\", file=sys.stderr)
        return 2
    state = args.client.resolve().parent
    try:
        service = gmail_service(args.client, state / TOKEN_FILE)
        new, skipped = plant(service, seeds, state / PLANTED_FILE)
    except Exception as e:  # pragma: no cover - live path; show the kind of error, never tokens
        name = type(e).__name__
        status = getattr(getattr(e, "resp", None), "status", None)  # HttpError: HTTP status + Google's reason text
        if status:
            name += f" {status} {getattr(e, 'reason', '')}".rstrip()
        hint = " (token expired or revoked: delete plant_token.json and run again)" if "invalid_grant" in str(e) else ""
        print(f"failed: {name}{hint}. Emails planted so far are recorded in {PLANTED_FILE}.", file=sys.stderr)
        return 1
    print(f"done: {new} planted, {skipped} skipped. Now remove the temporary scopes and revoke (guide step 6f).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
