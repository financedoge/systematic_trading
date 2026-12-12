from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path

import numpy as np
import pytest

from systematic_trading.backtest.reporting import build_backtest_report_data, compute_excess_sharpe
from systematic_trading.experiments.cash_sweep import (
    apply_long_only_and_cash_sweep,
    targets_to_allocation_targets,
)
from systematic_trading.experiments.data import GovernedPanel
from systematic_trading.experiments.metrics import (
    compute_performance_metrics,
    select_candidate_on_training,
)
from systematic_trading.experiments.rebalance import select_adoption_schedule
from systematic_trading.experiments.simulator import simulate_portfolio
from systematic_trading.experiments.spec import (
    CashSweepSpec,
    DataSpec,
    ExperimentSpec,
    FrictionSpec,
    MandateSpec,
    RebalanceCandidateSpec,
    SelectionGuardrailsSpec,
    SignalCandidateSpec,
    SUPPORTED_52_ETF_POOL,
    load_experiment_spec,
)
from systematic_trading.live.trading_calendar import is_us_trading_day


def _make_synthetic_panel(
    n_days: int = 120,
    symbols: tuple[str, ...] = ("SPY", "IEF", "ILLQ", "BIL"),
    adv_by_symbol: dict[str, float] | None = None,
) -> GovernedPanel:
    days: list[str] = []
    cur = date(2023, 1, 3)
    while len(days) < n_days:
        if is_us_trading_day(cur):
            days.append(cur.isoformat())
        cur += timedelta(days=1)

    n_syms = len(symbols)
    adj_open = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    adj_close = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    raw_open = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    raw_close = np.full((n_days, n_syms), 100.0, dtype=np.float64)
    raw_volume = np.full((n_days, n_syms), 1_000_000.0, dtype=np.float64)
    daily_returns = np.zeros((n_days, n_syms), dtype=np.float64)

    for t in range(1, n_days):
        for j, sym in enumerate(symbols):
            r = 0.00018 if sym == "BIL" else 0.0006
            daily_returns[t, j] = r
            adj_open[t, j] = adj_close[t - 1, j]
            adj_close[t, j] = adj_close[t - 1, j] * (1.0 + r)

    rolling_vol_20 = np.full((n_days, n_syms), 0.16, dtype=np.float64)
    rolling_vol_63 = np.full((n_days, n_syms), 0.16, dtype=np.float64)
    adv_dollars_20 = np.full((n_days, n_syms), 600_000_000.0, dtype=np.float64)
    median_dollars_63 = np.full((n_days, n_syms), 600_000_000.0, dtype=np.float64)
    if adv_by_symbol:
        for sym, adv in adv_by_symbol.items():
            idx = symbols.index(sym)
            adv_dollars_20[:, idx] = adv
            median_dollars_63[:, idx] = adv
    min_dollars_63 = median_dollars_63 * 0.5
    admitted = np.ones((n_days, n_syms), dtype=bool)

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
        raw_high=raw_open,
        raw_low=raw_close,
        raw_close=raw_close,
        raw_volume=raw_volume,
        daily_returns=daily_returns,
        rolling_vol_20=rolling_vol_20,
        rolling_vol_63=rolling_vol_63,
        trailing_carry_256=np.zeros((n_days, n_syms), dtype=np.float64),
        overnight_returns=np.zeros((n_days, n_syms), dtype=np.float64),
        intraday_returns=daily_returns.copy(),
        adv_dollars_20=adv_dollars_20,
        median_dollars_63=median_dollars_63,
        min_dollars_63=min_dollars_63,
        admitted_at_close=admitted,
        quarantined_symbols=frozenset(),
        batch="test-batch",
        root="test-root",
        used_files={},
        inventory={},
    )


def _base_signals_and_rebalance() -> tuple[list[SignalCandidateSpec], list[RebalanceCandidateSpec]]:
    return (
        [SignalCandidateSpec(name="tsmom", family="vol_scaled_tsmom_v1")],
        [
            RebalanceCandidateSpec(name="m", mode="monthly"),
            RebalanceCandidateSpec(name="d", mode="l1_drift", drift_threshold=0.12),
        ],
    )


