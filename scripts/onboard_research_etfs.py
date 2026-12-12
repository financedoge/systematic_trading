"""Onboard or preflight-verify configured research ETFs through the audited recorder workflow.

Examples:
    # Offline-from-Postgres live issuer + Yahoo Finance audit preflight (works anywhere):
    .\\.venv\\Scripts\\python.exe scripts\\onboard_research_etfs.py --dry-run

    # Acquire, audit, seal, and publish into live PostgreSQL governance/catalog:
    .\\.venv\\Scripts\\python.exe scripts\\onboard_research_etfs.py
"""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
from html import unescape
import json
from pathlib import Path
import re
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from systematic_trading.config import AppSettings  # noqa: E402
from systematic_trading.daily_quality import completed_session  # noqa: E402
from systematic_trading.experiments.spec import ORTHOGONAL_ONBOARDED_6_ETFS  # noqa: E402
from systematic_trading.live.trading_calendar import previous_us_trading_day  # noqa: E402
from systematic_trading.market_data.analytics_store import AnalyticsStore  # noqa: E402
from systematic_trading.portfolio.context import NY  # noqa: E402
from systematic_trading.recorders.research_etfs import (  # noqa: E402
    fetch_issuer,
    recorder_status,
    refresh_research_etfs,
    validate_admission,
)
from systematic_trading.research.etf_admission import admission_hold  # noqa: E402
from systematic_trading.research.governed_refresh import acquire  # noqa: E402
from systematic_trading.research.price_governance import (  # noqa: E402
    consolidate,
    governed_sessions,
    yahoo_source,
)


def _expected_cutoff(now: datetime) -> str:
    day = now.astimezone(NY).date()
    if not completed_session(day, now=now):
        day = previous_us_trading_day(day)
    return str(day)


def dry_run_verify(
    config_path: Path,
    symbols: list[str],
    *,
    now: datetime | None = None,
    fetch=acquire,
    issuer_fetch=fetch_issuer,
) -> list[dict[str, Any]]:
    """Run live issuer token checks and validate_admission without touching Postgres or catalog."""
    config = json.loads(config_path.read_text(encoding="utf-8"))
    by_sym = {f["symbol"]: f for f in config.get("funds", [])}
    unknown = sorted(set(symbols) - set(by_sym))
    if unknown:
        raise ValueError(f"Unknown symbols in {config_path}: {unknown}")

    now = now or datetime.now(UTC)
    cutoff = _expected_cutoff(now)
    sessions, _ = governed_sessions("1950-01-01", cutoff)
    results: list[dict[str, Any]] = []

    for sym in symbols:
        fund = by_sym[sym]
        hold = admission_hold(sym, fund.get("admission_hold"))
        if hold:
            results.append({"symbol": sym, "status": "QUARANTINED", "error": hold})
            continue
        try:
            raw_issuer = issuer_fetch(fund["issuer_url"])
            plain = " ".join(unescape(re.sub("<[^>]+>", " ", raw_issuer.decode("utf8", errors="ignore"))).split())
            missing_tokens = [tok for tok in fund.get("issuer_required_text", []) if tok not in plain]
            if missing_tokens:
                raise ValueError(f"Missing issuer tokens: {missing_tokens}")

            raw_bars = fetch(sym, now)
            source = yahoo_source(
                json.loads(raw_bars),
                key=f"dryrun/{sym}",
                symbol=sym,
                raw_hash="dryrun",
                vintage=now.isoformat(),
                priority=100,
                action_start="1950-01-01",
            )
            meta = source.metadata
            if meta.get("currency") != fund["currency"] or meta.get("instrumentType") not in {"EQUITY", "ETF"}:
                raise ValueError(
                    f"Unsupported provider currency/instrumentType: {meta.get('currency')}/{meta.get('instrumentType')}"
                )
            source.metadata["identity_eligible"] = True
            rows, audit, _ = consolidate(sym, [source], sessions, cutoff)
            validate_admission(fund, source, rows, audit, sessions, cutoff)
            results.append(
                {
                    "symbol": sym,
                    "status": "PASS",
                    "name": source.name,
                    "isin": fund["isin"],
                    "listing_boundary": meta.get("listing_boundary_date"),
                    "first": audit.get("first"),
                    "last": audit.get("last"),
                    "rows": audit.get("rows"),
                    "gaps": len(audit.get("gaps", [])),
                    "issuer_bytes": len(raw_issuer),
                }
            )
        except Exception as exc:
            results.append({"symbol": sym, "status": "FAIL", "error": f"{type(exc).__name__}: {exc}"})
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Onboard or preflight-verify configured research ETFs into governance/catalog."
    )
    parser.add_argument(
        "symbols",
        nargs="*",
        default=list(ORTHOGONAL_ONBOARDED_6_ETFS),
        help="Ticker symbols to onboard (default: CTA DBMF KMLM QUAL SGOV USMV).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run live issuer + Yahoo Finance validation without requiring PostgreSQL or publishing.",
    )
    args = parser.parse_args(argv)
    symbols = [s.strip().upper() for s in args.symbols if s.strip()]
    settings = AppSettings()

    if args.dry_run:
        results = dry_run_verify(settings.research_etf_recorder_config_path, symbols)
        print(json.dumps({"mode": "dry_run", "results": results}, indent=2))
        return 0 if all(r["status"] == "PASS" for r in results) else 1

    settings = settings.model_copy(update={"governed_refresh_enabled": True})
    analytics = AnalyticsStore.from_settings(settings)
    changed = refresh_research_etfs(settings, analytics, symbols=symbols)
    publication = analytics.latest("governance/catalog")
    status_map = {item["symbol"]: item for item in recorder_status(settings)["funds"]}
    report = {
        "mode": "live_publish",
        "changed": changed,
        "catalog_batch": publication["version"] if publication else None,
        "funds": {sym: status_map.get(sym) for sym in symbols},
    }
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
