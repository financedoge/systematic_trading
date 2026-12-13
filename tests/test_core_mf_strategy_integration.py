from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

import pytest

from systematic_trading.config import AppSettings
from systematic_trading.domain.enums import Currency, OrderEnvironment
from systematic_trading.domain.market import PriceBar
from systematic_trading.domain.portfolio import AllocationTarget
from systematic_trading.execution.registry import ExecutionRegistry, publish_registry
from systematic_trading.live.trading_calendar import is_us_trading_day
from systematic_trading.portfolio.strategy_allocation import allocation_contract_issue, combine_targets
from systematic_trading.research import (
    core_mf_monitoring,
    core_mf_strategy,
    instruments_for_definition,
    union_instruments,
)
from systematic_trading.research.strategy_asset_monitoring import asset_evidence, series
from systematic_trading.research.strategy_assets import live_plan
from systematic_trading.research.strategy_catalog import (
    current_sota_definition,
    fr25_definition,
    instantiate_overlays,
    registered_strategy_definitions,
)
from systematic_trading.research.strategy_lifecycle import replay_supported
from systematic_trading.signals.base import SignalContext, apply_target_overlays
from systematic_trading.storage.sqlite import SQLiteStore


def _synthetic_58_inputs(n_days: int = 340) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]], dict[str, list[PriceBar]], dict[str, list[PriceBar]], list[str]]:
    symbols = tuple(core_mf_strategy.universe_instruments().keys())
    days: list[str] = []
    cur = date(2024, 1, 2)
    while len(days) < n_days:
        if is_us_trading_day(cur):
            days.append(cur.isoformat())
        cur += timedelta(days=1)

    drifts = {
        "SPY": 0.0006,
        "USMV": 0.0005,
        "QUAL": 0.00065,
        "EFA": 0.0004,
        "GLD": 0.00045,
        "DBMF": 0.00035,
        "KMLM": 0.00032,
        "CTA": 0.00030,
        "IEF": 0.00022,
        "TLT": 0.00028,
        "BIL": 0.00010,
        "SGOV": 0.00011,
    }
    adj_dict: dict[str, list[dict[str, Any]]] = {s: [] for s in symbols}
    raw_dict: dict[str, list[dict[str, Any]]] = {s: [] for s in symbols}
    adj_bars: dict[str, list[PriceBar]] = {s: [] for s in symbols}
    raw_bars: dict[str, list[PriceBar]] = {s: [] for s in symbols}
    px = {s: 100.0 for s in symbols}

    for day_str in days:
        d_obj = date.fromisoformat(day_str)
        for s in symbols:
            r = drifts.get(s, 0.0002)
            o = px[s]
            c = o * (1.0 + r)
            px[s] = c
            hi = max(o, c) * 1.001
            lo = min(o, c) * 0.999
            vol = 200_000
            adj_dict[s].append({"trade_date": day_str, "open": o, "high": hi, "low": lo, "close": c, "volume": vol})
            raw_dict[s].append({"trade_date": day_str, "open": o, "high": hi, "low": lo, "close": c, "volume": vol})
            bar = PriceBar(
                trade_date=d_obj,
                open=Decimal(f"{o:.4f}"),
                high=Decimal(f"{hi:.4f}"),
                low=Decimal(f"{lo:.4f}"),
                close=Decimal(f"{c:.4f}"),
                volume=vol,
            )
            adj_bars[s].append(bar)
            raw_bars[s].append(bar)
    return adj_dict, raw_dict, adj_bars, raw_bars, days


