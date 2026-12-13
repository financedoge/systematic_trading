"""Read-only Phase 4 operator readiness checker for paper-first automated trading."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from systematic_trading.config import AppSettings  # noqa: E402
from systematic_trading.execution.ib_gateway_launcher import gateway_readiness  # noqa: E402
from systematic_trading.execution.registry import ExecutionRegistry  # noqa: E402
from systematic_trading.experiments.ledger import ExperimentLedger  # noqa: E402
from systematic_trading.live.alerts import AutomationAlertNotifier  # noqa: E402
from systematic_trading.live.auto_approval import PaperApprovalPolicy  # noqa: E402
from systematic_trading.research import core_mf_strategy  # noqa: E402


def _check_ib_state(settings: AppSettings) -> dict[str, Any]:
    state_path = settings.data_dir / "run" / "ib_tws_api.state.json"
    if not state_path.exists():
        return {"ok": False, "message": f"No IB health state file at {state_path}"}
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
        details = payload.get("details", {})
        return {
            "ok": bool(payload.get("running")),
            "heartbeat_at": payload.get("heartbeat_at"),
            "managed_accounts": details.get("managed_accounts", []),
            "message": payload.get("message") or payload.get("last_error") or "",
        }
    except Exception as exc:
        return {"ok": False, "message": f"Unreadable IB state file: {exc}"}


def _check_reconciliation(settings: AppSettings) -> dict[str, Any]:
    rec_path = settings.data_dir / "reconciliation" / "ib_paper_reconciliation_latest.json"
    if not rec_path.exists():
        return {"ok": False, "message": f"No paper reconciliation snapshot at {rec_path}"}
    try:
        payload = json.loads(rec_path.read_text(encoding="utf-8"))
        warnings = payload.get("warnings") or []
        accounts = payload.get("managed_accounts") or []
        return {
            "ok": bool(accounts) and all(str(a).startswith("DU") for a in accounts) and not warnings,
            "generated_at": payload.get("generated_at"),
            "managed_accounts": accounts,
            "warnings": warnings,
            "position_count": payload.get("ib_position_count"),
        }
    except Exception as exc:
        return {"ok": False, "message": f"Unreadable reconciliation snapshot: {exc}"}


def _check_execution_registry(settings: AppSettings, account: str) -> dict[str, Any]:
    instruments = core_mf_strategy.universe_instruments()
    total = len(instruments)
    try:
        registry = ExecutionRegistry(settings)
        entries = registry.document.get("entries", {})
        admitted = [s for s in sorted(instruments) if s in entries and entries[s].get("state") == "admitted"]
        missing = [s for s in sorted(instruments) if s not in admitted]
        return {
            "ok": len(missing) == 0 and registry.document.get("account") == account,
            "version": registry.version,
            "account": registry.document.get("account"),
            "valid_until": registry.document.get("valid_until"),
            "admitted_count": len(admitted),
            "total_required": total,
            "missing_symbols": missing,
        }
    except Exception as exc:
        return {
            "ok": False,
            "admitted_count": 0,
            "total_required": total,
            "missing_symbols": sorted(instruments),
            "message": str(exc),
        }


def _check_experiment_ledger(settings: AppSettings) -> dict[str, Any]:
    try:
        ledger = ExperimentLedger.from_settings(settings)
        runs = ledger.list_runs()
        states = ledger.list_states()
        return {
            "ok": True,
            "backend": ledger.backend,
            "run_count": len(runs),
            "promotion_count": len(states),
        }
    except Exception as exc:
        return {
            "ok": False,
            "message": f"Experiment ledger unavailable ({type(exc).__name__}: {exc}). Apply migration deploy/postgres/migrations/008_experiment_ledger.sql if missing.",
        }


def _check_paper_automation(settings: AppSettings) -> dict[str, Any]:
    policy_path = settings.data_dir / "live" / "paper_auto_approval.json"
    policy = PaperApprovalPolicy()
    if policy_path.exists():
        try:
            policy = PaperApprovalPolicy.model_validate_json(policy_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    notifier = AutomationAlertNotifier(settings)
    return {
        "automation_enabled": bool(settings.automation_enabled),
        "default_environment": settings.default_environment.value,
        "paper_auto_approval_enabled": bool(policy.enabled),
        "paper_auto_approval_strategy": policy.strategy_key or None,
        "email_alerts_configured": notifier.email_configured(),
        "email_alert_issue": notifier.email_config_issue(),
    }


def _check_portability(settings: AppSettings) -> dict[str, Any]:
    return {
        "external_data_root": str(settings.external_data_root),
        "native_analytics_root": str(settings.native_analytics_root),
        "ib_gateway_path_override": str(settings.ib_gateway_path) if settings.ib_gateway_path else None,
        "ib_ibc_path": str(settings.ib_ibc_path),
    }


def collect_phase4_readiness(settings: AppSettings, *, account: str = "DU8959779") -> dict[str, Any]:
    gw = gateway_readiness(settings)
    ib_state = _check_ib_state(settings)
    recon = _check_reconciliation(settings)
    registry = _check_execution_registry(settings, account=account)
    ledger = _check_experiment_ledger(settings)
    automation = _check_paper_automation(settings)
    portability = _check_portability(settings)

    items = [
        ("1. Paper OS keyring credentials", gw["credentials"]["ready"], gw["credentials"]["message"]),
        ("2. IB Gateway & IBC paper auto-reload", gw["ready_to_reload"], "; ".join(gw["blocking_reasons"]) or "Ready to reload paper gateway"),
        ("3. Live IB Gateway API & paper reconciliation", ib_state["ok"] and recon["ok"], f"API={'ok' if ib_state['ok'] else ib_state['message']}; Recon={'ok' if recon['ok'] else recon.get('message') or recon.get('warnings')}"),
        ("4. 58-ETF ExecutionRegistry paper admission", registry["ok"], f"{registry['admitted_count']}/{registry['total_required']} admitted for {account}"),
        ("5. Experiment ledger (008_experiment_ledger.sql)", ledger["ok"], f"backend={ledger.get('backend')} runs={ledger.get('run_count')}" if ledger["ok"] else ledger["message"]),
        ("6. Email alerts & paper automation posture", automation["email_alerts_configured"], f"automation_enabled={automation['automation_enabled']}, auto_approval={automation['paper_auto_approval_enabled']}, email={automation['email_alerts_configured']}"),
    ]
    return {
        "account": account,
        "gateway_readiness": gw,
        "ib_health": ib_state,
        "reconciliation": recon,
        "execution_registry": registry,
        "experiment_ledger": ledger,
        "automation": automation,
        "portability": portability,
        "summary": [{"item": name, "passed": bool(passed), "detail": detail} for name, passed, detail in items],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check Phase 4 paper automation & gateway readiness (read-only).")
    parser.add_argument("--account", default="DU8959779", help="Paper IBKR account (must start with DU).")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    args = parser.parse_args(argv)
    if not str(args.account).startswith("DU"):
        print(f"Error: account {args.account!r} is not a DU* paper account.", file=sys.stderr)
        return 2

    report = collect_phase4_readiness(AppSettings(), account=args.account)
    if args.json:
        print(json.dumps(report, indent=2, default=str))
        return 0

    print(f"Phase 4 Readiness Check (paper account {args.account})")
    print("-" * 64)
    for row in report["summary"]:
        tag = "[PASS]" if row["passed"] else "[PEND]"
        print(f"{tag} {row['item']}: {row['detail']}")
    print("-" * 64)
    print(f"Portability overrides: {json.dumps(report['portability'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
