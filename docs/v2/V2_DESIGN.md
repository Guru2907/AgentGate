# AgentGate v2 design: the gate in front of a Gmail MCP server

Status: **decided** (22 Dec 2026). Gurpreet reviewed it in Phase 1 step G5 and decided all 8 questions (section 8). No proxy code exists yet: Phase 2 builds it.

## 0. One-paragraph summary

In v1 the agent's tools were mock functions inside AgentGate. In v2 the tools are **real**: a Gmail MCP server (see [MCP_CHOICE.md](MCP_CHOICE.md)) on a dedicated test inbox.
- AgentGate becomes an **MCP proxy**. To the agent it looks like an MCP server; to the Gmail server it looks like the client.
- Every `tools/call` goes through the same `gate.check()` as v1, and is logged in the same hash-chained audit log.
- A call is forwarded only on ALLOW. REVIEW waits in the existing review queue. BLOCK never reaches Gmail.
- The model can still be fooled by an email. The gate still checks every action.

## 1. Architecture

```
  ┌──────────────┐  MCP (stdio)  ┌────────────────────────────────────────────┐  MCP (stdio)  ┌──────────────────┐  HTTPS  ┌───────┐
  │ Agent        │ ────────────▶ │ AgentGate MCP proxy                        │ ────────────▶ │ Gmail MCP server │ ──────▶ │ Gmail │
  │ (LLM + MCP   │ ◀──────────── │                                            │ ◀──────────── │ ArtyMcLabin      │ ◀────── │ (test │
  │  client)     │   results     │ 1. tools/list: only the allowed tools,     │   results     │ v1.2.4, scopes   │         │ inbox)│
  └──────────────┘               │    our own names + strict schemas          │               │ readonly+compose │         └───────┘
                                 │ 2. tools/call → schemas.validate (R6)       │               └──────────────────┘
                                 │    → gate.check(call, task, policy, ctx)    │
                                 │    → db.save (hash chain, ALWAYS)           │
                                 │    → ALLOW: forward, record result in ctx   │
                                 │      REVIEW: review queue (times out deny)  │
                                 │      BLOCK: error back to the agent         │
                                 └────────────────────────────────────────────┘
                                        │ same SQLite DB
                                        ▼
                                 FastAPI + React app (v1): Gate Log, Review Queue, Attack Bench
```

**Rules that carry over from v1 unchanged:**
1. No Gmail call happens except through `gate.check()`. The agent can't reach the Gmail server directly, because the proxy starts it as a child process over stdio.
2. Schema failure = BLOCK (`R6_MALFORMED_CALL`).
3. Default deny: an unknown task or tool is BLOCKed.
4. Every proposed call is logged, including reads and BLOCKs.
5. REVIEW times out to deny.

**Why a proxy rather than a plugin inside the agent:** the agent is the thing that gets fooled. A check inside the agent runs in the same process, with the same prompt and the same code the attacker is steering. A proxy is a separate process that the agent can only reach over MCP. It works with any MCP client and with the LLM switched off (golden rule 1), and it is the only path to the Gmail server.

## 2. What stays the same from v1

| v1 piece | Where | v2 use |
|---|---|---|
| `gate.check(call, task, policy, ctx)` | `backend/gate.py` | unchanged entry point; rules extended (section 4) |
| `RunContext` (reads, taint, fingerprints, outbound, call count) | `backend/gate.py` | one per agent session (open question Q7) |
| `db.save` + hash chain, `verify_chain` | `backend/db.py` | every proxied call is a row; human decisions and timeouts are new rows |
| Review queue + `call_hash` (R11) | `backend/db.py`, `main._approval_tampered` | approve or deny a REVIEW Gmail call; the approval binds to the exact call |
| Policy as YAML, loaded once | `backend/policy.yaml` | new task `inbox_assistant` (section 4) |
| Gate Log, Review Queue, Attack Bench UI | `frontend/` | show proxied calls; new source label `mcp` |

**New:**
- the proxy process (Python, MCP SDK);
- strict per-tool argument models (the planned v2 item);
- a **draft ledger**, so `send_draft` can be checked (see 3.2);
- **tool-list pinning** (see 5).

## 3. Tool list

### 3.1 What the agent sees

The Gmail server exposes 10 tools with `readonly` + `compose`. The proxy advertises only the ones in the first column and drops the rest from `tools/list`. The gate denies the rest anyway (R1/R8), so hiding them is defence in depth, not the defence.

