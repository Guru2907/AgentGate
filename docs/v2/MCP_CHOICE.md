# Gmail MCP server choice (v2)

**Decision (20 Dec 2026, Gurpreet):**
- Use [`ArtyMcLabin/Gmail-MCP-Server`](https://github.com/ArtyMcLabin/Gmail-MCP-Server), pinned to **v1.2.4**:
  - commit [`adf8b57e163f2d92af9eccc0a36db62159bab774`](https://github.com/ArtyMcLabin/Gmail-MCP-Server/commit/adf8b57e163f2d92af9eccc0a36db62159bab774);
  - npm package `@artymclabin/gmail-mcp@1.2.4`, whose `gitHead` matches that commit.
- Never install `latest`.
- **Fallback:** [`taylorwilsdon/google_workspace_mcp`](https://github.com/taylorwilsdon/google_workspace_mcp).

AgentGate does not trust this server. In v2 it sits behind the AgentGate proxy: every tool call passes `gate.check()` before the server sees it (see [V2_DESIGN.md](V2_DESIGN.md)). The choice below is about keeping the server's own access as small as possible, so a gate miss does less harm.

## What we wanted

1. **Smallest Google scopes.** `gmail.readonly` + `gmail.compose`, not `gmail.modify` or full `https://mail.google.com/`.
2. **Uses our own OAuth client**, with tokens stored outside the repo.
3. **stdio transport**, so the proxy can start it as a child process. No open port.
4. **Draft tools**, because v2 is drafts-first: the agent drafts and a human sends.
5. **Maintained**, with an OSI licence.

## Compared (7 servers, all checked 20 Dec 2026)

| Server | Stars | Licence | Last push | Language | Scope control | Notes |
|---|---:|---|---|---|---|---|
| [ArtyMcLabin/Gmail-MCP-Server](https://github.com/ArtyMcLabin/Gmail-MCP-Server) | 262 | MIT | 2026-12-11 | TypeScript (Node) | `--scopes` flag; tools are filtered by granted scope | **Picked.** Draft lifecycle (`draft_email` → `update_draft` → `send_draft`), MCP tool annotations, permanent delete only with `gmail.full` |
| [taylorwilsdon/google_workspace_mcp](https://github.com/taylorwilsdon/google_workspace_mcp) | 3,681 | MIT | 2026-12-14 | Python | `--tools gmail`, `--read-only`, `--permissions` | **Fallback.** Big and active, covers all of Workspace (120+ tools) |
| [GongRzhe/Gmail-MCP-Server](https://github.com/GongRzhe/Gmail-MCP-Server) | 1,170 | MIT | archived | TypeScript | none | Archived. ArtyMcLabin is its maintained fork |
| [shinzo-labs/gmail-mcp](https://github.com/shinzo-labs/gmail-mcp) | 65 | MIT | 2025-11-25 | TypeScript | none | Hard-codes `gmail.modify` + `gmail.settings.sharing` |
| [theposch/gmail-mcp](https://github.com/theposch/gmail-mcp) | 23 | GPL-3.0 | 2026-09-30 | | | Small; GPL |
| [jasonsum/gmail-mcp-server](https://github.com/jasonsum/gmail-mcp-server) | 73 | GPL-3.0 | 2025-02-01 | Python | | Inactive since Feb 2025; GPL |
| [domdomegg/gmail-mcp](https://github.com/domdomegg/gmail-mcp) | 12 | none | 2026-12-16 | | | No licence file |

Stars and dates come from the GitHub API on 20 Dec 2026. Blank cells were not checked, because the row was already ruled out.

### Seen in search, not compared
These turned up in GitHub and web search but were not compared. Most are small, inactive or single-purpose:
jmonsellier, SynclyAI, ihiteshgupta, navbuildz, stevesimpson418, vinayak-mehta, HeurisTech, PaulFidika, gx-55, Quantum-369, mkpoli, cafferychen777, MaitreyaM, david-strejc, Sallytion.

## Scopes and the tools they enable

From the ArtyMcLabin README at the pinned commit (section "Scope-to-Tool Mapping"):

| Tool(s) | Needs any of |
|---|---|
| `read_email`, `search_emails`, `download_attachment` | `gmail.readonly`, `gmail.modify` |
| `list_email_labels` | `gmail.readonly`, `gmail.modify`, `gmail.labels` |
| `send_email`, `draft_email`, `reply_all`, `send_draft` | `gmail.modify`, `gmail.compose`, `gmail.send` |
| `delete_draft`, `update_draft` | `gmail.modify`, `gmail.compose` |
| `modify_email`, `batch_modify_emails`, `modify_thread`, `report_phishing`, `batch_report_phishing` | `gmail.modify` |
| `delete_email`, `batch_delete_emails` | `gmail.full` |
| label create/update/delete | `gmail.modify`, `gmail.labels` |
| filter tools (including filters that **forward** mail) | `gmail.settings.basic` |

**Planned scopes: `gmail.readonly,gmail.compose`.** This exposes 10 tools:
- read: `read_email`, `search_emails`, `download_attachment`, `list_email_labels`;
- write: `draft_email`, `update_draft`, `delete_draft`, `send_draft`, `send_email`, `reply_all`.

Why these scopes:
- `gmail.send` alone would hide `update_draft` and `delete_draft`, and the drafts-first flow needs them.
- `gmail.modify` adds label changes and the phishing reports, which we don't need.
- Leaving out `gmail.settings.basic` removes every filter tool, including forwarding rules. A "forward all mail to …" attack then has no tool to call.
- Leaving out `gmail.full` removes permanent delete.

**What `compose` still allows:** `send_email`, `reply_all` and `send_draft` can send mail. The scopes do not stop a send. **The gate must govern every send**, and that is the job of v2.

## Run rules (always)

1. **Install the pinned version only:**
   - `npm install @artymclabin/gmail-mcp@1.2.4`, or
   - clone and `git checkout adf8b57e163f2d92af9eccc0a36db62159bab774`.
   Never use `@latest` or `npx -y` without a version.
2. **Always pass the scopes:** `auth --scopes=gmail.readonly,gmail.compose`. Without the flag the server asks for its defaults, `gmail.modify` + `gmail.settings.basic`. We never use those.
3. **Keep the key files outside the repo.** Set `GMAIL_OAUTH_PATH` (the OAuth client JSON) and `GMAIL_CREDENTIALS_PATH` (the token) to files in `%USERPROFILE%\.agentgate\`.
   - Never put `gcp-oauth.keys.json` in the repo folder.
   - The server looks for it in the folder it starts from, and its auth step copies it from there into `~/.gmail-mcp/`.
4. **Use only the dedicated test Gmail account.** Never a personal inbox.
5. **Start it only as the proxy's child process** (stdio). The agent never talks to it directly.

## Risks

| Risk | Mitigation |
|---|---|
| Single-maintainer fork | Pinned commit; the fallback is documented; the proxy hides the server behind our own tool names |
| Needs Node.js (the rest of the backend is Python) | Node is already installed for the frontend; the proxy talks to it over stdio |
| Broad default scopes | Always pass `--scopes` (rule 2) |
| Key file picked up from the start folder | Env paths outside the repo (rule 3), and the `.gitignore`/secret checks before every commit |
| `send_email` and `send_draft` can send mail under `compose` | Every call goes through the gate; REVIEW by default for sends (see V2_DESIGN) |
| Attachment arguments are **local file paths**, so the server can read any file the user can | The gate's file scope (R3) and sensitive-file rule (R4) apply to `attachments` |
| `download_attachment` writes to the local disk | Not exposed in the first v2 cut (see V2_DESIGN) |
| A new version changes tool names or arguments | Pinned version; the proxy's strict argument schemas reject unknown fields (R6) |

## Sources (all read 20 Dec 2026)
- ArtyMcLabin README at the pinned commit: sections "OAuth Scopes", "Available Tools" and "Security Notes".
- GitHub API repo metadata for each row of the table.
- npm registry entry `@artymclabin/gmail-mcp@1.2.4` (`gitHead`).
- [Gmail API scopes](https://developers.google.com/workspace/gmail/api/auth/scopes).
