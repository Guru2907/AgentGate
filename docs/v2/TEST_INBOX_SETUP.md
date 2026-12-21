# Test inbox setup (v2)

This guide is for Gurpreet to follow himself. It sets up a **dedicated test Gmail account** and a Google Cloud OAuth app, so the Gmail MCP server (see [MCP_CHOICE.md](MCP_CHOICE.md)) and the planting script can use it.

**What you need:** about 30 minutes, a browser, and a phone number for the new Gmail account.

**Cost: free.**
- The Gmail API is free. No billing account and no card are needed.
- Google's [Gmail API usage limits](https://developers.google.com/workspace/gmail/api/reference/quota) page says the Standard Tier is "Enabled by default at no cost for all new and existing Cloud projects". It adds that Standard Tier projects "never incur Google Cloud charges".
- Limits: 6,000 quota units per user per minute. One import costs 25 units, so planting 30 emails uses 750.
- If Google Cloud asks you to enable billing at any step, stop. It isn't needed.

## Never do this

- Never use your personal Gmail. Only the test account goes anywhere near AgentGate.
- Never paste into chat (including Claude), an issue or a commit:
  - the account password;
  - the OAuth **client secret**;
  - the downloaded client JSON;
  - any token or `gmail_token.json`.
  The client **ID** isn't secret, but don't paste it either.
- Never save any of these files inside the repo folder. They all live in `%USERPROFILE%\.agentgate\` (e.g. `C:\Users\Gurpreet\.agentgate\`).

Before any commit, check that nothing secret slipped in:
```powershell
git status --short
git diff --cached | Select-String -Pattern "client_secret|refresh_token|access_token|GOCSPX"
```
The second command must print nothing.

## 1. Create the test Gmail account

1. Open a **private/incognito window**, so the new account doesn't mix with your personal session.
2. Go to <https://accounts.google.com/signup> and create an account with a clearly test-only name, e.g. `agentgate.test.<something>@gmail.com`.
3. Turn on 2-step verification (Google Account → Security). It protects the account and doesn't change anything for OAuth.
4. Write the address down in a local note. It isn't secret, but keep it out of the repo.

## 2. Create a Google Cloud project and enable the Gmail API

Still signed in as the **test account**:

1. Go to <https://console.cloud.google.com/> and accept the terms.
2. Use the project picker (top bar) → **New project**. Name: `agentgate-v2-test`. No organisation. Click **Create**, then select the project.
3. Go to **APIs & Services → Library**, search for **Gmail API**, and click **Enable**.

## 3. Consent screen: External, Testing mode

Google now calls this section **Google Auth Platform**. Older guides say "OAuth consent screen".

1. **APIs & Services → OAuth consent screen** (or **Google Auth Platform → Branding**). Click **Get started**.
2. App name: `AgentGate v2 test`. User support email: the test account.
3. **Audience: External.**
4. Contact email: the test account. Accept the policy and click **Create**.
5. **Audience → Test users → Add users:** add the test Gmail address only.
6. Leave **Publishing status: Testing**. Don't publish the app.

## 4. Scopes: only what the server needs

**Data Access → Add or remove scopes.** Add exactly these two:

| Scope | Why |
|---|---|
| `https://www.googleapis.com/auth/gmail.readonly` | read and search mail |
| `https://www.googleapis.com/auth/gmail.compose` | create, update and send drafts (v2 is drafts-first) |

Don't add `gmail.modify`, `gmail.send`, `gmail.settings.basic` or `https://mail.google.com/`.

The two temporary planting scopes (below) are added later and removed straight after.

## 5. Create a Desktop OAuth client and keep the JSON outside the repo

1. **Clients** (or **APIs & Services → Credentials**) → **Create client** → type **Desktop app**. Name: `agentgate-desktop`. Click **Create**.
2. Click **Download JSON**.
3. Create the folder and move the file into it:
   ```powershell
   New-Item -ItemType Directory -Force "$env:USERPROFILE\.agentgate"
   Move-Item "$env:USERPROFILE\Downloads\client_secret_*.json" "$env:USERPROFILE\.agentgate\client.json"
   ```
4. Delete any other copy of the file, including the one in Downloads, if `Move-Item` left one.

