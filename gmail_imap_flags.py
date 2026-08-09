"""IMAP Flagged flag control for Apple Mail / iPhone Mail.

Gmail's API ``STARRED`` label is **not** what this module uses. iPhone Mail
and many IMAP clients show the orange **Flag** from the IMAP system flag
``\\Flagged`` and/or the keyword ``$Flagged``.

We speak IMAP over ``imap.gmail.com`` with XOAUTH2 using each account's
existing OAuth access token (same tokens as the Gmail API).

Requires the account token to authorize IMAP. Prefer including
``https://mail.google.com/`` in OAuth scopes if XOAUTH2 login fails with
``gmail.modify`` alone (re-run ``auth_google_account.py`` after adding the scope).
"""

from __future__ import annotations

import imaplib
import re
from typing import Any

from google_auth import GoogleAuthError, get_account, get_credentials

IMAP_HOST = "imap.gmail.com"
IMAP_PORT = 993

# System flag + special-use keyword (RFC 5788). Apple clients key off these.
FLAG_SYSTEM = "\\Flagged"
FLAG_KEYWORD = "$Flagged"


def _xoauth2_auth_string(email: str, access_token: str) -> str:
    """Build the SASL XOAUTH2 initial client response."""
    return f"user={email}\x01auth=Bearer {access_token}\x01\x01"


def _api_id_to_gm_msgid(message_id: str) -> str:
    """Convert Gmail API hex message id to IMAP X-GM-MSGID decimal string."""
    mid = message_id.strip()
    if not re.fullmatch(r"[0-9a-fA-F]+", mid):
        raise GoogleAuthError(f"Invalid Gmail API message id: {message_id!r}")
    return str(int(mid, 16))


def _open_imap(account_id: str) -> tuple[imaplib.IMAP4_SSL, str]:
    """Return connected authenticated IMAP client and account email."""
    account = get_account(account_id)
    email = str(account["email"])
    creds = get_credentials(account_id)
    if not creds.token:
        raise GoogleAuthError(f"No access token for account {account_id!r}")

    try:
        imap = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
        auth_str = _xoauth2_auth_string(email, creds.token)
        typ, data = imap.authenticate("XOAUTH2", lambda _: auth_str.encode("utf-8"))
        if typ != "OK":
            raise GoogleAuthError(
                f"IMAP XOAUTH2 failed for {email}: {typ} {data!r}. "
                "Re-auth may need scope https://mail.google.com/ for IMAP flag access."
            )
    except GoogleAuthError:
        raise
    except Exception as error:
        raise GoogleAuthError(
            f"IMAP connect/auth failed for {email}: {error}. "
            "Ensure IMAP is enabled in Gmail settings and the OAuth token "
            "allows mail access (https://mail.google.com/)."
        ) from error

    return imap, email


def _uid_for_gmail_message(imap: imaplib.IMAP4_SSL, message_id: str) -> str:
    """Resolve Gmail API message id to an IMAP UID (searches all mail)."""
    gm_msgid = _api_id_to_gm_msgid(message_id)
    # Prefer All Mail so archived open items still resolve.
    for mailbox in ('"[Gmail]/All Mail"', "INBOX"):
        typ, _ = imap.select(mailbox, readonly=False)
        if typ != "OK":
            continue
        typ, data = imap.uid("SEARCH", None, "X-GM-MSGID", gm_msgid)
        if typ == "OK" and data and data[0]:
            uids = data[0].split()
            if uids:
                return uids[0].decode("ascii") if isinstance(uids[0], bytes) else str(uids[0])
    raise GoogleAuthError(
        f"IMAP could not find message_id={message_id!r} (X-GM-MSGID={gm_msgid})"
    )


def _fetch_flags(imap: imaplib.IMAP4_SSL, uid: str) -> list[str]:
    """Return flag tokens currently set on UID."""
    typ, data = imap.uid("FETCH", uid, "(FLAGS)")
    if typ != "OK" or not data or not data[0]:
        return []
    raw = data[0]
    if isinstance(raw, tuple):
        raw = raw[0]
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
    match = re.search(r"FLAGS\s*\(([^)]*)\)", text)
    if not match:
        return []
    return [p for p in match.group(1).split() if p]


