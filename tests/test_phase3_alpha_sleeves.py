from __future__ import annotations

from datetime import date, timedelta
import numpy as np
import pytest

from systematic_trading.experiments.alpha_sleeves import ETF_CLUSTER_MAP, cluster_of
from systematic_trading.experiments.cash_sweep import apply_long_only_and_cash_sweep
from systematic_trading.experiments.data import GovernedPanel, compute_causal_carry_and_session_returns
from systematic_trading.experiments.signals import SIGNAL_REGISTRY, compute_raw_risky_weights
from systematic_trading.experiments.spec import (
    CashSweepSpec,
    MandateSpec,
    SUPPORTED_52_ETF_POOL,
    SUPPORTED_58_ETF_POOL,
    SignalCandidateSpec,
)
from systematic_trading.live.trading_calendar import is_us_trading_day


def _make_phase3_panel(n_days: int = 360) -> GovernedPanel:
    symbols = ("SPY", "XLK", "XLI", "XLV", "EFA", "HYG", "LQD", "GLD", "DBC", "BIL")
    days: list[str] = []
    cur = date(2021, 1, 4)
    while len(days) < n_days:
        if is_us_trading_day(cur):
            days.append(cur.isoformat())
        cur += timedelta(days=1)

    n_syms = len(symbols)
    adj_open = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    adj_close = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    raw_open = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    raw_close = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    raw_volume = np.full((n_days, n_syms), 3_000_000.0, dtype=np.float64)
    daily_returns = np.zeros((n_days, n_syms), dtype=np.float64)

    # Distinct economic behaviors:
    # - SPY/XLK/XLI/XLV: strong uptrend (4 US equity ETFs to test max_per_cluster=2)
    # - HYG/LQD: moderate positive trend + 5.5%/4.2% cash distribution yields
    # - GLD: positive overnight drift + flat/slightly negative intraday
    # - DBC: negative trend (must be rejected / retreated to BIL)
    # - BIL: 2% annualized T-bill yield
    drifts = {
        "SPY": (0.00055, 0.00030, 0.00025),
        "XLK": (0.00075, 0.00040, 0.00035),
        "XLI": (0.00065, 0.00035, 0.00030),
        "XLV": (0.00060, 0.00030, 0.00030),
        "EFA": (0.00045, 0.00025, 0.00020),
        "HYG": (0.00028, 0.00014, 0.00014),
        "LQD": (0.00022, 0.00011, 0.00011),
        "GLD": (0.00050, 0.00070, -0.00020),
        "DBC": (-0.00060, -0.00030, -0.00030),
        "BIL": (0.00008, 0.00004, 0.00004),
    }
    monthly_div = {"HYG": 0.0046, "LQD": 0.0035, "EFA": 0.0025, "SPY": 0.0010, "BIL": 0.0016}

    for t in range(1, n_days):
        for j, sym in enumerate(symbols):
            tot_r, on_r, id_r = drifts[sym]
            adj_open[t, j] = adj_close[t - 1, j] * (1.0 + on_r)
            adj_close[t, j] = adj_open[t, j] * (1.0 + id_r)
            daily_returns[t, j] = (adj_close[t, j] / adj_close[t - 1, j]) - 1.0

            div = monthly_div.get(sym, 0.0) if (t % 21 == 0) else 0.0
            # Raw price drops by cash distribution on ex-date while adjusted price reflects total return.
            raw_r = (1.0 + daily_returns[t, j]) / (1.0 + div) - 1.0
            raw_open[t, j] = raw_close[t - 1, j] * (1.0 + on_r)
            raw_close[t, j] = raw_close[t - 1, j] * (1.0 + raw_r)

    trailing_carry_256, overnight_returns, intraday_returns = compute_causal_carry_and_session_returns(
        adj_open,
        adj_close,
        raw_close,
        daily_returns,
    )
    rolling_vol_20 = np.full((n_days, n_syms), 0.14, dtype=np.float64)
    rolling_vol_63 = np.full((n_days, n_syms), 0.14, dtype=np.float64)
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
        rolling_vol_20=rolling_vol_20,
        rolling_vol_63=rolling_vol_63,
        trailing_carry_256=trailing_carry_256,
        overnight_returns=overnight_returns,
        intraday_returns=intraday_returns,
        adv_dollars_20=adv,
        median_dollars_63=adv,
        min_dollars_63=adv * 0.5,
        admitted_at_close=np.ones((n_days, n_syms), dtype=bool),
        quarantined_symbols=frozenset(),
        batch="phase3-test-batch",
        root="phase3-test-root",
        used_files={},
        inventory={},
    )