def _paper_entries_for(instruments: dict[str, Any], *, account: str = "DU8959779") -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    for n, (sym, inst) in enumerate(sorted(instruments.items()), start=1):
        fund = {"symbol": sym, "isin": f"US00000000{n:02d}", "currency": "USD", "primary_exchange": "ARCA"}
        details = {
            "contract": {
                "symbol": sym,
                "conId": n,
                "secType": "STK",
                "currency": "USD",
                "primaryExchange": "ARCA",
                "localSymbol": sym,
                "tradingClass": sym,
            },
            "minSize": "1",
            "sizeIncrement": "1",
            "minTick": "0.01",
            "orderTypes": "MKT,LMT",
            "validExchanges": "SMART,ARCA",
            "timeZoneId": "US/Eastern",
            "stockType": "ETF",
        }
        entries[sym] = {
            "state": "admitted",
            "fund": fund,
            "instrument": inst.model_dump(mode="json"),
            "identity": {"status": "identity_verified", "lookup": {"secIdType": "ISIN", "secId": fund["isin"]}, "details": details},
            "calendar": "XNYS",
            "lot_size": 1,
            "price_inputs": {"batch": "checked", "files": {"audit": "hash"}},
            "permission": {
                "kind": "ib_paper_what_if",
                "what_if": True,
                "account": account,
                "con_id": n,
                "errors": [],
                "captured_at": "2026-12-12T00:00:00+00:00",
                "state": {"status": "PreSubmitted", "initMarginAfter": "100", "maintMarginAfter": "100", "warningText": ""},
            },
        }
    return entries


def test_core_mf_definition_and_instrument_reuse() -> None:
    defn = core_mf_strategy.definition()
    assert defn.key == "phase3_r3_core_mf_ensemble_v1"
    assert defn.scheduler == "static_monthly"
    assert replay_supported(defn.key) is True
    assert defn.key in {d.key for d in registered_strategy_definitions()}

    instruments = instruments_for_definition(defn)
    assert len(instruments) == 58
    merged = union_instruments([current_sota_definition(), fr25_definition(), defn])
    assert len(merged) == 58  # exact 12-symbol overlap with multi_asset and 14-symbol overlap with fr25