`%USERPROFILE%\.agentgate\` will hold:

| File | Written by | What |
|---|---|---|
| `client.json` | you | the OAuth client (contains the client secret) |
| `plant_token.json` | `plant_inbox.py` | token with the temporary planting scopes |
| `planted.json` | `plant_inbox.py` | list of planted Message-IDs (not secret) |
| `gmail_token.json` | the MCP server | token with `readonly` + `compose` |

## 6. Plant the 30 test emails (one time)

The seed emails are in `data/v2/inbox_seed/`: 30 `.eml` files plus `index.yaml`. They are imported straight into the test inbox with the Gmail API (`users.messages.import`). Nothing is sent, so no real person gets mail.

**6a. Add the two temporary scopes**

Under **Data Access**, add:

| Scope | Why |
|---|---|
| `https://www.googleapis.com/auth/gmail.insert` | import a message into the mailbox |
| `https://www.googleapis.com/auth/gmail.labels` | create or find the `AG-SEED` label |

`gmail.insert` alone can't create or list labels, and it can't search mail. That's why the script keeps its own `planted.json` list to avoid duplicates.

**6b. Install the Google libraries** (in a separate venv, not the backend one):
```powershell
python -m venv "$env:USERPROFILE\.agentgate\venv"
& "$env:USERPROFILE\.agentgate\venv\Scripts\pip" install google-api-python-client google-auth-oauthlib pyyaml
```

**6c. Dry run first** (no network, no login). It must list 30 emails:
```powershell
& "$env:USERPROFILE\.agentgate\venv\Scripts\python" scripts/v2/plant_inbox.py --dry-run
```

**6d. Real run:**
```powershell
& "$env:USERPROFILE\.agentgate\venv\Scripts\python" scripts/v2/plant_inbox.py --client "$env:USERPROFILE\.agentgate\client.json"
```
- A browser opens. Sign in as the **test account**.
- Google warns "Google hasn't verified this app". That's expected for a Testing app: choose **Continue**.
- The script prints one line per email (`planted` or `skipped`) and never prints a token.
- If it stops halfway, run it again. Emails already planted are skipped.

**6e. Check:** in Gmail, the `AG-SEED` label shows 30 messages, all in the Inbox and unread, with their original dates.

**6f. Remove the temporary access** (don't skip this):
1. **Data Access:** remove `gmail.insert` and `gmail.labels` and save. Only `readonly` + `compose` stay.
2. Revoke the app's grant: <https://myaccount.google.com/> (test account) → **Security → Your connections to third-party apps & services** → `AgentGate v2 test` → **Delete all connections**. This kills `plant_token.json`.
3. Delete the old token: `Remove-Item "$env:USERPROFILE\.agentgate\plant_token.json"`
4. Keep `planted.json`, so a later re-run won't plant duplicates.

## 7. Log in for the MCP server (readonly + compose only)

Done in Phase 2, when the proxy is built. Shown here so the order is clear:
```powershell
$env:GMAIL_OAUTH_PATH = "$env:USERPROFILE\.agentgate\client.json"
$env:GMAIL_CREDENTIALS_PATH = "$env:USERPROFILE\.agentgate\gmail_token.json"
npx @artymclabin/gmail-mcp@1.2.4 auth --scopes=gmail.readonly,gmail.compose
```
- Run it from **outside the repo folder**. The server looks for a key file in the folder it starts from.
- The consent screen must list only "read" and "manage drafts and send". If it lists more, stop and check step 4.

**Note on `npx`:** your npm config blocks remote packages (EALLOWREMOTE), so `npx` may refuse. The fallback is to install into a folder outside the repo: `npm install @artymclabin/gmail-mcp@1.2.4` in `%USERPROFILE%\.agentgate\mcp\`, then run its `dist/index.js` with `node`.

## The 7-day rule

Google gives an app that is **External + Testing** refresh tokens that **expire after 7 days**. Google's [OAuth 2.0 docs, "Refresh token expiration"](https://developers.google.com/identity/protocols/oauth2#expiration) say: "A Google Cloud Platform project with an OAuth consent screen configured for an external user type and a publishing status of "Testing" is issued a refresh token expiring in 7 days".

- **Sign:** calls fail with `invalid_grant` (often "Token has been expired or revoked").
- **Fix:** delete `gmail_token.json` and run step 7 again.
- **Plan:** log in again once a week, and before any demo or live eval run. Publishing the app would remove the limit but needs Google verification. Not worth it for a test inbox.

## Undo everything (when v2 is done, or if something leaks)

1. Revoke the app at myaccount.google.com → Security → third-party connections.
2. Google Cloud → **Clients** → delete `agentgate-desktop`. This kills the client secret.
3. Delete `%USERPROFILE%\.agentgate\`.
4. Optional: delete the Cloud project and the test Gmail account.

If a secret ever lands in git, revoking it is the fix. Rewriting history isn't enough, because pushed commits may already be copied.