def test_spec_enforces_unlevered_long_only_full_pool_and_dynamic_rebalance() -> None:
    sigs, rebs = _base_signals_and_rebalance()

    # Valid baseline spec from config/experiments/baseline_tsmom_pool_v1.toml loads cleanly.
    baseline_spec, baseline_sha = load_experiment_spec(Path("config/experiments/baseline_tsmom_pool_v1.toml"))
    assert baseline_spec.experiment_id == "baseline_tsmom_pool_v1"
    assert len(baseline_sha) == 64

    # Leveraged ETF blocked.
    with pytest.raises(ValueError, match="leveraged/inverse"):
        DataSpec(
            universe_symbols=[*SUPPORTED_52_ETF_POOL, "TQQQ"],
        )

    with pytest.raises(ValueError, match="leveraged/inverse"):
        DataSpec(
            universe_symbols=["SPY", "NTSX", "BIL"],
            allow_subset_universe=True,
            subset_rationale="test",
        )

    # Margin / shorting blocked.
    with pytest.raises(ValueError, match="max_gross_exposure"):
        MandateSpec(max_gross_exposure=1.25)
    with pytest.raises(ValueError, match="long_only"):
        MandateSpec(long_only=False)
    with pytest.raises(ValueError, match="allow_leveraged_etfs"):
        MandateSpec(allow_leveraged_etfs=True)

    # Subset without allow_subset_universe / rationale blocked.
    with pytest.raises(ValueError, match="52-ETF"):
        DataSpec(universe_symbols=["SPY", "BIL"])
    with pytest.raises(ValueError, match="subset_rationale"):
        DataSpec(universe_symbols=["SPY", "BIL"], allow_subset_universe=True, subset_rationale="")

    # Calendar-only rebalancing blocked unless explicitly opted out.
    with pytest.raises(ValueError, match="dynamic drift mode"):
        ExperimentSpec(
            experiment_id="cal_only",
            title="Cal only",
            hypothesis="Missing dynamic control",
            data=DataSpec(universe_symbols=list(SUPPORTED_52_ETF_POOL)),
            signal_candidates=sigs,
            rebalance_candidates=[RebalanceCandidateSpec(name="m", mode="monthly")],
        )

    # Grid ceiling enforced.
    with pytest.raises(ValueError, match="max_grid_cells"):
        ExperimentSpec(
            experiment_id="too_big",
            title="Too big",
            hypothesis="Over budget",
            data=DataSpec(universe_symbols=list(SUPPORTED_52_ETF_POOL)),
            signal_candidates=sigs,
            rebalance_candidates=rebs,
            max_grid_cells=1,
        )


def test_cash_sweep_caps_weights_falls_back_to_sgov_and_maps_targets() -> None:
    panel = _make_synthetic_panel(n_days=10, symbols=("SPY", "IEF", "BIL", "SGOV"))
    # BIL unadmitted on day 1 -> falls back to SGOV; both unadmitted on day 2 -> residual stays cash.
    panel.admitted_at_close[1, panel.symbol_index["BIL"]] = False
    panel.admitted_at_close[2, panel.symbol_index["BIL"]] = False
    panel.admitted_at_close[2, panel.symbol_index["SGOV"]] = False

    raw = np.zeros((10, 4), dtype=np.float64)
    raw[:, 0] = 0.60  # will be clipped to 0.35 single-asset cap
    raw[0, 1] = -0.20  # negative clipped to 0
    raw[3, 1] = 0.80  # clipped to 0.35 + 0.35 -> scaled or residual swept to 0.99

    mandate = MandateSpec(max_gross_exposure=1.0, max_single_risky_weight=0.35)
    sweep = CashSweepSpec(enabled=True, sweep_symbol="BIL", fallback_sweep_symbol="SGOV", cash_reserve=0.01)

    projected, diag = apply_long_only_and_cash_sweep(raw, panel, mandate, sweep)
    assert diag["fallback_sweep_sessions"] == 1
    assert diag["uninvested_sweep_sessions"] == 1
    assert np.all(projected >= 0.0)
    assert np.all(projected.sum(axis=1) <= 0.99 + 1e-9)

    # Day 0: SPY capped at 0.35, residual 0.64 -> BIL.
    assert projected[0, 0] == pytest.approx(0.35)
    assert projected[0, 2] == pytest.approx(0.64)
    # Day 1: SPY 0.35, residual 0.64 -> SGOV fallback.
    assert projected[1, 3] == pytest.approx(0.64)
    # Day 2: SPY 0.35, neither BIL nor SGOV admitted -> uninvested.
    assert projected[2, 2] == 0.0 and projected[2, 3] == 0.0

    allocs = targets_to_allocation_targets(projected[0], panel.symbols, sleeve="tsmom_test")
    by_sym = {a.symbol: a for a in allocs}
    assert by_sym["SPY"].target_weight == Decimal("0.350000")
    assert by_sym["BIL"].target_weight == Decimal("0.640000")
    assert "cash sweep" in by_sym["BIL"].rationale.lower()