def test_core_mf_backtest_vs_live_overlay_parity_and_monitoring(tmp_path: Path) -> None:
    adj_dict, raw_dict, adj_bars, raw_bars, days = _synthetic_58_inputs(n_days=340)
    provenance = {
        "batch": "test-batch",
        "root": str(tmp_path),
        "model_version": core_mf_strategy.FROZEN_PARAMS["version"],
        "signal_asset_id": core_mf_strategy.SIGNAL_ASSET_ID,
        "warmup_start": days[0],
        "end_date": days[-1],
        "price_basis": "dividend_split_adjusted",
        "volume_basis": "audited_raw_volume",
        "files": {},
        "symbols": list(core_mf_strategy.universe_instruments().keys()),
        "pool_sha256": "test-sha",
    }
    inputs = {
        "adjusted_bars": adj_dict,
        "raw_bars": raw_dict,
        "audits": {},
        "quarantined": frozenset(),
        "provenance": provenance,
    }
    sig = core_mf_strategy.signal_history(inputs, cost_bp=5.0)
    replay_start = days[265]
    rep = core_mf_strategy.replay(inputs, sig, start_date=replay_start, initial_cash_usd=150_000.0, cost_bp=5.0)
    assert rep["ledger"]["discrepancies"] == []
    assert rep["ledger"]["max_nav_error"] <= 0.05

    # Parity check between signal_history[-1] and live CoreMfEnsemble58Overlay.apply on the same history cutoff.
    overlays = instantiate_overlays(core_mf_strategy.definition())
    assert len(overlays) == 1
    overlays[0].raw = raw_bars
    instruments = core_mf_strategy.universe_instruments()
    base_targets = [
        AllocationTarget(symbol=s, target_weight=Decimal("0"), sleeve=core_mf_strategy.SLEEVE_NAME, rationale="seed")
        for s in sorted(instruments)
    ]
    next_day = date.fromisoformat(days[-1]) + timedelta(days=1)
    while not is_us_trading_day(next_day):
        next_day += timedelta(days=1)
    context = SignalContext(
        as_of=next_day,
        instruments=instruments,
        bars_by_symbol=adj_bars,
        trade_dates=[date.fromisoformat(d) for d in days],
    )
    live_targets = apply_target_overlays(base_targets, overlays, context)
    live_map = {t.symbol: float(t.target_weight) for t in live_targets}

    last_row = sig["projected_weights"][-1]
    for j, sym in enumerate(sig["symbols"]):
        assert live_map[sym] == pytest.approx(float(last_row[j]), abs=1e-7)
        if sym not in {"BIL", "SGOV"}:
            assert live_map[sym] <= 0.25 + 1e-8
    assert sum(live_map.values()) <= 1.0 + 1e-8

    # End-to-end monitoring calculation + AnalyticsStore read-back.
    calc_root = tmp_path / "calc"
    config = {
        "schema_version": 2,
        "monitored_strategy_ids": [core_mf_strategy.KEY],
        "calculation": {
            "start": replay_start,
            "warmup_start": days[0],
            "initial_cash_cnh": "150000",
            "transaction_cost_bps": "5",
        },
        "monitoring_generations": {core_mf_strategy.KEY: 1},
    }
    docs, obs, _ = core_mf_monitoring.calculate(AppSettings(data_dir=tmp_path), config, calc_root, inputs)
    doc_keys = {d["point_key"] for d in docs}
    assert f"detail/{core_mf_strategy.KEY}" in doc_keys
    assert f"report/{core_mf_strategy.KEY}" in doc_keys
    assert f"asset/{core_mf_strategy.SIGNAL_ASSET_ID}" in doc_keys
    assert any(o["family"] == "tracked_strategy_nav" for o in obs)
    assert any(o["family"] == "tracked_strategy_allocation" for o in obs)
    assert (calc_root / "core_mf_58" / "validation.json").exists()

    detail_doc = json.loads(next(d["payload"] for d in docs if d["point_key"] == f"detail/{core_mf_strategy.KEY}"))
    assert detail_doc["accounting_currency"] == "USD"
    assert detail_doc["current_allocation"]["target_known_through"] == days[-1]

    # Verify strategy_asset_monitoring evidence() and series() work via in-memory fake analytics.
    class _FakeAnalytics:
        def __init__(self) -> None:
            self._docs = {d["point_key"]: d for d in docs}
            self._obs = obs

        def latest(self, source: str):
            return {"version": "v1", "published_at": "2026-12-12T00:00:00+00:00"}

        def document(self, source: str, key: str):
            doc = self._docs.get(key)
            return (doc, {"version": "v1"}) if doc else None

        def pinned_rows(self, table: str, source: str, version: str, *, family: str, entity: str, limit: int, order: Any):
            matched = [o for o in self._obs if o["family"] == family and o["entity"] == entity]
            return list(reversed(matched[-limit:]))

    store = SQLiteStore(tmp_path / "state.db")
    store.initialize()
    cfg_path = tmp_path / "monitoring.json"
    cfg_path.write_text(json.dumps(config), encoding="utf-8")
    plan = live_plan(AppSettings(data_dir=tmp_path, strategy_monitoring_config_path=cfg_path), store)
    ev = asset_evidence(_FakeAnalytics(), plan)
    assert ev[core_mf_strategy.SIGNAL_ASSET_ID]["status"] == "published"
    ser = series(_FakeAnalytics(), core_mf_strategy.SIGNAL_ASSET_ID, "SPY", limit=30)
    assert ser["available"] is True
    assert len(ser["rows"]) > 0


def test_execution_registry_and_combine_targets_enforce_paper_guards(tmp_path: Path) -> None:
    settings = AppSettings(data_dir=tmp_path)
    defn = core_mf_strategy.definition()
    # Fails closed before all 58 ETFs are admitted.
    assert allocation_contract_issue(defn, settings) is not None

    # Publish all 58 instruments on paper DU account -> clears allocation_contract_issue.
    instruments = core_mf_strategy.universe_instruments()
    publish_registry(
        settings,
        _paper_entries_for(instruments, account="DU8959779"),
        account="DU8959779",
        reason="Test 58-ETF paper admission",
    )
    assert allocation_contract_issue(defn, settings) is None
    assert ExecutionRegistry(settings).receipt(instruments)["account"] == "DU8959779"
    assert len(ExecutionRegistry(settings).resolve(instruments, account="DU8959779")) == 58

    # BIL/SGOV sweep > 45% is allowed by combine_targets, while risky ETF > 45% is still rejected.
    combined = combine_targets(
        {"s1": Decimal("1")},
        {
            "s1": [
                AllocationTarget(symbol="BIL", target_weight=Decimal("0.80"), sleeve="s1", rationale="sweep"),
                AllocationTarget(symbol="SPY", target_weight=Decimal("0.19"), sleeve="s1", rationale="risky"),
            ]
        },
        sleeve="combined",
    )
    assert {t.symbol: t.target_weight for t in combined} == {"BIL": Decimal("0.80"), "SPY": Decimal("0.19")}

    with pytest.raises(ValueError, match="45% portfolio limit"):
        combine_targets(
            {"s1": Decimal("1")},
            {"s1": [AllocationTarget(symbol="SPY", target_weight=Decimal("0.50"), sleeve="s1", rationale="risky")]},
            sleeve="combined",
        )


