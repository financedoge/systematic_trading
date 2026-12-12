from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import numpy as np
import pytest

from systematic_trading.experiments.cash_sweep import apply_long_only_and_cash_sweep
from systematic_trading.experiments.data import GovernedPanel, compute_causal_carry_and_session_returns
from systematic_trading.experiments.metrics import risk_free_slice
from systematic_trading.experiments.signals import SIGNAL_REGISTRY, compute_raw_risky_weights
from systematic_trading.experiments.spec import (
    CashSweepSpec,
    MandateSpec,
    SUPPORTED_58_ETF_POOL,
    SignalCandidateSpec,
    load_experiment_spec,
)
from systematic_trading.live.trading_calendar import is_us_trading_day


def _make_r3_panel(n_days: int = 340, *, admit_mf_from: int = 280) -> GovernedPanel:
    symbols = (
        "SPY",
        "USMV",
        "QUAL",
        "EFA",
        "HYG",
        "IEF",
        "TLT",
        "TIP",
        "GLD",
        "DBC",
        "DBMF",
        "KMLM",
        "CTA",
        "BIL",
        "SGOV",
    )
    days: list[str] = []
    cur = date(2019, 1, 2)
    while len(days) < n_days:
        if is_us_trading_day(cur):
            days.append(cur.isoformat())
        cur += timedelta(days=1)

    n_syms = len(symbols)
    adj_open = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    adj_close = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    raw_open = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    raw_close = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    raw_volume = np.full((n_days, n_syms), 4_000_000.0, dtype=np.float64)
    daily_returns = np.zeros((n_days, n_syms), dtype=np.float64)

    drifts = {
        "SPY": 0.00055,
        "USMV": 0.00045,
        "QUAL": 0.00060,
        "EFA": 0.00040,
        "HYG": 0.00025,
        "IEF": 0.00022,
        "TLT": 0.00030,
        "TIP": 0.00018,
        "GLD": 0.00042,
        "DBC": -0.00040,
        "DBMF": 0.00035,
        "KMLM": 0.00032,
        "CTA": 0.00030,
        "BIL": 0.00008,
        "SGOV": 0.00009,
    }
    admitted = np.ones((n_days, n_syms), dtype=bool)
    sgov_idx = symbols.index("SGOV")
    admitted[:admit_mf_from, sgov_idx] = False
    for mf_sym in ("DBMF", "KMLM", "CTA"):
        admitted[:admit_mf_from, symbols.index(mf_sym)] = False

    for t in range(1, n_days):
        for j, sym in enumerate(symbols):
            r = drifts[sym]
            adj_open[t, j] = adj_close[t - 1, j]
            adj_close[t, j] = adj_close[t - 1, j] * (1.0 + r)
            daily_returns[t, j] = r
            raw_open[t, j] = adj_open[t, j]
            raw_close[t, j] = adj_close[t, j]
            if not admitted[t, j]:
                daily_returns[t, j] = np.nan

    carry, on_ret, id_ret = compute_causal_carry_and_session_returns(
        adj_open, adj_close, raw_close, np.nan_to_num(daily_returns, nan=0.0)
    )
    vol20 = np.full((n_days, n_syms), 0.14, dtype=np.float64)
    vol63 = np.full((n_days, n_syms), 0.14, dtype=np.float64)
    adv = np.full((n_days, n_syms), 500_000_000.0, dtype=np.float64)

    return GovernedPanel(
        days=tuple(days),
        day_index={d: i for i, d in enumerate(days)},
        symbols=symbols,
        symbol_index={s: i for i, s in enumerate(symbols)},
        adj_open=adj_open,
        adj_high=np.maximum(adj_open, adj_close),
        adj_low=np.minimum(adj_open, adj_close),
        adj_close=adj_close,
        raw_open=raw_open,
        raw_high=np.maximum(raw_open, raw_close),
        raw_low=np.minimum(raw_open, raw_close),
        raw_close=raw_close,
        raw_volume=raw_volume,
        daily_returns=daily_returns,
        rolling_vol_20=vol20,
        rolling_vol_63=vol63,
        trailing_carry_256=carry,
        overnight_returns=on_ret,
        intraday_returns=id_ret,
        adv_dollars_20=adv,
        median_dollars_63=adv,
        min_dollars_63=adv * 0.5,
        admitted_at_close=admitted,
        quarantined_symbols=frozenset(),
        batch="r3-test-batch",
        root="r3-test-root",
        used_files={},
        inventory={},
    )


