# Home Agent Google Setup Guide

This guide walks through the four steps needed to connect `home_agent` to Gmail and Google Calendar through the FastMCP server.

**What you will end up with**

| Role | Example account | Capabilities |
|------|-----------------|--------------|
| User inboxes / calendars | `personal`, `work`, `family` | **Read-only** mail and calendars |
| Agent mailbox | `agent` | **Read + send** from one dedicated Gmail address |

**Project folder** (adjust if yours differs):

```text
/Users/markbaggett/Documents/home_agent
```

Use the project virtualenv for all Python commands:

```bash
cd /Users/markbaggett/Documents/home_agent
.venv/bin/python --version
```

---

## Step 1 — Google Cloud: APIs, OAuth consent, and `credentials.json`

You create one Google Cloud project and one **Desktop** OAuth client. That client is shared by all accounts; each Gmail identity later gets its own token file under `tokens/`.

### 1.1 Open Google Cloud Console and create a project

1. Open [https://console.cloud.google.com/](https://console.cloud.google.com/).
2. Sign in with a Google account you control (any account is fine for project ownership).
3. In the top bar, click the **project picker** (it may say “Select a project”).
4. Click **New Project**.
5. Set:
   - **Project name:** e.g. `home-agent`
   - **Organization / Location:** leave default unless you use Workspace.
6. Click **Create**.
7. When creation finishes, select that project in the project picker so the top bar shows `home-agent`.

Direct link (after you have a project selected, replace `PROJECT_ID` if needed):  
[https://console.cloud.google.com/welcome](https://console.cloud.google.com/welcome)

### 1.2 Enable the Gmail API

1. Open [https://console.cloud.google.com/apis/library/gmail.googleapis.com](https://console.cloud.google.com/apis/library/gmail.googleapis.com).
2. Confirm the correct project is selected (top bar).
3. Click **Enable**.
4. Wait until the page shows the API is enabled.

### 1.3 Enable the Google Calendar API

1. Open [https://console.cloud.google.com/apis/library/calendar-json.googleapis.com](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com).
2. Confirm the correct project is selected.
3. Click **Enable**.

You can also enable both from the library search:  
[https://console.cloud.google.com/apis/library](https://console.cloud.google.com/apis/library)  
Search for **Gmail API** and **Google Calendar API**, open each, click **Enable**.

### 1.4 Configure the OAuth consent screen

1. Open [https://console.cloud.google.com/auth/overview](https://console.cloud.google.com/auth/overview)  
   (or: **APIs & Services** → **OAuth consent screen** / **Google Auth Platform**).
2. If prompted to get started:
   - **App name:** e.g. `Home Agent`
   - **User support email:** your email
   - **Audience:** choose **External** (normal for personal Gmail).  
     Use **Internal** only if this is a Google Workspace org and every account is in that org.
   - **Contact email:** your email
3. Accept any required terms and click **Create** / **Save**.
4. Set the app to **Testing** (default for new apps is fine). In Testing mode only **test users** you add can authorize.
5. Under **Audience** / **Test users**:
   - Click **Add users**
   - Add every Gmail address you will authorize, including the agent’s dedicated address  
     Example:
     - `you@gmail.com`
     - `you@work.example`
     - `home-agent@gmail.com`
   - Save.

**Scopes to declare** (Auth Platform → **Data Access** / **Scopes** → **Add or remove scopes**):

Manually add if they are not listed:

```text
https://mail.google.com/
https://www.googleapis.com/auth/gmail.modify
https://www.googleapis.com/auth/gmail.send
https://www.googleapis.com/auth/calendar.readonly
```

| Scope | Used for |
|-------|----------|
| `mail.google.com` | IMAP XOAUTH2 so tools can set **iPhone Mail Flag** (`\Flagged` / `$Flagged`) |
| `gmail.modify` | Read mail + apply HomeAgent labels via Gmail API |
| `gmail.send` | Send mail (**agent account only** in our tools) |
| `calendar.readonly` | Read calendars |

After changing scopes, re-run `auth_google_account.py` for **each** account so tokens pick up IMAP + modify.

Click **Update** / **Save** after adding scopes.

> **Note:** `gmail.send` and `gmail.readonly` are sensitive. In **Testing** mode, test users can still consent without full Google verification. Do not publish the app unless you intend to go through verification.

### 1.5 Create a Desktop OAuth client and download `credentials.json`

1. Open [https://console.cloud.google.com/auth/clients](https://console.cloud.google.com/auth/clients)  
   (or: **APIs & Services** → **Credentials**).
2. Click **+ Create client** (or **Create credentials** → **OAuth client ID**).
3. **Application type:** select **Desktop app**.
4. **Name:** e.g. `Home Agent Desktop`.
5. Click **Create**.
6. In the confirmation dialog (or the client’s detail page), click **Download JSON**.
7. Save the file into the project root and rename it exactly:

```text
/Users/markbaggett/Documents/home_agent/credentials.json
```

Example shape (values will differ):

```json
{
  "installed": {
    "client_id": "123456789-abcdefg.apps.googleusercontent.com",
    "project_id": "home-agent",
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token",
    "client_secret": "GOCSPX-xxxxxxxx",
    "redirect_uris": ["http://localhost"]
  }
}
```

**Do not commit this file.** It is listed in `.gitignore`.

### 1.6 Create the agent’s dedicated Gmail address

The agent needs its **own** mailbox (not one of your personal inboxes):

1. Create a free Gmail account at [https://accounts.google.com/signup](https://accounts.google.com/signup), **or** create a user in Google Workspace.
2. Example address: `home-agent@gmail.com`.
3. Add that address as a **test user** on the OAuth consent screen (step 1.4).
4. You will sign in as this address when you run the agent auth command in Step 3.

---

## Step 2 — Configure `accounts.json`

This file tells the MCP server which account ids exist and which role each has.

### 2.1 Copy the example

```bash
cd /Users/markbaggett/Documents/home_agent
cp accounts.example.json accounts.json
```

### 2.2 Edit `accounts.json`

Open `accounts.json` in your editor and replace the placeholder emails with real ones.

**Example** (three read-only user accounts + one agent mailbox):

```json
{
  "accounts": [
    {
      "id": "personal",
      "email": "you@gmail.com",
      "role": "readonly"
    },
    {
      "id": "work",
      "email": "you@company.com",
      "role": "readonly"
    },
    {
      "id": "family",
      "email": "family@gmail.com",
      "role": "readonly"
    },
    {
      "id": "agent",
      "email": "home-agent@gmail.com",
      "role": "agent_mailbox"
    }
  ]
}
```

### 2.3 Field rules

| Field | Meaning |
|-------|---------|
| `id` | Short name the agent uses (`account_id` in tools). Also becomes `tokens/<id>.json`. |
| `email` | Human-readable address (used as the From address for `send_email` on the agent). |
| `role` | `readonly` or `agent_mailbox` only |

Rules enforced by the code:

- You need **exactly one** account with `"role": "agent_mailbox"`.
- User inboxes use `"role": "readonly"` (no send capability even if someone misconfigures tools).
- `id` values must be unique and simple (e.g. `personal`, `work`, `agent`).

Optional env overrides (see `.env.example`):

```bash
# optional
export GOOGLE_CREDENTIALS_PATH=/Users/markbaggett/Documents/home_agent/credentials.json
export GOOGLE_TOKENS_DIR=/Users/markbaggett/Documents/home_agent/tokens
export GOOGLE_ACCOUNTS_PATH=/Users/markbaggett/Documents/home_agent/accounts.json
```

---

## Step 3 — Authorize each Google account (browser OAuth)

For each row in `accounts.json`, run a one-time consent flow. That creates `tokens/<id>.json` with a refresh token.

### 3.1 Prerequisites checklist

- [ ] `credentials.json` is in the project root (Step 1.5)
- [ ] `accounts.json` exists and is edited (Step 2)
- [ ] Each Gmail address is listed as an OAuth **test user** (Step 1.4)
- [ ] Gmail API and Calendar API are enabled (Steps 1.2–1.3)

### 3.2 Authorize a read-only user account

**Example — personal inbox:**

```bash
cd /Users/markbaggett/Documents/home_agent
.venv/bin/python auth_google_account.py --account personal --role readonly
```

**Click-by-click in the browser**

1. A browser window opens to Google’s sign-in / consent page  
   (URL host is typically `accounts.google.com`).
2. Choose the Google account that matches `personal` in `accounts.json`  
   (e.g. `you@gmail.com`). **Do not** pick the agent account here.
3. If you see **Google hasn’t verified this app**:
   - Click **Advanced**
   - Click **Go to Home Agent (unsafe)** (wording varies; it is expected in Testing mode)
4. Review the requested permissions (read Gmail, read Calendar).
5. Click **Continue** / **Allow**.
6. You should see a success page such as “The authentication flow has completed.”
7. Return to the terminal. You should see something like:

```text
Saved credentials to /Users/markbaggett/Documents/home_agent/tokens/personal.json
```

Repeat for other readonly accounts:

```bash
.venv/bin/python auth_google_account.py --account work --role readonly
.venv/bin/python auth_google_account.py --account family --role readonly
```

Each time, sign in as **that** account’s email.

### 3.3 Authorize the agent mailbox (send + read)

```bash
cd /Users/markbaggett/Documents/home_agent
.venv/bin/python auth_google_account.py --account agent --role agent_mailbox
```

**Click-by-click**

1. Browser opens again.
2. Sign in as the **dedicated agent** address (e.g. `home-agent@gmail.com`).
3. Accept the unverified-app warning if shown (Advanced → continue).
4. Allow scopes including **send email** (and read mail / calendar as configured).
5. Terminal should print:

```text
Saved credentials to /Users/markbaggett/Documents/home_agent/tokens/agent.json
```

### 3.4 Confirm token files

```bash
ls -la tokens/
```

Expected example:

```text
tokens/personal.json
tokens/work.json
tokens/family.json
tokens/agent.json
```

**Do not commit the `tokens/` directory.**

### 3.5 Re-auth if something breaks

If a token is revoked or expired without a refresh token:

```bash
.venv/bin/python auth_google_account.py --account personal --role readonly
```

Use the same `--account` / `--role` pair as in `accounts.json`.

---

## Step 4 — Run the MCP server and the agent

You need **two terminals**. Ollama should already be running with your model (e.g. `qwen3.6:35b-mlx`).

### 4.1 (Optional) Environment file

```bash
cd /Users/markbaggett/Documents/home_agent
cp .env.example .env
```

Default contents are enough for local use:

```bash
MCP_URL=http://127.0.0.1:8765/mcp
```

### 4.2 Terminal A — start the FastMCP Google tools server

```bash
cd /Users/markbaggett/Documents/home_agent
.venv/bin/python google_mcp_server.py
```

Expected output (similar to):

```text
Starting home-google-tools MCP on http://127.0.0.1:8765/mcp
```

Leave this process running. The MCP endpoint is:

```text
http://127.0.0.1:8765/mcp
```

Bound to **localhost only** so it is not exposed on your LAN by default.

### 4.3 Terminal B — start the home agent

```bash
cd /Users/markbaggett/Documents/home_agent
.venv/bin/python home_agent.py
```

Or pin the model explicitly:

```bash
.venv/bin/python home_agent.py qwen3.6:35b-mlx
```

Expected startup (tool list may vary slightly):

```text
Home agent ready (model=qwen3.6:35b-mlx).
MCP: http://127.0.0.1:8765/mcp
Tools: ['agent_get_email', 'agent_search_emails', 'get_email', 'get_event',
        'list_accounts', 'list_calendars', 'list_events', 'list_labels',
        'search_emails', 'send_email', 'sha256_hash']
Type 'quit' / 'exit' / 'q' to stop.

You:
```

If you see a connection error, Terminal A is not running or the port is wrong.

### 4.4 Example prompts to smoke-test

At the `You:` prompt, try:

**List accounts**

```text
List my configured Google accounts and their roles.
```

The model should call `list_accounts`.

**Read-only mail**

```text
Search the personal account for unread mail from the last 7 days and summarize subjects.
```

Expect tools like `search_emails` with `account_id="personal"`.

**Calendar**

```text
What is on my personal calendar for the next 7 days? Use ISO times.
```

Expect `list_events` with `account_id="personal"` and `time_min` / `time_max`.

**Agent mailbox send**

```text
Send an email from the agent mailbox to you@gmail.com with subject "Home agent test"
and body "Hello from the home agent."
```

Expect `send_email` only (never send-from `personal` / `work`).

**Agent mailbox receive**

```text
Check the agent mailbox for recent messages.
```

Expect `agent_search_emails`.

**Quit**

```text
quit
```

### 4.5 Process diagram

```text
Terminal A                         Terminal B
──────────                         ──────────
google_mcp_server.py               home_agent.py
      │                                  │
      │  streamable HTTP                 │
      │◄──── MCPConnection ──────────────┤
      │   http://127.0.0.1:8765/mcp      │
      │                                  │
      ▼                                  ▼
 Gmail / Calendar APIs              Ollama (qwen3.6:35b-mlx)
 (tokens/*.json)
```

---

## Quick reference

| Step | Goal | Key files / URLs |
|------|------|------------------|
| 1 | GCP project, APIs, OAuth client | [Cloud Console](https://console.cloud.google.com/), [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com), [Calendar API](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com), [OAuth clients](https://console.cloud.google.com/auth/clients) → `credentials.json` |
| 2 | Account registry | `accounts.json` (from `accounts.example.json`) |
| 3 | Per-account tokens | `auth_google_account.py` → `tokens/<id>.json` |
| 4 | Run stack | `google_mcp_server.py` then `home_agent.py` |

### Useful commands

```bash
# install / refresh deps
cd /Users/markbaggett/Documents/home_agent
uv pip install -r requirements.txt --python .venv/bin/python

# authorize (examples)
.venv/bin/python auth_google_account.py --account personal --role readonly
.venv/bin/python auth_google_account.py --account agent --role agent_mailbox

# run
.venv/bin/python google_mcp_server.py          # terminal A
.venv/bin/python home_agent.py                  # terminal B
```

### Security reminders

- Keep `credentials.json`, `tokens/`, `accounts.json`, and `.env` off git (see `.gitignore`).
- User accounts are intentionally **read-only** in code and OAuth scopes for `readonly` role.
- Only the `agent_mailbox` role requests `gmail.send`.
- MCP listens on `127.0.0.1` only.

### Troubleshooting

| Symptom | What to check |
|---------|----------------|
| `credentials.json` not found | File must be in project root or set `GOOGLE_CREDENTIALS_PATH`. |
| `Access blocked` / not a test user | Add that Gmail to OAuth consent **Test users**. |
| `Accounts file not found` | Copy/edit `accounts.json` (Step 2). |
| `No token for account` | Re-run Step 3 for that `--account` / `--role`. |
| Agent cannot connect to MCP | Start `google_mcp_server.py` first; confirm `MCP_URL=http://127.0.0.1:8765/mcp`. |
| Send works from wrong identity | Only `send_email` / agent tools use the agent token; check `accounts.json` has one `agent_mailbox`. |
| Ollama / model errors | Confirm `ollama run qwen3.6:35b-mlx` works; use a tool-capable model. |
