"""Disk access for email_rules.md — the only agent-writable file on disk.

Path is fixed to the project directory. No other paths can be written via
these helpers.
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT: Path = Path(__file__).resolve().parent
EMAIL_RULES_NAME: str = "email_rules.md"
EMAIL_RULES_PATH: Path = Path(
    os.environ.get("HOME_AGENT_EMAIL_RULES", str(PROJECT_ROOT / EMAIL_RULES_NAME))
).expanduser().resolve()

# Refuse writes that resolve outside the project root (symlink / path tricks).
_ALLOWED_PARENT = PROJECT_ROOT.resolve()


def email_rules_path() -> Path:
    """Return the canonical path to email_rules.md."""
    path = EMAIL_RULES_PATH
    # Must be exactly the configured file name under project (or env override
    # that still ends with email_rules.md).
    if path.name != EMAIL_RULES_NAME:
        raise PermissionError(
            f"Refusing email rules path with wrong name: {path} "
            f"(must be named {EMAIL_RULES_NAME})"
        )
    try:
        path.resolve().relative_to(_ALLOWED_PARENT)
    except ValueError as error:
        raise PermissionError(
            f"Refusing email rules path outside project: {path}"
        ) from error
    return path


def read_email_rules_text() -> str:
    """Read email_rules.md; empty string if missing."""
    path = email_rules_path()
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def write_email_rules_text(content: str) -> dict[str, Any]:
    """Overwrite email_rules.md with the given markdown content.

    Args:
        content: Full file body (markdown).

    Returns:
        ok, path, bytes written.
    """
    if not isinstance(content, str):
        return {"ok": False, "error": "content must be a string"}
    if len(content) > 500_000:
        return {"ok": False, "error": "content too large (max 500000 characters)"}
    # Soft guard: reject obvious attempts to smuggle other paths
    if "\0" in content:
        return {"ok": False, "error": "content must not contain NUL bytes"}

    path = email_rules_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)
    return {
        "ok": True,
        "path": str(path),
        "bytes": len(content.encode("utf-8")),
        "updated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def append_email_rule_block(rule_markdown: str) -> dict[str, Any]:
    """Append a rule section to email_rules.md.

    Args:
        rule_markdown: One or more markdown lines for the new rule (should
            include a ``## Rule:`` heading).

    Returns:
        ok, path, and a short preview of what was appended.
    """
    if not isinstance(rule_markdown, str) or not rule_markdown.strip():
        return {"ok": False, "error": "rule_markdown must be a non-empty string"}
    block = rule_markdown.strip() + "\n"
    if not block.lstrip().startswith("#"):
        block = f"## Rule: untitled\n{block}"
    existing = read_email_rules_text()
    if existing and not existing.endswith("\n"):
        existing += "\n"
    separator = "\n" if existing else ""
    result = write_email_rules_text(existing + separator + block + "\n")
    if result.get("ok"):
        result["appended_preview"] = block[:500]
    return result