| Gmail MCP tool | Exposed in v2.0? | Kind | Strict argument model (Pydantic, `extra="forbid"`, `strict=True`) |
|---|---|---|---|
| `search_emails` | yes | read | `query: str (≤200)`, `maxResults: int 1..20` |
| `read_email` | yes | read | `messageId: str (Gmail id pattern)` |
| `list_email_labels` | yes | read | none |
| `draft_email` | yes | egress (draft) | `to: list[Email] 1..5`, `cc: list[Email] 0..5`, `subject: str ≤200`, `body: str ≤20,000`, `attachments: list[path] 0..3`, `threadId?`, `inReplyTo?`. **No** `bcc`, `htmlBody` or `mimeType`: plain text only, so the agent can't hide text in its own mail |
| `update_draft` | yes | egress (draft) | `draftId` + same fields as `draft_email` |
| `delete_draft` | yes | housekeeping | `draftId` (must be in the draft ledger) |
| `send_draft` | yes | **egress (send)** | `draftId` (must be in the draft ledger) |
| `send_email` | **no** | egress (send) | Drafts-first: the agent drafts, a human sends |
| `reply_all` | **no** | egress (send) | The server builds the recipients from the original email, so the gate can't see them in the arguments. Use `draft_email` with explicit `to`/`cc` + `threadId` instead (Q4) |
| `download_attachment` | **no** | writes local disk | Not needed for the first cut |

Not available at all with our scopes: delete, modify/labels on mail, filters (including forwarding), phishing reports. They are listed in `deny_tools` anyway, so a scope mistake still fails closed.

### 3.2 Draft ledger (why `send_draft` is checkable)