def test_admit_paper_execution_registry_dry_run_and_paper_guard(tmp_path: Path) -> None:
    import gzip
    from scripts.admit_paper_execution_registry import main as admit_main
    from systematic_trading.lean.contracts import sha256
    from systematic_trading.market_data.analytics_store import encode

    with pytest.raises(ValueError, match="Paper-only guard"):
        admit_main(["--account", "U1234567", "--dry-run"])

    gov_root = tmp_path / "governance"
    (gov_root / "audits").mkdir(parents=True, exist_ok=True)
    (gov_root / "bars").mkdir(parents=True, exist_ok=True)
    manifest_files: dict[str, str] = {}
    for sym in core_mf_strategy.universe_instruments():
        audit_rel = f"audits/{sym}.json"
        bars_rel = f"bars/{sym}.jsonl.gz"
        (gov_root / audit_rel).write_text(encode({"symbol": sym, "status": "audited_with_limitations"}), encoding="utf-8")
        manifest_files[audit_rel] = sha256(gov_root / audit_rel)
        row = json.dumps({
            "trade_date": "2026-12-10",
            "symbol": sym,
            "adjusted_open": 100.0,
            "adjusted_high": 101.0,
            "adjusted_low": 99.0,
            "adjusted_close": 100.5,
            "raw_open": 100.0,
            "raw_high": 101.0,
            "raw_low": 99.0,
            "raw_close": 100.5,
            "raw_volume": 100000,
        }) + "\n"
        with gzip.open(gov_root / bars_rel, "wt", encoding="utf-8") as fh:
            fh.write(row)
        manifest_files[bars_rel] = sha256(gov_root / bars_rel)

    manifest_path = gov_root / "manifest.json"
    manifest_path.write_text(encode(manifest_files), encoding="utf-8")
    batch = sha256(manifest_path)

    rc = admit_main([
        "--account", "DU8959779",
        "--governed-root", str(gov_root),
        "--governed-batch", batch,
        "--dry-run",
    ])
    assert rc == 0


