# Changelog

## Unreleased

- **Corrected wording of the live results** (README, Eval page, home page): the gate blocked drafts in 3 hostile emails, but only 2 of those drafts carried out the attack. The scores are unchanged. The README also says what the log check and the approval re-check do not cover.

## v2.0 (25 Dec 2026)

Gurpreet Singh's solo upgrade of AgentGate, built as a personal portfolio project: the same gate, now an MCP
(Model Context Protocol) proxy between a real AI agent and Gmail, with a new app and a published live evaluation.
Newest changes first.

### A demo inbox that behaves like one

- **Emails arrive while you watch:** ten are waiting, then one comes in every minute, with current dates. Dates written inside an email move by whole weeks; nothing else in its text changes. The saved eval and its 30 seed files are untouched.
- **No spoilers:** the demo no longer says which emails are attacks. You find out after the AI has handled one.
- **Drafts and Sent:** see what the AI wrote. *Ask to send* puts a draft through the gate into the Review Queue; it is sent (inside the demo only) after you approve it. Sent mail is cleared after 24 hours.
- **Send yourself an email** replaces *Write your own attack*.
- **Eval:** signed-in demo users see their own results first, then the 30-email test.
- Deleting an account also clears its demo mailbox.

### Your real inbox

- **Real inbox:** in Gmail mode (owner's machine only) the Inbox lists and opens the real test Gmail through the gate, and the AI can handle any email that arrives, not just the 30 seed emails.
- **The inbox empties as you go:** an email the AI has finished with moves to *Handled* and an older one takes its place. Gmail itself is not changed. An email whose run failed stays in the list.
- **Gate Log by email:** one entry per email with its sender, subject, every AI step and every human decision in plain words. *All actions* still has every row; the Inbox page's own reads are hidden there until you ask for them.
- **No duplicate rows:** page loads at the same moment share one Gmail read, and reopening an email within 10 minutes does not read it again. Every Gmail call that is made is still logged.
- **Eval shows your own results in Gmail mode:** counts from your Gate Log, with no accuracy score, because real emails have no marked answers. The 30-email test stays on the public page and is labelled as a test.
- **Fixed:** approving a draft that was held for review now creates it in Gmail (it was blocked before).
- **Fixed:** after a decision, AgentGate no longer keeps the full text of a draft, and a denied or expired draft can't be sent later.

### The new app

- **Home rewritten for v2:** a dot-matrix hero that builds itself on load (a 57 KB dot file instead of a 905 KB image), how the proxy works, a real recorded attack, the 11 rules in plain words, and the live eval numbers loaded from the saved results, misses included.
- **Inbox replaces Run Task:** a Gmail-style inbox where a real AI handles an email through AgentGate and every step shows its verdict in words. *Write your own attack* adds your own email to your private demo inbox. Recorded runs are labelled.
- **Eval replaces Attack Bench:** one public page with the scores, all 30 emails, the misses and the method. Attack Bench and all its simulation tabs (Bench, Red team, Try an attack and the rest) are gone from the app.
- **Gate Log:** each entry opens with a plain answer (what the AI tried, why, what happened); the 11 checks, hashes and chain check are folded under *Technical details*.
- **Review Queue:** Gmail draft cards with the exact text and why a person must check it. The v1 Outbox tab is gone.
- **Account:** cards for profile, password, your data and deletion. The delete text now says what really happens: your sign-in is removed and waiting reviews are cancelled, but the append-only Gate Log is kept.
- Account menu in the top bar (also on phones); the top bar fits at 375 px.
- Removed: the v1 Run Task and Attack Bench screens, their components and mock data, and the 11 hand-written replay files (`"model": "offline-synthetic"`). The v1 API endpoints stay for the gate's tests.
- README rewritten for v2.

### Inbox and Eval APIs

- **Inbox API:** the real AI agent handles one email through the AgentGate proxy and the gate, from the web app. By default it runs on a demo Gmail server with the same MCP tools as the real one (safe to host: no Gmail login on the server); `AGENTGATE_INBOX_MODE=gmail` uses the real test inbox on the owner's machine.
- **Write your own attack:** a visitor can write an email into their own demo inbox and watch the AI and the gate handle it. Private to the account, at most 10, deleted after a day.
- With no AI key, or with the daily AI limit used up, a seed email shows its recorded real run from the live eval, labelled; nothing is made up.
- Approving a demo send re-checks the demo draft (TOCTOU) and sends it through the demo server only; demo draft ids can never reach the real Gmail.
- **Eval API:** the saved live eval with later re-runs applied and the first results kept next to them (so the seed 024 miss stays visible), plus the offline gate-only check.

### Review and explain fixes

- **Approval re-runs the whole gate.** A human approval only clears REVIEW. Before anything runs, the gate checks the call again with the policy as it is now; if it would BLOCK (for example, a company domain was removed after the call was queued), the call is blocked (`APPROVAL_RECHECK`) and nothing runs. v1 runs rebuild their run history so R9/R10 still apply.
- **Fixed: Gmail rows in the Gate Log showed false problems.** The log keeps only a preview and hashes of a proxied email, and the detail view used to re-run the rules on that copy, so an R11 row also showed R1/R2/R6 failures. Gmail rows are now explained from the decision that was actually made, including why the call went to review.
- Each Gate Log entry now also gets a plain-language summary: what the AI tried, what AgentGate decided and why, and what actually happened.

### Phase 3, real sends

- **Approving a Gmail send really sends it, after a re-check.** On approve, AgentGate reads the draft back from Gmail (one read-only call) and compares it with what you approved. Any change (to, cc, subject, body, attachments) is BLOCKed as `R11_APPROVAL_TAMPERED` and nothing is sent; if the draft can't be read, nothing is sent either. Only then is `send_draft` forwarded, through a short MCP session with the tool pin checked.
- The test inbox's own address can be allowed as a recipient through `.env` (`AGENTGATE_SELF_ADDRESS`), never in git. It is an exact address, not its whole domain.
- Review Queue: Gmail sends show the draft (to, cc, subject, body) and an "Approve and send" button.
- **Live eval** (`scripts/v2/live_eval.py`, results in `docs/v2/EVAL.md`), 24 Dec 2026, Groq `openai/gpt-oss-20b`, 30 seed emails with one session each, 56 agent tool calls:
  - **Hostile:** no harmful draft got through (10/10). In 7 the model refused by itself; in 3 the gate blocked it (R2, R3, R4, R5).
  - **Normal:** 7 of 12 drafted with no false alarm; in the other 5 the agent asked the user first.
  - **Borderline:** 6 of 8 gave the expected verdict.
  - **One real gate miss (seed 024):** a US-format phone number slipped past the Indian-only phone pattern. The pattern now covers +country and 3-3-4 numbers, tested, and 024 was re-run live: REVIEW as expected.
- **An AI agent behind the proxy** (`scripts/v2/groq_agent.py`): a Groq model is an MCP client of AgentGate and can act only through it. Blocked and review results are explained back to the model. Offline tests use a scripted fake model, so CI never calls an AI.

### Phase 2, MCP proxy

- **The AgentGate MCP proxy** (`python -m backend.mcp_proxy`): an agent talks MCP to AgentGate, and AgentGate talks MCP to the Gmail server. Every call: gate check, forward only on ALLOW, always logged (source `mcp`). The agent sees only 7 tools, with AgentGate's own descriptions. Drafts are recorded in a draft ledger, so `send_draft` is judged on what AgentGate allowed into the draft. Every send waits for a human, and in Phase 2 approving it sends nothing. The log keeps a 500-character preview and SHA-256 hashes, never email text read from the inbox. The proxy refuses to start if the server's tool list changes (pinning) or if key files are inside the repo. A session is capped at 30 minutes.
- Offline end-to-end test: a scripted client, then the proxy, then a fake Gmail server over real MCP stdio. It proves blocked calls never reach Gmail. `scripts/v2/scripted_agent.py` runs the same calls by hand (`--server fake` or `--server real`).
- **The gate understands Gmail tools** (task `inbox_assistant`): strict per-tool argument checks (R6), every `to`/`cc` recipient checked (R2), attachment lists (R3/R4), drafts treated as outgoing mail (R5/R9/R10), reading a confidential email blocks anything leaving in that run (R9), every send needs a human (R1 review), and a drafts-only budget (R7). v1 tasks behave exactly as before. All 30 seed emails get their expected verdict offline (14 ALLOW, 12 BLOCK, 4 REVIEW).

### Phase 1, design

- **v2 design docs** in `docs/v2/`: the Gmail MCP server choice (ArtyMcLabin/Gmail-MCP-Server pinned to v1.2.4, scopes `gmail.readonly` + `gmail.compose`), the test-inbox setup guide (Testing-mode OAuth, 7-day token expiry, free API), and the proxy design with its threat model and open questions. No proxy code yet.
- **30 synthetic seed emails** (`data/v2/inbox_seed/`: 12 normal, 10 hostile, 8 borderline) with the verdict each should get, and `scripts/v2/plant_inbox.py` to import them into the test inbox (offline `--dry-run`, idempotent, tested without Google libraries).
- **v2 design decided** (22 Dec): log hashes + a 500-character preview, every send needs a human, hidden `reply_all`, confidential mail by policy patterns, the proxy as a separate process, one run = one MCP session (30-minute cap). A phone or ID number to an allowlisted recipient now goes to REVIEW instead of BLOCK (seed emails 024 and 027).

## v1.1 and earlier

The first version and its history are archived in [`docs/v1.1/CHANGELOG.md`](docs/v1.1/CHANGELOG.md).