def test_excess_sharpe_neutralizes_cash_trap_and_preserves_legacy_reporting() -> None:
    panel = _make_synthetic_panel(n_days=60, symbols=("SPY", "BIL"))

    # Full BIL holding vs BIL RF -> excess_sharpe must be ~0.0 (not 18+ raw Sharpe).
    weights_bil = np.zeros((60, 2), dtype=np.float64)
    weights_bil[:, 1] = 1.0
    adoptions = np.array([0])
    sim_bil = simulate_portfolio(
        panel,
        weights_bil,
        adoptions,
        start_idx=0,
        end_idx=59,
        friction=FrictionSpec(mode="flat_bps", flat_cost_bps=0.0, integer_shares=False),
    )
    m_bil = compute_performance_metrics(sim_bil, panel.daily_returns[:, 1], panel=panel)
    assert abs(m_bil["excess_sharpe"]) < 1e-9

    assert compute_excess_sharpe([0.0002] * 10, [0.0002] * 10) is None

    # Selection rejects high zero-RF Sharpe cash-heavy trap with negative excess CAGR.
    winner, passed, passing = select_candidate_on_training(
        {
            "cash_trap": {"excess_sharpe": 0.1, "excess_cagr": -0.02, "max_drawdown": 0.01, "annual_one_way_turnover": 0.2},
            "real_alpha": {"excess_sharpe": 0.85, "excess_cagr": 0.04, "max_drawdown": 0.10, "annual_one_way_turnover": 2.0},
        },
        SelectionGuardrailsSpec(min_excess_sharpe=0.0, min_excess_cagr=-0.005, max_drawdown=0.25),
    )
    assert passed is True
    assert winner == "real_alpha"
    assert passing == ["real_alpha"]

    # reporting.py keeps existing summary keys unchanged unless risk_free_returns_by_date is provided.
    nav_series = [
        {"trade_date": "2024-01-02", "nav_cnh": "100000", "gross_exposure_cnh": "99000", "cash_cnh": "1000"},
        {"trade_date": "2024-01-03", "nav_cnh": "100020", "gross_exposure_cnh": "99020", "cash_cnh": "1000"},
        {"trade_date": "2024-01-04", "nav_cnh": "100040", "gross_exposure_cnh": "99040", "cash_cnh": "1000"},
        {"trade_date": "2024-01-05", "nav_cnh": "100060", "gross_exposure_cnh": "99060", "cash_cnh": "1000"},
    ]
    base_payload = {"nav_series": nav_series, "proposals": []}
    legacy_report, _ = build_backtest_report_data(result=base_payload, result_path=Path("dummy.json"))
    assert "excessSharpe" not in legacy_report["summary"]

    opt_report, _ = build_backtest_report_data(
        result=base_payload,
        result_path=Path("dummy.json"),
        risk_free_returns_by_date={
            "2024-01-03": (100020.0 / 100000.0) - 1.0,
            "2024-01-04": (100040.0 / 100020.0) - 1.0,
            "2024-01-05": (100060.0 / 100040.0) - 1.0,
        },
    )
    assert "excessSharpe" in opt_report["summary"]
    assert opt_report["summary"]["excessSharpe"] is None


def test_dynamic_rebalance_compares_cash_and_simulator_applies_tiered_adv_and_delay() -> None:
    panel = _make_synthetic_panel(
        n_days=25,
        symbols=("SPY", "ILLQ", "BIL"),
        adv_by_symbol={"SPY": 1_000_000_000.0, "ILLQ": 10_000_000.0, "BIL": 800_000_000.0},
    )
    theo = np.zeros((25, 3), dtype=np.float64)
    # Days 0-5: 0.90 SPY + 0.09 BIL. Day 6: 0.50 SPY + 0.09 BIL (0.40 shift to idle cash!).
    theo[:6, 0] = 0.90
    theo[:, 2] = 0.09
    theo[6:, 0] = 0.50
    # Day 8: shift into ILLQ briefly, within min_sessions_between_trades=5 from day 6 -> suppressed until day 11.
    theo[8:15, 1] = 0.40

    reb = RebalanceCandidateSpec(name="dyn", mode="l1_drift", drift_threshold=0.20, min_sessions_between_trades=5)
    adoptions, events = select_adoption_schedule(theo, panel.days, reb)
    assert adoptions.tolist() == [0, 6, 11, 16]
    assert events[1]["reason"] == "l1_drift"

    # Tiered ADV simulation with delay=2 -> executions happen at t+2 (days 2, 8, 13, 18).
    sim = simulate_portfolio(
        panel,
        theo,
        adoptions,
        start_idx=0,
        end_idx=24,
        friction=FrictionSpec(mode="tiered_adv", account_capital_usd=100_000.0, integer_shares=True),
        cost_multiplier=1.0,
        execution_delay_sessions=2,
    )
    assert sim.execution_count == 4
    assert sim.min_cash_usd >= 0.0
    assert sim.fills[0]["date"] == panel.days[2]
    assert sim.fills[0]["decision_date"] == panel.days[0]

    spy_bps = [f["cost_bps"] for f in sim.fills if f["symbol"] == "SPY"]
    illq_bps = [f["cost_bps"] for f in sim.fills if f["symbol"] == "ILLQ"]
    assert illq_bps and spy_bps
    assert min(illq_bps) > max(spy_bps)

    # Asset daily net contributions reconcile closely with total portfolio daily return.
    max_diff = float(np.max(np.abs(sim.asset_daily_net_contributions.sum(axis=1) - sim.daily_returns)))
    assert max_diff < 1e-9