def test_risk_free_slice_falls_back_from_sgov_to_bil_when_missing() -> None:
    panel = _make_r3_panel(n_days=320, admit_mf_from=280)
    rf = risk_free_slice(
        panel,
        sweep_symbol="SGOV",
        fallback_sweep_symbol="BIL",
        start_idx=260,
        end_idx=309,
    )
    assert rf[0] == pytest.approx(0.00008, abs=1e-9)
    assert rf[-1] == pytest.approx(0.00009, abs=1e-9)


def test_core_mf_sleeves_route_pre_2020_fallback_and_post_2020_managed_futures() -> None:
    admit_day = 280
    panel = _make_r3_panel(n_days=340, admit_mf_from=admit_day)
    mandate = MandateSpec(max_single_risky_weight=0.25)
    sweep = CashSweepSpec(enabled=True, sweep_symbol="BIL", fallback_sweep_symbol="SGOV", cash_reserve=0.01)

    for family in (
        "core_satellite_mf_v1",
        "canary_mf_dual_momentum_v1",
        "risk_balanced_mf_all_weather_v1",
        "core_mf_ensemble_v1",
    ):
        assert family in SIGNAL_REGISTRY
        raw_w = compute_raw_risky_weights(panel, SignalCandidateSpec(name=family, family=family))
        proj, _ = apply_long_only_and_cash_sweep(raw_w, panel, mandate, sweep)
        assert np.all(proj >= -1e-12)
        assert np.all(proj.sum(axis=1) <= 1.0 + 1e-12)
        risky_mask = np.array([s not in {"BIL", "SGOV"} for s in panel.symbols], dtype=bool)
        assert np.all(proj[:, risky_mask].max(axis=1) <= 0.25 + 1e-12)

    core_w = compute_raw_risky_weights(
        panel, SignalCandidateSpec(name="core_sat", family="core_satellite_mf_v1")
    )
    dbmf_j = panel.symbol_index["DBMF"]
    kmlm_j = panel.symbol_index["KMLM"]
    cta_j = panel.symbol_index["CTA"]
    # Strictly causal: zero Managed Futures before admission day, active after admission day.
    assert core_w[admit_day - 5, dbmf_j] == 0.0
    assert core_w[admit_day - 5, kmlm_j] == 0.0
    assert core_w[admit_day - 5, cta_j] == 0.0
    assert core_w[-1, dbmf_j] > 0.0
    assert core_w[-1, kmlm_j] > 0.0
    assert core_w[-1, cta_j] > 0.0


def test_round3_toml_specs_validate_against_full_58_etf_pool() -> None:
    r3_specs = (
        Path("config/experiments/phase3_r3_core_satellite_mf_v1.toml"),
        Path("config/experiments/phase3_r3_canary_mf_v1.toml"),
        Path("config/experiments/phase3_r3_all_weather_mf_v1.toml"),
        Path("config/experiments/phase3_r3_core_mf_ensemble_v1.toml"),
    )
    for spec_path in r3_specs:
        spec, _ = load_experiment_spec(spec_path)
        assert spec.data.allow_subset_universe is False
        assert set(spec.data.universe_symbols) == set(SUPPORTED_58_ETF_POOL)
        assert spec.mandate.long_only is True
        assert spec.mandate.allow_leveraged_etfs is False
        assert spec.mandate.max_gross_exposure <= 1.0