def test_admit_paper_execution_registry_publishes_all_58_symbols_with_real_schemas(
    tmp_path: Path, monkeypatch
) -> None:
    from datetime import UTC, datetime
    import gzip
    import scripts.admit_paper_execution_registry as admit_mod
    from systematic_trading.lean.contracts import sha256
    from systematic_trading.market_data.analytics_store import encode

    gov_root = tmp_path / "governance"
    (gov_root / "audits").mkdir(parents=True, exist_ok=True)
    (gov_root / "bars").mkdir(parents=True, exist_ok=True)
    manifest_files: dict[str, str] = {}
    for sym in core_mf_strategy.universe_instruments():
        audit_rel = f"audits/{sym}.json"
        bars_rel = f"bars/{sym}.jsonl.gz"
        (gov_root / audit_rel).write_text(encode({"symbol": sym, "status": "audited_with_limitations"}), encoding="utf-8")
        manifest_files[audit_rel] = sha256(gov_root / audit_rel)
        row = json.dumps({
            "trade_date": "2026-12-10",
            "symbol": sym,
            "adjusted_open": 100.0,
            "adjusted_high": 101.0,
            "adjusted_low": 99.0,
            "adjusted_close": 100.5,
            "raw_open": 100.0,
            "raw_high": 101.0,
            "raw_low": 99.0,
            "raw_close": 100.5,
            "raw_volume": 100000,
        }) + "\n"
        with gzip.open(gov_root / bars_rel, "wt", encoding="utf-8") as fh:
            fh.write(row)
        manifest_files[bars_rel] = sha256(gov_root / bars_rel)

    manifest_path = gov_root / "manifest.json"
    manifest_path.write_text(encode(manifest_files), encoding="utf-8")
    batch = sha256(manifest_path)

    test_settings = AppSettings(data_dir=tmp_path)
    monkeypatch.setattr(admit_mod, "AppSettings", lambda: test_settings)

    def fake_qualify(settings, funds_list, *, client_id=281):
        out = {}
        for idx, fund in enumerate(funds_list, start=1):
            sym = fund["symbol"]
            out[sym] = {
                "status": "identity_verified",
                "lookup": {"secIdType": "ISIN", "secId": fund["isin"]},
                "details": {
                    "contract": {
                        "conId": 5000 + idx,
                        "symbol": sym,
                        "secType": "STK",
                        "currency": "USD",
                        "primaryExchange": fund["primary_exchange"],
                    },
                    "validExchanges": "SMART,ARCA,NYSE",
                    "minSize": "1",
                    "sizeIncrement": "1",
                    "minTick": "0.01",
                    "orderTypes": "LMT,MKT",
                    "timeZoneId": "US/Eastern",
                    "stockType": "ETF",
                },
            }
        return {"funds": out}

    now_iso = datetime.now(UTC).isoformat()

    def fake_preview(settings, identities, *, account, client_id=283):
        return {
            sym: {
                "kind": "ib_paper_what_if",
                "what_if": True,
                "account": account,
                "con_id": ident["details"]["contract"]["conId"],
                "captured_at": now_iso,
                "state": {"status": "PreSubmitted", "initMarginAfter": "100.0", "maintMarginAfter": "100.0", "warningText": ""},
                "errors": [],
            }
            for sym, ident in identities.items()
        }

    monkeypatch.setattr(admit_mod, "qualify_funds", fake_qualify)
    monkeypatch.setattr(admit_mod, "preview_permissions", fake_preview)

    rc = admit_mod.main([
        "--account", "DU8959779",
        "--governed-root", str(gov_root),
        "--governed-batch", batch,
    ])
    assert rc == 0
    reg = ExecutionRegistry(test_settings)
    assert reg.document["entries"]["SGOV"]["fund"]["primary_exchange"] == "NYSE"
    assert len(reg.resolve(core_mf_strategy.universe_instruments(), account="DU8959779")) == 58


