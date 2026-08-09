"""One-time OAuth consent for a home-agent Google account.

Examples::

    python auth_google_account.py --account personal --role readonly
    python auth_google_account.py --account agent --role agent_mailbox

Requires ``credentials.json`` (Desktop OAuth client) in the project directory.
Writes ``tokens/<account>.json``. Prefer matching ids/roles with ``accounts.json``.
"""

from __future__ import annotations

import argparse
import sys

from google_auth import (
    GoogleAuthError,
    SCOPES_BY_ROLE,
    accounts_path,
    load_accounts,
    run_oauth_flow,
    scopes_for_role,
)


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Authorize a Google account for the home agent MCP server."
    )
    parser.add_argument(
        "--account",
        required=True,
        help="Account id (token file will be tokens/<id>.json).",
    )
    parser.add_argument(
        "--role",
        required=True,
        choices=sorted(SCOPES_BY_ROLE),
        help="OAuth role: readonly (user inboxes) or agent_mailbox (send+read).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the interactive OAuth flow and print the token path."""
    args = build_parser().parse_args(argv)
    account_id: str = args.account.strip()
    role: str = args.role

    try:
        # Soft check against accounts.json when present.
        if accounts_path().is_file():
            registry = {a["id"]: a for a in load_accounts()}
            if account_id in registry and registry[account_id]["role"] != role:
                print(
                    f"Warning: accounts.json lists {account_id!r} as role "
                    f"{registry[account_id]['role']!r}, but you requested {role!r}.",
                    file=sys.stderr,
                )
            elif account_id not in registry:
                print(
                    f"Warning: {account_id!r} is not in accounts.json yet. "
                    "Add it after authorizing.",
                    file=sys.stderr,
                )

        scopes = scopes_for_role(role)
        print(f"Authorizing account_id={account_id!r} role={role!r}")
        print("Scopes:")
        for scope in scopes:
            print(f"  - {scope}")
        print("A browser window will open for Google consent...")

        token_file = run_oauth_flow(account_id, role)
        print(f"Saved credentials to {token_file}")
        return 0
    except GoogleAuthError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
