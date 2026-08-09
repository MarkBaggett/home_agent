"""Local (non-MCP) tools for iPhone Mail IMAP Flag + Open/Done sync.

Gmail API STARRED is not used. Flags are set over IMAP:

- system flag ``\\Flagged``
- keyword ``$Flagged``

These are what Apple Mail / iPhone Mail show as the orange Flag.
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import tool

from gmail_imap_flags import get_imap_flagged, set_imap_flagged
from google_auth import GoogleAuthError, get_account, gmail_service

OPEN_LABEL = "HomeAgent/Open"
NOTIFIED_LABEL = "HomeAgent/Notified"
DONE_LABEL = "HomeAgent/Done"


def _list_label_map(service: Any) -> dict[str, str]:
    response = service.users().labels().list(userId="me").execute()
    out: dict[str, str] = {}
    for item in response.get("labels") or []:
        name, lid = item.get("name"), item.get("id")
        if name and lid:
            out[str(name)] = str(lid)
    return out


def _ensure_label_id(service: Any, label_name: str) -> str:
    mapping = _list_label_map(service)
    if label_name in mapping:
        return mapping[label_name]
    created = (
        service.users()
        .labels()
        .create(
            userId="me",
            body={
                "name": label_name,
                "labelListVisibility": "labelShow",
                "messageListVisibility": "show",
            },
        )
        .execute()
    )
    lid = created.get("id")
    if not lid:
        raise GoogleAuthError(f"Could not create label {label_name!r}")
    return str(lid)


def _gmail_mark_done_labels(account_id: str, message_id: str) -> dict[str, Any]:
    """Apply Done and remove Open/Notified via Gmail API only."""
    get_account(account_id)
    service = gmail_service(account_id)
    done_id = _ensure_label_id(service, DONE_LABEL)
    mapping = _list_label_map(service)
    remove_ids: list[str] = []
    removed: list[str] = []
    for name in (OPEN_LABEL, NOTIFIED_LABEL):
        lid = mapping.get(name)
        if lid:
            remove_ids.append(lid)
            removed.append(name)
    body: dict[str, list[str]] = {"addLabelIds": [done_id]}
    if remove_ids:
        body["removeLabelIds"] = remove_ids
    modified = (
        service.users()
        .messages()
        .modify(userId="me", id=message_id, body=body)
        .execute()
    )
    return {
        "message_id": message_id,
        "added": [DONE_LABEL],
        "removed": removed,
        "label_ids": modified.get("labelIds") or [],
    }


def mark_done_and_unflag(account_id: str, message_id: str) -> dict[str, Any]:
    """Canonical Done path: labels (Done, strip Open/Notified) + IMAP unflag.

    Always clears iPhone Mail Flag programmatically. Call this from MCP
    ``mark_email_done``, local tools, and unflag-sync — never leave Flag on after Done.
    """
    labels = _gmail_mark_done_labels(account_id, message_id)
    try:
        flags = set_imap_flagged(account_id, message_id, flagged=False)
    except Exception as error:
        flags = {"ok": False, "error": str(error)}
    return {
        "ok": flags.get("ok", True) if isinstance(flags, dict) else True,
        "account_id": account_id,
        "message_id": message_id,
        "labels": labels,
        "imap_flag": flags,
        "unflagged": True,
    }


@tool
def set_email_flagged(account_id: str, message_id: str, flagged: bool) -> dict[str, Any]:
    """Set or clear iPhone/Mac Mail Flag via IMAP (\\Flagged + $Flagged).

    Not Gmail star. Use flagged=True when a message needs human attention (Open).

    Args:
        account_id: Monitored account id.
        message_id: Gmail API hex message id.
        flagged: True to flag, False to clear.
    """
    try:
        return set_imap_flagged(account_id, message_id, flagged=flagged)
    except GoogleAuthError as error:
        return {"ok": False, "error": str(error)}
    except Exception as error:
        return {"ok": False, "error": f"set_email_flagged failed: {error}"}


@tool
def get_email_flagged(account_id: str, message_id: str) -> dict[str, Any]:
    """Read whether a message has IMAP Flagged / $Flagged (iPhone Mail Flag).

    Args:
        account_id: Monitored account id.
        message_id: Gmail API hex message id.
    """
    try:
        return get_imap_flagged(account_id, message_id)
    except GoogleAuthError as error:
        return {"ok": False, "error": str(error)}
    except Exception as error:
        return {"ok": False, "error": f"get_email_flagged failed: {error}"}


@tool
def close_attention_item(account_id: str, message_id: str) -> dict[str, Any]:
    """Mark Open item Done (labels) and clear iPhone Mail IMAP Flag (always).

    Args:
        account_id: Monitored account id.
        message_id: Gmail API hex message id.
    """
    try:
        return mark_done_and_unflag(account_id, message_id)
    except GoogleAuthError as error:
        return {"ok": False, "error": str(error)}
    except Exception as error:
        return {"ok": False, "error": f"close_attention_item failed: {error}"}


def sync_open_attention_flags_for_account(
    account_id: str,
    max_results: int = 100,
) -> dict[str, Any]:
    """Programmatic: Open + no IMAP Flag ⇒ human unflagged ⇒ Done labels.

    Used by the monitor runtime (not the LLM). For each ``HomeAgent/Open``
    message: if IMAP ``\\Flagged``/``$Flagged`` is clear, apply Done and remove
    Open/Notified.

    Args:
        account_id: Account to scan.
        max_results: Max Open messages to inspect (1–100).
    """
    get_account(account_id)
    if max_results < 1:
        max_results = 1
    if max_results > 100:
        max_results = 100

    service = gmail_service(account_id)
    listing = (
        service.users()
        .messages()
        .list(userId="me", q=f"label:{OPEN_LABEL}", maxResults=max_results)
        .execute()
    )
    closed: list[dict[str, Any]] = []
    still_open: list[dict[str, Any]] = []

    for item in listing.get("messages") or []:
        mid = item.get("id")
        if not mid:
            continue
        flag_state = get_imap_flagged(account_id, mid)
        if flag_state.get("is_flagged"):
            still_open.append({"message_id": mid, "imap_flagged": True})
            continue
        result = mark_done_and_unflag(account_id, mid)
        closed.append(
            {
                "message_id": mid,
                "reason": "human_unflagged_imap",
                "result": result,
            }
        )

    return {
        "ok": True,
        "account_id": account_id,
        "closed_count": len(closed),
        "closed_as_done": closed,
        "still_open_count": len(still_open),
        "still_open_flagged": still_open,
        "note": (
            "HomeAgent/Open without IMAP \\Flagged/$Flagged means the human "
            "cleared the iPhone Mail Flag → treated as Done."
        ),
    }


def sync_open_attention_flags_all_accounts(
    max_results: int = 100,
) -> list[dict[str, Any]]:
    """Run unflag→Done sync for every non-agent (monitored) account."""
    from google_auth import load_accounts

    results: list[dict[str, Any]] = []
    for account in load_accounts():
        if account.get("role") == "agent_mailbox":
            continue
        account_id = str(account["id"])
        try:
            results.append(
                sync_open_attention_flags_for_account(
                    account_id, max_results=max_results
                )
            )
        except GoogleAuthError as error:
            results.append(
                {"ok": False, "account_id": account_id, "error": str(error)}
            )
        except Exception as error:
            results.append(
                {
                    "ok": False,
                    "account_id": account_id,
                    "error": f"sync_open_attention_flags failed: {error}",
                }
            )
    return results


@tool
def sync_open_attention_flags(
    account_id: str,
    max_results: int = 50,
) -> dict[str, Any]:
    """Manual/chat: Open + no IMAP Flag ⇒ Done. Monitor runs this in code automatically.

    Args:
        account_id: Account to scan for label:HomeAgent/Open.
        max_results: Max Open messages to inspect (1–50).
    """
    try:
        return sync_open_attention_flags_for_account(
            account_id, max_results=min(max(max_results, 1), 100)
        )
    except GoogleAuthError as error:
        return {"ok": False, "error": str(error)}
    except Exception as error:
        return {"ok": False, "error": f"sync_open_attention_flags failed: {error}"}