def test_frozen_signals_match_experiments_round3_engine() -> None:
    import numpy as np
    from systematic_trading.experiments import signals as exp_signals
    from systematic_trading.experiments.cash_sweep import apply_long_only_and_cash_sweep as exp_sweep
    from systematic_trading.experiments.data import GovernedPanel, compute_causal_carry_and_session_returns
    from systematic_trading.experiments.spec import CashSweepSpec, MandateSpec, SignalCandidateSpec
    from systematic_trading.research.strategy_dependencies import definition_fingerprint

    defn = core_mf_strategy.definition()
    assert definition_fingerprint(defn) == "f39f51ba65a15ae1ef8b1f3b09e22c7b30a579e7595e73b032f9d275aeb3af22"

    adj_dict, raw_dict, _, _, days = _synthetic_58_inputs(n_days=340)
    core_panel = core_mf_strategy.build_panel_from_rows(adj_dict, raw_dict)
    n_days, n_syms = len(core_panel.days), len(core_panel.symbols)
    dummy_ones = np.ones((n_days, n_syms), dtype=np.float64)
    dummy_adv = np.full((n_days, n_syms), 20_000_000.0, dtype=np.float64)
    carry, on_ret, id_ret = compute_causal_carry_and_session_returns(
        core_panel.adj_open,
        core_panel.adj_close,
        core_panel.adj_close,
        np.nan_to_num(core_panel.daily_returns, nan=0.0),
    )
    exp_panel = GovernedPanel(
        days=core_panel.days,
        day_index=core_panel.day_index,
        symbols=core_panel.symbols,
        symbol_index=core_panel.symbol_index,
        adj_open=core_panel.adj_open,
        adj_high=core_panel.adj_close,
        adj_low=core_panel.adj_open,
        adj_close=core_panel.adj_close,
        raw_open=core_panel.adj_open,
        raw_high=core_panel.adj_close,
        raw_low=core_panel.adj_open,
        raw_close=core_panel.adj_close,
        raw_volume=dummy_ones,
        daily_returns=core_panel.daily_returns,
        rolling_vol_20=core_panel.rolling_vol_20,
        rolling_vol_63=core_panel.rolling_vol_63,
        trailing_carry_256=carry,
        overnight_returns=on_ret,
        intraday_returns=id_ret,
        adv_dollars_20=dummy_adv,
        median_dollars_63=dummy_adv,
        min_dollars_63=dummy_adv,
        admitted_at_close=core_panel.admitted_at_close,
        quarantined_symbols=frozenset(),
        batch=core_panel.batch,
        root=core_panel.root,
        used_files={},
        inventory={},
    )
    exp_raw = exp_signals.compute_raw_risky_weights(
        exp_panel,
        SignalCandidateSpec(
            name="r3_ens_50_25_25",
            family="core_mf_ensemble_v1",
            params={"w_core_sat": 0.50, "w_canary_mf": 0.25, "w_aw_mf": 0.25},
        ),
        sweep_symbols=core_mf_strategy.SWEEP_SYMBOLS,
    )
    exp_proj, _ = exp_sweep(
        exp_raw,
        exp_panel,
        MandateSpec(max_single_risky_weight=0.25),
        CashSweepSpec(enabled=True, sweep_symbol="BIL", fallback_sweep_symbol="SGOV", cash_reserve=0.01),
    )
    _, frozen_proj, _ = core_mf_strategy._compute_targets_matrix(core_panel)
    assert np.max(np.abs(frozen_proj - exp_proj)) < 1e-12


def test_load_inputs_handles_governed_dict_rows_and_zero_volume_sessions(tmp_path: Path) -> None:
    import gzip
    from systematic_trading.lean.contracts import sha256
    from systematic_trading.market_data.analytics_store import encode

    gov_root = tmp_path / "gov"
    (gov_root / "audits").mkdir(parents=True, exist_ok=True)
    (gov_root / "bars").mkdir(parents=True, exist_ok=True)
    days: list[str] = []
    cur = date(2024, 1, 2)
    while len(days) < 80:
        if is_us_trading_day(cur):
            days.append(cur.isoformat())
        cur += timedelta(days=1)

    manifest_files: dict[str, str] = {}
    for sym in core_mf_strategy.universe_instruments():
        audit_rel = f"audits/{sym}.json"
        bars_rel = f"bars/{sym}.jsonl.gz"
        (gov_root / audit_rel).write_text(encode({"symbol": sym, "status": "audited_with_limitations"}), encoding="utf-8")
        manifest_files[audit_rel] = sha256(gov_root / audit_rel)
        with gzip.open(gov_root / bars_rel, "wt", encoding="utf-8") as fh:
            # USO ends 2 sessions earlier to test common-session tail alignment.
            sym_days = days[:-2] if sym == "USO" else days
            for idx, day_str in enumerate(sym_days):
                # Early zero-volume day for DBMF/CPER should be preserved as unadmitted, never crash load_inputs.
                vol = 0 if (sym in {"DBMF", "CPER"} and idx == 0) else 200_000
                fh.write(
                    json.dumps(
                        {
                            "trade_date": day_str,
                            "symbol": sym,
                            "adjusted_open": 100.0,
                            "adjusted_high": 101.0,
                            "adjusted_low": 99.0,
                            "adjusted_close": 100.5,
                            "raw_open": 100.0,
                            "raw_high": 101.0,
                            "raw_low": 99.0,
                            "raw_close": 100.5,
                            "raw_volume": vol,
                        }
                    )
                    + "\n"
                )
        manifest_files[bars_rel] = sha256(gov_root / bars_rel)

    manifest_path = gov_root / "manifest.json"
    manifest_path.write_text(encode(manifest_files), encoding="utf-8")
    batch = sha256(manifest_path)

    class _FakeAnalytics:
        def latest(self, source: str):
            assert source == "governance/catalog"
            return {"version": batch, "provenance": json.dumps({"root": str(gov_root)})}

    inputs = core_mf_strategy.load_inputs(
        AppSettings(data_dir=tmp_path),
        _FakeAnalytics(),
        {"calculation": {"warmup_start": days[0], "end_date": days[-1]}},
    )
    assert inputs["provenance"]["end_date"] == days[-3]
    assert inputs["provenance"]["latest_by_symbol"]["USO"] == days[-3]
    assert inputs["provenance"]["latest_by_symbol"]["SPY"] == days[-1]
    assert all(bars[-1]["trade_date"] == days[-3] for bars in inputs["adjusted_bars"].values())
    assert len(inputs["adjusted_bars"]["DBMF"]) == len(days) - 2
    assert len(inputs["raw_bars"]["DBMF"]) == len(days) - 3
    assert len(inputs["raw_bars"]["SPY"]) == len(days) - 2
    panel = core_mf_strategy.build_panel_from_rows(
        inputs["adjusted_bars"],
        inputs["raw_bars"],
        min_adjusted_history_sessions=10,
        min_raw_activity_sessions=5,
        min_median_dollar_volume_63d=1_000_000.0,
        min_daily_dollar_volume_63d=100_000.0,
    )
    dbmf_j = panel.symbol_index["DBMF"]
    spy_j = panel.symbol_index["SPY"]
    # Zero-volume on day 0 prevents DBMF from completing 63-session median liquidity/raw window on day 62 while SPY passes.
    assert bool(panel.admitted_at_close[62, spy_j]) is True
    assert bool(panel.admitted_at_close[62, dbmf_j]) is False


