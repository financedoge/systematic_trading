"""Paper-only IBKR ExecutionRegistry admission CLI for the 58-ETF Core-MF strategy."""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
from typing import Any

from systematic_trading.config import AppSettings
from systematic_trading.execution.permission_preview import preview_permissions
from systematic_trading.execution.registry import ExecutionRegistry, publish_registry
from systematic_trading.market_data.analytics_store import AnalyticsStore, digest, encode
from systematic_trading.research import core_mf_strategy
from systematic_trading.research.governed_inputs import GovernedInputs
from systematic_trading.research.ib_admission import qualify_funds

# Verified US ISINs & primary exchanges for the 13 pool symbols not listed in config/research-etf-recorders.json.
_STATIC_PAPER_FUNDS: dict[str, dict[str, str]] = {
    "DBC": {"isin": "US46138B1035", "primary_exchange": "ARCA"},
    "EWH": {"isin": "US4642868719", "primary_exchange": "ARCA"},
    "EWJ": {"isin": "US46434G8226", "primary_exchange": "ARCA"},
    "EWY": {"isin": "US4642867729", "primary_exchange": "ARCA"},
    "GLD": {"isin": "US78463V1070", "primary_exchange": "ARCA"},
    "HYG": {"isin": "US4642885135", "primary_exchange": "ARCA"},
    "IEF": {"isin": "US4642874402", "primary_exchange": "NASDAQ"},
    "LQD": {"isin": "US4642872422", "primary_exchange": "ARCA"},
    "MCHI": {"isin": "US46429B6719", "primary_exchange": "NASDAQ"},
    "SPY": {"isin": "US78462F1030", "primary_exchange": "ARCA"},
    "TLT": {"isin": "US4642874329", "primary_exchange": "NASDAQ"},
    "VGK": {"isin": "US9220428745", "primary_exchange": "ARCA"},
    "USO": {"isin": "US91232N2071", "primary_exchange": "ARCA"},
}


def load_58_etf_fund_metadata(recorder_config: Path) -> dict[str, dict[str, Any]]:
    """Build deterministic paper-admission metadata for all 58 pool symbols."""
    rec_by_sym: dict[str, dict[str, Any]] = {}
    if recorder_config.exists():
        payload = json.loads(recorder_config.read_text(encoding="utf-8"))
        for item in payload.get("funds", []):
            if isinstance(item, dict) and item.get("symbol"):
                rec_by_sym[str(item["symbol"]).strip().upper()] = item

    funds: dict[str, dict[str, Any]] = {}
    for symbol in core_mf_strategy.universe_instruments():
        rec = rec_by_sym.get(symbol, {})
        static = _STATIC_PAPER_FUNDS.get(symbol, {})
        isin = str(rec.get("isin") or static.get("isin") or "").strip()
        primary_exchange = str(rec.get("primary_exchange") or static.get("primary_exchange") or "ARCA").strip()
        if not isin:
            raise ValueError(f"Missing verified ISIN for pool symbol {symbol}")
        funds[symbol] = {
            "symbol": symbol,
            "isin": isin,
            "currency": "USD",
            "primary_exchange": primary_exchange,
        }
    return funds


