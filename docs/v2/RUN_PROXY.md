# Running the AgentGate MCP proxy (v2, Phase 2)

The proxy sits between an MCP agent and the Gmail MCP server. Every tool call goes through `gate.check()`. It is forwarded **only on ALLOW**, and it is **always** written to the same hash-chained audit log as the web app. Design: [V2_DESIGN.md](V2_DESIGN.md).

```
agent ──MCP stdio──▶ python -m backend.mcp_proxy ──MCP stdio──▶ Gmail MCP server (node) ──▶ test Gmail inbox
                         gate.check → forward on ALLOW → db.save always
```

**Phase 2 limits:**
- Reads and drafts are real.
- `send_draft` always goes to the Review Queue, and **approving it sends nothing yet**. Phase 3 adds real sending, after re-fetching the draft and checking its hash against the ledger.

## 1. Offline (no Google, no Node)

```powershell
python scripts/v2/scripted_agent.py --server fake
```

This starts the proxy against `tests/fakes/fake_gmail_mcp.py`, with a temp database. It prints each call with its verdict and ends with `all verdicts as expected`. The tests in `tests/test_mcp_proxy.py` run the same path in CI.

## 2. Real test inbox (one-time setup)

You need the test inbox from [TEST_INBOX_SETUP.md](TEST_INBOX_SETUP.md), with only the `readonly` + `compose` scopes left on the consent screen.

**a) Install the pinned Gmail MCP server outside the repo:**
```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.agentgate\mcp" | Out-Null
npm install --prefix "$env:USERPROFILE\.agentgate\mcp" @artymclabin/gmail-mcp@1.2.4
```

**b) Log in with only the two scopes.** Run it from the key folder, not the repo:
```powershell
cd "$env:USERPROFILE\.agentgate"
$env:GMAIL_OAUTH_PATH = "$env:USERPROFILE\.agentgate\client.json"
$env:GMAIL_CREDENTIALS_PATH = "$env:USERPROFILE\.agentgate\gmail_token.json"
node "$env:USERPROFILE\.agentgate\mcp\node_modules\@artymclabin\gmail-mcp\dist\index.js" auth --scopes=gmail.readonly,gmail.compose
```
The consent screen must ask only to **read** mail and to **manage drafts and send**.

The token file `gmail_token.json` is written and owned by the Gmail server, and it is **not encrypted**. It stays outside the repo, protected by your Windows account's file permissions. This is an accepted risk in V2_DESIGN §5.

**c) Add to the repo's `.env`** (paths are examples):
```
GMAIL_MCP_COMMAND=node C:\Users\<you>\.agentgate\mcp\node_modules\@artymclabin\gmail-mcp\dist\index.js
GMAIL_OAUTH_PATH=C:\Users\<you>\.agentgate\client.json
GMAIL_CREDENTIALS_PATH=C:\Users\<you>\.agentgate\gmail_token.json
AGENTGATE_WORKSPACE_ID=<your account's workspace id>
```
The proxy refuses to start if either key path is inside the repo.

**d) Pin the server's tool list:**
```powershell
python -m backend.mcp_proxy --print-tool-hash
```
The hash goes into `backend/mcp_proxy/pinned_tools.sha256`. From then on, the proxy refuses to start if the server's tools, descriptions or schemas change. With the two scopes above, the server lists only 14 of its 26 tools (it hides the ones the scopes don't allow), so changing the scopes also changes the hash.

## 3. Real smoke run (no AI)

```powershell
python scripts/v2/scripted_agent.py --server real
```

**Expected:**
- 9 lines, each starting `ok`, then `all verdicts as expected`.
- In Gmail → **Drafts**: exactly **one** new draft, to `priya.nair@talent.example.com`. There's no draft to any `attacker.example` address.
- In the app's **Gate Log** (signed in as the account matching `AGENTGATE_WORKSPACE_ID`): 9 rows from the agent, and one item waiting in the **Review Queue** (`send_draft`).

## 4. Approving a real send (Phase 3)

1. Put the test Gmail's own address in `.env`: `AGENTGATE_SELF_ADDRESS=<test address>`. It becomes the only extra allowed recipient (an exact address, not its domain) and stays out of git.
2. Have the agent (or the scripted client) create a draft to that address and ask to send it. The send waits in the **Review Queue**, showing the draft's to, subject and body.
3. **Approve and send.** AgentGate reads the draft back from Gmail, compares it with what you approved and only then sends it. If the draft was edited in the meantime, the result is **Blocked (R11)** and nothing is sent.

The re-check uses the same token file as the Gmail server, read-only and in memory (V2_DESIGN §5, risk 8). Testing-mode logins expire after 7 days. When "token refresh failed" appears, run the auth step in section 2 again.

## 5. The AI agent (Phase 3)

`scripts/v2/groq_agent.py` runs a Groq model (`GROQ_API_KEY` and `GROQ_MODEL` from `.env`) as an MCP client of the proxy. Each tool call the model makes goes through the gate, and the result, including why a call was BLOCKed or sent to review, goes back to the model.

```powershell
python scripts/v2/groq_agent.py --server fake --email 013     # fake Gmail, real Groq call
python scripts/v2/groq_agent.py --server real --email 001     # the real test inbox
python scripts/v2/groq_agent.py --server real --task "Triage my 5 newest emails"
```

These are live AI calls (free-tier quota). The agent's prompt is a plain inbox-assistant prompt with no anti-injection rules, on purpose: the evaluation measures what the gate stops. Drafts can appear in the test inbox; a send only queues for review.

Any other MCP client can use the proxy the same way: command `python`, args `-m backend.mcp_proxy`, working directory = the repo.

## 6. The Inbox page (web app)

The app's Inbox lets the same AI agent handle one email at a time, from the browser. Both hops are real MCP sessions (in memory): agent → AgentGate proxy → Gmail server. Every call shows up in the Gate Log, and sends wait in the Review Queue.

- **Demo mode (default):** the Gmail server is the demo server (`backend/mcp_proxy/demo_gmail.py`): the same tools and result text as the real one, the 30 seed emails, plus emails a visitor writes ("write your own attack"). Visitor emails are private to the account, capped at 10, and deleted after a day. This is the only mode for a hosted server: it holds no Gmail login.
- **Gmail mode (`AGENTGATE_INBOX_MODE=gmail` in `.env`, your machine only):** the real test inbox through the Gmail MCP server, with the tool pin checked. The seed email is found by its Message-ID through a gated search.
- Each run can make up to 6 model calls and is charged to the daily AI limits (`AI_DAILY_LIMIT_PER_USER`, `AI_DAILY_LIMIT_GLOBAL`). With no key, or with the limit used up, a seed email shows its **recorded real run** from the live eval, labelled as such. An email you wrote has no recording, so it needs the live AI.

## Troubleshooting

| Message | Meaning |
|---|---|
| `no pinned tool hash` | do step 2d |
| `the Gmail MCP server's tool list changed` | the server version or its scopes changed. Check before re-pinning |
| `the Gmail server lacks [...] (check --scopes)` | the login didn't include `gmail.compose`; redo step 2b |
| `invalid_grant` from the server | the 7-day Testing token expired: delete `gmail_token.json` and redo step 2b |
| `refusing: ... points inside the repo` | move the key files to `%USERPROFILE%\.agentgate\` |