def test_decision_input_session_and_live_rebalance_allow_zero_volume_for_core_mf_58(tmp_path: Path) -> None:
    import gzip
    import math
    from systematic_trading.domain.enums import OrderType
    from systematic_trading.domain.market import FXRate
    from systematic_trading.domain.portfolio import CashBalance
    from systematic_trading.execution.broker import InteractiveBrokersAdapter
    from systematic_trading.lean.contracts import sha256
    from systematic_trading.live import LiveAccountSnapshotInput, build_sota_live_rebalance_plan
    from systematic_trading.market_data.analytics_store import encode
    from systematic_trading.portfolio.decision_inputs import DecisionInputSession

    gov_root = tmp_path / "governance"
    (gov_root / "audits").mkdir(parents=True, exist_ok=True)
    (gov_root / "bars").mkdir(parents=True, exist_ok=True)

    days: list[str] = []
    cur = date(2024, 1, 2)
    while len(days) < 300:
        if is_us_trading_day(cur):
            days.append(cur.isoformat())
        cur += timedelta(days=1)

    instruments = core_mf_strategy.universe_instruments()
    manifest_files: dict[str, str] = {}
    for sym_idx, sym in enumerate(instruments):
        audit_rel = f"audits/{sym}.json"
        bars_rel = f"bars/{sym}.jsonl.gz"
        (gov_root / audit_rel).write_text(encode({"symbol": sym, "status": "audited_with_limitations"}), encoding="utf-8")
        manifest_files[audit_rel] = sha256(gov_root / audit_rel)
        with gzip.open(gov_root / bars_rel, "wt", encoding="utf-8") as fh:
            drift = 0.0007 if sym in {"SPY", "QUAL", "USMV", "GLD", "DBMF", "KMLM", "CTA"} else 0.0002
            price = 100.0
            for d_idx, day_str in enumerate(days):
                # Mirror live CPER / DBMF / KMLM early post-inception zero-volume sessions.
                vol = 0.0 if (sym in {"CPER", "DBMF", "KMLM"} and d_idx < 5) else 200_000.0
                ret = drift + 0.008 * math.sin(0.37 * d_idx + sym_idx)
                price = round(price * (1.0 + ret), 4)
                px = price
                fh.write(
                    json.dumps(
                        {
                            "trade_date": day_str,
                            "symbol": sym,
                            "adjusted_open": px,
                            "adjusted_high": px * 1.005,
                            "adjusted_low": px * 0.995,
                            "adjusted_close": px,
                            "raw_open": px,
                            "raw_high": px * 1.005,
                            "raw_low": px * 0.995,
                            "raw_close": px,
                            "raw_volume": vol,
                            "source_volume": vol,
                        }
                    )
                    + "\n"
                )
        manifest_files[bars_rel] = sha256(gov_root / bars_rel)

    manifest_path = gov_root / "manifest.json"
    manifest_path.write_text(encode(manifest_files), encoding="utf-8")
    batch = sha256(manifest_path)

    class _FakeAnalytics:
        def latest(self, source: str):
            assert source == "governance/catalog"
            return {"version": batch, "provenance": json.dumps({"root": str(gov_root)})}

    mon_cfg = tmp_path / "monitoring.json"
    mon_cfg.write_text(json.dumps({"calculation": {"warmup_start": days[0]}}), encoding="utf-8")
    settings = AppSettings(
        database_path=tmp_path / "live.db",
        data_dir=tmp_path,
        strategy_monitoring_config_path=mon_cfg,
        require_governed_decision_inputs=True,
    )

    session = DecisionInputSession(settings, days[-1], analytics=_FakeAnalytics())
    # 1. Default strict mode preserves fail-closed rejection for legacy audited_etf_activity strategies.
    with pytest.raises(ValueError, match="Unsupported audited observation: \\('CPER'"):
        session.load(["CPER"], raw_activity=True, allow_zero_volume=False)

    # 2. allow_zero_volume=True accepts genuine zero-volume historical bars for Core-MF 58...
    adj, marks, receipt, raw = session.load(list(instruments), raw_activity=True, allow_zero_volume=True)
    assert len(adj["CPER"]) == len(days)
    assert raw["CPER"][0].volume == 0
    assert receipt["raw_activity_contract"] == "raw_dollar_adjusted_direction_v1"

    # ...while still failing closed on missing, negative, fractional, or invalid-price rows.
    from systematic_trading.portfolio.decision_inputs import _audited_bar_allow_zero_volume

    valid_row = {
        "symbol": "CPER",
        "trade_date": days[0],
        "adjusted_open": 24.4,
        "adjusted_high": 24.5,
        "adjusted_low": 24.3,
        "adjusted_close": 24.42,
        "raw_open": 24.4,
        "raw_high": 24.5,
        "raw_low": 24.3,
        "raw_close": 24.42,
        "raw_volume": 0.0,
    }
    assert _audited_bar_allow_zero_volume(valid_row, raw=True)["volume"] == 0
    for bad_key, bad_val in [("raw_volume", None), ("raw_volume", -1), ("raw_close", 0)]:
        bad = dict(valid_row, **{bad_key: bad_val})
        with pytest.raises(ValueError, match="Unsupported audited observation"):
            _audited_bar_allow_zero_volume(bad, raw=True)
    with pytest.raises(ValueError, match="Fractional raw volume unsupported"):
        _audited_bar_allow_zero_volume(dict(valid_row, raw_volume=1.5), raw=True)

    # 3. End-to-end live rebalance plan succeeds for phase3_r3_core_mf_ensemble_v1 without errors.
    store = SQLiteStore(settings.database_path)
    store.initialize()
    as_of = date.fromisoformat(days[-1])
    store.upsert_fx_rate(FXRate(rate_date=as_of, base_currency=Currency.USD, rate=Decimal("7.20")))
    publish_registry(
        settings,
        _paper_entries_for(instruments, account="DU8959779"),
        account="DU8959779",
        reason="Test 58-ETF paper admission",
    )
    snapshot = LiveAccountSnapshotInput(cash=[CashBalance(currency=Currency.CNH, amount=Decimal("1000000"))])
    plan = build_sota_live_rebalance_plan(
        store=store,
        broker=InteractiveBrokersAdapter(settings),
        account_snapshot=snapshot,
        decision_date=as_of,
        environment=OrderEnvironment.PAPER,
        order_type=OrderType.TWAP,
        queue=False,
        definition=core_mf_strategy.definition(),
        decision_session=session,
    )
    assert plan.validation_issues == []
    assert any(t.target_weight > 0 for t in plan.proposal.targets)
    assert plan.proposal.orders