def _resolve_governed_batch(
    settings: AppSettings,
    *,
    governed_root: Path | None,
    governed_batch: str | None,
) -> tuple[Path, str]:
    if governed_root and governed_batch:
        return governed_root, governed_batch
    try:
        analytics = AnalyticsStore.from_settings(settings)
        pub = analytics.latest("governance/catalog")
        if pub:
            return Path(json.loads(pub["provenance"])["root"]), str(pub["version"])
    except Exception:
        pass
    # Fallback to latest governed batch directory under var/governance if DB is offline during dry-run.
    gov_dir = settings.data_dir / "governance"
    candidates = (
        sorted(
            (p for p in gov_dir.iterdir() if p.is_dir() and (p / "catalog.json").exists()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if gov_dir.exists()
        else []
    )
    for cand in candidates:
        meta = json.loads((cand / "catalog.json").read_text(encoding="utf-8"))
        batch = str(meta.get("batch") or meta.get("version") or "").strip()
        if batch:
            return cand, batch
    raise ValueError("Unable to locate a published governance/catalog batch for price_inputs.")


def build_price_inputs(settings: AppSettings, *, governed_root: Path, governed_batch: str) -> dict[str, Any]:
    """Verify audited status + latest raw execution mark for every symbol in the 58-ETF pool."""
    reader = GovernedInputs(governed_root, governed_batch)
    execution_marks: dict[str, dict[str, str]] = {}
    files: dict[str, str] = {}
    for symbol in core_mf_strategy.universe_instruments():
        audit = reader.audit(symbol)
        if audit.get("status") not in {"audited", "audited_with_limitations"}:
            raise ValueError(f"Unsupported governance status for {symbol}: {audit.get('status')!r}")
        rows = reader.rows(symbol, "2024-01-01", "2099-12-31")
        if not rows:
            raise ValueError(f"No governed rows available for {symbol}")
        latest = rows[-1]
        raw_close = latest.get("raw_close")
        if raw_close is None or float(raw_close) <= 0.0:
            raise ValueError(f"Missing positive raw_close for {symbol} on {latest.get('trade_date')}")
        execution_marks[symbol] = {
            "close": str(raw_close),
            "trade_date": str(latest["trade_date"]),
        }
    files.update(reader.used)
    return {
        "batch": governed_batch,
        "execution_marks": execution_marks,
        "execution_price_basis": "audited_raw",
        "files": files,
        "historical_availability": "Revised provider vintages; historical publication availability is not certified",
        "raw_activity_contract": "raw_dollar_adjusted_direction_v1",
        "signal_price_basis": "dividend_split_adjusted",
        "signal_volume_basis": "audited_raw_volume",
        "signal_volume_note": "Raw close times raw volume with adjusted-price direction",
        "sha256": digest(encode({"batch": governed_batch, "marks": execution_marks, "files": files})),
    }


def _load_existing_registry(settings: AppSettings, *, account: str) -> tuple[str | None, dict[str, Any]]:
    cur_path = settings.data_dir / "execution_registry" / "current.json"
    if not cur_path.exists():
        return None, {}
    version = json.loads(cur_path.read_text(encoding="utf-8"))["version"]
    reg_path = settings.data_dir / "execution_registry" / f"{version}.json"
    if not reg_path.exists():
        return None, {}
    payload = json.loads(reg_path.read_text(encoding="utf-8"))
    if payload.get("account") != account:
        raise ValueError(f"Active execution registry belongs to {payload.get('account')!r}, not paper account {account!r}")
    return version, dict(payload.get("entries", {}))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Admit all 58 Core-MF ETFs into paper-only ExecutionRegistry.")
    parser.add_argument("--account", default="DU8959779", help="Paper IBKR account ID (must start with DU).")
    parser.add_argument("--dry-run", action="store_true", help="Inspect readiness and deltas without IBKR or publishing.")
    parser.add_argument("--refresh-all", action="store_true", help="Re-qualify and preview all 58 symbols via IBKR.")
    parser.add_argument("--governed-root", type=Path, default=None, help="Explicit governance root directory.")
    parser.add_argument("--governed-batch", default=None, help="Explicit governance batch SHA-256.")
    parser.add_argument("--qualify-client-id", type=int, default=281)
    parser.add_argument("--preview-client-id", type=int, default=283)
    parser.add_argument(
        "--reason",
        default="Admit 58-ETF Core-MF paper universe (whatIf=True paper preview on DU account).",
    )
    args = parser.parse_args(argv)

    account = str(args.account).strip()
    if not account.startswith("DU"):
        raise ValueError(f"Paper-only guard: account {account!r} is not a DU* paper account.")

    settings = AppSettings()
    instruments = core_mf_strategy.universe_instruments()
    funds = load_58_etf_fund_metadata(Path("config/research-etf-recorders.json"))
    gov_root, gov_batch = _resolve_governed_batch(
        settings,
        governed_root=args.governed_root,
        governed_batch=args.governed_batch,
    )
    price_inputs = build_price_inputs(settings, governed_root=gov_root, governed_batch=gov_batch)
    cur_version, existing_entries = _load_existing_registry(settings, account=account)

    missing_symbols = [
        sym for sym in sorted(instruments) if args.refresh_all or sym not in existing_entries
    ]
    already_admitted = [sym for sym in sorted(instruments) if sym in existing_entries and not args.refresh_all]

    print(f"Paper account: {account}")
    print(f"Governance batch: {gov_batch} ({gov_root})")
    print(f"Current registry version: {cur_version or 'none'} ({len(existing_entries)} entries)")
    print(f"Already admitted in pool: {len(already_admitted)}/58")
    print(f"Requiring IB paper qualification + whatIf preview: {len(missing_symbols)} symbols -> {missing_symbols}")

    if args.dry_run:
        print("DRY RUN OK: all 58 ETFs verified in governed history with positive raw_close and verified ISINs.")
        return 0

    qualified = qualify_funds(
        settings,
        [funds[sym] for sym in missing_symbols],
        client_id=args.qualify_client_id,
    )
    new_identities = {sym: qualified["funds"][sym] for sym in missing_symbols}
    unverified = []
    for sym, identity in new_identities.items():
        if identity.get("status") != "identity_verified":
            ib_details = identity.get("details") or []
            ib_exchanges = [
                f"{row.get('contract', {}).get('symbol')}@{row.get('contract', {}).get('primaryExchange')}"
                for row in ib_details
                if isinstance(row, dict)
            ]
            unverified.append(
                f"{sym} (expected primary_exchange={funds[sym]['primary_exchange']}, "
                f"reason={identity.get('reason')}, ib_details={ib_exchanges})"
            )
    if unverified:
        raise ValueError(
            "IB paper qualification failed for: " + "; ".join(unverified)
        )
    previews = preview_permissions(
        settings,
        new_identities,
        account=account,
        client_id=args.preview_client_id,
    )

    entries: dict[str, Any] = dict(existing_entries)
    for sym, inst in instruments.items():
        if sym in existing_entries and not args.refresh_all:
            updated = dict(existing_entries[sym])
            updated["instrument"] = inst.model_dump(mode="json")
            updated["price_inputs"] = price_inputs
            entries[sym] = updated
            continue
        identity = new_identities[sym]
        perm = previews[sym]
        if perm.get("errors"):
            raise ValueError(f"IB paper permission preview errors for {sym}: {perm['errors']}")
        entries[sym] = {
            "calendar": "XNYS",
            "fund": funds[sym],
            "identity": identity,
            "instrument": inst.model_dump(mode="json"),
            "lot_size": 1,
            "permission": perm,
            "price_inputs": price_inputs,
            "state": "admitted",
            "admitted_at": datetime.now(UTC).isoformat(),
        }

    new_version = publish_registry(settings, entries, account=account, reason=args.reason)
    receipt = ExecutionRegistry(settings).resolve(instruments, account=account)
    print(f"Published paper ExecutionRegistry version={new_version} covering {len(receipt)} symbols.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