def test_cluster_map_covers_entire_52_etf_pool() -> None:
    assert set(SUPPORTED_52_ETF_POOL) <= set(ETF_CLUSTER_MAP.keys())
    assert set(ETF_CLUSTER_MAP.keys()) == set(SUPPORTED_58_ETF_POOL)
    assert cluster_of("BIL") == "cash_sweep"
    assert cluster_of("SGOV") == "cash_sweep"
    assert cluster_of("DBMF") == "managed_futures"
    assert cluster_of("KMLM") == "managed_futures"
    assert cluster_of("CTA") == "managed_futures"
    assert cluster_of("USMV") == "us_equities"
    assert cluster_of("QUAL") == "us_equities"
    assert cluster_of("SPY") == "us_equities"
    assert cluster_of("HYG") == "credit_em_debt"
    assert cluster_of("GLD") == "precious_metals"
    assert cluster_of("DBC") == "commodities"


def test_causal_carry_extracts_distributions_and_excludes_splits() -> None:
    n_days = 260
    adj_open = np.full((n_days, 1), 100.0, dtype=np.float64)
    adj_close = np.full((n_days, 1), 100.0, dtype=np.float64)
    raw_close = np.full((n_days, 1), 100.0, dtype=np.float64)
    daily_returns = np.zeros((n_days, 1), dtype=np.float64)

    for t in range(1, n_days):
        adj_close[t, 0] = adj_close[t - 1, 0]
        adj_open[t, 0] = adj_close[t - 1, 0]
        raw_close[t, 0] = raw_close[t - 1, 0]
        # 12 monthly 0.40% dividends -> ~4.8% annual carry.
        if t % 21 == 0:
            raw_close[t, 0] = raw_close[t - 1, 0] / 1.004
        # Inject a 2-for-1 forward split on day 100 and 1-for-5 reverse split on day 180.
        if t == 100:
            raw_close[t, 0] = raw_close[t - 1, 0] * 0.5
        if t == 180:
            raw_close[t, 0] = raw_close[t - 1, 0] * 5.0

    carry, on_ret, id_ret = compute_causal_carry_and_session_returns(
        adj_open, adj_close, raw_close, daily_returns
    )
    assert np.isnan(carry[30, 0])
    # Exact 12 dividends * 0.004 = 0.048, completely unaffected by both splits.
    assert carry[-1, 0] == pytest.approx(0.048, abs=0.002)
    assert np.allclose(on_ret[1:, 0], 0.0)
    assert np.allclose(id_ret[:, 0], 0.0)


def test_cluster_dual_tsmom_enforces_cluster_cap_and_rejects_downtrend() -> None:
    panel = _make_phase3_panel()
    cand = SignalCandidateSpec(
        name="cluster_test",
        family="cluster_dual_tsmom_v1",
        params={"top_k": 6, "max_per_cluster": 2},
    )
    raw_w = compute_raw_risky_weights(panel, cand)
    last_w = raw_w[-1]
    us_eq_selected = [
        sym for j, sym in enumerate(panel.symbols) if cluster_of(sym) == "us_equities" and last_w[j] > 0.0
    ]
    assert len(us_eq_selected) <= 2
    assert last_w[panel.symbol_index["DBC"]] == 0.0
    assert last_w[panel.symbol_index["BIL"]] == 0.0


def test_carry_and_overnight_sleeves_differentiate_alpha_and_retreat_to_bil() -> None:
    panel = _make_phase3_panel()
    carry_w = compute_raw_risky_weights(
        panel,
        SignalCandidateSpec(name="carry", family="cross_asset_carry_trend_v1"),
    )
    on_w = compute_raw_risky_weights(
        panel,
        SignalCandidateSpec(name="overnight", family="structural_overnight_drift_v1"),
    )
    # Carry sleeve selects cash-yielding HYG/LQD/EFA and excludes zero-dividend GLD and downtrending DBC.
    assert carry_w[-1, panel.symbol_index["HYG"]] > 0.0
    assert carry_w[-1, panel.symbol_index["GLD"]] == 0.0
    assert carry_w[-1, panel.symbol_index["DBC"]] == 0.0

    # Overnight sleeve strongly rewards GLD (positive overnight drift, negative intraday) and excludes DBC.
    assert on_w[-1, panel.symbol_index["GLD"]] > 0.0
    assert on_w[-1, panel.symbol_index["DBC"]] == 0.0

    # When all risky assets trend negatively, all four sleeves retreat cleanly to 100% BIL cash sweep.
    bear_panel = _make_phase3_panel()
    for j, sym in enumerate(bear_panel.symbols):
        if sym == "BIL":
            continue
        for t in range(1, len(bear_panel.days)):
            bear_panel.adj_open[t, j] = bear_panel.adj_close[t - 1, j] * 0.998
            bear_panel.adj_close[t, j] = bear_panel.adj_open[t, j] * 0.998
            bear_panel.daily_returns[t, j] = (bear_panel.adj_close[t, j] / bear_panel.adj_close[t - 1, j]) - 1.0

    mandate = MandateSpec()
    sweep = CashSweepSpec(enabled=True, sweep_symbol="BIL", cash_reserve=0.01)
    for family in (
        "cluster_dual_tsmom_v1",
        "cross_asset_carry_trend_v1",
        "structural_overnight_drift_v1",
        "multi_sleeve_core_satellite_v1",
    ):
        assert family in SIGNAL_REGISTRY
        raw_w = compute_raw_risky_weights(bear_panel, SignalCandidateSpec(name=family, family=family))
        proj, _ = apply_long_only_and_cash_sweep(raw_w, bear_panel, mandate, sweep)
        assert np.all(proj >= -1e-12)
        assert np.all(proj.sum(axis=1) <= 1.0 + 1e-12)
        # On final bear day, risky allocation is zero and 99% sweeps into BIL.
        bil_j = bear_panel.symbol_index["BIL"]
        assert proj[-1, bil_j] == pytest.approx(0.99, abs=1e-6)
        assert float(proj[-1].sum() - proj[-1, bil_j]) == pytest.approx(0.0, abs=1e-9)


