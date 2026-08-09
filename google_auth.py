"""Multi-account Google OAuth helpers for the home agent MCP server.

Accounts are defined in ``accounts.json`` with a role of either ``readonly``
(user inboxes/calendars) or ``agent_mailbox`` (dedicated agent Gmail that may
send mail). Tokens live under ``tokens/<account_id>.json``.

Google OAuth note (least privilege at the *tool* layer):
  Monitored accounts use ``gmail.modify`` so the agent can apply labels (there is
  no narrower official scope for “labels only on messages”). The MCP server must
  not expose trash/delete/send for those accounts—only the published tools.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import Resource, build

Role = Literal["readonly", "agent_mailbox"]

# Project root = directory containing this module.
PROJECT_ROOT: Path = Path(__file__).resolve().parent

# gmail.modify includes read + label application (and other writes Google does not
# separate). Enforce least privilege by limiting MCP tools, not by a tinier scope.
# mail.google.com is required for IMAP XOAUTH2 so we can set \\Flagged / $Flagged
# (iPhone Mail flags). gmail.modify alone is not always enough for IMAP STORE.
READONLY_SCOPES: list[str] = [
    "https://mail.google.com/",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/calendar.readonly",
]

AGENT_MAILBOX_SCOPES: list[str] = [
    "https://mail.google.com/",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/calendar.readonly",
]

SCOPES_BY_ROLE: dict[str, list[str]] = {
    "readonly": READONLY_SCOPES,
    "agent_mailbox": AGENT_MAILBOX_SCOPES,
}


class GoogleAuthError(RuntimeError):
    """Raised when account configuration or credentials are invalid."""


def project_path(*parts: str) -> Path:
    """Return an absolute path under the project root (or env override)."""
    return PROJECT_ROOT.joinpath(*parts)


def credentials_path() -> Path:
    """Path to the desktop OAuth client secrets file."""
    override = os.environ.get("GOOGLE_CREDENTIALS_PATH")
    if override:
        return Path(override).expanduser().resolve()
    return project_path("credentials.json")


def tokens_dir() -> Path:
    """Directory that holds per-account token JSON files."""
    override = os.environ.get("GOOGLE_TOKENS_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return project_path("tokens")


def accounts_path() -> Path:
    """Path to the accounts registry JSON."""
    override = os.environ.get("GOOGLE_ACCOUNTS_PATH")
    if override:
        return Path(override).expanduser().resolve()
    return project_path("accounts.json")


def token_path(account_id: str) -> Path:
    """Return the token file path for ``account_id``."""
    safe_id = account_id.strip()
    if not safe_id or "/" in safe_id or "\\" in safe_id or ".." in safe_id:
        raise GoogleAuthError(f"Invalid account_id: {account_id!r}")
    return tokens_dir() / f"{safe_id}.json"


def scopes_for_role(role: str) -> list[str]:
    """Return the OAuth scopes configured for a role.

    Args:
        role: Either ``readonly`` or ``agent_mailbox``.

    Returns:
        List of OAuth scope URLs.

    Raises:
        GoogleAuthError: If the role is unknown.
    """
    try:
        return list(SCOPES_BY_ROLE[role])
    except KeyError as error:
        raise GoogleAuthError(
            f"Unknown role {role!r}. Expected one of: {sorted(SCOPES_BY_ROLE)}"
        ) from error


def load_accounts() -> list[dict[str, Any]]:
    """Load the accounts registry from disk.

    Returns:
        List of account dicts with keys ``id``, ``email``, and ``role``.

    Raises:
        GoogleAuthError: If the registry is missing or malformed.
    """
    path = accounts_path()
    if not path.is_file():
        raise GoogleAuthError(
            f"Accounts file not found at {path}. "
            f"Copy accounts.example.json to accounts.json and edit it."
        )
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise GoogleAuthError(f"Invalid JSON in {path}: {error}") from error

    accounts = raw.get("accounts") if isinstance(raw, dict) else None
    if not isinstance(accounts, list) or not accounts:
        raise GoogleAuthError(f"{path} must contain a non-empty 'accounts' list.")

    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for entry in accounts:
        if not isinstance(entry, dict):
            raise GoogleAuthError(f"Each account entry must be an object: {entry!r}")
        account_id = str(entry.get("id", "")).strip()
        email = str(entry.get("email", "")).strip()
        role = str(entry.get("role", "")).strip()
        if not account_id or not email or not role:
            raise GoogleAuthError(
                f"Account entries need id, email, and role. Got: {entry!r}"
            )
        if role not in SCOPES_BY_ROLE:
            raise GoogleAuthError(
                f"Account {account_id!r} has unknown role {role!r}. "
                f"Expected one of: {sorted(SCOPES_BY_ROLE)}"
            )
        if account_id in seen_ids:
            raise GoogleAuthError(f"Duplicate account id {account_id!r} in {path}")
        seen_ids.add(account_id)
        normalized.append({"id": account_id, "email": email, "role": role})
    return normalized


def get_account(account_id: str) -> dict[str, Any]:
    """Return one account record by id.

    Args:
        account_id: Registry id (e.g. ``personal`` or ``agent``).

    Returns:
        Account dict with ``id``, ``email``, and ``role``.

    Raises:
        GoogleAuthError: If the id is not configured.
    """
    for account in load_accounts():
        if account["id"] == account_id:
            return account
    known = [a["id"] for a in load_accounts()]
    raise GoogleAuthError(
        f"Unknown account_id {account_id!r}. Configured accounts: {known}"
    )


def require_role(account_id: str, allowed_roles: set[str] | frozenset[str]) -> dict[str, Any]:
    """Load an account and ensure its role is in ``allowed_roles``.

    Args:
        account_id: Registry id.
        allowed_roles: Roles that may use the calling tool.

    Returns:
        The account dict.

    Raises:
        GoogleAuthError: If the account is missing or has a disallowed role.
    """
    account = get_account(account_id)
    if account["role"] not in allowed_roles:
        raise GoogleAuthError(
            f"Account {account_id!r} has role {account['role']!r}; "
            f"this operation requires one of: {sorted(allowed_roles)}"
        )
    return account


def get_agent_account() -> dict[str, Any]:
    """Return the single configured agent_mailbox account.

    Raises:
        GoogleAuthError: If zero or more than one agent_mailbox accounts exist.
    """
    agents = [a for a in load_accounts() if a["role"] == "agent_mailbox"]
    if len(agents) == 0:
        raise GoogleAuthError(
            "No account with role 'agent_mailbox' in accounts.json. "
            "Add a dedicated agent Gmail address."
        )
    if len(agents) > 1:
        ids = [a["id"] for a in agents]
        raise GoogleAuthError(
            f"Expected exactly one agent_mailbox account; found: {ids}"
        )
    return agents[0]


def get_credentials(account_id: str) -> Credentials:
    """Load and refresh OAuth credentials for ``account_id``.

    Args:
        account_id: Registry id matching a file under ``tokens/``.

    Returns:
        Valid Google OAuth credentials.

    Raises:
        GoogleAuthError: If the token is missing or cannot be refreshed.
    """
    account = get_account(account_id)
    path = token_path(account_id)
    if not path.is_file():
        raise GoogleAuthError(
            f"No token for account {account_id!r} at {path}. "
            f"Run: python auth_google_account.py --account {account_id} "
            f"--role {account['role']}"
        )

    creds = Credentials.from_authorized_user_file(
        str(path), scopes_for_role(account["role"])
    )
    if creds.valid:
        return creds

    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        path.write_text(creds.to_json(), encoding="utf-8")
        return creds

    raise GoogleAuthError(
        f"Credentials for {account_id!r} are invalid and cannot be refreshed. "
        f"Re-run: python auth_google_account.py --account {account_id} "
        f"--role {account['role']}"
    )


def run_oauth_flow(account_id: str, role: str) -> Path:
    """Interactive browser OAuth; write token to ``tokens/<account_id>.json``.

    Args:
        account_id: Id used for the token filename and registry lookup.
        role: ``readonly`` or ``agent_mailbox`` (selects scopes).

    Returns:
        Path to the written token file.

    Raises:
        GoogleAuthError: If client secrets are missing or the role is invalid.
    """
    scopes = scopes_for_role(role)
    client_secrets = credentials_path()
    if not client_secrets.is_file():
        raise GoogleAuthError(
            f"OAuth client secrets not found at {client_secrets}. "
            "Download a Desktop client credentials.json from Google Cloud Console."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(client_secrets), scopes)
    # local server flow opens a browser for consent
    creds = flow.run_local_server(port=0)

    out_dir = tokens_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = token_path(account_id)
    out_path.write_text(creds.to_json(), encoding="utf-8")
    return out_path


def gmail_service(account_id: str) -> Resource:
    """Build an authenticated Gmail API client for ``account_id``."""
    creds = get_credentials(account_id)
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def calendar_service(account_id: str) -> Resource:
    """Build an authenticated Calendar API client for ``account_id``."""
    creds = get_credentials(account_id)
    return build("calendar", "v3", credentials=creds, cache_discovery=False)
