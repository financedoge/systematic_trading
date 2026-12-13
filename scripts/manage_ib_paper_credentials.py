"""CLI to store, inspect, and delete the IBKR paper trading password in the OS keyring."""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from systematic_trading.config import AppSettings  # noqa: E402
from systematic_trading.execution.ib_credentials import (  # noqa: E402
    PAPER_KEYRING_SERVICE,
    credential_status,
    delete_paper_password,
    mask_username,
    set_paper_password,
)


def _resolve_username(explicit: str | None, settings: AppSettings) -> str:
    user = (explicit or settings.ib_paper_username or "").strip()
    if not user:
        raise ValueError("ST_IB_PAPER_USERNAME is not set; pass --username or configure ST_IB_PAPER_USERNAME in .env.")
    return user


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Manage IBKR paper password securely in the OS keyring (Windows Credential Manager / macOS Keychain)."
    )
    parser.add_argument("action", choices=["set", "status", "delete"])
    parser.add_argument("--username", default=None, help="IB paper username override (defaults to ST_IB_PAPER_USERNAME).")
    args = parser.parse_args(argv)

    settings = AppSettings()
    if args.username:
        settings = settings.model_copy(update={"ib_paper_username": args.username})

    if args.action == "status":
        status = credential_status(settings)
        print(json.dumps(status, indent=2))
        return 0 if status["ready"] else 1

    try:
        username = _resolve_username(args.username, settings)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.action == "delete":
        removed = delete_paper_password(username)
        hint = mask_username(username)
        if removed:
            print(f"Removed stored IB paper password for '{hint}' from '{PAPER_KEYRING_SERVICE}'.")
            return 0
        print(f"No stored IB paper password found for '{hint}' in '{PAPER_KEYRING_SERVICE}'.")
        return 1

    # Interactive prompt only (never accept --password on CLI to prevent shell history leaks).
    hint = mask_username(username)
    pw1 = getpass.getpass(f"Enter IBKR paper password for '{hint}' (service '{PAPER_KEYRING_SERVICE}'): ")
    if not pw1:
        print("Aborted: password must not be empty.", file=sys.stderr)
        return 1
    pw2 = getpass.getpass("Confirm IBKR paper password: ")
    if pw1 != pw2:
        print("Aborted: passwords did not match.", file=sys.stderr)
        return 1
    set_paper_password(username, pw1)
    print(f"Stored IB paper password securely in OS keyring ('{PAPER_KEYRING_SERVICE}') for '{hint}'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