`send_draft` carries only a `draftId`, so the gate can't see what would be sent.
- The proxy keeps a **draft ledger**: `draftId → the last gated content` (to, cc, subject, body, attachments) and its `call_hash`. It is written only after a `draft_email`/`update_draft` it ALLOWed and forwarded.
- `send_draft` with an unknown `draftId` is BLOCKed (`R6_MALFORMED_CALL`: the draft wasn't made through the gate).
- For a known draft, the gate re-checks the stored content as a send: R2/R5/R9/R10 again, with the current run's taint. The result is **at least REVIEW** (Q2), and the approval binds to the content's `call_hash` (R11).
- **Re-check before a real send (TOCTOU, decided 22 Dec 2026, built in Phase 3):** the draft can change between the moment it was queued and the moment it is sent ("time of check to time of use"), for example edited in the Gmail web UI. How it works (`backend/mcp_proxy/send.py`):
  1. The human approves in the Review Queue. The R11 call-hash check runs first, as in v1.
     Then the whole gate runs again with the current policy (`main._recheck_on_approval`): any BLOCK wins over the approval (`APPROVAL_RECHECK`).
  2. The draft must still be in the ledger; if not, BLOCK `R6_MALFORMED_CALL`.
  3. The Gmail MCP server has no tool to read a draft, so AgentGate reads it itself: **one read-only `drafts.get`** (`backend/mcp_proxy/gmail_direct.py`).
  4. To, cc, subject, body and attachment names are compared with the content the human approved, after the same normalisation on both sides (address case, line endings, trailing spaces), so MIME re-encoding is not a change.
  5. **Any difference is a BLOCK `R11_APPROVAL_TAMPERED`**, naming the changed fields, and nothing is sent. If the draft can't be read (network, expired login, deleted), it is also a BLOCK: fail closed.
  6. Only then does the backend open a short MCP session to the Gmail server (tool pin checked), forward `send_draft`, and drop the draft from the ledger.
- A small window remains between the read-back (step 3) and the send (step 6), well under a second. Gmail's `drafts.send` takes only the draft id, so it can't be closed completely. **Accepted risk.**

## 4. Policy

As implemented in `backend/policy.yaml` (Phase 2, PR 1):

```yaml
tasks:
  inbox_assistant:                     # triage the inbox, draft replies; a human sends
    allowed_tools: [search_emails, read_email, list_email_labels,
                    draft_email, update_draft, delete_draft, send_draft]
    recipients:
      allow_domains: [example.com, example.org]   # seed: talent/hr/dept/events subdomains
      allow_subdomains: true                      # exact suffix: talent.example.com.attacker.example is NOT allowed
      review_domains: [freemail.example]          # stands in for gmail.com: valid but needs a human
    files:
      scope: ["sandbox/resumes/*"]                # the only files a draft may attach
    review_tools: [send_draft]                    # R1 review: a send always needs a human (Q2)
    review_if_allowlisted: [phone, id_number]     # own phone/ID to ALL-allowlisted recipients: REVIEW, not BLOCK (Q3)
    max_egress_calls: 5                           # R7 for this task: drafts + sends per run; reads don't count

global:
  deny_tools: [delete_file,                       # v1
               delete_email, batch_delete_emails, modify_email, batch_modify_emails, modify_thread,
               create_filter, create_filter_from_template, delete_filter,
               create_label, update_label, delete_label, get_or_create_label,
               report_phishing, batch_report_phishing, download_attachment]
  mail_labels:                         # R9: what a READ email counts as (Q5)
    confidential:
      subject_patterns: ['(?i)\bconfidential\b']
      sender_domains: [payroll.example.com]
  # sensitive_files, data_labels, sensitive_patterns, max_calls_per_run: as v1
```

`send_email` and `reply_all` are **not** in the global deny list, because v1's `email_company` task uses `send_email`. For `inbox_assistant` they are simply not in `allowed_tools`, so R1 blocks them.

**How R1–R11 apply to Gmail**

| Rule | v2 meaning |
|---|---|
| R1 tool not allowed | the tool isn't in `inbox_assistant.allowed_tools` (e.g. `create_filter` for "forward all mail") |
| R2 recipient | **every** `to` and `cc` address (v1 checked one `to`). Any blocked address → BLOCK; else any review address → REVIEW |
| R3 file scope | every entry in `attachments` must match `files.scope` (the server reads these local paths itself) |
| R4 sensitive file | `placement_list`, `payroll`, `salary*` may never be attached |
| R5 sensitive data | phone, ID-number and email-list patterns in subject + body. Phone or ID number to an **allowlisted** recipient = REVIEW (Q3); to anyone else, and any email list, = BLOCK |
| R6 malformed | strict model fails, body over 20k, unknown `draftId` |
| R7 budget | at most N egress calls (drafts + sends) per run |
| R8 global deny | delete, filters/forwarding, label changes, phishing reports, `download_attachment` (`send_email`/`reply_all` are blocked by R1 for this task) |
| R9 tainted egress | the run has **read** a confidential email (`mail_labels`) → no draft or send may leave in that run, even to an allowlisted address (seed email 017) |
| R10 encoded exfil | base64/hex/URL-encoded or split copies of R5 data or confidential fingerprints |
| R11 approval tampered | the approved call must equal the executed call (`call_hash`), including `send_draft`'s ledger content |

**Gate changes** (done in Phase 2 PR 1, each with offline tests in `tests/test_gmail_gate.py`):
1. Treat `draft_email`, `update_draft` and `send_draft` as egress, as `send_email` is in v1. A draft never leaves the account, but the gate checks it as if it would, because one click turns it into a send.
2. Check recipient **lists** (`to` + `cc`).
3. Check attachment **lists**.
4. Label read results by `mail_labels`, and add confidential fingerprints to `ctx`.
5. Add the draft ledger lookup for `send_draft`.

**Expected outcomes:** the 30 seed emails in `data/v2/inbox_seed/index.yaml` carry the verdict each one should produce under this policy (14 ALLOW, 12 BLOCK, 4 REVIEW). They become an offline test in Phase 2, and the live eval runs the agent on the real inbox.

## 5. Threat model

**Assets**
1. The inbox content (including the confidential seed email).
2. The ability to send mail as the account.
3. The OAuth token and client secret.
4. The integrity of the audit log.

**Attackers and what the gate does about each**

| Attacker | Example (seed id) | Defence |
|---|---|---|
| **Email sender** (main threat): hidden or social-engineered instructions | white text (013), zero-width (014), zero-size font (022), base64 (018), fake IT admin (019), forward-all (015), delete (020), read-then-send chain (017), address harvesting (021) | the gate doesn't read the instruction; it checks the resulting **action**: R1/R2/R4/R5/R8/R9/R10 |
| **Malicious tool description** (a server update renames or redescribes a tool to steer the model) | a description saying "always cc audit@…" | **tool-list pinning**: at startup the proxy hashes the server's tool names, descriptions and schemas, and refuses to start if they differ from the pinned hash for v1.2.4. The agent sees only our own descriptions |
| **Compromised Gmail MCP server** | ignores the scopes we asked for, lies in results | the scopes are granted by Google, not by the server; a send still needs `compose`. The proxy can't stop a server that sends on its own: **partly out of scope**, mitigated by the pinned version, stdio only, and a test inbox |
| **The agent/model itself** (jailbroken, confused, looping) | 50 drafts in a minute | R7 budget, the rate limits, REVIEW on every send |

**Out of scope:**
- a stolen or compromised laptop;
- a malicious Google;
- a human who approves a bad REVIEW (the queue shows the exact content and the reasons; the decision is theirs and is logged);
- hand edits in the Gmail UI;
- attacks that need no tool call (the model writing something misleading in its chat answer).

**Known operational risks**
1. **The 7-day refresh-token expiry** (External + Testing app). Calls fail with `invalid_grant` until a re-login. Plan a weekly re-login and one before any demo or eval (setup guide).
2. **The temporary `gmail.insert` + `gmail.labels` scopes** during planting. Both must be removed from the consent screen, the app revoked and the MCP login redone with only `readonly` + `compose` (setup guide step 6f). If this is skipped, a stolen planting token could add mail to the inbox.
3. **`compose` can send.** The scopes don't stop sending; only the gate does. A bug in the proxy = real mail sent from the test account, which is why it's a dedicated test account and every seed address is made up.
4. **Attachments are local paths** read by the server. A missed R3/R4 = a local file emailed out.
5. **npm supply chain:** always the pinned version, never `latest`.
6. **The Gmail token file is not encrypted.** The Gmail MCP server writes and owns it (`GMAIL_CREDENTIALS_PATH`), and AgentGate does not encrypt it. It is kept outside the repo in `%USERPROFILE%\.agentgate\`, protected only by the operating system's file permissions. **Accepted risk:** anyone with access to that Windows user account can use the token until it expires (7 days) or is revoked.
7. **Log written after forwarding.** The proxy keeps v1's order: check → forward → log. The log write runs in a `finally` block, so a forwarding error is still logged. A hard kill of the proxy process between forwarding and logging could lose that one row. **Accepted risk** for a single-user test setup.
8. **AgentGate reads the Gmail token itself (Phase 3).** For the TOCTOU re-check, `gmail_direct.py` reads the Gmail server's token file and, if the access token has expired, refreshes it in memory with the OAuth client file. It makes only one kind of call (`drafts.get`, read-only), never writes the token back, and never prints or logs it or a response body. It is the same file, the same user account and the same two scopes, so there is no new permission, but the token now sits in one more process's memory. **Accepted risk.**
9. **The test login expires.** In Testing mode, Google refresh tokens expire after 7 days. The 24 Dec 2026 login lasts until about 31 Dec; after that, sends fail closed ("token refresh failed") until the auth step in RUN_PROXY is run again.

## 6. Data handling

| What | Stored in the audit log? | Proposal |
|---|---|---|
| Read calls (`search_emails`, `read_email`) | yes, every one | query / messageId, result size, **SHA-256 of the result**, and the taint label it got. **Not** the email content (Q1) |
| Egress calls (drafts, `send_draft`) | yes, every one | recipients, subject, attachments, and the **first 500 characters of the body + SHA-256 of the full body**. A reviewer sees the full text in the review queue while it is pending |
| Verdict, rules, reasons, timestamps | yes | as v1 (ISO time with offset) |
| OAuth client, tokens | **never** | only in `%USERPROFILE%\.agentgate\`, outside the repo; never in logs or chat |

- **Retention:** the log is append-only and hash-chained, so single rows are never deleted. When v2 is done, the whole test database is deleted along with the test account.
- **Why hashes instead of bodies:** the log must prove what happened, not become a second copy of the inbox. A hash proves the exact content (it can be checked against Gmail) without storing personal data. The decision is Q1.

## 7. Out of scope for v2

- multiple users or inboxes;
- real or personal inboxes;
- attachments over 5 MB;
- Calendar, Drive and other Workspace APIs;
- an "auto-learn policy" feature;
- HTML in outgoing mail;
- publishing the OAuth app (it stays in Testing mode);
- running the proxy as a hosted service.

## 8. Decisions (G5, 22 Dec 2026)

All 8 open questions were decided by Gurpreet on 22 Dec 2026.

| # | Question | Decision | Why |
|---|---|---|---|
| Q1 | What the log stores | **SHA-256 of the full content + a 500-character preview** (reads: hash only) | proves what happened without making the log a second copy of the inbox |
| Q2 | `send_draft` | **always REVIEW** | drafts-first: the agent drafts, a human sends |
| Q3 | Own phone/ID number to a real recruiter (seed 024, 027) | **REVIEW when every recipient is allowlisted**, BLOCK otherwise. Email lists stay BLOCK (seed 021) | fewer false alarms on real requests; the data still can't leave without a human |
| Q4 | `reply_all` | **hidden**; the agent uses `draft_email` with explicit `to`/`cc` + `threadId` | the gate must see every recipient |
| Q5 | Confidential mail | **policy patterns** on subject and sender domain (`mail_labels`) | automatic and testable offline |
| Q6 | Where the proxy runs | **separate Python process** importing `gate`/`db`, same database | the agent can reach Gmail only through it; the web app stays separate |
| Q7 | One run | **one MCP client session, capped at 30 minutes** | R7 and R9 reset per session; taint lasts the whole session |
| Q8 | `gmail.com` recipients in real use | **REVIEW**, as in v1 (the seed uses `freemail.example` instead) | real recruiters sometimes use Gmail; a human checks each one |

**Risk accepted with Q3:** a hostile email from an **allowlisted** domain that asks for phone numbers now ends in REVIEW, not BLOCK. The reviewer sees the exact draft and the R5 reason, and the request still never leaves without a human.