def set_imap_flagged(account_id: str, message_id: str, flagged: bool) -> dict[str, Any]:
    """Set or clear IMAP Flagged flags for Apple Mail / iPhone Mail.

    Sets/clears both ``\\Flagged`` and ``$Flagged`` on the message via IMAP.
    Does **not** use the Gmail API STARRED label.

    Args:
        account_id: Configured account id.
        message_id: Gmail API message id (hex).
        flagged: True to flag, False to clear.

    Returns:
        Result dict with flags after the operation.
    """
    imap, email = _open_imap(account_id)
    try:
        uid = _uid_for_gmail_message(imap, message_id)
        # One STORE for both system flag and keyword.
        flag_set = f"({FLAG_SYSTEM} {FLAG_KEYWORD})"
        if flagged:
            typ, data = imap.uid("STORE", uid, "+FLAGS.SILENT", flag_set)
        else:
            typ, data = imap.uid("STORE", uid, "-FLAGS.SILENT", flag_set)
        if typ != "OK":
            raise GoogleAuthError(
                f"IMAP STORE FLAGS failed for {message_id}: {typ} {data!r}"
            )
        # Re-select and read flags for confirmation
        flags = _fetch_flags(imap, uid)
        has_system = any(f.lstrip("\\") == "Flagged" or f == FLAG_SYSTEM for f in flags)
        has_keyword = FLAG_KEYWORD in flags or "$Flagged" in flags
        return {
            "ok": True,
            "account_id": account_id,
            "email": email,
            "message_id": message_id,
            "imap_uid": uid,
            "flagged_requested": flagged,
            "imap_flags": flags,
            "has_flagged_system": has_system,
            "has_flagged_keyword": has_keyword,
            "mechanism": "IMAP \\Flagged + $Flagged (not Gmail STARRED)",
        }
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def get_imap_flagged(account_id: str, message_id: str) -> dict[str, Any]:
    """Read whether a message currently has IMAP Flagged / $Flagged."""
    imap, email = _open_imap(account_id)
    try:
        uid = _uid_for_gmail_message(imap, message_id)
        flags = _fetch_flags(imap, uid)
        has_system = any(f.lstrip("\\") == "Flagged" or f == "\\Flagged" for f in flags)
        has_keyword = "$Flagged" in flags or FLAG_KEYWORD in flags
        return {
            "ok": True,
            "account_id": account_id,
            "email": email,
            "message_id": message_id,
            "imap_uid": uid,
            "imap_flags": flags,
            "is_flagged": has_system or has_keyword,
            "has_flagged_system": has_system,
            "has_flagged_keyword": has_keyword,
        }
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def unflag_all_in_account(account_id: str) -> dict[str, Any]:
    """Clear ``\\Flagged`` and ``$Flagged`` on every flagged message in the account.

    Searches Gmail All Mail (falls back to INBOX) for messages with the system
    FLAGGED flag and/or the ``$Flagged`` keyword, then removes both.

    Args:
        account_id: Configured account id (from accounts.json).

    Returns:
        Counts of UIDs found and successfully unflagged.
    """
    imap, email = _open_imap(account_id)
    unflagged = 0
    errors: list[str] = []
    uids_seen: set[str] = set()
    flag_set = f"({FLAG_SYSTEM} {FLAG_KEYWORD})"

    try:
        mailbox = '"[Gmail]/All Mail"'
        typ, _ = imap.select(mailbox, readonly=False)
        if typ != "OK":
            mailbox = "INBOX"
            typ, _ = imap.select(mailbox, readonly=False)
            if typ != "OK":
                raise GoogleAuthError(f"Could not select All Mail or INBOX for {email}")

        # Collect UIDs with system Flagged and/or $Flagged keyword.
        searches: list[tuple[str, ...]] = [
            ("FLAGGED",),
            ("KEYWORD", "$Flagged"),
        ]
        for parts in searches:
            typ, data = imap.uid("SEARCH", None, *parts)
            if typ != "OK" or not data or not data[0]:
                continue
            for raw_uid in data[0].split():
                uid = (
                    raw_uid.decode("ascii")
                    if isinstance(raw_uid, bytes)
                    else str(raw_uid)
                )
                uids_seen.add(uid)

        for uid in sorted(uids_seen, key=lambda u: int(u) if u.isdigit() else u):
            typ, data = imap.uid("STORE", uid, "-FLAGS.SILENT", flag_set)
            if typ == "OK":
                unflagged += 1
            else:
                errors.append(f"uid={uid}: {typ} {data!r}")

        return {
            "ok": len(errors) == 0,
            "account_id": account_id,
            "email": email,
            "mailbox": mailbox,
            "flagged_uids_found": len(uids_seen),
            "unflagged_count": unflagged,
            "errors": errors,
            "mechanism": "IMAP -FLAGS (\\Flagged $Flagged)",
        }
    finally:
        try:
            imap.logout()
        except Exception:
            pass
