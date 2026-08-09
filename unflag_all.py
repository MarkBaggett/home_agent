#!/usr/bin/env python3
"""Clear iPhone/Mail IMAP flags on monitored Gmail accounts.

Uses the same IMAP ``\\Flagged`` + ``$Flagged`` path as ``gmail_imap_flags``.

Default targets (from your setup)::

    emailthebaggetts@gmail.com
    lo127001@gmail.com

Usage::

    .venv/bin/python unflag_all.py
    .venv/bin/python unflag_all.py --email lo127001@gmail.com
"""

from __future__ import annotations

import argparse
import sys

from dotenv import load_dotenv

from gmail_imap_flags import unflag_all_in_account
from google_auth import PROJECT_ROOT, GoogleAuthError, load_accounts

load_dotenv(PROJECT_ROOT / ".env")

DEFAULT_EMAILS = (
    "emailthebaggetts@gmail.com",
    "lo127001@gmail.com",
)


def account_id_for_email(email: str) -> str:
    """Resolve accounts.json id for an email address."""
    want = email.strip().lower()
    for account in load_accounts():
        if str(account.get("email", "")).strip().lower() == want:
            return str(account["id"])
    known = [a.get("email") for a in load_accounts()]
    raise SystemExit(f"No account for {email!r}. Known: {known}")


def main(argv: list[str] | None = None) -> int:
    """CLI entry: unflag all IMAP-flagged mail for one or more accounts."""
    parser = argparse.ArgumentParser(
        description="Unflag all IMAP-flagged messages (iPhone Mail Flag) for Gmail accounts."
    )
    parser.add_argument(
        "--email",
        action="append",
        dest="emails",
        help="Account email to process (repeatable). Default: both household addresses.",
    )
    args = parser.parse_args(argv)
    emails = args.emails or list(DEFAULT_EMAILS)

    exit_code = 0
    for email in emails:
        account_id = account_id_for_email(email)
        print(f"=== {email} (account_id={account_id}) ===", flush=True)
        try:
            result = unflag_all_in_account(account_id)
        except GoogleAuthError as error:
            print(f"ERROR: {error}", file=sys.stderr, flush=True)
            exit_code = 1
            continue
        except Exception as error:
            print(f"ERROR: {error}", file=sys.stderr, flush=True)
            exit_code = 1
            continue

        print(f"  mailbox:            {result.get('mailbox')}", flush=True)
        print(f"  flagged UIDs found: {result.get('flagged_uids_found')}", flush=True)
        print(f"  unflagged:          {result.get('unflagged_count')}", flush=True)
        if result.get("errors"):
            print(f"  errors:             {result['errors']}", flush=True)
            exit_code = 1
        print(f"  ok:                 {result.get('ok')}", flush=True)
        print(flush=True)

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