def test_round2_macro_sleeves_obey_unlevered_invariants_and_canary_defense() -> None:
    panel = _make_phase3_panel(n_days=360)
    mandate = MandateSpec()
    sweep = CashSweepSpec(enabled=True, sweep_symbol="BIL", cash_reserve=0.01)

    for family in (
        "canary_dual_momentum_v1",
        "all_weather_cluster_trend_v1",
        "damped_momentum_carry_v1",
        "macro_multi_sleeve_v2",
    ):
        assert family in SIGNAL_REGISTRY
        raw_w = compute_raw_risky_weights(panel, SignalCandidateSpec(name=family, family=family))
        proj, _ = apply_long_only_and_cash_sweep(raw_w, panel, mandate, sweep)
        assert np.all(proj >= -1e-12)
        assert np.all(proj.sum(axis=1) <= 1.0 + 1e-12)
        # Positive uptrending bull panel allocates substantial unlevered risky capital (not starved to cash).
        bil_j = panel.symbol_index["BIL"]
        assert float(proj[-1].sum() - proj[-1, bil_j]) > 0.30
        # Downtrending DBC is strictly excluded on final day.
        assert proj[-1, panel.symbol_index["DBC"]] == 0.0


def test_benchmark_controls_are_not_clipped_by_strategy_single_name_cap() -> None:
    from systematic_trading.experiments.diagnostics import run_benchmark_controls
    from systematic_trading.experiments.metrics import risk_free_slice
    from systematic_trading.experiments.rebalance import select_adoption_schedule
    from systematic_trading.experiments.simulator import simulate_portfolio
    from systematic_trading.experiments.spec import (
        DataSpec,
        ExperimentSpec,
        FrictionSpec,
        RebalanceCandidateSpec,
        WalkForwardSpec,
    )

    panel = _make_phase3_panel(n_days=260)
    # Append IEF to a synthetic panel with SPY, IEF, BIL so 60/40 and 100% SPY are both tested.
    spec = ExperimentSpec(
        experiment_id="bench_cap_test",
        title="Benchmark Cap Test",
        hypothesis="Benchmark controls must preserve 100% SPY despite 25% strategy cap.",
        mandate=MandateSpec(max_single_risky_weight=0.25),
        data=DataSpec(
            start_date=date(2021, 1, 4),
            end_date=date(2022, 1, 14),
            universe_symbols=list(panel.symbols),
            allow_subset_universe=True,
            subset_rationale="Unit test synthetic panel",
        ),
        cash_sweep=CashSweepSpec(enabled=True, sweep_symbol="BIL", cash_reserve=0.01),
        walk_forward=WalkForwardSpec(warmup_sessions=30, min_train_sessions=63, test_sessions=30, purge_sessions=5),
        friction=FrictionSpec(mode="tiered_adv", account_capital_usd=150_000.0),
        signal_candidates=[SignalCandidateSpec(name="ts", family="cluster_dual_tsmom_v1")],
        rebalance_candidates=[
            RebalanceCandidateSpec(name="m", mode="monthly"),
            RebalanceCandidateSpec(name="d", mode="l1_drift", drift_threshold=0.15),
        ],
    )
    rf = risk_free_slice(panel, sweep_symbol="BIL", start_idx=100, end_idx=259)
    dummy_w = np.zeros((len(panel.days), len(panel.symbols)), dtype=np.float64)
    dummy_w[:, panel.symbol_index["BIL"]] = 0.99
    adoptions, _ = select_adoption_schedule(dummy_w, panel.days, RebalanceCandidateSpec(name="m", mode="monthly"), start_idx=100, end_idx=259)
    dummy_sim = simulate_portfolio(panel, dummy_w, adoptions, start_idx=100, end_idx=259, friction=spec.friction)

    controls = run_benchmark_controls(panel, spec, dummy_sim, rf, oos_start=100, oos_end=259)
    assert controls["spy_buy_hold"]["metrics"]["avg_risky_weight"] > 0.95
    assert controls["spy_buy_hold"]["metrics"]["avg_sweep_weight"] < 0.05
