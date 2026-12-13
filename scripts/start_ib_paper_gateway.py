"""CLI for checking and reloading the IBKR PAPER Gateway via IBC."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from systematic_trading.config import AppSettings  # noqa: E402
from systematic_trading.execution.ib_gateway_launcher import (  # noqa: E402
    gateway_readiness,
    reload_paper_gateway,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect readiness or reload the IBKR PAPER Gateway via IBC.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="Print paper Gateway/IBC/keyring readiness without launching.")
    group.add_argument("--reload", action="store_true", help="Probe paper API and launch IB Gateway via IBC if needed.")
    parser.add_argument("--force", action="store_true", help="Reload even if the health probe currently reports OK.")
    parser.add_argument("--ignore-cooldown", action="store_true", help="Bypass cooldown/hourly cap for manual recovery.")
    parser.add_argument("--dry-run", action="store_true", help="Return sanitized launch plan without spawning IBC.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")
    args = parser.parse_args(argv)

    settings = AppSettings()
    if args.check:
        status = gateway_readiness(settings)
        print(json.dumps(status, indent=2))
        return 0 if status["ready_to_reload"] else 1

    try:
        result = reload_paper_gateway(
            settings,
            force=args.force,
            ignore_cooldown=args.ignore_cooldown,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        payload = {"status": "failed", "reloaded": False, "error": str(exc)}
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(f"Paper IB Gateway reload failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"{result['status']}: {result.get('message', '')}")
    return 0 if result["status"] in {"already_healthy", "reloaded", "dry_run"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
