"""Code-level security controls for outbound mail and controller commands.

Enforced in the MCP server (not only prompts):

- ``send_email`` may only address monitored / allowlisted recipients.
- Outbound agent mail carries a subject token ``[HA-xxxxxxxx]``.
- Controller commands are accepted only as **replies** that include a
  **non-expired** subject token (7-day TTL).
"""

from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path
from typing import Any

from google_auth import PROJECT_ROOT, GoogleAuthError, load_accounts

# Subject token: [HA-a1b2c3d4]
TOKEN_PATTERN = re.compile(r"\[HA-([A-Fa-f0-9]{8})\]", re.IGNORECASE)
TOKEN_TTL = timedelta(days=7)
STATE_PATH_ENV = "HOME_AGENT_STATE_PATH"


def state_path() -> Path:
    """Path to agent_state.json (shared with home_agent)."""
    import os

    override = os.environ.get(STATE_PATH_ENV)
    if override:
        return Path(override).expanduser().resolve()
    return PROJECT_ROOT / "agent_state.json"


def utc_now() -> datetime:
    """Timezone-aware UTC now."""
    return datetime.now(timezone.utc)


def parse_iso(ts: str) -> datetime | None:
    """Parse an ISO-8601 timestamp to aware UTC datetime."""
    if not ts:
        return None
    try:
        cleaned = ts.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def default_security_state() -> dict[str, Any]:
    """Subset of agent state used for tokens (merged into full state file)."""
    return {
        "last_poll_at": None,
        "notified_message_ids": [],
        "daily_summary_date": None,
        "processed_controller_message_ids": [],
        "open_calendar_items": [],
        "done_calendar_event_ids": [],
        "subject_tokens": {},
    }


def load_agent_state() -> dict[str, Any]:
    """Load full agent state from disk."""
    path = state_path()
    base = default_security_state()
    if not path.is_file():
        return base
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return base
    if not isinstance(raw, dict):
        return base
    base.update(raw)
    if not isinstance(base.get("subject_tokens"), dict):
        base["subject_tokens"] = {}
    return base


def save_agent_state(state: dict[str, Any]) -> None:
    """Atomically write agent state."""
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    merged = default_security_state()
    if isinstance(state, dict):
        merged.update(state)
    if not isinstance(merged.get("subject_tokens"), dict):
        merged["subject_tokens"] = {}
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(merged, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def normalize_email(addr: str) -> str:
    """Return lowercased bare email from a header-style address."""
    _name, email = parseaddr(addr.strip())
    email = (email or addr).strip().lower()
    # strip surrounding angle brackets if parseaddr missed
    email = email.strip("<>").strip()
    return email


def split_address_list(value: str | None) -> list[str]:
    """Split a To/Cc string into individual normalized emails."""
    if not value or not str(value).strip():
        return []
    parts: list[str] = []
    for chunk in str(value).split(","):
        email = normalize_email(chunk)
        if email and "@" in email:
            parts.append(email)
    return parts


def load_accounts_config() -> dict[str, Any]:
    """Load raw accounts.json object."""
    from google_auth import accounts_path

    path = accounts_path()
    if not path.is_file():
        raise GoogleAuthError(f"Accounts file not found at {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise GoogleAuthError(f"Invalid JSON in {path}: {error}") from error
    if not isinstance(raw, dict):
        raise GoogleAuthError(f"{path} must be a JSON object")
    return raw


def load_controllers() -> list[str]:
    """Controller emails allowed to issue commands (from accounts.json)."""
    raw = load_accounts_config()
    controllers = raw.get("controllers")
    if isinstance(controllers, list) and controllers:
        return sorted({normalize_email(str(c)) for c in controllers if str(c).strip()})
    # Fallback: all non-agent account emails are controllers.
    return sorted(
        {
            normalize_email(a["email"])
            for a in load_accounts()
            if a.get("role") != "agent_mailbox"
        }
    )


def allowed_send_recipients() -> set[str]:
    """Emails the agent may send to (monitored accounts + controllers).

    Excludes the agent mailbox itself. Enforced in ``send_email``.
    """
    allowed: set[str] = set()
    for account in load_accounts():
        if account.get("role") == "agent_mailbox":
            continue
        allowed.add(normalize_email(account["email"]))
    for controller in load_controllers():
        allowed.add(controller)
    return allowed


def assert_send_recipients_allowed(to: str, cc: str | None = None) -> list[str]:
    """Raise GoogleAuthError if any To/Cc address is outside the allowlist.

    Returns:
        Normalized list of all destination addresses.
    """
    allowed = allowed_send_recipients()
    destinations = split_address_list(to) + split_address_list(cc)
    if not destinations:
        raise GoogleAuthError("send_email requires at least one To address")
    blocked = sorted({d for d in destinations if d not in allowed})
    if blocked:
        raise GoogleAuthError(
            "send_email blocked: recipient(s) not in monitored/controller allowlist: "
            f"{blocked}. Allowed: {sorted(allowed)}"
        )
    return destinations


def generate_token_id() -> str:
    """Return a new 8-hex-char token id (without brackets)."""
    return secrets.token_hex(4)


def format_token(token_id: str) -> str:
    """Format token id as subject marker."""
    return f"[HA-{token_id.lower()}]"


def extract_tokens_from_subject(subject: str) -> list[str]:
    """Return token ids found in a subject string."""
    return [m.group(1).lower() for m in TOKEN_PATTERN.finditer(subject or "")]


def ensure_subject_token(subject: str) -> tuple[str, str]:
    """Ensure subject contains a token; register a new one if missing.

    Returns:
        (final_subject, token_id)
    """
    existing = extract_tokens_from_subject(subject)
    state = load_agent_state()
    tokens: dict[str, Any] = dict(state.get("subject_tokens") or {})
    now = utc_now()

    if existing:
        token_id = existing[0]
        # Refresh metadata if unknown (e.g. manual subject); still bind expiry from first seen.
        if token_id not in tokens:
            tokens[token_id] = {
                "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "expires_at": (now + TOKEN_TTL).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            state["subject_tokens"] = tokens
            save_agent_state(state)
        return subject.strip(), token_id

    token_id = generate_token_id()
    marker = format_token(token_id)
    base = (subject or "").strip() or "Home Agent message"
    final_subject = f"{base} {marker}"
    tokens[token_id] = {
        "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": (now + TOKEN_TTL).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    # Prune expired tokens opportunistically
    tokens = _prune_tokens(tokens, now)
    state["subject_tokens"] = tokens
    save_agent_state(state)
    return final_subject, token_id


def bind_token_to_outbound(
    token_id: str,
    *,
    message_id: str | None,
    thread_id: str | None,
    subject: str,
    recipients: list[str],
) -> None:
    """Attach outbound message ids to a registered token."""
    state = load_agent_state()
    tokens: dict[str, Any] = dict(state.get("subject_tokens") or {})
    entry = dict(tokens.get(token_id) or {})
    now = utc_now()
    entry.setdefault("created_at", now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    entry.setdefault(
        "expires_at", (now + TOKEN_TTL).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    entry["subject"] = subject
    entry["recipients"] = recipients
    if message_id:
        entry["outbound_message_id"] = message_id
    if thread_id:
        entry["thread_id"] = thread_id
    tokens[token_id] = entry
    state["subject_tokens"] = _prune_tokens(tokens, now)
    save_agent_state(state)


def _prune_tokens(tokens: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Drop tokens expired more than 30 days ago (keep recent expired for audit)."""
    kept: dict[str, Any] = {}
    for token_id, meta in tokens.items():
        if not isinstance(meta, dict):
            continue
        exp = parse_iso(str(meta.get("expires_at") or ""))
        if exp is None:
            kept[token_id] = meta
            continue
        if exp + timedelta(days=30) < now:
            continue
        kept[token_id] = meta
    # Cap size
    if len(kept) > 500:
        items = sorted(
            kept.items(),
            key=lambda kv: str((kv[1] or {}).get("created_at") or ""),
        )
        kept = dict(items[-500:])
    return kept


def token_status(token_id: str) -> dict[str, Any]:
    """Return validity info for a token id."""
    state = load_agent_state()
    tokens = state.get("subject_tokens") or {}
    meta = tokens.get(token_id.lower())
    now = utc_now()
    if not isinstance(meta, dict):
        return {
            "token_id": token_id.lower(),
            "valid": False,
            "reason": "unknown_token",
        }
    exp = parse_iso(str(meta.get("expires_at") or ""))
    if exp is None:
        return {
            "token_id": token_id.lower(),
            "valid": False,
            "reason": "malformed_expiry",
            "meta": meta,
        }
    if now > exp:
        return {
            "token_id": token_id.lower(),
            "valid": False,
            "reason": "expired",
            "expires_at": meta.get("expires_at"),
            "meta": meta,
        }
    return {
        "token_id": token_id.lower(),
        "valid": True,
        "reason": "ok",
        "expires_at": meta.get("expires_at"),
        "meta": meta,
    }


def is_controller_address(from_header: str) -> bool:
    """True if From normalizes to a configured controller."""
    email = normalize_email(from_header)
    return email in set(load_controllers())


def message_is_reply(headers: dict[str, str], subject: str) -> bool:
    """True if headers/subject indicate a reply to prior mail."""
    if headers.get("in-reply-to", "").strip():
        return True
    if headers.get("references", "").strip():
        return True
    subj = (subject or "").strip()
    if re.match(r"^(re|aw|sv|antw|rif)\s*:", subj, re.IGNORECASE):
        return True
    return False


def validate_controller_inbound(
    *,
    from_header: str,
    subject: str,
    headers: dict[str, str],
) -> dict[str, Any]:
    """Validate a candidate controller message (code enforcement).

    Accept only if:
    - From is a configured controller
    - Message is a reply
    - Subject contains a known, non-expired ``[HA-xxxxxxxx]`` token

    Returns a dict with ``accepted`` bool and details. Never raises for policy fails.
    """
    from_email = normalize_email(from_header)
    if not is_controller_address(from_header):
        return {
            "accepted": False,
            "reason": "not_controller",
            "from": from_email,
            "action": "ignore_silent",
        }
    if not message_is_reply(headers, subject):
        return {
            "accepted": False,
            "reason": "not_a_reply",
            "from": from_email,
            "subject": subject,
            "action": "ignore_silent",
        }
    token_ids = extract_tokens_from_subject(subject)
    if not token_ids:
        return {
            "accepted": False,
            "reason": "missing_subject_token",
            "from": from_email,
            "subject": subject,
            "action": "ignore_silent",
        }
    # Prefer first valid token; if all expired, report expired.
    statuses = [token_status(tid) for tid in token_ids]
    valid = next((s for s in statuses if s.get("valid")), None)
    if valid:
        return {
            "accepted": True,
            "reason": "ok",
            "from": from_email,
            "subject": subject,
            "token_id": valid["token_id"],
            "token": valid,
            "action": "process",
        }
    # Expired or unknown
    if any(s.get("reason") == "expired" for s in statuses):
        return {
            "accepted": False,
            "reason": "token_expired",
            "from": from_email,
            "subject": subject,
            "tokens": statuses,
            "action": "ignore_silent_no_reply",
        }
    return {
        "accepted": False,
        "reason": "token_invalid",
        "from": from_email,
        "subject": subject,
        "tokens": statuses,
        "action": "ignore_silent",
    }
